"""Durable topic lifecycle and pure classification of proactive decisions."""
from dataclasses import dataclass
import re

from core.epistemic import source_current, source_digest
from core.topic_policy import TOPIC_ALIASES, topics_in

TOPIC_FIELDS = {
    'lifecycle': "TEXT NOT NULL DEFAULT ''",
    'lifecycle_source': 'INTEGER',
    'lifecycle_digest': "TEXT NOT NULL DEFAULT ''",
    'opened_at': 'REAL',
    'lifecycle_at': 'REAL',
    'feedback': "TEXT NOT NULL DEFAULT ''",
    'rejection_reason': "TEXT NOT NULL DEFAULT ''",
}
CONTEXTUAL = ('interaction_start', 'interaction_continue', 'interaction_opinion')
LABELS = {'study': '学习', 'cake': '蛋糕'}


def initialize(c):
    existing = {r['name'] for r in c.execute('PRAGMA table_info(presence_attention)')}
    for name, declaration in TOPIC_FIELDS.items():
        if name not in existing:
            c.execute(f'ALTER TABLE presence_attention ADD COLUMN {name} {declaration}')


def lifecycle_rows(c, cid):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='presence_attention'").fetchone():
        return {}
    return {r['topic']: dict(r) for r in c.execute(
        "SELECT * FROM presence_attention WHERE conversation_id=? AND lifecycle<>''", (cid,))}


def lifecycle_valid(c, row):
    return source_current(c, row['lifecycle_source'], row['lifecycle_digest'], row['conversation_id'])


def wants_activity_goal(text):
    return bool(re.search(r'^(?:我想看|我想听|你可以|要不|不如)?你?(?:自己|自主)(?:选|挑|想|定)(?:一个|个|一件)?(?:活动|目标|想做的事)',text.strip()))


def feedback_kind(text, rejected=False):
    if rejected:
        return 'REJECTED'
    if re.search(r'^(?:换个话题|聊点别的|说点别的|不聊这个了)', text):
        return 'TOPIC_SWITCHED'
    if re.search(r'^(?:没兴趣|不太想聊|兴趣不大|一般般|先不聊)', text):
        return 'DISINTERESTED'
    if re.search(r'^(?:有意思|挺有意思|我喜欢这个话题|继续聊|我想继续聊|想多听一点)', text):
        return 'POSITIVE'
    return 'NEUTRAL'


def record_input(c, source, controls, stamp):
    cid, sid = source['conversation_id'], source['id']
    text = source['content'].strip()
    if source['image_path'] or not text:
        return
    # Topic commands are matched against unquoted user text. Boundary parsing
    # stays authoritative, including unknown and global controls.
    unquoted = re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"', '', text)
    from core.topic_attention import ATTENTION_POLICY
    from time_context import parse_timestamp
    when = parse_timestamp(source['created_at'])
    lifecycle_stamp = when.timestamp() if when else stamp
    topics = TOPIC_ALIASES.keys()
    named = topics_in(unquoted)
    for item in named:
        c.execute('''INSERT OR IGNORE INTO presence_attention
            (conversation_id,topic,score,updated_at,policy_version) VALUES(?,?,?,?,?)''',
            (cid,item,ATTENTION_POLICY.initial_score,stamp,ATTENTION_POLICY.version))
    rejected = {x.topic for x in controls if x.kind in ('stop_current', 'long_term')}
    feedback = feedback_kind(unquoted, bool(rejected))
    old = lifecycle_rows(c, cid)
    active = [t for t,r in old.items() if r['lifecycle']=='OPEN' and lifecycle_valid(c,r)]
    topic = next(iter(named)) if len(named)==1 else active[0] if not named and len(active)==1 else None
    targets = {}
    if rejected:
        for target in rejected & topics:
            targets[target] = ('REJECTED', 'explicit_user_boundary')
    elif controls:
        return
    elif feedback=='TOPIC_SWITCHED':
        targets.update({t: ('PAUSED','') for t in active if not named or t not in named})
        if named and topic and old.get(topic,{}).get('lifecycle') not in ('RESOLVED','REJECTED'):
            targets[topic] = ('OPEN','')
    elif topic:
        if re.search(r'^(?:这(?:个|件)?(?:话题|事)?(?:已经)?(?:聊完|解决|结束)了|(?:这|该).{0,16}(?:聊完|解决)了|(?:蛋糕|学习|作业|考试).{0,12}(?:就聊到这|聊完了|已经解决))', unquoted):
            targets[topic] = ('RESOLVED','')
        elif feedback=='DISINTERESTED' or re.search(r'^(?:这个话题先放一放|先暂停这个话题)',unquoted):
            targets[topic] = ('PAUSED','')
        elif named or feedback=='POSITIVE':
            previous = old.get(topic,{}).get('lifecycle')
            reopen = re.search(r'^(?:重新聊|继续聊|我想继续聊|我们聊聊)', unquoted)
            if previous not in ('REJECTED','RESOLVED','PAUSED') or (previous!='REJECTED' and reopen):
                targets[topic] = ('OPEN','')
    for target,(state,reason) in targets.items():
        c.execute("""UPDATE presence_attention SET lifecycle=?,lifecycle_source=?,lifecycle_digest=?,
            opened_at=COALESCE(opened_at,?),lifecycle_at=?,feedback=?,rejection_reason=?
            WHERE conversation_id=? AND topic=?""",
            (state,sid,source_digest(source),lifecycle_stamp,lifecycle_stamp,feedback,reason,cid,target))


def receipt_feedback(c, cid, sid, text, controls):
    """Attribute at most one response to the last committed contextual outreach."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='autonomy_receipt'").fetchone():
        return
    row = c.execute("""SELECT s.send_key,t.basis FROM proactive_sent s
        JOIN autonomy_receipt r ON r.send_key=s.send_key
        JOIN autonomy_thought t ON t.id=r.thought_id
        WHERE s.conversation_id=? AND s.message_id<? AND t.kind IN
        ('interaction_start','interaction_continue','interaction_opinion')
        AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.conversation_id=s.conversation_id
        AND m.id>s.message_id AND m.id<? AND m.role='user')
        ORDER BY s.message_id DESC LIMIT 1""",(cid,sid,sid)).fetchone()
    if row:
        topic = row['basis'].split('：',1)[0]
        rejected = any(x.kind in ('stop_current','long_term') and x.topic in (topic,'unknown') for x in controls)
        c.execute('INSERT OR IGNORE INTO presence_topic_feedback VALUES(?,?,?,?,?)',
                  (row['send_key'],sid,cid,topic,feedback_kind(text,rejected)))


def add_candidate(c, autonomy, cid, source, stamp):
    if not source or source['image_path']:
        return
    from time_context import parse_timestamp
    when = parse_timestamp(source['created_at'])
    if not when or not 0<=stamp-when.timestamp()<86400:
        return
    due = when.timestamp()+300
    rows = lifecycle_rows(c,cid)
    current = [r for r in rows.values() if r['lifecycle_source']==source['id'] and lifecycle_valid(c,r)]
    for row in current:
        topic = row['topic']
        kind, target, strength = None, topic, .77
        if row['lifecycle']=='RESOLVED':
            # Only pivot to a different, recently discussed and still open topic.
            choices = [r for r in rows.values() if r['topic']!=topic and r['lifecycle']=='OPEN'
                       and 0<=stamp-r['lifecycle_at']<86400 and lifecycle_valid(c,r)]
            if choices:
                target = max(choices,key=lambda r:r['lifecycle_at'])['topic']
                kind = 'interaction_start'
        elif row['lifecycle']=='OPEN' and row['feedback']=='POSITIVE':
            kind = 'interaction_continue'
            strength = .85
        elif row['lifecycle']=='OPEN' and re.search(r'^(?:我不同意|我更看重|我倒觉得)',source['content']):
            kind = 'interaction_opinion'
        if kind:
            basis = f'{target}：{LABELS[target]}'
            autonomy.add(c,f'{kind}:{source["id"]}:{target}',cid,source['id'],kind,
                         basis,stamp,due,strength,7200)


def candidate_adjustment(c, row, stamp):
    """Return a score adjustment, or None when a source cannot be continued."""
    kind = row['kind']
    if kind not in (*CONTEXTUAL,'topic_continue','shared_memory'):
        return 0
    rows = lifecycle_rows(c,row['cid'])
    if kind in CONTEXTUAL:
        topic = row['basis'].split('：',1)[0]
        state = rows.get(topic)
        if not state or state['lifecycle']!='OPEN' or not lifecycle_valid(c,state):
            return None
        source = c.execute("SELECT * FROM messages WHERE id=? AND conversation_id=? AND role='user'",
                           (row['source'],row['cid'])).fetchone()
        if not source or not source_current(c,row['source'],row['source_digest'],row['cid']):
            return None
        if c.execute("SELECT 1 FROM messages WHERE conversation_id=? AND role='user' AND id>?",
                     (row['cid'],row['source'])).fetchone():
            return None
        recent = c.execute("""SELECT f.kind,s.checked_utc FROM presence_topic_feedback f
            JOIN proactive_sent s ON s.send_key=f.send_key JOIN messages m ON m.id=f.source_id
            WHERE f.conversation_id=? AND f.topic=? ORDER BY f.source_id DESC LIMIT 1""",
            (row['cid'],topic)).fetchone()
        from time_context import parse_timestamp
        if recent:
            when = parse_timestamp(recent['checked_utc'])
            if when and 0<=stamp-when.timestamp()<86400:
                return {'POSITIVE': .07, 'DISINTERESTED': -.15, 'TOPIC_SWITCHED': -.12,
                        'REJECTED': -.25}.get(recent['kind'],0)
        missed = c.execute('''SELECT s.checked_utc FROM proactive_sent s
            JOIN autonomy_receipt r ON r.send_key=s.send_key JOIN autonomy_thought t ON t.id=r.thought_id
            WHERE s.conversation_id=? AND t.basis=? AND NOT EXISTS(
                SELECT 1 FROM messages m WHERE m.conversation_id=s.conversation_id
                AND m.id>s.message_id AND m.role='user')
            ORDER BY s.message_id DESC LIMIT 1''',(row['cid'],row['basis'])).fetchone()
        ignored_at = parse_timestamp(missed['checked_utc']) if missed else None
        return -.12 if ignored_at and stamp-ignored_at.timestamp()>=7200 else 0
    named = topics_in(row['basis'])
    closed = [r for r in rows.values() if r['lifecycle'] in ('RESOLVED','PAUSED','REJECTED')]
    if any(r['topic'] in named or r['lifecycle_source']==row['source'] for r in closed):
        return None
    return 0


def topic_source(c, thought):
    """Resolve the topic anchor separately from the event that triggered it."""
    if thought['kind'] not in CONTEXTUAL:
        return None
    topic = thought['basis'].split('：',1)[0]
    row = lifecycle_rows(c,thought['cid']).get(topic)
    if row and lifecycle_valid(c,row):
        return c.execute("SELECT * FROM messages WHERE id=?",(row['lifecycle_source'],)).fetchone()
    return None


def expression_issue(text, history, kind):
    if kind not in CONTEXTUAL:
        return ''
    user_text = ' '.join(r['content'] for r in history if r.get('role')=='user')
    if re.search(r'清淡|少糖|不太甜|不想用厚奶油',user_text):
        for question in re.findall(r'[^。！？!?\n]+[？?]',text):
            if re.search(r'(?:更|比较|平时|你)(?:[^，。！？]{0,8})(?:喜欢|偏好|爱吃).{0,18}(?:甜|咸|淡)|(?:该选|要选|喜欢).{0,8}清淡.{0,4}(?:吗|么|[？?])',question):
                return 'repeated_expression'
    if kind=='interaction_opinion' and re.search(r'按你说的来|都听你的|你说什么都对|外观随便',text):
        if not re.search(r'因为|主要是|理由是|比起|代价|取舍',text):
            return 'unreasoned_agreement'
    return ''


@dataclass(frozen=True)
class Decision:
    behavior: str
    reason: str
    candidate: dict | None = None
    due: float | None = None


def classify_decision(candidate, reason, due):
    if not candidate:
        return Decision('DEFER' if due is not None or reason in ('unanswered','night_mode') else 'SILENCE',reason,due=due)
    kind = candidate['kind']
    behavior = {'virtual_world_share':'SHARE_ACTIVITY', 'interaction_opinion':'EXPRESS_OPINION',
                'interaction_start':'START_TOPIC','FIRST_MEETING':'START_TOPIC',
                'EMPTY_CHAT_OPENING':'START_TOPIC'}.get(kind,'CONTINUE_TOPIC')
    return Decision(behavior,reason,candidate,due)
