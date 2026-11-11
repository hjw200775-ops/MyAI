"""Blocked fake calls must not create unbounded controller workers."""
import threading
import unittest
import presence_a_test as f

class AdmissionTests(unittest.TestCase):
    setUp=f.SliceA.setUp
    rows=f.SliceA.rows

    def test_rapid_switch_caps_workers_and_preserves_rejected_input(self):
        release=threading.Event();entered=threading.Condition();calls=[];workers=[]
        def block(*a,**k):
            with entered:calls.append(1);entered.notify_all()
            release.wait(15)
            return 'synthetic stale'
        self.model.side_effect=block
        def factory(**kw):
            w=threading.Thread(daemon=True,**kw);workers.append(w);return w
        self.controller._thread_factory=factory
        accepted=0
        try:
            for n in range(20):
                self.controller.new_conversation('synthetic '+str(n))
                if self.controller.send('synthetic '+str(n)):
                    accepted+=1
                    with entered:self.assertTrue(entered.wait_for(lambda:len(calls)==accepted,3))
            self.assertLessEqual(sum(w.is_alive() for w in workers),4)
            self.assertEqual(accepted,4)
            self.assertEqual(len(self.rows('user')),4)
            self.controller.selected_image_path='synthetic-unsent.png'
            self.assertFalse(self.controller.send('preserve draft'))
            self.assertEqual(self.controller.selected_image_path,'synthetic-unsent.png')
            self.assertFalse(self.controller.request_in_progress)
            self.controller.clear_image()
            self.assertTrue(self.controller.send('停止回复'))
        finally:
            release.set()
            for w in workers:w.join(3)
        self.controller.clear_image();self.controller.poll()
        self.assertEqual(len(self.rows()),0)
        self.model.side_effect=None
        self.assertTrue(self.controller.send('new accepted'))
        for w in workers:w.join(3)
        self.controller.poll()
        self.assertEqual(len(self.rows()),1)

    def test_connection_check_shares_capacity_and_close_keeps_running_slots(self):
        from unittest.mock import Mock,patch
        for n in range(4):
            self.controller.new_conversation('synthetic '+str(n))
            self.assertTrue(self.controller.send('synthetic'))
        self.assertEqual(self.controller.worker_budget.active,4)
        with patch('ui.controller.create_provider') as provider:
            self.controller.check_connection(self.controller.user_settings)
            provider.assert_not_called()
        self.assertEqual(len(self.jobs.jobs),4)
        self.assertIn('稍后',self.controller.poll().connection_checks[0].message)
        self.controller.close()
        self.assertEqual(self.controller.worker_budget.active,4)
        while self.jobs.jobs:self.jobs.run()
        self.assertEqual(self.controller.worker_budget.active,0)

class RuntimeBudgetTests(unittest.TestCase):
    def setUp(self):
        from autonomous_presence_test import RuntimeTests
        RuntimeTests.setUp(self)

    def test_proactive_task_cannot_exceed_shared_budget(self):
        for _ in range(4):
            self.controller.worker_thread_factory(target=lambda:None).start()
        self.runtime.evaluate()
        self.assertEqual(len(self.jobs.jobs),4)
        self.assertIsNone(self.runtime.inflight)
        while self.jobs.jobs:self.jobs.run()
        self.assertEqual(self.controller.worker_budget.active,0)

class BudgetTests(unittest.TestCase):
    def test_start_failure_and_target_failure_release_capacity(self):
        from core.worker_budget import WorkerBudget
        b=WorkerBudget(1)
        def broken(**kw):raise RuntimeError('synthetic start')
        with self.assertRaises(RuntimeError):b.thread(broken,target=lambda:None).start()
        self.assertEqual(b.active,0)
        def immediate(target):
            return type('Job',(),{'start':lambda _:target()})()
        def fail():raise ValueError('synthetic target')
        with self.assertRaises(ValueError):b.thread(immediate,target=fail).start()
        self.assertEqual(b.active,0)
        b.thread(immediate,target=lambda:None).start()
        self.assertEqual(b.active,0)

    def test_closed_budget_does_not_construct_thread(self):
        from core.worker_budget import WorkerBudget,WorkerCapacityError
        from unittest.mock import Mock
        b=WorkerBudget();b.close();factory=Mock()
        with self.assertRaises(WorkerCapacityError):b.thread(factory,target=lambda:None).start()
        factory.assert_not_called()

if __name__=='__main__':unittest.main()
