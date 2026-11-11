"""Measure production controller thread admission with blocking fake generation."""
import json
import os
from pathlib import Path
import threading
import unittest
import presence_a_test as f

class PeakTests(unittest.TestCase):
    setUp=f.SliceA.setUp

    def test_three_rapid_switch_rounds_release_all_workers(self):
        evidence=[]
        for count in (8,16,32):
            release=threading.Event();condition=threading.Condition()
            entered=[];workers=[]
            baseline=threading.active_count()
            def blocked(*a,**k):
                with condition:
                    entered.append(threading.get_ident());condition.notify_all()
                if not release.wait(20):raise AssertionError('synthetic release timeout')
                return 'synthetic stale response'
            self.model.side_effect=blocked
            def factory(**kwargs):
                worker=threading.Thread(daemon=True,**kwargs)
                workers.append(worker)
                return worker
            self.controller._thread_factory=factory
            try:
                accepted=0
                for n in range(count):
                    if self.controller.send('synthetic peak '+str(n)):
                        accepted+=1
                        with condition:
                            self.assertTrue(condition.wait_for(lambda:len(entered)==accepted,5))
                    self.controller.save_settings(self.controller.draft_settings(
                        'ollama' if n%2 else 'deepseek','synthetic','http://127.0.0.1:11434'))
                    self.controller.new_conversation('synthetic peak '+str(n))
                peak=sum(w.is_alive() for w in workers)
                self.assertEqual(peak,4)
            finally:
                release.set()
                for worker in workers:worker.join(5)
            remaining=sum(w.is_alive() for w in workers)
            self.assertEqual(remaining,0)
            self.controller.poll()
            self.assertTrue(self.controller._prepared_queue.empty())
            self.assertTrue(self.controller._proposal_queue.empty())
            self.assertFalse(self.controller.request_in_progress)
            evidence.append(dict(requests=count,worker_peak=peak,remaining_workers=remaining,
                active_threads_before=baseline,active_threads_after=threading.active_count()))
        self.controller.close()
        if os.getenv('MYAI_PEAK_EVIDENCE'):
            Path(os.environ['MYAI_PEAK_EVIDENCE']).write_text(json.dumps(evidence,indent=2),encoding='utf-8')

if __name__=='__main__':unittest.main()
