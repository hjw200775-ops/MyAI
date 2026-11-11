"""Review regressions: recovery, quota integrity and interleaved UI delivery."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import unittest
from unittest.mock import Mock, patch
from datetime import timedelta
import sqlite3
import active_companion_test as pipeline
import proactive_transaction_test as transaction
import memory
from core.proactive_delivery import DeliveryBlocked, UnknownCommit


class DeliveryReviewTests(unittest.TestCase):
    setUp=transaction.DeliveryTests.setUp
    tearDown=transaction.DeliveryTests.tearDown
    ticket=transaction.DeliveryTests.ticket
    send=transaction.DeliveryTests.send
    counts=transaction.DeliveryTests.counts

    def lose_receipt(self):
        ticket=self.ticket()
        def fault(point):
            if point=='after_commit':raise OSError('lost receipt')
        with self.assertRaises(UnknownCommit):self.send(ticket,fault=fault)
        return ticket

    def test_sub_five_second_raw_rollback_is_rejected(self):
        self.service.preflight()
        self.clock.advance(1)
        self.clock.wall-=timedelta(seconds=1.1)
        with self.assertRaises(DeliveryBlocked):self.service.preflight()

    def test_known_committed_unknown_can_reconcile_with_new_cooldown(self):
        ticket=self.lose_receipt();self.clock.advance(600)
        recovered=self.service.reconcile()
        self.assertEqual(len(recovered),1)
        self.assertIsNone(self.service.blocked)
        self.assertEqual(self.counts(),(1,1))
        self.assertEqual(self.service.commit(ticket,'ignored',final_review=lambda:False),recovered[0][1])
        self.clock.advance(3599)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.clock.advance(1);self.send()
        self.assertEqual(self.counts(),(2,2))

    def test_midnight_reconciliation_preserves_both_reservations(self):
        target=self.clock.wall.replace(hour=23,minute=59,second=58)
        self.clock.advance((target-self.clock.wall).total_seconds())
        self.lose_receipt();self.clock.advance(3)
        self.assertEqual(len(self.service.reconcile()),1)
        with self.service.connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(DISTINCT day) FROM proactive_quota').fetchone()[0],2)
        with self.assertRaises(DeliveryBlocked):self.send()

    def test_unknown_outside_reserved_days_stays_closed(self):
        self.lose_receipt();self.clock.advance(2*86400)
        self.service.reconcile()
        self.assertIsNotNone(self.service.blocked)
        with self.assertRaises(DeliveryBlocked):self.send()

    def test_wrong_day_quota_cannot_release_capacity(self):
        self.send()
        with self.service.connection() as conn:
            conn.execute("UPDATE proactive_quota SET day='2026-10-18'")
        self.clock.advance(3600)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.assertEqual(self.counts(),(1,1))

    def test_dry_run_still_checks_cooldown_and_source(self):
        self.send();ticket=self.ticket()
        with self.assertRaises(DeliveryBlocked):self.send(ticket,dry_run=True)
        self.clock.advance(3600)
        with self.assertRaises(DeliveryBlocked):
            self.service.commit(ticket,'hello',final_review=lambda:True,dry_run=True,validate=lambda conn:False)

    def test_large_history_metadata_does_not_use_one_sql_parameter_per_message(self):
        for n in range(40):memory.save_message(self.cid,'assistant',str(n))
        with self.service.connection() as conn:
            rows=conn.execute('SELECT * FROM messages ORDER BY id').fetchall()
            conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER,10)
            result=memory._mark_proactive_records(conn,rows)
        self.assertEqual(len(result),40)

    def test_midnight_guard_rolls_back_without_any_receipt(self):
        target=self.clock.wall.replace(hour=23,minute=59,second=59)
        self.clock.advance((target-self.clock.wall).total_seconds())
        with self.assertRaisesRegex(DeliveryBlocked,'midnight_guard'):self.send()
        self.assertEqual(self.counts(),(0,0))

    def test_confirmation_ack_loss_recovers_original_id_and_persistent_guard(self):
        def fault(point):
            if point=='after_confirmation':raise OSError('metadata receipt lost')
        with self.assertRaises(UnknownCommit):self.send(fault=fault)
        self.clock.advance(1200)
        recovered=self.service.reconcile()
        self.assertEqual(len(recovered),1)
        with self.service.connection() as conn:
            cutoff=conn.execute('SELECT recovery_not_before_utc FROM proactive_control').fetchone()[0]
        self.assertEqual(cutoff,(self.clock.now()+timedelta(seconds=3600)).isoformat())
        self.assertEqual(self.counts(),(1,1))

    def test_missing_ledger_and_quota_are_detected_from_message_origin(self):
        self.send()
        with self.service.connection() as conn:
            conn.execute('DELETE FROM proactive_quota')
            conn.execute('DELETE FROM proactive_sent')
        self.clock.advance(3600)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.assertEqual(self.counts(),(1,0))

    def test_time_confirmation_does_not_clear_unknown_without_reconciliation(self):
        self.lose_receipt()
        self.clock.advance(1);self.clock.wall-=timedelta(seconds=2)
        with self.assertRaises(DeliveryBlocked):self.service.heartbeat()
        self.service.reconcile()
        self.clock.advance(7200)
        self.service.confirm_corrected_time();self.service.set_enabled(True)
        with self.assertRaises(DeliveryBlocked):self.send()
        self.assertEqual(len(self.service.reconcile()),1)
        with self.assertRaises(DeliveryBlocked):self.send()


class PipelineReviewTests(unittest.TestCase):
    setUp=pipeline.PipelineTests.setUp
    close=pipeline.PipelineTests.close
    prepare=pipeline.PipelineTests.prepare
    finish=pipeline.PipelineTests.finish
    sent=pipeline.PipelineTests.sent

    def test_real_ollama_auth_error_pauses_without_fallback(self):
        from urllib.error import HTTPError
        from llm.ollama import OllamaProvider
        self.selected=OllamaProvider(self.provider.config)
        self.prepare()
        error=HTTPError('http://127.0.0.1:11434/api/chat',401,'secret body',{},None)
        self.addCleanup(error.close)
        with patch('llm.ollama.urlopen',side_effect=error) as transport:
            self.finish()
        self.assertEqual(transport.call_count,1)
        self.assertEqual(self.sent(),0)
        self.assertIsNotNone(self.runtime.provider_fault)
        self.clock.advance(7200);self.runtime.evaluate()
        self.assertEqual(len(self.threads.jobs),0)

    def test_reconciled_commit_is_notified_without_second_model_request(self):
        self.prepare()
        original=self.delivery.commit
        def fail(point):
            if point=='after_commit':raise OSError('lost receipt')
        with patch.object(self.delivery,'commit',side_effect=lambda *a,**kw:original(*a,**kw,fault=fail)):
            self.finish()
        self.assertEqual(self.sent(),1)
        self.runtime.reconcile_delivery()
        events=self.runtime.pump()
        self.assertEqual(len(events),1)
        self.assertEqual(len(self.provider.calls),1)
        self.assertEqual(self.sent(),1)


class UIReviewTests(unittest.TestCase):
    def test_committed_proactive_then_user_reply_preserves_one_user_and_thinking(self):
        from types import SimpleNamespace
        from ui.chat_view import ChatPage
        from ui.chat_history import MessageWindow
        from ui.models import MessageItem, MessageKind, ReplyEvent
        from core.active_companion import ProactiveMessageEvent
        items=[MessageItem(MessageKind.PROACTIVE,'主动消息',message_id=101),
               MessageItem(MessageKind.USER,'新问题',message_id=102)]
        source=SimpleNamespace(history_since=lambda cid,after:[m for m in items if m.message_id>(after or 0)])
        pending=Mock();pending.item=MessageItem(MessageKind.USER,'新问题',persisted=False)
        page=SimpleNamespace(controller=SimpleNamespace(conversation_id=7,request_in_progress=True),
            window=MessageWindow(source,7),bubbles=[pending],_pending_bubble=pending,
            _remove_thinking=Mock(),_remove_greeting=Mock(),panel=Mock(),_refresh_title=Mock(),
            _scroll_to_end=Mock(),set_input_enabled=Mock(),_on_status=Mock())
        page._append=lambda item:page.bubbles.append(SimpleNamespace(item=item))
        self.assertFalse(ChatPage.on_proactive(page,ProactiveMessageEvent(7,101)))
        page._remove_thinking.assert_not_called();pending.destroy.assert_not_called()
        items.append(MessageItem(MessageKind.ASSISTANT,'普通回复',message_id=103))
        page.controller.request_in_progress=False
        ChatPage.on_reply(page,ReplyEvent(7,'普通回复',persisted=True))
        self.assertTrue(ChatPage.on_proactive(page,ProactiveMessageEvent(7,101)))
        pending.destroy.assert_called_once()
        self.assertEqual([b.item.message_id for b in page.bubbles],[101,102,103])

    def test_notification_does_not_consume_in_progress_user_message(self):
        from ui.chat_view import ChatPage
        from core.active_companion import ProactiveMessageEvent
        page=Mock()
        page.controller.conversation_id=1
        page.controller.request_in_progress=True
        page.window.items=[];page.bubbles=[]
        page.window.fetch_new.return_value=[]
        self.assertIs(ChatPage.on_proactive(page,ProactiveMessageEvent(1,5)),False)
        page.window.fetch_new.assert_not_called()


class TransportReviewTests(unittest.TestCase):
    def test_real_ollama_classifies_auth_timeout_and_config_without_network(self):
        import threading
        from urllib.error import HTTPError, URLError
        from llm.ollama import OllamaProvider
        from llm.config import LLMConfig
        from core.proactive_generation import generate
        provider=OllamaProvider(LLMConfig(provider='ollama',model='offline-only'))
        for code,expected in ((401,'configuration_required'),(403,'configuration_required'),
                              (404,'configuration_required'),(500,'waiting_local_model')):
            with self.subTest(code=code):
                error=HTTPError('http://127.0.0.1:11434/api/chat',code,'private',{},None)
                self.addCleanup(error.close)
                with patch('llm.ollama.urlopen',side_effect=error):
                    self.assertEqual(generate(provider,[],threading.Event()),('',expected))
        with patch('llm.ollama.urlopen',side_effect=URLError(TimeoutError())):
            self.assertEqual(generate(provider,[],threading.Event()),('','waiting_local_model'))


if __name__=='__main__':unittest.main()
