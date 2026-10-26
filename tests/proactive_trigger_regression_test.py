"""Regressions from actual V1.7.2 failed triggers; no real model/network/UI."""
from datetime import timedelta
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
import json
import sqlite3
import threading
import unittest
import autonomous_presence_test as fixture
import memory
from core.autonomous_presence import reminder_time, event_schedule
from core.proactive_generation import generate
from core.proactive_policy import validate


class TriggerTests(unittest.TestCase):
    setUp = fixture.RuntimeTests.setUp
    advance = fixture.RuntimeTests.advance
    user = fixture.RuntimeTests.user
    sent = fixture.RuntimeTests.sent
    start = fixture.RuntimeTests.start
    finish = fixture.RuntimeTests.finish

    def test_real_send_registers_before_any_model_worker_runs(self):
        with patch('memory._now',return_value=self.wall.isoformat()),patch('ui.controller.get_default_provider',return_value=self.model):
            self.assertTrue(self.controller.send('两分钟之后主动找我'))
        self.assertEqual(self.model.calls,[])
        self.assertTrue(self.controller.request_in_progress)
        with memory.database_connection() as c:
            row=c.execute("SELECT kind,due FROM autonomy_thought WHERE kind='reminder'").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row['due'],self.wall.timestamp()+120)
        self.assertIn('已登记定时交流',self.controller.proactive_status)
        self.jobs.jobs.clear()  # discard the synthetic ordinary worker, no model call
        self.controller.request_in_progress=False
        self.advance(121);self.start();self.finish();self.assertEqual(self.sent(),1)

    def test_schedule_storage_error_does_not_disable_ordinary_chat(self):
        with patch('memory._now',return_value=self.wall.isoformat()),patch('ui.controller.get_default_provider',return_value=self.model),patch.object(self.runtime,'user_message_saved',side_effect=sqlite3.OperationalError('synthetic')):
            self.assertTrue(self.controller.send('两分钟之后主动找我'))
        self.assertTrue(self.controller.request_in_progress)
        self.assertFalse(self.controller.presence.failed)
        self.assertIn('定时交流未能登记',self.controller.proactive_status)

    def test_user_exact_timed_phrases_register_correct_deadline(self):
        for text in ('两分钟之后主动找我','2分钟后找我聊天','请在两分钟后主动联系我','两分钟后跟我聊天','两分钟之后你再来找我','5分钟后提醒我喝水'):
            with self.subTest(text=text):
                result=event_schedule(text,self.wall)
                self.assertEqual(result[0],'reminder')
                self.assertEqual((result[1]-self.wall).total_seconds(),300 if '5' in text else 120)

    def test_negated_quoted_ambiguous_requests_are_not_scheduled(self):
        for text in ('不要两分钟后主动找我','不用两分钟之后找我','如果两分钟后找我会怎样','他说两分钟后找我','“两分钟后主动找我”','半小时后找我','两分钟左右找我','以后主动找我','我两分钟后会来找你'):
            with self.subTest(text=text):
                self.assertIsNone(reminder_time(text,self.wall))

    def test_two_minute_callback_runs_after_ordinary_reply_and_only_once(self):
        self.user('两分钟之后主动找我')
        self.controller.request_in_progress=True
        self.runtime.user_message_saved()
        self.assertIn('已登记定时交流',self.controller.proactive_status)
        self.advance(121);self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.controller.request_in_progress=False
        request=self.start();self.assertEqual(self.runtime.current_thought['kind'],'reminder')
        self.finish();self.assertEqual(self.sent(),1)
        self.runtime.pump();self.assertEqual(self.sent(),1)
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT status FROM autonomy_thought WHERE id=?',(request.thought_id,)).fetchone()[0],'sent')

    def test_callback_not_delayed_three_hours_by_unanswered_casual_message(self):
        self.user('5分钟后主动找我')
        self.runtime.user_message_saved()
        self.controller.new_conversation();self.advance(9);self.start();self.finish()
        self.assertEqual(self.sent(),1)
        self.advance(292);request=self.start()
        self.assertEqual(request.ticket.conversation_id,self.cid)
        self.assertEqual(self.runtime.current_thought['kind'],'reminder')
        self.finish();self.assertEqual(self.sent(),2)

    def test_timed_callback_keeps_delivery_cooldown(self):
        self.user('两分钟后主动找我');self.runtime.user_message_saved()
        self.controller.new_conversation();self.advance(90);self.start();self.finish()
        self.advance(31);self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.assertEqual(self.runtime.status_info.code,'cooldown')
        self.advance(90);self.start();self.finish();self.assertEqual(self.sent(),2)

    def begin_private_plan(self):
        self.user('我喜欢音乐');self.runtime.evaluate();self.advance(121);self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.world_job,self.runtime.status)
        return self.runtime.world_job

    def test_new_window_not_blocked_by_cancelled_private_plan(self):
        old=self.begin_private_plan()
        new=self.controller.new_conversation();self.assertTrue(old.cancelled.is_set())
        self.advance(9);request=self.start();self.assertEqual(request.ticket.conversation_id,new)
        self.jobs.run();self.runtime.pump()  # old cancelled worker
        self.assertEqual(self.sent(),0)
        self.finish();self.assertEqual(self.sent(),1)
        self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_due_callback_preempts_private_plan_and_rejects_late_result(self):
        self.user('5分钟之后主动找我');self.runtime.evaluate();self.advance(121);self.runtime.evaluate()
        old=self.runtime.world_job;self.assertIsNotNone(old)
        self.jobs.run()  # generated but not yet accepted
        self.advance(180);self.start();self.assertTrue(old.cancelled.is_set())
        self.runtime.pump();self.assertEqual(self.runtime.world.snapshot()['events'],[])
        self.finish();self.assertEqual(self.sent(),1)

    def test_private_worker_timeout_does_not_lock_the_runtime(self):
        old=self.begin_private_plan();self.advance(91);self.runtime.pump()
        self.assertTrue(old.cancelled.is_set());self.assertIsNone(self.runtime.world_job)
        self.jobs.run();self.runtime.pump();self.assertEqual(self.runtime.world.snapshot()['events'],[])

    def test_public_worker_timeout_cannot_commit_late_body(self):
        old=self.start();self.jobs.run();self.advance(121);self.runtime.pump()
        self.assertTrue(old.cancelled.is_set());self.assertEqual(self.sent(),0)
        self.assertIn('超时',self.controller.proactive_status)

    def test_bad_opening_format_retries_after_thirty_seconds(self):
        original=self.model.chat
        def bad(messages,**kwargs):
            if '【这次主动表达的缘由】' in messages[0]['content']:return '{"send":"yes","text":"错误类型"}'
            return original(messages,**kwargs)
        self.model.chat=bad;self.start();self.finish()
        self.assertEqual(self.sent(),0);self.assertIn('格式',self.controller.proactive_status)
        self.advance(29);self.runtime.evaluate();self.assertIsNone(self.runtime.inflight)
        self.advance(1);self.model.chat=original;self.start();self.finish()
        self.assertEqual(self.sent(),1)

    def test_bad_reviewer_format_is_visible_and_never_bypassed(self):
        original=self.model.chat
        def bad(messages,**kwargs):
            if '独立主动消息策略验证器' in messages[0]['content']:return '{"decision":"ALLOW"}'
            return original(messages,**kwargs)
        self.model.chat=bad;self.start();self.finish()
        self.assertEqual(self.sent(),0);self.assertIn('独立审核返回格式',self.controller.proactive_status)
        self.assertEqual(self.runtime.status_info.code,'review_invalid_output')

    def test_review_denial_still_blocks_invited_opener(self):
        self.model.deny=True;self.start();self.finish()
        self.assertEqual(self.sent(),0);self.assertIn('审核未批准',self.controller.proactive_status)

    def test_retries_are_bounded_without_tick_call_loop(self):
        self.model.chat=lambda *a,**kw:'{}'
        for index,delay in enumerate((0,30,120)):
            self.advance(delay);self.start();self.finish()
        with memory.database_connection() as c:
            row=c.execute("SELECT attempts,status FROM autonomy_thought WHERE kind='FIRST_MEETING'").fetchone()
            self.assertEqual(tuple(row),(3,'silent'))
        self.advance(30);self.runtime.evaluate();self.assertIsNone(self.runtime.inflight)
        self.assertEqual(self.sent(),0)

    def test_virtual_world_share_gets_an_opportunity_within_ten_minutes_after_reply(self):
        self.start();self.finish();self.user('我也喜欢讨论旋律')
        self.runtime.evaluate();self.advance(121);self.runtime.evaluate();self.finish()
        self.advance(479);self.start()
        self.assertEqual(self.runtime.current_thought['kind'],'virtual_world_share')
        self.finish();self.assertEqual(self.sent(),2)

    def test_no_notice_or_preview_still_prevents_timed_model_calls(self):
        self.user('两分钟后主动找我');self.advance(121)
        for changes in ({'proactive_notice_seen':False},{'proactive_notice_seen':True,'presence_shadow_mode':True}):
            self.controller.user_settings=replace(self.controller.user_settings,**changes)
            self.runtime.evaluate();self.assertFalse(self.jobs.jobs)
        self.assertEqual(self.sent(),0)


class StructuredTests(unittest.TestCase):
    def test_ollama_wire_format_constrains_public_and_review_types(self):
        from llm.ollama import OllamaProvider
        from llm.config import LLMConfig
        provider=OllamaProvider(LLMConfig(provider='ollama',model='synthetic'))
        payloads=[]
        values=[{'send':True,'text':'刚才想到一个有趣的旋律。'},
                {'decision':'ALLOW','topic_ids':[],'boundary_ids':[],'evidence':'合成审核'}]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps({'message':{'content':json.dumps(values.pop(0),ensure_ascii=False)}}).encode()
        def open_(req,**kwargs):
            payloads.append(json.loads(req.data));return Response()
        with patch('llm.ollama.urlopen',side_effect=open_):
            text,error=generate(provider,[],threading.Event());self.assertFalse(error)
            proof=validate(provider,text,0,(),'',threading.Event(),autonomous=True)
        self.assertEqual(proof.decision,'ALLOW')
        self.assertEqual(payloads[0]['format']['properties']['send']['type'],'boolean')
        self.assertEqual(payloads[1]['format']['properties']['topic_ids']['type'],'array')
        self.assertFalse(payloads[1]['format']['additionalProperties'])

    def test_json_fence_accepted_but_prose_is_not_extracted(self):
        for raw,expected in [('```json\n{"send":true,"text":"你好呀"}\n```',''),('正文 {"send":true,"text":"你好呀"}','invalid_output'),('{"send":"true","text":"你好呀"}','invalid_output')]:
            provider=SimpleNamespace(chat=lambda *a,**kw:raw)
            self.assertEqual(generate(provider,[],threading.Event())[1],expected)

    def test_reviewer_keeps_types_and_uncertain_decision_strict(self):
        for data in ({'decision':'ALLOW','topic_ids':'','boundary_ids':[],'evidence':''},
                     {'decision':'UNCERTAIN','topic_ids':[],'boundary_ids':[],'evidence':''}):
            p=SimpleNamespace(chat=lambda *a,**kw:json.dumps(data))
            self.assertNotEqual(validate(p,'你好呀',0,(),'',threading.Event(),autonomous=True).decision,'ALLOW')


if __name__=='__main__':unittest.main()
