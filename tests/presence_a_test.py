"""Slice A: synthetic SQLite, simulated clocks/providers, no UI/model calls."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import sqlite3
import unittest
from unittest.mock import patch

import memory
from core.presence import PresenceRepository, classify
from core.active_companion import ActiveCompanion, UIState
from core.proactive_delivery import DeliveryService, UnknownCommit
from ui.controller import ChatController
from user_activity import ActivityState


class Jobs:
    def __init__(self): self.jobs=[]
    def __call__(self,target,args=(),**kw):
        return type('Job',(),{'start':lambda _:self.jobs.append(lambda:target(*args))})()
    def run(self): self.jobs.pop(0)()


class SliceA(unittest.TestCase):
    def setUp(self):
        with memory.database_connection() as c:
            tables=[row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for t in tables:
                if t.startswith('presence_') or t in ('proactive_fault','proactive_quota','proactive_sent','proactive_control','pending_actions','conversations','memories'):
                    c.execute(('DROP TABLE ' if t.startswith('presence_') else 'DELETE FROM ')+ '"'+t+'"')
        self.jobs=Jobs()
        self.controller=ChatController(thread_factory=self.jobs)
        self.repo=self.controller.presence
        self.repo.now=lambda:datetime(2026,10,18,9,tzinfo=timezone.utc).timestamp()
        self.cid=self.controller.conversation_id
        self.provider=object()
        self.provider_patch=patch('ui.controller.get_default_provider',return_value=self.provider)
        self.provider_patch.start();self.addCleanup(self.provider_patch.stop)
        self.model_patch=patch('ui.controller.prepare_reply',return_value='离线回复')
        self.model=self.model_patch.start();self.addCleanup(self.model_patch.stop)
        self.analysis_patch=patch('ui.controller.prepare_post_reply_tasks',return_value={})
        self.analysis=self.analysis_patch.start();self.addCleanup(self.analysis_patch.stop)
        self.apply_patch=patch('ui.controller.apply_post_reply_proposal',return_value=(None,None))
        self.apply=self.apply_patch.start();self.addCleanup(self.apply_patch.stop)
        self.post=patch('ui.controller.process_post_reply_tasks',side_effect=AssertionError('legacy analysis forbidden'))
        self.post.start();self.addCleanup(self.post.stop)

    def rows(self,role='assistant'):
        with memory.database_connection() as c:
            return c.execute('SELECT * FROM messages WHERE role=?',(role,)).fetchall()

    def test_preparation_does_not_save_and_poll_commits_exactly_once(self):
        self.controller.send('你好');self.jobs.run()
        self.assertEqual(len(self.rows()),0)
        event=self.controller.poll().replies[0]
        self.assertTrue(event.persisted)
        self.controller.poll();self.assertEqual(len(self.rows()),1)
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT message_id FROM presence_reply').fetchone()[0],self.rows()[0]['id'])

    def test_control_interrupts_while_request_running(self):
        self.controller.send('你好')
        self.assertTrue(self.controller.can_send('停止回复'))
        self.controller.send('停止回复');self.jobs.run();self.controller.poll()
        self.assertEqual(len(self.rows()),0)
        self.assertFalse(self.controller.request_in_progress)

    def test_boundary_arrives_after_generation_before_commit(self):
        self.controller.send('你好');self.jobs.run()
        self.controller.send('别说作业了好吗');self.controller.poll()
        self.assertEqual(len(self.rows()),0)
        self.assertFalse(self.repo.can_generate())
        self.assertFalse(PresenceRepository().can_generate())

    def test_scope_and_long_term_are_persisted_and_do_not_decay(self):
        self.repo.accept('以后不要主动问我作业')
        with self.repo.connection() as c:
            row=self.repo.blocked_topics(c)[0]
            self.assertEqual((row['level'],row['scope'],row['topic']),('long_term','proactive','study'))
        self.repo.now=lambda:1e10
        self.assertFalse(self.repo.can_generate())

    def test_soft_ambiguity_is_conservative(self):
        self.repo.accept('先不聊作业啦，我想玩会儿')
        self.assertFalse(self.repo.can_generate())

    def test_switch_away_and_back_invalidates_reply(self):
        self.controller.send('你好');self.jobs.run()
        self.controller.new_conversation();self.controller.switch_conversation(self.cid)
        self.controller.poll();self.assertEqual(len(self.rows()),0)

    def test_provider_version_changes_invalidate_reply(self):
        self.controller.send('你好');self.jobs.run()
        with patch('llm.get_text_provider_version',return_value=9999):self.controller.poll()
        self.assertEqual(len(self.rows()),0)

    def test_control_write_failure_stops_in_memory(self):
        self.controller.send('你好');self.jobs.run()
        with patch.object(self.repo,'accept',side_effect=sqlite3.OperationalError('locked')):
            self.controller.send('停止回复')
        self.controller.poll()
        self.assertTrue(self.repo.failed);self.assertEqual(len(self.rows()),0)

    def test_exact_receipt_replay(self):
        source=memory.save_message(self.cid,'user','你好')
        revision=self.repo.revision()
        a=self.repo.commit_reply('request',source,self.cid,'正文',revision)
        b=self.repo.commit_reply('request',source,self.cid,'正文',revision)
        self.assertEqual(a,b);self.assertEqual(len(self.rows()),1)

    def test_deleted_source_rejects_prepared_reply(self):
        self.controller.send('你好');self.jobs.run()
        with memory.database_connection() as c:c.execute("DELETE FROM messages WHERE role='user'")
        self.controller.poll();self.assertEqual(len(self.rows()),0)

    def test_busy_survives_restart_and_expires_without_backlog(self):
        self.repo.now=lambda:1000
        self.repo.accept('我忙两小时')
        restarted=PresenceRepository(now=lambda:8199)
        with restarted.connection() as c:self.assertFalse(restarted.allows_proactive(c,8199))
        with restarted.connection() as c:self.assertTrue(restarted.allows_proactive(c,8200))

    def test_unknown_busy_duration_does_not_guess_end(self):
        self.repo.now=lambda:1000;self.repo.accept('我很忙')
        with self.repo.connection() as c:self.assertFalse(self.repo.allows_proactive(c,1e9))

    def test_phase2_defaults_enable_autonomy_after_notice(self):
        from settings import UserSettings
        self.assertTrue(UserSettings().presence_enabled)
        self.assertFalse(UserSettings().presence_shadow_mode)
        self.assertFalse(UserSettings().proactive_notice_seen)

    def pipeline(self, welcome=True, shadow=False):
        self.wall=datetime(2026,10,18,9,tzinfo=timezone.utc);self.mono=0
        # All presence events and delivery use the same simulated clock.
        self.repo.now=lambda:self.wall.timestamp()
        c=self.controller
        c.user_settings=replace(c.user_settings,proactive_enabled=True,proactive_notice_seen=True,
                                presence_enabled=True,presence_shadow_mode=shadow)
        c.proactive_enabled=True;c.companion=c.companion.update(proactive_enabled=True)
        if not welcome:self.repo.accept('你好')
        self.delivery=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:self.wall,monotonic=lambda:self.mono)
        self.ui=UIState('',True)
        activity=type('Activity',(),{'read':lambda _,now:ActivityState(0,None,'other-app',True,True,True)})()
        full=type('Full',(),{'read':lambda _:True})()
        runtime=ActiveCompanion(c,self.delivery,lambda:self.ui,activity,full,provider_getter=lambda:self.provider)
        self.addCleanup(runtime.close)
        return runtime

    def advance(self,n):self.wall+=timedelta(seconds=n);self.mono+=n
    def deliver(self,runtime):
        runtime.evaluate();self.advance(3);runtime.evaluate()

    def test_welcome_without_user_message_uses_original_ledger(self):
        runtime=self.pipeline();self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(len(self.rows('user')),0)
        self.model.assert_not_called()
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_sent').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT state FROM presence_onboarding').fetchone()[0],'committed')

    def test_profile_interest_with_no_plan_and_active_other_app(self):
        runtime=self.pipeline(welcome=False);self.deliver(runtime)
        self.assertIn('蛋糕',self.rows()[0]['content'])
        self.model.assert_not_called()
        with self.repo.connection() as c:
            row=c.execute('SELECT * FROM presence_intent').fetchone()
            self.assertEqual(row['source_kind'],'character_preference')

    def test_shadow_no_message_or_quota_or_model(self):
        runtime=self.pipeline(shadow=True);self.deliver(runtime)
        self.assertEqual(len(self.rows()),0);self.model.assert_not_called()
        with self.repo.connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_quota').fetchone()[0],0)

    def test_one_unanswered_survives_projection_loss_and_ui_ack(self):
        runtime=self.pipeline();self.deliver(runtime)
        mid=self.rows()[0]['id'];runtime.acknowledge(mid)
        with self.repo.connection() as c:c.execute('DELETE FROM presence_outreach')
        self.advance(86401);self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)
        with self.repo.connection() as c:self.assertEqual(c.execute('SELECT state FROM presence_outreach').fetchone()[0],'unanswered')

    def test_user_reengages_without_implying_agreement(self):
        runtime=self.pipeline();self.deliver(runtime)
        self.repo.accept('说说天气吧')
        with self.repo.connection() as c:self.assertEqual(c.execute('SELECT state FROM presence_outreach').fetchone()[0],'reengaged')
        self.advance(3601);self.deliver(runtime)
        self.assertEqual(len(self.rows()),2)

    def test_boundary_blocks_legacy_after_presence_disabled(self):
        runtime=self.pipeline()
        self.repo.accept('以后都不要谈作业')
        self.controller.user_settings=replace(self.controller.user_settings,presence_enabled=False)
        runtime.evaluate();self.assertEqual(len(self.rows()),0)
        self.assertFalse(runtime._boundary_bridge())

    def test_boundary_between_schedule_and_commit_cancels_body(self):
        runtime=self.pipeline();runtime.evaluate()
        self.repo.accept('我忙两小时');self.advance(3);runtime.evaluate()
        self.assertEqual(len(self.rows()),0)

    def test_original_cooldown_still_blocks_after_reengagement(self):
        runtime=self.pipeline();self.deliver(runtime)
        self.repo.accept('你好');self.advance(10);self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)

    def test_draft_and_hidden_window_still_defer(self):
        runtime=self.pipeline();self.ui=UIState('draft',True);self.deliver(runtime)
        self.assertEqual(len(self.rows()),0)
        self.ui=UIState('',False);self.deliver(runtime);self.assertEqual(len(self.rows()),0)

    def test_analysis_proposal_cannot_write_after_new_boundary(self):
        self.controller.send('你好');self.jobs.run();self.controller.poll()
        self.jobs.run()  # Analysis prepared, not yet applied.
        self.controller.send('我真的不想聊这个');self.controller.poll()
        self.apply.assert_not_called()

    def test_analysis_requires_receipt_and_runs_at_most_once(self):
        self.controller.send('你好');self.jobs.run();self.controller.poll()
        self.jobs.run();self.controller.poll();self.controller.poll()
        self.apply.assert_called_once()

    def test_legacy_sync_chat_cannot_bypass_boundary(self):
        import ai
        self.repo.accept('以后都不要谈作业')
        with patch.object(ai,'_llm_chat',side_effect=AssertionError('must not generate')):
            reply,_ = ai.chat('再说一点',self.cid)
        self.assertEqual(len(self.rows()),0)

    def test_commit_failure_rolls_back_outreach_and_welcome(self):
        runtime=self.pipeline();runtime.evaluate();self.advance(3)
        original=self.delivery.commit
        def fail(stage):
            if stage=='before_commit':raise RuntimeError('injected')
        with patch.object(self.delivery,'commit',side_effect=lambda *a,**k:original(*a,**k,fault=fail)):
            runtime.evaluate()
        self.assertEqual(len(self.rows()),0)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_outreach').fetchone()[0],0)
            self.assertEqual(c.execute('SELECT state FROM presence_onboarding').fetchone()[0],'pending')
            self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_quota').fetchone()[0],0)

    def test_unknown_commit_keeps_one_body_and_outreach(self):
        runtime=self.pipeline();runtime.evaluate();self.advance(3)
        original=self.delivery.commit
        def fail(stage):
            if stage=='after_commit':raise RuntimeError('receipt_lost')
        with patch.object(self.delivery,'commit',side_effect=lambda *a,**k:original(*a,**k,fault=fail)):
            runtime.evaluate()
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.delivery.blocked,'unknown_commit')
        self.advance(2);runtime.reconcile_delivery()
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_sent').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_outreach').fetchone()[0],1)
        self.advance(86401);self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)

    def test_cancelled_worker_does_not_call_provider(self):
        self.controller.send('你好');self.controller.send('停止回复')
        self.jobs.run();self.controller.poll()
        self.model.assert_not_called()

    def test_explicit_ui_revoke_is_required_to_clear_boundary(self):
        self.repo.accept('以后不要主动问我作业')
        self.repo.accept('你好');self.assertFalse(self.repo.can_generate())
        self.controller.clear_presence_boundaries();self.assertTrue(self.repo.can_generate())

    def test_disable_presence_does_not_bypass_unanswered_slot(self):
        runtime=self.pipeline();self.deliver(runtime)
        self.controller.user_settings=replace(self.controller.user_settings,presence_enabled=False)
        self.advance(86401)
        self.assertFalse(runtime._boundary_bridge())
        runtime.evaluate();self.assertEqual(len(self.rows()),1)

    def allow_scoped_reply(self, text='今天天气适合散步。'):
        import ai,json
        def prepare(cid,revision,temporal=None,policy=None):
            with patch.object(ai,'_llm_chat',return_value=json.dumps({
                    'decision':'ALLOW','boundary_ids':[],'evidence':''})):
                return ai.validate_scoped_reply(text,policy) if policy.boundaries else text
        self.model.side_effect=prepare

    def test_explicit_refusal_variant_interrupts_generated_reply(self):
        self.controller.send('帮我解释作业');self.jobs.run()
        self.assertTrue(self.controller.can_send('我不想谈作业'))
        self.controller.send('我不想谈作业');self.controller.poll()
        self.assertEqual(len(self.rows()),0)
        with self.repo.connection() as c:self.assertEqual(self.repo.blocked_topics(c)[0]['topic'],'study')

    def test_composite_refusal_and_busy_both_survive_restart(self):
        self.repo.now=lambda:1000
        self.repo.accept('别聊作业，我忙十二小时')
        restarted=PresenceRepository(now=lambda:1000)
        with restarted.connection() as c:
            self.assertEqual(restarted.state(c)['busy_until'],44200)
            self.assertEqual(restarted.blocked_topics(c)[0]['topic'],'study')
        restarted.now=lambda:50000
        with restarted.connection() as c:self.assertFalse(restarted.allows_proactive(c,50000,topic_ids={'study'}))

    def test_full_chinese_duration_not_suffix_and_unknown_is_indefinite(self):
        from core.presence import duration_seconds
        for text,value in [('十二小时',43200),('二十六分钟',1560),('一百零二分钟',6120),
                           ('两个小时',7200),('12小时30分钟',45000),('十二小时三十分钟',45000),
                           ('两天',172800),('一万二小时',0),('一个半小时',0),('半小时',0),('两小时左右',0)]:
            with self.subTest(text=text):self.assertEqual(duration_seconds(text),value)

    def test_busy_variant_is_accepted_during_generation(self):
        self.controller.send('你好')
        self.assertTrue(self.controller.can_send('我现在很忙，十二小时别打扰'))
        self.controller.send('我现在很忙，十二小时别打扰');self.jobs.run();self.controller.poll()
        self.assertEqual(len(self.rows()),0)
        with self.repo.connection() as c:self.assertGreater(self.repo.state(c)['busy_until'],self.repo.now()+43000)

    def test_topic_boundary_allows_unrelated_ordinary_reply_with_proof(self):
        self.repo.accept('以后不要主动问我作业')
        self.allow_scoped_reply()
        self.controller.send('今天天气怎么样？');self.jobs.run()
        self.assertTrue(self.controller.poll().replies[0].persisted)
        self.assertEqual(len(self.rows()),1)
        with self.repo.connection() as c:self.assertEqual(len(self.repo.blocked_topics(c)),1)

    def test_stop_current_gives_only_current_source_response_permit(self):
        self.repo.accept('别聊作业')
        self.allow_scoped_reply('这道作业可以先列出已知条件。')
        self.controller.send('现在请帮我解释这道作业？');self.jobs.run()
        self.assertTrue(self.controller.poll().replies[0].persisted)
        first=self.rows()[0]['id']
        self.jobs.run();self.controller.poll()
        self.controller.send('你好');self.jobs.run();self.controller.poll()
        self.assertEqual([r['id'] for r in self.rows()],[first])  # stale topic in body, permit not inherited
        with self.repo.connection() as c:
            self.assertEqual(len(self.repo.blocked_topics(c)),1)
            self.assertFalse(self.repo.allows_proactive(c,self.repo.now(),topic_ids={'study'}))

    def test_long_term_all_requires_explicit_release_even_user_mentions_topic(self):
        self.repo.accept('以后都不要谈作业')
        self.controller.send('这道作业怎么做？');self.controller.poll()
        self.model.assert_not_called();self.assertEqual(len(self.rows()),0)
        self.controller.clear_presence_boundaries();self.controller.send('这道作业怎么做？')
        self.jobs.run();self.assertTrue(self.controller.poll().replies[0].persisted)

    def test_boundary_cannot_be_bypassed_by_plain_text_without_proof(self):
        self.repo.accept('以后不要主动问我作业')
        self.controller.send('今天天气怎么样？');self.jobs.run()
        self.assertFalse(self.controller.poll().replies[0].persisted)
        self.assertEqual(len(self.rows()),0)

    def test_semantic_validation_uncertainty_invalid_json_and_denial_fail_closed(self):
        import ai,json
        self.repo.accept('别聊作业')
        source=memory.save_message(self.cid,'user','今天天气怎么样？')
        policy=self.repo.reply_policy(source)
        for raw in ['not json',json.dumps({'decision':'UNCERTAIN','boundary_ids':[],'evidence':''}),
                    json.dumps({'decision':'DENY','boundary_ids':[policy.boundaries[0][0]],'evidence':'暗示学习'}),
                    json.dumps({'decision':'ALLOW'})]:
            with self.subTest(raw=raw),patch.object(ai,'_llm_chat',return_value=raw):
                proof=ai.validate_scoped_reply('先完成那件正事再出去吧。',policy)
                mid=self.repo.commit_reply('bad:'+raw,source,self.cid,proof.text,policy.revision,proof)
                self.assertIsNone(mid)

    def test_semantic_validation_rejects_alias_even_fake_allow(self):
        import ai,json
        self.repo.accept('别聊作业')
        source=memory.save_message(self.cid,'user','今天天气怎么样？');policy=self.repo.reply_policy(source)
        with patch.object(ai,'_llm_chat',return_value=json.dumps({'decision':'ALLOW','boundary_ids':[],'evidence':''})) as model:
            proof=ai.validate_scoped_reply('先做考试准备吧。',policy)
        self.assertEqual(proof.decision,'DENY');model.assert_not_called()

    def test_validation_proof_bound_to_body_source_and_revision(self):
        from core.presence import PreparedReply,reply_digest
        self.repo.accept('别聊作业')
        source=memory.save_message(self.cid,'user','今天天气怎么样？');revision=self.repo.revision()
        proof=PreparedReply('天气不错',source,revision,'ALLOW',reply_digest('天气不错'))
        self.assertIsNone(self.repo.commit_reply('altered',source,self.cid,'另一段正文',revision,proof))
        self.repo.accept('我忙两小时')
        self.assertIsNone(self.repo.commit_reply('stale',source,self.cid,proof.text,revision,proof))

    def test_pending_welcome_replanned_after_real_coordinator_restart(self):
        runtime=self.pipeline();runtime.evaluate()
        with self.repo.connection() as c:
            old=c.execute('SELECT id FROM pending_actions ORDER BY id DESC').fetchone()[0]
        runtime.close()
        self.advance(3601)
        self.delivery=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:self.wall,monotonic=lambda:self.mono)
        activity=type('A',(),{'read':lambda _,now:ActivityState()})()
        full=type('F',(),{'read':lambda _:False})()
        runtime2=ActiveCompanion(self.controller,self.delivery,lambda:self.ui,activity,full,
                                 provider_getter=lambda:self.provider)
        self.addCleanup(runtime2.close)
        # Recovery cooldown is a Phase 1 gate; wait rather than bypass it.
        self.advance(3601);self.deliver(runtime2)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT status FROM pending_actions WHERE id=?',(old,)).fetchone()[0],'cancelled')
            self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_sent').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT state FROM presence_onboarding').fetchone()[0],'committed')

    def test_missing_projection_then_input_then_rebuild_is_reengaged(self):
        runtime=self.pipeline();self.deliver(runtime)
        with self.repo.connection() as c:c.execute('DELETE FROM presence_outreach')
        self.repo.accept('说说天气吧')
        with self.repo.connection() as c:c.execute('DELETE FROM presence_outreach')
        self.advance(3601);self.deliver(runtime)
        self.assertEqual(len(self.rows()),2)
        with self.repo.connection() as c:
            states=[row[0] for row in c.execute('SELECT state FROM presence_outreach ORDER BY rowid')]
        self.assertEqual(states,['reengaged','awaiting_response'])

    def test_projection_rebuild_without_response_remains_blocked(self):
        runtime=self.pipeline();self.deliver(runtime)
        with self.repo.connection() as c:c.execute('DELETE FROM presence_outreach')
        self.advance(86401);self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)

    def test_pre_send_input_does_not_respond_to_future_message(self):
        runtime=self.pipeline(welcome=False);self.deliver(runtime)
        with self.repo.connection() as c:c.execute('DELETE FROM presence_outreach')
        self.advance(86401);self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)

    def test_busy_mute_survive_proactive_off_on(self):
        self.repo.now=lambda:1000
        self.repo.accept('我忙十二小时，静音两小时')
        with self.repo.connection() as c:
            busy,mute=self.repo.state(c)['busy_until'],self.repo.state(c)['mute_until']
            self.assertEqual((busy,mute),(44200,8200))
        self.controller.set_proactive_enabled(False);self.controller.set_proactive_enabled(True)
        with self.repo.connection() as c:
            self.assertEqual(self.repo.state(c)['busy_until'],busy)
            self.assertEqual(self.repo.state(c)['mute_until'],mute)

    def test_proactive_switch_does_not_cancel_pending_user_reply(self):
        self.controller.send('你好');epoch=self.controller.reply_epoch
        self.controller.set_proactive_enabled(False);self.controller.set_proactive_enabled(True)
        self.assertEqual(self.controller.reply_epoch,epoch)
        self.jobs.run();self.assertTrue(self.controller.poll().replies[0].persisted)

    def test_presence_mode_switch_does_not_cancel_prepared_user_reply(self):
        self.controller.send('你好');self.jobs.run();epoch=self.controller.reply_epoch
        self.controller.set_presence_mode(True,shadow=True)
        self.assertEqual(self.controller.reply_epoch,epoch)
        self.assertTrue(self.controller.poll().replies[0].persisted)

    def test_unrelated_proactive_template_not_blocked_by_study_boundary(self):
        runtime=self.pipeline(welcome=False)
        self.repo.accept('以后不要主动问我作业')
        self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)
        self.assertIn('蛋糕',self.rows()[0]['content'])

    def test_quoted_question_does_not_reopen_stopped_topic(self):
        self.repo.accept('别聊作业')
        self.controller.send('你刚说过“作业怎么做”，这句话我还记得。')
        self.controller.poll();self.model.assert_not_called()
        self.assertEqual(len(self.rows()),0)

    def test_legacy_reengaged_evidence_survives_upgrade_and_projection_loss(self):
        runtime=self.pipeline();self.deliver(runtime);self.repo.accept('你好')
        with self.repo.connection() as c:c.execute('DROP TABLE presence_interaction')
        restarted=PresenceRepository(now=lambda:self.wall.timestamp())
        with restarted.connection() as c:
            c.execute('DELETE FROM presence_outreach')
            restarted.recover_outreach(c)
            self.assertEqual(c.execute('SELECT state FROM presence_outreach').fetchone()[0],'reengaged')

    def test_validator_receives_actual_source_and_fixed_provider(self):
        import ai,json
        self.repo.accept('别聊作业')
        source=memory.save_message(self.cid,'user','请帮我解释作业怎么做？')
        policy=self.repo.reply_policy(source)
        class FakeProvider:
            def __init__(self):self.calls=[]
            def chat(inner,messages,**kwargs):
                inner.calls.append((messages,kwargs))
                if len(inner.calls)==1:return '作业可以先列出条件。'
                return json.dumps({'decision':'ALLOW','boundary_ids':[],'evidence':''})
        provider=FakeProvider()
        with ai.text_provider_scope(provider):
            prepared=ai.prepare_reply(self.cid,policy.revision,policy=policy)
        self.assertEqual(len(provider.calls),2)
        payload=json.loads(provider.calls[1][0][1]['content'])
        self.assertEqual(payload['source_text'],'请帮我解释作业怎么做？')
        self.assertEqual(prepared.decision,'ALLOW')
        self.assertIsNotNone(self.repo.commit_reply('verified',source,self.cid,prepared.text,policy.revision,prepared))

    def test_stricter_overlapping_boundary_cannot_be_overridden_by_current_permit(self):
        self.repo.accept('别聊作业');self.repo.accept('以后都不要谈作业')
        source=memory.save_message(self.cid,'user','请帮我做作业？')
        policy=self.repo.reply_policy(source)
        self.assertFalse(policy.may_generate)
        self.assertNotIn('study',policy.response_topics)

    def test_window_invalidation_replans_new_ticket_without_cancelling_reply(self):
        runtime=self.pipeline();runtime.evaluate()
        self.controller.invalidate_proactive();epoch=self.controller.reply_epoch
        self.deliver(runtime)
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.controller.reply_epoch,epoch)
        with self.repo.connection() as c:
            states=[r[0] for r in c.execute('SELECT status FROM pending_actions ORDER BY id')]
        self.assertEqual(states,['cancelled','completed'])

    def test_unanswered_status_not_reported_as_boundary(self):
        runtime=self.pipeline();self.deliver(runtime);self.advance(3601);runtime.evaluate()
        self.assertEqual(runtime.status_info.code,'unanswered')
        self.assertFalse(runtime.status_info.paused)
        self.assertNotIn('边界',runtime.status)
        self.assertIn('未回复',runtime.status)

    def test_cooldown_and_recovery_have_distinct_status_codes(self):
        runtime=self.pipeline();self.deliver(runtime);runtime.evaluate()
        self.assertEqual(runtime.status_info.code,'cooldown')
        from core.proactive_delivery import DeliveryBlocked
        runtime.started_with_history=True
        for reason in ('restart_cooldown','cross_day_observation','reconciliation_cooldown','unknown_commit','daily_limit'):
            with self.subTest(reason=reason),patch.object(self.delivery,'preflight',side_effect=DeliveryBlocked(reason)):
                runtime.evaluate();self.assertEqual(runtime.status_info.code,reason)

    def test_busy_mute_boundary_storage_and_database_have_distinct_status(self):
        runtime=self.pipeline(welcome=False)
        self.repo.accept('我忙两小时');runtime.evaluate()
        self.assertEqual(runtime.status_info.code,'busy');self.assertIn('至 ',runtime.status)
        self.repo.resume();self.repo.accept('静音');runtime.evaluate()
        self.assertEqual(runtime.status_info.code,'mute');self.assertIn('明确截止',runtime.status)
        self.repo.resume();self.repo.accept('别聊蛋糕');runtime.evaluate()
        self.assertEqual(runtime.status_info.code,'topic_boundary')
        self.repo.failed=True;runtime.evaluate();self.assertEqual(runtime.status_info.code,'presence_storage_failed')
        self.repo.failed=False
        with patch.object(self.delivery,'preflight',side_effect=sqlite3.OperationalError('locked')):
            runtime.evaluate();self.assertEqual(runtime.status_info.code,'database_busy')

    def test_preview_and_draft_status_clear_stale_blocker(self):
        runtime=self.pipeline(shadow=True);runtime.evaluate()
        self.assertEqual(runtime.status_info.code,'preview')
        self.ui=UIState('draft',True);runtime.evaluate();self.assertEqual(runtime.status_info.code,'draft')
        self.ui=UIState('',True);runtime.evaluate();self.assertEqual(runtime.status_info.code,'preview')

    def test_control_event_is_idempotent(self):
        self.repo.accept('别聊作业','same');rev=self.repo.revision()
        self.repo.accept('别聊作业','same');self.assertEqual(self.repo.revision(),rev)
        with self.repo.connection() as c:self.assertEqual(len(self.repo.blocked_topics(c)),1)

    def test_preference_body_mismatch_is_rejected(self):
        runtime=self.pipeline();runtime.evaluate();self.advance(3)
        with self.repo.connection() as c:c.execute("UPDATE presence_intent SET text='我看到你在游戏'")
        runtime.evaluate();self.assertEqual(len(self.rows()),0)


if __name__=='__main__':unittest.main()
