"""Fixed synthetic acceptance failures; no model/network/private database."""
import json,threading,unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import ai,memory
from llm.config import LLMConfig
from llm.deepseek import DeepSeekProvider
from llm.ollama import OllamaProvider
from llm.diagnostics import ProviderCallError
from core.proactive_generation import generate
from core.dialogue_context import frame_for
from core.unanchored_dialogue import issue
import presence_a_test as fixture

class Transport(unittest.TestCase):
 def deepseek(self,content='{"decision":"ALLOW"}',**fields):
  p=DeepSeekProvider(LLMConfig(provider='deepseek',api_key='synthetic',model='synthetic'))
  response=NS(choices=[NS(message=NS(content=content,reasoning_content=fields.get('thinking'),refusal=fields.get('refusal')),finish_reason=fields.get('finish'))])
  create=Mock(return_value=response);p._get_client=lambda:NS(chat=NS(completions=NS(create=create)))
  return p,create

 def test_json_mode_adds_explicit_protocol_without_mutating_input(self):
  p,create=self.deepseek();messages=[{'role':'system','content':'只判断候选，返回decision。'},{'role':'user','content':'合成候选'}]
  original=json.dumps(messages);p.chat(messages,response_format={'type':'json_object'})
  sent=create.call_args.kwargs['messages']
  self.assertIn('JSON',sent[0]['content']);self.assertIn('decision',sent[0]['content'])
  self.assertEqual(json.dumps(messages),original);self.assertEqual(sent[1:],messages[1:])

 def test_plain_text_transport_does_not_change_prompt(self):
  p,create=self.deepseek('正常正文');messages=[{'role':'user','content':'合成请求'}]
  self.assertEqual(p.chat(messages),'正常正文');self.assertEqual(create.call_args.kwargs['messages'],messages)

 def test_actual_followup_reviewer_no_longer_sends_json_mode_without_json_instruction(self):
  p,create=self.deepseek()
  def service(**kwargs):
   if not any('json' in str(m['content']).lower() for m in kwargs['messages']):raise RuntimeError('synthetic HTTP400 JSON instruction required')
   return NS(choices=[NS(message=NS(content='{"evidence":"味道更重要","decision":"ALLOW"}'))])
  create.side_effect=service
  messages=[{'role':'system','content':'你是小悠。'},{'role':'assistant','content':'先把海绵蛋糕外观做好看。'},{'role':'user','content':'我不同意，味道更重要。你怎么看？'}]
  with ai.text_provider_scope(p):self.assertEqual(ai._followup_quality(messages,frame_for(messages[1:]),'味道更重要，外观只负责吸引第一眼。'),'')
  self.assertEqual(create.call_count,1)

 def test_reviewer_contract_names_exact_keys_and_keeps_extra_field_rejected(self):
  messages=[{'role':'system','content':'你是小悠。'},{'role':'assistant','content':'我先把外观做好看。'},{'role':'user','content':'我不同意，味道更重要。你怎么看？'}]
  def review(sent,**kwargs):
   self.assertIn('只返回',sent[0]['content']);self.assertIn('"evidence"',sent[0]['content']);self.assertIn('"decision"',sent[0]['content'])
   return '{"evidence":"味道更重要","decision":"ALLOW","reason":"额外字段"}'
  with patch('ai._llm_chat',side_effect=review):self.assertEqual(ai._followup_quality(messages,frame_for(messages[1:]),'味道更重要。'),'followup_review_invalid')

 def test_uninitialized_or_incomplete_world_is_unknown_not_permission_to_invent(self):
  import sqlite3
  from context import ContextBuilder
  frame=frame_for([{'role':'user','content':'你最近在自己的虚拟生活里做什么？'}])
  with sqlite3.connect(':memory:') as conn:
   for partial in (False,True):
    if partial:conn.execute('CREATE TABLE virtual_activity(id INTEGER)')
    notes=ContextBuilder._world_context(conn,1,frame)
    self.assertIn('【生活记录暂不可用】',notes)
    messages=[{'role':'system','content':'你是小悠。'+notes},{'role':'user','content':frame.query}]
    with patch('ai.get_default_provider',return_value=NS(config=NS(provider='deepseek'))),patch('ai._followup_quality',return_value=''),patch('ai._llm_chat',side_effect=['最近在折腾面包，试了一次。',json.dumps({'text':'我想先研究一下配方，还不能确认已经有活动进展。'})]) as call:
     self.assertIn('想先研究',ai._text_reply(messages));self.assertEqual(call.call_count,2)

 def test_deepseek_whitespace_truncation_refusal_and_thinking_are_distinct(self):
  for fields,code in [({},'empty_response'),({'finish':'length'},'response_truncated'),({'finish':'content_filter'},'model_refused'),({'refusal':'synthetic'},'model_refused'),({'thinking':'合成推理'},'thinking_only')]:
   with self.subTest(code=code):
    p,_=self.deepseek('   ',**fields)
    with self.assertRaises(ProviderCallError) as c:p.chat([{'role':'user','content':'合成'}])
    self.assertEqual(getattr(c.exception,'code',None),code)

 def test_malformed_response_is_not_model_silence(self):
  p,_=self.deepseek();p._get_client=lambda:NS(chat=NS(completions=NS(create=lambda **kw:NS(choices=[]))))
  with self.assertRaises(ProviderCallError) as c:p.chat([])
  self.assertEqual(getattr(c.exception,'code',None),'invalid_response')

 def test_ollama_empty_is_not_service_disconnection(self):
  p=OllamaProvider(LLMConfig(provider='ollama',model='synthetic',base_url='http://127.0.0.1:11434'))
  for extra,code in [({},'empty_response'),({'done_reason':'length'},'response_truncated'),({'message':{'content':'','thinking':'合成推理'}},'thinking_only')]:
   body={'message':{'content':'  '},'done':True,**extra};response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False);response.read.return_value=json.dumps(body).encode()
   with self.subTest(code=code),patch('llm.ollama.urlopen',return_value=response):
    with self.assertRaises(ProviderCallError) as c:p.chat([{'role':'user','content':'合成'}])
    self.assertEqual(getattr(c.exception,'code',None),code)

 def test_proactive_valid_no_send_is_normal_silence(self):
  p=NS(chat=Mock(return_value='{"send":false,"text":""}'))
  self.assertEqual(generate(p,[],threading.Event()),('','silent'))
  self.assertEqual(generate(p,[],threading.Event(),required=True),('','invited_no_expression'))

 def test_proactive_empty_reply_is_not_silence_or_waiting_service(self):
  p,_=self.deepseek('   ');p.config=LLMConfig(provider='ollama',model='synthetic')
  self.assertEqual(generate(p,[],threading.Event()),('','model_empty_response'))

 def test_proactive_transport_outage_still_waits_for_local_model(self):
  p=NS(config=NS(provider='ollama'),chat=Mock(side_effect=ProviderCallError('合成服务中断')))
  self.assertEqual(generate(p,[],threading.Event()),('','waiting_local_model'))

 def test_program_fault_remains_generation_failure(self):
  p=NS(config=NS(provider='ollama'),chat=Mock(side_effect=TypeError('synthetic fault')))
  self.assertEqual(generate(p,[],threading.Event()),('','generation_failed'))

 def test_malformed_generated_json_is_not_normal_silence(self):
  self.assertEqual(generate(NS(chat=Mock(return_value='not JSON')),[],threading.Event()),('','invalid_output'))

 def test_empty_world_recorded_live_claims_are_rejected(self):
  for text in ['最近在瞎折腾烤东西，试了两次小饼干，第一盘烤得有点糊。','在虚拟世界待着，有时候看看你发的消息，或者整理一下待办事项。','在整理一些做蛋糕的笔记，翻来覆去看配方比例。','我在整理周末做蛋糕的步骤，顺便看看最近有没有什么好甜点推荐。']:
   with self.subTest(text=text):self.assertEqual(issue(text,[],no_life_records=True),'unrecorded_own_history')

 def test_empty_world_future_and_hypothetical_interaction_remain_allowed(self):
  for text in ['我想试试烤小饼干。','如果在虚拟世界开店，我会先做小饼干。','还没有具体进展，也没有整理过待办事项。']:
   self.assertEqual(issue(text,[],no_life_records=True),'')

class ControllerErrors(unittest.TestCase):
 setUp=fixture.SliceA.setUp
 rows=fixture.SliceA.rows
 def test_model_error_is_transient_not_assistant_history(self):
  p=Transport();provider,_=p.deepseek('   ')
  def empty(*args):return provider.chat([{'role':'user','content':'合成'}])
  self.model.side_effect=empty
  self.controller.send('你好');self.jobs.run();events=self.controller.poll().replies
  self.assertEqual(len(events),1);self.assertFalse(events[0].persisted);self.assertIn('空回复',events[0].reply)
  self.assertEqual(len(self.rows()),0);self.assertEqual(len(self.jobs.jobs),0)

 def test_review_refusal_is_not_turned_into_a_connection_error(self):
  self.model.side_effect=ai.ReplyQualityError('这次接话未通过审核。')
  self.controller.send('合成请求');self.jobs.run();e=self.controller.poll().replies[0]
  self.assertEqual(e.reply,'这次接话未通过审核。');self.assertFalse(e.persisted);self.assertEqual(len(self.rows()),0)

 def test_recovered_model_commits_fresh_reply_once_and_never_resends_failed_one(self):
  self.model.side_effect=[ProviderCallError('合成断开'),'合成恢复正文']
  self.controller.send('第一句');self.jobs.run();self.controller.poll()
  self.assertEqual(len(self.rows()),0)
  self.controller.send('恢复后新一句');self.jobs.run();e=self.controller.poll().replies[0]
  self.assertTrue(e.persisted);self.assertEqual(e.reply,'合成恢复正文');self.controller.poll();self.assertEqual(len(self.rows()),1)

 def test_view_displays_failure_as_system_notice_not_character_reply(self):
  from ui.chat_view import ChatPage
  from ui.models import ReplyEvent,MessageKind
  page=NS(controller=NS(conversation_id=self.cid),window=NS(fetch_new=lambda:[]),_pending_bubble=None,_remove_thinking=Mock(),_scroll_to_end=Mock(),panel=Mock(),_refresh_title=Mock(),set_input_enabled=Mock(),_on_status=Mock(),_append_transient=Mock())
  ChatPage.on_reply(page,ReplyEvent(self.cid,'合成空回复错误'))
  item=page._append_transient.call_args.args[0];self.assertIs(item.kind,MessageKind.SYSTEM);self.assertFalse(item.persisted)

if __name__=='__main__':unittest.main()
