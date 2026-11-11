import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import ai
from core.dialogue_context import asks_world, exchange_issue, world_notes
from core.epistemic import records_for_history, reply_issue
import presence_a_test as presence_fixture

PLAN = '我打算周末学做蛋糕，还没开始。'
BAD = '你已经做好蛋糕了。'
GOOD = '周末先做一个小份的，试起来更轻松。'


class FakeProvider:
    def __init__(self, *responses, provider='ollama', model='qwen3.5:2b'):
        self.config = SimpleNamespace(provider=provider, model=model)
        self.responses = iter(responses)
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        return next(self.responses)


def retry(text):
    return json.dumps({'text': text}, ensure_ascii=False)


def messages(query, system='你是小悠。'):
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': query}]


class ReplyRecovery(unittest.TestCase):
    setUp = presence_fixture.SliceA.setUp
    rows = presence_fixture.SliceA.rows

    def send(self, provider):
        with patch('ui.controller.get_default_provider', return_value=provider), patch(
                'ui.controller.prepare_reply', wraps=ai.prepare_reply), patch(
                'ai._followup_quality', return_value=''):
            self.assertTrue(self.controller.send(PLAN))
            self.jobs.run()
            self.assertEqual(len(self.rows('user')), 1)
            self.assertEqual(len(self.rows()), 0)
            event, = self.controller.poll().replies
            if event.persisted:
                self.jobs.run()
                self.controller.poll()
            return event

    def test_retry_commits_one_reply_and_runs_side_effects_once(self):
        provider = FakeProvider(BAD, retry(GOOD))
        with patch.object(self.repo, 'record_topic_input', wraps=self.repo.record_topic_input) as topic:
            event = self.send(provider)
        self.assertTrue(event.persisted)
        self.assertEqual([row['content'] for row in self.rows()], [GOOD])
        self.assertEqual(len(provider.calls), 2)
        for prompt in provider.calls:
            self.assertEqual(sum(m['content'] == PLAN for m in prompt), 1)
            self.assertFalse(any(BAD in m['content'] for m in prompt))
        self.assertIn('只承接已确认的用户信息', provider.calls[1][0]['content'])
        topic.assert_called_once()
        self.analysis.assert_called_once()
        self.apply.assert_called_once()

    def test_retry_exhaustion_never_commits_or_starts_analysis(self):
        provider = FakeProvider(BAD, retry(BAD))
        event = self.send(provider)
        self.assertFalse(event.persisted)
        self.assertIn('现实陈述', event.reply)
        self.assertNotIn(BAD, event.reply)
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(len(self.rows()), 0)
        self.analysis.assert_not_called()
        self.apply.assert_not_called()

    def test_normal_deepseek_path_saves_without_retry(self):
        provider = FakeProvider(GOOD, provider='deepseek', model='deepseek-chat')
        self.assertTrue(self.send(provider).persisted)
        self.assertEqual([row['content'] for row in self.rows()], [GOOD])
        self.assertEqual(len(provider.calls), 1)


class ReplyBoundaries(unittest.TestCase):
    def test_format_failure_is_distinct_and_bounded(self):
        provider = FakeProvider(BAD, '{"wrong":"秘密草稿"}')
        with ai.text_provider_scope(provider), self.assertRaises(ai.ReplyQualityError) as err:
            ai._text_reply(messages(PLAN))
        self.assertEqual(err.exception.reason, 'invalid_output')
        self.assertNotIn('秘密草稿', str(err.exception))
        self.assertEqual(len(provider.calls), 2)

    def test_cancelled_worker_does_not_retry_fact_failure(self):
        cancel = threading.Event()
        provider = FakeProvider(BAD)
        chat = provider.chat

        def cancel_during_generation(*args, **kwargs):
            cancel.set()
            return chat(*args, **kwargs)

        with patch.object(provider, 'chat', side_effect=cancel_during_generation), ai.text_provider_scope(
                provider, cancelled=cancel), self.assertRaises(ai.ReplyQualityError) as err:
            ai._text_reply(messages(PLAN))
        self.assertEqual(err.exception.reason, 'cancelled')
        self.assertEqual(len(provider.calls), 1)

    def test_stops_rephrased_flavor_question_but_allows_new_topic_detail(self):
        history = messages('我更喜欢清淡口味。')[1:] + messages('已经回答过口味了，不用再问一遍。')[1:]
        question = '那你喜欢偏甜一点还是没那么甜？'
        self.assertEqual(exchange_issue(question, history), 'repeated_question')
        self.assertEqual(exchange_issue(question.rstrip('？') + '呢。', history), 'repeated_question')
        self.assertEqual(exchange_issue('你准备先试哪种蛋糕？', history), '')
        self.assertEqual(exchange_issue('做的时候甜度怎么调？', history), '')
        self.assertEqual(reply_issue(question, records_for_history(history)), '')

    def test_explicit_conditional_preference_preserves_fact_boundary(self):
        history = messages('如果以后开店呢？')[1:]
        records = records_for_history(history)
        self.assertEqual(reply_issue('如果以后开店，你喜欢清淡口味的话，可以先试低糖款。', records), '')
        self.assertEqual(reply_issue('你喜欢清淡口味，所以先试低糖款。', records), 'unsupported_user_fact')
        self.assertEqual(reply_issue('如果以后开店，你已经开业了。', records), 'unsupported_user_fact')

    def test_world_query_missing_records_retries_without_inventing(self):
        query = '你最近虚拟生活在做什么？'
        self.assertTrue(asks_world(query))
        system = world_notes({}, query)
        self.assertIn('还没有具体的活动进展可以分享', system)
        for provider_name in ('deepseek', 'ollama'):
            for bad in ('我最近正在整理虚拟生活档案。', '我炖过食物。'):
                with self.subTest(provider=provider_name, body=bad):
                    good = '暂时没有新进展，我倒想试试炖菜。'
                    provider = FakeProvider(bad, retry(good), provider=provider_name)
                    with ai.text_provider_scope(provider), patch('ai._followup_quality', return_value=''):
                        self.assertEqual(ai._text_reply(messages(query, system)), good)
                    self.assertEqual(len(provider.calls), 2)

    def test_recorded_activity_can_be_expressed(self):
        query = '你最近虚拟生活在做什么？'
        system = world_notes({'events': [{'id': 1, 'progress': '我炖过食物。', 'thought': '想试试少放盐。'}]}, query)
        self.assertIn('我炖过食物。', system)
        provider = FakeProvider('我炖过食物，接下来想试试少放盐。', provider='deepseek', model='deepseek-chat')
        with ai.text_provider_scope(provider), patch('ai._followup_quality', return_value=''):
            self.assertEqual(ai._text_reply(messages(query, system)), '我炖过食物，接下来想试试少放盐。')
        self.assertEqual(len(provider.calls), 1)


if __name__ == '__main__':
    unittest.main()
