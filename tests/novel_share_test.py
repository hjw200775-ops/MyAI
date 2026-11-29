"""Novel life sharing contracts, including the real-world observed echo."""
from dataclasses import replace
import json,threading,unittest
from unittest.mock import patch
import autonomous_presence_test as f
import virtual_world_test as w
import memory
from core.expression_quality import repeats,expression_issue,recent_assistant,progress_issue
from core.autonomous_presence import build_messages
from core.virtual_world import plan_messages,plan_fields

OLD='好呀，那就不谈那些啦，就轻松点聊聊？既然你有新想法，那倒是可以试试。关于生活嘛，其实也没什么特别的大新闻，就是平时会看看窗外的云，想想有没有什么甜点能配现在的夜色。你是对某首歌突然产生了共鸣，还是单纯觉得某个旋律很适合此刻？'

class PureQuality(unittest.TestCase):
 def test_short_reason_cannot_replay_previous_clause_with_because_prefix(self):
  old='其实分类是为了以后找书更快，但贴纸弄脏笔杆太烦了，下次尽量不粘。'
  self.assertTrue(repeats('因为整理书堆时，发现贴纸弄脏笔杆太烦了，下次尽量不粘。',[old]))
  self.assertFalse(repeats('我想改用夹子标位置，这样笔杆不会粘上胶。',[old]))
 def test_writer_cannot_add_people_absent_from_selected_life_record(self):
  event={'progress':'把旧书放回书架','thought':'现在拿起来方便多了'}
  self.assertEqual(progress_issue('把旧书放回书架，不过室友总来借书。',event),'ungrounded_expression')
  event['thought']='室友来借书，拿起来也方便。'
  self.assertEqual(progress_issue('把旧书放回书架，不过室友总来借书。',event),'')
 def test_personal_user_event_does_not_become_private_life_inspiration(self):
  from core.virtual_world import user_clues
  self.assertEqual(user_clues([{'role':'user','content':'我今天整理了电脑文件。'},
                              {'role':'user','content':'我喜欢绿色植物。'},
                              {'role':'assistant','content':'我整理了柜子。'}]),['我喜欢绿色植物。'])
 def test_natural_reordering_preserves_selected_new_details(self):
  self.assertEqual(progress_issue('缝隙里的灰被吹散了。',{'progress':'吹散缝隙间的灰尘'}),'')
 def test_generic_virtual_setting_is_not_new_step_evidence(self):
  self.assertEqual(progress_issue('今天在虚拟空间里觉得有点累。',{'progress':'今天在虚拟空间里把灰尘吹散，觉得有点干净'}),'ungrounded_expression')
 def test_old_paragraph_cannot_supply_distributed_details(self):
  self.assertEqual(progress_issue('缝隙里的灰被吹散了。',{'progress':'吹散缝隙间的灰尘'},['缝隙很窄，灰尘要吹散']),'ungrounded_expression')
 def review_prompt(self,kind):
  from core.proactive_policy import validate
  class Capture:
   def chat(self,messages,**kwargs):
    self.prompt=messages[0]['content']
    return json.dumps({'decision':'ALLOW','topic_ids':[],'boundary_ids':[],'evidence':'test'})
  model=Capture()
  proof=validate(model,'我给旋律插入一段留白，安静也有节奏。',0,(),json.dumps({'kind':kind}),threading.Event(),autonomous=True)
  self.assertEqual(proof.decision,'ALLOW')
  return model.prompt
 def test_specific_life_review_does_not_leak_into_timer_or_opener(self):
  for kind in ('reminder','EMPTY_CHAT_OPENING'):
   self.assertNotIn('本次是分享小悠自己的虚拟生活进展',self.review_prompt(kind))
 def test_life_sharing_still_requires_specific_record_review(self):
  self.assertIn('本次是分享小悠自己的虚拟生活进展',self.review_prompt('virtual_world_share'))
 def test_unrelated_life_is_rejected_despite_new_words(self):
  event={'progress':'在深色背景里画出悬浮钢琴键，试着让琴键随节奏呼吸'}
  self.assertEqual(progress_issue('最近试着把云朵做成蛋糕的形状，让烘焙香气混进光影里。',event),'ungrounded_expression')
 def test_actual_step_detail_with_new_opinion_is_allowed(self):
  event={'progress':'给旋律插入一段留白并标记了停顿的位置'}
  self.assertEqual(progress_issue('我给旋律插入一段留白，觉得安静的部分也能制造期待。',event), '')
 def test_old_reply_cannot_supply_new_step_evidence(self):
  event={'progress':'在虚拟笔记里试了新的节奏组合'}
  self.assertEqual(progress_issue('我在虚拟笔记里想起蛋糕的气味。',event,['在虚拟笔记里画了云朵']),'ungrounded_expression')
 def test_observed_old_reply_with_tiny_changes_is_echo(self):
  self.assertTrue(repeats(OLD.replace('此刻？','此刻呢？'),[OLD]))
 def test_copied_paragraph_is_echo(self):
  self.assertTrue(repeats('就是平时会看看窗外的云，想想有没有什么甜点能配现在的夜色',[OLD]))
 def test_reordered_sentences_are_echo(self):
  self.assertTrue(repeats('想想有没有什么甜点能配现在的夜色。就是平时会看看窗外的云。关于生活嘛，其实也没什么特别的大新闻。',[OLD]))
 def test_new_step_in_same_activity_is_allowed(self):
  first='我在笔记里试了一个新的节奏组合，疏密不均的节奏有点像雨滴。'
  second='我给旋律插入了一段留白，突然觉得安静的部分也能让下一拍变得更有期待。'
  self.assertFalse(repeats(second,[first]))
 def test_short_shared_words_do_not_block_new_topic(self):
  self.assertFalse(repeats('我在虚拟房间里画了一张小地图，发现留一条绕路反而会更有探索感。',['我在虚拟房间里试了一段旋律，觉得长短交错很有趣。']))
 def test_literal_transport_newline_is_not_rewritten_into_a_message(self):
  self.assertEqual(expression_issue('刚想到一个新点子。\\n\n还有一点不同的看法。',[]),'malformed_expression')
 def test_real_newline_and_code_escape_are_allowed(self):
  self.assertEqual(expression_issue('刚想到一个新点子。\n还有一点不同的看法。',[]),'')
  self.assertEqual(expression_issue("我在想 printf('\\n') 的换行有什么不同。",[]),'')
 def test_writer_receives_only_selected_new_event(self):
  snapshot={'activities':[{'id':1,'title':'构思雨声旋律','place':'虚拟书桌'}],
   'events':[{'id':7,'activity_id':1,'progress':'把旋律中间空了一拍','thought':'停顿也能带来期待'}]}
  out=build_messages({'kind':'virtual_world_share','world_event':7,'basis':'{}'},history=[{'role':'assistant','content':OLD}],memories=[OLD],time_text='now',state={},topic_state=[],world=snapshot)
  self.assertEqual(len(out),1);self.assertEqual(out[0]['role'],'system')
  self.assertNotIn(OLD,out[0]['content']);self.assertIn('空了一拍',out[0]['content'])
  self.assertIn('自己的新生活记录',out[0]['content'])
 def test_missing_event_is_not_fabricated(self):
  with self.assertRaises(ValueError):
   build_messages({'kind':'virtual_world_share','world_event':7,'basis':'{}'},history=[],memories=[],time_text='now',state={},topic_state=[],world={'events':[]})
 def test_planner_only_receives_user_clues(self):
  from datetime import datetime,timezone
  snapshot={'state':{},'activities':[],'events':[],'interests':[]}
  messages=plan_messages(snapshot,[{'role':'user','content':'我喜欢节奏变化'},{'role':'assistant','content':OLD}],(),datetime.now(timezone.utc))
  self.assertNotIn(OLD,json.dumps(messages,ensure_ascii=False));self.assertIn('我喜欢节奏变化',messages[0]['content'])
  self.assertEqual(plan_fields(snapshot)['action']['enum'],['start'])

class Pipeline(unittest.TestCase):
 setUp=w.WorldTests.setUp
 advance=f.RuntimeTests.advance
 start=f.RuntimeTests.start
 finish=f.RuntimeTests.finish
 sent=f.RuntimeTests.sent
 user=w.WorldTests.user
 greet=w.WorldTests.greet
 plan=w.WorldTests.plan
 def prepare_share(self):
  self.plan(source=True);self.advance(6*3600)
 def test_selected_share_requests_body_instead_of_second_silence_choice(self):
  from types import SimpleNamespace
  self.prepare_share();self.model.config=SimpleNamespace(provider='ollama')
  original=self.model.chat;formats=[]
  def capture(messages,**kw):
   if '【小悠自己的本次新记录】' in messages[0]['content']:formats.append(kw['response_format'])
   return original(messages,**kw)
  self.model.chat=capture;self.start();self.finish()
  self.assertEqual(formats[0]['properties']['send']['enum'],[True])
  self.assertEqual(self.sent(),2)
 def test_selected_share_empty_body_fails_without_spending_event(self):
  self.prepare_share();original=self.model.chat
  self.model.chat=lambda messages,**kw:json.dumps({'send':False,'text':''}) if '【小悠自己的本次新记录】' in messages[0]['content'] else original(messages,**kw)
  self.start();self.finish()
  with memory.database_connection() as c:
   row=c.execute("SELECT reason,due FROM autonomy_thought WHERE kind='virtual_world_share'").fetchone()
   self.assertEqual(row['reason'],'selected_no_expression')
   self.assertLessEqual(row['due'],self.wall.timestamp()+30)
  self.assertEqual(self.sent(),1)
  self.assertIsNone(self.runtime.world.snapshot()['events'][0]['shared_send_key'])
 def test_recent_pool_includes_ordinary_assistant_reply(self):
  memory.save_message(self.cid,'assistant',OLD)
  with memory.database_connection() as c:self.assertIn(OLD,recent_assistant(c,self.cid))
 def test_echo_of_normal_reply_never_consumes_event_or_quota(self):
  self.prepare_share();memory.save_message(self.cid,'assistant',OLD)
  original=self.model.chat
  def echo(messages,**kw):
   if '【这次主动表达的缘由】' in messages[0]['content']:return json.dumps({'send':True,'text':OLD},ensure_ascii=False)
   return original(messages,**kw)
  self.model.chat=echo;self.start();self.finish()
  self.assertEqual(self.sent(),1);self.assertIn('重复',self.runtime.status)
  self.assertIsNone(self.runtime.world.snapshot()['events'][0]['shared_send_key'])
  self.assertIn('重复',self.controller.proactive_status)
 def test_unrelated_new_body_never_consumes_life_event(self):
  self.prepare_share()
  original=self.model.chat
  self.model.chat=lambda messages,**kw:json.dumps({'send':True,'text':'我刚把云朵做成蛋糕形状，觉得烘焙的香气很有意思。'},ensure_ascii=False) if '【这次主动表达的缘由】' in messages[0]['content'] else original(messages,**kw)
  self.start();self.finish()
  self.assertEqual(self.sent(),1)
  self.assertIsNone(self.runtime.world.snapshot()['events'][0]['shared_send_key'])
  self.assertIn('没有对应',self.runtime.status)
 def test_short_retry_regenerates_new_body_and_review(self):
  self.prepare_share();memory.save_message(self.cid,'assistant',OLD)
  original=self.model.chat
  self.model.chat=lambda messages,**kw:json.dumps({'send':True,'text':OLD},ensure_ascii=False) if '【这次主动表达的缘由】' in messages[0]['content'] else original(messages,**kw)
  self.start();self.finish();self.model.chat=original
  self.advance(30);self.start();self.finish();self.assertEqual(self.sent(),2)
 def test_repetition_added_after_worker_is_caught_in_commit_transaction(self):
  self.prepare_share();request=self.start();self.jobs.run()
  result=self.runtime.queue.get_nowait()
  memory.save_message(self.cid,'assistant',result.text)
  self.runtime.queue.put(result);self.runtime.pump()
  self.assertEqual(self.sent(),1)
  self.assertIsNone(self.runtime.world.snapshot()['events'][0]['shared_send_key'])
 def test_repetition_retries_stop_and_request_future_life_idea(self):
  self.prepare_share();memory.save_message(self.cid,'assistant',OLD)
  original=self.model.chat
  self.model.chat=lambda messages,**kw:json.dumps({'send':True,'text':OLD},ensure_ascii=False) if '【这次主动表达的缘由】' in messages[0]['content'] else original(messages,**kw)
  for seconds in (0,30,120):self.advance(seconds);self.start();self.finish()
  self.assertEqual(self.sent(),1)
  with memory.database_connection() as c:
   row=c.execute("SELECT status,attempts,reason FROM autonomy_thought WHERE kind='virtual_world_share'").fetchone()
   self.assertEqual(tuple(row),('failed',3,'repeated_expression'))
  self.assertLessEqual(self.runtime.world.snapshot()['state']['next_due'],self.wall.timestamp()+60)
 def test_closing_source_still_invalidates_new_expression(self):
  self.prepare_share();self.start();self.jobs.run();self.user('先不聊这个了')
  self.runtime.pump();self.assertEqual(self.sent(),1)

if __name__=='__main__':unittest.main()
