"""Prompt state distinctions do not invent facts or mark goals completed."""
import unittest
from core.life_reply_context import writer_notes
from core.grounded_dialogue import source_facts

class Notes(unittest.TestCase):
 def test_shared_task_distinguishes_end_without_work_and_unmet_tool(self):
  from core.life_reply_context import reply_task
  done={'status':'completed','next_step':''}
  for q in ('那你准备先怎么做？','那你想怎么放松？','你接下来想做什么？'):
   task=reply_task(done,q)
   self.assertEqual(task['kind'],'plan')
   self.assertIn('休息、犹豫',task['guidance'])
   self.assertIn('不要求每句话增加新的事实',task['guidance'])
   self.assertFalse(task['choice'])
  self.assertTrue(reply_task(done,'这几本书你想怎么放？')['choice'])
  pending=reply_task({'status':'active','next_step':'找抹布'},'那你准备先怎么做？')
  self.assertFalse(pending['finished_without_plan'])
  self.assertIn('找工具的计划不证明已拿到工具',pending['guidance'])
  self.assertEqual(reply_task(done,'我不一定同意，不过也想听听你的理由。')['kind'],'disagreement')
 def test_rest_does_not_require_recovering_already_placed_objects(self):
  from core.life_reply_context import completed_step_issue,tool_reference_issue
  f={'title':'整理桌面','status':'completed','progress':'散落的笔和纸张已归位','thought':'有点想躺平放松一下','next_step':''}
  self.assertEqual(completed_step_issue('先把手头散落的笔和纸张都找回来，再休息。',f),'repeated_completed_step')
  for body in ('再把手臂靠在椅背上闭眼休息。','不用去翻那些没用的文件。','我想把扶手擦一下。'):
   self.assertEqual(tool_reference_issue(body,f),'unrecorded_tool_reference',body)
  self.assertEqual(completed_step_issue('我想先放松一下，不急着安排别的事。',f),'')
  self.assertEqual(tool_reference_issue('我想先放松一下，不急着安排别的事。',f),'')
  self.assertEqual(tool_reference_issue('想先喝杯热茶。',f),'unrecorded_tool_reference')
  self.assertEqual(tool_reference_issue('想先休息，不想起床。',f),'unrecorded_posture_premise')
  self.assertEqual(tool_reference_issue('我想买杯热茶。',f),'')
 def test_completed_activity_status_is_not_an_unfinished_work_order(self):
  from core.life_reply_context import completed_step_issue,tool_reference_issue
  f={'title':'整理桌面','status':'completed','progress':'笔和纸归位'}
  self.assertEqual(completed_step_issue('先把桌面收拾干净，再休息。',f),'repeated_completed_activity')
  self.assertEqual(completed_step_issue('我想重新整理桌面试另一种摆法。',f),'')
  self.assertEqual(completed_step_issue('我不想再收拾桌面。',f),'')
  self.assertEqual(completed_step_issue('因为我知道整理完桌面后想休息。',f),'')
  self.assertEqual(completed_step_issue('我想先把桌面收拾干净。',f),'repeated_completed_activity')
  self.assertEqual(completed_step_issue('先把桌面收拾干净。',{**f,'status':'active'}),'')
  self.assertEqual(tool_reference_issue('我想先把椅子摆好。',f),'unrecorded_tool_reference')
  self.assertEqual(tool_reference_issue('我想找把椅子坐会儿。',f),'')
 def test_mixed_result_keeps_finished_and_unfinished_parts_separate(self):
  facts={'progress':'屏幕灰还没擦掉，但桌面笔和纸巾已归位','next_step':'找抹布擦屏幕','done_when':'屏幕擦干净','thought':'看着不安心'}
  notes=writer_notes(facts)
  self.assertEqual(notes['记录中明确的肯定结果'],['但桌面笔和纸巾已归位'])
  self.assertEqual(notes['记录中仍未满足的条件'],['屏幕灰还没擦掉'])
  self.assertEqual(notes['尚未执行的打算'],facts['next_step'])
  self.assertEqual(notes['保存的当前状况'],facts['progress'])
 def test_no_completion_is_inferred_from_a_goal(self):
  notes=writer_notes({'progress':'正在想怎么放书','done_when':'书架整理好'})
  self.assertNotIn('记录中明确的肯定结果',notes)
 def test_negative_completion_is_not_positive(self):
  notes=writer_notes({'progress':'没有完成整理，纸张还没收好'})
  self.assertNotIn('记录中明确的肯定结果',notes)
 def test_thoughts_cannot_supply_unrecorded_physical_premises(self):
  notes=writer_notes({'progress':'文件已放入对应位置','thought':'文件已归位，但新文件还在桌上，需先处理完再决定休息'})
  thought=notes['现在的想法（不作为发生记录）']
  self.assertNotIn('还在桌上',thought)
  self.assertNotIn('已归位',thought)
  self.assertIn('需先处理完',thought)
 def test_an_explicit_placement_result_is_not_scheduled_as_unfinished_again(self):
  from core.life_reply_context import completed_step_issue
  f={'progress':'新文件已放入对应位置'}
  self.assertEqual(completed_step_issue('先把新文件放进对应位置，再检查内容。',f),'repeated_completed_step')
  self.assertEqual(completed_step_issue('先检查新文件是否放进对应位置。',f),'')
  self.assertEqual(completed_step_issue('我想重新把新文件放进对应位置。',f),'')
 def test_saved_motive_and_thought_stay_available_to_the_writer(self):
  notes=writer_notes({'progress':'取下三本书','purpose':'想留出一块地方写字','thought':'不想桌面一直满着','next_step':'把书放回书架'})
  self.assertEqual(notes['自己的动机'],'想留出一块地方写字')
  self.assertEqual(notes['现在的想法（不作为发生记录）'],'不想桌面一直满着')
 def test_colloquial_current_wishes_are_not_lost_with_completed_chores(self):
  from core.life_reply_context import private_thought_notes
  f={'progress':'笔和纸张已归位','thought':'终于不用盯着那些乱糟糟的东西了，有点想躺平放松一下，桌上有一杯奶茶'}
  notes=private_thought_notes(f)
  self.assertEqual(notes,'有点想躺平放松一下')
  self.assertEqual(writer_notes(f)['现在的想法（不作为发生记录）'],notes)
 def test_executed_step_is_read_only_and_not_replaced_by_the_next_one(self):
  event={'id':1,'activity_id':1,'progress':'纸张归位','step_taken':'把纸收进文件夹','outcome':'progressed'}
  world={'activities':[{'id':1,'title':'整理','purpose':'腾出地方','next_step':'找抹布'}],'events':[event]}
  notes=writer_notes(source_facts(world,1))
  self.assertEqual(notes['这次尝试的动作'],'把纸收进文件夹')
  self.assertEqual(notes['尚未执行的打算'],'找抹布')
  self.assertNotIn('purpose',event)
 def test_missing_step_does_not_gain_an_invented_one(self):
  self.assertNotIn('这次尝试的动作',writer_notes({'progress':'纸张归位'}))
 def test_placement_synonyms_and_ba_construction_keep_completed_state(self):
  from core.life_reply_context import completed_step_issue
  f={'progress':'已把旧文件归入文件夹，新文件已放入对应位置'}
  for text in ('我打算先扫一眼新文件，再把新文件扔进对应文件夹。','我打算先扫一眼新文件，再把它扔进对应文件夹。','先把旧文件放进文件夹。','先按顺序把新文件放进去，再检查一遍。'):
   self.assertEqual(completed_step_issue(text,f),'repeated_completed_step')
  self.assertEqual(completed_step_issue('先检查新文件是否放进对应文件夹。',f),'')
  self.assertEqual(completed_step_issue('我想重新把新文件放进对应文件夹。',f),'')
  self.assertEqual(completed_step_issue('我想把另一份文件放进文件夹。',f),'')
 def test_unrelated_rearrangement_cannot_waive_completed_action(self):
  from core.life_reply_context import completed_step_issue
  self.assertEqual(completed_step_issue('先重新排书，再把纸巾归位。',{'progress':'纸巾已归位'}),'repeated_completed_step')
  self.assertEqual(completed_step_issue('先把纸巾归位。',{'progress':'纸巾还没归位'}),'')
  self.assertEqual(completed_step_issue('先擦屏幕，再整理笔和纸巾。',{'progress':'笔和纸巾已归位'}),'repeated_completed_step')
  self.assertEqual(completed_step_issue('我想把笔按颜色重新排一下。',{'progress':'笔已归位'}),'')
 def test_saved_contents_do_not_establish_a_container(self):
  from core.life_reply_context import tool_reference_issue
  f={'progress':'笔和纸巾已归位','next_step':'找纸巾盒'}
  for text in ('先把手伸进纸巾盒抽张纸巾。','我想打开抽屉拿纸。','我准备从笔筒取笔。'):
   self.assertEqual(tool_reference_issue(text,f),'unrecorded_tool_reference')
  for text in ('我想找个纸巾盒。','先看看有没有纸巾盒。','我想做一个纸巾盒。'):
   self.assertEqual(tool_reference_issue(text,f),'')
  self.assertEqual(tool_reference_issue('先打开纸巾盒。',{'progress':'纸巾盒放在桌面'}),'')
  self.assertEqual(tool_reference_issue('我想试试笔还能不能写。',{'progress':'笔记本翻开第一页'}),'unrecorded_tool_reference')
  self.assertEqual(tool_reference_issue('我想先用笔写字。',{'progress':'找到笔记本','next_step':'找笔记本'}),'unrecorded_tool_reference')
  self.assertEqual(tool_reference_issue('我想先用纸巾擦灰。',{'progress':'找到纸巾盒','next_step':'找纸巾盒'}),'unrecorded_tool_reference')
  self.assertEqual(tool_reference_issue('我想先用纸巾擦灰。',{'progress':'纸巾盒放在桌面'}),'unrecorded_tool_reference')
  self.assertEqual(tool_reference_issue('我想试试笔还能不能写。',{'progress':'旁边有一支被压扁的笔'}),'')
 def test_pending_search_is_not_possession_but_a_future_prerequisite_is_valid(self):
  from core.life_reply_context import unmet_tool_issue
  f={'progress':'屏幕灰还没擦掉，纸巾已归位','next_step':'找把抹布擦掉屏幕灰'}
  for text in ('我想先用抹布擦灰。','先拿抹布去擦灰。'):
   self.assertEqual(unmet_tool_issue(text,f),'unmet_tool_prerequisite')
  for text in ('我想先找抹布，再用抹布擦灰。','等找到抹布，我想用抹布擦灰。','先用纸巾擦灰。'):
   self.assertEqual(unmet_tool_issue(text,f),'')
  self.assertEqual(unmet_tool_issue('先用抹布擦灰。',{**f,'progress':'找到抹布，屏幕灰还没擦掉'}),'')
 def test_a_search_plan_is_not_a_found_or_not_found_result(self):
  from core.life_reply_context import search_outcome_issue,reply_task
  f={'progress':'屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}
  for text in ('我想等找到抹布再擦。','我还不确定有没有找到抹布。','还不知道抹布找没找到，我还准备找。','我想先找抹布，找到了再擦。'):
   self.assertEqual(search_outcome_issue(text,f),'',text)
  for text in ('我已经找到抹布了。','我找过了，没找到抹布。','我想找过抹布。','我想先歇会儿，抹布已经找到了。','找不到抹布。'):
   self.assertEqual(search_outcome_issue(text,f),'unrecorded_search_outcome',text)
  for text in ('抹布没找到。','还没找到。'):
   self.assertEqual(search_outcome_issue(text,f),'unrecorded_search_outcome',text)
  noted={**f,'progress':'截至现在尚未找到抹布，屏幕灰还没擦掉'}
  self.assertEqual(search_outcome_issue('还没找到。',noted),'')
  self.assertEqual(search_outcome_issue('我刚才找了一遍，还是没找到。',noted),'unrecorded_search_outcome')
  borrowed={**f,'progress':'纸巾尚未找到，屏幕灰还没擦掉'}
  self.assertEqual(search_outcome_issue('还没找到。',borrowed),'unrecorded_search_outcome')
  self.assertEqual(search_outcome_issue('抹布还没找到。',borrowed),'unrecorded_search_outcome')
  from core.life_reply_context import recorded_find_report,object_missing
  for obj in ('抹布','纸巾'):
   for state in (f'尚未找到{obj}',f'{obj}尚未找到',f'{obj}还没找到'):
    with self.subTest(object=obj,state=state):
     self.assertTrue(object_missing(state,obj))
     self.assertFalse(object_missing(state,'纸巾' if obj=='抹布' else '抹布'))
     self.assertEqual(search_outcome_issue('还没找到。',{**f,'progress':state},query=f'{obj}找到了吗？'),'')
  multi={'progress':'抹布已找到，纸巾已找到','step_taken':''}
  with self.subTest(omitted='explicit target with two found objects'):
   self.assertTrue(recorded_find_report('已经找到了',multi,query='抹布找到了吗？'))
  with self.subTest(omitted='one other object found is not the target'):
   self.assertFalse(recorded_find_report('已经找到了',{'progress':'抹布尚未找到，纸巾已找到'},query='抹布找到了吗？'))
  self.assertFalse(recorded_find_report('已经找到了',{'progress':'纸巾尚未找到','step_taken':''}))
  self.assertFalse(recorded_find_report('已经找到了',{'progress':'抹布已找到，纸巾已找到','step_taken':''}))
  self.assertTrue(recorded_find_report('已经找到了',{'progress':'抹布已找到，屏幕灰还没擦掉','step_taken':''}))
  for text in ('还没找。','还没开始找抹布呢。'):
   self.assertEqual(search_outcome_issue(text,f),'unrecorded_search_outcome',text)
  self.assertEqual(search_outcome_issue('不知道是否找到。',f),'')
  self.assertEqual(search_outcome_issue('没找到再等会儿。',f),'')
  self.assertEqual(search_outcome_issue('还没开始找抹布呢。',{**f,'progress':'还没开始找抹布，屏幕灰还没擦掉'}),'')
  self.assertEqual(search_outcome_issue('还没找到。',{**f,'progress':'找过抹布，还没找到'}),'')
  self.assertEqual(search_outcome_issue('我已经找到抹布了。',{**f,'progress':'找到抹布，屏幕灰还没擦掉'}),'')
  asked=reply_task({'status':'active','next_step':'找抹布擦屏幕'},'抹布找到了吗？')
  self.assertIn('不能说已经找到',asked['guidance'])
  self.assertIn('还不确定',asked['guidance'])
 def test_search_state_is_not_a_failed_search_and_taking_needs_the_tool(self):
  from core.life_reply_context import search_outcome_issue,unmet_tool_issue,completed_step_issue
  from core.grounded_dialogue import expression_part_issue
  pending={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','thought':'想找块抹布再擦','next_step':'找抹布擦屏幕'}
  for text in ('准备去找抹布。','先别急着擦，我得先找块抹布。','我觉得还是得再找块抹布。','找找有没有抹布。','先看看有没有抹布。','如果找到抹布，再拿来擦灰。','没找到再等会儿。'):
   self.assertEqual(search_outcome_issue(text,pending),'',text)
   self.assertEqual(unmet_tool_issue(text,pending),'',text)
   self.assertEqual(expression_part_issue(text,'intent',pending),'',text)
  self.assertEqual(search_outcome_issue('还没找到。',pending),'unrecorded_search_outcome')
  self.assertEqual(expression_part_issue('还没找到。','view',pending),'unrecorded_search_outcome')
  self.assertEqual(search_outcome_issue('还不确定，先确认一下再说。',pending),'')
  self.assertEqual(expression_part_issue('还不确定，先确认一下再说。','view',pending),'')
  for text in ('还没找。','还没开始找抹布呢。','还没找，准备去找抹布。'):
   self.assertEqual(search_outcome_issue(text,pending),'unrecorded_search_outcome',text)
   self.assertEqual(expression_part_issue(text,'view',pending),'unrecorded_search_outcome',text)
  self.assertEqual(expression_part_issue('还没开始找抹布呢。','view',{**pending,'progress':'还没开始找抹布，屏幕灰还没擦掉'}),'')
  self.assertEqual(expression_part_issue('还没找到。','view',{**pending,'progress':'找过抹布，还没找到'}),'')
  for text in ('我找过但没找到抹布。','我已经找到抹布了。','还没找，我已经找到抹布了。','好呀，我已经找到抹布了。'):
   self.assertEqual(search_outcome_issue(text,pending),'unrecorded_search_outcome',text)
   self.assertTrue(expression_part_issue(text,'view',pending),text)
  for text in ('抹布就在桌边。','找找有没有抹布，抹布就在桌边。'):
   self.assertEqual(search_outcome_issue(text,pending),'',text)
   self.assertTrue(expression_part_issue(text,'view',pending),text)
  self.assertEqual(unmet_tool_issue('准备去拿抹布。',pending),'unmet_tool_prerequisite')
  self.assertEqual(unmet_tool_issue('还没找，正打算去拿。',pending),'unmet_tool_prerequisite')
  self.assertTrue(expression_part_issue('还没找，正打算去拿。','view',pending))
  held={'progress':'找到抹布，屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}
  self.assertEqual(unmet_tool_issue('准备去拿抹布。',held),'')
  self.assertEqual(search_outcome_issue('准备去拿抹布。',held),'')
 def test_completed_activity_scope_follows_the_remaining_work(self):
  from core.life_reply_context import completed_step_issue
  finished={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','next_step':''}
  self.assertEqual(completed_step_issue('要是能再弄点时间，把桌面彻底收拾干净。',finished),'repeated_completed_activity')
  partial={'title':'整理桌面','status':'active','progress':'笔和纸张已归位，屏幕灰还没擦掉','next_step':'擦掉屏幕灰'}
  self.assertEqual(completed_step_issue('先把屏幕灰擦掉。',partial),'')
  self.assertEqual(completed_step_issue('再把笔和纸收好。',partial),'repeated_completed_step')
  named_done={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位，屏幕灰还没擦掉','next_step':'擦掉屏幕灰'}
  self.assertEqual(completed_step_issue('先把屏幕灰擦掉。',named_done),'')
if __name__=='__main__':unittest.main()
