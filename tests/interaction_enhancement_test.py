import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import ai
import memory
import autonomous_presence_test as fixtures
import life_continuity_test as life
from core.interaction_decision import candidate_adjustment, classify_decision, feedback_kind, lifecycle_rows
from core.virtual_world import VirtualWorld
from llm.diagnostics import empty_response_error


class TopicTests(unittest.TestCase):
    setUp = fixtures.RuntimeTests.setUp
    advance = fixtures.RuntimeTests.advance

    def input(self, text):
        self.controller.presence.accept(text)
        mid = memory.save_message(self.cid, 'user', text)
        with memory.database_connection() as c:
            c.execute('UPDATE messages SET created_at=? WHERE id=?',(self.wall.isoformat(),mid))
        self.controller.presence.record_topic_input(mid)
        self.runtime.autonomy.tick(self.cid,self.wall)
        return mid

    def states(self):
        with memory.database_connection() as c:
            return lifecycle_rows(c,self.cid)

    def thought(self, kind):
        with memory.database_connection() as c:
            row = c.execute('SELECT * FROM autonomy_thought WHERE cid=? AND kind=? ORDER BY id DESC LIMIT 1',
                            (self.cid,kind)).fetchone()
            self.assertIsNotNone(row,kind)
            return dict(row)

    def eligible(self,row):
        with memory.database_connection() as c:
            return candidate_adjustment(c,row,self.wall.timestamp())

    def test_explicit_closure_pivots_to_distinct_open_topic(self):
        self.input('这个蛋糕配方还想研究。')
        self.input('复习考试还要看一章。')
        self.input('考试已经解决了。')
        self.assertEqual(self.states()['study']['lifecycle'],'RESOLVED')
        row = self.thought('interaction_start')
        self.assertTrue(row['basis'].startswith('cake：'))
        self.advance(360)
        with memory.database_connection() as c:
            decision = self.runtime._candidate(c,self.wall)
        self.assertEqual(decision.behavior,'START_TOPIC')

    def test_positive_continuation_and_opinion_are_source_bound(self):
        self.input('蛋糕可以试试清淡口味。')
        self.input('有意思，继续聊。')
        row = self.thought('interaction_continue')
        self.assertEqual(self.eligible(row),0)
        self.input('我不同意蛋糕只看外观。')
        self.assertIsNone(self.eligible(row))
        opinion = self.thought('interaction_opinion')
        self.assertEqual(classify_decision(opinion,'ready',None).behavior,'EXPRESS_OPINION')
        other = self.controller.new_conversation('B')
        with memory.database_connection() as c:
            self.assertEqual(lifecycle_rows(c,other),{})
        self.assertEqual(self.eligible(opinion),0)
        self.input('不要再跟我聊蛋糕。')
        self.assertIsNone(self.eligible(opinion))

    def test_switch_pause_and_explicit_resume(self):
        self.input('这个蛋糕还可以再试。')
        self.input('换个话题，聊聊考试。')
        self.assertEqual(self.states()['cake']['lifecycle'],'PAUSED')
        self.assertEqual(self.states()['study']['lifecycle'],'OPEN')
        self.input('蛋糕买了材料。')
        self.assertEqual(self.states()['cake']['lifecycle'],'PAUSED')
        self.input('继续聊蛋糕。')
        self.assertEqual(self.states()['cake']['lifecycle'],'OPEN')

    def test_resolved_topic_is_not_recreated_by_restart_or_plain_mention(self):
        self.input('蛋糕还在准备。')
        self.input('蛋糕就聊到这。')
        self.input('蛋糕是甜点。')
        self.runtime.autonomy.tick(self.cid,self.wall)
        self.assertEqual(self.states()['cake']['lifecycle'],'RESOLVED')
        self.assertEqual(classify_decision(None,'motivation_wait',None).behavior,'SILENCE')
        self.assertEqual(classify_decision(None,'night_mode',None).behavior,'DEFER')

    def test_feedback_is_attributed_once_and_adjusts_candidate_score(self):
        self.input('蛋糕可以试试清淡口味。')
        self.input('有意思，继续聊。')
        old = self.thought('interaction_continue')
        receipt = memory.save_message(self.cid,'assistant','我更想先试小份，看蛋糕口感。')
        with memory.database_connection() as c:
            self.assertTrue(self.runtime.autonomy.consume(c,old['id'],'test-send',self.wall.timestamp()))
            c.execute('INSERT INTO proactive_sent(send_key,action_id,message_id,conversation_id,checked_utc) VALUES(?,?,?,?,?)',
                      ('test-send',1000,receipt,self.cid,self.wall.isoformat()))
        self.input('挺有意思，继续聊蛋糕。')
        new = self.thought('interaction_continue')
        self.assertAlmostEqual(self.eligible(new),.07)
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT kind FROM presence_topic_feedback').fetchone()[0],'POSITIVE')

    def test_contextual_generation_cannot_reask_known_flavor_or_just_agree(self):
        from core.interaction_decision import expression_issue
        history = [{'role':'user','content':'我想试清淡的蛋糕，不想用厚奶油。'}]
        self.assertEqual(expression_issue('你平时更喜欢甜还是咸一点的？',history,'interaction_continue'),'repeated_expression')
        self.assertEqual(expression_issue('就按你说的来，外观随便。',history,'interaction_opinion'),'unreasoned_agreement')
        self.assertEqual(expression_issue('我偏爱薄薄涂一层奶油，因为切开时不容易遮掉蛋香。',history,'interaction_opinion'),'')
        self.assertEqual(expression_issue('你准备用多大的模具？',history,'interaction_continue'),'')

    def test_feedback_does_not_confuse_disinterest_with_refusal(self):
        self.assertEqual(feedback_kind('挺有意思'),'POSITIVE')
        self.assertEqual(feedback_kind('先不聊这个'),'DISINTERESTED')
        self.assertEqual(feedback_kind('换个话题'),'TOPIC_SWITCHED')
        self.assertEqual(feedback_kind('不要继续',True),'REJECTED')
        self.assertEqual(feedback_kind('好'),'NEUTRAL')


class PlannedLife(unittest.TestCase):
    setUp = fixtures.RuntimeTests.setUp
    task = life.DurableLife.task
    apply = life.DurableLife.apply

    def test_goal_execution_and_completion_have_separate_durable_events(self):
        goal = self.runtime.world.apply(self.task(),life.plan(),self.wall.timestamp(),stage_start=True)
        self.assertIsNotNone(goal)
        restored = VirtualWorld(memory.database_connection).snapshot()
        activity, = restored['activities']
        self.assertEqual((activity['status'],activity['stage']),('planned',0))
        self.assertEqual(restored['events'],[])
        from core.virtual_world import plan_messages
        prompt = plan_messages(restored,[],(),self.wall)[0]['content']
        self.assertIn('step_taken 原样填写：'+activity['next_step'],prompt)
        self.assertNotIn('自己挑一件',prompt)
        aid = activity['id']
        premature = life.plan(action='complete',activity_id=aid,next_step='',outcome='finished')
        self.assertIsNone(self.apply(premature))
        with memory.database_connection() as c:
            self.assertFalse(VirtualWorld.event_valid(c,goal))
        progress = life.plan(action='continue',activity_id=aid)
        self.assertIsNotNone(self.apply(progress))
        self.assertEqual(self.runtime.world.snapshot()['activities'][0]['status'],'active')
        finish = life.plan(action='complete',activity_id=aid,step_taken='把纸船两边折起',
            progress='把纸船两边折起，纸船能立起来了',next_step='',outcome='finished')
        completed = self.apply(finish)
        self.assertIsNotNone(completed)
        self.assertEqual(self.runtime.world.snapshot()['activities'][0]['status'],'completed')
        with memory.database_connection() as c:
            self.assertTrue(VirtualWorld.event_valid(c,completed))


class ResponseRecovery(unittest.TestCase):
    def test_windows_ime_probe_uses_native_handle_width(self):
        import ctypes
        from ctypes import wintypes
        from unittest.mock import Mock
        from ui import platform_win
        hwnd, context = 0x123456789, 0x234567890
        user = SimpleNamespace(GetFocus=Mock(return_value=hwnd))
        ime = SimpleNamespace(ImmGetContext=Mock(return_value=context),
            ImmGetCompositionStringW=Mock(return_value=6),ImmReleaseContext=Mock())
        with patch.object(platform_win.sys,'platform','win32'), patch.object(
                ctypes,'windll',SimpleNamespace(user32=user,imm32=ime),create=True):
            self.assertTrue(platform_win.ime_is_composing())
        self.assertIs(user.GetFocus.restype,wintypes.HWND)
        self.assertIs(ime.ImmGetContext.restype,wintypes.HANDLE)
        self.assertEqual(ime.ImmGetCompositionStringW.argtypes[0],wintypes.HANDLE)
        ime.ImmReleaseContext.assert_called_once_with(hwnd,context)

    def test_proactive_empty_recovery_is_bounded_and_keeps_silence(self):
        import threading
        from unittest.mock import Mock
        from core.proactive_generation import generate_with_empty_recovery
        rows = [{'role':'system','content':'测试主动消息。'}]
        empty = empty_response_error('DeepSeek')
        for recovery,expected in [
            ('{"send":true,"text":"我喜欢简单的旋律。"}',('我喜欢简单的旋律。','')),
            ('{"send":false,"text":""}',('','silent')),
            (empty,('','model_empty_response')),
        ]:
            with self.subTest(recovery=recovery):
                provider = SimpleNamespace(chat=Mock(side_effect=[empty,recovery]))
                self.assertEqual(generate_with_empty_recovery(provider,rows,threading.Event()),expected)
                first,second = provider.chat.call_args_list
                self.assertEqual(first.args[0],rows)
                self.assertEqual(second.args[0][:-1],rows)
                self.assertIn('没有收到正文',second.args[0][-1]['content'])
        cancel = threading.Event()
        def cancel_after_empty(*args, **kwargs):
            cancel.set()
            raise empty
        provider = SimpleNamespace(chat=Mock(side_effect=cancel_after_empty))
        self.assertEqual(generate_with_empty_recovery(provider,rows,cancel),('','cancelled'))
        self.assertEqual(provider.chat.call_count,1)

    def test_empty_provider_response_recovers_once(self):
        provider = SimpleNamespace(config=None)
        rows = [{'role':'system','content':'你是小悠。'},{'role':'user','content':'聊聊音乐。'}]
        good = '我喜欢节奏简单一点的旋律。'
        with ai.text_provider_scope(provider), patch('ai._llm_chat',side_effect=[
                empty_response_error('DeepSeek'),json.dumps({'text':good})]) as model:
            self.assertEqual(ai._text_reply(rows),good)
        self.assertEqual(model.call_count,2)

    def test_empty_retry_has_typed_terminal_outcome(self):
        provider = SimpleNamespace(config=None)
        rows = [{'role':'system','content':'你是小悠。'},{'role':'user','content':'聊聊音乐。'}]
        with ai.text_provider_scope(provider), patch('ai._llm_chat',side_effect=[
                empty_response_error('DeepSeek'),empty_response_error('DeepSeek')]) as model:
            with self.assertRaises(ai.ReplyQualityError) as failure:
                ai._text_reply(rows)
        self.assertEqual(failure.exception.reason,'empty_response')
        self.assertEqual(model.call_count,2)

    def test_recordless_observed_life_claims_are_rejected(self):
        from core.unanchored_dialogue import own_experience_issue
        self.assertEqual(own_experience_issue('其实我也一样，上次自己烤的饼干，完全没味道。'),'unrecorded_own_history')
        self.assertEqual(own_experience_issue('最近没什么特别重要的事，就是偶尔翻翻旧笔记。',no_life_records=True),'unrecorded_own_history')
        self.assertEqual(own_experience_issue('我想翻翻旧笔记。',no_life_records=True),'')
        self.assertEqual(own_experience_issue('就是下午在整理些关于烘焙的小想法。'),'unrecorded_own_history')
        self.assertEqual(own_experience_issue('我想下午整理些烘焙想法。'),'')
        self.assertEqual(own_experience_issue('你下午在整理笔记吗？'),'')


if __name__=='__main__':
    unittest.main()
