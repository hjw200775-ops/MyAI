"""Dynamic policy must preserve the original transactional delivery invariants."""
import unittest
import sqlite3
import proactive_transaction_test as original
from core.proactive_delivery import DeliveryService, DeliveryBlocked, UnknownCommit
import memory


class DynamicDeliveryTests(unittest.TestCase):
    ticket=original.DeliveryTests.ticket
    send=original.DeliveryTests.send
    counts=original.DeliveryTests.counts
    tearDown=original.DeliveryTests.tearDown

    def setUp(self):
        original.DeliveryTests.setUp(self)
        self.service.close()
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono,dynamic=True)
        self.service.set_enabled(True)

    def test_burst_fuse_is_independent_of_daily_budget(self):
        for _ in range(6):self.send();self.clock.advance(120)
        with self.assertRaisesRegex(DeliveryBlocked,'burst_fuse'):self.send()
        self.assertEqual(self.counts(),(6,6))

    def test_dynamic_restart_observation_is_thirty_seconds(self):
        self.send();self.clock.advance(300);self.service.close()
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono,dynamic=True)
        self.service.set_enabled(True)
        with self.assertRaisesRegex(DeliveryBlocked,'restart_cooldown'):self.send()
        self.clock.advance(30);self.send();self.assertEqual(self.counts(),(2,2))

    def test_two_minute_fuse_does_not_require_an_hour(self):
        self.send();self.clock.advance(119)
        with self.assertRaisesRegex(DeliveryBlocked,'cooldown'):self.send()
        self.clock.advance(1);self.send();self.assertEqual(self.counts(),(2,2))

    def test_unknown_commit_is_exactly_once_after_dynamic_restart(self):
        ticket=self.ticket()
        def fail(point):
            if point=='after_commit':raise OSError('synthetic lost acknowledgement')
        with self.assertRaises(UnknownCommit):self.send(ticket,fault=fail)
        self.service.close()
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono,dynamic=True)
        self.service.set_enabled(True)
        self.assertIsInstance(self.send(ticket),int)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.assertEqual(self.counts(),(1,1))

    def test_old_eight_slot_schema_migrates_without_refund_or_receipt_loss(self):
        self.service.close()
        with memory.database_connection() as c:
            c.execute('DROP TABLE proactive_quota')
            c.execute('''CREATE TABLE proactive_quota(day TEXT NOT NULL,slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 8),
                send_key TEXT NOT NULL,PRIMARY KEY(day,slot),UNIQUE(day,send_key))''')
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
        self.service.set_enabled(True)
        for _ in range(8):self.send();self.clock.advance(3600)
        with memory.database_connection() as c:before=[tuple(r) for r in c.execute('SELECT * FROM proactive_quota ORDER BY day,slot')]
        self.service.close()
        # Recreate the old constraint around the real historical occupancy.
        with memory.database_connection() as c:
            c.execute('ALTER TABLE proactive_quota RENAME TO quota_copy')
            c.execute('''CREATE TABLE proactive_quota(day TEXT NOT NULL,slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 8),
                send_key TEXT NOT NULL,PRIMARY KEY(day,slot),UNIQUE(day,send_key))''')
            c.execute('INSERT INTO proactive_quota SELECT * FROM quota_copy');c.execute('DROP TABLE quota_copy')
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono,dynamic=True)
        self.service.set_enabled(True);self.clock.advance(30)
        with memory.database_connection() as c:self.assertEqual(before,[tuple(r) for r in c.execute('SELECT * FROM proactive_quota ORDER BY day,slot')])
        self.send();self.assertEqual(self.counts(),(9,9))


if __name__=='__main__':unittest.main()
