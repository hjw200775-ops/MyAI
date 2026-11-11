"""Main-thread coordinator. Workers generate text and enqueue immutable results.

No worker reads widgets, chooses a new provider, writes messages or completes
actions. All application events and final delivery are ordered by the UI thread.
"""
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import json
import queue
from core.worker_mailbox import CloseableQueue
import re
import sqlite3
import threading

from companion_loop import CompanionLoop, ActionCandidate
from context import default_context_builder
from core.proactive_delivery import DeliveryBlocked, UnknownCommit
from core.proactive_status import ProactiveStatus, pause_status, delivery_status
from core.proactive_generation import acceptable, generate
from proactive_timeline import ProactiveTimelineService, ReviewDecision
from time_context import TemporalContext, elapsed, parse_timestamp
from user_activity import ActivityState


@dataclass(frozen=True)
class UIState:
    text: str = ''
    visible: bool = False
    background: bool = False


@dataclass(frozen=True)
class Source:
    message_id: int
    text: str
    timestamp: str

    @property
    def digest(self):
        return hashlib.sha256((self.text+'\0'+self.timestamp).encode()).hexdigest()


@dataclass(frozen=True)
class Request:
    ticket: object
    controller_epoch: int
    provider: object
    provider_config: object
    provider_version: int
    source: Source
    global_user_id: int
    memory_refs: tuple
    cancelled: threading.Event
    boundary_revision: int = 0
    boundaries: tuple = ()
    thought_id: int = 0
    world_event_id: int | None = None


@dataclass(frozen=True)
class Generated:
    request: Request
    text: str
    error: str = ''
    proof: object = None


@dataclass(frozen=True)
class ProactiveMessageEvent:
    conversation_id: int
    message_id: int


def explicit_plan(text):
    if not isinstance(text, str) or len(text) > 1200:
        return False
    if any(cue in text for cue in ('不要提醒', '别提醒', '不要主动', '别主动', '不用提醒',
                                    '不想聊', '别问', '不要再问', '抑郁', '孤独', '疾病')):
        return False
    return (any(cue in text for cue in ('今天', '明天', '今晚', '本周', '准备', '打算', '计划'))
            and any(cue in text for cue in ('面试', '考试', '开会', '旅行', '项目', '学习', '比赛', '演讲')))


def related_memory(content, source):
    # Relevance is lexical and bounded; no psychological inference.
    def tokens(value):
        return set(re.findall(r'[a-zA-Z]{3,}|[\u4e00-\u9fff]{2}', value))
    # Chinese bigrams instead of collecting entire phrases as one token.
    def grams(value):
        return {value[n:n+2] for n in range(len(value)-1)
                if all('\u4e00' <= c <= '\u9fff' for c in value[n:n+2])}
    return bool((tokens(content.lower()) | grams(content)) & (tokens(source.lower()) | grams(source)))


class ActiveCompanion:
    def __init__(self, controller, delivery, read_ui, activity, fullscreen, *,
                 thread_factory=None, provider_getter=None, loop=None, dry_run=False):
        self.controller, self.delivery = controller, delivery
        self.started_with_history = bool(delivery.had_history)
        self.read_ui, self.activity, self.fullscreen = read_ui, activity, fullscreen
        raw_factory = thread_factory or controller._thread_factory
        self.thread_factory = lambda **kw: controller.worker_budget.thread(raw_factory, **kw)
        from llm import get_text_provider_snapshot, get_text_provider_version
        self.provider_version_getter = get_text_provider_version
        if provider_getter is None:
            from llm import get_default_provider
            provider_getter = get_default_provider
            self.provider_snapshot = get_text_provider_snapshot
        else:
            self.provider_snapshot = lambda: (provider_getter(), self.provider_version_getter())
        self.provider_getter = provider_getter
        self.thread = threading.get_ident()
        self.loop = loop or CompanionLoop()
        clock = type('RawClock', (), {'now': lambda _s: self.delivery.now().astimezone()})()
        self.timeline = ProactiveTimelineService(clock, delivery.transaction)
        self.loop.timeline = self.timeline
        self.queue = CloseableQueue()
        self.inflight = None
        self.notifications = {mid:ProactiveMessageEvent(cid,mid) for mid,cid in delivery.recovered_messages.items()}
        delivery.recovered_messages.clear()
        self.attempts = {}
        self.provider_fault = None
        self.closed = False
        self.cleanup_required = True
        self.dry_run = dry_run
        self.next_tick = delivery.monotonic()+self.loop.config.tick_seconds
        self.next_heartbeat = delivery.monotonic()
        self.status = controller.proactive_status or '等待合适的时机'
        controller.proactive_delivery = delivery
        controller.proactive_runtime = self
        controller.companion_loop = self.loop
        self.controller.presence.now = lambda: self.delivery.now().timestamp()
        self.controller.presence.refresh_cleanup_hooks()
        self.cancel_pending()
        self.sync_enabled()

    @property
    def status(self):
        return self.status_info.text

    @status.setter
    def status(self, text):
        self.status_info = ProactiveStatus('activity',text,False)

    def _pause(self, code, until=None):
        self.status_info = pause_status(code,until)

    def _presence_pause(self):
        repo = self.controller.presence
        self._pause(repo.last_block_reason or 'policy_blocked',repo.last_block_until)

    def _failure_status(self, exc):
        if isinstance(exc,DeliveryBlocked):
            reason = str(exc)
            # Phase 1 uses this guard name even after a first send in the
            # current process. Do not describe that as an actual restart.
            if reason=='restart_cooldown' and not self.started_with_history:
                reason='cooldown'
            self.status_info = delivery_status(reason)
        elif isinstance(exc,sqlite3.Error):
            self._pause('database_busy')
        else:
            self._pause('unexpected_error')

    def assert_main(self):
        self.delivery.assert_thread()
        if threading.get_ident() != self.thread:
            raise DeliveryBlocked('main_thread_required')

    def sync_enabled(self):
        self.assert_main()
        allowed = (self.controller.proactive_enabled and self.controller.companion.proactive_enabled
                   and self.controller.user_settings.proactive_notice_seen and not self.closed)
        if self.delivery.enabled != allowed:
            self.delivery.set_enabled(allowed)

    def cancel_pending(self):
        self.assert_main()
        if self.inflight:
            self.inflight.cancelled.set()
        self.cleanup_required = True
        try:
            with self.delivery.transaction() as conn:
                conn.execute("UPDATE pending_actions SET status='cancelled',reviewed_ready=0 WHERE candidate_key IS NOT NULL AND status IN ('pending','deferred')")
            self.cleanup_required = False
        except sqlite3.Error:
            # Version rejection is immediate even while another writer holds DB.
            pass

    def _snapshot(self):
        now = self.delivery.now().astimezone()
        try:
            ui = self.read_ui()
            state = self.activity.read(now)
            full = self.fullscreen.read()
        except Exception:
            return now, ActivityState(), False
        background = (ui.background and self.controller.user_settings.background_enabled
                      and self.controller.user_settings.background_proactive_enabled)
        visible = background if ui.background else ui.visible
        if self.controller.user_settings.presence_enabled:
            valid = (visible and not ui.text.strip() and not self.controller.selected_image_path
                     and not self.controller.request_in_progress)
            quiet = now.hour >= 22 or now.hour < 5
            return now, state, valid and not quiet
        valid = (visible and not ui.text.strip() and not self.controller.selected_image_path
                 and not self.controller.request_in_progress and state.available
                 and not state.busy and not state.user_active and full is False)
        quiet = now.hour >= 22 or now.hour < 5
        return now, state, valid and not quiet

    def _facts(self, conn, now):
        cid = self.controller.conversation_id
        effective = "role='user' AND (TRIM(content)<>'' OR COALESCE(image_path,'')<>'')"
        global_row = conn.execute(f'SELECT id,created_at FROM messages WHERE {effective} ORDER BY id DESC LIMIT 1').fetchone()
        local_row = conn.execute(f'SELECT * FROM messages WHERE conversation_id=? AND {effective} ORDER BY id DESC LIMIT 1', (cid,)).fetchone()
        last = parse_timestamp(global_row['created_at']) if global_row else None
        local_time = parse_timestamp(local_row['created_at']) if local_row else None
        temporal = TemporalContext(now, last, elapsed(now,last), elapsed(now,local_time), now, 0)
        source = None
        if local_row and not local_row['image_path'] and explicit_plan(local_row['content']):
            if local_time is not None and 0 <= (now-local_time).total_seconds() <= 7*86400:
                source = Source(local_row['id'], local_row['content'], local_row['created_at'])
        return temporal, source, global_row['id'] if global_row else 0

    def _memories(self, conn, source, now):
        refs = []
        for row in conn.execute("SELECT * FROM memories WHERE retention_status='active' AND retention_category NOT IN ('inferred_trait_or_value','sensitive_inference') ORDER BY id DESC"):
            from core.epistemic import memory_current
            if not memory_current(conn,row):
                continue
            expiry = parse_timestamp(row['expires_at'])
            if row['expires_at'] is not None and (expiry is None or now >= expiry):
                continue
            if related_memory(row['content'], source.text):
                refs.append((row['id'], row['content'], row['expires_at'], row['retention_category']))
            if len(refs) == 3:
                break
        return tuple(refs)

    def _validate(self, conn, request, text, proof=None):
        from core.proactive_policy import matches
        from core.character_state import current,reply_issue
        if reply_issue(text,current(conn)):return False
        repo = self.controller.presence
        if not matches(proof,text,repo.state(conn)['revision']) or request.boundary_revision != repo.state(conn)['revision']:
            return False
        if repo.control_block_reason(conn,self.delivery.now().timestamp())[0]:
            return False
        if any(r['topic']=='unknown' or r['topic'] in proof.topics for r in repo.blocked_topics(conn)):
            return False
        now = self.delivery.now().astimezone()
        temporal, source, global_id = self._facts(conn, now)
        action = conn.execute('SELECT * FROM pending_actions WHERE id=?', (request.ticket.action_id,)).fetchone()
        if (not action or action['target_conversation_id'] != request.ticket.conversation_id
                or not source or source != request.source or global_id != request.global_user_id
                or self._memories(conn, source, now) != request.memory_refs):
            return False
        if conn.execute('SELECT 1 FROM conversations WHERE id=?', (request.ticket.conversation_id,)).fetchone() is None:
            return False
        recent = [row[0] for row in conn.execute('SELECT m.content FROM proactive_sent s JOIN messages m ON m.id=s.message_id ORDER BY s.rowid DESC LIMIT 20')]
        return acceptable(text, recent)

    def _request_current(self, request):
        return self._boundary_bridge() and not (self.closed or request.cancelled.is_set() or self.cleanup_required
                or not self.controller.proactive_enabled or not self.controller.companion.proactive_enabled
                or not self.controller.user_settings.proactive_notice_seen
                or request.controller_epoch != self.controller.proactive_epoch
                or request.ticket.conversation_id != self.controller.conversation_id
                or request.provider is not self.provider_getter()
                or request.provider_version != self.provider_version_getter()
                or request.provider_config != getattr(request.provider, 'config', None))

    def _final_review(self, request):
        if not self._request_current(request):
            return False
        now, activity, safe = self._snapshot()
        if not safe:
            return False
        with self.delivery.connection() as conn:
            temporal, source, _ = self._facts(conn, now)
        action = self.timeline.get(request.ticket.action_id)
        return bool(source == request.source and action and
                    self.loop.reviewer.decide(action, temporal, activity, now) == 'APPROVE')

    def _defer(self, action, seconds=600):
        now = self.delivery.now().astimezone()
        expiry = parse_timestamp(action['expires_at'])
        earliest = parse_timestamp(action['earliest_at'])
        later = max(now+timedelta(seconds=seconds), earliest+timedelta(seconds=1)) if earliest else None
        if expiry and later and later < expiry:
            self.timeline.defer(action['id'], later)
            self.next_tick = min(self.next_tick, self.delivery.monotonic()+seconds)
        else:
            self.timeline.cancel(action['id'])

    def evaluate(self):
        self.assert_main()
        if self.closed:
            return
        self.next_tick = self.delivery.monotonic()+self.loop.config.tick_seconds
        try:
            if self.cleanup_required:
                self.cancel_pending()
            self.sync_enabled()
            if not self.delivery.enabled or self.cleanup_required:
                error = getattr(self.controller.settings_service,'load_error',None)
                if error:
                    self.status_info = ProactiveStatus('settings_error',error)
                elif not self.controller.user_settings.proactive_notice_seen:
                    self._pause('notice')
                else:
                    self._pause('cleanup' if self.cleanup_required else 'disabled')
                return
            self.delivery.preflight()
            if not self._boundary_bridge():
                self._presence_pause()
                return
            self.status = '等待合适的交流动机'
            if self.controller.user_settings.presence_enabled:
                self._evaluate_presence()
                return
            if self.provider_fault is not None:
                provider = self.provider_getter()
                if self.provider_fault == (provider, getattr(provider,'config',None)):
                    self._pause('provider_fault')
                    return
                self.provider_fault = None
            self.timeline.expire()
            now, activity, safe = self._snapshot()
            with self.delivery.connection() as conn:
                temporal, source, global_id = self._facts(conn, now)
            # Read global cooldown before any model request; never use _cooling.
            due = self.timeline.list_due_actions()
            for action in due:
                if self.inflight:
                    break
                if action['target_conversation_id'] != self.controller.conversation_id or not source:
                    if action['candidate_key'] is not None:
                        self.timeline.cancel(action['id'])
                    continue
                payload = json.loads(action['payload'])
                if payload.get('source_digest') != source.digest or payload.get('source_id') != source.message_id:
                    self.timeline.cancel(action['id'])
                    continue
                outcome = self.loop.reviewer.decide(action, temporal, activity, now)
                if outcome in ('CANCEL','EXPIRE'):
                    self.timeline.cancel(action['id'])
                    continue
                if outcome != 'APPROVE' or not safe:
                    self._defer(action)
                    continue
                review = self.timeline.review(action['id'], temporal, lambda row, ctx: ReviewDecision('eligible'))
                if review is None:
                    continue
                if self.attempts.get(action['id'],0) >= 3:
                    self.timeline.cancel(action['id'])
                    continue
                self._start(action, source, global_id, temporal)
            if self.inflight or not source or not safe:
                return
            if temporal.idle_duration is None or temporal.idle_duration < self.loop.config.quiet_chat_seconds:
                return
            # Concrete user plans supplement the existing deterministic engine;
            # default neutral affect and mere passage of time are insufficient.
            candidate = self.loop.engine.decide(temporal, activity, self.loop.affect.get(), now)
            candidate = candidate or ActionCandidate('plan_followup','explicit_user_plan')
            key = f'{self.controller.conversation_id}:{candidate.action_type}:message:{source.message_id}'
            with self.delivery.connection() as conn:
                old = conn.execute('SELECT status,updated_at FROM pending_actions WHERE candidate_key=? ORDER BY id DESC LIMIT 1',(key,)).fetchone()
                if old and (old['status'] in ('pending','deferred','completed') or
                            elapsed(now,old['updated_at']) is None or elapsed(now,old['updated_at']) < 7200):
                    return
            aid = self.timeline.create(candidate.action_type, 'explicit_user_plan',
                now+timedelta(seconds=self.loop.config.delay_seconds),
                now+timedelta(seconds=self.loop.config.expiry_seconds),
                created_reason=candidate.reason,
                payload={'source':'active_companion','source_id':source.message_id,'source_digest':source.digest},
                target_conversation_id=self.controller.conversation_id, candidate_key=key)
            self.delivery.ticket(aid,self.controller.conversation_id)  # Anchor monotonic TTL at creation.
            self.status = '已有相关计划，等待合适的时机'
        except Exception as exc:
            self._failure_status(exc)

    def _boundary_bridge(self):
        repo = self.controller.presence
        repo.last_block_reason = None
        repo.last_block_until = None
        if repo.failed:
            repo.last_block_reason = 'presence_storage_failed'
            return False
        with repo.connection() as c:
            now = self.delivery.now().timestamp()
            reason, until = repo.control_block_reason(c,now)
            if reason:
                repo.last_block_reason, repo.last_block_until = reason, until
                return False
            # Once Presence has been used, disabling its planner must not
            # restore an old sender that bypasses the outstanding reply slot.
            if self.controller.user_settings.presence_enabled:
                from core.presence import topics_in
                # Hard controls and the recoverable unanswered slot precede
                # motivation. Even a silent planner must reconcile that slot.
                # An empty topic set is preflight only; the actual selected
                # body is checked below and again in the delivery transaction.
                if not repo.allows_proactive(c,now,topic_ids=frozenset()):
                    return False
                intent = repo.motivated_intent(self.controller.conversation_id,now=now,c=c)
                if intent is None:
                    if repo.last_block_reason in ('attention_invalid','low_social_drive','low_motivation','social_state_invalid'):
                        return False
                    snapshot = repo.topic_snapshot(c,self.controller.conversation_id)
                    repo.last_block_reason = ('topic_boundary' if not snapshot else
                        'topic_feedback' if all(repo.topic_paused(c,self.controller.conversation_id,x['topic'])
                                                for x in snapshot) else 'low_attention')
                    return False
                return repo.allows_proactive(c,now,topic_ids=topics_in(intent[3]))
            if repo.blocked_topics(c):
                repo.last_block_reason = 'topic_boundary'
                return False
            if c.execute('SELECT 1 FROM presence_intent LIMIT 1').fetchone():
                return repo.allows_proactive(c,now)
            return True

    def _evaluate_presence(self):
        """No model calls. Original timeline/ticket/commit owns reliable delivery."""
        repo = self.controller.presence
        now, _, safe = self._snapshot()
        if not safe:
            try:
                ui = self.read_ui()
                code = ('quiet_hours' if now.hour>=22 or now.hour<5 else
                        'window_hidden' if not ui.visible else
                        'reply_in_progress' if self.controller.request_in_progress else
                        'draft' if ui.text.strip() or self.controller.selected_image_path else 'policy_blocked')
                self._pause(code)
            except Exception:
                self._pause('policy_blocked')
            return
        if self.inflight:
            return
        intent = repo.motivated_intent(self.controller.conversation_id,now=now.timestamp())
        if intent is None:
            self._boundary_bridge()
            self._presence_pause()
            return
        with repo.connection() as c:
            from core.presence import topics_in
            if not repo.allows_proactive(c,now.timestamp(),topic_ids=topics_in(intent[3])):
                self._presence_pause()
                return
        kind, source_kind, source_ref, text = intent
        revision = repo.revision()
        epoch = self.controller.proactive_epoch
        cid = self.controller.conversation_id
        provider, provider_version = self.provider_snapshot()
        if self.controller.user_settings.presence_shadow_mode or self.dry_run:
            self._pause('preview')
            return
        candidate_key = f'presence:{cid}:{kind}:{revision}:{source_ref}'
        with repo.connection() as c:
            old = c.execute('SELECT * FROM pending_actions WHERE candidate_key=? ORDER BY id DESC LIMIT 1',
                            (candidate_key,)).fetchone()
        if old and old['status'] == 'completed':
            return
        if not old or old['status'] in ('expired','cancelled'):
            aid = self.timeline.create(kind,source_ref,now+timedelta(seconds=2),now+timedelta(hours=2),
                payload={'source_kind':source_kind,'source_ref':source_ref,'revision':revision},
                target_conversation_id=cid,candidate_key=candidate_key)
            ticket = self.delivery.ticket(aid,cid)
            with repo.connection() as c:
                c.execute('INSERT INTO presence_intent VALUES(?,?,?,?,?,?,?)',
                          (ticket.send_key,kind,source_kind,source_ref,text,revision,aid))
                repo.record_intent_source(c,ticket.send_key,source_ref,cid)
                repo.record_motivation(c,ticket.send_key,cid,now.timestamp())
                if kind!='WELCOME':
                    topic = repo.intent_topic(text)
                    if topic is None:
                        raise ValueError('ambiguous_intent_topic')
                    c.execute('INSERT INTO presence_intent_topic VALUES(?,?)',(ticket.send_key,topic))
            return
        aid = old['id']
        with repo.connection() as c:
            linked = c.execute('SELECT 1 FROM presence_intent WHERE action_id=?',(aid,)).fetchone()
        if not linked:
            self.timeline.cancel(aid)
            return
        if self.timeline.review(aid,None,lambda row,ctx:ReviewDecision('eligible')) is None:
            return
        ticket = self.delivery.ticket(aid,cid)
        # Frozen body is a profile/onboarding template, not an LLM topic label.
        def review():
            return (not self.closed and epoch==self.controller.proactive_epoch
                    and cid==self.controller.conversation_id and self._snapshot()[2]
                    and self.controller.user_settings.presence_enabled
                    and not self.controller.user_settings.presence_shadow_mode
                    and self.controller.proactive_enabled
                    and self.controller.user_settings.proactive_notice_seen
                    and provider is self.provider_getter()
                    and provider_version==self.provider_version_getter()
                    and self._boundary_bridge())
        def validate(c):
            if not repo.validate_intent(c,ticket.send_key,revision,text,self.delivery.now().timestamp()):
                return False
            repo.consume_social(c,ticket.send_key,self.delivery.now().timestamp())
            c.execute('INSERT OR IGNORE INTO presence_outreach(send_key) VALUES(?)',(ticket.send_key,))
            if kind == 'WELCOME':
                c.execute("UPDATE presence_onboarding SET state='committed' WHERE state='pending'")
            else:
                topic = repo.intent_topic(text)
                repo.consume_attention(c,cid,topic,ticket.send_key,self.delivery.now().timestamp())
                repo.advance_topic(c,source_ref,topic=topic)
            return True
        mid = self.delivery.commit(ticket,text,final_review=review,validate=validate)
        if mid is not None:
            self.notifications[mid] = ProactiveMessageEvent(cid,mid)
            self.status = '已发送，等待用户回应'

    def _start(self, action, source, global_id, temporal):
        provider, provider_version = self.provider_snapshot()  # Atomic object/version snapshot.
        with self.delivery.connection() as conn:
            refs = self._memories(conn, source, self.delivery.now())
            history = [dict(row) for row in conn.execute('SELECT role,content,image_path FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 8', (self.controller.conversation_id,))][::-1]
            from core.character_state import current
            role_state=current(conn)
        ticket = self.delivery.ticket(action['id'],self.controller.conversation_id)
        # Context creation may read relationship state; only the worker does it.
        repo = self.controller.presence
        with repo.connection() as conn:
            boundary_rows = tuple((r['id'],r['topic'],r['level'],r['scope']) for r in repo.blocked_topics(conn))
            boundary_revision = repo.state(conn)['revision']
        request = Request(ticket, self.controller.proactive_epoch, provider,
                          getattr(provider,'config',None), provider_version, source, global_id, refs, threading.Event(),boundary_revision,boundary_rows)
        self.inflight = request
        self.attempts[action['id']] = self.attempts.get(action['id'],0)+1
        self.status = '正在准备一条相关消息'
        time_text = temporal.current_datetime.isoformat(timespec='seconds')
        def worker():
            try:
                messages = default_context_builder.build_proactive_messages(
                    source_text=source.text, history=history, memories=[r[1] for r in refs], time_text=time_text,role_state=role_state)
                text, error = generate(provider, messages, request.cancelled)
                proof = None
                if not error:
                    from core.proactive_policy import validate
                    proof = validate(provider,text,request.boundary_revision,request.boundaries,source.text,request.cancelled,history=history,role_state=role_state)
                    if proof.decision != 'ALLOW':
                        text, error = '', 'invalid_output'
            except Exception:
                text, error, proof = '', 'generation_failed', None
            self.queue.put(Generated(request,text,error,proof))
        try:
            self.thread_factory(target=worker).start()
        except Exception:
            self.inflight = None
            self._defer(action)
            self.status = '生成暂不可用'

    def pump(self):
        if threading.get_ident() != self.thread:
            raise DeliveryBlocked('main_thread_required')
        if self.closed:
            return []
        self.assert_main()
        if self.delivery.monotonic() >= self.next_heartbeat:
            self.next_heartbeat = self.delivery.monotonic()+5
            try:
                if self.delivery.blocked in ('unknown_commit','commit_boundary_review_required','reconciliation_required'):
                    self.reconcile_delivery()
                self.delivery.heartbeat()
            except Exception as exc:
                self.cancel_pending()
                self._failure_status(exc)
        action = None
        try:
            while True:
                result = self.queue.get_nowait()
                if result.request is not self.inflight:
                    continue
                self.inflight = None
                action = self.timeline.get(result.request.ticket.action_id)
                if not action or action['status'] not in ('pending','deferred'):
                    continue
                if not self._final_review(result.request):
                    with self.delivery.connection() as conn:
                        _, source, global_id = self._facts(conn,self.delivery.now().astimezone())
                    if (self._request_current(result.request) and source == result.request.source
                            and global_id == result.request.global_user_id):
                        self._defer(action)
                        self.status = '当前不宜主动交流，稍后重新复核'
                    else:
                        self.timeline.cancel(action['id'])
                        self.status = '情境已变化，已丢弃旧消息'
                    continue
                if result.error:
                    if result.error == 'configuration_required':
                        self.provider_fault = (result.request.provider,result.request.provider_config)
                        self.timeline.cancel(action['id'])
                        self._pause('provider_fault')
                        continue
                    if result.error in ('silent','invalid_output','cancelled') or self.attempts.get(action['id'],0) >= 3:
                        self.timeline.cancel(action['id'])
                    else:
                        self._defer(action,(60,120,300)[min(self.attempts.get(action['id'],1)-1,2)])
                    if result.error == 'waiting_local_model':
                        self._pause('waiting_local_model')
                    else:
                        self.status = '本次保持安静'
                    continue
                mid = self.delivery.commit(result.request.ticket,result.text,
                    final_review=lambda: self._final_review(result.request), dry_run=self.dry_run,
                    validate=lambda conn: self._validate(conn,result.request,result.text,result.proof))
                if mid is not None:
                    self.notifications[mid] = ProactiveMessageEvent(result.request.ticket.conversation_id,mid)
                    self.status = '消息已发送，等待下一次合适的时机'
                else:
                    self.timeline.cancel(action['id'])
                    self.status = '模拟完成，未写入聊天消息'
        except queue.Empty:
            pass
        except UnknownCommit:
            self.cancel_pending()
            self._pause('unknown_commit')
        except Exception as exc:
            # Never retry a generated body; future attempts begin with REVIEW.
            if action is not None:
                try:
                    self.timeline.cancel(action['id'])
                except sqlite3.Error:
                    pass
            self._failure_status(exc)
        if self.delivery.monotonic() >= self.next_tick:
            self.evaluate()
        self.controller.proactive_status = self.status
        with self.loop._lock:
            self.loop._snapshot = {'phase':self.status,'inflight':self.inflight is not None,
                                   'blocked':self.delivery.blocked,'quota_timezone':str(self.delivery.zone)}
        return list(self.notifications.values())

    def reconcile_delivery(self):
        self.assert_main()
        for cid,mid in self.delivery.reconcile():
            self.notifications[mid] = ProactiveMessageEvent(cid,mid)
        self.delivery.recovered_messages.clear()
        self.cancel_pending()
        self.sync_enabled()
        self.status = ('提交仍待检查，所有主动发送继续暂停' if self.delivery.blocked
                       else '对账完成，已提交消息保留并继续遵守冷却')

    def acknowledge(self, message_id):
        self.assert_main()
        self.notifications.pop(message_id,None)

    def close(self):
        if self.closed:
            return
        self.assert_main()
        self.closed = True
        self.queue.close()
        try:
            self.cancel_pending()
        finally:
            self.inflight = None
            self.notifications.clear()
            self.delivery.close()
