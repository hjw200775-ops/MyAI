"""Observable exchange contracts; synthetic providers do not grade model naturalness."""
import json
import threading
import unittest
from unittest.mock import patch
import ai
from core import dialogue_context as dc
from core.autonomous_presence import build_messages
from core.proactive_policy import validate


def history(query='爵士吧，尤其喜欢钢琴三重奏。'):
    return [{'role':'assistant','content':'你喜欢什么音乐？'},
            {'role':'user','content':query}]


class Exchange(unittest.TestCase):
    def issue(self,text,rows=None,**kwargs):
        return dc.exchange_issue(text,history() if rows is None else rows,**kwargs)

    def test_answered_question_not_reasked_in_chat_mode(self):
        self.assertEqual(dc.frame_for(history()).mode,'chat')
        self.assertEqual(self.issue('我也偏爱钢琴。你喜欢什么音乐？'),'repeated_question')

    def test_repeated_question_after_comma_is_not_hidden(self):
        self.assertEqual(self.issue('钢琴挺好听的，你喜欢什么音乐？'),'repeated_question')

    def test_new_related_followup_allowed(self):
        self.assertEqual(self.issue('钢琴三重奏的留白挺舒服。你偏爱现场版还是录音室版？'),'')

    def test_no_question_required(self):
        self.assertEqual(self.issue('我偏爱贝斯不太满的编排，钢琴的停顿更清楚。'),'')

    def test_empty_assent_on_substantive_share_rejected(self):
        self.assertEqual(self.issue('嗯嗯，确实呢。'),'empty_assent')

    def test_acknowledgment_can_end(self):
        self.assertEqual(self.issue('好呀。',[{'role':'user','content':'晚安'}]),'')

    def test_quiet_company_can_be_brief(self):
        self.assertEqual(self.issue('嗯，我在。',[{'role':'user','content':'陪我安静待一会儿'}]),'')

    def test_exact_user_parrot_rejected(self):
        self.assertEqual(self.issue('爵士吧，尤其喜欢钢琴三重奏。'),'user_parrot')

    def test_repeating_for_translation_is_allowed(self):
        self.assertEqual(self.issue('爵士吧。',[{'role':'user','content':'请原样重复：爵士吧。'}]),'')

    def test_requested_question_repeat_allowed(self):
        self.assertEqual(self.issue('你喜欢什么音乐？',history('刚才的问题再问一遍')),'')

    def test_emotion_share_frame(self):
        self.assertEqual(dc.frame_for(history('项目终于交了，累得不行。')).mode,'share')

    def test_emotion_ack_with_substance_allowed(self):
        self.assertEqual(self.issue('总算能喘口气了，不急着安排下一件。',history('项目终于交了，累得不行。')),'')

    def test_opinion_not_reversed_only_to_please(self):
        rows=[{'role':'assistant','content':'我更喜欢留白。'}, {'role':'user','content':'我不喜欢留白。'}]
        self.assertEqual(self.issue('你不喜欢，那我也不喜欢了。',rows),'unreasoned_agreement')

    def test_disagreement_with_reason_allowed(self):
        self.assertEqual(self.issue('我还是喜欢留白，停顿能让下一拍更清楚。',history('我不同意。')),'')

    def test_reasoned_correction_allowed(self):
        self.assertEqual(self.issue('你指出节奏会断，这点有道理，我会减少停顿。',history('我不同意，因为停顿太多会打断节奏。')),'')

    def test_explicit_switch_has_no_old_anchor(self):
        frame=dc.frame_for(history('换个话题，聊聊电影。'))
        self.assertEqual(frame.mode,'change')
        self.assertFalse(frame.follows)

    def test_retry_preserves_answer_and_actual_recent_focus(self):
        rows=[{'role':'system','content':'你是小悠。'},*history(),
              {'role':'assistant','content':'我偏爱留白。'}, {'role':'user','content':'为什么呢？'}]
        with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=['你喜欢什么音乐？',json.dumps({'text':'停顿让下一拍有期待。'})]) as call:
            self.assertEqual(ai._text_reply(rows),'停顿让下一拍有期待。')
        self.assertIn(history()[1],call.call_args_list[1].args[0])

    def test_chat_mode_bad_answer_retries_without_saving_it(self):
        rows=[{'role':'system','content':'你是小悠。'},*history()]
        with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=['嗯嗯，确实呢。',json.dumps({'text':'我偏爱钢琴留白多一点的编排。'})]) as call:
            self.assertEqual(ai._text_reply(rows),'我偏爱钢琴留白多一点的编排。')
        self.assertEqual(call.call_count,2)

    def test_persistent_bad_chat_fails_closed(self):
        rows=[{'role':'system','content':'你是小悠。'},*history()]
        with patch('ai.get_default_provider',return_value=object()),patch('ai._followup_quality',return_value=''),patch(
                'ai._llm_chat',side_effect=['嗯嗯，确实呢。',json.dumps({'text':'嗯嗯，确实呢。'})]):
            with self.assertRaises(ai.ReplyQualityError):ai._text_reply(rows)

    def test_reminder_keeps_actual_history_and_role_view(self):
        thought={'kind':'reminder','basis':'两分钟后找我聊','due':0}
        messages=build_messages(thought,history=history(),memories=[],time_text='2026-10-27',state={},topic_state=[])
        self.assertIn(history()[1],messages)

    def test_proactive_cannot_reask_answered_question_even_if_reviewer_allows(self):
        source={'kind':'reminder','history':history(),'epistemic_records':[]}
        provider=unittest.mock.Mock()
        provider.chat.return_value=json.dumps({'decision':'ALLOW','topic_ids':[],'boundary_ids':[],'evidence':'ok'})
        proof=validate(provider,'你喜欢什么音乐？',0,(),source,threading.Event(),autonomous=True)
        self.assertEqual(proof.decision,'DENY')
        provider.chat.assert_not_called()

    def test_proactive_specific_new_question_still_reviewed(self):
        source={'kind':'reminder','history':history(),'epistemic_records':[]}
        provider=unittest.mock.Mock()
        provider.chat.return_value=json.dumps({'decision':'ALLOW','topic_ids':[],'boundary_ids':[],'evidence':'ok'})
        self.assertEqual(validate(provider,'你偏爱现场版还是录音室版？',0,(),source,threading.Event(),autonomous=True).decision,'ALLOW')
        provider.chat.assert_called_once()

    def test_proactive_current_opinion_survives_reminder_special_prompt(self):
        thought={'kind':'reminder','basis':'两分钟后找我聊','due':0}
        messages=build_messages(thought,history=history(),memories=[],time_text='2026-10-27',state={},
            topic_state=[{'stance':'我偏爱爵士的留白','reason':'爵士的停顿更有期待'}])
        self.assertIn('我偏爱爵士的留白',messages[0]['content'])

    def test_image_history_not_exposed_to_proactive_text(self):
        messages=build_messages({'kind':'reminder','basis':'来找我聊','due':0},
            history=[{'role':'user','content':'PRIVATE_IMAGE_CAPTION','image_path':'synthetic.png'}],
            memories=[],time_text='2026-10-27',state={},topic_state=[])
        self.assertNotIn('PRIVATE_IMAGE_CAPTION',str(messages))

    def test_legacy_proactive_path_uses_same_question_guard(self):
        provider=unittest.mock.Mock()
        proof=validate(provider,'你喜欢什么音乐？',0,(),'我喜欢爵士',threading.Event(),history=history())
        self.assertEqual(proof.decision,'DENY')
        provider.chat.assert_not_called()

    def test_old_user_task_does_not_exempt_proactive_repeated_question(self):
        provider=unittest.mock.Mock()
        source={'kind':'reminder','history':history('帮我写一个爵士风格的故事。')}
        proof=validate(provider,'你喜欢什么音乐？',0,(),source,threading.Event(),autonomous=True)
        self.assertEqual(proof.decision,'DENY')
        provider.chat.assert_not_called()

    def test_plan_boundary_still_denies_natural_but_invented_completion(self):
        from core.epistemic import records_for_history
        rows=[{'role':'user','content':'我打算周末学做蛋糕。'}]
        source={'kind':'reminder','history':rows,'epistemic_records':records_for_history(rows)}
        provider=unittest.mock.Mock()
        self.assertEqual(validate(provider,'你已经做完蛋糕了。',0,(),source,threading.Event(),autonomous=True).decision,'DENY')
        provider.chat.assert_not_called()

    def test_clear_refusal_cannot_be_overruled_by_exchange_quality(self):
        provider=unittest.mock.Mock()
        proof=validate(provider,'蛋糕口味你更喜欢哪种？',0,(('b1','cake','hard','all'),),
                       {'kind':'reminder','history':history()},threading.Event(),autonomous=True)
        self.assertEqual(proof.decision,'DENY')
        provider.chat.assert_not_called()

    def test_limited_soft_switch_and_clear_refusal_keep_existing_gate(self):
        import memory
        from core.presence import PresenceRepository
        cid=memory.create_conversation();repo=PresenceRepository()
        def input(text):
            repo.accept(text);mid=memory.save_message(cid,'user',text);repo.record_topic_input(mid);return mid
        input('我们聊聊蛋糕')
        mid=input('哈哈，先不聊蛋糕啦，我想玩会儿');policy=repo.reply_policy(mid)
        self.assertTrue(policy.soft_text)
        self.assertIsNotNone(repo.commit_reply('v176-soft',mid,cid,policy.soft_text,policy.revision))
        self.assertFalse(repo.reply_policy(input('哈哈，先不聊蛋糕啦，我想玩会儿')).soft_text)
        input('以后不要主动问我蛋糕')
        self.assertFalse(repo.reply_policy(input('哈哈，先不聊蛋糕啦，我想玩会儿')).soft_text)

    def test_matching_startup_modules_import_offline(self):
        import gui
        from ui.controller import ChatController
        from core.autonomous_runtime import AutonomousCompanion
        self.assertTrue(callable(gui.run))
        self.assertTrue(callable(ChatController))
        self.assertTrue(callable(AutonomousCompanion))


if __name__=='__main__':unittest.main()
