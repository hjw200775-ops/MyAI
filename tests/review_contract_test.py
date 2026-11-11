"""Explicit permission, never a plausible body overriding failed review."""
import json
import threading
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import ai
import conversation_continuity_test as old
from core.dialogue_context import frame_for
from core.proactive_policy import validate
from core.grounded_dialogue import review
from core.virtual_world import generate_plan
import autonomous_presence_test as fixtures


class ReviewContract(unittest.TestCase):
    def test_only_explicit_empty_issue_accepts_an_ordinary_review(self):
        frame=frame_for(old.messages()[1:])
        for issue in ('semantic_OFF_TOPIC','semantic_REPEAT','semantic_UNCERTAIN',
                      'followup_review_invalid','followup_review_unavailable',None,False,0,[],{}):
            with self.subTest(issue=issue):
                self.assertTrue(ai._confirmed_followup_review_issue(frame,'我想让节奏错开一点。',issue))
        self.assertFalse(ai._confirmed_followup_review_issue(frame,'我想让节奏错开一点。',''))

    def test_distinct_new_variable_is_allowed_after_independent_allow(self):
        turns=old.messages('那你接下来想试什么？')
        body='我想加入一点相位延迟，让节奏里的停顿更明显。'
        with patch('ai._followup_quality',return_value=''),patch('ai._llm_chat',side_effect=[
                turns[1]['content'],json.dumps({'text':body})]) as calls:
            self.assertEqual(ai._text_reply(turns),body)
        self.assertEqual(calls.call_count,2)

    def test_retry_cannot_override_negative_invalid_or_unavailable_review(self):
        turns=old.messages('那你接下来想试什么？')
        body='我想加入一点相位延迟，让节奏里的停顿更明显。'
        for verdict in ('semantic_OFF_TOPIC','semantic_REPEAT','semantic_UNCERTAIN',
                        'followup_review_invalid','followup_review_unavailable'):
            with self.subTest(verdict=verdict),patch('ai._followup_quality',return_value=verdict),patch(
                    'ai._llm_chat',side_effect=['我想先调整频率。',json.dumps({'text':body})]) as calls:
                with self.assertRaises(ai.ReplyQualityError):ai._text_reply(turns)
                self.assertEqual(calls.call_count,2)

    def test_ordinary_reviewer_validates_verdict_type_and_vocabulary(self):
        turns=old.messages();frame=frame_for(turns[1:])
        for verdict in (None,True,1,[],{},'UNKNOWN'):
            with self.subTest(verdict=verdict),patch('ai.get_default_provider',return_value=object()),patch(
                    'ai._llm_chat',return_value=json.dumps({'decision':verdict,'evidence':'具体理由'})):
                self.assertEqual(ai._followup_quality(turns,frame,'我想把间隔错开。'),'followup_review_invalid')

    def test_proactive_requires_exact_allow_and_valid_schema(self):
        for verdict in ('ALLOW','DENY','UNCERTAIN',True,None,'UNKNOWN'):
            payload={'decision':verdict,'topic_ids':[],'boundary_ids':[],'evidence':'synthetic'}
            model=SimpleNamespace(chat=lambda *a,**k:json.dumps(payload))
            with self.subTest(verdict=verdict):
                proof=validate(model,'我更喜欢自由的节奏。',0,(),{},threading.Event(),autonomous=True)
                self.assertEqual(proof.decision=='ALLOW',verdict=='ALLOW')
        model=SimpleNamespace(chat=lambda *a,**k:'{"decision":"ALLOW"}')
        self.assertNotEqual(validate(model,'我更喜欢自由的节奏。',0,(),{},threading.Event()).decision,'ALLOW')

    def test_fact_review_requires_real_boolean_true(self):
        facts={'progress':'屏幕仍有灰','thought':'想休息','next_step':'','preferences':[]}
        for value in (True,False,1,'true',None):
            model=SimpleNamespace(chat=lambda *a,**k:json.dumps({'是否支持':value}))
            with self.subTest(value=value):
                self.assertEqual(review(model,'我想先休息。',facts,threading.Event(),_atomic=True),value is True)

    def test_world_review_format_matches_other_reviewers_without_accepting_prose(self):
        # No storage or actual provider; the full production planner still runs.
        now=datetime(2026,10,20,10,tzinfo=timezone.utc)
        for raw,allowed in [('```json\n{"decision":"ALLOW"}\n```',True),
                            ('{"decision":"ALLOW"}',True),('{"decision":"DENY"}',False),
                            ('{"decision":"UNCERTAIN"}',False),('{"decision":true}',False),
                            ('{"decision":"ALLOW","extra":1}',False),
                            ('prose {"decision":"ALLOW"}',False)]:
            model=fixtures.Model();original=model.chat
            def chat(messages,**kwargs):
                return raw if '计划验证器' in messages[0]['content'] else original(messages,**kwargs)
            model.chat=chat
            task=SimpleNamespace(provider=model,cancelled=threading.Event(),boundaries=(),
                snapshot={'state':{},'activities':[],'events':[],'interests':[]})
            with self.subTest(raw=raw):
                result=generate_plan(task,[],now)
                self.assertEqual(result.plan is not None,allowed,result.error)

    def test_ordinary_boundary_review_accepts_only_whole_fenced_object(self):
        policy=SimpleNamespace(boundaries=(),response_topics=frozenset(),source_id=1,revision=0,source_text='随便聊聊')
        for raw,allowed in [('```json\n{"decision":"ALLOW","boundary_ids":[],"evidence":"ok"}\n```',True),
                ('text {"decision":"ALLOW","boundary_ids":[],"evidence":"ok"}',False),
                ('{"decision":"UNCERTAIN","boundary_ids":[],"evidence":"ok"}',False),
                ('{"decision":"ALLOW","boundary_ids":[],"evidence":"ok","extra":true}',False)]:
            with self.subTest(raw=raw),patch('ai._llm_chat',return_value=raw):
                self.assertEqual(ai.validate_scoped_reply('聊聊音乐吧。',policy).decision=='ALLOW',allowed)

    def test_retry_uses_the_same_life_task_as_reviewer(self):
        turns=old.messages('为什么想休息？')
        facts={'status':'completed','progress':'书和笔已归位','thought':'想休息','next_step':'','title':'整理书桌'}
        body='我就是想闲一会儿，没有特别的理由。'
        with patch('core.grounded_dialogue.read_facts',return_value=facts),patch('ai._followup_quality',return_value=''),patch(
                'ai.followup_issue',create=True):
            with patch('core.dialogue_context.followup_issue',side_effect=['repeated_expression','']),patch(
                    'ai._llm_chat',side_effect=[turns[1]['content'],json.dumps({'text':body})]) as calls:
                self.assertEqual(ai._text_reply(turns),body)
        prompt=calls.call_args.args[0][0]['content']
        self.assertIn('没有特别或更多理由',prompt)
        self.assertNotIn('补充一个前一句没有说过的新原因',prompt)


if __name__=='__main__':unittest.main()
