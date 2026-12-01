"""V1.7.1 acceptance: synthetic model, clocks, UI, database and transactions."""
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest

import autonomous_presence_test as fixtures
import memory
from core.proactive_delivery import UnknownCommit
from core.virtual_world import VirtualWorld, parse_plan
from user_activity import ActivityState


class WorldModel(fixtures.Model):
    transform = None

    def chat(self,messages,**kwargs):
        if '虚拟世界规划器' in messages[0]['content']:
            plan = json.loads(super().chat(messages,**kwargs))
            return json.dumps(self.transform(plan) if self.transform else plan,ensure_ascii=False)
        if '【这次主动表达的缘由】' in messages[0]['content'] and '自己的活动有了想分享的进展' in messages[0]['content']:
            self.calls.append(messages)
            self.outputs += 1
            return json.dumps({'send':True,'text':'我在活动笔记里记下了要试一个新的节奏组合。雨滴那种疏密不均的感觉挺有趣，你更喜欢整齐还是自由的节奏？'},ensure_ascii=False)
        return super().chat(messages,**kwargs)


class WorldTests(unittest.TestCase):
    advance = fixtures.RuntimeTests.advance
    start = fixtures.RuntimeTests.start
    finish = fixtures.RuntimeTests.finish
    sent = fixtures.RuntimeTests.sent

    def setUp(self):
        fixtures.RuntimeTests.setUp(self)
        self.model = WorldModel()
        self.selected = self.model

    def user(self,text):
        self.controller.invalidate_proactive()
        self.controller.presence.accept(text)
        mid = memory.save_message(self.controller.conversation_id,'user',text)
        with memory.database_connection() as c:
            c.execute('UPDATE messages SET created_at=? WHERE id=?',(self.wall.isoformat(),mid))
        return mid

    def greet(self):
        self.start()
        self.finish()
        self.assertEqual(self.sent(),1)

    def plan(self, *, share=True, source=False):
        self.greet()
        if source:
            self.user('我喜欢自由变化的旋律')
        self.advance(901 if source else 121)
        self.model.silent = not share
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.world_job,self.runtime.status)
        self.finish()
        self.model.silent = False
        self.assertEqual(len(self.runtime.world.snapshot()['events']),1)

    def begin_plan(self):
        self.greet()
        self.advance(121)
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.world_job,self.runtime.status)

    def test_world_plan_records_concrete_activity_thought_and_interest(self):
        self.plan()
        snapshot = self.runtime.world.snapshot()
        self.assertEqual(snapshot['activities'][0]['title'],'构思一段雨声旋律的活动笔记')
        self.assertEqual(snapshot['activities'][0]['stage'],1)
        self.assertIn('疏密',snapshot['events'][0]['thought'])
        self.assertEqual(snapshot['interests'][0]['label'],'节奏设计')
        self.assertEqual(self.sent(),1)

    def test_private_thought_does_not_become_a_public_message(self):
        self.plan(share=False)
        self.advance(31)
        self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.assertEqual(self.sent(),1)
        self.assertEqual(len(self.runtime.world.snapshot()['events']),1)

    def test_world_event_generates_a_specific_topic_and_commits(self):
        self.plan()
        self.advance(6*3600)
        request = self.start()
        self.assertEqual(self.runtime.current_thought['kind'],'virtual_world_share')
        self.finish()
        self.assertEqual(self.sent(),2)
        snapshot = self.runtime.world.snapshot()
        self.assertEqual(snapshot['events'][0]['shared_send_key'],request.ticket.send_key)
        with memory.database_connection() as c:
            row = c.execute('SELECT content FROM messages WHERE role=\'assistant\' ORDER BY id DESC LIMIT 1').fetchone()
            self.assertIn('雨滴',row[0])
        self.assertIn('疏密',self.model.calls[-2][0]['content'])

    def test_elapsed_time_does_not_fabricate_completed_steps(self):
        self.plan(share=False)
        before = self.runtime.world.snapshot()
        self.advance(3601)
        self.runtime.autonomy.tick(self.cid,self.wall)
        after = self.runtime.world.snapshot()
        self.assertEqual(before['activities'],after['activities'])
        self.assertEqual(before['events'],after['events'])

    def test_activity_continues_across_real_planning_steps(self):
        self.plan(share=False)
        before = self.runtime.world.snapshot()
        self.advance(1801)
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.world_job)
        self.finish()
        after = self.runtime.world.snapshot()
        self.assertEqual(after['activities'][0]['id'],before['activities'][0]['id'])
        self.assertEqual(after['activities'][0]['stage'],2)
        self.assertEqual(len(after['events']),2)
        self.assertEqual(after['state']['revision'],2)

    def test_model_can_complete_an_activity(self):
        self.plan(share=False)
        self.advance(30)
        self.runtime.evaluate()
        self.finish()
        self.assertEqual('试一个新的节奏组合',self.runtime.world.snapshot()['events'][-1]['note_content'])
        goal=self.runtime.world.snapshot()['activities'][0]['done_when']
        self.model.transform = lambda p:{**p,'action':'complete','done_when':goal,'progress':p['step_taken']+'，旋律草稿完成并收进笔记','next_step':'','outcome':'finished'}
        self.advance(1801)
        self.runtime.evaluate()
        self.finish()
        snapshot = self.runtime.world.snapshot()
        self.assertEqual(snapshot['activities'][0]['status'],'completed')
        # Completing the saved step does not also file the score in a notebook.
        self.assertEqual('给旋律插入一段留白',snapshot['events'][-1]['note_content'])
        self.assertNotIn('给旋律插入一段留白',snapshot['events'][-1]['progress'])
        self.assertNotIn('收进',snapshot['events'][-1]['progress'])

    def test_interests_can_differ_from_user_and_persist(self):
        self.model.transform = lambda p:{**p,'interest':{'label':'整齐节奏','preference':-.6,'reason':'比起整齐更喜欢自由变化'}}
        self.plan(share=False)
        again = VirtualWorld(self.controller.presence.connection).snapshot()
        self.assertEqual(again['interests'][0]['preference'],-.6)
        self.assertEqual(again,self.runtime.world.snapshot())

    def test_world_is_shared_across_conversations(self):
        self.plan(share=False)
        before = self.runtime.world.snapshot()
        new = self.controller.new_conversation()
        self.assertNotEqual(new,self.cid)
        self.assertEqual(before,self.runtime.world.snapshot())
        self.advance(9)
        self.start()
        self.finish()
        self.assertIn('构思一段雨声旋律',self.model.calls[-2][0]['content'])

    def test_ordinary_reply_reads_world_activity_and_own_thought(self):
        self.plan(share=False)
        self.user('你刚才在想什么？')
        from context import default_context_builder
        prompt = default_context_builder.build_messages(self.cid)[0]['content']
        self.assertIn('与你这轮聊天有关的生活记忆',prompt)
        self.assertIn('疏密不均',prompt)
        self.assertIn('还没跟用户分享过',prompt)

    def test_world_panel_shows_specific_progress(self):
        self.plan(share=False)
        text = self.controller.virtual_world_summary()
        self.assertIn('构思一段雨声旋律',text)
        self.assertIn('节奏组合',text)
        self.assertIn('疏密不均',text)
        self.assertNotIn('角色生活模拟',text)

    def test_new_empty_chat_opens_without_a_fake_user_message(self):
        old_user = self.user('之前聊过音乐')
        new = self.controller.new_conversation()
        self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.advance(9)
        request = self.start()
        self.assertEqual(request.ticket.conversation_id,new)
        self.assertEqual(self.runtime.current_thought['kind'],'EMPTY_CHAT_OPENING')
        self.finish()
        with memory.database_connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE role='user'").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND role='user'",(new,)).fetchone()[0],0)
            self.assertEqual(c.execute('SELECT id FROM messages WHERE role=\'user\'').fetchone()[0],old_user)

    def test_new_chat_typing_defers_opener(self):
        self.user('旧聊天')
        self.controller.new_conversation()
        self.advance(9)
        self.ui = fixtures.UIState('刚开始输入',True)
        self.runtime.evaluate()
        self.assertFalse(self.jobs.jobs)
        self.ui = fixtures.UIState('',True)
        self.assertIsNotNone(self.start())

    def test_user_message_cancels_empty_chat_opener(self):
        self.user('旧聊天')
        new = self.controller.new_conversation()
        self.user('我先说')
        self.advance(9)
        self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        with memory.database_connection() as c:
            row = c.execute('SELECT status FROM autonomy_thought WHERE dedupe=?',(f'opening:{new}',)).fetchone()
            self.assertEqual(row[0],'silent')

    def test_user_message_during_opener_generation_discards_old_body(self):
        self.user('旧聊天')
        self.controller.new_conversation()
        self.advance(9)
        self.start()
        self.jobs.run()
        self.user('我已经开口了')
        self.runtime.pump()
        self.assertEqual(self.sent(),0)

    def test_reopening_same_empty_chat_does_not_duplicate_candidate(self):
        self.user('旧聊天')
        new = self.controller.new_conversation()
        for _ in range(5):
            self.controller.switch_conversation(self.cid)
            self.controller.switch_conversation(new)
        with memory.database_connection() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM autonomy_thought WHERE cid=? AND kind='EMPTY_CHAT_OPENING'",(new,)).fetchone()[0],1)

    def test_opening_still_obeys_global_burst_cooldown(self):
        self.greet()
        self.controller.new_conversation()
        self.advance(9)
        self.runtime.evaluate()
        self.assertFalse(self.jobs.jobs)
        self.assertEqual(self.runtime.status_info.code,'cooldown')
        self.advance(121)
        self.start()
        self.finish()
        self.assertEqual(self.sent(),2)

    def test_no_notice_means_no_private_planning_or_public_calls(self):
        self.controller.user_settings = replace(self.controller.user_settings,proactive_notice_seen=False)
        self.runtime.evaluate()
        self.assertEqual(self.model.calls,[])
        self.assertFalse(self.jobs.jobs)
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_preview_never_calls_private_planner(self):
        self.controller.user_settings = replace(self.controller.user_settings,presence_shadow_mode=True)
        self.runtime.evaluate()
        self.advance(3601)
        self.runtime.evaluate()
        self.assertEqual(self.model.calls,[])
        self.assertFalse(self.jobs.jobs)

    def test_explicit_off_stops_private_planning(self):
        self.controller.set_proactive_enabled(False)
        self.runtime.evaluate()
        self.assertFalse(self.jobs.jobs)
        self.assertEqual(self.model.calls,[])

    def test_background_permission_still_applies_to_private_planning(self):
        self.greet()
        self.advance(121)
        self.ui = fixtures.UIState('',False,True)
        self.controller.user_settings = replace(self.controller.user_settings,background_proactive_enabled=False)
        count = len(self.model.calls)
        self.runtime.evaluate()
        self.assertFalse(self.jobs.jobs)
        self.assertEqual(len(self.model.calls),count)

    def test_world_can_continue_while_user_is_away_without_sending(self):
        self.greet()
        self.advance(121)
        self.activity_state = ActivityState(1800,None,'synthetic',False,False,True)
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.world_job)
        self.finish()
        self.advance(31)
        self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.assertEqual(self.sent(),1)
        self.assertEqual(len(self.runtime.world.snapshot()['events']),1)

    def test_two_unanswered_does_not_stop_private_world(self):
        self.plan()
        self.advance(6*3600)
        self.start()
        self.finish()
        self.assertEqual(self.sent(),2)
        self.advance(1801)
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.world_job)
        self.finish()
        self.assertEqual(len(self.runtime.world.snapshot()['events']),2)
        self.assertEqual(self.sent(),2)

    def test_late_plan_after_user_message_is_not_saved(self):
        self.begin_plan()
        self.jobs.run()
        self.user('我回来了')
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_provider_switch_rejects_late_plan(self):
        self.begin_plan()
        self.jobs.run()
        self.selected = WorldModel()
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_provider_config_change_rejects_late_plan(self):
        self.begin_plan()
        self.jobs.run()
        self.model.config = object()
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_expired_private_plan_is_not_saved(self):
        self.begin_plan()
        self.jobs.run()
        self.advance(301)
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_reconstruction_preserves_inflight_planning_backoff(self):
        self.begin_plan()
        again = VirtualWorld(self.controller.presence.connection)
        self.assertFalse(again.due(self.wall.timestamp()))
        self.assertIsNone(again.claim(self.wall.timestamp()))

    def test_model_can_rest_without_inventing_an_activity(self):
        self.model.transform = lambda p:{**p,'action':'rest','activity_id':None,'title':'','topic':'',
            'place':'','purpose':'','progress':'在虚拟房间安静地待了一会','thought':'想先把刚才的念头放一放',
            'question':'','interest':None,'share':False,'step_taken':'','outcome':'resting'}
        self.plan(share=False)
        snapshot = self.runtime.world.snapshot()
        self.assertEqual(snapshot['activities'],[])
        self.assertEqual(snapshot['events'][0]['kind'],'rest')

    def test_boundary_change_rejects_late_plan(self):
        self.begin_plan()
        self.jobs.run()
        self.controller.presence.accept('以后不要聊音乐')
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_disabled_after_generation_rejects_late_plan(self):
        self.begin_plan()
        self.jobs.run()
        self.controller.set_proactive_enabled(False)
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_exit_rejects_late_plan_without_storage_write(self):
        self.begin_plan()
        self.jobs.run()
        self.runtime.close()
        self.runtime.pump()
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_invalid_plan_backs_off_instead_of_api_every_tick(self):
        self.begin_plan()
        self.model.transform = lambda p:{**p,'next_minutes':0}
        self.finish()
        count = len(self.model.calls)
        for _ in range(5):
            self.advance(30)
            self.runtime.evaluate()
        self.assertEqual(len(self.model.calls),count)
        self.assertFalse(self.jobs.jobs)
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_independent_reviewer_can_deny_private_plan(self):
        self.begin_plan()
        self.model.deny = True
        self.finish()
        self.assertEqual(self.runtime.world.snapshot()['activities'],[])

    def test_existing_activity_cannot_be_overwritten_by_second_start(self):
        self.plan(share=False)
        self.advance(30)
        self.runtime.evaluate()
        self.finish()
        before=self.runtime.world.snapshot()
        self.advance(1801)
        self.model.transform = lambda p:{**p,'action':'start','activity_id':None}
        self.runtime.evaluate()
        self.finish()
        snapshot = self.runtime.world.snapshot()
        self.assertEqual(len(snapshot['activities']),1)
        self.assertEqual(snapshot['activities'][0]['stage'],before['activities'][0]['stage'])
        self.assertEqual(snapshot['events'],before['events'])

    def test_source_edit_hides_derived_activity_and_blocks_share(self):
        self.plan(source=True)
        with memory.database_connection() as c:
            c.execute("UPDATE messages SET content='已经不是原来的话题' WHERE role='user'")
        self.assertEqual(self.runtime.world.snapshot()['activities'],[])
        self.advance(31)
        self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.assertEqual(self.sent(),1)

    def test_delete_source_cascades_private_history_and_candidates(self):
        self.plan(source=True)
        with memory.database_connection() as c:
            c.execute("DELETE FROM messages WHERE role='user'")
            self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_activity').fetchone()[0],0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_event').fetchone()[0],0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_interest').fetchone()[0],0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM autonomy_thought WHERE world_event IS NOT NULL').fetchone()[0],0)

    def test_delete_origin_conversation_removes_derived_world(self):
        self.plan(share=False)
        self.controller.new_conversation()
        memory.delete_conversation(self.cid)
        snapshot = self.runtime.world.snapshot()
        self.assertEqual(snapshot['activities'],[])
        self.assertEqual(snapshot['events'],[])

    def test_public_commit_rollback_preserves_unshared_event(self):
        self.plan()
        self.advance(6*3600)
        request = self.start()
        self.jobs.run()
        result = self.runtime.queue.get_nowait()
        with self.assertRaises(RuntimeError):
            self.delivery.commit(request.ticket,result.text,final_review=lambda:True,
                validate=lambda c:self.runtime._validate(c,request,result.text,result.proof),
                fault=lambda point:(_ for _ in ()).throw(RuntimeError('synthetic')) if point=='ledger' else None)
        self.assertEqual(self.sent(),1)
        self.assertIsNone(self.runtime.world.snapshot()['events'][0]['shared_send_key'])

    def test_public_unknown_commit_never_reshares_world_event(self):
        self.plan()
        self.advance(6*3600)
        request = self.start()
        self.jobs.run()
        result = self.runtime.queue.get_nowait()
        with self.assertRaises(UnknownCommit):
            self.delivery.commit(request.ticket,result.text,final_review=lambda:True,
                validate=lambda c:self.runtime._validate(c,request,result.text,result.proof),
                fault=lambda point:(_ for _ in ()).throw(RuntimeError('synthetic')) if point=='after_commit' else None)
        self.runtime.inflight = None
        self.runtime.reconcile_delivery()
        self.assertEqual(self.sent(),2)
        self.assertEqual(self.runtime.world.snapshot()['events'][0]['shared_send_key'],request.ticket.send_key)
        with memory.database_connection() as c:
            eid = self.runtime.world.snapshot()['events'][0]['id']
            self.assertFalse(self.runtime.world.event_valid(c,eid))

    def test_global_world_event_cannot_be_shared_in_two_chats(self):
        self.plan()
        self.advance(6*3600)
        self.start()
        self.finish()
        eid = self.runtime.world.snapshot()['events'][0]['id']
        new = self.controller.new_conversation()
        self.runtime.autonomy.tick(new,self.wall)
        with memory.database_connection() as c:
            self.assertFalse(self.runtime.world.consume(c,eid,'another-send-key'))
        self.assertEqual(self.sent(),2)


class PlanShapeTests(unittest.TestCase):
    def test_plan_rejects_arbitrary_extra_instructions(self):
        with self.assertRaises(ValueError):
            parse_plan(json.dumps({'command':'turn off preview'}))

    def test_plan_schema_rejects_boolean_ids_nan_and_unsafe_intervals(self):
        sample = dict(action='start',activity_id=None,title='写一段旋律',topic='旋律',place='虚拟书桌',purpose='试试变化',
            progress='写了一个虚拟片段',thought='短句也可以有变化',question='',interest=None,next_minutes=30,share=False)
        for changes in ({'activity_id':True},{'next_minutes':True},{'next_minutes':1440},{'share':1},
                        {'interest':{'label':'旋律','preference':float('nan'),'reason':'变化'}}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                parse_plan(json.dumps({**sample,**changes}))


if __name__ == '__main__':
    unittest.main()
