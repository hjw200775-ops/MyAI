"""End-to-end offline active pipeline, real temporary SQLite, fake OS/provider."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import threading
import unittest
from unittest.mock import patch, Mock

import memory
from context import ContextBuilder
from core.active_companion import ActiveCompanion, UIState, explicit_plan
from core.proactive_delivery import DeliveryService, DeliveryBlocked
from llm.config import LLMConfig
from llm.diagnostics import ProviderCallError
from ui.controller import ChatController
from ui.models import MessageKind
from user_activity import ActivityState


class Clock:
    def __init__(self):
        self.wall = datetime(2026,10,17,9,tzinfo=timezone.utc)
        self.mono = 0
    def now(self): return self.wall
    def advance(self, seconds):
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds


class Threads:
    def __init__(self): self.jobs=[]
    def __call__(self, target, args=(), **kw):
        return type('Deferred',(),{'start':lambda _s:self.jobs.append(lambda:target(*args))})()
    def run(self):
        job=self.jobs.pop(0)
        worker=threading.Thread(target=job)
        worker.start();worker.join(timeout=5)
        if worker.is_alive(): raise AssertionError('worker did not finish')


class Provider:
    def __init__(self, provider='ollama'):
        self.config=LLMConfig(provider=provider,model='offline-test')
        self.calls=[]
        self.validation_calls=[]
        self.raw=json.dumps({'send':True,'text':'之前你提到准备面试，祝准备过程顺利。'},ensure_ascii=False)
        self.error=None
    def chat(self, messages, **kw):
        if messages and '独立主动消息策略验证器' in messages[0].get('content',''):
            self.validation_calls.append((threading.get_ident(),messages,kw))
            return json.dumps(dict(decision='ALLOW',topic_ids=[],boundary_ids=[],evidence=''))
        self.calls.append((threading.get_ident(),messages,kw))
        if self.error: raise self.error
        return self.raw


class Activity:
    def __init__(self): self.state=ActivityState(120,None,'pid:123',False,False,True)
    def read(self, now): return self.state


class Fullscreen:
    def __init__(self):self.value=False
    def read(self):return self.value


class PipelineTests(unittest.TestCase):
    def setUp(self):
        with memory.database_connection() as conn:
            for table in ('proactive_fault','proactive_quota','proactive_sent','proactive_control','pending_actions','conversations','memories'):
                if conn.execute('SELECT 1 FROM sqlite_master WHERE name=?',(table,)).fetchone():
                    conn.execute('DELETE FROM '+table)
        self.clock=Clock();self.threads=Threads()
        self.controller=ChatController(thread_factory=self.threads)
        # Explicit Phase-1 compatibility fixture; application defaults use autonomy.
        self.controller.user_settings=replace(self.controller.user_settings,proactive_enabled=True,proactive_notice_seen=True,
                                              presence_enabled=False,presence_shadow_mode=True)
        self.controller.proactive_enabled=True
        self.controller.companion=self.controller.companion.update(proactive_enabled=True)
        self.cid=self.controller.conversation_id
        self.source=memory.save_message(self.cid,'user','明天准备参加面试，今天在准备。')
        with memory.database_connection() as conn:
            conn.execute('UPDATE messages SET created_at=? WHERE id=?',((self.clock.now()-timedelta(hours=2)).isoformat(),self.source))
        self.delivery=DeliveryService(memory.DB_PATH,'UTC',utc=self.clock.now,monotonic=lambda:self.clock.mono)
        self.ui=UIState('',True);self.activity=Activity();self.fullscreen=Fullscreen()
        self.provider=Provider();self.selected=self.provider
        self.runtime=ActiveCompanion(self.controller,self.delivery,lambda:self.ui,
                    self.activity,self.fullscreen,thread_factory=self.threads,provider_getter=lambda:self.selected)
        self.addCleanup(self.close)
        self.never_chat=patch('ai.chat',side_effect=AssertionError('no fabricated chat'))
        self.never_vision=patch('ai._vision_chat',side_effect=AssertionError('no vision'))
        self.never_post=patch('ui.controller.process_post_reply_tasks',side_effect=AssertionError('no post analysis'))
        for guard in (self.never_chat,self.never_vision,self.never_post):guard.start();self.addCleanup(guard.stop)
    def close(self):
        if not self.runtime.closed:self.runtime.close()
    def prepare(self):
        self.runtime.evaluate()
        self.clock.advance(600)
        self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.inflight)
        return self.runtime.inflight
    def finish(self):
        self.threads.run()
        return self.runtime.pump()
    def sent(self):
        with memory.database_connection() as conn:
            return conn.execute('SELECT COUNT(*) FROM proactive_sent').fetchone()[0]
    def test_end_to_end_fixed_provider_and_proactive_history(self):
        request=self.prepare()
        self.assertEqual(self.sent(),0)
        events=self.finish()
        self.assertEqual(self.sent(),1);self.assertEqual(len(events),1)
        self.assertNotEqual(self.provider.calls[0][0],threading.get_ident())
        self.assertIs(request.provider,self.provider)
        history=self.controller.history()
        self.assertEqual([m.kind for m in history],[MessageKind.USER,MessageKind.PROACTIVE])
        self.assertFalse(self.controller.request_in_progress)
        with memory.database_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages WHERE role='user'").fetchone()[0],1)
            self.assertEqual(conn.execute('SELECT status FROM pending_actions WHERE id=?',(request.ticket.action_id,)).fetchone()[0],'completed')
        self.assertEqual(self.runtime.pump(),events)  # Notification not acknowledged yet.
        self.runtime.acknowledge(events[0].message_id)
        self.assertEqual(self.runtime.pump(),[])
        self.assertEqual(len(self.provider.calls),1)
    def test_no_generation_until_notice_acknowledged(self):
        self.controller.user_settings=replace(self.controller.user_settings,proactive_notice_seen=False)
        self.runtime.evaluate();self.clock.advance(600);self.runtime.evaluate()
        self.assertEqual(self.threads.jobs,[]);self.assertEqual(self.sent(),0)
        self.controller.acknowledge_proactive_notice()
        self.runtime.evaluate();self.clock.advance(600);self.runtime.evaluate()
        self.assertIsNotNone(self.runtime.inflight)
    def test_disable_after_generation_then_enable_discards(self):
        self.prepare();self.threads.run()
        self.controller.set_proactive_enabled(False);self.controller.set_proactive_enabled(True)
        self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_switch_away_and_back_discards(self):
        self.prepare();self.threads.run()
        self.controller.new_conversation();self.controller.switch_conversation(self.cid)
        self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_provider_away_and_back_discards_even_same_object(self):
        self.prepare();self.threads.run()
        self.controller.save_settings(replace(self.controller.user_settings,text_provider='deepseek'))
        self.controller.save_settings(replace(self.controller.user_settings,text_provider='ollama'))
        self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_external_provider_change_discards_fixed_old_response(self):
        self.prepare();old=self.provider
        self.selected=Provider('deepseek')
        self.finish()
        self.assertEqual(len(old.calls),1);self.assertEqual(self.selected.calls,[])
        self.assertEqual(self.sent(),0)

    def test_global_provider_away_and_back_rejects_old_generation(self):
        from llm import set_default_provider, get_text_provider_version
        self.prepare();self.threads.run()
        before=get_text_provider_version()
        set_default_provider(self.provider);set_default_provider(Provider('deepseek'));set_default_provider(self.provider)
        self.assertGreater(get_text_provider_version(),before)
        self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_input_edit_then_clear_is_still_stale(self):
        self.prepare();self.threads.run()
        self.controller.invalidate_proactive();self.ui=UIState('typing',True)
        self.controller.invalidate_proactive();self.ui=UIState('',True)
        self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_new_image_and_deleted_conversation_discard(self):
        self.prepare();self.threads.run()
        self.controller.set_image('offline-image.png')
        self.runtime.pump();self.assertEqual(self.sent(),0)
        self.controller.delete_conversation(self.cid)
        self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_fresh_busy_fullscreen_unknown_or_hidden_blocks(self):
        for condition in ('busy','fullscreen','unknown','hidden','request','draft'):
            with self.subTest(condition=condition):
                self.runtime.cancel_pending();self.runtime.inflight=None
                self.ui=UIState('',True);self.fullscreen.value=False
                self.activity.state=ActivityState(120,None,None,False,False,True)
                self.controller.request_in_progress=False
                # Use a new explicit source to avoid cancellation debounce.
                self.source=memory.save_message(self.cid,'user','今天准备面试。')
                with memory.database_connection() as conn:
                    conn.execute('UPDATE messages SET created_at=? WHERE id=?',((self.clock.now()-timedelta(hours=2)).isoformat(),self.source))
                self.prepare();self.threads.run()
                if condition=='busy':self.activity.state=ActivityState()
                if condition=='fullscreen':self.fullscreen.value=True
                if condition=='unknown':self.fullscreen.value=None
                if condition=='hidden':self.ui=UIState('',False)
                if condition=='request':self.controller.request_in_progress=True
                if condition=='draft':self.ui=UIState('draft',True)
                self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_source_changed_without_ui_event_fails_transaction_gate(self):
        self.prepare();self.threads.run()
        with memory.database_connection() as conn:
            conn.execute('UPDATE messages SET content=? WHERE id=?',('不要提醒面试。',self.source))
        self.runtime.pump();self.assertEqual(self.sent(),0)
    def test_generation_failure_local_wait_and_retry_no_cloud(self):
        self.provider.error=ProviderCallError('private configuration')
        request=self.prepare();self.finish()
        self.assertEqual(self.sent(),0)
        self.assertEqual(self.runtime.status,'等待本地模型恢复')
        self.assertEqual(self.runtime.timeline.get(request.ticket.action_id)['status'],'deferred')
        self.provider.error=None;self.clock.advance(60);self.runtime.evaluate();self.finish()
        self.assertEqual(self.sent(),1);self.assertEqual(len(self.provider.calls),2)
    def test_bad_json_blank_silent_and_pressure_never_saved(self):
        for raw in ('transport error', '{"send":true,"text":""}',
                    '{"send":false,"text":"ignored"}', '{"send":true,"text":"为什么不回复我"}',
                    '{"send":true,"text":"怎么突然就催我回消息了，是不是有什么急事？"}'):
            self.provider.raw=raw
            # Fresh reason, no old task resurrection.
            mid=memory.save_message(self.cid,'user','明天准备面试。')
            with memory.database_connection() as conn:
                conn.execute('UPDATE messages SET created_at=? WHERE id=?',((self.clock.now()-timedelta(hours=2)).isoformat(),mid))
            self.prepare();self.finish();self.assertEqual(self.sent(),0)
    def test_cooldown_checked_before_generation(self):
        self.prepare();self.finish()
        self.clock.advance(599)
        self.runtime.evaluate();self.assertEqual(len(self.provider.calls),1)
        self.assertIsNone(self.runtime.inflight)
    def test_dry_run_no_message_no_sent_no_completed(self):
        self.runtime.dry_run=True;request=self.prepare();self.finish()
        self.assertEqual(self.sent(),0)
        self.assertNotEqual(self.runtime.timeline.get(request.ticket.action_id)['status'],'completed')
    def test_shutdown_cancels_late_worker(self):
        self.prepare();self.runtime.close();self.threads.run()
        self.assertEqual(self.runtime.pump(),[]);self.assertEqual(self.sent(),0)
    def test_worker_cannot_call_final_gate(self):
        self.prepare();errors=[]
        def worker():
            try:self.runtime.pump()
            except DeliveryBlocked:errors.append(True)
        job=threading.Thread(target=worker);job.start();job.join()
        self.assertEqual(errors,[True])
    def test_pure_text_snapshot_omits_images_pid_and_unrelated_memories(self):
        memory.save_message(self.cid,'user','image-caption-private','photo.png')
        # Latest source must still be real text, not image-only or caption.
        mid=memory.save_message(self.cid,'user','明天准备面试。')
        with memory.database_connection() as conn:
            conn.execute('UPDATE messages SET created_at=? WHERE id=?',((self.clock.now()-timedelta(hours=2)).isoformat(),mid))
        memory.save_memory('喜欢面试前复习','preference');memory.save_memory('不相关私密资料','other')
        self.prepare();self.finish()
        payload=json.dumps(self.provider.calls[0][1],ensure_ascii=False)
        self.assertNotIn('photo.png',payload);self.assertNotIn('image-caption-private',payload)
        self.assertNotIn('pid:123',payload);self.assertNotIn('不相关私密资料',payload)
        self.assertIn('喜欢面试前复习',payload)
        self.assertTrue(all(isinstance(m['content'],str) for m in self.provider.calls[0][1]))
    def test_no_concrete_reason_means_no_candidate(self):
        with memory.database_connection() as conn:
            conn.execute('UPDATE messages SET content=? WHERE id=?',('你好。',self.source))
        self.runtime.evaluate();self.clock.advance(600);self.runtime.evaluate()
        self.assertIsNone(self.runtime.inflight)
        self.assertFalse(explicit_plan('不要提醒我明天面试'))
    def test_recent_user_interaction_other_conversation_invalidates(self):
        self.prepare();self.threads.run()
        other=memory.create_conversation()
        memory.save_message(other,'user','now')
        self.runtime.pump();self.assertEqual(self.sent(),0)

    def test_fresh_task_can_send_after_session_version_changes(self):
        self.prepare();self.threads.run()
        self.controller.switch_conversation(self.cid)
        self.runtime.pump();self.assertEqual(self.sent(),0)
        mid=memory.save_message(self.cid,'user','明天准备参加面试。')
        with memory.database_connection() as conn:
            conn.execute('UPDATE messages SET created_at=? WHERE id=?',((self.clock.now()-timedelta(hours=2)).isoformat(),mid))
        self.prepare();self.finish();self.assertEqual(self.sent(),1)

    def test_selected_memory_removed_without_event_invalidates(self):
        memory.save_memory('面试准备喜欢先复习','preference')
        self.prepare();self.threads.run()
        with memory.database_connection() as conn:
            conn.execute('DELETE FROM memories')
        self.runtime.pump();self.assertEqual(self.sent(),0)

    def test_provider_config_mutation_is_stale(self):
        self.prepare();self.threads.run()
        self.provider.config=replace(self.provider.config,model='changed')
        self.runtime.pump();self.assertEqual(self.sent(),0)

    def test_authentication_failure_pauses_until_explicit_settings_save(self):
        from llm.diagnostics import LocalValidationError
        self.provider.error=LocalValidationError('redacted')
        self.prepare();self.finish()
        self.clock.advance(7200);self.runtime.evaluate()
        self.assertEqual(len(self.provider.calls),1)
        self.assertIsNotNone(self.runtime.provider_fault)
        self.controller.save_settings(self.controller.user_settings)
        self.assertIsNone(self.runtime.provider_fault)

    def test_expired_memory_is_omitted_without_retention_writes(self):
        with memory.database_connection() as conn:
            stamp=(self.clock.now()-timedelta(hours=3)).isoformat()
            conn.execute("INSERT INTO memories(content,category,created_at,updated_at,retention_category,retention_status,expires_at) VALUES('面试私密过期资料','other',?,?,'temporary_state_or_plan','active',?)",(stamp,stamp,stamp))
        self.prepare();self.finish()
        self.assertNotIn('面试私密过期资料',json.dumps(self.provider.calls[0][1],ensure_ascii=False))
        with memory.database_connection() as conn:
            self.assertEqual(conn.execute('SELECT retention_status FROM memories').fetchone()[0],'active')

    def test_duplicate_content_is_rejected_inside_transaction(self):
        self.prepare();self.finish();self.assertEqual(self.sent(),1)
        self.runtime.acknowledge(next(iter(self.runtime.notifications)))
        self.clock.advance(3600)
        mid=memory.save_message(self.cid,'user','今天计划参加面试。')
        with memory.database_connection() as conn:
            conn.execute('UPDATE messages SET created_at=? WHERE id=?',((self.clock.now()-timedelta(hours=2)).isoformat(),mid))
        self.prepare();self.finish();self.assertEqual(self.sent(),1)

    def test_ui_notification_failure_retries_original_id_without_new_send(self):
        from types import SimpleNamespace
        from ui.main_window import MainWindow
        from ui.models import PollResult
        self.prepare();events=self.finish()
        page=Mock();page.on_proactive.side_effect=[RuntimeError('draw failed'),True]
        root=SimpleNamespace(controller=self.controller,chat_page=page,_connection_listeners=[],
             _proactive_value=Mock(),_proactive_switch=Mock(),settings_page=Mock(),after=Mock(),_poll=Mock())
        MainWindow._poll(root)
        self.assertIn(events[0].message_id,self.runtime.notifications)
        MainWindow._poll(root)
        self.assertEqual(self.runtime.notifications,{})
        self.assertEqual(self.sent(),1);self.assertEqual(len(self.provider.calls),1)

    def test_runtime_adapter_reuses_saved_zone_and_attaches_destroy(self):
        from core.companion_runtime import attach_companion
        self.runtime.close()
        app=Mock();app.current_page='chat'
        with patch('tzlocal.get_localzone_name',side_effect=AssertionError('must use saved zone')):
            attached=attach_companion(app,self.controller)
        self.assertIsNotNone(attached)
        self.addCleanup(attached.close)
        self.assertEqual(self.controller.proactive_zone,'UTC')
        self.assertIn('<Destroy>',[call.args[0] for call in app.bind.call_args_list])

    def test_partial_runtime_initialization_cannot_break_controller_poll(self):
        import sqlite3
        from core.companion_runtime import attach_companion
        self.runtime.close()
        with patch.object(DeliveryService,'set_enabled',side_effect=sqlite3.OperationalError('busy')):
            self.assertIsNone(attach_companion(Mock(),self.controller))
        self.assertIsNone(self.controller.proactive_runtime)
        self.assertIsNone(self.controller.proactive_delivery)
        self.controller.poll()

    def test_busy_final_review_defers_without_extending_expiry(self):
        request=self.prepare();self.threads.run()
        before=self.runtime.timeline.get(request.ticket.action_id)
        self.fullscreen.value=True
        self.runtime.pump()
        after=self.runtime.timeline.get(request.ticket.action_id)
        self.assertEqual(after['status'],'deferred')
        self.assertEqual(after['expires_at'],before['expires_at'])
        self.assertEqual(self.sent(),0)

    def test_time_corruption_does_not_stop_ordinary_controller_poll(self):
        with self.delivery.connection() as conn:
            conn.execute("UPDATE proactive_control SET high_utc='bad' WHERE id=1")
        self.runtime.pump()
        from ui.models import ReplyEvent
        self.controller.request_in_progress=True
        self.controller._result_queue.put(ReplyEvent(self.cid,'ordinary failure',None,False))
        result=self.controller.poll()
        self.assertEqual(result.replies[0].reply,'ordinary failure')
        self.assertFalse(self.controller.request_in_progress)
        self.assertEqual(self.sent(),0)

    def test_close_after_commit_keeps_count_and_original_notification(self):
        self.prepare();events=self.finish()
        self.controller.set_proactive_enabled(False)
        self.assertEqual(self.sent(),1)
        self.assertEqual(self.runtime.pump(),events)


class MessageFlowTests(unittest.TestCase):
    def test_proactive_view_does_not_touch_normal_request_widgets(self):
        from ui.chat_view import ChatPage
        page=Mock()
        page.controller.conversation_id=7
        page.controller.request_in_progress=False
        page.bubbles=[]
        page.window.items=[]
        page.window.fetch_new.return_value=[]
        from core.active_companion import ProactiveMessageEvent
        ChatPage.on_proactive(page,ProactiveMessageEvent(7,42))
        page._remove_thinking.assert_not_called()
        page.set_input_enabled.assert_not_called()
        page.input_panel.focus_input.assert_not_called()
    def test_history_incremental_recovers_more_than_six_messages(self):
        from ui.chat_history import MessageWindow
        controller=ChatController()
        cid=controller.conversation_id
        window=MessageWindow(controller,cid);window.load_latest()
        for n in range(10):memory.save_message(cid,'assistant',f'message {n}')
        self.assertEqual(len(window.fetch_new()),10)
        self.assertEqual(window.fetch_new(),[])

    def test_partial_render_failure_does_not_lose_or_duplicate_committed_ids(self):
        from types import SimpleNamespace
        from ui.chat_view import ChatPage
        from ui.chat_history import MessageWindow
        from ui.models import MessageItem
        from core.active_companion import ProactiveMessageEvent
        items=[MessageItem(MessageKind.PROACTIVE,'one',message_id=101),
               MessageItem(MessageKind.PROACTIVE,'two',message_id=102)]
        source=SimpleNamespace(history_since=lambda cid,after:[m for m in items if m.message_id>(after or 0)])
        window=MessageWindow(source,7)
        page=SimpleNamespace(controller=SimpleNamespace(conversation_id=7,request_in_progress=False),window=window,bubbles=[],
             _remove_greeting=Mock(),panel=Mock(),_refresh_title=Mock())
        failed=[False]
        def append(item):
            if item.message_id==102 and not failed[0]:
                failed[0]=True
                raise RuntimeError('temporary renderer failure')
            page.bubbles.append(SimpleNamespace(item=item))
        page._append=append
        with self.assertRaises(RuntimeError):ChatPage.on_proactive(page,ProactiveMessageEvent(7,102))
        ChatPage.on_proactive(page,ProactiveMessageEvent(7,102))
        self.assertEqual([b.item.message_id for b in page.bubbles],[101,102])

    def test_fullscreen_geometry_known_unknown_and_own_window(self):
        import os
        from types import SimpleNamespace
        from core.fullscreen import WindowsFullscreenProvider
        class Function:
            def __init__(self, fn):self.fn=fn
            def __call__(self,*args):return self.fn(*args)
        owner=[os.getpid()+1];rectangle=[(0,0,1920,1080)]
        def process(hwnd,pointer):pointer._obj.value=owner[0];return 1
        def monitor(handle,pointer):
            obj=pointer._obj.monitor
            obj.left,obj.top,obj.right,obj.bottom=0,0,1920,1080
            return 1
        def rect(handle,pointer):
            obj=pointer._obj
            obj.left,obj.top,obj.right,obj.bottom=rectangle[0]
            return 1
        user=SimpleNamespace(GetForegroundWindow=Function(lambda:1),
             GetWindowThreadProcessId=Function(process),GetShellWindow=Function(lambda:2),
             GetDesktopWindow=Function(lambda:3),MonitorFromWindow=Function(lambda *a:4),
             GetMonitorInfoW=Function(monitor),GetWindowRect=Function(rect))
        with patch('core.fullscreen.sys.platform','win32'),patch('ctypes.WinDLL',return_value=user):
            provider=WindowsFullscreenProvider()
            self.assertIs(provider.read(),True)
            rectangle[0]=(100,100,900,800);self.assertIs(provider.read(),False)
            owner[0]=os.getpid();self.assertIs(provider.read(),False)
        with patch('core.fullscreen.sys.platform','linux'):
            self.assertIsNone(WindowsFullscreenProvider().read())


if __name__=='__main__':unittest.main()
