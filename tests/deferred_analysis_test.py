"""Capacity deferral must preserve valid memory/state and reject stale work."""
import unittest
import memory
from relationship import get_relationship
import presence_a_test as f

class DeferredAnalysisTests(unittest.TestCase):
    setUp=f.SliceA.setUp
    rows=f.SliceA.rows

    def saturate(self):
        self.apply_patch.stop()
        self.analysis.return_value={'state':dict(happiness=1,sadness=0,anger=0,trust=1,familiarity=0,closeness=0),
            'memory':dict(action='add',memory_id=None,content='用户喜欢古典音乐',category='preference'),'title':''}
        self.before=get_relationship()['trust']
        self.assertTrue(self.controller.send('我喜欢古典音乐。'))
        self.jobs.run()
        for _ in range(4):self.controller.worker_thread_factory(target=lambda:None).start()
        self.controller.poll()
        self.assertEqual(len(self.rows()),1)
        self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])

    def finish(self):
        while self.jobs.jobs:self.jobs.run()
        self.controller.poll()
        while self.jobs.jobs:self.jobs.run()
        self.controller.poll()

    def test_valid_analysis_retries_after_capacity_returns_once(self):
        self.saturate();self.finish()
        self.analysis.assert_called_once()
        self.assertEqual(len(memory.load_memories()),1)
        self.assertEqual(get_relationship()['trust'],self.before+1)
        with memory.database_connection() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM character_expression_event').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM presence_analysis').fetchone()[0],1)
        for _ in range(3):self.controller.poll()
        self.assertEqual(get_relationship()['trust'],self.before+1)

    def test_repeated_poll_keeps_one_intent_and_one_analysis(self):
        self.saturate()
        for _ in range(12):self.controller.poll()
        self.assertEqual(len(self.jobs.jobs),4)
        self.assertEqual(self.controller.worker_budget.active,4)
        self.jobs.run();self.controller.poll()
        self.assertEqual(len(self.jobs.jobs),4)
        self.assertEqual(self.controller.worker_budget.active,4)
        self.finish();self.analysis.assert_called_once()
        self.assertEqual(len(memory.load_memories()),1)

    def test_navigation_or_cancellation_drops_pending(self):
        self.saturate();self.controller.new_conversation('synthetic B')
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])
        self.assertEqual(get_relationship()['trust'],self.before)

    def test_model_settings_change_drops_pending(self):
        self.saturate()
        self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])

    def test_stop_drops_pending_even_with_all_slots_busy(self):
        self.saturate();self.assertTrue(self.controller.send('停止回复'))
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])

    def test_close_releases_pending_reference(self):
        self.saturate();self.controller.close()
        self.assertIsNone(self.controller._pending_analysis)
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(self.controller.worker_budget.active,0)

    def test_deleted_committed_receipt_blocks_retry(self):
        self.saturate()
        with memory.database_connection() as c:c.execute('DELETE FROM presence_reply')
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])

    def test_switch_during_generation_still_blocks_late_state(self):
        self.saturate()
        proposal=self.analysis.return_value
        def late(*a):
            self.controller.new_conversation('synthetic B')
            return proposal
        self.analysis.side_effect=late
        self.finish();self.analysis.assert_called_once()
        self.assertEqual(memory.load_memories(),[])
        self.assertEqual(get_relationship()['trust'],self.before)

    def test_new_user_generation_does_not_replay_previous_intent(self):
        self.saturate()
        self.jobs.run()
        self.assertTrue(self.controller.send('新的合成输入'))
        self.assertIsNone(self.controller._pending_analysis)
        self.controller.invalidate_reply();self.finish()
        self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])

    def test_provider_snapshot_changed_without_navigation_is_rejected(self):
        self.saturate();self.provider_patch.stop()
        self.finish();self.analysis.assert_not_called()
        self.assertEqual(memory.load_memories(),[])

    def test_prepared_late_proposal_does_not_change_new_context(self):
        self.saturate()
        while self.jobs.jobs:self.jobs.run()
        self.controller.poll();self.jobs.run()
        self.assertFalse(self.controller._proposal_queue.empty())
        self.controller.new_conversation('synthetic B');self.controller.poll()
        self.assertEqual(memory.load_memories(),[])
        self.assertEqual(get_relationship()['trust'],self.before)

    def test_actual_analysis_failure_is_not_retried_forever(self):
        self.saturate();self.analysis.side_effect=RuntimeError('synthetic failure')
        self.finish()
        for _ in range(10):self.controller.poll()
        self.analysis.assert_called_once()
        self.assertIsNone(self.controller._pending_analysis)
        self.assertEqual(memory.load_memories(),[])

if __name__=='__main__':unittest.main()
