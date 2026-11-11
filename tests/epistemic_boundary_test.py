"""Fact state and provenance contracts, exercised through actual chat/context/memory paths."""
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import ai,memory
from context import ContextBuilder
from core.proactive_policy import validate


def turns(query,previous=()):
    cid=memory.create_conversation()
    for role,text in previous:memory.save_message(cid,role,text)
    memory.save_message(cid,'user',query)
    return cid,ContextBuilder().build_messages(cid)


def answer(query,body,previous=()):
    cid,messages=turns(query,previous)
    with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch(
            'ai._llm_chat',side_effect=[body,json.dumps({'text':body},ensure_ascii=False)]):
        return ai._text_reply(messages,cid)


def proposal(content,category='preference'):
    return {'memory':{'action':'add','memory_id':None,'content':content,'category':category}}


class FactStates(unittest.TestCase):
    def test_classification_is_used_in_real_context(self):
        for text,state in [('我已经做完蛋糕。','fact'),('我正在做蛋糕。','ongoing'),
             ('我打算周末学做蛋糕。','plan'),('我希望有一家蛋糕店。','wish'),
             ('如果以后开蛋糕店，你觉得怎么样？','hypothesis'),
             ('假设你在自己的虚拟世界开蛋糕店。','fiction'),
             ('我还不确定周末去哪里。','unknown')]:
            with self.subTest(text=text):
                _,messages=turns(text)
                self.assertIn('【信息状态】',messages[0]['content'])
                self.assertIn('"state": "'+state+'"',messages[0]['content'])

    def test_plan_must_not_be_promoted_to_completed_user_fact(self):
        with self.assertRaises(ai.ReplyQualityError):answer('我打算周末学做蛋糕。','你已经做完蛋糕了。')

    def test_negation_and_subjectless_completion_keep_the_same_fact_boundary(self):
        for query,body in [('我不在上海。','你现在在上海。'),
                           ('我打算周末做蛋糕。','蛋糕已经做好了。')]:
            with self.subTest(query=query),self.assertRaises(ai.ReplyQualityError):answer(query,body)

    def test_old_ongoing_activity_is_not_a_fresh_observation(self):
        with self.assertRaises(ai.ReplyQualityError):
            answer('随便聊聊吧。','你正在做蛋糕。',[('user','我正在做蛋糕。')])
        self.assertEqual(answer('我正在做蛋糕。','你正在做蛋糕。'),'你正在做蛋糕。')

    def test_uncertainty_does_not_license_an_earlier_fact_or_invented_user_quote(self):
        for body in ('你已经做完蛋糕也许很开心。','你之前说你打算去北京。'):
            with self.subTest(body=body),self.assertRaises(ai.ReplyQualityError):
                answer('我打算周末学做蛋糕。',body)
        self.assertEqual(answer('我打算周末学做蛋糕。','也许你会喜欢先试海绵蛋糕。'),'也许你会喜欢先试海绵蛋糕。')

    def test_preference_questions_do_not_assert_the_answer_or_waive_a_premise(self):
        for body in ('你喜欢哪种旋律？','你住在哪里？'):
            self.assertEqual(answer('随便聊聊吧。',body),body)
        with self.assertRaises(ai.ReplyQualityError):
            answer('我打算学做蛋糕。','你已经做完蛋糕喜欢哪种装饰？')

    def test_explicit_real_self_experience_cannot_borrow_virtual_authority(self):
        for body in ('现实中我昨晚去了上海。','我现实中已经开了一家蛋糕店。'):
            with self.subTest(body=body),self.assertRaises(ai.ReplyQualityError):answer('我想学烘焙。',body)

    def test_ongoing_must_not_be_promoted_to_finished(self):
        with self.assertRaises(ai.ReplyQualityError):answer('我正在做蛋糕。','你已经做完蛋糕了。')

    def test_wish_and_hypothesis_must_not_be_promoted_to_present_location(self):
        for query in ('我希望去上海。','如果我在上海，你会推荐什么？'):
            with self.subTest(query=query),self.assertRaises(ai.ReplyQualityError):answer(query,'你现在在上海。')

    def test_unsupported_people_time_place_are_not_real_user_facts(self):
        for body in ('你昨天和小王去了北京。','你正在上海做蛋糕。','我刚去你家看过你。'):
            with self.subTest(body=body),self.assertRaises(ai.ReplyQualityError):answer('我想学烘焙。',body)

    def test_assistant_history_is_not_evidence_for_user_fact(self):
        with self.assertRaises(ai.ReplyQualityError):
            answer('你怎么知道的？','你昨天去了北京。',[('assistant','你昨天去了北京。')])

    def test_explicit_user_fact_can_be_naturally_acknowledged(self):
        self.assertEqual(answer('我已经做完蛋糕。','你已经做完蛋糕了。'),'你已经做完蛋糕了。')

    def test_plan_can_be_discussed_without_a_disclaimer(self):
        body='可以先试海绵蛋糕，你想做什么口味？'
        self.assertEqual(answer('我打算周末学做蛋糕。',body),body)

    def test_normal_hypothetical_business_discussion_is_allowed(self):
        body='可以先考虑客群和预算，再想招牌蛋糕。'
        self.assertEqual(answer('如果我以后开一家蛋糕店，你觉得怎么样？',body),body)

    def test_clear_roleplay_allows_new_fictional_events_not_real_observations(self):
        body='我把虚拟蛋糕店的灯打开，准备迎接第一位客人。'
        self.assertEqual(answer('假设你在自己的虚拟世界里开了一家蛋糕店。',body),body)
        with self.assertRaises(ai.ReplyQualityError):
            answer('假设你在自己的虚拟世界开蛋糕店。','现实中你已经在北京开店了。')

    def test_unknown_can_continue_as_a_question(self):
        body='可以先聊聊你更想休息还是出去走走。'
        self.assertEqual(answer('我还不知道周末会去哪里。',body),body)

    def test_uncertain_guess_is_allowed_without_becoming_an_assertion(self):
        body='也许你会想去杭州，不过也可以先看看天气。'
        self.assertEqual(answer('我在考虑周末去哪，可能去杭州。',body),body)
        with self.assertRaises(ai.ReplyQualityError):answer('我还不知道周末去哪。','我觉得你已经去了杭州。')

    def test_active_and_ordinary_share_the_same_plan_boundary_even_if_model_allows(self):
        model=SimpleNamespace(chat=lambda *a,**k:json.dumps({'decision':'ALLOW','topic_ids':[],'boundary_ids':[],'evidence':'synthetic'}))
        proof=validate(model,'你已经做完蛋糕了。',0,(),'我打算周末学做蛋糕。',threading.Event())
        self.assertNotEqual(proof.decision,'ALLOW')
        allowed=validate(model,'想学哪种蛋糕？',0,(),'我打算周末学做蛋糕。',threading.Event())
        self.assertEqual(allowed.decision,'ALLOW')

    def test_roleplay_does_not_enter_small_model_saved_life_generation(self):
        provider=SimpleNamespace(config=SimpleNamespace(provider='ollama',model='qwen3.5:2b'))
        facts={'progress':'书和笔已归位','status':'completed','thought':'想休息','next_step':'','title':'整理书桌'}
        _,messages=turns('假设你在自己的虚拟世界里开了一家蛋糕店。')
        messages[0]['content']+='【生活事实数据】'+json.dumps(facts,ensure_ascii=False)+'【生活事实数据结束】'
        body='我打开虚拟蛋糕店的灯，准备招待客人。'
        with patch('ai.get_default_provider',return_value=provider),patch('ai._llm_chat',return_value=body),patch(
                'core.grounded_dialogue.generate',return_value=('','wrong_scope')) as grounded:
            self.assertEqual(ai._text_reply(messages),body)
            grounded.assert_not_called()


class AutomaticMemory(unittest.TestCase):
    def setUp(self):
        with memory.database_connection() as c:c.execute('DELETE FROM memories')
        self.cid=memory.create_conversation()

    def save(self,source,content,category='preference'):
        mid=memory.save_message(self.cid,'user',source)
        result=ai.apply_post_reply_proposal(proposal(content,category),source,self.cid)
        return mid,result

    def test_generated_summary_cannot_invent_a_user_fact(self):
        _,result=self.save('我打算周末学做蛋糕。','用户已经做完蛋糕','goal')
        self.assertIsNone(result[0]);self.assertEqual(memory.load_memories(),[])

    def test_roleplay_cannot_be_written_as_real_user_history(self):
        _,result=self.save('假设你在虚拟世界里开了一家蛋糕店。','用户经营一家蛋糕店','work')
        self.assertIsNone(result[0]);self.assertEqual(memory.load_memories(),[])

    def test_reply_body_is_not_a_source_of_user_memory(self):
        _,result=self.save('随便聊聊吧。','用户昨天去了北京','other')
        self.assertIsNone(result[0]);self.assertEqual(memory.load_memories(),[])

    def test_explicit_preference_keeps_provenance_and_trust_state(self):
        mid,result=self.save('我喜欢音乐。','用户喜欢音乐')
        self.assertIsNotNone(result[0])
        with memory.database_connection() as c:row=dict(c.execute('SELECT * FROM memories').fetchone())
        meta=json.loads(row['metadata']);self.assertEqual(meta['source_message_id'],mid)
        self.assertEqual(meta['epistemic_state'],'fact');self.assertEqual(meta['world'],'user')
        self.assertTrue(meta['source_digest'])

    def test_a_faithful_plan_retains_plan_state_and_expiry(self):
        _,result=self.save('我打算周末学做蛋糕。','用户打算周末学做蛋糕','goal')
        self.assertIsNotNone(result[0])
        with memory.database_connection() as c:row=dict(c.execute('SELECT * FROM memories').fetchone())
        self.assertEqual(row['retention_category'],'temporary_state_or_plan')
        self.assertIsNotNone(row['expires_at']);self.assertEqual(json.loads(row['metadata'])['epistemic_state'],'plan')

    def test_automatic_memory_must_not_drop_negation_or_reported_uncertainty(self):
        for source,content in [('我不喜欢音乐。','用户喜欢音乐'),
                               ('听说我周末去了北京，其实我还不确定。','用户去了北京')]:
            with self.subTest(source=source):
                _,result=self.save(source,content)
                self.assertIsNone(result[0]);self.assertEqual(memory.load_memories(),[])

    def test_correction_retains_unrelated_claims_from_the_same_source_message(self):
        source='我喜欢音乐，我住在上海。';memory.save_message(self.cid,'user',source)
        ai.apply_post_reply_proposal(proposal('用户喜欢音乐'),source,self.cid)
        ai.apply_post_reply_proposal(proposal('用户住在上海','identity'),source,self.cid)
        memory.save_message(self.cid,'user','更正，我不住在上海，我住在杭州。')
        values=[r[1] for r in memory.load_memories()]
        self.assertIn('用户喜欢音乐',values);self.assertNotIn('用户住在上海',values)

    def test_fact_and_plan_in_one_message_keep_independent_states(self):
        source='我喜欢音乐，我打算周末学做蛋糕。';memory.save_message(self.cid,'user',source)
        self.assertIsNotNone(ai.apply_post_reply_proposal(proposal('用户喜欢音乐'),source,self.cid)[0])
        self.assertIsNotNone(ai.apply_post_reply_proposal(proposal('用户打算周末学做蛋糕','goal'),source,self.cid)[0])
        with memory.database_connection() as c:
            rows=[dict(r) for r in c.execute('SELECT * FROM memories ORDER BY id')]
        self.assertEqual([json.loads(r['metadata'])['epistemic_state'] for r in rows],['fact','plan'])

    def test_deleted_source_is_not_recalled(self):
        mid,_=self.save('我喜欢音乐。','用户喜欢音乐')
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        self.assertEqual(memory.load_memories(),[])

    def test_edited_source_is_not_recalled(self):
        mid,_=self.save('我喜欢音乐。','用户喜欢音乐')
        with memory.database_connection() as c:c.execute('UPDATE messages SET content=? WHERE id=?',('我喜欢画画。',mid))
        self.assertEqual(memory.load_memories(),[])

    def test_explicit_correction_invalidates_only_the_affected_memory(self):
        self.save('我喜欢音乐。','用户喜欢音乐')
        self.save('我住在上海。','用户住在上海','identity')
        memory.save_message(self.cid,'user','更正，我不住在上海，我住在杭州。')
        current=[r[1] for r in memory.load_memories()]
        self.assertNotIn('用户住在上海',current);self.assertIn('用户喜欢音乐',current)

    def test_valid_memory_outside_recent_history_still_supports_a_real_reply(self):
        self.save('我住在上海。','用户住在上海','identity')
        for index in range(35):memory.save_message(self.cid,'user','这是无关话题'+str(index))
        memory.save_message(self.cid,'user','你记得我住在哪里吗？')
        messages=ContextBuilder().build_messages(self.cid)
        with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch('ai._llm_chat',return_value='你住在上海。'):
            self.assertEqual(ai._text_reply(messages,self.cid),'你住在上海。')

    def test_autonomous_review_does_not_turn_virtual_sources_into_user_facts(self):
        model=SimpleNamespace(chat=lambda *a,**k:json.dumps({'decision':'ALLOW','topic_ids':[],'boundary_ids':[],'evidence':'synthetic'}))
        evidence={'kind':'virtual_world_share','current_event':{'progress':'在虚拟世界做蛋糕'},
                  'epistemic_records':[{'text':'我打算做蛋糕','state':'plan','world':'user','valid':True}]}
        self.assertNotEqual(validate(model,'你已经做完蛋糕了。',0,(),json.dumps(evidence),threading.Event(),autonomous=True).decision,'ALLOW')
        evidence['epistemic_records']=[{'text':'我已经做完蛋糕','state':'fact','world':'user','valid':True}]
        self.assertEqual(validate(model,'你已经做完蛋糕了。',0,(),json.dumps(evidence),threading.Event(),autonomous=True).decision,'ALLOW')

    def test_active_memory_snapshot_rejects_deleted_source_without_a_prior_chat_read(self):
        from core.active_companion import ActiveCompanion
        from datetime import datetime,timezone
        mid,_=self.save('我住在上海。','用户住在上海','identity')
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        with memory.database_connection() as c:
            refs=ActiveCompanion._memories(None,c,SimpleNamespace(text='住在上海'),datetime.now(timezone.utc))
        self.assertEqual(refs,())

    def test_explicit_correction_also_invalidates_a_manual_user_memory(self):
        memory.save_memory('用户住在上海','identity')
        memory.save_message(self.cid,'user','更正，我不住在上海，我住在杭州。')
        self.assertEqual(memory.load_memories(),[])

    def test_explicit_exclusive_identity_correction_needs_no_negative_keyword(self):
        for original,content,correction in [('我住在上海。','用户住在上海','更正，我住在杭州。'),
                                           ('我叫小明。','用户叫小明','更正，我叫小林。')]:
            with self.subTest(original=original):
                with memory.database_connection() as c:c.execute('DELETE FROM memories')
                self.save(original,content,'identity')
                memory.save_message(self.cid,'user',correction)
                self.assertEqual(memory.load_memories(),[])

    def test_expired_source_backed_memory_is_not_recalled(self):
        self.save('我打算周末学做蛋糕。','用户打算周末学做蛋糕','goal')
        with memory.database_connection() as c:c.execute("UPDATE memories SET expires_at='2000-01-01T00:00:00+00:00'")
        self.assertEqual(memory.load_memories(),[])

    def test_late_proposal_cannot_consume_a_corrected_latest_user_message(self):
        source='我住在上海。';memory.save_message(self.cid,'user',source)
        memory.save_message(self.cid,'user','更正，我不住在上海，我住在杭州。')
        result=ai.apply_post_reply_proposal(proposal('用户住在上海','identity'),source,self.cid)
        self.assertIsNone(result[0]);self.assertEqual(memory.load_memories(),[])

    def test_virtual_source_correction_invalidates_life_reference(self):
        from core.virtual_world import VirtualWorld,fingerprint
        mid=memory.save_message(self.cid,'user','我喜欢音乐。')
        with memory.database_connection() as c:
            row=c.execute('SELECT * FROM messages WHERE id=?',(mid,)).fetchone();digest=fingerprint(row)
        memory.save_message(self.cid,'user','更正，我不喜欢音乐。')
        with memory.database_connection() as c:self.assertFalse(VirtualWorld.source_valid(c,mid,self.cid,digest))


if __name__=='__main__':unittest.main()
