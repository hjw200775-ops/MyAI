"""Synthetic life/share/back-to-chat continuity regressions; no live models."""
import copy
import json
import threading
import unittest
from unittest.mock import patch

import memory
import life_continuity_test as life
import virtual_world_test as flow
from core.virtual_world import VirtualWorld, generate_plan
from core.grounded_dialogue import source_facts, generate


class LatestShareTests(unittest.TestCase):
    setUp = life.DurableLife.setUp
    task = life.DurableLife.task
    apply = life.DurableLife.apply
    started = life.DurableLife.started
    continuing = life.DurableLife.continuing

    def two_steps(self, share=True):
        aid = self.started()
        old = self.runtime.world.snapshot()['events'][-1]['id']
        new = self.apply(self.continuing(aid, share=share))
        self.assertIsNotNone(new)
        return aid, old, new

    def test_only_latest_effective_progress_is_shareable(self):
        _, old, new = self.two_steps()
        with memory.database_connection() as c:
            self.assertFalse(VirtualWorld.event_valid(c, old))
            self.assertTrue(VirtualWorld.event_valid(c, new))
        self.assertEqual(len(self.runtime.world.snapshot()['events']), 2)

    def test_private_new_step_does_not_leak_through_an_old_share(self):
        _, old, new = self.two_steps(share=False)
        with memory.database_connection() as c:
            self.assertFalse(VirtualWorld.event_valid(c, old))
            self.assertFalse(VirtualWorld.event_valid(c, new))
            self.assertEqual(c.execute('SELECT wants_share FROM virtual_event WHERE id=?',(old,)).fetchone()[0], 1)

    def test_invalid_newer_source_does_not_suppress_valid_history(self):
        _, old, new = self.two_steps()
        source = memory.save_message(self.cid, 'user', '合成来源')
        with memory.database_connection() as c:
            c.execute("UPDATE virtual_event SET source=?,source_digest='synthetic-invalid' WHERE id=?",(source,new))
            self.assertTrue(VirtualWorld.event_valid(c, old))
            self.assertFalse(VirtualWorld.event_valid(c, new))

    def test_another_activity_does_not_supersede_this_activity(self):
        aid, _, _ = self.two_steps()
        closed = self.apply(life.plan(action='complete', activity_id=aid, step_taken='把纸船底部撑开',
            progress='把纸船底部撑开，让纸船立稳了', next_step='', outcome='finished'))
        self.assertIsNotNone(closed)
        other = self.apply(life.plan(title='画一张小地图', topic='地图', purpose='看看虚拟街道怎么排列',
            step_taken='在纸上画出一条小路', progress='在纸上画出一条小路，小路连上了',
            thought='小路相连挺清楚', next_step='给小路标记方向', done_when='小地图标出方向'))
        self.assertIsNotNone(other)
        with memory.database_connection() as c:
            self.assertTrue(VirtualWorld.event_valid(c, closed))
            self.assertTrue(VirtualWorld.event_valid(c, other))

    def test_tick_retires_old_pending_share_but_keeps_events(self):
        self.started()
        self.runtime.autonomy.tick(self.cid, self.wall)
        with memory.database_connection() as c:
            old = c.execute("SELECT id,world_event FROM autonomy_thought WHERE kind='virtual_world_share'").fetchone()
        self.assertIsNotNone(old)
        aid = self.runtime.world.snapshot()['activities'][0]['id']
        self.assertIsNotNone(self.apply(self.continuing(aid)))
        self.runtime.autonomy.tick(self.cid, self.wall)
        with memory.database_connection() as c:
            row = c.execute('SELECT status,reason FROM autonomy_thought WHERE id=?',(old['id'],)).fetchone()
            self.assertEqual(tuple(row), ('expired','world_event_unavailable'))
            self.assertEqual(c.execute('SELECT COUNT(*) FROM virtual_event').fetchone()[0], 2)

    def test_rest_keeps_pending_plan_but_does_not_share_old_stage(self):
        aid=self.started()
        old=self.runtime.world.snapshot()['events'][-1]['id']
        paused=self.apply(life.plan(action='rest',activity_id=aid,step_taken='',outcome='resting',
                                   progress='坐下休息一会儿',thought='想先等一等'))
        self.assertIsNotNone(paused)
        snapshot=self.runtime.world.snapshot()
        self.assertEqual(snapshot['activities'][0]['next_step'],'把纸船两边折起')
        with memory.database_connection() as c:
            self.assertFalse(VirtualWorld.event_valid(c,old))
            self.assertFalse(VirtualWorld.event_valid(c,paused))


class ShareCommitTests(unittest.TestCase):
    setUp = flow.WorldTests.setUp
    advance = flow.WorldTests.advance
    start = flow.WorldTests.start
    finish = flow.WorldTests.finish
    sent = flow.WorldTests.sent
    greet = flow.WorldTests.greet
    plan = flow.WorldTests.plan
    user = flow.WorldTests.user

    def add_next_stage(self, share=True):
        task=life.DurableLife.task(self)
        result=generate_plan(task,[],self.wall)
        self.assertIsNotNone(result.plan,result.error)
        event=self.runtime.world.apply(task,{**result.plan,'share':share},self.wall.timestamp())
        self.assertIsNotNone(event)
        return event

    def test_runtime_selects_latest_share_after_several_steps(self):
        self.plan()
        latest=self.add_next_stage()
        self.model=flow.fixtures.Model();self.selected=self.model
        self.advance(6*3600)
        request=self.start()
        with memory.database_connection() as c:
            event=c.execute('SELECT world_event FROM autonomy_thought WHERE id=?',(request.thought_id,)).fetchone()[0]
        self.assertEqual(event,latest)
        self.finish()
        self.assertEqual(self.sent(),2)
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT shared_send_key FROM virtual_event WHERE id=?',(latest,)).fetchone()[0],request.ticket.send_key)

    def test_private_latest_stage_is_not_delivered_via_old_thought(self):
        self.plan();self.add_next_stage(share=False)
        self.advance(6*3600)
        self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.assertEqual(self.sent(),1)

    def test_new_progress_before_commit_invalidates_old_candidate(self):
        self.plan()
        self.advance(6*3600)
        request = self.start()
        self.jobs.run()
        task = life.DurableLife.task(self)
        result = generate_plan(task, [], self.wall)
        self.assertIsNotNone(result.plan, result.error)
        self.assertIsNotNone(self.runtime.world.apply(task, result.plan, self.wall.timestamp()))
        self.runtime.pump()
        self.assertEqual(self.sent(), 1)
        with memory.database_connection() as c:
            self.assertIsNone(c.execute('SELECT shared_send_key FROM virtual_event WHERE id=(SELECT world_event FROM autonomy_thought WHERE id=?)',
                                      (request.thought_id,)).fetchone()[0])

    def test_new_stage_after_delivery_keeps_receipt_and_chat_anchor(self):
        from context import ContextBuilder
        from core.grounded_dialogue import read_facts
        self.plan()
        self.advance(6*3600)
        request = self.start(); self.finish()
        with memory.database_connection() as c:
            receipt = tuple(c.execute('SELECT * FROM proactive_sent WHERE send_key=?',(request.ticket.send_key,)).fetchone())
        task = life.DurableLife.task(self)
        result = generate_plan(task, [], self.wall)
        self.assertIsNotNone(result.plan, result.error)
        new = self.runtime.world.apply(task, result.plan, self.wall.timestamp())
        self.assertIsNotNone(new)
        self.user('后来怎么样了？')
        facts = read_facts(ContextBuilder().build_messages(self.cid)[0]['content'])
        self.assertIsNotNone(facts)
        self.assertIn('留白', facts['recent_results'][-1])
        with memory.database_connection() as c:
            self.assertEqual(tuple(c.execute('SELECT * FROM proactive_sent WHERE send_key=?',(request.ticket.send_key,)).fetchone()), receipt)
        self.assertEqual(self.sent(), 2)


def world():
    return {'activities':[{'id':1,'title':'折纸船','status':'completed','phase':'completed','next_step':'','done_when':'纸船立稳'}],
            'events':[{'id':1,'activity_id':1,'progress':'把纸对折并压平折线','thought':'想把两边折起',
                       'step_taken':'把纸对折','outcome':'progressed'},
                      {'id':2,'activity_id':1,'progress':'把纸船底部撑开，让纸船立稳了','thought':'有点想歇一会儿',
                       'step_taken':'把纸船底部撑开','outcome':'finished'}]}


class ReplyFactTests(unittest.TestCase):
    def captured(self, facts, query):
        captured = {}
        class Stop(Exception): pass
        def options(value):
            captured.update(value)
            raise Stop()
        with patch('core.grounded_dialogue.record_options', side_effect=options):
            with self.assertRaises(Stop):
                generate(object(), facts, query, [], threading.Event(), user_turn=True)
        return captured

    def test_recent_metadata_matches_each_corresponding_event(self):
        facts = source_facts(world(),1,recent=True)
        self.assertEqual(facts.get('recent_events'), [world()['events'][1]])

    def test_later_and_next_question_advance_the_whole_record_together(self):
        facts = source_facts(world(),1,recent=True)
        before = copy.deepcopy(facts)
        for query in ('后来怎么样？','那接下来想做什么？'):
            with self.subTest(query=query):
                used = self.captured(facts, query)
                for field in ('progress','thought','step_taken','outcome'):
                    self.assertEqual(used[field],world()['events'][1][field])
                self.assertEqual(used['next_step'],'')
        self.assertEqual(facts,before)

    def test_why_question_keeps_original_shared_step(self):
        facts = source_facts(world(),1,recent=True)
        used = self.captured(facts, '当时为什么先对折？')
        self.assertEqual(used['progress'],facts['progress'])
        self.assertEqual(used['step_taken'],'把纸对折')

    def test_legacy_result_without_metadata_cannot_borrow_old_step(self):
        facts = {'progress':'把纸对折','step_taken':'把纸对折','outcome':'progressed',
                 'recent_results':['纸船立稳了']}
        used = self.captured(facts,'后来怎么样？')
        self.assertEqual(used.get('step_taken',''),'')
        self.assertEqual(used.get('outcome',''),'')

    def test_mismatching_new_metadata_is_not_borrowed(self):
        facts=source_facts(world(),1,recent=True)
        facts['recent_events'][-1]['progress']='另一条不匹配的结果'
        used=self.captured(facts,'后来怎么样？')
        self.assertEqual(used['progress'],facts['recent_results'][-1])
        self.assertEqual(used['step_taken'],'')
        self.assertEqual(used['outcome'],'')

    def test_independent_followup_review_uses_same_new_result_as_writer(self):
        import ai
        from core.dialogue_context import DialogueFrame
        from core.grounded_dialogue import START,END
        facts=source_facts(world(),1,recent=True)
        query='那你接下来想做什么？'
        messages=[{'role':'system','content':'【与你这轮聊天有关的生活记忆】'+START+json.dumps(facts,ensure_ascii=False)+END},
                  {'role':'assistant','content':'我把纸对折了。'},{'role':'user','content':query}]
        frame=DialogueFrame('continue',query,'我把纸对折了。',1)
        with patch('ai.get_default_provider',return_value=object()),patch('ai._llm_chat',return_value=json.dumps(
                {'evidence':'我想先歇一会儿','decision':'ALLOW'},ensure_ascii=False)) as call:
            self.assertEqual(ai._followup_quality(messages,frame,'我想先歇一会儿。'),'')
        used=json.loads(call.call_args.args[0][-1]['content'])['life_records']
        self.assertEqual(used['progress'],world()['events'][-1]['progress'])
        self.assertEqual(used['next_step'],'')


if __name__ == '__main__':
    unittest.main()
