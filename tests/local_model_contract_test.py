"""Regressions found using actual qwen3.5:2b; models here remain synthetic."""
from datetime import timedelta
from types import SimpleNamespace
import json,threading,unittest
import autonomous_presence_test as f
import virtual_world_test as w
from core.autonomous_presence import build_messages
from core.proactive_generation import generate
from core.proactive_policy import validate
from core.virtual_world import generate_plan,WorldTask

class Contracts(unittest.TestCase):
 def test_invited_decline_is_not_fifteen_minute_silence(self):
  p=SimpleNamespace(chat=lambda *a,**k:'{"send":false,"text":""}')
  self.assertEqual(generate(p,[],threading.Event(),required=True)[1],'invited_no_expression')
  self.assertEqual(generate(p,[],threading.Event())[1],'silent')
 def test_invited_native_schema_requires_nonempty_expression(self):
  captured={}
  def chat(*args,**kw):captured.update(kw);return '{"send":true,"text":"你喜欢哪种旋律？"}'
  p=SimpleNamespace(config=SimpleNamespace(provider='ollama'),chat=chat)
  self.assertEqual(generate(p,[],threading.Event(),required=True)[1],'')
  fields=captured['response_format']['properties']
  self.assertEqual(fields['send']['enum'],[True]);self.assertEqual(fields['text']['minLength'],1)
 def test_review_schema_restricts_topic_ids_and_empty_boundaries(self):
  captured={}
  def chat(*a,**kw):captured.update(kw);return '{"decision":"ALLOW","topic_ids":[],"boundary_ids":[],"evidence":"safe"}'
  p=SimpleNamespace(config=SimpleNamespace(provider='ollama'),chat=chat)
  self.assertEqual(validate(p,'你喜欢哪种旋律？',0,(),'',threading.Event(),autonomous=True).decision,'ALLOW')
  fields=captured['response_format']['properties']
  self.assertEqual(set(fields['topic_ids']['items']['enum']),{'study','cake'})
  self.assertEqual(fields['boundary_ids']['maxItems'],0)
 def test_chinese_ids_not_silently_coerced_to_safe_ids(self):
  p=SimpleNamespace(chat=lambda *a,**kw:'{"decision":"ALLOW","topic_ids":["音乐"],"boundary_ids":[],"evidence":"safe"}')
  self.assertNotEqual(validate(p,'你喜欢哪种旋律？',0,(),'',threading.Event(),autonomous=True).decision,'ALLOW')
 def test_empty_opening_without_life_records_has_no_experience_task(self):
  thought={'kind':'EMPTY_CHAT_OPENING','basis':'new chat'}
  out=build_messages(thought,history=[],memories=[],time_text='2026-10-21T23:00:00+08:00',state={},topic_state=[],world={})
  self.assertEqual(len(out),1);self.assertEqual(out[0]['role'],'system')
  self.assertIn('只写简短问句',out[0]['content']);self.assertNotIn('沉默为',out[0]['content'])
 def test_due_callback_task_is_current_expression_not_future_promise(self):
  thought={'kind':'reminder','basis':'两分钟之后主动找我'}
  out=build_messages(thought,history=[{'role':'assistant','content':'两分钟后找你'}],memories=[],time_text='2026-10-21T23:02:00+08:00',state={},topic_state=[],world={})
  self.assertEqual(len(out),1);self.assertIn('已经到用户预约的时间',out[0]['content'])
  self.assertIn('不要再说收到',out[0]['content'])
 def test_reminder_of_specific_item_keeps_reminder_task(self):
  thought={'kind':'reminder','basis':'两分钟后提醒我喝水'}
  out=build_messages(thought,history=[],memories=[],time_text='now',state={},topic_state=[],world={})
  self.assertIn('提醒原约定中的具体事项',out[0]['content'])
 def test_world_review_native_schema_prevents_extra_output_field(self):
  calls=[]
  plan=dict(action='start',activity_id=None,title='写一段旋律',topic='旋律',place='虚拟书桌',purpose='想试试节奏变化',progress='记下一小段节奏',thought='节奏留白也许更有趣',question='',interest=None,next_minutes=30,share=True,step_taken='记下一小段节奏',outcome='progressed',next_step='把节奏收进笔记',done_when='小段旋律记录完成')
  def chat(*a,**kw):
   calls.append(kw);return json.dumps(plan if len(calls)==1 else {'decision':'ALLOW'},ensure_ascii=False)
  provider=SimpleNamespace(config=SimpleNamespace(provider='ollama'),chat=chat)
  task=WorldTask(1,None,'',0,0,provider,0,provider.config,0,(),0,threading.Event(),{'state':{'revision':0},'activities':[],'events':[],'interests':[]})
  from datetime import datetime,timezone
  result=generate_plan(task,[],datetime.now(timezone.utc));self.assertFalse(result.error)
  self.assertEqual(set(calls[0]['response_format']['properties']),set(plan)-{'outcome'})
  self.assertEqual(set(calls[1]['response_format']['properties']),{'decision'})
  self.assertFalse(calls[1]['response_format']['additionalProperties'])

class NightConcreteShare(unittest.TestCase):
 setUp=w.WorldTests.setUp
 advance=f.RuntimeTests.advance
 start=f.RuntimeTests.start
 finish=f.RuntimeTests.finish
 sent=f.RuntimeTests.sent
 user=w.WorldTests.user
 greet=w.WorldTests.greet
 plan=w.WorldTests.plan
 def test_recorded_share_after_real_user_exchange_not_blocked_for_hours_at_night(self):
  self.wall=self.wall.replace(hour=23);self.delivery.previous=None
  self.plan(source=True);self.advance(31)
  self.start();self.finish();self.assertEqual(self.sent(),2)
  self.assertFalse(self.runtime.notification_allowed())
 def test_unanswered_still_defers_casual_night_share(self):
  self.wall=self.wall.replace(hour=23);self.delivery.previous=None
  self.plan();self.advance(601);self.runtime.evaluate()
  self.assertIsNone(self.runtime.inflight);self.assertEqual(self.sent(),1)

if __name__=='__main__':unittest.main()
