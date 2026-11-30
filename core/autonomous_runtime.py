"""Autonomous planning on the original single-owner reliable delivery service."""
from datetime import timedelta
import queue
from core.worker_mailbox import CloseableQueue
import sqlite3
import threading
import json

from core.active_companion import ActiveCompanion, Request, Source, Generated, ProactiveMessageEvent
from core.autonomous_presence import AutonomousPresence, interruption, build_messages, VERSION
from core.proactive_delivery import DeliveryBlocked, UnknownCommit
from core.proactive_generation import generate_with_empty_recovery, acceptable
from core.proactive_policy import validate, matches, life_claim_issue
from core.proactive_status import pause_status
from time_context import parse_timestamp
from user_activity import ActivityState
from core.virtual_world import WorldTask, generate_plan, fingerprint
from core.expression_quality import recent_assistant, expression_issue, progress_issue, everyday_issue


class AutonomousCompanion(ActiveCompanion):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.delivery.dynamic:
            raise ValueError('Autonomous runtime requires dynamic delivery policy')
        self.autonomy = AutonomousPresence(self.controller.presence.connection)
        from dataclasses import replace
        self.loop.config = replace(self.loop.config,tick_seconds=30)
        self.next_tick = self.delivery.monotonic()
        self.last_interruption = None
        self.snapshot_reason = None
        self.current_thought = None
        self.world = self.autonomy.world
        self.world_job = None
        self.world_queue = CloseableQueue()
        self.world_started = None
        self.expression_started = None
        self.life_session = self.world.start_session(self.delivery.now().timestamp())
        with self.controller.presence.connection() as c:
            c.execute("""UPDATE autonomy_thought SET due=MIN(due,?),reason='format_retry_after_upgrade'
                WHERE status='held' AND reason='invalid_output' AND attempts<3 AND kind<>'reminder'""",
                (self.delivery.now().timestamp()+30,))
        self.conversation_opened(self.controller.conversation_id)

    def close(self):
        if self.closed:return
        self.assert_main()
        self.world_queue.close()
        # Mark clean only after workers are cancelled, before owner lock release.
        try:
            self.cancel_pending()
            self.world.end_session(self.life_session,self.delivery.now().timestamp())
        finally:
            super().close()

    def cancel_pending(self):
        task = getattr(self,'world_job',None)
        if task is not None:
            task.cancelled.set()
            self.world_job = None
        request = self.inflight
        super().cancel_pending()
        if request is not None and hasattr(self,'autonomy'):
            self.inflight = None
            try:
                self._discard(request,'context_changed')
            except sqlite3.Error:
                # The cancellation event and identity barrier already prevent
                # delivery. A busy DB must not make normal send/navigation fail.
                self.cleanup_required = True
        if hasattr(self,'next_tick'):
            self.next_tick = min(self.next_tick,self.delivery.monotonic()+8)

    def _expire_workers(self):
        mono = self.delivery.monotonic()
        if self.world_job is not None and self.world_started is not None and mono-self.world_started>=90:
            self.world_job.cancelled.set()
            self.world_job = None
            self.world.defer(self.delivery.now().timestamp(),'world_plan_timeout')
            self._pause('generation_timeout')
        if self.inflight is not None and self.expression_started is not None and mono-self.expression_started>=120:
            request,self.inflight = self.inflight,None
            request.cancelled.set()
            self._discard(request,'generation_timeout')
            self._pause('generation_timeout')

    def user_message_saved(self):
        # The latest saved user row, not the assistant's acknowledgement, starts reading.
        from core import short_reading
        cid = self.controller.conversation_id
        with self.world.connection() as c:
            message = c.execute("SELECT * FROM messages WHERE role='user' AND conversation_id=? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        expectation = short_reading.invitation(message['content']) if message and not message['image_path'] else None
        if expectation and self._life_enabled() and self._boundary_bridge() and self.controller.presence.can_generate(message['id']):
            short_reading.start(self.world,cid,message,expectation,self.delivery.now().timestamp())
        elif message and not message['image_path'] and self._life_enabled():
            from core.activity_arrangements import record, command
            with self.world.connection() as c:
                record(c,cid,message['id'])
            control = command(message['content'])
            if control and self._boundary_bridge() and self.controller.presence.can_generate(message['id']):
                short_reading.control(self.world,cid,message,control,self.delivery.now().timestamp())
        self.autonomy.tick(self.controller.conversation_id,self.delivery.now().astimezone())
        self.next_tick = self.delivery.monotonic()
        summary = self.autonomy.schedule_summary(self.controller.conversation_id)
        if summary:
            self.controller.proactive_status = summary

    def status_details(self):
        from datetime import datetime
        from core.autonomy_waiting import life_wait
        now=self.delivery.now().timestamp()
        summary=self.autonomy.schedule_summary(self.controller.conversation_id)
        with self.controller.presence.connection() as c:
            row=c.execute("""SELECT kind,reason,due,status,attempts FROM autonomy_thought WHERE cid=?
                AND status IN ('held','ready','generating') AND expires>?
                ORDER BY (kind='reminder') DESC,due,id LIMIT 1""",(self.controller.conversation_id,now)).fetchone()
            if row:
                if row['status']=='generating':
                    detail='正在组织并审核正文；通过后才会留下消息。'
                elif row['reason'] not in ('waiting','preparing','committed','conversation_started'):
                    detail=pause_status(row['reason']).text+'；已尝试'+str(row['attempts'])+'次'
                    detail+='；下次重新评估不早于 '+datetime.fromtimestamp(row['due']).astimezone().strftime('%H:%M:%S')
                elif row['due']>now:
                    detail='已有待评估的话题；最早 '+datetime.fromtimestamp(row['due']).astimezone().strftime('%H:%M:%S')+' 再评估，不保证到点发送。'
                else:
                    detail='话题已到评估时机；仍在检查输入、离开状态、发送间隔与当前控制。'
            elif self.world_job is not None:
                detail='正在推进自己的生活记录；可以形成私下想法，不一定立即分享。'
            else:
                detail=life_wait(c,now)
        return summary+('\n' if summary and detail else '')+detail

    def conversation_opened(self, cid):
        self.assert_main()
        self.autonomy.open_empty(cid,self.delivery.now().astimezone())
        self.next_tick = min(self.next_tick,self.delivery.monotonic()+8)

    def _life_enabled(self):
        settings = self.controller.user_settings
        return (self.controller.proactive_enabled and self.controller.companion.proactive_enabled and not self.cleanup_required
                and settings.proactive_notice_seen and settings.presence_enabled
                and not settings.presence_shadow_mode and not self.dry_run and not self.closed)

    def _life_visible(self):
        try:
            ui = self.read_ui()
        except Exception:
            return False
        settings = self.controller.user_settings
        return ((settings.background_enabled and settings.background_proactive_enabled)
                if ui.background else ui.visible)

    def _maybe_start_world(self, now, *, ongoing_only=False):
        if self.world_job is not None or self.inflight is not None or not self.world.due(now.timestamp(),self.controller.conversation_id):
            return False
        repo = self.controller.presence
        with repo.connection() as c:
            from core.short_reading import active
            if active(c):
                return False
            if ongoing_only and not c.execute("SELECT 1 FROM virtual_activity WHERE status='active'").fetchone():
                return False
            recent = c.execute("SELECT created_at FROM messages WHERE role='user' ORDER BY id DESC LIMIT 1").fetchone()
            when = parse_timestamp(recent[0]) if recent else None
            # Continuous ordinary dialogue takes priority over background planning.
            if when is not None and now.timestamp()-when.timestamp() < 120:
                if not self.world.note_due(c,now.timestamp(),0,self.controller.conversation_id):
                    return False
            history = [dict(r) for r in c.execute('''SELECT role,content FROM messages
                WHERE conversation_id=? AND role='user' AND image_path IS NULL ORDER BY id DESC LIMIT 4''',(self.controller.conversation_id,))][::-1]
            for row in history:
                row['content'] = row['content'][:1200]
            source = c.execute("SELECT * FROM messages WHERE conversation_id=? AND role='user' AND image_path IS NULL ORDER BY id DESC LIMIT 1",
                               (self.controller.conversation_id,)).fetchone()
            boundaries = tuple((r['id'],r['topic'],r['level'],r['scope']) for r in repo.blocked_topics(c))
            revision = repo.state(c)['revision']
            latest = self.autonomy.latest_user(c)
        snapshot = self.world.claim(now.timestamp(),self.controller.conversation_id)
        if snapshot is None:
            return False
        from core.life_continuity import dialogue_intent
        with repo.connection() as c:
            snapshot['dialogue_intent']=dialogue_intent(c,self.controller.conversation_id,snapshot)
        from core.interaction_decision import wants_activity_goal
        stable_interest = any(i.get('stability')=='stable' and i.get('preference',0)>.2
                              for i in snapshot.get('interests',()))
        snapshot['_ongoing_only'] = ongoing_only
        snapshot['_stage_new_activity'] = stable_interest or bool(source and wants_activity_goal(source['content']))
        provider,version = self.provider_snapshot()
        task = WorldTask(self.controller.conversation_id,source['id'] if source else None,
            fingerprint(source) if source else '',snapshot['state']['revision'],self.controller.proactive_epoch,
            provider,version,getattr(provider,'config',None),revision,boundaries,latest,threading.Event(),snapshot)
        self.world_job = task
        self.world_started = self.delivery.monotonic()
        self.status = '小悠正在自己的虚拟世界里构思；有想分享的内容再来找你'
        try:
            self.thread_factory(target=lambda:self.world_queue.put(generate_plan(task,history,now))).start()
        except Exception:
            self.world_job = None
            task.cancelled.set()
            self.world.defer(now.timestamp(),'world_plan_failed')
        return True

    def _pump_world(self):
        while True:
            try:
                result = self.world_queue.get_nowait()
            except queue.Empty:
                return
            task = result.task
            if task is not self.world_job:
                continue
            self.world_job = None
            now = self.delivery.now().astimezone()
            try:
                if (self.closed or task.cancelled.is_set() or self.cleanup_required or
                    not self.controller.proactive_enabled or not self.controller.companion.proactive_enabled or
                    not self.controller.user_settings.proactive_notice_seen or
                    not self.controller.user_settings.presence_enabled or self.controller.user_settings.presence_shadow_mode or
                    self.dry_run or task.epoch != self.controller.proactive_epoch or
                    now.timestamp()-task.snapshot['state']['updated'] > 300 or
                    task.provider is not self.provider_getter() or task.provider_version != self.provider_version_getter() or
                    task.provider_config != getattr(task.provider,'config',None)):
                    continue
                if not self._boundary_bridge() and not (task.snapshot.get('_ongoing_only')
                    and self.controller.presence.last_block_reason in ('busy','mute')):
                    continue
                if not self._life_visible():
                    continue
                with self.controller.presence.connection() as c:
                    if (self.autonomy.latest_user(c) != task.latest_user or
                        self.controller.presence.state(c)['revision'] != task.boundary_revision):
                        continue
                if result.error or result.plan is None:
                    self.world.defer(now.timestamp(),result.error)
                    if result.error == 'configuration_required':
                        self.provider_fault = (task.provider,task.provider_config)
                        self._pause('provider_fault')
                    elif result.error in ('waiting_local_model','provider_unavailable'):
                        self._pause(result.error)
                    else:
                        self.status = '这次虚拟活动构思未完成，已有记录保留，稍后再想'
                    continue
                event = self.world.apply(task,result.plan,now.timestamp(),stage_start=task.snapshot.get('_stage_new_activity',False),share_error=result.share_error)
                if event is not None:
                    self.autonomy.tick(self.controller.conversation_id,now)
                    self.next_tick = min(self.next_tick,self.delivery.monotonic()+30)
                    self.status = ('小悠有了一个活动计划，等待第一步执行'
                                   if task.snapshot.get('_stage_new_activity') and result.plan['action']=='start' and 'step_taken' in result.plan
                                   else '小悠的虚拟生活有了新的进展；正在考虑是否与你分享')
                else:
                    self.world.defer(now.timestamp(),'stale_or_invalid_plan')
                    self.status = '这次构思与已有记录不一致，保留原有活动，稍后再想'
            except Exception as exc:
                self._failure_status(exc)

    def _snapshot(self):
        now = self.delivery.now().astimezone()
        self.snapshot_reason = None
        try:
            ui = self.read_ui()
            activity = self.activity.read(now)
            full = self.fullscreen.read()
            self.last_interruption = interruption(activity,full,hour=now.hour)
            background = (ui.background and self.controller.user_settings.background_enabled
                          and self.controller.user_settings.background_proactive_enabled)
            visible = background if ui.background else ui.visible
            valid = (visible and not ui.text.strip() and not self.controller.selected_image_path
                     and not self.controller.request_in_progress and not self.last_interruption.away)
            if not valid:
                self.snapshot_reason = ('background_disabled' if ui.background and not background else
                    'window_hidden' if not visible else
                    'draft' if ui.text.strip() or self.controller.selected_image_path else
                    'reply_in_progress' if self.controller.request_in_progress else 'away')
            return now,activity,valid
        except Exception:
            self.snapshot_reason = 'window_hidden'
            return now,ActivityState(),False

    def _boundary_bridge(self):
        # Absence of a reply adjusts motivation; it never revokes explicit controls.
        repo = self.controller.presence
        with repo.connection() as c:
            reason,until = repo.control_block_reason(c,self.delivery.now().timestamp())
            repo.last_block_reason,repo.last_block_until = reason,until
            return not reason

    def _candidate(self, conn, now, cid=None):
        row = conn.execute('SELECT familiarity FROM relationship_state WHERE id=1').fetchone()
        relation = float(row[0])/100 if row else 0.
        mood = self.loop.affect.get()
        emotions = dict(conn.execute('SELECT name,value FROM emotion_state'))
        valence = mood.valence + (float(emotions.get('happiness',0))-float(emotions.get('sadness',0)))/200
        from core.interaction_decision import classify_decision
        decision = classify_decision(*self.autonomy.choose(conn,self.controller.conversation_id if cid is None else cid,now,
            self.last_interruption.cost if self.last_interruption else .6,
            relationship=relation,affect=valence))
        return decision

    def _eligibility(self, conn, request):
        repo = self.controller.presence
        now = self.delivery.now().astimezone()
        if repo.control_block_reason(conn,now.timestamp())[0] or repo.state(conn)['revision']!=request.boundary_revision:
            return False
        if self.autonomy.latest_user(conn)!=request.global_user_id:
            return False
        row = conn.execute('SELECT * FROM autonomy_thought WHERE id=?',(request.thought_id,)).fetchone()
        if (not row or row['cid']!=request.ticket.conversation_id or row['status']!='generating'
                or row['action_id']!=request.ticket.action_id or row['expires']<=now.timestamp()):
            return False
        if row['world_event'] is not None and not self.world.event_valid(conn,row['world_event']):
            return False
        if row['source']:
            source = conn.execute("SELECT * FROM messages WHERE id=? AND role='user' AND conversation_id=?",
                                  (row['source'],row['cid'])).fetchone()
            if (not source or Source(source['id'],source['content'],source['created_at'])!=request.source
                    or request.source.digest!=row['source_digest']):
                return False
        from core.interaction_decision import topic_source
        anchor = topic_source(conn,row)
        evidence_source = Source(anchor['id'],anchor['content'],anchor['created_at']) if anchor else request.source
        if self._memories(conn,evidence_source,now)!=request.memory_refs:
            return False
        candidate = self._candidate(conn,now,request.ticket.conversation_id).candidate
        return bool(candidate and candidate['id']==request.thought_id)

    def _final_review(self, request):
        if (not self._request_current(request) or not self.controller.user_settings.presence_enabled
                or self.controller.user_settings.presence_shadow_mode):
            return False
        _,_,safe = self._snapshot()
        if not safe:
            return False
        with self.delivery.connection() as c:
            action = c.execute('SELECT * FROM pending_actions WHERE id=?',(request.ticket.action_id,)).fetchone()
            return bool(action and action['status'] in ('pending','deferred') and self._eligibility(c,request))

    def _request_current(self, request):
        # Targets may be a prior conversation's scheduled event. A UI switch
        # still changes the epoch and invalidates any expression already in flight.
        return self._boundary_bridge() and not (self.closed or request.cancelled.is_set() or self.cleanup_required
            or not self.controller.proactive_enabled or not self.controller.companion.proactive_enabled
            or not self.controller.user_settings.proactive_notice_seen
            or request.controller_epoch!=self.controller.proactive_epoch
            or request.provider is not self.provider_getter()
            or request.provider_version!=self.provider_version_getter()
            or request.provider_config!=getattr(request.provider,'config',None))

    def _validate(self, conn, request, text, proof=None):
        from core.character_state import current,reply_issue
        if reply_issue(text,current(conn)):return False
        if not matches(proof,text,request.boundary_revision) or not self._eligibility(conn,request):
            return False
        blocked = self.controller.presence.blocked_topics(conn)
        if any(r['topic']=='unknown' or r['topic'] in proof.topics for r in blocked):
            return False
        recent = [r[0] for r in conn.execute('''SELECT m.content FROM proactive_sent s
            JOIN messages m ON m.id=s.message_id ORDER BY s.rowid DESC LIMIT 20''')]
        if not acceptable(text,recent) or expression_issue(text,recent_assistant(conn,request.ticket.conversation_id)):
            return False
        thought=conn.execute('SELECT world_event FROM autonomy_thought WHERE id=?',(request.thought_id,)).fetchone()
        if thought and thought['world_event'] is not None:
            event=conn.execute('SELECT progress FROM virtual_event WHERE id=?',(thought['world_event'],)).fetchone()
            if (progress_issue(text,dict(event) if event else None,recent_assistant(conn,request.ticket.conversation_id))
                    or life_claim_issue(text,dict(event) if event else None)
                    or everyday_issue(text)):
                return False
        elif life_claim_issue(text,None):
            return False
        return self.autonomy.consume(conn,request.thought_id,request.ticket.send_key,self.delivery.now().timestamp())

    def evaluate(self):
        self.assert_main()
        if self.closed:
            return
        self.next_tick = self.delivery.monotonic()+30
        try:
            self._expire_workers()
            now = self.delivery.now().astimezone()
            # Even disabled/preview modes keep local state, never generate or deliver.
            state = self.autonomy.tick(self.controller.conversation_id,now)
            with self.controller.presence.connection() as c:
                pending_cids = {r[0] for r in c.execute("SELECT DISTINCT cid FROM autonomy_thought WHERE status IN ('held','generating') AND expires>?",(now.timestamp(),))}
                pending_cids.update(r[0] for r in c.execute("""SELECT DISTINCT origin_cid FROM virtual_event
                    WHERE wants_share=1 AND shared_send_key IS NULL AND created>?""",(now.timestamp()-86400,)))
                unread_cids = {r[0] for r in c.execute('''SELECT DISTINCT conversation_id FROM messages m
                    WHERE role='user' AND id>COALESCE((SELECT last_input FROM autonomy_state s WHERE s.cid=m.conversation_id),0)
                    ORDER BY id DESC LIMIT 20''')}
            for cid in (pending_cids|unread_cids)-{self.controller.conversation_id}:
                self.autonomy.tick(cid,now,create_self=False)
            self.sync_enabled()
            if self.cleanup_required:
                self.cancel_pending()
            if not self.delivery.enabled:
                self._pause('notice' if not self.controller.user_settings.proactive_notice_seen else 'disabled')
                return
            if not self.controller.user_settings.presence_enabled:
                self._pause('disabled')
                return
            if self._life_enabled() and self._life_visible():
                from core.short_reading import advance
                if advance(self.world, now.timestamp()):
                    self.autonomy.tick(self.controller.conversation_id, now)
                    self.next_tick = min(self.next_tick, self.delivery.monotonic()+5)
            if not self._boundary_bridge():
                if (self.controller.presence.last_block_reason in ('busy','mute') and self._life_enabled()
                        and self._life_visible() and not self.provider_fault and not self.controller.request_in_progress):
                    self._maybe_start_world(now, ongoing_only=True)
                self._presence_pause()
                return
            now,_,safe = self._snapshot()
            if not safe and self.snapshot_reason != 'away':
                if self.snapshot_reason == 'draft' and self._life_enabled() and self._life_visible() and not self.provider_fault:
                    self._maybe_start_world(now, ongoing_only=True)
                self._pause(self.snapshot_reason or 'window_hidden')
                return
            if self.inflight:
                return
            if self.provider_fault is not None:
                self._pause('provider_fault')
                return
            if self.controller.user_settings.presence_shadow_mode or self.dry_run:
                self._pause('preview')
                return
            if not safe:
                self._maybe_start_world(now)
                self._pause('away')
                return
            with self.controller.presence.connection() as c:
                decision = self._candidate(c,now)
                thought,reason = decision.candidate,decision.reason
                for cid in pending_cids|unread_cids:
                    if cid==self.controller.conversation_id:
                        continue
                    candidate = self._candidate(c,now,cid).candidate
                    from core.short_reading import expected_result
                    promised = candidate and candidate['world_event'] and expected_result(c,candidate['world_event'])
                    if (candidate and (promised or candidate['kind'] in ('reminder','event_followup','welcome_back','topic_continue','interaction_continue','interaction_opinion'))
                            and (not thought or candidate['strength']>thought['strength']
                                 or promised and thought['kind'] not in ('reminder','virtual_world_share'))):
                        thought,reason = candidate,'ready'
                if thought:
                    denied = {r['topic'] for r in self.controller.presence.blocked_topics(c)}
                    from core.presence import topics_in
                    if 'unknown' in denied or topics_in(thought['basis']) & denied:
                        c.execute("UPDATE autonomy_thought SET status='silent',reason='topic_boundary' WHERE id=?",(thought['id'],))
                        thought,reason = None,'topic_boundary'
            if not thought:
                if self.world_job is None and not self._maybe_start_world(now):
                    self._pause(reason)
                return
            # Leave a private worker intact until the sender can actually start.
            try:
                self.delivery.preflight()
            except DeliveryBlocked:
                with self.world.connection() as c:
                    underway = c.execute("SELECT 1 FROM virtual_activity WHERE status='active'").fetchone()
                if underway:
                    self._maybe_start_world(now)
                raise
            if self.world_job is not None:
                # A due public invitation takes priority over private planning.
                # A late plan can never be applied after losing this identity.
                self.world_job.cancelled.set()
                self.world_job = None
            self.current_thought = thought
            if self.controller.user_settings.presence_shadow_mode or self.dry_run:
                self._pause('preview')
                return
            if thought['cid']!=self.controller.conversation_id:
                state = self.autonomy.snapshot(thought['cid'])['state']
            self._start_thought(thought,state)
        except UnknownCommit:
            self.cancel_pending()
            self._pause('unknown_commit')
        except ValueError:
            self._pause('autonomy_state_invalid')
        except Exception as exc:
            self._failure_status(exc)

    def _start_thought(self, thought, state):
        now = self.delivery.now().astimezone()
        old = self.timeline.get(thought['action_id']) if thought['action_id'] else None
        if old and old['status'] in ('pending','deferred'):
            self.timeline.cancel(old['id'])
        action_id = self.timeline.create(thought['kind'],str(thought['id']),now-timedelta(seconds=1),
            now+timedelta(minutes=5),payload={'thought_id':thought['id'],'version':VERSION},
            target_conversation_id=thought['cid'],candidate_key=f'autonomy:{thought["id"]}:{thought["attempts"]}')
        self.autonomy.mark_attempt(thought['id'],action=action_id)
        ticket = self.delivery.ticket(action_id,thought['cid'])
        provider,version = self.provider_snapshot()
        repo = self.controller.presence
        with repo.connection() as c:
            row = c.execute('SELECT * FROM messages WHERE id=?',(thought['source'],)).fetchone() if thought['source'] else None
            source = Source(row['id'],row['content'],row['created_at']) if row else Source(0,thought['basis'],str(thought['created']))
            if thought['source'] and (not row or source.digest!=thought['source_digest']):
                c.execute("UPDATE autonomy_thought SET status='silent',reason='source_changed' WHERE id=?",(thought['id'],))
                c.execute("UPDATE pending_actions SET status='cancelled',reviewed_ready=0 WHERE id=?",(action_id,))
                return
            history = [dict(r) for r in c.execute('SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT 8',(thought['cid'],))][::-1]
            from core.interaction_decision import topic_source
            anchor = topic_source(c,thought)
            evidence_source = Source(anchor['id'],anchor['content'],anchor['created_at']) if anchor else source
            refs = self._memories(c,evidence_source,now)
            boundaries = tuple((r['id'],r['topic'],r['level'],r['scope']) for r in repo.blocked_topics(c))
            revision = repo.state(c)['revision']
            global_id = self.autonomy.latest_user(c)
            topics = repo.topic_snapshot(c,thought['cid'])
            world = self.world.snapshot(c)
            from core.short_reading import expected_result
            reading_feedback = expected_result(c,thought['world_event'])
            reading_complete = c.execute("""SELECT 1 FROM virtual_event e JOIN virtual_reading r ON r.activity_id=e.activity_id
                WHERE e.id=? AND e.kind='complete'""",(thought['world_event'],)).fetchone()
            previous_expressions = recent_assistant(c,thought['cid'])
            from core.character_state import packet,render
            from emotion import get_emotion
            role_state=packet(world,get_emotion())
        request = Request(ticket,self.controller.proactive_epoch,provider,getattr(provider,'config',None),
                          version,source,global_id,refs,threading.Event(),revision,boundaries,thought['id'],thought['world_event'])
        self.inflight = request
        self.expression_started = self.delivery.monotonic()
        self.status = ('正在组织空聊天的主动开场' if thought['kind'] in ('FIRST_MEETING','EMPTY_CHAT_OPENING')
                       else '有了一个想聊的话题，正在组织表达')
        def worker():
            try:
                messages = build_messages(thought,history=history,memories=[r[1] for r in refs],
                    time_text=now.isoformat(timespec='seconds'),state=state,topic_state=topics,world=world)
                from core.grounded_dialogue import supported_model,source_facts,generate as grounded_generate
                grounded_share=thought['kind']=='virtual_world_share' and supported_model(provider)
                if reading_complete:
                    from core.short_reading import reading_share
                    text,error = reading_share(provider,request.cancelled,optional=not reading_feedback)
                elif grounded_share and not reading_feedback:
                    from core.grounded_dialogue import activity_answer
                    text,error=activity_answer(provider,source_facts(world,thought['world_event']),'自由分享','free_share',previous_expressions,request.cancelled,
                        '用户明确边界：'+json.dumps(boundaries,ensure_ascii=False)+render(role_state),None)
                elif grounded_share:
                    text,error=grounded_generate(provider,source_facts(world,thought.get('world_event')),
                        '主动分享本次记录中的新变化或小结果。',previous_expressions,request.cancelled,
                        share=True,boundary_prompt='用户明确边界（持续有效）：'+json.dumps(boundaries,ensure_ascii=False)+'\n'+render(role_state))
                else:
                    text,error = generate_with_empty_recovery(provider,messages,request.cancelled,
                        required=thought['kind'] in ('FIRST_MEETING','EMPTY_CHAT_OPENING','reminder','virtual_world_share'))
                if error=='invited_no_expression' and thought['kind']=='virtual_world_share':
                    error='selected_no_expression'
                if not error:
                    from core.proactive_generation import invitation_issue
                    from core.dialogue_context import exchange_issue
                    from core.interaction_decision import expression_issue as contextual_issue
                    error = (expression_issue(text,previous_expressions) or exchange_issue(text,history,proactive=True)
                             or contextual_issue(text,history,thought['kind']) or invitation_issue(text,thought['kind']))
                    if error in ('repeated_question','user_parrot'):error='repeated_expression'
                    elif error=='empty_assent':error='empty_expression'
                    if not error and thought['kind']=='virtual_world_share':
                        event=next((e for e in world.get('events',()) if e['id']==thought.get('world_event')),None)
                        # activity_answer already reviewed the full free share against this
                        # event. A second literal-overlap test can veto a valid paraphrase.
                        reviewed_share=grounded_share and not reading_complete and not reading_feedback
                        error=('' if reviewed_share else progress_issue(text,event,() if grounded_share else previous_expressions)) or everyday_issue(text)
                    if error:
                        text = ''
                from core.dialogue_context import world_notes, proactive_reason
                from core.epistemic import records_for_history
                evidence = json.dumps({'motivation':thought['basis'],'kind':thought['kind'],
                    'reading_feedback':bool(reading_complete),
                    'character_state':role_state,
                    'history':[{'role':r['role'],'content':r['content']} for r in history if not r.get('image_path')],
                    'epistemic_records':records_for_history(history),
                    'scheduled_due':thought['due'],'evaluated_at':now.isoformat(),
                    'current_event':next(({'progress':e['progress'],'thought':e['thought']} for e in world.get('events',()) if e['id']==thought.get('world_event')),None),
                    'world':world_notes(world,proactive_reason(thought),thought.get('world_event'),
                        opening=thought['kind'] in ('FIRST_MEETING','EMPTY_CHAT_OPENING'))},ensure_ascii=False)
                proof = validate(provider,text,revision,boundaries,evidence,request.cancelled,autonomous=True) if not error else None
                if proof is not None and proof.decision!='ALLOW':
                    text,error = '',proof.reason or 'review_uncertain'
            except Exception:
                text,error,proof = '','generation_failed',None
            self.queue.put(Generated(request,text,error,proof))
        try:
            self.thread_factory(target=worker).start()
        except Exception:
            self.inflight = None
            self._discard(request,'generation_failed')

    def _discard(self, request, reason):
        if reason=='ungrounded_expression':
            from llm.diagnostics import logger
            logger.info('proactive_rejected event_id=%s send_key=%s reason=ungrounded_expression',
                        request.world_event_id, request.ticket.send_key)
        self.timeline.cancel(request.ticket.action_id)
        self.autonomy.finish_attempt(request.thought_id,reason,self.delivery.now().timestamp())
        if reason in ('empty_expression','repeated_expression','malformed_expression','ungrounded_expression','selected_no_expression','abstract_expression'):
            with self.controller.presence.connection() as c:
                thought = c.execute('SELECT status FROM autonomy_thought WHERE id=?',(request.thought_id,)).fetchone()
            if thought and thought['status'] in ('silent','failed'):
                self.world.reconsider(self.delivery.now().timestamp(),reason)
        elif reason not in ('context_changed','delivery_deferred','delivery_failed','role_choice'):
            self.world.defer(self.delivery.now().timestamp(),reason)

    def notification_allowed(self):
        now = self.delivery.now().astimezone()
        try:
            info = interruption(self.activity.read(now),self.fullscreen.read(),hour=now.hour)
            return info.notify
        except Exception:
            return False

    def pump(self):
        if self.closed:
            return []
        self.assert_main()
        try:
            self._expire_workers()
        except (sqlite3.Error,ValueError) as exc:
            self._failure_status(exc)
        if self.delivery.monotonic()>=self.next_heartbeat:
            self.next_heartbeat = self.delivery.monotonic()+5
            try:
                if self.delivery.blocked in ('unknown_commit','commit_boundary_review_required','reconciliation_required'):
                    self.reconcile_delivery()
                self.delivery.heartbeat()
            except Exception as exc:
                self.cancel_pending()
                self._failure_status(exc)
        self._pump_world()
        while True:
            try:
                result = self.queue.get_nowait()
            except queue.Empty:
                break
            request = result.request
            if request is not self.inflight:
                continue
            self.inflight = None
            try:
                if not self._final_review(request):
                    self._discard(request,'context_changed')
                    self.status = '情境已变化，旧表达已丢弃，稍后重新考虑'
                    continue
                if result.error:
                    self._discard(request,result.error)
                    if result.error=='configuration_required':
                        self.provider_fault = (request.provider,request.provider_config)
                    self._pause('provider_fault' if self.provider_fault else result.error)
                    continue
                mid = self.delivery.commit(request.ticket,result.text,final_review=lambda:self._final_review(request),
                    validate=lambda c:self._validate(c,request,result.text,result.proof))
                if mid is not None:
                    from llm.diagnostics import logger
                    logger.info('proactive_committed event_id=%s source_valid=%s send_key=%s message_id=%d',
                        request.world_event_id, 'true' if request.world_event_id is not None else 'not_applicable',
                        request.ticket.send_key, mid)
                    self.notifications[mid] = ProactiveMessageEvent(request.ticket.conversation_id,mid)
                    self.status = '已留下消息；会根据你的回应调整主动程度'
            except UnknownCommit:
                # consume(thought) and message/ledger committed together; never retry the body.
                self.cancel_pending()
                self._pause('unknown_commit')
            except Exception as exc:
                try:
                    self._discard(request,'delivery_deferred' if isinstance(exc,DeliveryBlocked) else 'delivery_failed')
                except sqlite3.Error:
                    pass
                self._failure_status(exc)
        if self.delivery.monotonic()>=self.next_tick:
            self.evaluate()
        try:
            details = self.status_details()
        except (sqlite3.Error,ValueError):
            details = '暂时无法读取定时交流详情'
        self.controller.proactive_status = self.status+('\n'+details if details else '')
        with self.loop._lock:
            self.loop._snapshot = {'phase':self.status,'inflight':self.inflight is not None,
                                   'blocked':self.delivery.blocked,'autonomy':True}
        return list(self.notifications.values())
