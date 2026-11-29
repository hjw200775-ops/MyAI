"""Controlled-clock acceptance of room activity, authority and inbox delivery."""
import json
import unittest
from dataclasses import replace

import autonomous_presence_test as fixture
import memory
from core.active_companion import UIState
from core.short_reading import STEP, invitation


class RoomLifeTests(unittest.TestCase):
    setUp = fixture.RuntimeTests.setUp
    advance = fixture.RuntimeTests.advance
    user = fixture.RuntimeTests.user
    sent = fixture.RuntimeTests.sent
    finish = fixture.RuntimeTests.finish

    def invite(self, text='小悠，你去看一会儿书吧，读完告诉我。'):
        mid = self.user(text)
        self.runtime.user_message_saved()
        return mid

    def passage(self):
        self.advance(STEP)
        self.runtime.evaluate()

    def events(self):
        return self.runtime.world.snapshot()['events']

    def feedback_writer(self):
        original = self.model.chat

        def chat(messages, **options):
            if '读后感' in messages[0]['content']:
                return json.dumps({'引文': '把自己的影子踩散了', '感想': '我喜欢这个踩字，读起来特别轻快。'}, ensure_ascii=False)
            return original(messages, **options)
        self.model.chat = chat

    def test_night_invitation_progresses_in_background_while_muted_then_resumes_once(self):
        self.wall = self.wall.replace(hour=23)
        self.delivery.previous = None
        self.feedback_writer()
        self.invite()
        self.runtime.user_message_saved()
        self.assertEqual([e['kind'] for e in self.events()], ['start'])
        self.user('小悠，请安静一会儿。')
        self.ui = UIState('', False, True)
        self.passage()
        self.passage()
        self.assertEqual([e['kind'] for e in self.events()], ['start','continue','complete'])
        self.advance(40)
        self.runtime.evaluate()
        self.assertEqual(self.runtime.status_info.code, 'mute')
        self.assertEqual(self.sent(), 0)
        self.assertFalse(self.jobs.jobs)
        self.user('恢复主动交流。')
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.inflight, self.runtime.status)
        self.finish()
        self.assertEqual(self.sent(), 1)
        self.assertFalse(self.runtime.notification_allowed())
        self.runtime.evaluate()
        self.assertEqual(self.sent(), 1)
        self.assertTrue(self.events()[-1]['shared_send_key'])

    def test_draft_defers_result_but_does_not_freeze_reading(self):
        self.invite()
        self.ui = UIState('还没写完', True)
        self.passage()
        self.passage()
        self.assertEqual(self.events()[-1]['kind'], 'complete')
        self.assertEqual(self.sent(), 0)
        self.assertFalse(self.jobs.jobs)

    def test_background_denied_preserves_unread_page(self):
        self.invite()
        self.controller.user_settings = replace(self.controller.user_settings, background_proactive_enabled=False)
        self.ui = UIState('', False, True)
        self.passage()
        self.assertEqual([e['kind'] for e in self.events()], ['start'])
        self.ui = UIState('', True)
        self.runtime.evaluate()
        self.assertEqual(self.events()[-1]['kind'], 'continue')

    def test_withdrawn_source_never_completes_or_sends(self):
        mid = self.invite()
        with memory.database_connection() as conn:
            conn.execute("UPDATE messages SET content='撤回' WHERE id=?", (mid,))
        self.passage()
        self.assertFalse(self.events())
        self.assertEqual(self.sent(), 0)
        with memory.database_connection() as conn:
            self.assertTrue(conn.execute('SELECT 1 FROM virtual_life_quarantine').fetchone())

    def test_delayed_feedback_belongs_only_to_original_chat(self):
        self.feedback_writer()
        self.invite()
        self.passage()
        self.passage()
        original = self.cid
        self.controller.new_conversation('新聊天')
        self.advance(40)
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.inflight)
        self.assertEqual(self.runtime.inflight.ticket.conversation_id, original)
        self.finish()
        with memory.database_connection() as c:
            recipients = list(c.execute('SELECT conversation_id FROM proactive_sent'))
        self.assertEqual([r[0] for r in recipients], [original])

    def test_private_reading_and_non_requests(self):
        for text in ('我一直喜欢读书。','你最近读过什么书？','如果你去看书呢？',
                     '故事里，你去看一会儿书吧。','他说：“去读书吧。”','你别去读书了。','你看书吗？','看书，是一种爱好。'):
            self.assertIsNone(invitation(text), text)
        self.assertEqual(invitation('小悠，有空的时候我想听你聊聊最近读的书。你可以自己挑一本。'), 'shared')
        self.invite('你去看会儿书吧，不用告诉我。')
        self.passage()
        self.passage()
        with memory.database_connection() as conn:
            self.assertEqual(conn.execute("SELECT wants_share FROM virtual_event WHERE kind='complete'").fetchone()[0],0)
        self.assertEqual(self.sent(),0)


if __name__ == '__main__':
    unittest.main()
