"""Slice A persistent controls and exact ordinary-reply receipts.

Only the UI thread writes. Model output is never a control or permission.
Scoped boundaries allow unrelated replies and per-source response permits.
Every free-form body under a boundary requires an independent validation proof.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import re
import threading
import uuid


@dataclass(frozen=True)
class Control:
    kind: str
    topic: str = ''
    scope: str = 'all'
    seconds: int = 0


from core.topic_policy import TOPIC_ALIASES as TOPICS, topics_in, validate_policies
from core.topic_attention import ATTENTION_POLICY, decayed_score
from core.social_drive import SOCIAL_POLICY, MotivationDecision, projected_drive, assess_motivation


def chinese_number(token):
    if token.isdigit():
        return int(token)
    digits = dict(zip('零一二三四五六七八九', range(10)))
    digits.update({'两':2, '〇':0})
    if token in digits:
        return digits[token]
    total = current = 0
    last_unit = 10000
    for char in token:
        if char in digits:
            if current:
                return None
            current = digits[char]
        elif char in '十百千':
            unit = {'十':10,'百':100,'千':1000}[char]
            if unit >= last_unit:
                return None
            total += (current or 1)*unit
            current = 0
            last_unit = unit
        else:
            return None
    return total+current if total or current else None


def duration_seconds(text):
    # Consume the entire number, never a suffix of an unsupported duration.
    number = r'[0-9零〇一二两三四五六七八九十百千万亿点.]+'
    matches = list(re.finditer('('+number+r')\s*个?\s*(小时|分钟|天)', text))
    if not matches:
        return 0
    seconds = 0
    for match in matches:
        value = chinese_number(match[1])
        if value is None or value <= 0:
            return 0
        seconds += value * {'小时':3600,'分钟':60,'天':86400}[match[2]]
    # Unsupported half/fraction/qualifier syntax stays paused, never shortened.
    residue = text
    for match in reversed(matches):
        residue = residue[:match.start()] + residue[match.end():]
    if any(x in residue for x in ('半','刻','多','左右','小时','分钟','天')):
        return 0
    return seconds


def soft_topic(text):
    # Deliberately narrow: explicit light context only. Ambiguity stays refusal.
    for topic, aliases in TOPICS.items():
        if any(text == f'哈哈，先不聊{label}啦，我想玩会儿' for label in aliases):
            return topic
    return None


def classify_all(text):
    text = str(text or '').strip()
    if re.fullmatch(r'(?:小悠[，, ]*)?(?:请)?(?:恢复主动交流|解除这次暂停|我忙完了[，,]可以继续聊了)[。！]?', text):
        return (Control('resume_pause'),)
    from core.activity_arrangements import command
    if command(text):
        return ()
    if soft_topic(text):
        return ()
    # A narrowly explicit, positive switch is a new conversation request. It
    # revokes no existing boundary. Bare/ambiguous switches and mixed controls
    # retain the original conservative classification below.
    if (not any(cue in text for cue in ('不','别','停','取消','禁','静音','勿扰','忙','关闭','打扰','以后','永远','“','”','「','」','"',"'",'\n'))
        and re.fullmatch(r'(?:我们)?换个?话题[，,；;]\s*(?:我们)?(?:聊聊|谈谈|说说)[^，,。；;！？?!]{1,40}[。！？?!]?',text)):
        return ()
    controls = []
    if any(x in text for x in ('停止回复','停止生成','停止','停一下')):
        controls.append(Control('stop'))
    if any(x in text for x in ('关闭主动','不要主动说话','别主动说话')):
        controls.append(Control('disable'))
    clauses = re.split(r'[，,。；;！!\n]|并且|同时|并',text)
    for clause in clauses:
        mute = any(x in clause for x in ('暂停','静音','勿扰','免打扰','别打扰','不要打扰',
                                        '别主动找我','不要主动找我','别主动联系我','不要主动联系我'))
        busy = (any(x in clause for x in ('我忙','我要忙','我很忙'))
                or re.search(r'我.{0,6}(?:很忙|忙着|要忙|得忙|需要忙|在忙|正忙)',clause))
        if re.fullmatch(r'(?:小悠)?(?:你|请|先|给我)*(?:安静|让我静静)(?:一会儿?|一下|点)?(?:吧|。|！)?',clause.strip()):
            mute = True
        if busy:
            controls.append(Control('busy',seconds=duration_seconds(clause)))
        if mute:
            controls.append(Control('mute_today' if '今天' in clause and not duration_seconds(clause) else 'mute',
                                    seconds=duration_seconds(clause)))
        reject = (any(x in clause for x in ('别说','不要说','别聊','不聊','不想聊','不要聊',
                     '不要主动聊','别主动聊','不要主动谈','别主动谈','不要谈','别谈',
                     '不要问','别问','不要主动问','别主动问','不提','别提','不要提','不想再聊',
                     '不愿聊','换个话题','结束这个话题','别再','不要再'))
                  or re.search(r'(?:不想|不愿|不希望|不可以|不许|禁止).{0,6}(?:聊|谈|讨论|提|问|说)',clause))
        if reject:
            topics = topics_in(clause) or frozenset({'unknown'})
            for topic in sorted(topics):
                controls.append(Control('long_term' if '以后' in clause or '永远' in clause else 'stop_current',
                                        topic,'proactive' if '主动' in clause else 'all'))
    return tuple(controls)


def classify(text):
    controls = classify_all(text)
    return controls[0] if controls else None


@dataclass(frozen=True)
class ReplyPolicy:
    revision: int
    source_id: int
    boundaries: tuple
    response_topics: frozenset
    may_generate: bool
    source_text: str = ""
    topic_state: tuple = ()
    soft_text: str = ""


@dataclass(frozen=True)
class PreparedReply:
    text: str
    source_id: int
    revision: int
    decision: str
    digest: str
    validator_version: str = "presence-boundary-v1"


def reply_digest(text):
    import hashlib
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class PresenceRepository:
    def __init__(self, connection=None, now=None, topic_specs=None):
        from character import PRESENCE_TOPICS
        # Validate before connecting/migrating. This is trusted profile config.
        self.topic_specs = validate_policies(PRESENCE_TOPICS if topic_specs is None else topic_specs)
        self.topic_policies = {spec.topic:spec for spec in self.topic_specs}
        from memory import database_connection
        self.connection = connection or database_connection
        self.now = now or (lambda: datetime.now(timezone.utc).timestamp())
        self.thread = threading.get_ident()
        self.failed = False
        self.last_block_reason = None
        self.last_block_until = None
        try:
            self.schema()
        except Exception:
            self.failed = True

    def assert_main(self):
        if threading.get_ident() != self.thread:
            raise RuntimeError('presence_main_thread_required')

    def schema(self):
        self.assert_main()
        with self.connection() as c:
            existing = c.execute("SELECT 1 FROM sqlite_master WHERE name='presence_control'").fetchone()
            if existing and self.state(c)['schema_version'] != 1:
                raise RuntimeError('unsupported_presence_schema')
            if not existing:
                # Backup the existing DB before the first additive migration.
                import sqlite3
                from pathlib import Path
                database_path = c.execute('PRAGMA database_list').fetchone()[2]
                if database_path:
                    backup = Path(database_path).with_suffix('.before-presence-v1.db')
                    if not backup.exists():
                        destination = sqlite3.connect(str(backup))
                        try:
                            c.backup(destination)
                        finally:
                            destination.close()
            c.executescript('''
            CREATE TABLE IF NOT EXISTS presence_control(
              id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL DEFAULT 0,
              disabled INTEGER NOT NULL DEFAULT 0, busy_until REAL NOT NULL DEFAULT 0,
              mute_until REAL NOT NULL DEFAULT 0, high_time REAL NOT NULL DEFAULT 0,
              schema_version INTEGER NOT NULL DEFAULT 1);
            INSERT OR IGNORE INTO presence_control(id) VALUES(1);
            CREATE TABLE IF NOT EXISTS presence_boundary(
              id TEXT PRIMARY KEY, topic TEXT NOT NULL, level TEXT NOT NULL,
              scope TEXT NOT NULL, source_ref TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS presence_event(
              id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_interaction(event_id TEXT PRIMARY KEY, ledger_watermark INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_analysis(request_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS presence_reply(
              request_id TEXT PRIMARY KEY, source_message_id INTEGER NOT NULL,
              message_id INTEGER NOT NULL, revision INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_intent(
              send_key TEXT PRIMARY KEY, kind TEXT NOT NULL, source_kind TEXT NOT NULL,
              source_ref TEXT NOT NULL, text TEXT NOT NULL, revision INTEGER NOT NULL,
              action_id INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_outreach(
              send_key TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'awaiting_response',
              response_ref TEXT);
            CREATE TABLE IF NOT EXISTS presence_onboarding(
              id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'pending');
            INSERT OR IGNORE INTO presence_onboarding(id) VALUES('default:default:1');
            CREATE TABLE IF NOT EXISTS presence_topic(
              topic TEXT PRIMARY KEY, stance TEXT NOT NULL, reason TEXT NOT NULL,
              source_ref TEXT NOT NULL, stage INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS presence_episode(
              topic TEXT PRIMARY KEY, episode_id INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_soft_source(
              source_id INTEGER PRIMARY KEY, topic TEXT NOT NULL, episode_id INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_soft_used(
              topic TEXT NOT NULL, episode_id INTEGER NOT NULL, request_id TEXT NOT NULL UNIQUE,
              PRIMARY KEY(topic,episode_id));
            CREATE TABLE IF NOT EXISTS presence_topic_input(source_id INTEGER PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS presence_opinion_revision(
              source_id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL,
              topic TEXT NOT NULL, stance TEXT NOT NULL, reason TEXT NOT NULL,
              policy_version TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_topic_feedback(
              send_key TEXT PRIMARY KEY, source_id INTEGER NOT NULL,
              conversation_id INTEGER NOT NULL, topic TEXT NOT NULL, kind TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_intent_topic(
              send_key TEXT PRIMARY KEY, topic TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_attention(
              conversation_id INTEGER NOT NULL, topic TEXT NOT NULL,
              score REAL NOT NULL, updated_at REAL NOT NULL, policy_version TEXT NOT NULL,
              PRIMARY KEY(conversation_id,topic));
            CREATE TABLE IF NOT EXISTS presence_attention_sent(
              send_key TEXT PRIMARY KEY, conversation_id INTEGER NOT NULL, topic TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_social(
              id INTEGER PRIMARY KEY CHECK(id=1), drive REAL NOT NULL,
              updated_at REAL NOT NULL, policy_version TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS presence_social_sent(send_key TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS presence_motivation_intent(
              send_key TEXT PRIMARY KEY, policy_version TEXT NOT NULL, reason TEXT NOT NULL,
              drive REAL NOT NULL, attention REAL NOT NULL, score REAL NOT NULL);
            ''')
            from core.presence_cleanup import install
            install(c)
            from core.interaction_decision import initialize
            initialize(c)
            for spec in self.topic_specs:
                c.execute('''INSERT OR IGNORE INTO presence_topic(topic,stance,reason,source_ref)
                    VALUES(?,?,?,?)''', (spec.topic,spec.stance,spec.reason,spec.source_ref))
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='proactive_sent'").fetchone():
                c.execute("""INSERT OR IGNORE INTO presence_interaction(event_id,ledger_watermark)
                    SELECT 'migration:'||COALESCE(o.response_ref,o.send_key),MAX(s.message_id)
                    FROM presence_outreach o JOIN proactive_sent s ON s.send_key=o.send_key
                    WHERE o.state='reengaged' GROUP BY COALESCE(o.response_ref,o.send_key)""")

    def state(self, c):
        return c.execute('SELECT * FROM presence_control WHERE id=1').fetchone()

    def revision(self):
        with self.connection() as c:
            return self.state(c)['revision']

    def accept(self, text, event_id=None):
        """Called before starting workers, including while a reply is in flight."""
        self.assert_main()
        controls = classify_all(text)
        control = controls[0] if controls else None
        event_id = event_id or uuid.uuid4().hex
        try:
            with self.connection() as c:
                c.execute('BEGIN IMMEDIATE')
                if c.execute('SELECT 1 FROM presence_event WHERE id=?',(event_id,)).fetchone():
                    return control
                now = self.now()
                if now < self.state(c)['high_time']:
                    raise RuntimeError('presence_clock_rollback')
                c.execute('UPDATE presence_control SET high_time=? WHERE id=1',(now,))
                c.execute('INSERT INTO presence_event VALUES(?,?,?)',
                          (event_id, control.kind if control else 'user_input', json.dumps({'controls':[{'kind':item.kind,'topic':item.topic,'scope':item.scope,'seconds':item.seconds} for item in controls]},ensure_ascii=False)))
                c.execute('UPDATE presence_control SET revision=revision+1 WHERE id=1')
                if not controls:
                    # Accepted real user interaction, never a model/UI receipt.
                    # The containing event transaction deduplicates this boost.
                    social = self.social_snapshot(c=c,now=now)
                    c.execute('UPDATE presence_social SET drive=?,updated_at=? WHERE id=1',
                              (max(social['drive'],SOCIAL_POLICY.input_drive),now))
                    if SOCIAL_POLICY.input_drive>=social['drive']:
                        c.execute('INSERT OR REPLACE INTO presence_social_source VALUES(1,?)',(event_id,))
                # Durable response evidence is independent of the rebuildable projection.
                ledger = c.execute("SELECT 1 FROM sqlite_master WHERE name='proactive_sent'").fetchone()
                watermark = c.execute('SELECT COALESCE(MAX(message_id),0) FROM proactive_sent').fetchone()[0] if ledger else 0
                c.execute('INSERT INTO presence_interaction VALUES(?,?)',(event_id,watermark))
                self.recover_outreach(c)
                # Only real user input releases outreach; UI receipts never do.
                c.execute("UPDATE presence_outreach SET state='reengaged',response_ref=? WHERE state IN ('awaiting_response','unanswered')",(event_id,))
                c.execute("UPDATE presence_onboarding SET state='cancelled' WHERE state='pending'")
                for index, control in enumerate(controls):
                    if control.kind == 'resume_pause':
                        c.execute('UPDATE presence_control SET busy_until=0,mute_until=0 WHERE id=1')
                    elif control.kind == 'disable':
                        c.execute('UPDATE presence_control SET disabled=1 WHERE id=1')
                    elif control.kind in ('busy','mute','mute_today'):
                        until = now+control.seconds if control.seconds else 1e30
                        if control.kind=='mute_today':
                            from datetime import timedelta
                            until = (datetime.fromtimestamp(now).astimezone()+timedelta(days=1)).replace(
                                hour=0,minute=0,second=0,microsecond=0).timestamp()
                        field = 'busy_until' if control.kind == 'busy' else 'mute_until'
                        c.execute(f'UPDATE presence_control SET {field}=? WHERE id=1',(until,))
                    elif control.kind in ('stop_current','long_term'):
                        c.execute('INSERT INTO presence_boundary VALUES(?,?,?,?,?,0)',
                                  (event_id+":"+str(index),control.topic,control.kind,control.scope,event_id))
            return controls[0] if controls else None
        except Exception:
            self.failed = True
            raise

    def blocked_topics(self, c):
        return c.execute('SELECT * FROM presence_boundary WHERE revoked=0').fetchall()

    def reply_policy(self, source_id, c=None):
        if c is None:
            with self.connection() as conn:
                return self.reply_policy(source_id,conn)
        rows = tuple((r['id'],r['topic'],r['level'],r['scope']) for r in self.blocked_topics(c))
        row = c.execute("SELECT content,conversation_id FROM messages WHERE id=? AND role='user'",(source_id,)).fetchone()
        text = row[0] if row else ''
        mentioned = topics_in(text)
        unquoted = re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"', '', text)
        explicitly_mentioned = topics_in(unquoted)
        reopening = (not classify_all(text) and not re.search(r'不想|不愿|并非|不是|没有|不打算|不用|不必|无需',unquoted)
                     and bool(re.search(r'怎么|什么|为何|为什么|帮我|请|我们聊|想聊|再聊|继续聊|聊聊|谈谈|说说|讨论一下|现在可以|[？?]',unquoted)))
        absolute = {topic for _,topic,level,scope in rows if level=='long_term' and scope=='all'}
        permits = frozenset(topic for _,topic,level,scope in rows
                            if topic in explicitly_mentioned and reopening and topic not in absolute)
        denied = any(topic in mentioned and topic not in permits for _,topic,_,_ in rows)
        # Unknown referents require a conservative confirmation; known unrelated
        # topics may generate only with independent semantic validation.
        unknown = any(topic=='unknown' for _,topic,_,_ in rows)
        soft = self.soft_reply(c,source_id)
        return ReplyPolicy(self.state(c)['revision'],source_id,rows,permits,
                           bool(row) and not self.failed and not denied and not unknown,text,
                           self.topic_snapshot(c,row['conversation_id'] if row else None),soft)

    def record_topic_input(self, source_id, *, event_id=None):
        """Reduce a real saved user source once; never accept model proposals.

        Trusted topic policies match complete unquoted user statements.
        They qualify opinions using user claims, not verified reality.
        """
        self.assert_main()
        if self.failed:
            raise RuntimeError('presence_storage_failed')
        try:
            with self.connection() as c:
                c.execute('BEGIN IMMEDIATE')
                source = c.execute("SELECT * FROM messages WHERE id=? AND role='user'",(source_id,)).fetchone()
                if not source or not c.execute('INSERT OR IGNORE INTO presence_topic_input VALUES(?)',(source_id,)).rowcount:
                    return
                cid, text = source['conversation_id'], source['content'].strip()
                if event_id is not None and not c.execute('SELECT 1 FROM presence_event WHERE id=?',(event_id,)).fetchone():
                    raise ValueError('unknown_input_event')
                c.execute('INSERT INTO presence_input_source VALUES(?,?,?)',(event_id,source_id,cid))
                controls = classify_all(text)
                from core.interaction_decision import record_input, receipt_feedback
                self.attention_snapshot(cid,c=c,now=self.now())
                record_input(c,source,controls,self.now())
                receipt_feedback(c,cid,source_id,text,controls)
                for topic, aliases in TOPICS.items():
                    if text in tuple('我们聊聊'+label for label in aliases):
                        c.execute('INSERT OR REPLACE INTO presence_episode VALUES(?,?)',(topic,source_id))
                topic = soft_topic(text)
                if topic:
                    episode = c.execute('SELECT episode_id FROM presence_episode WHERE topic=?',(topic,)).fetchone()
                    # Even a failed opportunity suppresses automatic future topic returns.
                    c.execute("INSERT INTO presence_boundary VALUES(?,?,'stop_current','proactive',?,0)",
                              ('soft:'+str(source_id),topic,str(source_id)))
                    if episode:
                        c.execute('INSERT INTO presence_soft_source VALUES(?,?,?)',(source_id,topic,episode[0]))
                # Feedback is attributable only to the first saved user reply
                # after a committed outreach in this same conversation.
                if c.execute("SELECT 1 FROM sqlite_master WHERE name='proactive_sent'").fetchone():
                    sent = c.execute('''SELECT s.send_key,i.text,t.topic FROM proactive_sent s
                        JOIN messages m ON m.id=s.message_id
                        JOIN presence_intent i ON i.send_key=s.send_key
                        LEFT JOIN presence_intent_topic t ON t.send_key=s.send_key
                        WHERE s.conversation_id=? AND s.message_id<?
                        AND i.source_kind='character_preference'
                        AND NOT EXISTS(SELECT 1 FROM messages u WHERE u.role='user'
                          AND u.conversation_id=? AND u.id>s.message_id AND u.id<?)
                        ORDER BY s.message_id DESC LIMIT 1''',(cid,source_id,cid,source_id)).fetchone()
                    if sent:
                        # Older typed templates have no mapping; recover only
                        # an unambiguous known topic, never default to cake.
                        topic = sent['topic'] or self.intent_topic(sent['text'])
                        spec = self.topic_policies.get(topic)
                        if spec:
                            rejected = any(x.kind in ('stop_current','long_term') and x.topic in (topic,'unknown') for x in controls)
                            c.execute('INSERT OR IGNORE INTO presence_topic_feedback VALUES(?,?,?,?,?)',
                                      (sent['send_key'],source_id,cid,topic,spec.feedback(text,rejected)))
                denied = {r['topic'] for r in self.blocked_topics(c)}
                if not controls and 'unknown' not in denied:
                    matches = [(spec,rule) for spec in self.topic_specs if spec.topic not in denied
                               for rule in (spec.evidence(text),) if rule]
                    # Existing source_id key supports exactly one unambiguous
                    # evidence target per user message; ambiguity stays silent.
                    if len(matches)==1:
                        spec,rule = matches[0]
                        c.execute('INSERT INTO presence_opinion_revision VALUES(?,?,?,?,?,?)',
                                  (source_id,cid,spec.topic,rule.stance,rule.reason,rule.version))
                    unquoted = re.sub(r'“[^”]*”|「[^」]*」|"[^\"]*"', '', text)
                    mentioned = topics_in(unquoted)-denied
                    # A single explicit topic is a focus signal, not agreement.
                    if len(mentioned)==1 and next(iter(mentioned)) in self.topic_policies:
                        topic = next(iter(mentioned))
                        attention = self.attention_snapshot(cid,c=c,now=self.now())
                        old = next(x['score'] for x in attention if x['topic']==topic)
                        boost = ATTENTION_POLICY.evidence_score if len(matches)==1 else ATTENTION_POLICY.input_score
                        c.execute('UPDATE presence_attention SET score=?,updated_at=? WHERE conversation_id=? AND topic=?',
                                  (max(old,boost),self.now(),cid,topic))
                        if boost>=old:
                            c.execute('INSERT OR REPLACE INTO presence_attention_source VALUES(?,?,?)',(cid,topic,source_id))
                c.execute('UPDATE presence_control SET revision=revision+1 WHERE id=1')
        except Exception:
            self.failed = True
            raise

    def topic_paused(self, c, conversation_id, topic):
        row = c.execute('''SELECT f.source_id FROM presence_topic_feedback f
            JOIN messages m ON m.id=f.source_id AND m.conversation_id=f.conversation_id
            WHERE f.conversation_id=? AND f.topic=? AND f.kind='disagreed'
            ORDER BY f.source_id DESC LIMIT 1''',(conversation_id,topic)).fetchone()
        if not row:
            return False
        return not any(r['topic']==topic and r['source_id']>row[0] for r in self.valid_opinion_revisions(c,conversation_id))

    def soft_reply(self, c, source_id):
        row = c.execute("""SELECT s.* FROM presence_soft_source s JOIN messages m ON m.id=s.source_id
            AND m.role='user' JOIN presence_episode e ON e.topic=s.topic AND e.episode_id=s.episode_id
            WHERE s.source_id=?""",(source_id,)).fetchone()
        if not row or c.execute('SELECT 1 FROM presence_soft_used WHERE topic=? AND episode_id=?',
                                (row['topic'],row['episode_id'])).fetchone():
            return ''
        boundaries = self.blocked_topics(c)
        if any(r['topic'] in ('unknown',row['topic']) and not r['id'].startswith('soft:') for r in boundaries):
            return ''
        label = TOPICS[row['topic']][0]
        return f'好呀，我还保留对{label}的想法，先随你。'

    def ordinary_allowed(self, c, revision, source_id=None, text=None, proof=None):
        if self.failed or self.state(c)['revision'] != revision:
            return False
        soft_source = c.execute('SELECT 1 FROM presence_soft_source WHERE source_id=?',(source_id,)).fetchone()
        if soft_source:
            expected = self.soft_reply(c,source_id)
            return bool(expected) and (text is None or text == expected)
        rows = self.blocked_topics(c)
        if not rows:
            return True
        if source_id is None:
            return False
        policy = self.reply_policy(source_id,c)
        if not policy.may_generate:
            return False
        if text is None:  # generation/receipt-backed analysis preflight
            return True
        if not (isinstance(proof,PreparedReply) and proof.decision=='ALLOW'
                and proof.validator_version=='presence-boundary-v1'
                and proof.source_id==source_id and proof.revision==revision
                and proof.text==text and proof.digest==reply_digest(text)):
            return False
        denied = {r['topic'] for r in rows}-set(policy.response_topics)
        return not (topics_in(text) & denied)

    def commit_reply(self, request_id, source_id, cid, text, revision, proof=None):
        self.assert_main()
        from memory import save_message_in_transaction
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            old = c.execute('SELECT message_id FROM presence_reply WHERE request_id=?',(request_id,)).fetchone()
            if old:
                return old[0]
            source = c.execute("SELECT 1 FROM messages WHERE id=? AND conversation_id=? AND role='user'",(source_id,cid)).fetchone()
            if not source or not self.ordinary_allowed(c,revision,source_id,text,proof):
                return None
            mid = save_message_in_transaction(c,cid,'assistant',text)
            if mid is None:
                return None
            from core.activity_arrangements import record
            record(c,cid,mid)
            soft = c.execute('SELECT topic,episode_id FROM presence_soft_source WHERE source_id=?',(source_id,)).fetchone()
            if soft:
                c.execute('INSERT INTO presence_soft_used VALUES(?,?,?)',(soft[0],soft[1],request_id))
            c.execute('INSERT INTO presence_reply VALUES(?,?,?,?)',(request_id,source_id,mid,revision))
            return mid

    def can_generate(self, source_id=None):
        if self.failed:
            return False
        with self.connection() as c:
            return self.ordinary_allowed(c,self.state(c)['revision'],source_id)

    def control_block_reason(self, c, now):
        """Read-only reason for the same hard controls used by the sender."""
        state = self.state(c)
        if self.failed:
            return 'presence_storage_failed', None
        if state['disabled']:
            return 'user_disabled', None
        if now < state['high_time']:
            return 'clock_rollback', None
        if now < state['busy_until']:
            return 'busy', state['busy_until']
        if now < state['mute_until']:
            return 'mute', state['mute_until']
        return None, None

    def allows_proactive(self, c, now, revision=None, topic_ids=None):
        self.last_block_reason = None
        self.last_block_until = None
        state = self.state(c)
        reason, until = self.control_block_reason(c,now)
        if reason:
            self.last_block_reason, self.last_block_until = reason, until
            return False
        if revision is not None and state['revision'] != revision:
            self.last_block_reason = 'control_changed'
            return False
        # Presence templates have independently known topics. The legacy free
        # generator supplies no proof and stays closed when any boundary exists.
        boundaries = self.blocked_topics(c)
        if boundaries and (topic_ids is None or any(
                row['topic']=='unknown' or row['topic'] in topic_ids for row in boundaries)):
            self.last_block_reason = 'topic_boundary'
            return False
        c.execute('UPDATE presence_control SET high_time=? WHERE id=1',(now,))
        exists = c.execute("SELECT 1 FROM sqlite_master WHERE name='proactive_sent'").fetchone()
        if exists:
            self.recover_outreach(c)
            c.execute("""UPDATE presence_outreach SET state='unanswered' WHERE state='awaiting_response'
              AND send_key IN (SELECT send_key FROM proactive_sent WHERE
                julianday(checked_utc) <= julianday(?, 'unixepoch')-1)""",(now,))
            if c.execute("SELECT 1 FROM presence_outreach WHERE state IN ('awaiting_response','unanswered')").fetchone():
                self.last_block_reason = 'unanswered'
                return False
        return True

    def recover_outreach(self, c):
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='proactive_sent'").fetchone():
            return
        c.execute("""INSERT OR IGNORE INTO presence_outreach(send_key,state,response_ref)
            SELECT s.send_key,
              CASE WHEN EXISTS(SELECT 1 FROM presence_interaction i WHERE i.ledger_watermark>=s.message_id)
                THEN 'reengaged' ELSE 'awaiting_response' END,
              (SELECT i.event_id FROM presence_interaction i WHERE i.ledger_watermark>=s.message_id ORDER BY i.rowid LIMIT 1)
            FROM proactive_sent s""")

    def enable_proactive(self):
        self.assert_main()
        with self.connection() as c:
            # Enabling this capability is not permission to erase busy/mute.
            c.execute('UPDATE presence_control SET disabled=0 WHERE id=1')

    def refresh_cleanup_hooks(self):
        self.assert_main()
        from core.presence_cleanup import install
        with self.connection() as c:
            install(c)

    def cleanup_sources(self, conversation_id):
        self.assert_main()
        if isinstance(conversation_id,bool) or int(conversation_id)<=0:
            raise ValueError('invalid_cleanup_scope')
        from core.presence_cleanup import cleanup_sources
        try:
            with self.connection() as c:
                c.execute('BEGIN IMMEDIATE')
                return cleanup_sources(c,int(conversation_id))
        except Exception:
            self.failed = True
            raise

    def record_intent_source(self, c, send_key, source_ref, conversation_id):
        self.assert_main()
        c.execute('INSERT INTO presence_intent_owner VALUES(?,?)',(send_key,conversation_id))
        row = c.execute('''SELECT source_id FROM presence_opinion_revision WHERE conversation_id=?
            AND 'user_message:'||source_id||':'||policy_version=?''',(conversation_id,source_ref)).fetchone()
        if row:
            c.execute('INSERT INTO presence_intent_source VALUES(?,?,?)',(send_key,row[0],conversation_id))

    def social_snapshot(self, *, c=None, now=None):
        """One default user/character state across conversations; reads do not refill."""
        self.assert_main()
        now = self.now() if now is None else now
        if c is None:
            with self.connection() as conn:
                return self.social_snapshot(c=conn,now=now)
        projected_drive(0,now,now)
        c.execute('INSERT OR IGNORE INTO presence_social VALUES(1,?,?,?)',
                  (SOCIAL_POLICY.initial_drive,now,SOCIAL_POLICY.version))
        row = c.execute('SELECT * FROM presence_social WHERE id=1').fetchone()
        if row['policy_version']!=SOCIAL_POLICY.version:
            raise ValueError('unsupported_social_policy')
        return dict(drive=projected_drive(row['drive'],row['updated_at'],now),
                    baseline=SOCIAL_POLICY.baseline,policy_version=row['policy_version'])

    def evaluate_motivation(self, conversation_id, *, c=None, now=None):
        """A proposal is not permission; existing hard gates still precede delivery."""
        self.assert_main()
        now = self.now() if now is None else now
        if c is None:
            with self.connection() as conn:
                return self.evaluate_motivation(conversation_id,c=conn,now=now)
        candidate = self.intent(conversation_id,c=c,now=now)
        if candidate is None:
            return MotivationDecision('SILENT','attention_invalid' if self.last_block_reason=='attention_invalid' else 'no_candidate')
        try:
            social = self.social_snapshot(c=c,now=now)
            topic = self.intent_topic(candidate[3])
            attention = (1. if candidate[0]=='WELCOME' else next(
                x['score'] for x in self.attention_snapshot(conversation_id,c=c,now=now) if x['topic']==topic))
            result = assess_motivation(social['drive'],attention,candidate[1])
            return replace(result,candidate=candidate if result.outcome=='PROPOSE' else None)
        except ValueError:
            return MotivationDecision('SILENT','social_state_invalid')

    def motivated_intent(self, conversation_id, *, c=None, now=None):
        result = self.evaluate_motivation(conversation_id,c=c,now=now)
        reasons = ('low_social_drive','low_motivation','social_state_invalid','attention_invalid')
        if result.reason in reasons:
            self.last_block_reason = result.reason
        elif self.last_block_reason in reasons:
            self.last_block_reason = None
        return result.candidate

    def record_motivation(self, c, send_key, conversation_id, now):
        result = self.evaluate_motivation(conversation_id,c=c,now=now)
        if result.outcome!='PROPOSE':
            raise ValueError('motivation_no_longer_valid')
        c.execute('INSERT INTO presence_motivation_intent VALUES(?,?,?,?,?,?)',
                  (send_key,result.policy_version,result.reason,result.drive,result.attention,result.score))

    def consume_social(self, c, send_key, now):
        """In the original body transaction, including welcome; UNKNOWN is idempotent."""
        self.assert_main()
        if c.execute('SELECT 1 FROM presence_social_sent WHERE send_key=?',(send_key,)).fetchone():
            return
        state = self.social_snapshot(c=c,now=now)
        c.execute('INSERT INTO presence_social_sent VALUES(?)',(send_key,))
        c.execute('UPDATE presence_social SET drive=?,updated_at=? WHERE id=1',
                  (state['drive']*SOCIAL_POLICY.sent_factor,now))

    def attention_snapshot(self, conversation_id, *, c=None, now=None):
        """Lazily seed once; repeated reads only project decay, never refresh it."""
        self.assert_main()
        now = self.now() if now is None else now
        if c is None:
            with self.connection() as conn:
                return self.attention_snapshot(conversation_id,c=conn,now=now)
        cid = conversation_id if conversation_id is not None else 0
        # Validate even when no rows exist, before any seed is inserted.
        decayed_score(0,now,now)
        existing = c.execute('SELECT * FROM presence_attention WHERE conversation_id=?',(cid,)).fetchall()
        for row in existing:
            if row['policy_version']!=ATTENTION_POLICY.version:
                raise ValueError('unsupported_attention_policy')
            decayed_score(row['score'],row['updated_at'],now)
        for spec in self.topic_specs:
            c.execute('INSERT OR IGNORE INTO presence_attention(conversation_id,topic,score,updated_at,policy_version) VALUES(?,?,?,?,?)',
                      (cid,spec.topic,ATTENTION_POLICY.initial_score,now,ATTENTION_POLICY.version))
        return tuple(dict(topic=row['topic'],score=decayed_score(row['score'],row['updated_at'],now),
                          policy_version=row['policy_version'])
                     for row in c.execute('SELECT * FROM presence_attention WHERE conversation_id=? ORDER BY topic',(cid,))
                     if row['topic'] in self.topic_policies)

    def consume_attention(self, c, conversation_id, topic, send_key, now):
        """Exactly-once fatigue in the original body/ledger/quota transaction."""
        self.assert_main()
        if topic not in self.topic_policies:
            raise ValueError('unknown_attention_topic')
        if c.execute('SELECT 1 FROM presence_attention_sent WHERE send_key=?',(send_key,)).fetchone():
            return
        state = next(x for x in self.attention_snapshot(conversation_id,c=c,now=now) if x['topic']==topic)
        c.execute('INSERT INTO presence_attention_sent VALUES(?,?,?)',(send_key,conversation_id,topic))
        c.execute('UPDATE presence_attention SET score=?,updated_at=? WHERE conversation_id=? AND topic=?',
                  (state['score']*ATTENTION_POLICY.sent_factor,now,conversation_id,topic))

    def intent(self, conversation_id=None, *, now=None, c=None):
        """Select an attention candidate. This alone is NOT a motivation/permission."""
        self.assert_main()
        if c is None:
            with self.connection() as conn:
                return self.intent(conversation_id,now=now,c=conn)
        try:
            if self.last_block_reason=='attention_invalid':
                self.last_block_reason = None
            welcome = c.execute("SELECT state FROM presence_onboarding WHERE id='default:default:1'").fetchone()[0]
            if welcome == 'pending':
                return ('WELCOME','onboarding','default:default:1','你好呀，我是小悠。很高兴认识你。')
            snapshot = {item['topic']:item for item in self.topic_snapshot(c,conversation_id)}
            scores = {item['topic']:item['score'] for item in self.attention_snapshot(conversation_id,c=c,now=now)}
            # Highest decayed attention; semantic ID is a stable tie-breaker,
            # independent of the order of profile registration.
            for spec in sorted(self.topic_specs,key=lambda x:(-scores[x.topic],x.topic)):
                row = snapshot.get(spec.topic)
                if (not row or scores[spec.topic]<ATTENTION_POLICY.minimum_score
                        or self.topic_paused(c,conversation_id,spec.topic)):
                    continue
                if row.get('evidence_source_id'):
                    return ('SHARE_INTEREST','character_preference',row['source_ref'],
                            f'关于{spec.label}，我现在的想法是：'+row['stance']+'。')
                text = (spec.opening if row['stage']==0 else
                        f'关于{spec.label}，我的想法是：'+row['stance']+'。')
                return ('SHARE_INTEREST','character_preference',
                        row['source_ref']+':stage:'+str(row['stage']),text)
            return None
        except ValueError:
            # Clock rollback/corrupt policy cannot refill or choose a topic.
            self.last_block_reason = 'attention_invalid'
            return None

    def intent_topic(self, text):
        """Known deterministic bodies only; mixed/unknown topics fail closed."""
        topics = topics_in(text)
        if len(topics)==1:
            topic = next(iter(topics))
            if topic in self.topic_policies:
                return topic
        return None

    def topic_snapshot(self, c=None, conversation_id=None):
        """Immutable, filtered data shared by ordinary replies and the planner.

        Profile thoughts are not user agreement, observations or lived events.
        No model output is imported as an opinion or allowed to revoke a boundary.
        """
        if c is None:
            with self.connection() as conn:
                return self.topic_snapshot(conn,conversation_id)
        denied = {r['topic'] for r in self.blocked_topics(c)}
        if self.failed or 'unknown' in denied:
            return ()
        result = tuple(dict(topic=r['topic'], stance=r['stance'], reason=r['reason'],
                          source_ref=r['source_ref'], stage=r['stage'],
                          world='character', epistemic_type='thought')
                     for r in c.execute('SELECT * FROM presence_topic ORDER BY topic')
                     if r['topic'] not in denied and r['topic'] in self.topic_policies)
        revisions = self.valid_opinion_revisions(c,conversation_id)
        latest = {}
        for revision in revisions:
            latest.setdefault(revision['topic'],revision)
        result = tuple({**item, 'stance':latest[item['topic']]['stance'],
                        'reason':latest[item['topic']]['reason'],
                        'source_ref':'user_message:'+str(latest[item['topic']]['source_id'])+':'+latest[item['topic']]['policy_version'],
                        'evidence_source_id':latest[item['topic']]['source_id'], 'evidence_type':'user_stated_fact',
                        'updated_at':latest[item['topic']]['created_at']}
                       if item['topic'] in latest else item for item in result)
        return result

    def valid_opinion_revisions(self,c,conversation_id):
        from core.epistemic import source_current,source_digest
        revisions = c.execute('''SELECT r.*,m.content,m.created_at FROM presence_opinion_revision r
            JOIN messages m ON m.id=r.source_id AND m.role='user' AND m.conversation_id=r.conversation_id
            WHERE r.conversation_id=? ORDER BY r.source_id DESC''',(conversation_id,)).fetchall()
        valid=[]
        for revision in revisions:
            spec=self.topic_policies.get(revision['topic'])
            rule=spec.evidence(revision['content']) if spec else None
            if (rule is not None and (rule.stance,rule.reason,rule.version)==(revision['stance'],revision['reason'],revision['policy_version'])
                    and source_current(c,revision['source_id'],source_digest(revision),conversation_id,claim=rule.statement)):
                valid.append(revision)
        return valid

    def advance_topic(self, c, source_ref, topic=None):
        """Consume only a frozen stage, inside the original delivery transaction."""
        self.assert_main()
        if topic is not None:
            if topic not in self.topic_policies:
                raise ValueError('unknown_topic')
            c.execute('UPDATE presence_topic SET stage=1 WHERE stage=0 AND topic=?',(topic,))
            return
        c.execute("""UPDATE presence_topic SET stage=1 WHERE stage=0
            AND source_ref||':stage:0'=?""", (source_ref,))

    def validate_intent(self, c, key, revision, text, now):
        if not self.allows_proactive(c,now,revision,topics_in(text)):
            return False
        row = c.execute('SELECT * FROM presence_intent WHERE send_key=?',(key,)).fetchone()
        target = c.execute('SELECT target_conversation_id FROM pending_actions WHERE id=?',
                           (row['action_id'],)).fetchone() if row else None
        current = self.motivated_intent(target[0],now=now,c=c) if target else None
        motive = c.execute('SELECT policy_version FROM presence_motivation_intent WHERE send_key=?',(key,)).fetchone()
        if motive and motive[0]!=SOCIAL_POLICY.version:
            return False
        if row and row['kind']!='WELCOME':
            topic = c.execute('SELECT topic FROM presence_intent_topic WHERE send_key=?',(key,)).fetchone()
            if topic and topic[0]!=self.intent_topic(text):
                return False
        return bool(row and current and row['text']==text and row['revision']==revision
                    and current[2]==row['source_ref'] and text==current[3])

    def resume(self, *, clear_boundaries=False):
        self.assert_main()
        with self.connection() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('UPDATE presence_control SET disabled=0,busy_until=0,mute_until=0,revision=revision+1 WHERE id=1')
            if clear_boundaries:
                c.execute('UPDATE presence_boundary SET revoked=1 WHERE revoked=0')
            c.execute('INSERT INTO presence_event VALUES(?,?,?)',
                      (uuid.uuid4().hex,'user_ui_revoke','{"clear_boundaries":'+str(bool(clear_boundaries)).lower()+'}'))
        # A failed persistence barrier requires restart/recovery, not a UI bypass.
