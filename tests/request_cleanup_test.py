"""Deterministic shutdown races; synthetic state, no GUI or real provider."""
import threading
import unittest
from unittest.mock import patch
import presence_a_test as f
from ai import ReplyQualityError

class LifecycleTests(unittest.TestCase):
    setUp=f.SliceA.setUp
    rows=f.SliceA.rows

    def test_quality_failure_after_close_does_not_repopulate_queue(self):
        self.controller.send('synthetic')
        def fail(*a,**k):
            self.controller.close()
            raise ReplyQualityError('synthetic failure')
        self.model.side_effect=fail
        self.jobs.run()
        self.assertTrue(self.controller._prepared_queue.empty())

    def test_cancelled_worker_does_not_retain_payload(self):
        self.controller.send('synthetic')
        self.controller.invalidate_reply()
        self.jobs.run()
        self.assertTrue(self.controller._prepared_queue.empty())

    def test_publish_after_shutdown_barrier_is_discarded(self):
        # Capture a queue reference as a worker does, then publish after drain.
        q=self.controller._prepared_queue
        self.controller.close()
        worker=threading.Thread(target=lambda:q.put(('synthetic',)*3))
        worker.start();worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(q.empty())

    def test_inflight_cancel_then_new_session_preserves_new_reply(self):
        entered=threading.Event();release=threading.Event()
        self.controller.send('old synthetic')
        old=self.controller._current_reply
        self.jobs.jobs.clear()
        def slow(*a,**k):
            entered.set()
            if not release.wait(3):raise AssertionError('test release timeout')
            return 'old synthetic response'
        self.model.side_effect=slow
        worker=threading.Thread(target=self.controller._ask_ai,args=(old,))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.controller.new_conversation('synthetic B')
            self.model.side_effect=None
            self.assertTrue(self.controller.send('new synthetic'))
            release.set();worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertTrue(self.controller._prepared_queue.empty())
            self.jobs.run();self.controller.poll()
            self.assertEqual(len(self.rows()),1)
        finally:
            release.set();worker.join(3)

    def test_rapid_switch_and_cancel_skips_unstarted_calls(self):
        for n in range(30):
            self.controller.new_conversation('synthetic '+str(n))
            accepted=self.controller.send('synthetic')
            self.controller.invalidate_reply()
            if not accepted:
                self.assertEqual(self.controller.worker_budget.active,4)
                while self.jobs.jobs:self.jobs.run()
        while self.jobs.jobs:self.jobs.run()
        self.model.assert_not_called()
        self.assertTrue(self.controller._prepared_queue.empty())
        self.assertEqual(len(self.rows()),0)

    def test_all_mailboxes_reject_late_publication_and_close_is_idempotent(self):
        boxes=[self.controller._prepared_queue,self.controller._proposal_queue,
               self.controller._result_queue,self.controller._background_queue,
               self.controller._connection_queue]
        for q in boxes:q.put(object())
        self.controller.close();self.controller.close()
        for q in boxes:
            q.put(object())
            self.assertTrue(q.empty())

if __name__=='__main__':unittest.main()
