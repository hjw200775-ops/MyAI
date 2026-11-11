"""Offline character provenance and expression contracts, not live-model ratings."""
from datetime import datetime,timedelta,timezone
import json,threading,unittest
from unittest.mock import patch,Mock
import memory,emotion,ai
import life_recovery_test as life
from life_continuity_test import plan
from core.presence import PresenceRepository
from core.virtual_world import VirtualWorld
try:
    from core import character_state as role
except ImportError:
    role=None  # Red phase: other real entry contracts must still execute.


class Stability(unittest.TestCase):
    setUp=life.Recovery.setUp
    task=life.Recovery.task
    apply=life.Recovery.apply
    next=life.Recovery.next

    def started(self,p=None,source=None,**changes):
        eid=self.apply(plan(**changes) if p is None else p,source=source)
        self.assertIsNotNone(eid)
        return self.world.snapshot()['activities'][0]['id']

    def interest(self,value=1,reason='纸边对齐折起来更稳'):
        return {'label':'折纸','preference':value,'reason':reason}

    def stable(self):
        aid=self.started(interest=self.interest())
        self.apply(self.next(aid,interest=self.interest(reason='纸船两边折起后船身更稳')))
        return aid

    def item(self):return self.world.snapshot()['interests'][0]

    def test_single_experience_is_temporary_not_permanent_personality(self):
        self.started(interest=self.interest())
        self.assertEqual(self.item()['stability'],'temporary')
        self.assertEqual(self.item()['support_event_ids'],[self.world.snapshot()['events'][0]['id']])

    def test_two_supported_experiences_can_form_long_term_preference(self):
        self.stable();i=self.item()
        self.assertEqual(i['stability'],'stable');self.assertEqual(i['world'],'character')
        self.assertEqual(i['updated_at'],self.now);self.assertEqual(len(i['support_event_ids']),2)

    def test_stable_preference_survives_restart(self):
        self.stable();before=self.item()
        token=self.world.start_session(self.now);self.world.end_session(token,self.now+1)
        self.world=VirtualWorld(memory.database_connection);self.world.start_session(self.now+2)
        self.assertEqual(before,self.item())

    def test_no_new_event_cannot_change_preference(self):
        self.stable();before=self.item()
        for _ in range(4):self.world.snapshot()
        self.assertEqual(before,self.item())

    def test_user_suggestion_is_not_a_role_preference(self):
        self.started(interest=self.interest(reason='用户建议我喜欢折纸，所以听用户的'))
        self.assertEqual(self.world.snapshot()['interests'],[])

    def test_temporary_mood_is_not_a_permanent_preference(self):
        self.started(interest=self.interest(reason='我今天心情不好，所以不喜欢折纸'))
        self.assertEqual(self.world.snapshot()['interests'],[])

    def test_unconfirmed_inference_not_promoted(self):
        self.started(interest=self.interest(reason='也许我喜欢折纸，只是猜测'))
        self.assertEqual(self.world.snapshot()['interests'],[])

    def test_unrelated_reason_not_accepted_by_matching_label_alone(self):
        self.started(interest=self.interest(reason='用户说喜欢蛋糕，我也喜欢蛋糕'))
        self.assertEqual(self.world.snapshot()['interests'],[])

    def test_one_bad_experience_does_not_flip_stable_direction(self):
        aid=self.stable()
        self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',next_step='',outcome='finished',progress='把纸船底部撑开，纸船立稳了',interest=self.interest(-1,'纸船底部撑开太费劲')))
        self.assertGreater(self.item()['preference'],0)
        self.assertEqual(self.item()['stability'],'stable')

    def test_repeated_valid_counterevidence_can_change_preference(self):
        aid=self.stable()
        self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',progress='把纸船底部撑开，纸船立稳了',next_step='',outcome='finished',interest=self.interest(-1,'纸船底部撑开太费劲')))
        for n in range(3):
            aid=self.started(p=plan(title='折另一只纸船'+str(n),interest=self.interest(-1,'纸边对齐反复折很费劲')))
            self.assertIsNotNone(self.apply(self.next(aid,interest=self.interest(-1,'纸船两边折起费劲'))))
            self.assertIsNotNone(self.apply(plan(action='complete',activity_id=aid,step_taken='把纸船底部撑开',progress='把纸船底部撑开，纸船立稳了',next_step='',outcome='finished',interest=self.interest(-1,'纸船底部撑开太费劲'))))
        self.assertLess(self.item()['preference'],0)
        self.assertEqual(self.item()['stability'],'stable')

    def test_deleted_later_source_reassesses_stability(self):
        aid=self.started(interest=self.interest())
        mid=memory.save_message(self.cid,'user','我喜欢折纸')
        self.apply(self.next(aid,interest=self.interest(reason='纸船两边折起后船身更稳')),source=mid)
        self.assertEqual(self.item()['stability'],'stable')
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        self.assertEqual(self.item()['stability'],'temporary')

    def test_corrected_source_invalidates_dependent_preference(self):
        mid=memory.save_message(self.cid,'user','我喜欢折纸')
        self.started(interest=self.interest(),source=mid)
        memory.save_message(self.cid,'user','更正，我不喜欢折纸')
        self.assertEqual(self.world.snapshot()['interests'],[])

    def test_role_preference_does_not_write_user_memory(self):
        with memory.database_connection() as c:before=c.execute('SELECT COUNT(*) FROM memories').fetchone()[0]
        self.stable()
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM memories').fetchone()[0],before)

    def test_shared_packet_keeps_long_and_short_term_separate(self):
        self.stable();packet=role.packet(self.world.snapshot(),emotion.DEFAULTS,now=self.now)
        self.assertEqual(packet['preferences'][0]['stability'],'stable')
        self.assertNotIn('user_fact',packet)

    def test_explicit_unexplained_long_term_flip_is_rejected(self):
        self.stable();packet=role.packet(self.world.snapshot(),emotion.DEFAULTS,now=self.now)
        self.assertEqual(role.reply_issue('我一直不喜欢折纸。',packet),'unsupported_character_flip')
        self.assertEqual(role.reply_issue('我今天想先歇歇，不急着折纸。',packet),'')

    def test_role_play_does_not_permanently_update_preferences(self):
        self.stable();before=self.item()
        cid=memory.create_conversation();memory.save_message(cid,'user','假设你在虚拟世界不喜欢折纸')
        self.assertEqual(before,self.item())

    def test_context_and_proactive_use_same_effective_character_packet(self):
        from context import ContextBuilder
        from core.autonomous_presence import build_messages
        self.stable();memory.save_message(self.cid,'user','聊聊折纸')
        ordinary=ContextBuilder().build_messages(self.cid)
        active=build_messages({'kind':'reminder','basis':'约好来聊'},history=[],memories=[],time_text='synthetic',state={},topic_state=[],world=self.world.snapshot())
        self.assertEqual(role.read(ordinary[0]['content'])['preferences'],role.read(active[0]['content'])['preferences'])

    def test_actual_reply_retries_unjustified_flip(self):
        from context import ContextBuilder
        self.stable();memory.save_message(self.cid,'user','聊聊折纸')
        messages=ContextBuilder().build_messages(self.cid)
        with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=['我一直不喜欢折纸。',json.dumps({'text':'我还是喜欢折纸，纸边对齐时挺有满足感。'})]) as call:
            self.assertEqual(ai._text_reply(messages),'我还是喜欢折纸，纸边对齐时挺有满足感。')
        self.assertEqual(call.call_count,2)

    def test_explicit_hypothesis_can_discuss_a_different_preference_without_saving_it(self):
        from context import ContextBuilder
        self.stable();before=self.item()
        memory.save_message(self.cid,'user','如果你不喜欢折纸，我们还能聊什么？')
        messages=ContextBuilder().build_messages(self.cid)
        with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch('ai._llm_chat',return_value='我不喜欢折纸，那就聊画画吧。'):
            self.assertEqual(ai._text_reply(messages),'我不喜欢折纸，那就聊画画吧。')
        self.assertEqual(before,self.item())

    def test_proactive_cannot_bypass_stable_character_view(self):
        from core.proactive_policy import validate
        self.stable();source={'kind':'reminder','character_state':role.packet(self.world.snapshot(),emotion.DEFAULTS)}
        provider=Mock();provider.chat.return_value=json.dumps({'decision':'ALLOW','topic_ids':[],'boundary_ids':[],'evidence':'ok'})
        self.assertEqual(validate(provider,'我一直不喜欢折纸。',0,(),source,threading.Event(),autonomous=True).decision,'DENY')
        provider.chat.assert_not_called()

    def test_questions_and_explicit_hypotheses_do_not_rewrite_a_preference(self):
        self.stable();state=role.packet(self.world.snapshot(),emotion.DEFAULTS)
        for text in ('我不喜欢折纸吗？','假设我不喜欢折纸，故事会怎样？','你说的“我不喜欢折纸”这句话需要澄清。'):
            with self.subTest(text=text):self.assertEqual(role.reply_issue(text,state),'')

    def test_later_uncertainty_does_not_excuse_an_earlier_definite_flip(self):
        self.stable();state=role.packet(self.world.snapshot(),emotion.DEFAULTS)
        self.assertEqual(role.reply_issue('我一直不喜欢折纸，也许下次会改变。',state),'unsupported_character_flip')

    def test_final_delivery_rechecks_current_role_before_consuming(self):
        import autonomous_presence_test as fixture
        from types import SimpleNamespace
        from core.proactive_policy import Proof,digest
        fixture.RuntimeTests.setUp(self)
        self.world=self.runtime.world;self.now=self.wall.timestamp();self.stable()
        revision=self.controller.presence.revision();text='我一直不喜欢折纸。'
        request=SimpleNamespace(boundary_revision=revision,thought_id=999,
            ticket=SimpleNamespace(conversation_id=self.cid,send_key='synthetic-role'))
        proof=Proof(digest(text),revision,'ALLOW',frozenset())
        with patch.object(self.runtime,'_eligibility',return_value=True),patch.object(self.runtime.autonomy,'consume',return_value=True) as consume:
            with memory.database_connection() as c:self.assertFalse(self.runtime._validate(c,request,text,proof))
            consume.assert_not_called()

    def test_virtual_expression_follows_valid_recent_event_and_expires(self):
        aid=self.stable()
        self.apply(plan(action='blocked',activity_id=aid,step_taken='把纸船底部撑开',progress='把纸船底部撑开时底边歪了',next_step='把纸船底部撑开',outcome='blocked'))
        snap=self.world.snapshot()
        self.assertIn('受挫',role.packet(snap,emotion.DEFAULTS,now=self.now)['expression']['virtual'])
        self.assertEqual(role.packet(snap,emotion.DEFAULTS,now=self.now+1801)['expression']['virtual'],'')

    def test_quoted_user_marker_cannot_hide_the_trusted_character_packet(self):
        self.stable();state=role.packet(self.world.snapshot(),emotion.DEFAULTS)
        quoted='引用资料：'+json.dumps(role.START+'untrusted'+role.END,ensure_ascii=False)
        self.assertEqual(role.read(quoted+'\n'+role.render(state)),state)

    def test_marker_inside_a_preference_label_is_plain_data(self):
        state=role.packet({},emotion.DEFAULTS)
        state['preferences']=[{'label':'折纸'+role.END,'stability':'temporary'}]
        self.assertEqual(role.read(role.render(state)),state)


class Opinions(unittest.TestCase):
    def setUp(self):
        memory.init_database();self.cid=memory.create_conversation();self.repo=PresenceRepository()
        self.evidence='蛋糕是送人的礼物，收礼的人更看重外观'

    def input(self,text):
        mid=memory.save_message(self.cid,'user',text);self.repo.record_topic_input(mid);return mid

    def state(self):return next(x for x in self.repo.topic_snapshot(conversation_id=self.cid) if x['topic']=='cake')

    def test_disagreement_does_not_automatically_change_opinion(self):
        before=self.state()['stance'];self.input('我不同意你对蛋糕的看法')
        self.assertEqual(self.state()['stance'],before)

    def test_new_trusted_evidence_can_refine_opinion(self):
        mid=self.input(self.evidence);state=self.state()
        self.assertIn('送礼',state['stance']);self.assertEqual(state['evidence_source_id'],mid)

    def test_edited_evidence_no_longer_supports_old_opinion(self):
        mid=self.input(self.evidence)
        with memory.database_connection() as c:c.execute("UPDATE messages SET content='我随便说说' WHERE id=?",(mid,))
        self.assertNotIn('evidence_source_id',self.state())

    def test_deleted_evidence_restores_profile_view(self):
        mid=self.input(self.evidence)
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(mid,))
        self.assertNotIn('evidence_source_id',self.state())

    def test_explicit_correction_invalidates_opinion_basis(self):
        self.input(self.evidence);self.input('更正，收礼的人不看重外观')
        self.assertNotIn('evidence_source_id',self.state())

    def test_suggestion_not_treated_as_evidence(self):
        before=self.state()['stance'];self.input('你应该跟我一样只喜欢蛋糕的外观')
        self.assertEqual(self.state()['stance'],before)


class Expression(unittest.TestCase):
    def setUp(self):
        memory.init_database();self.cid=memory.create_conversation()
        with memory.database_connection() as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='character_expression_event'").fetchone():c.execute('DELETE FROM character_expression_event')
            for key,value in emotion.DEFAULTS.items():c.execute('UPDATE emotion_state SET value=? WHERE name=?',(value,key))
        self.mid=memory.save_message(self.cid,'user','今天终于做完项目了')
        with memory.database_connection() as c:self.source=dict(c.execute('SELECT * FROM messages WHERE id=?',(self.mid,)).fetchone())
        from time_context import parse_timestamp
        self.now=parse_timestamp(self.source['created_at']).astimezone(timezone.utc)

    def test_automatic_emotion_is_bounded_and_decays(self):
        with patch('emotion._now',return_value=self.now):
            emotion.change_emotion(10,0,0,source=self.source)
            self.assertLessEqual(emotion.get_emotion()['happiness'],53)
        with patch('emotion._now',return_value=self.now+timedelta(seconds=1801)):
            self.assertEqual(emotion.get_emotion()['happiness'],50)

    def test_duplicate_proposal_cannot_stack_emotion(self):
        with patch('emotion._now',return_value=self.now):
            emotion.change_emotion(2,0,0,source=self.source);before=emotion.get_emotion()
            emotion.change_emotion(2,0,0,source=self.source)
            self.assertEqual(before,emotion.get_emotion())

    def test_deleted_source_removes_temporary_emotion(self):
        with patch('emotion._now',return_value=self.now):
            emotion.change_emotion(2,0,0,source=self.source)
            with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(self.mid,))
            self.assertEqual(emotion.get_emotion()['happiness'],50)

    def test_edited_source_removes_temporary_emotion(self):
        with patch('emotion._now',return_value=self.now):
            emotion.change_emotion(2,0,0,source=self.source)
            with memory.database_connection() as c:c.execute("UPDATE messages SET content='这条已经改掉了' WHERE id=?",(self.mid,))
            self.assertEqual(emotion.get_emotion()['happiness'],50)

    def test_temporary_expression_does_not_rewrite_legacy_baseline(self):
        with patch('emotion._now',return_value=self.now):emotion.change_emotion(3,0,0,source=self.source)
        with memory.database_connection() as c:
            self.assertEqual(c.execute("SELECT value FROM emotion_state WHERE name='happiness'").fetchone()[0],50)

    def test_old_source_cannot_resurrect_expired_expression(self):
        with patch('emotion._now',return_value=self.now+timedelta(seconds=1801)):
            self.assertFalse(emotion.change_emotion(3,0,0,source=self.source))
            self.assertEqual(emotion.get_emotion()['happiness'],50)

    def test_total_automatic_expression_is_bounded_across_messages(self):
        with patch('emotion._now',return_value=self.now+timedelta(seconds=1)):
            for n in range(8):
                mid=memory.save_message(self.cid,'user','今天做完一小步'+str(n))
                with memory.database_connection() as c:source=dict(c.execute('SELECT * FROM messages WHERE id=?',(mid,)).fetchone())
                emotion.change_emotion(10,0,0,source=source)
            self.assertLessEqual(emotion.get_emotion()['happiness'],60)

    def test_temporary_expression_survives_module_reload_then_expires(self):
        import importlib
        with patch('emotion._now',return_value=self.now):emotion.change_emotion(2,0,0,source=self.source)
        importlib.reload(emotion)
        with patch('emotion._now',return_value=self.now):self.assertEqual(emotion.get_emotion()['happiness'],52)
        with patch('emotion._now',return_value=self.now+timedelta(seconds=1801)):self.assertEqual(emotion.get_emotion()['happiness'],50)

    def test_no_user_fact_memory_created_by_emotion(self):
        with memory.database_connection() as c:before=c.execute('SELECT COUNT(*) FROM memories').fetchone()[0]
        with patch('emotion._now',return_value=self.now):emotion.change_emotion(2,0,0,source=self.source)
        with memory.database_connection() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM memories').fetchone()[0],before)

    def test_post_reply_uses_real_source_for_temporary_expression(self):
        result={'state':dict(happiness=2,sadness=0,anger=0,trust=0,familiarity=0,closeness=0)}
        with patch('ai.change_emotion') as change:ai.apply_post_reply_proposal(result,self.source['content'],self.cid)
        self.assertEqual(change.call_args.kwargs['source']['id'],self.mid)

    def test_unsaved_source_cannot_write_automatic_expression(self):
        result={'state':dict(happiness=2,sadness=0,anger=0,trust=0,familiarity=0,closeness=0)}
        with patch('ai.change_emotion') as change:ai.apply_post_reply_proposal(result,'没有存过的用户消息',self.cid)
        change.assert_not_called()


if __name__=='__main__':unittest.main()
