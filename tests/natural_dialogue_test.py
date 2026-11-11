"""V1.7.2 context/routing regressions. These do not grade real model prose."""
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ai
import memory
import virtual_world_test as world_fixtures
from context import ContextBuilder
from core.dialogue_context import (frame_for, mood_note, memory_notes, world_notes,
                                   topic_notes, proactive_reason, text_of)
from core.presence import classify_all


def turns(assistant,user):
    return [dict(id=1,role='assistant',content=assistant),dict(id=2,role='user',content=user)]


class FrameTests(unittest.TestCase):
    def test_choice_answer_continues_same_question(self):
        frame = frame_for(turns('你更喜欢整齐还是自由的节奏？','我更喜欢自由一点的'))
        self.assertEqual(frame.mode,'answer')
        self.assertTrue(frame.follows)
        self.assertIn('不再把相同选择',frame.render())

    def test_then_what_uses_actual_previous_expression(self):
        frame = frame_for(turns('我试了一个雨声片段。','然后呢'))
        self.assertEqual(frame.mode,'continue')
        self.assertEqual(frame.anchor_id,1)
        self.assertIn('雨声片段',frame.render())

    def test_short_ack_without_question_can_end(self):
        frame = frame_for(turns('那个问题这样就解决了。','好的'))
        self.assertEqual(frame.mode,'ack')
        self.assertFalse(frame.follows)
        self.assertIn('允许就此停住',frame.render())

    def test_ack_to_invitation_is_an_answer(self):
        self.assertEqual(frame_for(turns('要不要听听我刚想到的节奏？','好呀')).mode,'answer')

    def test_thanks_does_not_become_another_question(self):
        self.assertEqual(frame_for(turns('还有什么想问的吗？','谢谢你')).mode,'ack')

    def test_disagreement_does_not_imply_forced_agreement(self):
        frame = frame_for(turns('我觉得整齐更舒服。','我不这么觉得'))
        self.assertEqual(frame.mode,'disagree')
        self.assertIn('事实有误就纠正',frame.render())

    def test_explicit_topic_change_drops_old_anchor(self):
        frame = frame_for(turns('要不要继续聊旋律？','换个话题，聊聊星星'))
        self.assertEqual(frame.mode,'change')
        self.assertEqual(frame.query_context,frame.query)
        self.assertNotIn('要不要继续',frame.render())

    def test_specific_task_overrides_old_question(self):
        frame = frame_for(turns('你喜欢哪个口味？','详细解释 Python 生成器'))
        self.assertEqual(frame.mode,'task')
        self.assertIn('不为了口语感缩短必要内容',frame.render())

    def test_emotional_share_is_not_forced_into_old_choice(self):
        self.assertEqual(frame_for(turns('喜欢什么音乐？','今天好累')).mode,'share')

    def test_new_question_is_not_mistaken_for_an_answer(self):
        self.assertEqual(frame_for(turns('喜欢什么音乐？','你喜欢猫吗？')).mode,'chat')

    def test_new_personal_event_is_not_mistaken_for_an_answer(self):
        self.assertEqual(frame_for(turns('喜欢什么音乐？','我刚买了新键盘')).mode,'chat')

    def test_return_question_keeps_the_current_subject(self):
        frame = frame_for(turns('我对这个节奏还拿不准。','你怎么看'))
        self.assertEqual(frame.mode,'continue')
        self.assertIn('这个节奏',frame.query_context)

    def test_no_previous_assistant_means_no_invented_anchor(self):
        frame = frame_for([dict(role='user',content='然后呢')])
        self.assertFalse(frame.follows)
        self.assertEqual(frame.anchor,'')

    def test_no_new_user_turn_means_no_invented_answer(self):
        frame = frame_for(turns('你觉得呢？','好呀')+[dict(role='assistant',content='那我说说。')])
        self.assertEqual(frame.query,'')

    def test_multimodal_text_is_used_without_copying_image_payload(self):
        history = [dict(role='user',content=[{'type':'text','text':'帮我分析这张图'},
                                            {'type':'image_path','path':'private-file-sentinel'}])]
        frame = frame_for(history)
        self.assertEqual(frame.query,'帮我分析这张图')
        self.assertNotIn('private-file-sentinel',frame.render())


class NotesTests(unittest.TestCase):
    def test_emotion_is_qualitative_and_numbers_remain_outside_prompt(self):
        note = mood_note({'happiness':73.25,'sadness':10,'anger':5})
        self.assertIn('轻快',note)
        self.assertNotIn('73',note)

    def test_sadness_and_anger_have_distinct_expression_guidance(self):
        self.assertIn('低落',mood_note(dict(happiness=20,sadness=65,anger=10)))
        self.assertIn('尊重用户',mood_note(dict(happiness=20,sadness=10,anger=65)))

    def test_relevant_memory_and_identity_are_retained(self):
        data = [(1,'用户叫阿明','identity',None,None),(2,'用户喜欢自由节奏','interest',None,None),
                (3,'用户上周买了一把伞','other',None,None)]
        note = memory_notes(data,'聊聊自由节奏')
        self.assertIn('阿明',note)
        self.assertIn('自由节奏',note)
        self.assertNotIn('买了一把伞',note)

    def test_memory_prompt_is_bounded(self):
        note = memory_notes([(i,'资料'+str(i)+'长'*1000,'other',None,None) for i in range(30)])
        self.assertLess(len(note),2700)
        self.assertNotIn('资料29',note)

    def test_generic_recall_question_still_retrieves_preferences(self):
        data = [(1,'用户叫阿明','identity',None,None),(2,'用户喜欢收集邮票','interest',None,None)]
        self.assertIn('收集邮票',memory_notes(data,'你还记得我喜欢什么吗？'))

    def test_return_question_is_not_a_request_for_unrelated_life(self):
        snapshot = dict(activities=[],interests=[],events=[dict(id=1,activity_id=None,
            progress='构思节奏',thought='雨滴不均匀',question='自由还是整齐',shared_send_key=None)])
        self.assertEqual(world_notes(snapshot,'你呢'),'')

    def test_topic_note_does_not_expose_source_ids_or_stages(self):
        note = topic_notes([dict(stance='更喜欢自由节奏',reason='喜欢变化',source_ref='secret-reference',stage=882)],'自由节奏')
        self.assertIn('自由节奏',note)
        self.assertNotIn('secret-reference',note)
        self.assertNotIn('882',note)

    def test_unrelated_profile_opinion_is_not_inserted(self):
        self.assertEqual(topic_notes([dict(stance='喜欢蛋糕',reason='重视口味')],'解释 Python'), '')

    def test_proactive_reason_has_concrete_content_without_bookkeeping(self):
        note = proactive_reason(dict(kind='virtual_world_share',basis=json.dumps(dict(
            virtual_event_id=98765,progress='尝试了一个新的节奏',thought='雨声并不完全均匀',question='更喜欢哪种节奏？'))))
        self.assertIn('雨声并不完全均匀',note)
        self.assertNotIn('98765',note)
        self.assertNotIn('virtual_event_id',note)

    def test_malformed_world_reason_requests_silence(self):
        note = proactive_reason(dict(kind='virtual_world_share',basis='not valid json'))
        self.assertIn('保持沉默',note)


class ContextIntegrationTests(unittest.TestCase):
    setUp = world_fixtures.WorldTests.setUp
    advance = world_fixtures.WorldTests.advance
    start = world_fixtures.WorldTests.start
    finish = world_fixtures.WorldTests.finish
    sent = world_fixtures.WorldTests.sent
    user = world_fixtures.WorldTests.user
    greet = world_fixtures.WorldTests.greet
    plan = world_fixtures.WorldTests.plan

    def prompt(self):
        return ContextBuilder().build_messages(self.controller.conversation_id)[0]['content']

    def test_ordinary_prompt_uses_relevant_world_notes_without_raw_json(self):
        self.plan(share=False)
        self.user('你刚才在想什么？')
        prompt = self.prompt()
        self.assertIn('疏密不均',prompt)
        self.assertIn('还没跟用户分享过',prompt)
        for marker in ('"shared_send_key"','"next_due"','"revision"','"activity_id"','"drive"','"receptivity"'):
            self.assertNotIn(marker,prompt)
        self.assertNotIn('信任：50.0',prompt)
        self.assertNotIn('开心：50.0',prompt)

    def test_detailed_task_does_not_get_unrelated_world_dump(self):
        self.plan(share=False)
        self.user('详细解释 Python 生成器，并给我完整代码')
        prompt = self.prompt()
        self.assertIn('不为了口语感缩短必要内容',prompt)
        self.assertNotIn('构思一段雨声旋律',prompt)
        self.assertNotIn('疏密不均',prompt)

    def test_your_solution_does_not_mean_your_virtual_life(self):
        self.plan(share=False)
        self.user('说说你的 Python 解法')
        self.assertNotIn('疏密不均',self.prompt())

    def test_topic_change_is_not_pulled_back_to_own_activity(self):
        self.plan(share=False)
        self.user('换个话题，聊聊天文学')
        prompt = self.prompt()
        self.assertIn('接住当前的新话题',prompt)
        self.assertNotIn('疏密不均',prompt)

    def test_ordinary_continuation_keeps_the_shared_life_source(self):
        self.plan()
        self.advance(6*3600)
        self.start()
        self.finish()
        self.user('那就先这样，我在这边陪你待一会儿。')
        prompt=self.prompt()
        self.assertIn('疏密不均',prompt)
        self.assertIn('已经跟用户分享过',prompt)
    def test_a_new_question_does_not_borrow_the_shared_life_source(self):
        self.plan()
        self.advance(6*3600)
        self.start()
        self.finish()
        self.user('你会下棋吗？')
        self.assertNotIn('疏密不均',self.prompt())
    def test_actual_shared_event_is_the_reply_anchor(self):
        self.plan()
        self.advance(6*3600)
        self.start()
        self.finish()
        self.user('我更喜欢自由一点的')
        prompt = self.prompt()
        self.assertIn('用户正在回答你刚才的问题',prompt)
        self.assertIn('已经跟用户分享过',prompt)
        self.assertIn('疏密不均',prompt)

    def test_old_shared_event_is_retrieved_after_newer_private_events(self):
        self.plan()
        self.advance(6*3600)
        self.start()
        self.finish()
        with memory.database_connection() as c:
            for i in range(12):
                c.execute('''INSERT INTO virtual_event
                    (activity_id,origin_cid,source,source_digest,kind,progress,thought,question,created,wants_share)
                    VALUES(NULL,?,NULL,'','reflect',?,?,'',?,0)''',
                    (self.cid,'无关新进展'+str(i),'无关新念头'+str(i),self.wall.timestamp()))
        self.user('随便')
        prompt = self.prompt()
        self.assertIn('试了一个新的节奏组合',prompt)
        self.assertNotIn('无关新进展',prompt)

    def test_another_chat_has_no_previous_reply_anchor(self):
        self.plan(share=False)
        memory.save_message(self.cid,'assistant','专属另一个聊天的锚点')
        self.controller.new_conversation()
        self.user('然后呢')
        prompt = self.prompt()
        self.assertNotIn('专属另一个聊天的锚点',prompt)
        self.assertNotIn('顺着你已经提出',prompt)

    def test_deleted_assistant_message_does_not_leave_a_stale_thread(self):
        memory.save_message(self.cid,'assistant','已经删除的特殊锚点')
        self.user('然后呢')
        with memory.database_connection() as c:
            c.execute("DELETE FROM messages WHERE role='assistant'")
        self.assertNotIn('已经删除的特殊锚点',self.prompt())

    def test_edited_source_removes_derived_life_from_dialogue_notes(self):
        self.plan(source=True,share=False)
        with memory.database_connection() as c:
            c.execute("UPDATE messages SET content='换了一件事' WHERE role='user'")
        self.user('你在做什么？')
        self.assertNotIn('疏密不均',self.prompt())

    def test_building_reply_notes_does_not_mutate_world_or_receipts(self):
        self.plan(share=False)
        self.user('你在做什么？')
        before = self.runtime.world.snapshot()
        count = self.sent()
        for _ in range(3):
            self.prompt()
        self.assertEqual(before,self.runtime.world.snapshot())
        self.assertEqual(count,self.sent())

    def test_reply_uses_one_provider_call_and_keeps_returned_text_intact(self):
        memory.save_message(self.cid,'assistant','我试了一个雨声片段。')
        self.user('然后呢')
        answer = '后来我把停顿拉长了一点。\n雨滴落下的感觉更明显了。'
        with patch('ai._llm_chat',return_value=answer) as call:
            result = ai.prepare_reply(self.cid,self.controller.presence.revision())
        self.assertEqual(result,answer)
        self.assertEqual(call.call_count,1)
        self.assertIn('雨声片段',call.call_args.args[0][0]['content'])

    def test_long_task_reply_is_not_truncated_or_rewritten(self):
        self.user('详细解释 Python 生成器，给我完整代码')
        answer = '解释\n'+('print("example")\n'*200)
        with patch('ai._llm_chat',return_value=answer):
            self.assertEqual(ai.prepare_reply(self.cid,self.controller.presence.revision()),answer.strip())

    def test_optional_world_storage_failure_does_not_break_chat(self):
        self.plan(share=False)
        self.user('你在做什么？')
        with patch('core.virtual_world.VirtualWorld.read',side_effect=ValueError('synthetic unavailable')):
            self.assertIn('角色身份',self.prompt())

    def test_proactive_expression_prompt_has_notes_while_planner_keeps_evidence(self):
        self.plan()
        planner = next(call for call in self.model.calls if '虚拟世界规划器' in call[0]['content'])
        self.assertIn('【虚拟世界的已记录事实】',planner[0]['content'])
        self.advance(6*3600)
        self.start()
        self.finish()
        expression = next(call for call in reversed(self.model.calls) if '【这次主动表达的缘由】' in call[0]['content'])
        self.assertIn('一到三句',expression[0]['content'])
        self.assertIn('疏密不均',expression[0]['content'])
        for key in ('"next_due"','"shared_send_key"','"drive"','"source_ref"','virtual_world_share'):
            self.assertNotIn(key,expression[0]['content'])

    def test_boundary_prompt_is_readable_and_validator_keeps_original_evidence(self):
        self.controller.presence.accept('别主动聊蛋糕')
        self.user('我们聊聊蛋糕口味')
        policy = self.controller.presence.reply_policy(memory.load_message_records(self.cid)[-1]['id'])
        messages = ContextBuilder().build_messages(self.cid)
        ai.add_boundary_prompt(messages,policy)
        self.assertIn('用户设定的交流边界',messages[0]['content'])
        self.assertNotIn('source_message_id',messages[0]['content'])
        with patch('ai._llm_chat',return_value=json.dumps(dict(decision='ALLOW',boundary_ids=[],evidence='synthetic'))) as call:
            ai.validate_scoped_reply('口味可以各有偏好。',policy)
        evidence = json.loads(call.call_args.args[0][1]['content'])
        self.assertEqual(evidence['source_message_id'],policy.source_id)
        self.assertEqual(evidence['boundaries'],[list(row) for row in policy.boundaries])

    def test_explicit_switch_never_revokes_persistent_topic_ban(self):
        self.controller.presence.accept('以后不要聊蛋糕')
        mid = self.user('换个话题，聊聊蛋糕')
        self.assertFalse(self.controller.presence.can_generate(mid))
        with self.controller.presence.connection() as c:
            self.assertTrue(any(row['topic']=='cake' and row['level']=='long_term'
                                for row in self.controller.presence.blocked_topics(c)))


class SwitchControlTests(unittest.TestCase):
    def test_explicit_positive_new_topic_is_normal_input(self):
        self.assertEqual(classify_all('换个话题，聊聊音乐'),())

    def test_bare_ambiguous_switch_remains_conservative(self):
        self.assertEqual(classify_all('换个话题')[0].topic,'unknown')

    def test_mixed_explicit_controls_are_never_ignored(self):
        for text,kind in (('换个话题，聊聊我很忙','busy'),('换个话题，聊聊关闭主动','disable'),
                          ('换个话题，聊聊音乐，两个小时别打扰我','mute'),('换个话题，聊聊停止回复','stop')):
            with self.subTest(text=text):
                self.assertIn(kind,{control.kind for control in classify_all(text)})


if __name__=='__main__':
    unittest.main()
