"""Reproduce the desktop symptom with a fake provider and isolated SQLite."""
import json
import threading
import unittest

import ai
import memory
from context import ContextBuilder
from core.grounded_dialogue import read_facts
from core.proactive_policy import validate
from grounded_dialogue_test import Model, draft
import virtual_world_test as flow


SHARE = '今天把书房角落的杂物都理了一遍，地面那块平整区域已经出来了。'
EXTRA = '我昨天读完了三本小说。'
QUESTION = '书房的角落整理杂物？你很喜欢读书吗'
ANSWER = '我还说不准自己是不是喜欢读书。'


class ShareModel(flow.WorldModel):
    def __init__(self, extra=''):
        super().__init__()
        self.extra = extra
        self.transform = lambda p: {
            **p, 'title': '整理书房角落', 'topic': '整理书房角落', 'place': '书房',
            'purpose': '腾出地面空间', 'step_taken': '整理书房角落的杂物',
            'progress': SHARE, 'thought': '想让空间更整齐', 'next_step': '分类剩下的杂物',
            'done_when': '剩下的杂物分类放好', 'question': '', 'interest': None,
        }

    def chat(self, messages, **kwargs):
        if '【小悠自己的本次新记录】' in messages[0]['content']:
            return json.dumps({'send': True, 'text': SHARE + self.extra}, ensure_ascii=False)
        return super().chat(messages, **kwargs)


class DeskLifeGrounding(unittest.TestCase):
    setUp = flow.WorldTests.setUp
    advance = flow.WorldTests.advance
    start = flow.WorldTests.start
    finish = flow.WorldTests.finish
    sent = flow.WorldTests.sent
    greet = flow.WorldTests.greet
    plan = flow.WorldTests.plan
    user = flow.WorldTests.user

    def begin_share(self, extra=''):
        self.model = self.selected = ShareModel(extra)
        self.plan()
        self.advance(6 * 3600)
        return self.start()

    def test_delivered_event_supports_share_but_not_inferred_reading_preference(self):
        request = self.begin_share()
        with self.assertLogs('myai.api', 'INFO') as log:
            self.finish()
        self.assertEqual(self.sent(), 2)
        key = request.ticket.send_key
        with memory.database_connection() as c:
            row = c.execute('''SELECT e.id,s.message_id,m.content FROM virtual_event e
                JOIN proactive_sent s ON s.send_key=e.shared_send_key
                JOIN autonomy_receipt a ON a.send_key=s.send_key
                JOIN messages m ON m.id=s.message_id WHERE s.send_key=?''', (key,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['content'], SHARE)
        self.assertTrue(any(f"event_id={row['id']} source_valid=true send_key={key} message_id={row['message_id']}" in line for line in log.output))
        self.assertNotIn(SHARE, '\n'.join(log.output))
        self.user(QUESTION)
        messages = ContextBuilder().build_messages(self.cid)
        self.assertIsNotNone(read_facts(messages[0]['content']))
        provider = Model(['', draft(view=ANSWER + EXTRA), '{}', draft(view=ANSWER)])
        token = ai._request_provider.set(provider)
        try:
            with self.assertLogs('myai.api', 'INFO') as log:
                self.assertEqual(ai._text_reply_scoped(messages), ANSWER)
        finally:
            ai._request_provider.reset(token)
        writers = [m for m,_ in provider.calls if '【保存的生活记录】' in m[0]['content']]
        self.assertEqual(len(writers), 4)
        self.assertIn('只回答自己此刻', writers[-1][0]['content'])
        diagnostics = '\n'.join(log.output)
        self.assertIn('stage=local_fact reason=ungrounded_expression', diagnostics)
        self.assertNotIn(EXTRA, diagnostics)
        self.assertNotIn(QUESTION, diagnostics)

    def test_supported_sentence_does_not_authorize_extra_experience(self):
        request = self.begin_share(EXTRA)
        self.finish()
        self.assertEqual(self.sent(), 1)
        with memory.database_connection() as c:
            self.assertIsNone(c.execute('SELECT shared_send_key FROM virtual_event WHERE id=?',
                (request.world_event_id,)).fetchone()[0])
            self.assertIsNone(c.execute('SELECT 1 FROM autonomy_receipt WHERE send_key=?',
                (request.ticket.send_key,)).fetchone())

    def test_generic_proactive_message_cannot_borrow_unrelated_world_notes(self):
        provider = flow.fixtures.Model()
        result = validate(provider, SHARE, 1, (), {
            'kind': 'topic_continue', 'world': '已经跟用户分享过的进展：旋律已经写好',
        }, threading.Event(), autonomous=True)
        self.assertEqual((result.decision, result.reason), ('DENY', 'ungrounded_expression'))
        self.assertEqual(provider.calls, [])


if __name__ == '__main__':
    unittest.main()
