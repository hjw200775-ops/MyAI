"""Run ONLY via tests/run_offline.py (synthetic database, no networking)."""
from datetime import datetime, timedelta, timezone
import sqlite3
import threading
import subprocess
import sys
import unittest
from unittest.mock import patch
import memory
from core.proactive_delivery import DeliveryService, DeliveryBlocked, UnknownCommit, SingleInstance
from proactive_timeline import ProactiveTimelineService


class Clock:
    def __init__(self):
        self.wall = datetime(2026, 10, 17, 8, tzinfo=timezone.utc)
        self.mono = 0
    def now(self): return self.wall
    def advance(self, seconds):
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        with memory.database_connection() as conn:
            for table in ('proactive_fault', 'proactive_quota', 'proactive_sent', 'proactive_control', 'pending_actions', 'conversations'):
                if conn.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone():
                    conn.execute('DELETE FROM '+table)
        self.clock = Clock()
        self.cid = memory.create_conversation()
        self.service = DeliveryService(memory.DB_PATH, 'UTC', utc=self.clock.now, monotonic=lambda:self.clock.mono)
        self.service.set_enabled(True)
        self.timeline = ProactiveTimelineService(self.clock)
    def tearDown(self):
        if self.service.owner.handle:
            self.service.close()
    def ticket(self):
        aid = self.timeline.create('test','explicit',self.clock.now(),self.clock.now()+timedelta(hours=2))
        return self.service.ticket(aid,self.cid)
    def send(self, ticket=None, **kw):
        return self.service.commit(ticket or self.ticket(),'hello',final_review=lambda:True,**kw)
    def counts(self):
        with memory.database_connection() as conn:
            return tuple(conn.execute('SELECT COUNT(*) FROM '+t).fetchone()[0] for t in ('messages','proactive_sent'))
    def test_atomic_success_and_replay(self):
        t=self.ticket(); mid=self.send(t)
        self.assertEqual(self.send(t),mid)
        self.assertEqual(self.counts(),(1,1))
        self.assertEqual(self.timeline.get(t.action_id)['status'],'completed')
    def test_faults_rollback_all_writes(self):
        for stage in ('message','ledger','before_commit'):
            t=self.ticket()
            def fail(point):
                if point==stage: raise OSError('simulated')
            with self.assertRaises(OSError): self.send(t,fault=fail)
            self.assertEqual(self.counts(),(0,0))
            self.assertEqual(self.timeline.get(t.action_id)['status'],'pending')
            with memory.database_connection() as conn:
                self.assertEqual(conn.execute('SELECT COUNT(*) FROM proactive_quota').fetchone()[0],0)
    def test_unknown_freezes_every_action_and_restart(self):
        def fail(point):
            if point=='after_commit': raise OSError('lost receipt')
        t=self.ticket()
        with self.assertRaises(UnknownCommit): self.send(t,fault=fail)
        self.assertEqual(self.counts(),(1,1))
        self.clock.advance(3600)
        with self.assertRaises(DeliveryBlocked): self.send()
        self.service.close()
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
        self.service.set_enabled(True)
        with self.assertRaises(DeliveryBlocked): self.send()
        with memory.database_connection() as conn:
            original = conn.execute('SELECT message_id FROM proactive_sent WHERE send_key=?', (t.send_key,)).fetchone()[0]
        self.assertEqual(self.send(t),original)
    def test_cooldown_exact_boundary(self):
        self.send();self.clock.advance(3599)
        with self.assertRaisesRegex(DeliveryBlocked,'cooldown'):self.send()
        self.clock.advance(1); self.send()
        self.assertEqual(self.counts(),(2,2))
    def test_global_daily_cap_and_delete_does_not_refund(self):
        for _ in range(8): self.send();self.clock.advance(3600)
        with self.assertRaisesRegex(DeliveryBlocked,'daily_limit'):self.send()
        memory.delete_conversation(self.cid)
        self.cid=memory.create_conversation()
        with self.assertRaisesRegex(DeliveryBlocked,'daily_limit'):self.send()
    def test_disable_enable_and_switch_back_invalidate(self):
        t=self.ticket();self.service.set_enabled(False);self.service.set_enabled(True)
        with self.assertRaises(DeliveryBlocked):self.send(t)
        t=self.ticket();self.service.invalidate();self.service.invalidate()
        with self.assertRaises(DeliveryBlocked):self.send(t)
    def test_disable_write_failure_stays_disabled(self):
        with patch.object(self.service,'connection',side_effect=OSError('disk')):
            with self.assertRaises(OSError):self.service.set_enabled(False)
        self.assertFalse(self.service.enabled)
        with self.assertRaises(DeliveryBlocked):self.send()
    def test_dry_run_and_failed_review(self):
        t=self.ticket();self.assertIsNone(self.send(t,dry_run=True))
        self.assertEqual(self.counts(),(0,0))
        with self.assertRaises(DeliveryBlocked):self.service.commit(t,'hi',final_review=lambda:False)
    def test_lock_conflict_is_immediate(self):
        ticket = self.ticket()
        with self.service.connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            with self.assertRaises(sqlite3.OperationalError):self.send(ticket)
            conn.rollback()
    def test_worker_cannot_commit(self):
        t=self.ticket();errors=[]
        def worker():
            try:self.send(t)
            except DeliveryBlocked as e:errors.append(str(e))
        thread=threading.Thread(target=worker);thread.start();thread.join()
        self.assertEqual(errors,['main_thread_required'])
    def test_second_owner_refused_and_release(self):
        other=SingleInstance(self.service.owner.path)
        self.assertFalse(other.acquire());self.service.close()
        self.assertTrue(other.acquire());other.close()
    def test_midnight_preserves_cooldown(self):
        target=self.clock.wall.replace(hour=23,minute=50)
        self.clock.advance((target-self.clock.wall).total_seconds())
        self.send();self.clock.advance(1200)
        with self.assertRaisesRegex(DeliveryBlocked,'cooldown'):self.send()
        self.clock.advance(2400);self.send()
    def test_clock_rollback_not_hidden(self):
        self.send();self.clock.advance(3600);self.clock.wall-=timedelta(hours=2)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.assertEqual(self.counts(),(1,1))
    def test_restart_cooldown(self):
        self.send();self.service.close();self.clock.advance(7200)
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
        self.service.set_enabled(True)
        with self.assertRaisesRegex(DeliveryBlocked,'restart_cooldown'):self.send()
        self.clock.advance(3600);self.send()
    def test_plain_chat_not_counted(self):
        memory.save_message(self.cid,'assistant','ordinary')
        self.send();self.assertEqual(self.counts(),(2,1))
    def test_deleted_target_rolls_back(self):
        t=self.ticket();memory.delete_conversation(self.cid)
        with self.assertRaisesRegex(DeliveryBlocked,'deleted_conversation'):self.send(t)
        self.assertEqual(self.counts(),(0,0))

    def test_two_candidates_for_eighth_slot(self):
        for _ in range(7):self.send();self.clock.advance(3600)
        first, second = self.ticket(), self.ticket()
        self.send(first)
        self.clock.advance(3600)
        with self.assertRaisesRegex(DeliveryBlocked,'daily_limit'):self.send(second)
        self.assertEqual(self.counts(),(8,8))

    def test_stale_activity_sample_and_expired_ticket(self):
        t=self.ticket()
        def slow_review():
            self.clock.advance(2)
            return True
        with self.assertRaisesRegex(DeliveryBlocked,'stale_final_review'):
            self.service.commit(t,'hi',final_review=slow_review)
        self.clock.advance(7200)
        with self.assertRaises(DeliveryBlocked):self.send(t)

    def test_clock_jump_blocks_future_attempts(self):
        self.send();self.clock.mono+=3600;self.clock.wall+=timedelta(days=2)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.clock.wall-=timedelta(days=2);self.clock.advance(3600)
        with self.assertRaises(DeliveryBlocked):self.send()

    def test_shutdown_invalidates_service(self):
        t=self.ticket();self.service.close()
        with self.assertRaisesRegex(DeliveryBlocked,'owner_closed'):self.send(t)

    def test_time_fault_survives_restart(self):
        self.send();self.clock.mono+=3600;self.clock.wall-=timedelta(seconds=1)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.service.close();self.clock.advance(7200)
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
        self.service.set_enabled(True)
        with self.assertRaises(DeliveryBlocked):self.send()

    def test_corrupt_message_link_blocks_recovery(self):
        mid=self.send()
        with memory.database_connection() as conn:
            conn.execute('DELETE FROM messages WHERE id=?',(mid,))
        self.service.reconcile()
        self.clock.advance(3600)
        with self.assertRaises(DeliveryBlocked):self.send()

    def test_authorized_delete_preserves_receipt_without_integrity_fault(self):
        self.send();memory.delete_conversation(self.cid)
        self.service.reconcile()
        self.assertIsNone(self.service.blocked)
        self.assertEqual(self.counts(),(0,1))

    def test_normal_cross_day_restart_has_parallel_observation_and_cooldown(self):
        self.send();self.service.close();self.clock.advance(86400)
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
        self.service.set_enabled(True)
        self.assertIsNone(self.service.blocked)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.clock.advance(3600);self.send()
        self.assertEqual(self.counts(),(2,2))

    def test_unclean_cross_day_requires_time_validation_without_resetting_receipts(self):
        self.send()
        # Model process death: release the OS handle without normal close marker.
        self.service.owner.close();self.clock.advance(86400)
        self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
        self.service.set_enabled(True)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.service.confirm_corrected_time();self.service.set_enabled(True)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.clock.advance(3600);self.send();self.assertEqual(self.counts(),(2,2))

    def test_commit_receipt_across_midnight_holds_both_days_and_freezes(self):
        target=self.clock.wall.replace(hour=23,minute=59,second=58)
        self.clock.advance((target-self.clock.wall).total_seconds())
        def pause(point):
            if point=='after_commit':self.clock.advance(3)
        with self.assertRaises(UnknownCommit):self.send(fault=pause)
        self.assertEqual(self.counts(),(1,1))
        with self.service.connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(DISTINCT day) FROM proactive_quota').fetchone()[0],2)
        with self.assertRaises(DeliveryBlocked):self.send()

    def test_heartbeat_gap_requires_fresh_cooldown_after_unverified_sleep(self):
        self.send();self.clock.advance(3600)
        with self.assertRaises(DeliveryBlocked):self.service.heartbeat()
        with self.assertRaises(DeliveryBlocked):self.send()
        self.clock.advance(3600);self.send()

    def test_invalid_persisted_timestamp_fails_closed(self):
        with self.service.connection() as conn:
            conn.execute("UPDATE proactive_control SET high_utc='corrupt' WHERE id=1")
        with self.assertRaises(DeliveryBlocked):self.service.heartbeat()
        self.assertEqual(self.service.blocked,'invalid_time_or_ledger')
        with self.assertRaises(DeliveryBlocked):self.send()

    def test_real_process_crash_before_and_after_commit(self):
        for stage, expected in (('before_commit',0),('after_commit',1)):
            t=self.ticket();self.service.close()
            program = '''
import os,socket
socket.socket.connect=lambda *a,**k:(_ for _ in ()).throw(AssertionError('network'))
from datetime import datetime,timezone
import memory
from core.proactive_delivery import DeliveryService
s=DeliveryService(memory.DB_PATH,'UTC',utc=lambda:datetime(2026,10,17,8,tzinfo=timezone.utc),monotonic=lambda:0)
s.set_enabled(True)
def fault(point):
    if point==STAGE:os._exit(71)
s.commit(s.ticket(ACTION,CID),'crash-test',final_review=lambda:True,fault=fault)
'''.replace('STAGE',repr(stage)).replace('ACTION',str(t.action_id)).replace('CID',str(self.cid))
            child=subprocess.run([sys.executable,'-c',program],capture_output=True,text=True,timeout=20)
            self.assertEqual(child.returncode,71,child.stderr)
            self.assertEqual(self.counts(),(expected,expected))
            self.service=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
            if expected:
                self.service.set_enabled(True)
                with self.assertRaises(DeliveryBlocked):self.send()

    def test_second_process_cannot_acquire_owner(self):
        program = 'from core.proactive_delivery import SingleInstance; import sys; s=SingleInstance(sys.argv[1]); sys.exit(1 if s.acquire() else 0)'
        result=subprocess.run([sys.executable,'-c',program,str(self.service.owner.path)],capture_output=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)


class ControllerControlTests(unittest.TestCase):
    def test_disable_persistence_and_provider_save_preserves_it(self):
        from ui.controller import ChatController
        from settings import UserSettings
        controller=ChatController()
        controller.set_proactive_enabled(False)
        controller.save_settings(UserSettings('ollama','test','http://127.0.0.1:11434'))
        self.assertFalse(controller.proactive_enabled)
        self.assertFalse(controller.settings_service.load().proactive_enabled)
        self.assertFalse(ChatController().proactive_enabled)

    def test_switch_back_and_disable_save_failure(self):
        from ui.controller import ChatController
        controller=ChatController()
        before=controller.proactive_epoch
        cid=controller.conversation_id
        controller.new_conversation();controller.switch_conversation(cid)
        self.assertGreaterEqual(controller.proactive_epoch,before+2)
        with patch.object(controller.settings_service,'save',side_effect=OSError('disk')):
            with self.assertRaises(OSError):controller.set_proactive_enabled(False)
        self.assertFalse(controller.proactive_enabled)
        self.assertFalse(controller.companion.proactive_enabled)


if __name__=='__main__':unittest.main()
