"""Record-bound facts, dynamic opinions, fail-closed review and continuity."""
import json, threading, unittest
from types import SimpleNamespace
from core.grounded_dialogue import (START,END,read_facts,source_facts,opening_issue,
    detail_issue,generate,supported_model,pure_proposal,factual_vocabulary_issue,
    self_echo_issue,contextual_proposal,review,record_options,expression_part_issue)
FACTS={'title':'整理书桌','place':'书房','status':'active',
    'progress':'蓝色文件夹放在书架中层了，桌面空出来了',
    'thought':'中层比较好拿，不想把桌面堆满','next_step':'把纸张按用途分开收好'}
VIEW='我更喜欢按用途放文件夹，拿起来更方便。'
INTENT='我想把纸张按用途分开收好。'
def draft(record='',view='',intent=None):
    return {'引用进展':record, **({'现在看法':view} if intent is None else {'未做打算':intent})}
class Model:
    config=SimpleNamespace(provider='ollama',model='qwen3.5:2b')
    def __init__(self,drafts=(),verdicts=()):
        self.drafts=list(drafts);self.verdicts=list(verdicts);self.calls=[];self.last_draft=self.drafts[-1] if self.drafts else None;self.last_verdict=self.verdicts[-1] if self.verdicts else True
    def chat(self,messages,**kw):
        self.calls.append((messages,kw))
        if '独立生活事实核对器' in messages[0]['content']:
            v=self.verdicts.pop(0) if self.verdicts else self.last_verdict
            return json.dumps(v if isinstance(v,dict) else {'是否支持':v},ensure_ascii=False)
        value=self.drafts.pop(0) if self.drafts else self.last_draft
        if value is None:raise AssertionError('Unexpected writer call')
        if kw.get('response_format',{} ) and '话' in kw['response_format'].get('properties',{}) and isinstance(value,dict):
            return json.dumps({**{k:v['enum'][0] for k,v in kw['response_format']['properties'].items() if k!='话'},'话':value.get('现在看法',value.get('未做打算',''))},ensure_ascii=False)
        if kw.get('response_format') is None and isinstance(value,dict):
            return value.get('现在看法',value.get('未做打算','')) if not value.get('引用进展') else json.dumps(value,ensure_ascii=False)
        return value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
class Grounding(unittest.TestCase):
    def test_minimal_conversation_format_keeps_facts_and_negative_review_binding(self):
        f={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','thought':'有点想放松','next_step':''}
        rejected=draft(intent='我昨天买过新椅子。')
        good='我还没想好。'
        m=Model([rejected,draft(intent=good)])
        self.assertEqual(generate(m,f,'那你想怎么放松？',[],threading.Event(),user_turn=True),(good,''))
        writer_calls=[(msgs,kw) for msgs,kw in m.calls if '【保存的生活记录】' in msgs[0]['content']]
        self.assertEqual(set(writer_calls[-1][1]['response_format']['properties']),{'话'})
        self.assertNotIn('不要JSON',writer_calls[-1][0][0]['content'])
        for body in ('我还没想好，椅背有点硬。','我准备把已归位的纸张再收好。','我想先喝杯热茶。'):
            self.assertEqual(generate(Model([rejected,draft(intent=body)]),f,'那你想怎么放松？',[],threading.Event(),user_turn=True)[0],'',body)
        for decision in ('semantic_OFF_TOPIC','semantic_UNCERTAIN'):
            self.assertEqual(generate(Model([rejected,draft(intent=good)]),f,'那你想怎么放松？',[],threading.Event(),user_turn=True,check=lambda _:decision)[0],'')
        pending={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','thought':'想找抹布','next_step':'找抹布擦屏幕'}
        allowed='我想等找到抹布再擦。'
        self.assertEqual(generate(Model([draft(intent=allowed)]),pending,'那你准备怎么做？',[],threading.Event(),user_turn=True),(allowed,''))
        self.assertEqual(generate(Model([draft(intent='我想先用抹布擦屏幕。')]*4),pending,'那你准备怎么做？',[],threading.Event(),user_turn=True)[0],'')
    def test_wish_and_plan_are_not_completed_acts_but_adjacent_inventions_stay_out(self):
        done={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','thought':'有点想躺平放松一下','next_step':''}
        pending={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','thought':'想找抹布','next_step':'找抹布擦屏幕'}
        goods=((done,'接下来想做什么？','没什么特别想做的，就是随便坐会儿发呆吧。'),
               (done,'那你准备先怎么做？','暂时不想动，就坐着发呆吧。'),
               (done,'为什么想休息？','没什么特别原因，我就是想暂时闲着。'),
               (pending,'那你准备怎么做？','我想等找到抹布再擦。'),
               (pending,'那你准备怎么做？','我想先找抹布，找到了再擦。'),
               (pending,'抹布找到了吗？','我还不确定有没有找到抹布。'),
               (pending,'抹布找到了吗？','还不知道抹布找没找到，我还准备找。'),
               (pending,'抹布找到了吗？','还不确定，先确认一下再说。'))
        for facts,query,text in goods:
            self.assertEqual(expression_part_issue(text,'view',facts),'',text)
            self.assertEqual(generate(Model([draft(view=text)]),facts,query,[],threading.Event(),user_turn=True),(text,''),text)
        bads=((done,'没什么特别想做的，就窝在沙发上。'),
              (done,'我已经躺在床上了。'),
              (done,'暂时不想动，再把笔和纸张收好。'),
              (done,'因为昨天熬夜，手有点麻。'),
              (done,'我觉得眼皮沉。'),
              (pending,'我想先用抹布擦屏幕。'),
              (pending,'我想等找到抹布，抹布是蓝色的。'),
              (pending,'我已经找到抹布了。'),
              (pending,'我找过了，没找到抹布。'),
              (pending,'我已经找过一遍了，没找到。'),
              (pending,'我想先歇会儿，抹布已经找到了。'),
              (pending,'抹布没找到。'))
        for facts,text in bads:
            self.assertTrue(expression_part_issue(text,'view',facts),text)
            self.assertEqual(generate(Model([draft(view=text)]*4,verdicts=[True]*12),facts,'接着说说？',[],threading.Event(),user_turn=True)[0],'',text)
        from core.expression_quality import expression_issue
        done_facts={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','thought':'有点想躺平放松一下','next_step':''}
        screen={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','thought':'想找块抹布再擦','next_step':'找抹布擦屏幕'}
        self.assertEqual(expression_part_issue('先别急着擦，得先找块抹布。','intent',screen),'')
        self.assertEqual(expression_part_issue('先找块抹布擦掉屏幕上的灰。','intent',screen),'')
        self.assertTrue(expression_part_issue('想先试试拿块抹布再擦。','intent',screen))
        self.assertEqual(expression_part_issue('没关系的，那我们就先这样，不用勉强自己。','view',done_facts),'')
        self.assertTrue(expression_part_issue('先别急着买把沙发。','intent',screen))
        self.assertEqual(expression_part_issue('嗯，一起安静待一会儿吧。','view',done_facts),'')
        self.assertEqual(expression_part_issue('有你在身边，我就安心了。','view',done_facts),'')
        self.assertTrue(expression_part_issue('看着不安心，继续找抹布。','view',FACTS))
        self.assertTrue(expression_part_issue('有一把新椅子。','view',done_facts))
        self.assertEqual(expression_issue('因为我想先歇一会儿。',['我想先歇一会儿。']),'repeated_expression')
        self.assertEqual(expression_issue('我还是想先歇会儿，别的先不安排。',['我有点想躺平放松一下。']),'')
        self.assertEqual(generate(Model([draft(view='没什么特别想做的，就是随便坐会儿发呆吧。')]),done,'接下来呢？',[],threading.Event(),user_turn=True,check=lambda _:'semantic_REPEAT')[0],'')
    def test_finding_the_cloth_is_a_plan_and_redoing_the_desk_is_a_state_miss(self):
        from core.grounded_dialogue import clause_scope_issue
        from core.life_reply_context import completed_step_issue, unmet_tool_issue, search_outcome_issue
        screen={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','thought':'想找块抹布再擦','next_step':'找抹布擦屏幕'}
        # Preserved candidate. The first reject was clause_scope_issue on
        # "我得先找块抹布": 得 was removed only when the clause began with 得,
        # so the pending search never became 先找. Fact checks were silent.
        good='先别急着擦，我得先找块抹布。'
        self.assertEqual(unmet_tool_issue(good,screen),'')
        self.assertEqual(search_outcome_issue(good,screen),'')
        self.assertEqual(clause_scope_issue(good,'intent',screen),'')
        self.assertEqual(expression_part_issue(good,'intent',screen),'')
        self.assertEqual(generate(Model([draft(intent=good)]),screen,'那你准备先怎么做？',[],threading.Event(),user_turn=True),(good,''))
        for text,code in (
                ('我想先用抹布擦屏幕。','unmet_tool_prerequisite'),
                ('我已经找到抹布了。','unrecorded_search_outcome'),
                ('我找过了，没找到抹布。','unrecorded_search_outcome')):
            self.assertIn(code,(unmet_tool_issue(text,screen),search_outcome_issue(text,screen)),text)
            self.assertTrue(expression_part_issue(text,'intent',screen),text)
            self.assertEqual(generate(Model([draft(intent=text)]*4,verdicts=[True]*8),screen,'那你准备先怎么做？',[],threading.Event(),user_turn=True)[0],'',text)
        # Stored share, not a generation failure. completed_step_issue missed
        # 把桌面收拾 because that construction was not treated as scheduling.
        done={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','thought':'有点想躺平放松一下','next_step':''}
        cleanup='要是能再弄点时间，把桌面彻底收拾干净，心情会舒服很多。'
        self.assertEqual(completed_step_issue(cleanup,done),'repeated_completed_activity')
        self.assertEqual(expression_part_issue(cleanup,'view',done),'repeated_completed_activity')
        self.assertEqual(generate(Model([draft(done['progress'],cleanup)]*4,verdicts=[True]*8),done,'分享新进展',[],threading.Event(),share=True)[0],'')
        # Vague disagreement. Subject is the user, and the sentence postpones
        # instead of keeping or clarifying 小悠's own point. Keep it rejected.
        defer='那先这样，等你想动的时候再说。'
        self.assertTrue(expression_part_issue(defer,'view',done))
        self.assertEqual(generate(Model([draft(view=defer)]*4,verdicts=[True]*8),done,'我不一定同意。',[],threading.Event(),user_turn=True)[0],'')
        from core.expression_quality import request_only_replay
        agree='好呀，那我们就这样静静待着。'
        self.assertEqual(expression_part_issue(agree,'view',done),'')
        self.assertEqual(generate(Model([draft(view=agree)]),done,'那就先这样，我在这边陪你待一会儿。',[],threading.Event(),user_turn=True),(agree,''))
        quiet='那行，就安安静静待会儿吧。'
        self.assertEqual(expression_part_issue(quiet,'view',done),'')
        self.assertFalse(request_only_replay(quiet,'我更想安静待会儿。'))
        self.assertEqual(generate(Model([draft(view=quiet)]),done,'我更想安静待会儿。',[],threading.Event(),user_turn=True),(quiet,''))
        echo='随便聊两句，那咱们就随便聊聊吧。'
        self.assertTrue(request_only_replay(echo,'随便聊两句。'))
        self.assertTrue(request_only_replay('好，那咱们就随便聊聊。','随便聊两句。'))
        self.assertTrue(request_only_replay('好呀，那咱们就随便聊两句。想聊点啥？','随便聊两句。'))
        self.assertFalse(request_only_replay('笔和纸张已经归位了，我想先歇会儿。','随便聊两句。'))
        from core.dialogue_context import task_completion_issue
        self.assertEqual(task_completion_issue('好呀，那我们就随便聊聊。','随便聊两句。',done),'unaddressed_chat')
        self.assertEqual(task_completion_issue('好呀，那咱们就随便聊两句。想聊点啥？','随便聊两句。',done),'unaddressed_chat')
        self.assertEqual(task_completion_issue('笔和纸张已经归位了，我想先歇会儿。','随便聊两句。',done),'')
        self.assertEqual(task_completion_issue('随便聊两句，那我们就先歇会儿。','随便聊两句。',done),'unaddressed_chat')
        self.assertEqual(expression_part_issue('今天过得怎么样？','view',done),'')
        self.assertTrue(expression_part_issue('昨天过得怎么样？','view',done))
        self.assertEqual(task_completion_issue('今天过得怎么样？','随便聊两句。',done),'')
        self.assertEqual(task_completion_issue('那咱就随便聊聊，想聊点啥？','随便聊两句。',done),'unaddressed_chat')
        phone={'title':'擦屏幕','progress':'手机放在桌面上，屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}
        self.assertEqual(expression_part_issue('可以看看手机附近有没有抹布。','intent',phone),'')
        self.assertTrue(expression_part_issue('手机旁边那块抹布可以拿来用。','view',phone))
        self.assertTrue(expression_part_issue('手机就在旁边。','view',{'title':'擦屏幕','progress':'屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}))
        self.assertEqual(expression_part_issue('那等你说清楚不同点，再考虑要不要继续。','view',done),'')
        self.assertTrue(expression_part_issue('那等你说清楚不同点，沙发是蓝色的。','view',done))
        self.assertEqual(expression_part_issue('你心里到底想的是哪里的不同？','view',done),'')
        self.assertTrue(expression_part_issue('沙发里的灰还在。','view',done))
        self.assertTrue(expression_part_issue('那先不说，你心里到底想的是哪里的不同？还是只想躺平？','view',done))
        self.assertEqual(task_completion_issue('好，那我们就安静待一会儿。','我更想安静待会儿。',done),'')
        from core.dialogue_context import disagreement_subject_issue
        shifted='那也没关系，想安静就安静，想动就动，不用勉强自己。'
        self.assertEqual(disagreement_subject_issue(shifted,'我不一定同意。',done),'shifted_subject')
        self.assertEqual(disagreement_subject_issue('我还是想先歇会儿。','我不一定同意。',done),'')
        self.assertEqual(disagreement_subject_issue('你觉得哪一点不太合适？','我不一定同意。',done),'')
        quiet_facts={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','thought':'有点想躺平放松一下','purpose':'把散落的笔和纸归位','next_step':''}
        for saying in ('那就好好休息吧。','那就安静一会儿吧。','那就静静坐着吧。','安静会儿也没关系。','那就这样吧，安静会儿也没关系。'):
            self.assertEqual(expression_part_issue(saying,'view',quiet_facts),'',saying)
            self.assertEqual(generate(Model([draft(view=saying)]),quiet_facts,'我更想安静待会儿。',[],threading.Event(),user_turn=True,check=lambda _:'')[0],saying)
        self.assertTrue(expression_part_issue('那就静静坐在沙发上吧。','view',quiet_facts))
        self.assertTrue(expression_part_issue('我已经躺在床上了。','view',quiet_facts))
        self.assertEqual(expression_part_issue('不然后天起头会更轻松些。','view',quiet_facts),'unscoped_world_assertion')
        self.assertEqual(generate(Model([draft(quiet_facts['progress'],'不然后天起头会更轻松些。')]*4,verdicts=[True]*8),quiet_facts,'分享新进展',[],threading.Event(),share=True)[0],'')
        self.assertEqual(expression_part_issue('我还是更想先看看，不然可能白忙一趟。','view',quiet_facts),'')
        self.assertEqual(expression_part_issue('还没想好具体办法，先等会儿再决定。','intent',{'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}),'')
        self.assertTrue(expression_part_issue('还没想好，沙发是蓝色的。','intent',{'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}))
        self.assertEqual(generate(Model([draft(view=echo)]*4,verdicts=[True]*8),done,'随便聊两句。',[],threading.Event(),user_turn=True)[0],'')
        self.assertEqual(generate(Model([draft(view='好，那咱们就随便聊聊。')]*4,verdicts=[True]*8),done,'随便聊两句。',[],threading.Event(),user_turn=True)[0],'')
        screen_dust={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','thought':'想找块抹布再擦','next_step':'找抹布擦屏幕'}
        self.assertEqual(expression_part_issue('先看看屏幕，找找有没有抹布。','intent',screen_dust),'')
        self.assertEqual(expression_part_issue('找找有没有抹布。','intent',screen_dust),'')
        self.assertEqual(expression_part_issue('先看看有没有抹布。','intent',screen_dust),'')
        self.assertEqual(expression_part_issue('如果找到抹布，再拿来擦灰。','intent',screen_dust),'')
        self.assertEqual(expression_part_issue('还没找到。','view',screen_dust),'unrecorded_search_outcome')
        self.assertEqual(expression_part_issue('先看看能不能找到抹布，没找到就先别急着擦。','intent',screen_dust),'')
        self.assertEqual(expression_part_issue('还没找到抹布，先等下。','intent',screen_dust),'unrecorded_search_outcome')
        self.assertEqual(expression_part_issue('抹布还没找到。','view',screen_dust),'unrecorded_search_outcome')
        self.assertTrue(expression_part_issue('先擦屏幕上的灰，抹布还没找到，先试试看手边有没有。','view',screen_dust))
        noted={**screen_dust,'progress':'截至现在尚未找到抹布，屏幕灰还没擦掉'}
        self.assertEqual(expression_part_issue('还没找到。','view',noted),'')
        self.assertTrue(expression_part_issue('我刚才找了一遍，还是没找到。','view',noted))
        held={**screen_dust,'progress':'抹布已找到，屏幕灰还没擦掉'}
        self.assertEqual(expression_part_issue('已经找到了。','view',held),'')
        self.assertTrue(expression_part_issue('还没找到。','view',held))
        for obj in ('抹布','纸巾'):
            for state in (f'尚未找到{obj}',f'{obj}尚未找到'):
                with self.subTest(bound_object=obj,state=state):
                    packet={**screen_dust,'progress':state+'，屏幕灰还没擦掉'}
                    self.assertEqual(generate(Model([draft(view='还没找到。')]),packet,f'{obj}找到了吗？',[],threading.Event(),user_turn=True),('还没找到。',''))
                    named=f'{obj}尚未找到。'
                    self.assertEqual(generate(Model([draft(view=named)]),packet,f'{obj}找到了吗？',[],threading.Event(),user_turn=True),(named,''))
        with self.subTest(omitted='explicit question and two found objects'):
            packet={**held,'progress':'抹布已找到，纸巾已找到，屏幕灰还没擦掉'}
            self.assertEqual(generate(Model([draft(view='已经找到了。')]),packet,'抹布找到了吗？',[],threading.Event(),user_turn=True),('已经找到了。',''))
        self.assertEqual(expression_part_issue('先找块大的试试。','view',screen_dust),'')
        self.assertTrue(expression_part_issue('先找块大的，沙发是蓝色的。','view',screen_dust))
        self.assertTrue(expression_part_issue('我找过了，没找到抹布。','view',screen_dust))
        self.assertEqual(expression_part_issue('还没开始找，可能还没找到。','view',screen_dust),'unrecorded_search_outcome')
        self.assertEqual(expression_part_issue('没找到再等会儿。','intent',screen_dust),'')
        self.assertEqual(expression_part_issue('我觉得还是得再找块抹布。','view',screen_dust),'')
        self.assertTrue(expression_part_issue('我觉得还是得再找块抹布，不然这灰就擦不干净啦。','view',screen_dust))
        self.assertEqual(expression_part_issue('还没开始找抹布呢。','view',{**screen_dust,'progress':'还没开始找抹布，屏幕灰还没擦掉'}),'')
        self.assertEqual(expression_part_issue('还没找到。','view',{**screen_dust,'progress':'找过抹布，还没找到'}),'')
        self.assertTrue(expression_part_issue('没找到就说抹布就在桌边。','view',screen_dust))
        self.assertEqual(expression_part_issue('不然后天会更累。','view',done),'ungrounded_expression')
        self.assertEqual(detail_issue('不然后天会更累。',done),'ungrounded_expression')
        self.assertEqual(expression_part_issue('要是不找块抹布，这灰可能越擦越深。','view',screen_dust),'ungrounded_expression')
        self.assertEqual(expression_part_issue('笔和纸张已经归位了。','view',done),'')
        self.assertTrue(expression_part_issue('笔和纸张已经归位了，我躺在床上了。','view',done))
        self.assertEqual(expression_part_issue('那你有什么想法？','view',done),'')
        self.assertTrue(expression_part_issue('那你有什么想法，椅子是蓝色的。','view',done))
        self.assertEqual(expression_part_issue('我想后天再找抹布。','intent',screen_dust),'')
        self.assertEqual(detail_issue('后天再找抹布。',screen_dust),'')
        dated={**done,'purpose':'方便后天收尾'}
        self.assertTrue(expression_part_issue('不然后天屏幕很干净。','view',dated))
        self.assertEqual(detail_issue('不然后天屏幕很干净。',dated),'ungrounded_expression')
        self.assertEqual(detail_issue('后天屏幕很干净。',dated),'ungrounded_expression')
        self.assertEqual(detail_issue('后天会更累。',dated),'ungrounded_expression')
        self.assertEqual(detail_issue('昨天整理过桌面。',{'progress':'昨天读了《记录的书》'}),'ungrounded_expression')
        from core.expression_quality import expression_issue as quality_issue
        self.assertEqual(quality_issue('屏幕灰还没擦掉。要是一块抹布再擦。',[]),'malformed_expression')
        self.assertNotEqual(quality_issue('那行，就安安静静待会儿吧。',[]),'malformed_expression')
        self.assertEqual(expression_part_issue('我就是想安静待一会儿，没有更多理由。','view',done),'')
        self.assertEqual(expression_part_issue('你具体不同意哪一点？','view',done),'')
        self.assertTrue(expression_part_issue('抹布就在桌边。','view',screen_dust))
        self.assertTrue(expression_part_issue('找找有没有抹布，抹布就在桌边。','view',screen_dust))
        self.assertTrue(expression_part_issue('找找有没有抹布，我已经找到了。','intent',screen_dust))
        found='好呀，我已经找到抹布了。'
        screen={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','next_step':'找抹布擦屏幕'}
        self.assertTrue(expression_part_issue(found,'view',screen))
        self.assertEqual(generate(Model([draft(view=found)]*4,verdicts=[True]*8),screen,'抹布找到了吗？',[],threading.Event(),user_turn=True)[0],'')
        held={**screen_dust,'progress':'已找到抹布，屏幕灰还没擦掉'}
        told='我已经找到抹布了。'
        self.assertEqual(search_outcome_issue(told,held),'')
        self.assertEqual(clause_scope_issue(told,'view',held),'')
        self.assertEqual(expression_part_issue(told,'view',held),'')
        checker=Model([draft(view=told)])
        checker.verdicts=[False]
        self.assertEqual(generate(checker,held,'抹布找到了吗？',[],threading.Event(),user_turn=True),(told,''))
        self.assertFalse(any('独立生活事实核对器' in call[0][0]['content'] for call in checker.calls))
        placed='笔和纸张已经归位了。'
        cited=Model([draft(view=placed)])
        cited.verdicts=[False]
        self.assertEqual(generate(cited,done,'笔和纸张归位了吗？',[],threading.Event(),user_turn=True),(placed,''))
        self.assertFalse(any('独立生活事实核对器' in call[0][0]['content'] for call in cited.calls))
        self.assertEqual(generate(Model([draft(view='好呀，那咱们就随便聊两句。想聊点啥？')]*4,verdicts=[True]*8),done,'随便聊两句。',[],threading.Event(),user_turn=True)[0],'')
        self.assertEqual(generate(Model([draft(view='好呀，那我们就随便聊聊。')]*4,verdicts=[True]*8),done,'随便聊两句。',[],threading.Event(),user_turn=True)[0],'')
        self.assertEqual(generate(Model([draft(view='随便聊两句，那我们就先歇会儿。')]*4,verdicts=[True]*8),done,'随便聊两句。',[],threading.Event(),user_turn=True,check=lambda _:'')[0],'')
        self.assertEqual(generate(Model([draft(view='好，那就安安静静地待一会儿吧。')]),done,'我更想安静待会儿。',[],threading.Event(),user_turn=True,check=lambda _:'')[0],'好，那就安安静静地待一会儿吧。')
        self.assertEqual(generate(Model([draft(view=shifted)]*4,verdicts=[True]*8),done,'我不一定同意。',[],threading.Event(),user_turn=True,check=lambda _:'')[0],'')
        own='我还是想先歇会儿。'
        self.assertEqual(generate(Model([draft(view=own)]),done,'我不一定同意。',[],threading.Event(),user_turn=True,check=lambda _:'semantic_UNCERTAIN')[0],'')
        self.assertEqual(generate(Model([draft(view=own)]),done,'我不一定同意。',[],threading.Event(),user_turn=True,check=lambda _:'')[0],own)
        taken='笔和纸张已经归位了，我想先歇会儿。'
        self.assertEqual(generate(Model([draft(view=taken)]),done,'随便聊两句。',[],threading.Event(),user_turn=True,check=lambda _:'semantic_UNCERTAIN')[0],'')
        self.assertEqual(expression_part_issue('要是不用它们，桌面就空荡荡的，好像什么也没发生一样。','view',done),'unscoped_world_assertion')
        self.assertEqual(expression_part_issue('要是不用管这些，可能就能多睡会儿。','view',done),'unscoped_world_assertion')
        self.assertEqual(generate(Model([draft(done['progress'],'要是不用它们，桌面就空荡荡的，好像什么也没发生一样。')]*4,verdicts=[True]*8),done,'分享新进展',[],threading.Event(),share=True)[0],'')
        self.assertEqual(generate(Model([draft(view='行，那咱就安安静静地待会儿，别想太多。')],verdicts=[True]*8),done,'我更想安静待会儿。',[],threading.Event(),user_turn=True,check=lambda _:'semantic_UNCERTAIN')[0],'')
        self.assertEqual(generate(Model([draft(done['progress'],'不然后天更累。')]*4,verdicts=[True]*8),done,'分享新进展',[],threading.Event(),share=True)[0],'')
        self.assertEqual(generate(Model([draft(screen_dust['progress'],'要是不找块抹布，这灰可能越擦越深。')]*4,verdicts=[True]*8),screen_dust,'分享新进展',[],threading.Event(),share=True)[0],'')
        self.assertTrue(expression_part_issue('我已经找到抹布了，抹布是蓝色的。','view',held))
        self.assertTrue(expression_part_issue('我昨天已经找到抹布了。','view',held))
    def test_completed_rest_topic_is_not_forced_into_a_cleanup_procedure(self):
        f={'title':'整理桌面','status':'completed','progress':'散落的笔和纸张已归位',
           'thought':'有点想躺平放松一下','next_step':''}
        good='我想先歇会儿。'
        m=Model([draft(intent=good)])
        self.assertEqual(generate(m,f,'那你准备先怎么做？',[],threading.Event(),user_turn=True),(good,''))
        writer=m.calls[0][0][0]['content']
        from core.life_reply_context import reply_task
        self.assertIn(reply_task(f,'那你准备先怎么做？')['guidance'],writer)
        self.assertNotIn('具体操作顺序或试法',writer)
        for bad in ('我想靠在椅背上休息。','我想先把笔和纸张找回来，再休息。'):
            self.assertEqual(generate(Model([draft(intent=bad)]*4),f,'那你准备先怎么做？',[],threading.Event(),user_turn=True)[0],'')
        self.assertEqual(generate(Model([draft(intent=good)],verdicts=[False]),f,'那你准备先怎么做？',[],threading.Event(),user_turn=True)[0],'')
        self.assertEqual(expression_part_issue('没想好，就是觉得现在最舒服的状态就是躺平发呆。','intent',f),'')
        for bad in ('没想好，桌边放着一把椅子。','我觉得现在最舒服的是靠在椅背上休息。','我想歇会儿，抽屉里面有一本书。'):
            self.assertTrue(expression_part_issue(bad,'intent',f),bad)
        from core.grounded_wording import wording_schema
        import re
        pattern=wording_schema(f,f['progress'],next_question=True,choice_question=False,reason_question=False,history=[],anchor='')['话']['pattern']
        self.assertTrue(re.fullmatch(pattern,'我想先休息一会儿，不想动脑子。'))
        for bad in ('先把手里的东西收好。','我想先喝杯热茶。','我准备先收拾桌面。'):
            self.assertIsNone(re.fullmatch(pattern,bad))
        for good in ('我仍想先发呆一会儿，想听听你的看法。','我还是想先休息，想听听你在意哪一点？'):
            self.assertEqual(expression_part_issue(good,'view',f),'')
        self.assertTrue(expression_part_issue('我仍想先休息，椅子就在桌边。','view',f))
    def test_last_share_attempt_is_model_selected_record_and_still_checked(self):
        bad=draft(FACTS['progress'],'我以前买过新杯子。')
        m=Model([bad,bad,bad,draft(FACTS['progress'])]);seen=[]
        result=generate(m,FACTS,'分享新进展',[],threading.Event(),share=True,check=lambda text:seen.append(text) or '')
        self.assertEqual(result,(FACTS['progress']+'。',''))
        self.assertEqual(seen,[FACTS['progress']+'。'])
        self.assertEqual(m.calls[-1][1]['response_format']['properties']['现在看法']['enum'],[''])
        m=Model([bad,bad,bad,draft(FACTS['progress'])])
        self.assertEqual(generate(m,FACTS,'分享新进展',[],threading.Event(),share=True,check=lambda text:'denied')[0],'')
    def test_literal_record_fragment_never_exempts_the_free_reply(self):
        f={**FACTS,'progress':'翻开了第一页，旁边还有一支被压扁的笔','next_step':'试试笔还能不能写'}
        quote='旁边还有一支被压扁的笔';view='我想看看笔还能不能写。'
        class Citing(Model):
            def chat(self,messages,**kw):
                raw=super().chat(messages,**kw)
                if '话' in (kw.get('response_format') or {}).get('properties',{}):
                    data=json.loads(raw);data['引用进展']=self.quote
                    return json.dumps(data,ensure_ascii=False)
                return raw
        def model(citation):
            m=Citing([draft(view='我以前买过一支笔。'),draft(view=view)]);m.quote=citation;return m
        seen=[]
        answer,issue=generate(model(quote),f,'接着说说？',[],threading.Event(),user_turn=True,
                             check=lambda text:seen.append(text) or '')
        self.assertEqual((answer,issue),(quote+'。'+view,''))
        self.assertEqual(seen,[quote+'。'+view,view])
        self.assertEqual(generate(model(quote),f,'接着说说？',[],threading.Event(),user_turn=True,
            check=lambda text:'semantic_OFF_TOPIC' if text==view else '')[0],'')
        for citation in ('旁边还有一支红笔',f['next_step'],f['progress']):
            self.assertEqual(generate(model(citation),f,'接着说说？',[],threading.Event(),user_turn=True)[0],'')
    def test_real_bad_next_steps_stay_rejected_with_an_always_positive_model(self):
        f={**FACTS,'progress':'已把旧文件归入文件夹，新文件已放入对应位置，纸巾已归位','next_step':'检查新文件内容'}
        for body in ('我想先把新文件塞进对应文件夹。',
                     '我想先扫一眼新文件，再把它扔进对应文件夹。',
                     '我想把手伸进纸巾盒抽纸巾。',
                     '先把新换的三本标清楚，再检查旧书年份。',
                     '先按住 Ctrl 打开新文件。'):
            model=Model([draft(intent=body)]*4)
            answer,issue=generate(model,f,'那你准备先怎么做？',[],threading.Event(),user_turn=True)
            self.assertEqual(answer,'',body);self.assertTrue(issue)
    def test_multiple_comma_clauses_are_all_reviewed_not_implicitly_trusted(self):
        text='我想先检查文件，我不想误删，我想先留着，我不想急着归类，我想再核对一下。'
        good=Model(verdicts=[True]*6)
        self.assertTrue(review(good,text,FACTS,threading.Event(),proposal=True))
        self.assertEqual(len(good.calls),6)
        bad=Model(verdicts=[True]*5+[False])
        self.assertFalse(review(bad,text,FACTS,threading.Event(),proposal=True))
    def run_model(self,model,query='接着说说？',**kw):
        return generate(model,FACTS,query,[],threading.Event(),**kw)
    def test_fact_packet_and_malformed_packet(self):
        self.assertEqual(read_facts(START+json.dumps(FACTS)+END),FACTS)
        for s in (START+'broken'+END,START+'[]'+END,'no packet'):
            self.assertIsNone(read_facts(s))
    def test_only_selected_event_and_newer_same_activity_results(self):
        world={'activities':[{'id':1,'title':'整理'}],'events':[
            {'id':3,'activity_id':1,'progress':'最新'},{'id':1,'activity_id':1,'progress':'旧'},
            {'id':4,'activity_id':2,'progress':'别的活动'},{'id':2,'activity_id':1,'progress':'当前'}]}
        self.assertEqual(source_facts(world,2,recent=True)['recent_results'],['最新'])
        self.assertNotIn('recent_results',source_facts(world,2))
        self.assertIsNone(source_facts(world,99))
    def test_share_selects_exact_record_not_free_rewrite(self):
        m=Model([draft(FACTS['progress'])])
        self.assertEqual(self.run_model(m,share=True),(FACTS['progress']+'。',''))
        self.assertEqual(len(m.calls),1)
        self.assertEqual(m.calls[0][1]['response_format']['properties']['引用进展']['enum'],[FACTS['progress']])
    def test_new_fact_rewrite_cannot_pass_even_with_positive_oracle(self):
        for text in ('把旧笔记本取下来了。','顺手把没用的笔藏好了。',FACTS['next_step']):
            m=Model([draft(text),draft(text)])
            self.assertEqual(self.run_model(m,share=True),('','ungrounded_expression'))
            self.assertEqual(len(m.calls),4)
    def test_free_opinion_cannot_smuggle_past_facts(self):
        for text in ('我觉得杯子已经放回架子了。','我更喜欢书架上放着新杯子。','我觉得书架上有新杯子。'):
            self.assertEqual(self.run_model(Model([draft(view=text)]*2)),('','ungrounded_expression'))
    def test_explicit_future_cannot_smuggle_past_purchase_or_childhood(self):
        for text in ('我想用刚买的花装饰书架。','我想再读小时候的书。','我想整理那本旧笔记本。'):
            self.assertEqual(self.run_model(Model([draft(intent=text)]*2),'下一步想尝试什么？'),('','ungrounded_expression'))
    def test_casual_followup_cannot_requote_result(self):
        self.assertEqual(self.run_model(Model([draft(FACTS['progress'],VIEW)]*2)),('','ungrounded_expression'))
    def test_dynamic_current_opinion_is_reviewed(self):
        m=Model([draft(view=VIEW)])
        self.assertEqual(self.run_model(m,user_turn=True),(VIEW,''))
        self.assertGreater(len(m.calls),1)
    def test_dynamic_unexecuted_intent_is_reviewed(self):
        m=Model([draft(intent=INTENT)])
        self.assertEqual(self.run_model(m,'那你接下来最想尝试什么？',user_turn=True),(INTENT,''))
        self.assertIn('尚未执行的打算',m.calls[0][0][0]['content'])
        self.assertIn(FACTS['next_step'],m.calls[0][0][0]['content'])
    def test_forged_reference_is_rejected_even_with_a_valid_sounding_body(self):
        class Forged(Model):
            def chat(self,messages,**kw):
                raw=super().chat(messages,**kw)
                if '参考状态' in (kw.get('response_format') or {}).get('properties',{}):
                    data=json.loads(raw);data['参考状态']='多了一个从未记录的杯子'
                    return json.dumps(data,ensure_ascii=False)
                return raw
        m=Forged([draft(view='我以前买过新杯子。'),draft(view=VIEW)])
        answer,issue=self.run_model(m,user_turn=True)
        self.assertEqual(answer,'');self.assertEqual(issue,'invalid_output')
        self.assertFalse(any('独立生活事实核对器' in call[0][0]['content'] for call in m.calls))
    def test_chat_choice_is_not_displaced_by_background_life_plan(self):
        m=Model([draft(intent='我想把书按作者排一遍。')])
        f={**FACTS,'progress':'三本旧书归位','next_step':'清空桌面杂物'}
        generate(m,f,'那你准备先怎么做？',[],threading.Event(),user_turn=True,dialogue_anchor='我更喜欢按作者排。')
        prompt=m.calls[0][0][0]['content']
        self.assertIn('作者',prompt)
        self.assertNotIn('清空桌面杂物',prompt)
    def test_native_reference_selection_never_overrides_negative_fact_review(self):
        m=Model([draft(view='我更喜欢按用途放文件夹。')],[False])
        self.assertEqual(self.run_model(m,user_turn=True),('','ungrounded_expression'))
        self.assertTrue(any('参考状态' in (kw.get('response_format') or {}).get('properties',{}) for _,kw in m.calls))
    def test_negative_review_not_overridden(self):
        self.assertEqual(self.run_model(Model([draft(view=VIEW)]*2,[False,False])),('','ungrounded_expression'))
    def test_uncertain_or_wrong_review_shape_fails_closed(self):
        for verdict in (None,{'是否支持':True,'extra':'x'},{'是否支持':'true'}):
            self.assertEqual(self.run_model(Model([draft(view=VIEW)]*2,[verdict,verdict]))[0],'')
    def test_unrelated_old_body_not_experience_evidence(self):
        m=Model([draft(view=VIEW)]);old='小时候在图书馆买花。'
        generate(m,FACTS,'继续', [old],threading.Event())
        self.assertNotIn(old,m.calls[0][0][0]['content'])
    def test_anchor_locates_question_not_experience(self):
        m=Model([draft(view=VIEW)]);anchor='我宁愿按颜色放。'
        generate(m,FACTS,'为什么？',[],threading.Event(),user_turn=True,dialogue_anchor=anchor)
        self.assertIn({'role':'assistant','content':anchor},m.calls[0][0])
        packet=json.loads(m.calls[1][0][-1]['content'])
        self.assertEqual(packet['previous_utterance_not_experience_evidence'],anchor)
        self.assertNotIn(anchor,str(packet['records']))
    def test_native_prefix_avoids_reusing_last_opening(self):
        m=Model([draft(view=VIEW)])
        generate(m,FACTS,'为什么？',[],threading.Event(),dialogue_anchor='我觉得这样好。')
        pattern=m.calls[0][1]['response_format']['properties']['现在看法']['pattern']
        self.assertNotIn('我觉得',pattern)
        self.assertIn('[^了过昨刚已曾有]',pattern)
    def test_fact_clause_review_bound_only_to_progress(self):
        m=Model();self.assertTrue(review(m,'文件夹归位',FACTS,threading.Event(),_atomic=True))
        self.assertEqual(json.loads(m.calls[0][0][-1]['content'])['records'],{'progress':FACTS['progress']})
    def test_stale_history_not_in_review_evidence(self):
        m=Model([draft(view=VIEW)])
        generate(m,{**FACTS,'recent_results':['以前没归位']},'继续',[],threading.Event())
        self.assertNotIn('recent_results',json.loads(m.calls[1][0][-1]['content'])['records'])
    def test_later_question_can_use_newer_saved_result(self):
        text='纸张已收好';m=Model([draft(text)])
        self.assertEqual(generate(m,{**FACTS,'recent_results':[text]},'后来怎么样？',[],threading.Event()),(text+'。',''))
    def test_large_records_only_offer_exact_independent_spans(self):
        a='文件夹归位'*15;b='纸张已收好'
        self.assertEqual(record_options({'progress':a+'。'+b}),[b])
    def test_current_affect_not_character_whitelisted(self):
        text='我更在意心里踏实，不想让桌面堆满。'
        self.assertEqual(self.run_model(Model([draft(view=text)])),(text,''))
    def test_source_specific_details_not_fabricated(self):
        for text in ('小时候最爱那本书。','昨天整理过桌面。','把《未知的书》放好。','翻到第三页。'):
            self.assertEqual(detail_issue(text,FACTS),'ungrounded_expression')
        self.assertEqual(detail_issue('昨天读了《记录的书》。',{'progress':'昨天读了《记录的书》'}),'')
    def test_new_sound_is_not_ordinary_paraphrase(self):
        self.assertEqual(factual_vocabulary_issue('文件夹咕嘟咕嘟冒着热气。',FACTS),'ungrounded_expression')
    def test_no_records_no_fallback_story(self):
        m=Model();self.assertEqual(generate(m,None,'继续',[],threading.Event()),('','ungrounded_expression'))
        self.assertEqual(m.calls,[])
    def test_empty_share_no_fallback_story(self):
        self.assertEqual(self.run_model(Model([draft()]*2),share=True)[0],'')
    def test_unknown_fields_rejected(self):
        self.assertEqual(self.run_model(Model([{**draft(view=VIEW),'new_fact':'藏笔'}]*2))[1],'invalid_output')
    def test_cancellation_before_writer(self):
        m=Model();e=threading.Event();e.set()
        self.assertEqual(generate(m,FACTS,'继续',[],e),('','cancelled'));self.assertEqual(m.calls,[])
    def test_cancellation_after_writer(self):
        m=Model([draft(view=VIEW)]);e=threading.Event();original=m.chat
        def chat(*a,**kw):
            result=original(*a,**kw);e.set();return result
        m.chat=chat
        self.assertEqual(generate(m,FACTS,'继续',[],e),('','cancelled'));self.assertEqual(len(m.calls),1)
    def test_cancellation_after_review(self):
        m=Model([draft(view=VIEW)]);e=threading.Event();original=m.chat
        def chat(*a,**kw):
            result=original(*a,**kw)
            if len(m.calls)==2:e.set()
            return result
        m.chat=chat
        self.assertEqual(generate(m,FACTS,'继续',[],e),('','cancelled'));self.assertEqual(len(m.calls),2)
    def test_retry_fresh_not_rejected_story_or_check_leak(self):
        bad='我觉得上次没通过检查，所以重新生成。';m=Model([draft(view=bad),draft(view=VIEW)])
        self.assertEqual(self.run_model(m),(VIEW,''))
        self.assertNotIn(bad,m.calls[1][0][0]['content'])
    def test_proactive_has_no_fabricated_user_turn(self):
        m=Model([draft(FACTS['progress'])]);self.run_model(m,share=True)
        self.assertEqual([v['role'] for v in m.calls[0][0]],['system'])
    def test_real_user_role_and_full_boundary_retained(self):
        m=Model([draft(view=VIEW)]);q='你更喜欢怎么放？';boundary='禁止蛋糕，同义改写也不行。'
        self.run_model(m,q,user_turn=True,boundary_prompt=boundary)
        self.assertEqual(m.calls[0][0][-1],{'role':'user','content':q})
        self.assertIn(boundary,m.calls[0][0][0]['content'])
    def test_repetition_guards_retained(self):
        self.assertEqual(opening_issue('刚把书桌整理完，标签贴好。',['刚把书桌整理好，笔放回去。']),'repeated_expression')
        self.assertEqual(self_echo_issue('决定先拿这一盒试试手感。因为我打算先拿这一盒试试手感。'),'repeated_expression')
        m=Model([draft(view=VIEW)]*2)
        self.assertEqual(generate(m,FACTS,'继续',[VIEW],threading.Event())[1],'repeated_expression')
    def test_profile_does_not_change_other_models(self):
        self.assertTrue(supported_model(Model()))
        self.assertFalse(supported_model(SimpleNamespace(config=SimpleNamespace(provider='ollama',model='other'))))
    def test_question_follows_thread(self):
        from core.dialogue_context import frame_for
        h=[{'role':'assistant','content':VIEW},{'role':'user','content':'你自己更想按什么顺序放？'}]
        self.assertTrue(frame_for(h).follows)
        h[-1]['content']='换个话题，帮我写Python。';self.assertFalse(frame_for(h).follows)
    def test_ai_bad_packet_cannot_fall_back_to_unchecked_chat(self):
        import ai
        m=Model()
        with ai.text_provider_scope(m):
            with self.assertRaises(ai.ReplyQualityError):
                ai._text_reply_scoped([{'role':'system','content':START+'broken'+END},{'role':'user','content':'你在做什么？'}])
        self.assertEqual(m.calls,[])
    def test_related_saved_preferences_only(self):
        w={'activities':[{'id':1,'title':'整理文件夹'}],'events':[{'id':1,'activity_id':1,'progress':FACTS['progress']}],
           'interests':[{'label':'文件夹摆放','preference':.7,'reason':'中层更好拿'},{'label':'蛋糕','preference':.8,'reason':'甜'}]}
        self.assertEqual(source_facts(w,1)['preferences'],['文件夹摆放：比较喜欢；中层更好拿'])
    def test_internal_role_explanation_never_reaches_chat(self):
        for text in ('我觉得分量重，因为角色设定里就强调公平，这样才合理。','我觉得按人设应当整理书架。'):
            self.assertEqual(expression_part_issue(text,'view',FACTS),'internal_process_expression')
    def test_unrecorded_scene_is_not_an_opinion_or_future_premise(self):
        for kind,text in (('view','因为深色封面能挡光，灰尘不会乱飞。'),
                          ('intent','我想让阳光照进抽屉。')):
            self.assertEqual(expression_part_issue(text,kind,FACTS),'ungrounded_expression')
    def test_natural_reason_can_use_real_conversation_role(self):
        m=Model([draft(view='比起整齐，我更想让文件夹容易拿取。')])
        generate(m,FACTS,'为什么？',[],threading.Event(),user_turn=True,dialogue_anchor='我更喜欢放中层。')
        self.assertEqual(m.calls[0][0][-2],{'role':'assistant','content':'我更喜欢放中层。'})
    def test_stock_benefit_paraphrases_rejected_but_concrete_mechanisms_retained(self):
        from core.expression_quality import expression_issue
        old='我更喜欢按封面颜色从深到浅排，这样找书更顺手。'
        self.assertEqual(expression_issue('我觉得按颜色排更顺手，找书时能更快找到想要的。',[old]),'repeated_expression')
        self.assertEqual(expression_issue('要是只按大小排，找书还得挨本看名字。',[old]),'')
        self.assertEqual(expression_issue('要是因为空间清爽，所以整理。',[]),'malformed_expression')
    def test_half_sentence_and_placeholder_are_not_valid_chat(self):
        from core.expression_quality import expression_issue
        for text in ('我更喜欢这样，而且能。','我想用具体做法整理书架。'):
            self.assertEqual(expression_issue(text,[]),'malformed_expression')
    def test_opinion_cannot_invent_definite_unrecorded_scene(self):
        text='比起摸键盘，我更喜欢在桌角那堆没用的笔里翻找一支没写完的草稿。'
        self.assertEqual(expression_part_issue(text,'view',FACTS),'ungrounded_expression')
    def test_rejected_addition_is_not_committed_and_a_grounded_reply_is(self):
        import memory
        from datetime import datetime, timedelta, timezone
        from core.proactive_delivery import DeliveryService
        from proactive_timeline import ProactiveTimelineService
        done={'title':'整理桌面','status':'completed','progress':'笔和纸张已归位','thought':'有点想躺平放松一下','next_step':''}
        screen={'title':'擦屏幕','status':'active','progress':'屏幕灰还没擦掉','thought':'想找块抹布再擦','next_step':'找抹布擦屏幕'}
        bad=generate(Model([draft(done['progress'],'不然后天更累。')]*4,verdicts=[True]*8),done,'分享新进展',[],threading.Event(),share=True)[0]
        self.assertEqual(bad,'')
        accepted,issue=generate(Model([draft(done['progress'],'')]),done,'分享新进展',[],threading.Event(),share=True)
        self.assertEqual(issue,'')
        self.assertEqual(accepted,'笔和纸张已归位。')
        plan='先别急着擦，我得先找块抹布。'
        planned=generate(Model([draft(intent=plan)]),screen,'那你准备先怎么做？',[],threading.Event(),user_turn=True)
        self.assertEqual(planned,(plan,''))
        missed=generate(Model([draft(view='我找过了，没找到抹布。')]*4,verdicts=[True]*8),screen,'抹布找到了吗？',[],threading.Event(),user_turn=True)[0]
        self.assertEqual(missed,'')
        unknown=generate(Model([draft(view='还没找到。')]*4,verdicts=[True]*8),screen,'抹布找到了吗？',[],threading.Event(),user_turn=True)
        self.assertEqual(unknown[0],'')
        honest='还不确定，先确认一下再说。'
        self.assertEqual(generate(Model([draft(view=honest)]),screen,'抹布找到了吗？',[],threading.Event(),user_turn=True),(honest,''))
        asked='你手边有没有抹布？'
        self.assertEqual(generate(Model([draft(view=asked)]),screen,'需要我帮你找什么吗？',[],threading.Event(),user_turn=True,check=lambda _:'')[0],asked)
        self.assertEqual(generate(Model([draft(view='你手边有块蓝色抹布，就拿那块吧。')]*4,verdicts=[True]*8),screen,'需要我帮你找什么吗？',[],threading.Event(),user_turn=True)[0],'')
        later='先找块抹布，找到以后再擦屏幕。'
        self.assertEqual(generate(Model([draft(intent=later)]),screen,'准备怎么做？',[],threading.Event(),user_turn=True),(later,''))
        self.assertEqual(generate(Model([draft(intent='我现在拿手里的抹布擦屏幕。')]*4,verdicts=[True]*8),screen,'准备怎么做？',[],threading.Event(),user_turn=True)[0],'')
        self.assertEqual(generate(Model([draft(view='那就好好休息吧。')]),done,'我更想安静待会儿。',[],threading.Event(),user_turn=True,check=lambda _:'')[0],'那就好好休息吧。')
        self.assertEqual(generate(Model([draft(view='我已经躺在床上了。')]*4,verdicts=[True]*8),done,'我更想安静待会儿。',[],threading.Event(),user_turn=True,check=lambda _:'')[0],'')
        rest_only=generate(Model([draft(view='随便聊两句，那我们就先歇会儿。')]*4,verdicts=[True]*8),done,'随便聊两句。',[],threading.Event(),user_turn=True,check=lambda _:'')[0]
        comfort=generate(Model([draft(view='那也没关系，想安静就安静，想动就动，不用勉强自己。')]*4,verdicts=[True]*8),done,'我不一定同意。',[],threading.Event(),user_turn=True,check=lambda _:'')[0]
        self.assertEqual(rest_only,'')
        self.assertEqual(comfort,'')
        company=generate(Model([draft(view='好，那就安安静静地待一会儿吧。')]),done,'我更想安静待会儿。',[],threading.Event(),user_turn=True,check=lambda _:'')
        held_own=generate(Model([draft(view='我还是想先歇会儿。')]),done,'我不一定同意。',[],threading.Event(),user_turn=True,check=lambda _:'semantic_UNCERTAIN')
        self.assertEqual(company[0],'好，那就安安静静地待一会儿吧。')
        self.assertEqual(held_own[0],'')
        pause=generate(Model([draft(intent='还没想好具体办法，先等会儿再决定。')]),screen,'那你准备先怎么做？',[],threading.Event(),user_turn=True,check=lambda _:'')
        self.assertEqual(pause[0],'还没想好具体办法，先等会儿再决定。')
        wall=datetime(2026,10,25,8,tzinfo=timezone.utc)
        service=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:wall,monotonic=lambda:0)
        try:
            service.set_enabled(True)
            cid=memory.create_conversation()
            timeline=ProactiveTimelineService(type('Clock',(),{'now':lambda self: wall})())
            aid=timeline.create('test','share',wall,wall+timedelta(hours=2),target_conversation_id=cid)
            mid=service.commit(service.ticket(aid,cid),accepted,final_review=lambda:True)
            with memory.database_connection() as conn:
                rows=[dict(r) for r in conn.execute('SELECT id,role,content FROM messages WHERE conversation_id=? AND id>=? ORDER BY id',(cid,mid))]
                sent=dict(conn.execute('SELECT message_id,conversation_id FROM proactive_sent WHERE message_id=?',(mid,)).fetchone())
            self.assertEqual(sent['message_id'],mid)
            self.assertEqual(sent['conversation_id'],cid)
            self.assertEqual([row['content'] for row in rows],[accepted])
            stored=''.join(row['content'] for row in rows)
            self.assertNotIn('不然后天更累',stored)
            self.assertNotIn('找过了',stored)
            import ai
            from core.virtual_world import VirtualWorld
            from core.life_continuity import initialize
            VirtualWorld(memory.database_connection)
            with memory.database_connection() as conn:
                initialize(conn)
            evidence=[]
            class Gate(Model):
                def __init__(self,body,*,intent=False,semantic='ALLOW'):
                    super().__init__([draft(intent=body) if intent else draft(view=body)],verdicts=[True]*8)
                    self.semantic=semantic
                    self.audit=[]
                def chat(self,messages,**kw):
                    system=messages[0]['content'] if messages else ''
                    if '独立接话质量验证器' in system or '你做接话文本分类' in system:
                        try:
                            payload=json.loads(messages[-1]['content'])
                        except (TypeError,ValueError):
                            payload={}
                        cand=str(payload.get('小悠候选原文') or payload.get('candidate') or '')
                        evidence=cand.split('，')[0].strip('。') or cand[:20]
                        result=json.dumps({'evidence':evidence,'decision':self.semantic},ensure_ascii=False)
                        self.audit.append({'kind':'semantic','messages':messages,'raw':result})
                        return result
                    result=super().chat(messages,**kw)
                    kind='fact_review' if '独立生活事实核对器' in system else 'writer'
                    self.audit.append({'kind':kind,'messages':messages,'raw':result})
                    return result
            def plant(title,progress,thought,next_step,status='active',cid=None):
                talk=cid or memory.create_conversation()
                with memory.database_connection() as conn:
                    aid=conn.execute('''INSERT INTO virtual_activity(origin_cid,source,source_digest,title,topic,place,purpose,status,stage,created,updated,due)
                        VALUES(?,NULL,?,?,?,?,?,?,1,1,1,1)''',(talk,'',title,title,'书桌',progress,status)).lastrowid
                    eid=conn.execute('''INSERT INTO virtual_event(activity_id,origin_cid,source,source_digest,kind,progress,thought,question,created,wants_share,shared_send_key)
                        VALUES(?,?,NULL,'',?,?,?,'',1,0,NULL)''',(aid,talk,'complete' if status=='completed' else 'start',progress,thought)).lastrowid
                    conn.execute('''INSERT INTO virtual_activity_step(event_id,step_taken,outcome,next_step,done_when,next_due)
                        VALUES(?,?,?,?,?,0)''',(eid,'看了看','progressed',next_step,'做完'))
                return talk
            def ask(talk,query,body,*,intent=False,semantic='ALLOW'):
                from core.life_reply_context import search_target,object_missing,object_found
                import core.life_reply_context as life_checks
                import core.grounded_dialogue as grounding
                from contextlib import ExitStack
                from unittest.mock import patch
                sql='SELECT id,role,content FROM messages WHERE conversation_id=? AND id>? ORDER BY id'
                with memory.database_connection() as conn:
                    before=conn.execute('SELECT COALESCE(MAX(id),0) FROM messages WHERE conversation_id=?',(talk,)).fetchone()[0]
                    source=[dict(row) for row in conn.execute('SELECT e.id,e.progress,e.thought,s.step_taken,s.next_step FROM virtual_event e JOIN virtual_activity_step s ON s.event_id=e.id WHERE e.origin_cid=? ORDER BY e.id',(talk,))]
                gate=Gate(body,intent=intent,semantic=semantic)
                checks=[]
                def traced(name,original):
                    def invoke(*args,**kwargs):
                        result=original(*args,**kwargs)
                        checks.append({'function':name,'args':args,'kwargs':kwargs,'result':result})
                        return result
                    return invoke
                with ExitStack() as stack, ai.text_provider_scope(gate):
                    for module,name in ((grounding,'expression_part_issue'),(life_checks,'search_outcome_issue'),
                                        (life_checks,'recorded_find_report'),(life_checks,'search_target'),(life_checks,'object_missing')):
                        stack.enter_context(patch.object(module,name,traced(name,getattr(module,name))))
                    result=ai.chat(query,conversation_id=talk)[0]
                with memory.database_connection() as conn:
                    rows=[dict(row) for row in conn.execute(sql,(talk,before))]
                facts=source[-1] if source else {}
                target=search_target(body,facts,query) if '找' in query+body else ''
                record=str(facts.get('progress',''))+' '+str(facts.get('step_taken',''))
                evidence.append({'conversation_id':talk,'query':query,'candidate':body,'source':source,
                    'target':target,'local_missing':bool(target and object_missing(record,target)),
                    'local_found':bool(target and object_found(record,target)),'semantic_fixture':semantic,
                    'result':result,'sql':sql,'params':[talk,before],'new_rows':rows,'calls':gate.audit,'checks':checks})
                return result
            def bodies(talk):
                with memory.database_connection() as conn:
                    return [row['content'] for row in conn.execute("SELECT content FROM messages WHERE conversation_id=? AND role='assistant' ORDER BY id",(talk,))]
            rest=plant('整理桌面','笔和纸张已归位','有点想躺平放松一下','',status='completed',cid=cid)
            with memory.database_connection() as conn:
                key=conn.execute('SELECT send_key FROM proactive_sent WHERE message_id=?',(mid,)).fetchone()[0]
                conn.execute('UPDATE virtual_event SET shared_send_key=? WHERE origin_cid=?',(key,cid))
            self.assertEqual(ask(rest,'我更想安静待会儿。','那就好好休息吧。'),'那就好好休息吧。')
            self.assertIn('那就好好休息吧。',bodies(rest))
            self.assertIn('未通过记录核对',ask(rest,'我更想安静待会儿。','我已经躺在床上了。'))
            self.assertNotIn('我已经躺在床上了。',bodies(rest))
            for obj in ('抹布','纸巾'):
                for state in (f'尚未找到{obj}',f'{obj}尚未找到'):
                    with self.subTest(production_object=obj,state=state):
                        progress=state+'，屏幕灰还没擦掉'
                        found=plant('擦屏幕',progress,'想找块抹布再擦','找抹布擦屏幕')
                        self.assertEqual(ask(found,f'{obj}找到了吗？','还没找到。'),'还没找到。')
                        self.assertTrue(evidence[-1]['local_missing'])
                        self.assertEqual(bodies(found),['还没找到。'])
                        other='纸巾' if obj=='抹布' else '抹布'
                        borrowed=plant('擦屏幕',progress,'想找块抹布再擦','找抹布擦屏幕')
                        self.assertIn('未通过记录核对',ask(borrowed,f'{other}找到了吗？','还没找到。'))
                        self.assertFalse(evidence[-1]['local_missing'])
                        self.assertEqual(bodies(borrowed),[])
                        invented=plant('擦屏幕',progress,'想找块抹布再擦','找抹布擦屏幕')
                        self.assertIn('未通过记录核对',ask(invented,f'{obj}找到了吗？','我刚才找了一遍，还是没找到。'))
                        self.assertEqual(bodies(invented),[])
            with self.subTest(production_omission='explicit target, both found'):
                found=plant('擦屏幕','抹布已找到，纸巾已找到，屏幕灰还没擦掉','想擦屏幕','')
                self.assertEqual(ask(found,'抹布找到了吗？','已经找到了。'),'已经找到了。')
                self.assertEqual(evidence[-1]['target'],'抹布')
                self.assertEqual(bodies(found),['已经找到了。'])
            with self.subTest(production_omission='other found, target missing'):
                missing=plant('擦屏幕','抹布尚未找到，纸巾已找到，屏幕灰还没擦掉','想找抹布','')
                self.assertIn('未通过记录核对',ask(missing,'抹布找到了吗？','已经找到了。'))
                self.assertFalse(evidence[-1]['local_found'])
                self.assertEqual(bodies(missing),[])
            with self.subTest(production_omission='no unique target'):
                ambiguous=plant('找东西','抹布已找到，纸巾已找到','想歇一会儿','')
                self.assertIn('未通过记录核对',ask(ambiguous,'找到了吗？','已经找到了。'))
                self.assertEqual(evidence[-1]['target'],'')
                self.assertEqual(bodies(ambiguous),[])
            with self.subTest(production_fact_review='negative still binds'):
                rejected=generate(Model([draft(view='我想先找块抹布。')]*4,verdicts=[False]*8),screen,'准备怎么做？',[],threading.Event(),user_turn=True)
                self.assertEqual(rejected[0],'')
            unknown=plant('擦屏幕','屏幕灰还没擦掉','想找块抹布再擦','找抹布擦屏幕')
            self.assertEqual(ask(unknown,'抹布找到了吗？',honest),'还不确定，先确认一下再说。')
            self.assertIn('未通过记录核对',ask(unknown,'抹布找到了吗？','我已经找过一遍了，没找到。'))
            self.assertEqual(bodies(unknown),[honest])
            unsure=plant('擦屏幕','屏幕灰还没擦掉','想找块抹布再擦','找抹布擦屏幕')
            self.assertEqual(ask(unsure,'抹布找到了吗？',honest),honest)
            self.assertIn('未通过记录核对',ask(unsure,'找抹布接下来呢？','还没想好具体办法，先等会儿再决定。',intent=True,semantic='UNCERTAIN'))
            self.assertEqual(bodies(unsure),[honest])
            self.assertTrue(any(call['kind']=='semantic' and 'UNCERTAIN' in call['raw'] for call in evidence[-1]['calls']))
        finally:
            service.close()
            import os,sqlite3
            from pathlib import Path
            folder=os.environ.get('MYAI_CLOSEOUT_EVIDENCE')
            if folder and 'evidence' in locals():
                destination=Path(folder)
                destination.mkdir(parents=True,exist_ok=True)
                (destination/'production_cases.json').write_text(json.dumps({'entry':'ai.chat -> repo.commit_reply','provider':'controlled deterministic fixture; no model API','cases':evidence},ensure_ascii=False,indent=2),encoding='utf-8')
                with memory.database_connection() as conn, sqlite3.connect(destination/'synthetic_production.db') as backup:
                    conn.backup(backup)
if __name__=='__main__':unittest.main()
