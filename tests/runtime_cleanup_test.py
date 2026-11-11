"""Background mailbox shutdown races using synthetic databases and providers."""
import unittest
from unittest.mock import patch
import autonomous_presence_test as f

class RuntimeCleanup(unittest.TestCase):
    setUp=f.RuntimeTests.setUp
    start=f.RuntimeTests.start
    sent=f.RuntimeTests.sent

    def test_expression_return_after_close_does_not_retain_result(self):
        self.start()
        self.runtime.close()
        self.jobs.run()
        self.assertTrue(self.runtime.queue.empty())
        self.assertEqual(self.sent(),0)

    def test_all_runtime_mailboxes_drop_late_put(self):
        self.runtime.queue.put(object());self.runtime.world_queue.put(object())
        self.runtime.close()
        self.runtime.queue.put(object());self.runtime.world_queue.put(object())
        self.assertTrue(self.runtime.queue.empty())
        self.assertTrue(self.runtime.world_queue.empty())

    def test_owner_is_released_when_cancellation_raises(self):
        with patch.object(self.runtime,'cancel_pending',side_effect=RuntimeError('synthetic cleanup failure')):
            with self.assertRaises(RuntimeError):self.runtime.close()
        self.assertTrue(self.runtime.closed)
        self.assertIsNone(self.delivery.owner.handle)

    def test_controller_mailboxes_close_even_if_runtime_close_raises(self):
        self.controller.proactive_runtime=self.runtime
        with patch.object(self.runtime,'close',side_effect=RuntimeError('synthetic close')):
            with self.assertRaises(RuntimeError):self.controller.close()
        self.controller._prepared_queue.put(object())
        self.assertTrue(self.controller._prepared_queue.empty())

    def test_controller_closes_owner_even_if_invalidation_raises(self):
        self.controller.proactive_runtime=self.runtime
        with patch.object(self.runtime,'cancel_pending',side_effect=RuntimeError('synthetic cancel')):
            with self.assertRaises(RuntimeError):self.controller.close()
        self.assertTrue(self.runtime.closed)
        self.assertIsNone(self.delivery.owner.handle)
        self.controller._prepared_queue.put(object())
        self.assertTrue(self.controller._prepared_queue.empty())

    def test_concurrent_late_publication_releases_payloads(self):
        import threading
        import weakref
        from core.worker_mailbox import CloseableQueue
        class Payload:pass
        q=CloseableQueue();ready=threading.Event();go=threading.Event()
        payload=Payload();ref=weakref.ref(payload)
        def publish(item):
            ready.set();go.wait(2)
            for _ in range(100):q.put(item)
        worker=threading.Thread(target=publish,args=(payload,))
        worker.start();self.assertTrue(ready.wait(2));q.close();go.set()
        worker.join(3);self.assertFalse(worker.is_alive())
        del payload
        self.assertIsNone(ref())
        self.assertTrue(q.empty())

class RapidSwitchCleanup(unittest.TestCase):
    def setUp(self):
        import presence_a_test
        presence_a_test.SliceA.setUp(self)

    def test_inflight_threads_finish_after_rapid_model_session_changes(self):
        from thread_peak_test import PeakTests
        PeakTests.test_three_rapid_switch_rounds_release_all_workers(self)

class TransportCleanup(unittest.TestCase):
    def test_ollama_http_error_response_is_closed(self):
        import io
        from urllib.error import HTTPError
        from llm.ollama import OllamaProvider
        from llm.config import LLMConfig
        from llm.diagnostics import ProviderCallError
        provider=OllamaProvider(LLMConfig(provider='ollama',model='synthetic'))
        for status in (404,500):
            for check in (True,False):
                with self.subTest(status=status,check=check):
                    body=io.BytesIO(b'synthetic')
                    error=HTTPError('http://synthetic.invalid',status,'synthetic',{},body)
                    with patch('llm.ollama.urlopen',side_effect=error):
                        if check:self.assertEqual(provider.check_status().code,'http_error')
                        else:
                            with self.assertRaises(ProviderCallError):provider.chat([])
                    self.assertTrue(body.closed)

if __name__=='__main__':unittest.main()
