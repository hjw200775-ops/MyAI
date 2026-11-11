"""Continuation, real receipt anchoring and bounded repair regressions."""
import json,unittest
from unittest.mock import patch
import ai,memory
import natural_dialogue_test as old
from core.dialogue_context import frame_for,followup_issue
from core.expression_quality import expression_issue
from context import ContextBuilder

def messages(query='为什么你会这样想？'):
 return [{'role':'system','content':'边界资料：禁止蛋糕；本次谈声音。'},
         {'role':'assistant','content':'我更喜欢稀疏的节奏，停顿让下一拍有期待。'},
         {'role':'user','content':query}]

class Continuity(unittest.TestCase):
 def setUp(self):
  quality=patch('ai._followup_quality',return_value='');quality.start();self.addCleanup(quality.stop)
 def test_casual_reference_questions_keep_subject(self):
  for text in ('这让我想到留白的感觉，你自己更喜欢哪种处理？','我倒觉得不必太完整。',
               '那你接下来最想尝试什么？','为什么你会这样想？'):
   with self.subTest(text=text):self.assertTrue(frame_for(messages(text)[1:]).follows)
 def test_colloquial_why_and_next_step_preserve_the_dialogue_anchor(self):
  for query in ('那你准备先怎么试？','所以你打算怎么弄？','为什么会选这个办法？',
                '我可能会换一种摆法，你会改主意吗？','那几本旧书收好后，你还有什么自己的小想法？'):
   with self.subTest(query=query):
    frame=frame_for(messages(query)[1:])
    self.assertTrue(frame.follows)
    self.assertEqual(frame.anchor,messages()[1]['content'])
 def test_colloquial_reference_does_not_capture_new_events_or_tasks(self):
  for query in ('对了，我今天买了新书，你准备怎么摆？','我今天想买电脑，你会改主意吗？',
                '那你知道明天天气吗？','那你准备帮我写一个函数？'):
   with self.subTest(query=query):self.assertFalse(frame_for(messages(query)[1:]).follows)
 def test_new_event_does_not_inherit_old_subject(self):
  self.assertFalse(frame_for(messages('对了，我今天买了新键盘')[1:]).follows)
 def test_casual_result_question_keeps_the_shared_activity(self):
  self.assertTrue(frame_for(messages('后来怎么样了？')[1:]).follows)
 def test_unasked_essay_triggers_fresh_expression_not_keyword_censorship(self):
  from core.expression_quality import everyday_issue
  self.assertEqual(everyday_issue('这让我明白了生命的意义。'),'abstract_expression')
  self.assertEqual(everyday_issue('放这里就不会碰到杯子，拿书方便多了。'),'')
 def test_requested_poetry_or_deep_discussion_remains_available(self):
  from core.expression_quality import everyday_issue
  self.assertEqual(everyday_issue('我想写时间流动时的孤独。','写一首诗歌聊聊孤独'),'')
 def test_ordinary_comparison_and_legitimate_technical_words_are_allowed(self):
  from core.expression_quality import everyday_issue
  self.assertEqual(everyday_issue('这片叶子像小扇子，摆在旁边挺好看。'),'')
  self.assertEqual(everyday_issue('今天试了新的算法，排序快了一些。'),'')
  self.assertEqual(everyday_issue('这样旧书能更安心地待在这里。'),'abstract_expression')
 def test_casual_choice_question_keeps_the_shared_activity(self):
  self.assertTrue(frame_for(messages('那你最后怎么选的？')[1:]).follows)
 def test_new_personal_event_with_result_question_changes_subject(self):
  self.assertFalse(frame_for(messages('对了，我今天买了新键盘，后来怎么样你猜？')[1:]).follows)
 def test_task_still_overrides_reference(self):
  self.assertEqual(frame_for(messages('那你接下来帮我写一个函数')[1:]).mode,'task')
 def test_tentative_disagreement_is_recognized(self):
  self.assertEqual(frame_for(messages('我不一定同意你的结论')[1:]).mode,'disagree')
 def test_action_only_proactive_message_is_not_a_topic(self):
  self.assertEqual(expression_issue('（轻笑）',[]),'empty_expression')
 def test_unmatched_json_residue_is_rejected_without_rewriting(self):
  self.assertEqual(expression_issue('这是一个新的节奏想法。}',[]),'malformed_expression')
  self.assertEqual(expression_issue('我想到一个代码片段：{}',[]),'')
 def test_identity_question_is_not_suppressed(self):
  frame=frame_for(messages('你刚才说的模型训练是什么？')[1:])
  self.assertEqual(followup_issue('我的模型通过训练形成语言能力。',frame,[]),'')
 def test_new_question_is_not_mistaken_for_repeated_question(self):
  frame=frame_for(messages('我不一定同意你的结论')[1:])
  self.assertEqual(followup_issue('你更喜欢整齐还是自由的节奏？',frame,[]),'')
 def test_repeated_question_is_caught_inside_a_new_paragraph(self):
  frame=frame_for(messages('为什么你会这样想？')[1:])
  self.assertEqual(followup_issue('我还想试试新的音色。你更喜欢整齐还是自由的节奏？',frame,['你更喜欢整齐还是自由的节奏？']),'repeated_question')
 def test_invented_quoted_user_title_is_not_accepted(self):
  frame=frame_for(messages()[1:])
  self.assertEqual(followup_issue('你刚才提到的《暴雨天给云朵写诗》很有趣。',frame,[],['我更喜欢留白']),'invented_user_quote')
 def test_real_quoted_user_phrase_is_allowed(self):
  frame=frame_for(messages()[1:])
  self.assertEqual(followup_issue('你刚才说的“留白”让我想留一拍空隙。',frame,[],['我更喜欢留白']),'')
 def test_own_share_is_not_relabelled_as_what_the_user_said(self):
  frame=frame_for(messages()[1:])
  self.assertEqual(followup_issue('现在你正说‘终于把噪音关进虚拟图书馆’，我想留一点空白。',frame,[],['我喜欢音乐']),'invented_user_quote')
 def test_user_is_not_invented_as_a_participant_in_own_world(self):
  frame=frame_for(messages()[1:])
  self.assertEqual(followup_issue('上次你在虚拟空间里整理思绪时说过类似的话。',frame,[],['我更喜欢留白']),'invented_user_experience')
 def test_opinion_answer_does_not_turn_back_into_same_question(self):
  turns=[{'role':'assistant','content':'你更喜欢完整还是留白？'}, {'role':'user','content':'我倒觉得保留不确定也有意思。'}]
  self.assertEqual(frame_for(turns).mode,'answer')
 def test_dialogue_does_not_turn_into_third_person_user_report(self):
  frame=frame_for(messages()[1:])
  self.assertEqual(followup_issue('我想看看用户反应里的细节。',frame,[]),'third_person_address')
 def test_followup_cannot_claim_recording_the_person(self):
  frame=frame_for(messages()[1:])
  self.assertEqual(followup_issue('因为刚才录下你犹豫的声音。',frame,[]),'unfounded_observation')
 def test_good_followup_needs_one_generation_only(self):
  body='我更喜欢留一拍空隙，下一次声音出现时就像有了落点。'
  with patch('ai._llm_chat',return_value=body) as call:
   self.assertEqual(ai._text_reply(messages()),body)
  self.assertEqual(call.call_count,1)
 def test_small_life_reply_keeps_current_anchor_without_old_assistant_prose(self):
  from types import SimpleNamespace
  provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))
  turns=messages('那你接下来想试什么？')
  turns[0]['content']+='【与你这轮聊天有关的生活记忆】笔帽放在了书架上。'
  turns.insert(1,{'role':'assistant','content':'更早的无关散文不应再进入生成历史。'})
  body='我想把笔帽放回笔筒旁边，拿笔时不容易忘。'
  with patch('ai.get_default_provider',return_value=provider),patch('ai._llm_chat',return_value=json.dumps({'text':body})) as call:
   self.assertEqual(ai._text_reply(turns),body)
  generated=call.call_args.args[0]
  self.assertEqual(generated[1:],turns[-2:])
  self.assertIn('response_format',call.call_args.kwargs)
  turns[-1]['content']='为什么你会这样想，能用比喻说吗？'
  body='更慢的节奏像慢慢落下的雨点，可以听清每一下。'
  with patch('ai.get_default_provider',return_value=provider),patch('ai._llm_chat',return_value=body) as call:
   self.assertEqual(ai._text_reply(turns),body)
  self.assertNotIn('response_format',call.call_args.kwargs)
 def test_echo_gets_one_fresh_structured_attempt_with_same_boundaries(self):
  turns=messages();body='我想让两个音之间稍微错开，听起来可能更像自然的雨声。'
  with patch('ai._llm_chat',side_effect=[turns[1]['content'],json.dumps({'text':body},ensure_ascii=False)]) as call:
   self.assertEqual(ai._text_reply(turns),body)
  self.assertEqual(call.call_count,2)
  self.assertIn('禁止蛋糕',call.call_args.args[0][0]['content'])
  self.assertEqual(call.call_args.args[0][-1],turns[-1])
  self.assertIn('response_format',call.call_args.kwargs)
 def test_repeated_retry_stops_without_fallback_body(self):
  turns=messages()
  with patch('ai._llm_chat',side_effect=[turns[1]['content'],json.dumps({'text':turns[1]['content']})]) as call:
   with self.assertRaises(ai.ReplyQualityError):ai._text_reply(turns)
  self.assertEqual(call.call_count,2)
 def test_retry_keeps_the_provider_captured_at_start(self):
  from types import SimpleNamespace
  provider=SimpleNamespace(config=SimpleNamespace(provider='ollama'))
  replacement=object();turns=messages();body='我想先把间隔放慢一点，让节奏更清楚。'
  seen=[]
  def generate(*args,**kwargs):
   seen.append(ai._request_provider.get())
   return turns[1]['content'] if len(seen)==1 else json.dumps({'text':body})
  with patch('ai.get_default_provider',side_effect=[provider,replacement]) as lookup,patch('ai._llm_chat',side_effect=generate):
   self.assertEqual(ai._text_reply(turns),body)
  self.assertEqual(seen,[provider,provider]);self.assertEqual(lookup.call_count,1)
 def test_quality_reviewer_cannot_block_a_distinct_new_variable_alone(self):
  turns=messages('那你接下来想试什么？');body='我想加入一点相位延迟，让节奏里的停顿更明显。'
  with patch('ai._followup_quality',return_value='semantic_OFF_TOPIC'),patch('ai._llm_chat',side_effect=[
       '我想先调整频率。',json.dumps({'text':body},ensure_ascii=False)]) as call:
   # A new variable still needs an explicit independent ALLOW verdict.
   with self.assertRaises(ai.ReplyQualityError):
    ai._text_reply(turns)
  self.assertEqual(call.call_count,2)
 def test_explicit_detail_request_preserves_depth(self):
  body='这里有一个需要逐步说明的区别。'*35
  with patch('ai._llm_chat',return_value=body) as call:
   self.assertEqual(ai._text_reply(messages('展开说说这个区别')),body)
  self.assertEqual(call.call_count,1)

class SemanticReview(unittest.TestCase):
 def test_casual_life_reply_gets_style_review_even_without_why_question(self):
  turns=messages('接着说说？');turns[0]['content']+='【与你这轮聊天有关的生活记忆】杯子放到了书架下层。'
  frame=frame_for(turns[1:])
  with patch('ai._llm_chat',return_value=json.dumps({'evidence':'把杯子拟人成老朋友','decision':'POETIC'})) as call:
   self.assertEqual(ai._followup_quality(turns,frame,'杯子像个老朋友一样陪着我。'),'semantic_POETIC')
  self.assertIn('POETIC',call.call_args.args[0][0]['content'])
 def test_requested_poetry_does_not_receive_casual_style_rejection_prompt(self):
  turns=messages('为什么你会这样想，能用一首诗歌说吗？');turns[0]['content']+='【与你这轮聊天有关的生活记忆】旧书有裂纹。'
  frame=frame_for(turns[1:])
  with patch('ai._llm_chat',return_value=json.dumps({'evidence':'回应了作诗问题','decision':'POETIC'})) as call:
   self.assertEqual(ai._followup_quality(turns,frame,'可以，我想写一首关于旧书的诗。'),'')
  self.assertNotIn('把物品拟人成老朋友',call.call_args.args[0][0]['content'])
 def test_second_plain_life_draft_cannot_ignore_explicit_style_or_topic_failure(self):
  frame=frame_for(messages()[1:])
  self.assertTrue(ai._confirmed_followup_review_issue(frame,'书像个老朋友。','semantic_POETIC'))
  self.assertTrue(ai._confirmed_followup_review_issue(frame,'我想让节奏稍微错开一点。','semantic_OFF_TOPIC'))
  self.assertFalse(ai._confirmed_followup_review_issue(frame,'我想让节奏稍微错开一点。',''))
  self.assertTrue(ai._confirmed_followup_review_issue(frame,'想试试拼图或者手工。','semantic_OFF_TOPIC'))
 def test_reason_paraphrase_is_not_accepted_as_a_new_reason(self):
  turns=messages();frame=frame_for(turns[1:])
  with patch('ai._llm_chat',return_value=json.dumps({'evidence':'only repeats the earlier preference','decision':'REPEAT'})) as call:
   self.assertEqual(ai._followup_quality(turns,frame,'我就是更喜欢停顿。'),'semantic_REPEAT')
  self.assertIn('previous',json.loads(call.call_args.args[0][1]['content']))
 def test_unrelated_next_activity_is_rejected(self):
  turns=messages('那你接下来想试什么？');frame=frame_for(turns[1:])
  with patch('ai._llm_chat',return_value=json.dumps({'evidence':'lamp replacement is unrelated','decision':'OFF_TOPIC'})):
   self.assertEqual(ai._followup_quality(turns,frame,'先不说音乐了，我要换台灯。'),'semantic_OFF_TOPIC')
 def test_invalid_review_is_not_silently_allowed(self):
  turns=messages();frame=frame_for(turns[1:])
  with patch('ai._llm_chat',return_value='not json'):
   self.assertNotEqual(ai._followup_quality(turns,frame,'因为停顿能突出下一拍。'),'')
 def test_disagreement_does_not_silently_escape_topic_review(self):
  turns=messages('我不一定同意你的结论');frame=frame_for(turns[1:])
  with patch('ai._llm_chat',return_value=json.dumps({'evidence':'changes the topic instead of addressing disagreement','decision':'OFF_TOPIC'})) as call:
   self.assertEqual(ai._followup_quality(turns,frame,'那就换个话题，聊聊旅行。'),'semantic_OFF_TOPIC')
  self.assertEqual(call.call_count,1)

class ReceiptAnchor(unittest.TestCase):
 setUp=old.ContextIntegrationTests.setUp
 advance=old.ContextIntegrationTests.advance
 start=old.ContextIntegrationTests.start
 finish=old.ContextIntegrationTests.finish
 sent=old.ContextIntegrationTests.sent
 user=old.ContextIntegrationTests.user
 greet=old.ContextIntegrationTests.greet
 plan=old.ContextIntegrationTests.plan
 prompt=old.ContextIntegrationTests.prompt
 def shared(self):
  self.plan();self.advance(6*3600);self.start();self.finish()
 def test_original_life_event_survives_a_normal_reply(self):
  self.shared();self.user('我更喜欢自由一点的')
  memory.save_message(self.cid,'assistant','我也想保留一点余地。')
  self.user('那你接下来最想尝试什么？')
  prompt=self.prompt()
  self.assertIn('已经跟用户分享过',prompt);self.assertIn('疏密不均',prompt)
 def test_colloquial_followups_keep_the_committed_life_source(self):
  self.shared()
  for query in ('那你准备先怎么试？','为什么会选这个办法？','你会改主意吗？'):
   self.user(query)
   prompt=self.prompt()
   self.assertIn('已经跟用户分享过',prompt)
   self.assertIn('疏密不均',prompt)
   memory.save_message(self.cid,'assistant','我想留点停顿，再听听怎么接。')
 def test_explicit_topic_change_stops_receipt_inheritance(self):
  self.shared();self.user('换个话题，聊聊星星')
  memory.save_message(self.cid,'assistant','星光来自很远的地方。')
  self.user('为什么你会这样想？')
  self.assertNotIn('疏密不均',self.prompt())
 def test_followup_prompt_selection_does_not_delete_stored_history(self):
  memory.save_message(self.cid,'assistant','较早的一段记录。'*100)
  for i in range(8):
   self.user('继续说说')
   memory.save_message(self.cid,'assistant','第'+str(i)+'段不同的看法。'*30)
  self.user('然后呢')
  before=memory.load_message_records(self.cid)
  selected=ContextBuilder().build_messages(self.cid)
  self.assertLess(len(selected),len(before)+1)
  self.assertEqual(memory.load_message_records(self.cid),before)
 def test_a_long_previous_reply_keeps_an_assistant_anchor(self):
  memory.save_message(self.cid,'assistant','这是一段很长但真实保存的内容。'*200)
  self.user('为什么你会这样想？')
  selected=ContextBuilder().build_messages(self.cid)
  self.assertTrue(any(m['role']=='assistant' for m in selected))
  self.assertTrue(frame_for(selected[1:]).follows)

if __name__=='__main__':unittest.main()
