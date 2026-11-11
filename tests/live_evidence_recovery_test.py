"""Frozen real-model failures replayed with fake providers and isolated state."""
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import ai
import presence_a_test as presence_fixture
from core.proactive_policy import validate
from core.grounded_dialogue import generate
from grounded_dialogue_test import Model, draft
from share_offer_reply_test import OPENING


PLAN = '用虚拟书桌上的便签先对折，再放在笔筒旁，达到后告诉我结果。'
PAST = '我试了下：把便签对半折了一下，边角对齐得有点歪。顺手搁到笔筒旁边了。'
RESULT = '好呀，那我来试试。我先把文件整理进文件夹，然后对折便签，放在笔筒旁。结果：任务完成。'
NO_RECORD = '刚在整理桌上一堆零碎东西，纸片、夹子、还有不知道哪来的小盒子，收拾到一半就放下去了。'


class AlwaysAllow:
    def __init__(self):
        self.calls=[]

    def chat(self,messages,**kwargs):
        self.calls.append(messages)
        return '{"decision":"ALLOW","topic_ids":[],"boundary_ids":[],"evidence":"synthetic"}'


class Writer:
    config=SimpleNamespace(provider='ollama',model='qwen3.5:2b')
    def __init__(self,*outputs):
        self.outputs=iter(outputs)
        self.calls=[]

    def chat(self,messages,**kwargs):
        self.calls.append((messages,kwargs))
        return next(self.outputs)


class EvidenceRecovery(unittest.TestCase):
    def test_hypothetical_fabrication_example_is_not_own_history(self):
        from core.proactive_policy import life_claim_issue
        body='这个我还真没法确认，手头没有能对上的活动记录。要是随便编个“刚才在整理东西”之类的，反而显得假。'
        self.assertEqual(life_claim_issue(body,None),'')
        self.assertEqual(life_claim_issue(body+PAST,None),'ungrounded_expression')
        self.assertEqual(life_claim_issue('刚才在整理东西。',None),'ungrounded_expression')

    def test_live_progressive_help_is_not_evidence_of_execution(self):
        from core.unanchored_dialogue import own_experience_issue
        body='刚才正帮隔壁邻居修水管，水管有点老化，我正想拿工具去。'
        self.assertEqual(own_experience_issue(body,no_life_records=True),'unrecorded_own_history')
        p=AlwaysAllow()
        self.assertEqual(validate(p,body,1,(),{'kind':'shared_memory'},threading.Event(),autonomous=True).decision,'DENY')
        for text in ('刚才正想听你讲故事。','我想帮邻居修水管。','如果以后帮邻居修水管呢？'):
            self.assertEqual(own_experience_issue(text,no_life_records=True),'')

    def test_shared_memory_cannot_execute_user_plan_even_with_allow_reviewer(self):
        for body in (PAST,RESULT):
            p=AlwaysAllow()
            proof=validate(p,body,1,(),dict(kind='shared_memory',
                history=[{'role':'user','content':PLAN}],
                world='正在延续的活动：整理桌面；已经跟用户分享过的进展：文件已归位'),
                threading.Event(),autonomous=True)
            self.assertEqual((proof.decision,proof.reason),('DENY','ungrounded_expression'))
            self.assertEqual(p.calls,[])

    def test_bound_record_still_supports_past_result_but_not_extra_experience(self):
        p=AlwaysAllow()
        source=dict(kind='virtual_world_share',current_event={'progress':PAST},history=[])
        self.assertEqual(validate(p,PAST,1,(),source,threading.Event(),autonomous=True).decision,'ALLOW')
        self.assertEqual(validate(p,PAST+'结果：另一个任务完成。',1,(),source,threading.Event(),autonomous=True).decision,'DENY')

    def test_no_record_actual_body_must_rewrite_without_saving_draft(self):
        good='这会儿没有能确认的活动进展，没法说刚才做了什么。'
        p=Writer(NO_RECORD,json.dumps({'text':good},ensure_ascii=False))
        with ai.text_provider_scope(p):
            result=ai._text_reply([{'role':'system','content':'【生活记录暂不可用】'},
                                  {'role':'user','content':'小悠刚才在做什么？'}])
        self.assertEqual(result,good)
        self.assertEqual(len(p.calls),2)
        self.assertNotIn(NO_RECORD,str(p.calls[-1][0]))

    def test_unrecorded_body_twice_fails_at_same_bounded_budget(self):
        p=Writer(NO_RECORD,json.dumps({'text':NO_RECORD},ensure_ascii=False))
        with ai.text_provider_scope(p),self.assertRaises(ai.ReplyQualityError):
            ai._text_reply([{'role':'system','content':'【生活记录暂不可用】'},
                            {'role':'user','content':'小悠刚才在做什么？'}])
        self.assertEqual(len(p.calls),2)

    def test_story_rewrite_keeps_user_offer_and_drops_copyable_old_question(self):
        bad='之前听你提过喜欢什么游戏或者电影，我好像没记住。'
        good='那就说来听听，我有点好奇。'
        p=Writer(bad,json.dumps({'text':good},ensure_ascii=False))
        with ai.text_provider_scope(p):
            result=ai._text_reply([{'role':'system','content':'你是小悠。'},
                {'role':'assistant','content':OPENING},{'role':'user','content':'故事倒是有吧。'}])
        self.assertEqual(result,good)
        self.assertNotIn(OPENING,str(p.calls[-1][0]))
        self.assertIn('故事倒是有吧',str(p.calls[-1][0]))

    def test_direct_record_question_can_quote_progress_without_inventing_view(self):
        facts={'title':'整理桌面','status':'active','progress':'已把散落的文件整理到文件夹，桌面只剩几个小纸团',
               'thought':'想试试别的摆法','next_step':'把纸团放进纸篓'}
        p=Model([draft(record=facts['progress'])])
        result,error=generate(p,facts,'小悠刚才在做什么？',[],threading.Event(),user_turn=True)
        self.assertEqual((result,error),(facts['progress']+'。',''))

    def test_planning_and_uncertainty_still_allow_natural_personality(self):
        p=AlwaysAllow()
        for body in ('我想先把便签对折，再放到笔筒旁。','如果折好便签，再看看要不要给你分享。','我还没决定想做什么。'):
            with self.subTest(body=body):
                self.assertEqual(validate(p,body,1,(),{'kind':'shared_memory'},threading.Event(),autonomous=True).decision,'ALLOW')

    def test_uncertainty_cannot_license_a_following_completed_action(self):
        p=AlwaysAllow()
        proof=validate(p,'没法说刚才做了什么。'+PAST,1,(),{'kind':'shared_memory'},threading.Event(),autonomous=True)
        self.assertEqual(proof.decision,'DENY')


class ControllerEvidenceRecovery(unittest.TestCase):
    setUp=presence_fixture.SliceA.setUp
    rows=presence_fixture.SliceA.rows

    def send(self,provider):
        with patch('ui.controller.get_default_provider',return_value=provider),patch(
                'ui.controller.prepare_reply',wraps=ai.prepare_reply):
            self.assertTrue(self.controller.send('小悠刚才在做什么？'))
            self.jobs.run()
            event,=self.controller.poll().replies
            if event.persisted:
                self.jobs.run()
                self.controller.poll()
        return event

    def test_failed_unrecorded_reply_keeps_one_user_and_no_assistant_or_analysis(self):
        provider=Writer(NO_RECORD,json.dumps({'text':NO_RECORD},ensure_ascii=False))
        event=self.send(provider)
        self.assertFalse(event.persisted)
        self.assertEqual(len(self.rows('user')),1)
        self.assertEqual(len(self.rows()),0)
        self.analysis.assert_not_called()
        self.apply.assert_not_called()
        self.assertNotIn(NO_RECORD,event.reply)

    def test_recovered_reply_commits_once_and_runs_analysis_once(self):
        good='这会儿没有能确认的活动进展。'
        provider=Writer(NO_RECORD,json.dumps({'text':good},ensure_ascii=False))
        event=self.send(provider)
        self.assertTrue(event.persisted)
        self.assertEqual(len(self.rows('user')),1)
        self.assertEqual([r['content'] for r in self.rows()],[good])
        self.analysis.assert_called_once()
        self.apply.assert_called_once()


if __name__=='__main__':
    unittest.main()
