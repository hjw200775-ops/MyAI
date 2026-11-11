"""Minimal Topic/Opinion loop; synthetic storage only."""
import unittest
from unittest.mock import patch
import presence_a_test as slice_a
import memory
from core.presence import PresenceRepository
from ai import add_boundary_prompt


class TopicLoop(unittest.TestCase):
    def setUp(self):
        with memory.database_connection() as c:
            for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                if row[0].startswith('presence_'):
                    c.execute('DROP TABLE "'+row[0]+'"')
        self.repo = PresenceRepository()
        self.repo.accept('你好', 'hello')

    def test_profile_opinion_survives_restart(self):
        self.assertEqual(self.repo.topic_snapshot(), PresenceRepository().topic_snapshot())
        self.assertEqual(self.repo.topic_snapshot()[0]['epistemic_type'], 'thought')

    def test_unrelated_input_is_not_agreement(self):
        before = self.repo.topic_snapshot()
        self.repo.accept('说说天气', 'weather')
        self.assertEqual(before, self.repo.topic_snapshot())

    def test_rejection_hides_but_does_not_delete_opinion(self):
        self.repo.accept('别提蛋糕了', 'reject')
        self.assertEqual(self.repo.topic_snapshot(), ())
        with self.repo.connection() as c:
            self.assertIn('喜欢蛋糕', c.execute('SELECT stance FROM presence_topic').fetchone()[0])

    def test_commit_feedback_rolls_back_with_body(self):
        before = self.repo.intent()
        with self.assertRaises(RuntimeError):
            with self.repo.connection() as c:
                self.repo.advance_topic(c, before[2])
                raise RuntimeError('synthetic crash')
        self.assertEqual(before, self.repo.intent())

    def test_success_advances_once_without_claiming_experience(self):
        before = self.repo.intent()
        with self.repo.connection() as c:
            self.repo.advance_topic(c, before[2])
            self.repo.advance_topic(c, before[2])
        after = self.repo.intent()
        self.assertNotEqual(before[2:], after[2:])
        self.assertIn('想法', after[3])
        self.assertEqual(PresenceRepository().intent(), after)

    def test_ordinary_prompt_uses_filtered_snapshot(self):
        from dataclasses import replace
        policy = replace(self.repo.reply_policy(-1), topic_state=self.repo.topic_snapshot())
        messages = [{'role':'system','content':''}]
        add_boundary_prompt(messages, policy)
        self.assertIn('喜欢蛋糕', messages[0]['content'])
        self.assertIn('现实经历', messages[0]['content'])


class DeliveryLoop(unittest.TestCase):
    setUp = slice_a.SliceA.setUp
    pipeline = slice_a.SliceA.pipeline
    advance = slice_a.SliceA.advance
    deliver = slice_a.SliceA.deliver
    rows = slice_a.SliceA.rows

    def test_original_sender_commits_stage_with_message_and_quota(self):
        runtime = self.pipeline(welcome=False)
        self.deliver(runtime)
        self.assertEqual(self.repo.topic_snapshot()[0]['stage'], 1)
        self.assertEqual(len(self.rows()), 1)
        self.advance(86401)
        self.deliver(runtime)
        self.assertEqual(len(self.rows()), 1)  # no second chance
        self.repo.accept('别提蛋糕了')
        self.advance(3601)
        self.deliver(runtime)
        self.assertEqual(len(self.rows()), 1)

    def test_message_failure_rolls_back_stage_and_quota(self):
        runtime = self.pipeline(welcome=False)
        runtime.evaluate()
        self.advance(3)
        with patch('memory.save_message_in_transaction', side_effect=RuntimeError('synthetic crash')):
            runtime.evaluate()
        self.assertEqual(self.repo.topic_snapshot()[0]['stage'], 0)
        self.assertEqual(len(self.rows()), 0)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_quota').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
