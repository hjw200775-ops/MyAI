"""Synthetic cross-conversation/provider races; no live UI or model calls."""
from types import SimpleNamespace
from unittest.mock import Mock,patch
import unittest

import memory
import presence_a_test as f
from ui.chat_view import ChatPage
from ui.models import ReplyEvent


class SessionIsolationTests(unittest.TestCase):
    setUp=f.SliceA.setUp
    rows=f.SliceA.rows

    def test_switch_releases_slot_before_old_worker_returns(self):
        self.controller.send('A会话合成输入')
        old=self.controller._current_reply
        other=self.controller.new_conversation('B')
        self.assertTrue(old[9].is_set())
        self.assertFalse(self.controller.request_in_progress)
        self.assertTrue(self.controller.can_send('B的新输入'))
        self.assertTrue(self.controller.send('B的新输入'))
        self.jobs.run()
        self.controller.poll()
        self.assertTrue(self.controller.request_in_progress)
        self.assertEqual(len(self.rows()),0)
        self.jobs.run();events=self.controller.poll().replies
        self.assertEqual(len(events),1)
        self.assertEqual(events[0].conversation_id,other)
        self.assertTrue(events[0].persisted)
        self.assertEqual(len(self.rows()),1)

    def test_model_switch_releases_slot_and_drops_previous_prepared_body(self):
        self.controller.send('旧模型输入');self.jobs.run()
        self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
        self.assertFalse(self.controller.request_in_progress)
        self.assertTrue(self.controller.send('新模型输入'))
        self.controller.poll()
        self.assertTrue(self.controller.request_in_progress)
        self.assertEqual(len(self.rows()),0)
        self.jobs.run();self.controller.poll()
        self.assertEqual(len(self.rows()),1)

    def test_old_transient_does_not_release_new_request_slot(self):
        self.controller.send('A输入')
        self.controller.send('停止回复')
        self.controller.new_conversation('B')
        self.assertTrue(self.controller.send('B输入'))
        result=self.controller.poll()
        self.assertEqual(result.replies,[])
        self.assertTrue(self.controller.request_in_progress)

    def test_current_conversation_delete_clears_image_and_old_slot(self):
        self.controller.send('A输入')
        self.controller.set_image('synthetic-A.png')
        self.assertTrue(self.controller.delete_conversation(self.cid))
        self.assertIsNone(self.controller.selected_image_path)
        self.assertFalse(self.controller.request_in_progress)
        self.assertTrue(self.controller.can_send('接替会话输入'))
        self.jobs.run();self.controller.poll()
        self.assertEqual(len(self.rows()),0)

    def test_switch_away_and_back_does_not_resurrect_old_generation(self):
        self.controller.send('A输入')
        other=self.controller.new_conversation('B')
        self.controller.switch_conversation(self.cid)
        self.assertTrue(self.controller.send('A新的输入'))
        self.jobs.run();self.controller.poll()
        self.assertTrue(self.controller.request_in_progress)
        self.assertEqual(len(self.rows()),0)
        self.jobs.run();self.controller.poll()
        self.assertEqual(len(self.rows()),1)

    def test_background_proposal_from_previous_context_not_applied(self):
        self.controller.send('A输入');self.jobs.run();self.controller.poll()
        self.assertEqual(len(self.rows()),1)
        self.jobs.run()
        self.controller.new_conversation('B')
        self.controller.poll()
        self.apply.assert_not_called()

    def test_model_change_drops_pending_background_proposal(self):
        self.controller.send('合成输入');self.jobs.run();self.controller.poll()
        self.jobs.run()
        self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
        self.controller.poll()
        self.apply.assert_not_called()

    def test_failed_settings_save_still_drops_old_generation(self):
        self.controller.send('合成输入');self.jobs.run()
        with patch.object(self.controller.settings_service,'save',side_effect=OSError('synthetic')):
            with self.assertRaises(OSError):
                self.controller.save_settings(self.controller.user_settings)
        self.controller.poll();self.assertEqual(len(self.rows()),0)
        self.assertFalse(self.controller.request_in_progress)

    def test_model_switch_notifies_current_view_without_waiting_for_worker(self):
        self.controller.send('合成输入')
        self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
        events=self.controller.poll().replies
        self.assertEqual(len(events),1)
        self.assertEqual(events[0].conversation_id,self.cid)
        self.assertEqual(events[0].reply_epoch,self.controller.reply_epoch)
        self.assertFalse(events[0].persisted)
        self.assertFalse(self.controller.request_in_progress)
        self.jobs.run();self.assertEqual(self.controller.poll().replies,[])

    def test_running_old_worker_keeps_provider_and_cannot_commit_after_switch(self):
        import ai
        first,second=object(),object()
        chosen=[first];seen=[]
        def old_work(*args):
            seen.append(ai._request_provider.get())
            chosen[0]=second
            self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
            self.assertTrue(self.controller.send('新上下文输入'))
            return '旧模型正文'
        with patch('ui.controller.get_default_provider',side_effect=lambda:chosen[0]):
            self.model.side_effect=old_work
            self.controller.send('旧上下文输入');self.jobs.run();self.controller.poll()
            self.assertTrue(self.controller.request_in_progress)
            self.assertEqual(len(self.rows()),0)
            def new_work(*args):
                seen.append(ai._request_provider.get());return '新模型正文'
            self.model.side_effect=new_work
            self.jobs.run();self.controller.poll()
        self.assertEqual(seen,[first,second])
        self.assertEqual([r['content'] for r in self.rows()],['新模型正文'])


class ViewIsolationTests(unittest.TestCase):
    def test_foreign_reply_does_not_change_current_input_or_status(self):
        page=SimpleNamespace(controller=SimpleNamespace(conversation_id=2),window=Mock(),panel=Mock(),
            _remove_thinking=Mock(),_refresh_title=Mock(),set_input_enabled=Mock(),_on_status=Mock())
        ChatPage.on_reply(page,ReplyEvent(1,'A的旧提示'))
        page._remove_thinking.assert_not_called()
        page.set_input_enabled.assert_not_called()
        page._on_status.assert_not_called()

    def test_same_conversation_old_epoch_does_not_touch_new_view(self):
        page=SimpleNamespace(controller=SimpleNamespace(conversation_id=1,reply_epoch=3),window=Mock(),panel=Mock(),
            _remove_thinking=Mock(),_refresh_title=Mock(),set_input_enabled=Mock(),_on_status=Mock())
        ChatPage.on_reply(page,ReplyEvent(1,'旧模型结果',reply_epoch=2))
        page._remove_thinking.assert_not_called()
        page.set_input_enabled.assert_not_called();page._on_status.assert_not_called()

    def test_owned_cancellation_still_clears_thinking(self):
        page=SimpleNamespace(controller=SimpleNamespace(conversation_id=1,reply_epoch=3),
            window=SimpleNamespace(fetch_new=lambda:[]),panel=Mock(),_pending_bubble=None,
            _remove_thinking=Mock(),_refresh_title=Mock(),set_input_enabled=Mock(),_on_status=Mock(),
            _append_transient=Mock(),_scroll_to_end=Mock())
        ChatPage.on_reply(page,ReplyEvent(1,'已停止本次回复。',reply_epoch=3))
        page._remove_thinking.assert_called_once()
        page.set_input_enabled.assert_called_once_with(True)


if __name__=='__main__':unittest.main()
