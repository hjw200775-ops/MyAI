"""Offline replay of observed local-model repeated-question defects."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import ai
from core.dialogue_context import exchange_issue


def history(query='我已经回答过口味了，接着刚才聊就行，不用再问一遍。'):
    return [
        {'role': 'user', 'content': '我打算周末学做蛋糕，想先试试海绵蛋糕。'},
        {'role': 'assistant', 'content': '你更喜欢什么口味？'},
        {'role': 'user', 'content': '我更喜欢清淡一点的口味。'},
        {'role': 'assistant', 'content': '那可以围绕清淡口味接着聊。'},
        {'role': 'user', 'content': query},
    ]


class AnsweredQuestionTests(unittest.TestCase):
    def test_dont_repeat_is_not_permission_to_repeat(self):
        for query in ('不用再问一遍。', '不要再问一次。', '别重复一下我的口味。',
                      '不必原样重复。', '我已经回答过，不需要再问一遍。', '我不想再问一遍。'):
            with self.subTest(query=query):
                self.assertEqual(exchange_issue('你更喜欢什么口味？', history(query)), 'repeated_question')

    def test_reported_ollama_paraphrase_does_not_reconfirm_old_information(self):
        candidate = '明白了，那就按清淡口味来规划。不过话说回来，你之前提过周末想动手做吗？如果周末有空，正好可以把这个清淡的配方给试试？'
        self.assertEqual(exchange_issue(candidate, history()), 'repeated_question')

    def test_explicit_positive_repeat_still_allowed(self):
        for query in ('刚才的问题再问一遍。', '不用解释，原样重复刚才的问题。'):
            with self.subTest(query=query):
                self.assertEqual(exchange_issue('你更喜欢什么口味？', history(query)), '')

    def test_new_related_detail_question_remains_allowed(self):
        self.assertEqual(exchange_issue('你准备使用圆模还是纸杯模？', history()), '')
        self.assertEqual(exchange_issue('你之前提过的小店有地址吗？', history()), '')

    def test_user_can_explicitly_ask_for_confirmation_of_previous_words(self):
        self.assertEqual(exchange_issue('你之前提过周末想动手做吗？',
            history('请把刚才的问题再问一遍，我想确认自己有没有说清楚。')), '')

    def test_known_plan_time_not_reasked_when_action_is_explicit(self):
        self.assertEqual(exchange_issue('你打算什么时候做蛋糕？', history('接着刚才聊吧。')), 'answered_plan_question')

    def test_known_plan_rule_generalizes_to_another_action_and_time(self):
        rows = [{'role': 'user', 'content': '我准备明天整理书架。'}]
        self.assertEqual(exchange_issue('你准备哪天整理书架？', rows), 'answered_plan_question')

    def test_different_action_and_repeated_future_occurrence_remain_open(self):
        for text in ('你打算什么时候买烤箱？', '你打算什么时候再做蛋糕？'):
            with self.subTest(text=text):
                self.assertEqual(exchange_issue(text, history('接着刚才聊吧。')), '')

    def test_unknown_hypothetical_and_cancelled_plans_are_not_known_answers(self):
        for plan in ('如果我打算周末做蛋糕呢？', '我可能周末做蛋糕。', '我不知道什么时候做蛋糕。'):
            with self.subTest(plan=plan):
                self.assertEqual(exchange_issue('你打算什么时候做蛋糕？', [{'role':'user','content':plan}]), '')
        self.assertEqual(exchange_issue('你打算什么时候做蛋糕？', [
            {'role':'user','content':'我打算周末做蛋糕。'},
            {'role':'user','content':'我不做蛋糕了。'}]), '')

    def test_plan_questions_do_not_claim_the_plan_has_completed(self):
        self.assertEqual(exchange_issue('周末的安排先留着，具体配方可以慢慢选。', history()), '')

    def test_hypothesis_scope_across_clauses_is_not_a_real_plan(self):
        rows = [{'role':'user','content':'假设一下，我打算周末做蛋糕。'}]
        self.assertEqual(exchange_issue('你打算什么时候做蛋糕？', rows), '')

    def test_explicit_rescheduling_leaves_time_open(self):
        for change in ('先改期，时间还没定。', '计划变了，重新安排时间吧。'):
            with self.subTest(change=change):
                self.assertEqual(exchange_issue('你打算什么时候做蛋糕？', history(change)), '')

    def test_only_assistant_plan_is_not_a_user_answer(self):
        rows = [{'role':'assistant','content':'我打算周末做蛋糕。'},
                {'role':'user','content':'接着说吧。'}]
        self.assertEqual(exchange_issue('你打算什么时候做蛋糕？', rows), '')

    def test_old_plan_outside_bounded_history_is_not_assumed_known(self):
        rows = [{'role':'user','content':'我打算周末做蛋糕。'}] + [
            {'role':'assistant' if i % 2 else 'user','content':'聊一聊新的话题。'} for i in range(8)]
        self.assertEqual(exchange_issue('你打算什么时候做蛋糕？', rows), '')

    def test_proactive_reask_uses_same_local_floor_without_review_call(self):
        from core.proactive_policy import validate
        import threading
        provider = unittest.mock.Mock()
        proof = validate(provider, '你打算什么时候做蛋糕？', 0, (),
                         {'kind':'reminder', 'history':history('接着刚才聊吧。')},
                         threading.Event(), autonomous=True)
        self.assertEqual(proof.decision, 'DENY')
        provider.chat.assert_not_called()

    def test_observed_bad_candidate_is_regenerated_with_same_provider_and_history(self):
        provider = SimpleNamespace(config=SimpleNamespace(provider='ollama', model='qwen3.5:2b'))
        messages = [{'role':'system','content':'你是小悠。边界仍有效。'}, *history()]
        bad = '你之前提过周末想动手做吗？'
        good = '那就沿着清淡口味聊，周末的计划先保留，配方还可以慢慢选。'
        with ai.text_provider_scope(provider), patch('ai._followup_quality', return_value=''), \
                patch('ai._llm_chat', side_effect=[bad, json.dumps({'text':good}, ensure_ascii=False)]) as call:
            self.assertEqual(ai._text_reply(messages), good)
            self.assertEqual(call.call_count, 2)
            retry = call.call_args_list[1].args[0]
            for row in history():
                self.assertIn(row, retry)
            self.assertIn('边界仍有效', retry[0]['content'])
            self.assertIn('已提供', retry[0]['content'])

    def test_persistent_reask_fails_without_canned_replacement(self):
        provider = SimpleNamespace(config=SimpleNamespace(provider='ollama', model='qwen3.5:2b'))
        bad = '你之前提过周末想动手做吗？'
        with ai.text_provider_scope(provider), patch('ai._followup_quality', return_value=''), \
                patch('ai._llm_chat', side_effect=[bad, json.dumps({'text':bad}, ensure_ascii=False)]) as call:
            with self.assertRaises(ai.ReplyQualityError):
                ai._text_reply([{'role':'system','content':'你是小悠。'}, *history()])
            self.assertEqual(call.call_count, 2)


class ControllerReaskTests(unittest.TestCase):
    def setUp(self):
        import presence_a_test as fixture
        fixture.SliceA.setUp(self)

    def test_failed_reask_not_persisted_or_analyzed_and_fresh_reply_commits_once(self):
        import memory
        for row in history()[:-1]:
            memory.save_message(self.cid, row['role'], row['content'])
        before = len(memory.load_message_records(self.cid))
        self.model.side_effect = lambda cid, *_: ai._text_reply([
            {'role':'system','content':'你是小悠。'}, *memory.load_message_records(cid)], cid)
        bad = '你之前提过周末想动手做吗？'
        good = '那就保留清淡口味的方向，配方还可以慢慢选。'
        with patch('ai._followup_quality', return_value=''), patch('ai._llm_chat', side_effect=[
                bad, json.dumps({'text':bad}), good]):
            self.controller.send(history()[-1]['content'])
            self.jobs.run()
            event = self.controller.poll().replies[0]
            self.assertFalse(event.persisted)
            self.assertEqual(len(memory.load_message_records(self.cid)), before + 1)
            self.assertEqual(len(self.jobs.jobs), 0)
            self.analysis.assert_not_called()
            self.controller.send('接着这个方向聊吧。')
            self.jobs.run()
            event = self.controller.poll().replies[0]
            self.assertTrue(event.persisted)
            self.assertEqual(event.reply, good)
            self.controller.poll()
            rows = memory.load_message_records(self.cid)
            self.assertEqual(sum(r['content'] == good for r in rows), 1)
            self.assertFalse(any(r['content'] == bad for r in rows))


if __name__ == '__main__':
    unittest.main()
