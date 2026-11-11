"""Deterministic attention, fatigue and decay. Synthetic clocks/storage only."""
import unittest
from unittest.mock import patch
import presence_a_test as a
import presence_b3_test as b3
import memory
from core.presence import PresenceRepository
from core.topic_attention import ATTENTION_POLICY, decayed_score


class AttentionLoop(unittest.TestCase):
    pipeline = a.SliceA.pipeline
    advance = a.SliceA.advance
    deliver = a.SliceA.deliver
    rows = a.SliceA.rows

    def setUp(self):
        a.SliceA.setUp(self)
        from character import PRESENCE_TOPICS
        self.clock = 100000.
        self.specs = (*PRESENCE_TOPICS,b3.STUDY)
        self.repo = PresenceRepository(topic_specs=self.specs,now=lambda:self.clock)
        self.controller.presence = self.repo
        self.repo.accept('你好')

    def input(self,text):
        self.repo.accept(text)
        mid = memory.save_message(self.cid,'user',text)
        self.repo.record_topic_input(mid)
        return mid

    def scores(self):
        return {x['topic']:x['score'] for x in self.repo.attention_snapshot(self.cid)}

    def topic(self):
        intent = self.repo.intent(self.cid)
        return self.repo.intent_topic(intent[3]) if intent else None

    def runtime(self):
        r = self.pipeline(welcome=False)
        self.repo.now = lambda:self.wall.timestamp()
        return r

    def test_half_life_and_offline_cap_are_exact(self):
        self.assertAlmostEqual(decayed_score(.8,0,21600),.4)
        self.assertAlmostEqual(decayed_score(.8,0,86400),.05)
        self.assertAlmostEqual(decayed_score(.8,0,864000),.05)
        self.assertTrue(ATTENTION_POLICY.version)

    def test_untrusted_time_and_invalid_score_are_rejected(self):
        for args in ((.5,100,99),(float('nan'),0,1),(.5,0,float('inf')),(-1,0,1)):
            with self.assertRaises(ValueError):
                decayed_score(*args)

    def test_tie_does_not_depend_on_registration_order(self):
        expected = self.topic()
        reversed_repo = PresenceRepository(topic_specs=tuple(reversed(self.specs)),now=lambda:self.clock)
        self.assertEqual(expected,reversed_repo.intent_topic(reversed_repo.intent(self.cid)[3]))

    def test_relevant_input_changes_focus_without_changing_opinion(self):
        before = {x['topic']:x['stance'] for x in self.repo.topic_snapshot(conversation_id=self.cid)}
        self.input('学习怎么安排？')
        self.assertEqual(self.topic(),'study')
        self.assertEqual(before,{x['topic']:x['stance'] for x in self.repo.topic_snapshot(conversation_id=self.cid)})

    def test_repeated_evaluation_does_not_consume_or_rejuvenate(self):
        before = self.scores()
        for _ in range(8): self.repo.intent(self.cid)
        self.assertEqual(before,self.scores())
        self.clock += 21600
        self.assertAlmostEqual(self.scores()['cake'],before['cake']/2)

    def test_long_inactivity_can_be_silent(self):
        self.scores(); self.clock += 864000
        self.assertIsNone(self.repo.intent(self.cid))
        self.input('学习怎么安排？')
        self.assertEqual(self.topic(),'study')

    def test_restart_keeps_scores_and_does_not_refill(self):
        self.scores(); self.clock += 21600
        expected = self.scores()
        restarted = PresenceRepository(topic_specs=self.specs,now=lambda:self.clock)
        self.assertEqual(expected,{x['topic']:x['score'] for x in restarted.attention_snapshot(self.cid)})

    def test_successful_send_rotates_after_real_reengagement(self):
        r = self.runtime(); self.deliver(r)
        self.assertIn('蛋糕',self.rows()[0]['content'])
        self.input('今天天气不错')
        self.advance(3601); self.deliver(r)
        self.assertEqual(len(self.rows()),2)
        self.assertIn('学习',self.rows()[1]['content'])

    def test_cannot_rotate_around_unanswered_slot(self):
        r = self.runtime(); self.deliver(r)
        self.advance(86401); self.deliver(r)
        self.assertEqual(len(self.rows()),1)

    def test_failed_body_rolls_back_attention(self):
        r = self.runtime(); r.evaluate()
        before = self.scores(); self.advance(3)
        with patch('memory.save_message_in_transaction',side_effect=RuntimeError('synthetic crash')):
            r.evaluate()
        self.assertEqual(len(self.rows()),0)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_attention_sent').fetchone()[0],0)
        # Only clock decay, not a consumed send.
        self.assertAlmostEqual(self.scores()['cake'],decayed_score(before['cake'],0,3))

    def test_attention_send_receipt_is_idempotent(self):
        self.scores()
        with self.repo.connection() as c:
            self.repo.consume_attention(c,self.cid,'cake','synthetic-send',self.clock)
        once = self.scores()
        with self.repo.connection() as c:
            self.repo.consume_attention(c,self.cid,'cake','synthetic-send',self.clock)
        self.assertEqual(once,self.scores())

    def test_decay_never_removes_boundary_or_disagreement(self):
        r = self.runtime(); self.deliver(r)
        self.input('我不同意你对蛋糕的看法')
        self.input('以后别提学习了')
        self.advance(864000)
        self.assertIsNone(self.repo.intent(self.cid))
        with self.repo.connection() as c:
            self.assertTrue(self.repo.topic_paused(c,self.cid,'cake'))
            self.assertTrue(self.repo.blocked_topics(c))

    def test_private_input_does_not_raise_other_conversation_attention(self):
        self.input('学习怎么安排？')
        other = memory.create_conversation()
        other_scores = {x['topic']:x['score'] for x in self.repo.attention_snapshot(other)}
        self.assertGreater(self.scores()['study'],other_scores['study'])

    def test_clock_rollback_cannot_choose_or_refill(self):
        before = self.scores(); self.clock -= 1
        self.assertIsNone(self.repo.intent(self.cid))
        self.clock += 1
        self.assertEqual(before,self.scores())

    def test_input_replay_does_not_boost_twice(self):
        mid = self.input('学习怎么安排？')
        before = self.scores()
        self.repo.record_topic_input(mid)
        self.assertEqual(before,self.scores())

    def test_unknown_commit_keeps_one_fatigue_receipt_through_reconcile(self):
        r = self.runtime()
        original = self.delivery.commit
        def fault(point):
            if point=='after_commit': raise OSError('synthetic lost receipt')
        with patch.object(self.delivery,'commit',side_effect=lambda *args,**kw:original(*args,**kw,fault=fault)):
            self.deliver(r)
        self.assertEqual(len(self.rows()),1)
        before = self.scores()
        r.reconcile_delivery()
        self.assertEqual(before,self.scores())
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_attention_sent').fetchone()[0],1)

    def test_shadow_does_not_consume_attention(self):
        r = self.pipeline(welcome=False,shadow=True)
        self.repo.now = lambda:self.wall.timestamp()
        before = self.scores(); self.deliver(r)
        self.assertEqual(len(self.rows()),0)
        self.assertAlmostEqual(self.scores()['cake'],decayed_score(before['cake'],0,3))
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_attention_sent').fetchone()[0],0)

    def test_new_focus_invalidates_old_scheduled_candidate(self):
        r = self.runtime(); r.evaluate()
        self.input('学习怎么安排？')
        self.advance(3); self.deliver(r)
        self.assertEqual(len(self.rows()),1)
        self.assertIn('学习',self.rows()[0]['content'])


if __name__=='__main__':
    unittest.main()
