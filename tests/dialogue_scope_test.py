"""Positive grammar/continuity cases and adversarial source laundering cases."""
import re,threading,unittest,json
from unittest.mock import patch
from types import SimpleNamespace
import ai
from core.dialogue_context import frame_for
from core.grounded_dialogue import expression_part_issue,experience_assertion,dialogue_projection,generate
from core.grounded_wording import wording_schema,last_method
from grounded_dialogue_test import Model,draft
F={'title':'整理书架','progress':'整理好书架顶层的三本旧书，腾出桌面空间','thought':'心里踏实','next_step':'继续整理书架'}
class Scope(unittest.TestCase):
 def test_modest_motivation_does_not_require_an_invented_practical_benefit(self):
  self.assertEqual(expression_part_issue('我只是想试试按颜色排，没想那么复杂。','view',F),'')
  self.assertTrue(expression_part_issue('我只是想试试按颜色排，杯子是蓝色。','view',F))
  self.assertTrue(expression_part_issue('我就是想起以前买的书。','view',F))
 def test_uncertainty_is_not_a_claim_of_unrecorded_capability(self):
  self.assertEqual(expression_part_issue('我不确定它还能不能写，我想先试试笔。','view',{**F,'progress':'笔放在桌面'}),'')
  self.assertTrue(expression_part_issue('我不确定它还能不能写，我刚才试过。','view',F))
  self.assertTrue(expression_part_issue('我不确定它还能不能写，笔是蓝色。','view',F))
 def test_shortened_multiple_clause_reason_cannot_reprise_a_longer_answer(self):
  from core.expression_quality import clause_reprise
  old='我想先按封面颜色深浅来排，想看看能不能把最亮的放最前面，让桌面看起来亮堂堂的。'
  self.assertTrue(clause_reprise('因为我想把最亮的放最前面，想让桌面看起来亮堂堂的。',[old]))
  self.assertFalse(clause_reprise('我想把最亮的放最后面，想看看换个方向的效果。',[old]))
  self.assertFalse(clause_reprise('我想把两本书排在前面。',['我想把三本书排在前面。']))
  self.assertFalse(clause_reprise('我想把旧书放前面。',['我不想把旧书放前面。']))
  self.assertFalse(clause_reprise('我想把旧书放前面。',['如果地方够，我想把旧书放前面。']))
  self.assertFalse(clause_reprise('我想把红书放前面，不把蓝书放前面。',['我想不把红书放前面，把蓝书放前面。']))
  old='我想先把屏幕灰擦掉，因为我不想让视线总被遮挡着。'
  self.assertTrue(clause_reprise('我想先擦掉灰，因为我不想让视线被挡住。',[old],reasons_only=True))
  self.assertFalse(clause_reprise('我想先擦掉灰，因为我不想把灰带到别处。',[old],reasons_only=True))
  self.assertTrue(clause_reprise('因为我想先歇一会儿。',['我想先歇一会儿。']))
  self.assertFalse(clause_reprise('没什么特别原因，我就是想暂时闲着。',['我想先歇一会儿。']))
  self.assertFalse(clause_reprise('我还是想先歇会儿，别的先不安排。',['我想先歇一会儿。']))
 def test_saved_current_feeling_and_pending_action_can_be_spoken_without_i(self):
  f={**F,'progress':'屏幕灰还没擦掉，纸巾已归位','thought':'屏幕太灰了，看着不安心，继续找抹布','next_step':'找把抹布擦掉屏幕灰'}
  self.assertEqual(expression_part_issue('最在意屏幕灰，看着不安心，继续找抹布擦掉它。','view',f),'')
  self.assertTrue(expression_part_issue('最在意屏幕灰，看着不安心，抹布是蓝色。','view',f))
  self.assertTrue(expression_part_issue('看着不安心，继续找抹布。','view',F))
 def test_a_next_step_can_omit_the_first_person_but_cannot_claim_a_state(self):
  f={**F,'progress':'屏幕灰还没擦掉，纸巾已归位','purpose':'让视线更清晰','next_step':'找把抹布擦掉屏幕灰'}
  self.assertEqual(expression_part_issue('先找块抹布擦掉屏幕灰，让视线更清晰。','intent',f),'')
  self.assertTrue(expression_part_issue('先找块抹布，抹布是蓝色。','intent',f))
  self.assertTrue(expression_part_issue('先找到抹布了，再擦屏幕。','intent',f))
 def test_unmet_prerequisite_stays_conditional_not_completed(self):
  f={**F,'progress':'屏幕灰还没擦掉','next_step':'找把抹布擦屏幕灰'}
  self.assertEqual(expression_part_issue('等找到抹布，我想先擦一小块试试。','intent',f),'')
  self.assertEqual(expression_part_issue('先找把抹布，等把它拿到手再擦灰。','intent',f),'')
  self.assertTrue(expression_part_issue('找到抹布了，我想先擦一小块。','intent',f))
  self.assertTrue(expression_part_issue('等找到抹布。杯子是蓝色。','intent',f))
 def test_native_intention_cannot_turn_into_recollection(self):
  schema=wording_schema(F,' '.join(F.values()),next_question=False,choice_question=False,reason_question=False,history=[],anchor='')['话']['pattern']
  self.assertTrue(re.fullmatch(schema,'我想先把旧书排好。'))
  self.assertFalse(re.fullmatch(schema,'我想起上次整理书架。'))
 def test_future_inspection_question_is_not_an_asserted_discovery(self):
  f={**F,'progress':'文件归位','next_step':'检查文件内容'}
  self.assertEqual(expression_part_issue('我想先看看文件有没有重复内容。','intent',f),'')
  self.assertTrue(expression_part_issue('我想先看看文件有没有重复内容，桌上有新杯子。','intent',f))
  self.assertTrue(expression_part_issue('我想先看看文件，发现有重复内容。','intent',f))
  self.assertEqual(expression_part_issue('我想先确认一下新文件有没有需要处理的。','intent',f),'')
  self.assertTrue(expression_part_issue('我想先确认一下，桌上有新杯子。','intent',f))
  self.assertTrue(expression_part_issue('我想先确认文件里有病毒。','intent',f))
 def test_waiting_for_a_future_step_does_not_claim_its_completion(self):
  f={**F,'progress':'新文件归位','next_step':'检查新文件内容'}
  self.assertEqual(expression_part_issue('我先看看内容，等确认了再决定要不要整理。','intent',f),'')
  self.assertTrue(expression_part_issue('我先看看内容。确认了，我想整理。','intent',f))
  self.assertTrue(expression_part_issue('等确认了再整理。杯子放回去了。','intent',f))
 def test_current_self_feeling_does_not_allow_a_world_predicate(self):
  self.assertEqual(expression_part_issue('我觉得踏实些，想先把书按作者排。','view',F),'')
  self.assertTrue(expression_part_issue('我觉得杯子是蓝色。','view',F))
 def test_an_explicit_next_step_can_inspect_and_branch_without_claiming_the_result(self):
  f={**F,'progress':'新文件归位','next_step':'检查新文件内容，若无关可暂存，若相关则继续整理'}
  self.assertEqual(expression_part_issue('先检查新文件，若无关就暂存，若相关就继续整理。','intent',f),'')
  self.assertTrue(expression_part_issue('先检查新文件，发现里面有病毒。','intent',f))
  self.assertEqual(expression_part_issue('我怕误删有用文件。','view',f),'')
  self.assertTrue(expression_part_issue('我怕误删了文件。','view',f))
 def test_inspection_verb_scopes_future_actions_but_not_a_discovered_fact(self):
  f={**F,'progress':'新文件归位','next_step':'检查新文件内容'}
  self.assertEqual(expression_part_issue('先扫一眼新文件，确认内容是否需要整理，不用急着动。如果内容无关，就暂时放一边，等明天再决定要不要继续处理。','intent',f),'')
  self.assertTrue(expression_part_issue('先扫一眼新文件，发现里面有病毒。','intent',f))
  self.assertTrue(expression_part_issue('先扫一眼新文件。杯子是蓝色。','intent',f))
 def test_first_person_next_action_and_pragmatic_prefix_are_not_new_facts(self):
  f={**F,'progress':'新文件归位','next_step':'检查新文件内容'}
  self.assertEqual(expression_part_issue('先别急，我先把新文件内容扫一眼，看看是不是真的有用，要是没啥事就先放一边，免得乱糟糟的。','intent',f),'')
  self.assertTrue(expression_part_issue('我先看看新文件，发现里面有病毒。','intent',f))
  self.assertTrue(expression_part_issue('先别急。杯子是蓝色。','intent',f))
  self.assertTrue(expression_part_issue('我先打开抽屉取文件。','intent',f))
 def test_reconsidering_a_future_method_cannot_launder_a_world_state(self):
  f={**F,'progress':'文件归位','next_step':'检查文件内容'}
  self.assertEqual(expression_part_issue('那我再想想别的办法，比如先按文件夹分类，这样明天找东西会不会更快？','view',f),'')
  self.assertTrue(expression_part_issue('那我再想想别的办法，杯子是蓝色。','view',f))
  self.assertTrue(expression_part_issue('那我再想想别的办法，比如我以前买过杯子。','view',f))
 def test_causal_prefix_does_not_change_a_personal_intention_into_a_fact(self):
  f={**F,'progress':'新文件归位','next_step':'检查文件内容'}
  self.assertEqual(expression_part_issue('因为我只想把无关的放一边，避免浪费时间。','view',f),'')
  self.assertEqual(expression_part_issue('因为我要先检查文件，再决定要不要继续。','view',f),'')
  self.assertTrue(expression_part_issue('因为杯子是蓝色。','view',f))
  self.assertTrue(expression_part_issue('因为我发现文件里有病毒。','view',f))
 def test_literal_saved_motive_and_future_condition_are_not_existing_scenes(self):
  f={**F,'progress':'屏幕灰还没擦掉','purpose':'让桌面清爽，方便明天工作','next_step':'找抹布擦屏幕'}
  self.assertEqual(expression_part_issue('最在意桌面清爽，方便明天工作。','view',f),'')
  self.assertEqual(expression_part_issue('先找抹布擦屏幕，等灰擦掉再排桌面。','intent',f),'')
  self.assertTrue(expression_part_issue('最在意桌面清爽，桌上有新杯子。','view',f))
  self.assertTrue(expression_part_issue('等灰擦掉再排桌面。杯子是蓝色。','intent',f))
 def test_casual_chat_rejects_a_cluster_of_report_jargon(self):
  from core.expression_quality import everyday_issue
  text='我要确保内容无误，再专注处理相关事项。'
  self.assertEqual(everyday_issue(text,'你为什么这么选？'),'report_style')
  self.assertEqual(everyday_issue('我想确保别把纸弄坏。','你准备怎么做？'),'')
  self.assertEqual(everyday_issue(text,'请写成工作汇报。'),'')
 def test_projection_preserves_literal_committed_facts_without_trusting_old_stories(self):
  f={**F,'progress':'屏幕灰还没擦掉，但桌面笔和纸巾已归位'}
  history=[{'role':'assistant','content':f['progress']+'。我以前在学校用过蓝抹布。'}]
  view=dialogue_projection(history,f)
  self.assertIn('屏幕灰还没擦掉',str(view))
  self.assertIn('纸巾已归位',str(view))
  self.assertNotIn('学校',str(view))
  self.assertNotIn('蓝抹布',str(view))
 def test_own_world_does_not_become_the_users_files_or_an_invented_failed_trial(self):
  f={**F,'progress':'屏幕灰还没擦掉，但桌面笔和纸巾已归位','next_step':'找抹布擦屏幕灰'}
  self.assertEqual(expression_part_issue('先把你新文件找出来，再检查内容。','intent',f),'world_user_ownership_mix')
  self.assertEqual(expression_part_issue('最在意屏幕灰，想怎么试都试不着。','view',f),'unrecorded_attempt_outcome')
  self.assertEqual(expression_part_issue('先擦屏幕，再把笔和纸巾归位。','intent',f),'repeated_completed_step')
  self.assertEqual(expression_part_issue('我想先用纸巾擦屏幕，再把纸巾归位。','intent',f),'')
 def test_counterfactual_completion_is_not_reported_history(self):
  f={**F,'progress':'新文件归位','next_step':'检查文件内容'}
  self.assertEqual(expression_part_issue('如果直接分错了文件，可能还得重新找。','view',f),'')
  self.assertTrue(expression_part_issue('我刚才分错了文件。','view',f))
  self.assertTrue(expression_part_issue('如果昨天分错了文件，我想重新整理。','view',f))
  self.assertTrue(expression_part_issue('如果分错了文件。杯子归位了。','view',f))
  self.assertTrue(expression_part_issue('如果分错了文件，我以前也买过新杯子。','view',f))
 def test_concession_does_not_create_user_ownership_or_a_possessed_tool(self):
  f={**F,'progress':'屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}
  self.assertTrue(expression_part_issue('我想先把手边的抹布拿来。','intent',f))
  self.assertEqual(expression_part_issue('没关系，我还是更想先看看，不然可能白忙一趟。','view',f),'')
  self.assertTrue(expression_part_issue('没关系，我已经找到抹布。','view',f))
 def test_unrecorded_key_binding_cannot_become_a_world_affordance(self):
  f={**F,'progress':'新文件归位','next_step':'检查文件内容'}
  self.assertEqual(expression_part_issue('先按 Ctrl+Shift+M 全选，再检查文件。','intent',f),'unrecorded_procedural_detail')
 def test_elliptical_preference_is_not_a_world_claim(self):
  self.assertEqual(expression_part_issue('不想按年份放，只想按作者排。','view',F),'')
 def test_follow_on_proposed_action_remains_future(self):
  self.assertEqual(expression_part_issue('我想把三本旧书按颜色摆一遍，腾出桌面。','intent',F),'')
 def test_a_future_cannot_launder_an_independent_world_state(self):
  self.assertTrue(expression_part_issue('我想整理书，杯子是蓝色。','intent',F))
 def test_explicit_future_action_is_not_a_claim_of_completion(self):
  self.assertEqual(expression_part_issue('我想把桌面留得更空，下次只放必需品。','intent',F),'')
  self.assertTrue(expression_part_issue('我想把桌面留得更空，下次杯子是蓝色。','intent',F))
  self.assertTrue(expression_part_issue('下次只放必需品。杯子是蓝色。','intent',F))
 def test_conditional_scope_ends_at_sentence_boundary(self):
  self.assertTrue(expression_part_issue('如果按年份排会省事。杯子是蓝色。','view',F))
 def test_future_exploration_does_not_assert_the_answer(self):
  text='我想看看不同年代的写法有没有差别。'
  self.assertEqual(expression_part_issue(text,'view',F),'')
  self.assertFalse(experience_assertion(text))
 def test_exploration_cannot_launder_a_later_existence_claim(self):
  self.assertTrue(expression_part_issue('我想看看有没有差别，书架上有蓝色杯子。','view',F))
 def test_a_future_object_cannot_have_an_unrecorded_borrowing_history(self):
  self.assertTrue(expression_part_issue('我想先放最近借的书。','intent',F))
 def test_prospective_frequency_is_not_a_claimed_old_habit(self):
  self.assertEqual(expression_part_issue('我担心每次取书都得重新翻找。','view',F),'')
  self.assertTrue(expression_part_issue('我每次取书都得重新翻找。','view',F))
  self.assertTrue(expression_part_issue('因为我每次都这样找书。','view',F))
 def test_opinion_cannot_introduce_a_physical_episode_as_a_worry(self):
  self.assertTrue(expression_part_issue('我不想翻书，怕书被摸掉皮。','view',F))
 def test_lexical_nonpast_words_do_not_certify_actual_experience(self):
  self.assertEqual(expression_part_issue('我想通过颜色找书，不过不想记年份。','view',F),'')
  self.assertTrue(expression_part_issue('我想通过颜色找书，不过我以前读过它。','view',F))
 def test_ordinal_is_not_an_exact_count(self):
  f={**F,'progress':'第三本旧书放回书架'}
  self.assertTrue(expression_part_issue('我想先把三本旧书摆好。','intent',f))
 def test_literal_choices_survive_but_unrecorded_old_stories_do_not(self):
  history=[{'role':'user','content':'之前聊过音乐。'},{'role':'assistant','content':'昨天读了《未知的书》，心里很高兴。'},
           {'role':'user','content':'想怎么摆？'},{'role':'assistant','content':'我想按作者排。'}]
  result=dialogue_projection(history,F)
  self.assertIn(history[-1],result)
  self.assertNotIn('未知的书',str(result))
  self.assertNotIn('之前聊过音乐',str(result))
 def test_native_pattern_has_escaped_not_literal_newline(self):
  s=wording_schema(F,' '.join(F.values()),next_question=False,choice_question=False,reason_question=False,history=[],anchor='')
  self.assertNotIn('\n',s['话']['pattern'])
  self.assertIn(r'\n',s['话']['pattern'])
  self.assertFalse(re.fullmatch(s['话']['pattern'],'我想把那本新书放好。'))
 def test_next_step_uses_real_objects_and_affirmed_choice(self):
  anchor='我宁愿按封面颜色从深到浅排，不想按年份排。'
  self.assertEqual(last_method([],anchor),'封面颜色从深到浅')
  s=wording_schema(F,' '.join(F.values()),next_question=True,choice_question=False,reason_question=False,history=[],anchor=anchor)
  self.assertTrue(re.fullmatch(s['话']['pattern'],'我想先把三本旧书放一起比颜色，再看看怎样排顺眼。'))
  self.assertTrue(expression_part_issue('我想先翻抽屉里的收纳盒。','intent',F))
 def test_choice_schema_cannot_add_an_unasked_memory_motive(self):
  s=wording_schema(F,' '.join(F.values()),next_question=False,choice_question=True,reason_question=False,history=[],anchor='')
  self.assertTrue(re.fullmatch(s['话']['pattern'],'我更喜欢按年份排。'))
  self.assertFalse(re.fullmatch(s['话']['pattern'],'我更喜欢按年份排，免得把回忆藏起来。'))
 def test_opinion_does_not_certify_autobiography(self):
  for text in ('我想按年份排，免得把回忆藏起来。','我更喜欢按作者排，因为大学时喜欢读诗。'):
   self.assertTrue(expression_part_issue(text,'view',F))
 def test_always_positive_model_cannot_allow_past_or_unscoped_facts(self):
  for body in ('我觉得杯子已归位。','我想整理书，杯子是蓝色。','想先放最近借的书。'):
   model=Model([draft(view=body)]*4)
   answer,issue=generate(model,F,'接着说说？',[],threading.Event())
   self.assertEqual(answer,'');self.assertTrue(issue)
class ReviewerProtocol(unittest.TestCase):
 def test_ordinary_retry_never_overrides_negative_or_uncertain_review(self):
  frame=frame_for([{'role':'assistant','content':'我想休息一下。'},{'role':'user','content':'为什么？'}])
  for issue in ('semantic_REPEAT','semantic_OFF_TOPIC','semantic_UNCERTAIN','followup_review_invalid','followup_review_unavailable'):
   self.assertTrue(ai._confirmed_followup_review_issue(frame,'同一话题里的另一句自然短话。',issue))
  self.assertFalse(ai._confirmed_followup_review_issue(frame,'自然回应。',''))
 def test_completed_activity_status_reaches_reviewer_without_bypassing_its_verdict(self):
  from core.grounded_dialogue import START,END
  facts={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','thought':'有点想躺平放松一下','next_step':''}
  text='我想先歇会儿。'
  rows=[{'role':'system','content':'【与你这轮聊天有关的生活记忆】'+START+json.dumps(facts,ensure_ascii=False)+END},
        {'role':'assistant','content':'我有点想躺平放松一下。'},{'role':'user','content':'那你准备先怎么做？'}]
  provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))
  for verdict in ('ALLOW','OFF_TOPIC','UNCERTAIN'):
   with ai.text_provider_scope(provider),patch('ai._llm_chat',return_value=json.dumps({'evidence':text.rstrip('。'),'decision':verdict})) as call:
    issue=ai._followup_quality(rows,frame_for(rows[1:]),text)
   self.assertEqual(issue,'' if verdict=='ALLOW' else 'semantic_'+verdict)
   prompt=call.call_args.args[0]
   self.assertEqual(json.loads(prompt[-1]['content'])['已记录活动']['status'],'completed')
   from core.life_reply_context import reply_task
   self.assertIn(reply_task(facts,rows[-1]['content'],rows[-2]['content'])['guidance'],prompt[0]['content'])
 def check(self,verdict,evidence):
  text='我想顺着同一位作者接着读。'
  turns=[{'role':'system','content':'【与你这轮聊天有关的生活记忆】整理书架'},
         {'role':'assistant','content':'我想按作者排。'}, {'role':'user','content':'为什么你会这样想？'}]
  provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))
  with ai.text_provider_scope(provider),patch('ai._llm_chat',return_value=json.dumps({'evidence':evidence,'decision':verdict})) as call:
   issue=ai._followup_quality(turns,frame_for(turns[1:]),text)
  return issue,call.call_args.args[0]
 def test_forged_evidence_cannot_certify_a_reply(self):
  issue,_=self.check('ALLOW','上次已经读过')
  self.assertEqual(issue,'followup_review_invalid')
 def test_negative_verdict_is_not_overridden_by_calibration(self):
  for decision in ('REPEAT','OFF_TOPIC','POETIC','UNCERTAIN'):
   issue,_=self.check(decision,'我想顺着同一位作者接着读')
   self.assertEqual(issue,'semantic_'+decision)
 def test_calibration_keeps_the_actual_turn_last(self):
  issue,turns=self.check('ALLOW','我想顺着同一位作者接着读')
  self.assertEqual(issue,'')
  self.assertEqual(json.loads(turns[-1]['content'])['用户当前问句'],'为什么你会这样想？')
  samples=[json.loads(r['content']) for r in turns[:-1] if r['role']=='assistant']
  self.assertEqual({s['decision'] for s in samples},{'ALLOW','REPEAT','OFF_TOPIC'})
if __name__=='__main__':unittest.main()
