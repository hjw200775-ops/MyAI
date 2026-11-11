"""Drive is independent from attention and never grants sending permission."""
import unittest
from unittest.mock import patch
import presence_a_test as a
import memory
from core.presence import PresenceRepository
from core.social_drive import SOCIAL_POLICY, projected_drive, assess_motivation


class SocialLoop(unittest.TestCase):
    pipeline = a.SliceA.pipeline
    advance = a.SliceA.advance
    deliver = a.SliceA.deliver
    rows = a.SliceA.rows

    def setUp(self):
        a.SliceA.setUp(self)
        self.clock = 100000.
        self.repo.now = lambda:self.clock
        self.repo.accept('你好')

    def drive(self):
        return self.repo.social_snapshot()['drive']

    def set_drive(self,value):
        self.drive()
        with self.repo.connection() as c:
            c.execute('UPDATE presence_social SET drive=?,updated_at=? WHERE id=1',(value,self.clock))

    def input(self,text):
        self.repo.accept(text)
        mid = memory.save_message(self.cid,'user',text)
        self.repo.record_topic_input(mid)
        return mid

    def runtime(self):
        r = self.pipeline(welcome=False)
        self.repo.now = lambda:self.wall.timestamp()
        self.clock = self.wall.timestamp()
        return r

    def test_projection_moves_to_baseline_with_offline_cap(self):
        p = SOCIAL_POLICY
        self.assertAlmostEqual(projected_drive(.8,0,3600),p.baseline+(.8-p.baseline)*.9)
        self.assertAlmostEqual(projected_drive(.8,0,86400),projected_drive(.8,0,864000))
        self.assertLess(p.baseline,p.minimum_drive)

    def test_invalid_clock_or_drive_rejected(self):
        for args in ((.5,100,99),(float('nan'),0,1),(.5,0,float('inf')),(-.1,0,1)):
            with self.assertRaises(ValueError): projected_drive(*args)

    def test_high_attention_low_drive_is_silent(self):
        self.input('蛋糕有什么口味？'); self.set_drive(.1)
        self.assertIsNotNone(self.repo.intent(self.cid))
        result = self.repo.evaluate_motivation(self.cid)
        self.assertEqual((result.outcome,result.reason),('SILENT','low_social_drive'))
        self.assertIsNone(self.repo.motivated_intent(self.cid))

    def test_high_drive_without_topic_cannot_create_motivation(self):
        self.set_drive(.95); self.repo.accept('别提蛋糕了')
        self.assertEqual(self.repo.evaluate_motivation(self.cid).outcome,'SILENT')

    def test_separate_motivation_threshold_can_veto(self):
        result = assess_motivation(.5,.11,'character_preference')
        self.assertEqual((result.outcome,result.reason),('SILENT','low_motivation'))

    def test_low_drive_remains_silent_over_repeated_days(self):
        self.set_drive(.1)
        for _ in range(20):
            self.clock += 86400
            self.input_attention_only()
            self.assertIsNone(self.repo.motivated_intent(self.cid))

    def input_attention_only(self):
        self.repo.attention_snapshot(self.cid)
        with self.repo.connection() as c:
            c.execute('UPDATE presence_attention SET score=.9,updated_at=? WHERE conversation_id=?',(self.clock,self.cid))

    def test_tick_and_restart_do_not_refill_drive(self):
        self.set_drive(.2)
        before = self.drive()
        for _ in range(5): self.repo.evaluate_motivation(self.cid)
        self.assertEqual(before,self.drive())
        self.assertEqual(before,PresenceRepository(now=lambda:self.clock).social_snapshot()['drive'])

    def test_real_input_can_raise_drive_without_overriding_boundary(self):
        self.set_drive(.1); self.input('蛋糕有什么口味？')
        self.assertGreaterEqual(self.drive(),SOCIAL_POLICY.minimum_drive)
        self.assertEqual(self.repo.evaluate_motivation(self.cid).outcome,'PROPOSE')
        self.repo.accept('以后别提蛋糕了')
        self.assertIsNone(self.repo.motivated_intent(self.cid))

    def test_other_conversation_does_not_reset_global_low_drive(self):
        self.set_drive(.1)
        self.assertIsNone(self.repo.motivated_intent(memory.create_conversation()))

    def test_low_drive_blocks_actual_sender_without_model_or_quota(self):
        r = self.runtime(); self.set_drive(.1)
        self.deliver(r)
        self.assertEqual(len(self.rows()),0); self.model.assert_not_called()
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM proactive_quota').fetchone()[0],0)

    def test_drop_after_scheduling_blocks_old_body(self):
        r = self.runtime(); r.evaluate(); self.set_drive(.1)
        self.advance(3); r.evaluate()
        self.assertEqual(len(self.rows()),0)

    def test_send_consumes_drive_and_receipt_in_body_transaction(self):
        r = self.runtime(); before = self.drive(); self.deliver(r)
        self.assertEqual(len(self.rows()),1)
        self.assertLess(self.drive(),before)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_social_sent').fetchone()[0],1)
            row = c.execute('SELECT * FROM presence_motivation_intent').fetchone()
            self.assertEqual(row['policy_version'],SOCIAL_POLICY.version)

    def test_body_failure_rolls_back_social_consumption(self):
        r = self.runtime(); r.evaluate(); before = self.drive(); self.advance(3)
        with patch('memory.save_message_in_transaction',side_effect=RuntimeError('synthetic crash')):
            r.evaluate()
        self.assertEqual(len(self.rows()),0)
        self.assertAlmostEqual(self.drive(),projected_drive(before,self.wall.timestamp()-3,self.wall.timestamp()))
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_social_sent').fetchone()[0],0)

    def test_unknown_commit_does_not_consume_twice(self):
        r = self.runtime(); original = self.delivery.commit
        def fault(point):
            if point=='after_commit': raise OSError('synthetic lost receipt')
        with patch.object(self.delivery,'commit',side_effect=lambda *args,**kw:original(*args,**kw,fault=fault)):
            self.deliver(r)
        before = self.drive(); r.reconcile_delivery()
        self.assertEqual(before,self.drive())
        self.assertEqual(len(self.rows()),1)
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_social_sent').fetchone()[0],1)

    def test_unanswered_slot_still_blocks_high_drive(self):
        r = self.runtime(); self.deliver(r)
        self.clock = self.wall.timestamp()
        self.set_drive(.95); self.input_attention_only()
        self.advance(3601); self.deliver(r)
        self.assertEqual(len(self.rows()),1)

    def test_ordinary_user_reply_does_not_require_social_drive(self):
        self.set_drive(.1)
        self.controller.send('你好'); self.set_drive(.1)
        self.jobs.run(); self.controller.poll()
        self.assertEqual(len(self.rows()),1)

    def test_control_or_replayed_input_never_refills_drive(self):
        self.repo.accept('你好','once')
        self.set_drive(.1)
        self.repo.accept('你好','once')
        self.assertAlmostEqual(self.drive(),.1)
        self.repo.accept('我忙两小时')
        self.assertAlmostEqual(self.drive(),.1)

    def test_shadow_and_ui_receipt_do_not_consume_or_raise_drive(self):
        r = self.pipeline(welcome=False,shadow=True)
        self.repo.now = lambda:self.wall.timestamp()
        before = self.drive(); self.deliver(r)
        r.acknowledge(999)
        self.assertAlmostEqual(self.drive(),projected_drive(before,self.wall.timestamp()-3,self.wall.timestamp()))
        with self.repo.connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_social_sent').fetchone()[0],0)

    def test_invalid_global_social_state_cannot_choose_motivation(self):
        self.drive(); self.clock -= 1
        self.assertIsNone(self.repo.motivated_intent(self.cid))
        self.assertEqual(self.repo.last_block_reason,'social_state_invalid')


if __name__=='__main__':
    unittest.main()
