"""Offline replays of synthetic transcripts observed in authorized live acceptance."""
from datetime import datetime,timezone
import json,threading,unittest
from types import SimpleNamespace
from unittest.mock import patch
import ai
from core.virtual_world import WorldTask,generate_plan,PLAN_FIELDS
from core.unanchored_dialogue import issue
from life_continuity_test import plan


class Acceptance(unittest.TestCase):
    def test_json_object_backend_receives_the_complete_plan_contract(self):
        calls=[]
        def chat(messages,**kwargs):
            calls.append(messages)
            if '独立虚拟世界计划验证器' in messages[0]['content']:return '{"decision":"ALLOW"}'
            system=messages[0]['content']
            if all('"'+key+'"' in system for key in PLAN_FIELDS) and 'additionalProperties' in system:
                return json.dumps(plan(),ensure_ascii=False)
            return json.dumps({'action':'start','title':'整理窗边','next_minutes':5,'dialogue_intent':None})
        provider=SimpleNamespace(config=SimpleNamespace(provider='deepseek'),chat=chat)
        task=WorldTask(1,None,'',0,0,provider,0,provider.config,0,(),0,threading.Event(),{'state':{'revision':0},'activities':[],'events':[],'interests':[]})
        result=generate_plan(task,[],datetime.now(timezone.utc))
        self.assertEqual(result.error,'');self.assertEqual(result.plan['action'],'start')
        self.assertEqual(len(calls),2)  # actual independent reviewer still required

    def test_schema_does_not_accept_extra_fields_or_short_interval(self):
        for candidate in ({**plan(),'dialogue_intent':None},{**plan(),'next_minutes':5}):
            calls=[]
            def chat(messages,**kwargs):calls.append(messages);return json.dumps(candidate,ensure_ascii=False)
            provider=SimpleNamespace(config=SimpleNamespace(provider='deepseek'),chat=chat)
            task=WorldTask(1,None,'',0,0,provider,0,provider.config,0,(),0,threading.Event(),{'activities':[],'events':[],'interests':[]})
            self.assertEqual(generate_plan(task,[],datetime.now(timezone.utc)).error,'invalid_world_plan')
            self.assertEqual(len(calls),2)  # bounded, never waive parser or review

    def test_unrecorded_routine_is_not_a_saved_virtual_experience(self):
        self.assertEqual(issue('不过我平时做不太对味。',[]),'unrecorded_own_history')

    def test_current_preference_or_future_plan_is_not_a_routine_claim(self):
        for text in ('我平时更喜欢清淡一点的口味。','我想先研究一下做法。','如果做海绵蛋糕，我会先看配方。'):
            self.assertEqual(issue(text,[]),'')

    def test_unrecorded_first_attempt_is_not_an_advice_authority(self):
        self.assertEqual(issue('别像我第一次那样，面糊倒进模具才发现没铺油纸。',[]),'unrecorded_own_history')

    def test_cloud_casual_advice_uses_the_same_history_floor(self):
        messages=[{'role':'system','content':'你是小悠。'}, {'role':'user','content':'我只是先做计划，你建议先准备什么？'}]
        with patch('ai.get_default_provider',return_value=SimpleNamespace(config=SimpleNamespace(provider='deepseek'))),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=['别像我第一次那样，面糊倒进模具才发现没铺油纸。',json.dumps({'text':'可以先备齐模具、打蛋器和刮刀。'})]) as call:
            self.assertEqual(ai._text_reply(messages),'可以先备齐模具、打蛋器和刮刀。')
        self.assertEqual(call.call_count,2)

    def messages(self):
        return [{'role':'system','content':'你是小悠。\n【与你这轮聊天有关的生活记忆】\n还没有具体的活动进展可以分享，不补编经历。'},
                {'role':'user','content':'你最近在自己的虚拟生活里做什么？'}]

    def test_cloud_empty_world_cannot_invent_current_activity(self):
        with patch('ai.get_default_provider',return_value=SimpleNamespace(config=SimpleNamespace(provider='deepseek'))),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=['最近在折腾几样小东西的搭配，还在慢慢调。',json.dumps({'text':'还没形成具体进展，我想先试试简单的折纸。'})]) as call:
            self.assertEqual(ai._text_reply(self.messages()),'还没形成具体进展，我想先试试简单的折纸。')
        self.assertEqual(call.call_count,2)

    def test_repeated_invented_activity_fails_without_saving_a_template(self):
        body='最近在折腾几样小东西的搭配，还在慢慢调。'
        with patch('ai.get_default_provider',return_value=SimpleNamespace(config=SimpleNamespace(provider='deepseek'))),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=[body,json.dumps({'text':body})]):
            with self.assertRaises(ai.ReplyQualityError):ai._text_reply(self.messages())

    def test_requested_fiction_does_not_persist_an_activity(self):
        messages=self.messages();messages[-1]['content']='假设你在自己的虚拟世界开一家蛋糕店。'
        body='我在店里试做新的蛋糕。'
        with patch('ai.get_default_provider',return_value=SimpleNamespace(config=SimpleNamespace(provider='deepseek'))),patch('ai._followup_quality',return_value=''),patch('ai._llm_chat',return_value=body):
            self.assertEqual(ai._text_reply(messages),body)


if __name__=='__main__':unittest.main()
