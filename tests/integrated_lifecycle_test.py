"""Cross-path offline integration with native Windows contention and synthetic state."""
import os
import threading
import unittest
from unittest.mock import patch
import memory
from relationship import get_relationship
import deferred_analysis_test as d

@unittest.skipUnless(os.name=='nt','native Windows replace contention')
class IntegrationTests(unittest.TestCase):
    setUp=d.DeferredAnalysisTests.setUp
    rows=d.DeferredAnalysisTests.rows
    saturate=d.DeferredAnalysisTests.saturate
    finish=d.DeferredAnalysisTests.finish

    def settings_file(self):
        service=self.controller.settings_service
        service.save(self.controller.user_settings)
        return service.path,service.path.read_bytes()

    def test_failed_model_save_drops_pending_but_keeps_capacity_and_original(self):
        path,original=self.settings_file();saved=self.controller.user_settings
        self.saturate()
        with path.open('r',encoding='utf-8'):
            with self.assertRaises(PermissionError):
                self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
        self.assertIsNone(self.controller._pending_analysis)
        self.assertEqual(self.controller.worker_budget.active,4)
        self.assertEqual(self.controller.user_settings,saved)
        self.assertEqual(path.read_bytes(),original)
        self.assertFalse(self.controller.send('synthetic blocked'))
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])
        self.assertTrue(self.controller.send('new valid synthetic'))
        self.controller.invalidate_reply();self.finish()

    def test_transient_model_save_retries_and_drops_old_memory_intent(self):
        path,_=self.settings_file();self.saturate()
        reader=path.open('r',encoding='utf-8');self.addCleanup(reader.close)
        original=os.replace;errors=[]
        def retry(src,dst):
            try:return original(src,dst)
            except OSError as exc:
                errors.append(exc.winerror);reader.close();raise
        with patch('settings.os.replace',side_effect=retry):
            self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
        self.assertEqual(errors,[5]);self.assertEqual(self.controller.user_settings.text_provider,'ollama')
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])
        self.assertEqual(self.controller.worker_budget.active,0)

    def test_failed_background_disable_preserves_valid_ordinary_analysis(self):
        path,original=self.settings_file();self.saturate()
        with path.open('r',encoding='utf-8'):
            with self.assertRaises(PermissionError):self.controller.set_background_settings(background_enabled=False)
        self.assertFalse(self.controller.user_settings.background_enabled)
        self.assertEqual(path.read_bytes(),original)
        self.assertIsNotNone(self.controller._pending_analysis)
        self.finish();self.analysis.assert_called_once()
        self.assertEqual(len(memory.load_memories()),1)
        self.assertEqual(get_relationship()['trust'],self.before+1)
        self.assertFalse(self.controller.user_settings.background_enabled)

    def test_successful_background_disable_does_not_duplicate_analysis(self):
        self.settings_file();self.saturate()
        self.controller.set_background_settings(background_enabled=False)
        self.finish()
        for _ in range(5):self.controller.poll()
        self.analysis.assert_called_once()
        self.assertEqual(len(memory.load_memories()),1)
        self.assertEqual(get_relationship()['trust'],self.before+1)

    def test_close_after_failed_model_save_has_no_late_writes(self):
        path,original=self.settings_file();self.saturate()
        with path.open('r',encoding='utf-8'):
            with self.assertRaises(PermissionError):self.controller.save_settings(self.controller.user_settings)
        self.controller.close();self.finish()
        self.assertEqual(self.controller.worker_budget.active,0)
        self.assertTrue(self.controller._proposal_queue.empty())
        self.assertEqual(memory.load_memories(),[])
        self.assertEqual(path.read_bytes(),original)

    def test_real_workers_stay_bounded_across_native_save_retry_and_switch(self):
        path,_=self.settings_file()
        release=threading.Event();condition=threading.Condition();entered=[];workers=[]
        def blocked(*a):
            with condition:entered.append(1);condition.notify_all()
            if not release.wait(15):raise AssertionError('test release timeout')
            return 'synthetic old reply'
        self.model.side_effect=blocked
        def factory(**kw):
            worker=threading.Thread(daemon=True,**kw);workers.append(worker);return worker
        self.controller._thread_factory=factory
        try:
            for n in range(4):
                self.controller.new_conversation('synthetic '+str(n))
                self.assertTrue(self.controller.send('synthetic input'))
                with condition:self.assertTrue(condition.wait_for(lambda:len(entered)==n+1,3))
            reader=path.open('r',encoding='utf-8');self.addCleanup(reader.close)
            original=os.replace;errors=[]
            def retry(src,dst):
                try:return original(src,dst)
                except OSError as exc:
                    errors.append(exc.winerror);reader.close();raise
            with patch('settings.os.replace',side_effect=retry):
                self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
            self.controller.new_conversation('synthetic destination')
            self.assertFalse(self.controller.send('preserved unsent draft'))
            self.assertEqual(errors,[5])
            self.assertEqual(sum(w.is_alive() for w in workers),4)
            self.assertEqual(len(self.rows('user')),4)
        finally:
            release.set()
            for worker in workers:worker.join(4)
        self.assertFalse(any(w.is_alive() for w in workers))
        self.controller.poll();self.assertEqual(len(self.rows()),0)
        self.model.side_effect=None
        self.assertTrue(self.controller.send('new valid synthetic'))
        for worker in workers:worker.join(4)
        self.controller.poll()
        for worker in workers:worker.join(4)
        self.controller.poll()
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.controller.worker_budget.active,0)

if __name__=='__main__':unittest.main()
