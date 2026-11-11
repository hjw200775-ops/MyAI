"""Offline background lifecycle. Synthetic DB, fake desktop/tray/providers only."""
from dataclasses import replace
import threading
import unittest
from unittest.mock import Mock,patch
import presence_a_test as a
import memory
from settings import UserSettings, SettingsService
from core.active_companion import UIState, ProactiveMessageEvent
from core.desktop_lifecycle import DesktopLifecycle


class FakeApp:
    def __init__(self):
        self.mode='normal'; self.destroyed=False; self.shown=[]; self.background=False
    def state(self): return self.mode
    def withdraw(self): self.mode='withdrawn'
    def iconify(self): self.mode='iconic'
    def deiconify(self): self.mode='normal'
    def lift(self): pass
    def focus_force(self): pass
    def focus_displayof(self): return None if self.background else self
    def show_conversation(self,cid): self.shown.append(cid)
    def destroy(self): self.destroyed=True

class FakeTray:
    def __init__(self,callback): self.callback=callback; self.alive=True; self.notices=[]; self.paused=[]
    def start(self): return self.alive
    def notify(self,cid,mid): self.notices.append((cid,mid))
    def set_paused(self,value): self.paused.append(value)
    def clear_notification(self): pass
    def close(self): self.alive=False

class Lifecycle(unittest.TestCase):
    def setUp(self):
        a.SliceA.setUp(self)
        self.controller.user_settings=replace(self.controller.user_settings,
            background_enabled=True,background_proactive_enabled=True,notifications_enabled=True)
        self.controller.settings_service.save(self.controller.user_settings)
    pipeline = a.SliceA.pipeline
    advance = a.SliceA.advance
    deliver = a.SliceA.deliver
    rows = a.SliceA.rows

    def desktop(self, alive=True):
        self.app=FakeApp()
        def factory(cb):
            self.tray=FakeTray(cb); self.tray.alive=alive; return self.tray
        self.desktop=DesktopLifecycle(self.app,self.controller,tray_factory=factory)
        self.addCleanup(self.desktop.close)
        return self.desktop

    def test_default_close_hides_without_closing_controller(self):
        d=self.desktop(); d.request_close()
        self.assertEqual(self.app.mode,'withdrawn'); self.assertFalse(self.controller.closed)

    def test_no_tray_close_exits_and_cleans_controller(self):
        d=self.desktop(False); d.request_close()
        self.assertTrue(self.app.destroyed); self.assertTrue(self.controller.closed)
        self.assertTrue(d.closed); self.assertFalse(self.tray.alive)

    def test_background_setting_off_minimizes_without_exit(self):
        d=self.desktop(); self.controller.set_background_settings(background_enabled=False)
        d.request_close(); self.assertEqual(self.app.mode,'iconic')

    def test_tray_lost_after_start_close_exits_and_cancels_late_work(self):
        d=self.desktop(); self.pipeline(welcome=True)
        self.tray.alive=False
        d.request_close()
        self.assertTrue(d.closed); self.assertTrue(self.controller.closed)
        self.assertTrue(self.app.destroyed)
        self.assertTrue(self.controller.proactive_runtime.closed)
        d.enqueue('open',self.cid);d.pump()
        self.assertEqual(self.app.shown,[])

    def test_no_tray_exit_is_idempotent(self):
        d=self.desktop(False)
        with patch.object(self.app,'destroy',wraps=self.app.destroy) as destroy:
            d.request_close();d.request_close();d.exit()
            destroy.assert_called_once()

    def test_cleanup_error_still_closes_tray_and_destroys_window(self):
        d=self.desktop(False)
        with patch.object(self.controller,'close',side_effect=RuntimeError('synthetic cleanup error')):
            with self.assertRaises(RuntimeError):d.request_close()
        self.assertFalse(self.tray.alive);self.assertTrue(self.app.destroyed)

    def test_lost_tray_restores_hidden_window_then_allows_normal_exit(self):
        d=self.desktop();d.request_close()
        self.tray.alive=False;d.enqueue('error');d.pump()
        self.assertEqual(self.app.mode,'iconic')
        self.assertIn('退出',self.controller.desktop_status)
        d.request_close();self.assertTrue(self.app.destroyed)

    def test_tray_callback_is_queued_until_main_thread(self):
        d=self.desktop(); d.request_close()
        worker=threading.Thread(target=lambda:self.tray.callback('open',None));worker.start();worker.join()
        self.assertEqual(self.app.mode,'withdrawn'); d.pump()
        self.assertEqual(self.app.mode,'normal')

    def test_tray_pause_resume_respects_existing_global_switch(self):
        d=self.desktop(); self.controller.set_proactive_enabled(False)
        self.tray.callback('toggle',None);d.pump()
        self.assertFalse(self.controller.proactive_enabled)
        self.assertFalse(self.controller.user_settings.background_proactive_enabled)
        self.tray.callback('toggle',None);d.pump()
        self.assertFalse(self.controller.proactive_enabled)
        self.assertTrue(self.controller.user_settings.background_proactive_enabled)

    def test_pause_save_failure_stays_paused_in_memory(self):
        d=self.desktop()
        with patch.object(self.controller.settings_service,'save',side_effect=OSError('synthetic')):
            self.tray.callback('toggle',None);d.pump()
        self.assertFalse(self.controller.user_settings.background_proactive_enabled)

    def test_settings_roundtrip_and_provider_save_preserves_background_flags(self):
        self.controller.set_background_settings(background_enabled=False,background_proactive_enabled=False,notifications_enabled=False)
        saved=self.controller.save_settings(self.controller.draft_settings('ollama','offline','http://127.0.0.1:11434'))
        self.assertFalse(saved.background_enabled);self.assertFalse(saved.background_proactive_enabled);self.assertFalse(saved.notifications_enabled)
        self.assertEqual(self.controller.settings_service.load(),saved)

    def test_hidden_commits_to_original_history_and_notifies_once(self):
        r=self.pipeline(welcome=True);d=self.desktop();self.app.mode='withdrawn'
        r.read_ui=lambda:UIState('',False,True)
        self.deliver(r);events=list(r.notifications.values());self.assertEqual(len(events),1)
        event=events[0];d.committed(event,r);d.committed(event,r)
        self.assertEqual(self.tray.notices,[(self.cid,event.message_id)])
        self.assertEqual(len(self.rows()),1)
        d.open(self.cid); self.assertEqual(self.app.shown,[self.cid]);self.assertEqual(len(self.rows()),1)

    def test_notification_failure_cannot_undo_or_repeat_commit(self):
        r=self.pipeline();d=self.desktop();self.app.mode='withdrawn';r.read_ui=lambda:UIState('',False,True)
        self.deliver(r);event=list(r.notifications.values())[0]
        self.tray.notify=Mock(side_effect=OSError('shell unavailable'))
        d.committed(event,r);d.committed(event,r);r.pump()
        self.assertEqual(self.tray.notify.call_count,1);self.assertEqual(len(self.rows()),1)

    def test_foreground_suppresses_notification(self):
        r=self.pipeline();d=self.desktop();self.deliver(r)
        d.committed(list(r.notifications.values())[0],r)
        self.assertEqual(self.tray.notices,[])

    def test_notifications_setting_suppresses_notification(self):
        r=self.pipeline();d=self.desktop();self.app.mode='withdrawn'
        self.controller.set_background_settings(notifications_enabled=False)
        r.read_ui=lambda:UIState('',False,True);self.deliver(r)
        d.committed(list(r.notifications.values())[0],r);self.assertEqual(self.tray.notices,[])

    def test_uncommitted_message_never_notifies(self):
        r=self.pipeline();d=self.desktop();self.app.mode='withdrawn'
        d.committed(ProactiveMessageEvent(self.cid,999999),r)
        self.assertEqual(self.tray.notices,[])

    def test_recovered_old_message_does_not_notify_on_startup(self):
        r=self.pipeline();self.deliver(r);d=self.desktop();self.app.mode='withdrawn'
        d.committed(list(r.notifications.values())[0],r);self.assertEqual(self.tray.notices,[])

    def test_click_opens_original_conversation_and_deleted_conversation_is_safe(self):
        d=self.desktop();other=memory.create_conversation()
        self.tray.callback('open',other);d.pump();self.assertEqual(self.app.shown,[other])
        memory.delete_conversation(other);self.tray.callback('open',other);d.pump()
        self.assertEqual(self.app.shown,[other,None])

    def test_hidden_pause_stops_same_sender(self):
        r=self.pipeline();d=self.desktop();r.read_ui=lambda:UIState('',False,True)
        self.controller.set_background_settings(background_proactive_enabled=False)
        self.deliver(r);self.assertEqual(len(self.rows()),0)

    def test_global_off_blocks_background(self):
        r=self.pipeline();d=self.desktop();r.read_ui=lambda:UIState('',False,True)
        self.controller.set_proactive_enabled(False)
        self.deliver(r);self.assertEqual(len(self.rows()),0)

    def test_unknown_still_blocks_background(self):
        r=self.pipeline();d=self.desktop();r.read_ui=lambda:UIState('',False,True)
        r.delivery.blocked='unknown_commit';self.deliver(r)
        self.assertEqual(len(self.rows()),0)

    def test_exit_closes_runtime_tray_and_ignores_late_callbacks(self):
        r=self.pipeline();d=self.desktop()
        self.controller.send('离线测试');self.tray.callback('exit',None);d.pump()
        self.assertTrue(self.app.destroyed);self.assertTrue(self.controller.closed)
        self.assertTrue(r.closed);self.assertFalse(self.tray.alive)
        self.jobs.run();self.assertEqual(self.controller.poll().replies,[])
        self.assertFalse(self.controller.send('退出后'))
        self.tray.callback('open',None);d.pump();self.assertEqual(self.app.shown,[])

    def test_close_idempotent_and_no_late_proactive_commit(self):
        r=self.pipeline();d=self.desktop();r.evaluate();d.close();d.close()
        r.pump();self.assertEqual(len(self.rows()),0)

    def test_flags_strict_bool_and_defaults(self):
        s=UserSettings.from_mapping(dict(background_enabled='false',background_proactive_enabled=1,notifications_enabled='true'),UserSettings())
        self.assertFalse(s.background_enabled);self.assertFalse(s.background_proactive_enabled);self.assertFalse(s.notifications_enabled)
        self.assertTrue(UserSettings().background_enabled)

    def test_unfocused_window_pause_is_not_bypassed_by_visible_flag(self):
        r=self.pipeline();d=self.desktop();r.read_ui=lambda:UIState('',True,True)
        self.controller.set_background_settings(background_proactive_enabled=False)
        self.deliver(r);self.assertEqual(len(self.rows()),0)

    def test_hidden_draft_still_blocks_background(self):
        r=self.pipeline();d=self.desktop();r.read_ui=lambda:UIState('尚未发送的草稿',False,True)
        self.deliver(r);self.assertEqual(len(self.rows()),0)

    def test_cancel_during_reply_generation_releases_request_slot(self):
        self.controller.send('离线测试')
        def prepare(*args,**kwargs):
            self.controller.invalidate_reply()
            return '已取消的正文'
        self.model.side_effect=prepare
        self.jobs.run();self.controller.poll()
        self.assertFalse(self.controller.request_in_progress)
        self.assertEqual(len(self.rows()),0)

    def test_exit_drops_already_prepared_ordinary_reply(self):
        d=self.desktop();self.controller.send('离线测试');self.jobs.run()
        d.close();self.assertEqual(self.controller.poll().replies,[])
        self.assertEqual(len(self.rows()),0)

    def test_deleted_committed_body_never_notifies(self):
        r=self.pipeline();d=self.desktop();self.deliver(r);event=list(r.notifications.values())[0]
        with memory.database_connection() as c:c.execute('DELETE FROM messages WHERE id=?',(event.message_id,))
        self.app.mode='withdrawn';d.committed(event,r);self.assertEqual(self.tray.notices,[])

    def test_background_commit_keeps_original_quota_and_send_key(self):
        r=self.pipeline();d=self.desktop();r.read_ui=lambda:UIState('',False,True)
        self.deliver(r);event=list(r.notifications.values())[0]
        with memory.database_connection() as c:
            sent=c.execute('SELECT send_key,message_id FROM proactive_sent').fetchall()
            self.assertEqual(len(sent),1);self.assertEqual(sent[0]['message_id'],event.message_id)
            self.assertGreater(c.execute('SELECT COUNT(*) FROM proactive_quota WHERE send_key=?',(sent[0]['send_key'],)).fetchone()[0],0)
        for _ in range(3):r.pump();d.committed(event,r)
        self.assertEqual(len(self.rows()),1)


class NativeDispatch(unittest.TestCase):
    def setUp(self):
        from core.windows_tray import WindowsTray
        self.events=[];self.tray=WindowsTray(lambda *e:self.events.append(e))
        self.tray.u=Mock();self.tray.s=Mock();self.tray.hwnd=9;self.tray.alive=True
        self.tray.taskbar_created=0xc000

    def test_balloon_click_uses_original_target(self):
        self.tray.notification_target=(42,99)
        self.tray._dispatch(9,self.tray.CALLBACK,1,0x405)
        self.assertEqual(self.events,[('open',42)])
        self.tray._dispatch(9,self.tray.CALLBACK,1,0x405)
        self.assertEqual(len(self.events),1)

    def test_timeout_clears_notification_target(self):
        self.tray.notification_target=(42,99)
        self.tray._dispatch(9,self.tray.CALLBACK,1,0x404)
        self.assertIsNone(self.tray.notification_target)

    def test_two_native_notices_do_not_misroute_old_click(self):
        self.tray.commands.put(('notify',(11,1)));self.tray.commands.put(('notify',(22,2)))
        self.tray._drain();self.assertEqual(self.tray.notification_target,(11,1))
        self.assertEqual(self.tray.s.Shell_NotifyIconW.call_count,1)

    def test_shell_failure_emits_error_without_delivery(self):
        self.tray.s.Shell_NotifyIconW.return_value=0
        self.tray.commands.put(('notify',(11,1)));self.tray._drain()
        self.assertIsNone(self.tray.notification_target);self.assertEqual(self.events,[('error',None)])

    def test_native_menu_commands(self):
        for command,label in ((1,'open'),(2,'toggle'),(3,'exit')):
            self.tray.u.TrackPopupMenu.return_value=command
            self.tray._menu();self.assertEqual(self.events[-1],(label,None))
        self.assertEqual(self.tray.u.DestroyMenu.call_count,3)

    def test_close_posts_to_owner_and_suppresses_late_open(self):
        self.tray.close();self.tray.u.PostMessageW.assert_called_with(9,0x10,0,0)
        self.tray._dispatch(9,self.tray.CALLBACK,1,0x203)
        self.assertEqual(self.events,[])

    def test_explorer_restart_reregisters_icon(self):
        self.tray._add_icon=Mock(return_value=True)
        self.tray._dispatch(9,0xc000,0,0);self.tray._add_icon.assert_called_once()

    def test_clear_notification_removes_balloon(self):
        self.tray.notification_target=(42,99);self.tray.commands.put(('clear',None));self.tray._drain()
        self.assertIsNone(self.tray.notification_target);self.tray.s.Shell_NotifyIconW.assert_called_once()

    def test_native_message_loop_cleans_icon_window_and_class(self):
        with patch('core.windows_tray.C.WinDLL',side_effect=lambda *a,**k:Mock()):
            self.tray._bind()
        self.tray.k.GetModuleHandleW.return_value=1
        self.tray.u.CreateWindowExW.return_value=9
        self.tray.u.RegisterWindowMessageW.return_value=0xc000
        self.tray.u.LoadIconW.return_value=1
        self.tray.u.GetMessageW.return_value=0
        self.tray._bind=lambda:None
        self.tray._run()
        self.assertFalse(self.tray.alive);self.assertIsNone(self.tray.hwnd)
        self.tray.u.DestroyWindow.assert_called_once_with(9)
        self.tray.u.UnregisterClassW.assert_called_once()
        self.assertEqual(self.tray.s.Shell_NotifyIconW.call_args_list[-1].args[0],2)

    def test_native_layout_and_bindings_without_loading_windows_libraries(self):
        import ctypes
        from core.windows_tray import NotifyData
        self.assertEqual(ctypes.sizeof(NotifyData),976 if ctypes.sizeof(ctypes.c_void_p)==8 else 956)
        with patch('core.windows_tray.C.WinDLL',side_effect=lambda *a,**k:Mock()):
            self.tray._bind()
        self.assertIs(self.tray.u.CreateWindowExW.restype,ctypes.wintypes.HWND)
        self.assertEqual(len(self.tray.u.CreateWindowExW.argtypes),12)


class ApplicationWiring(unittest.TestCase):
    def test_poll_dispatches_committed_event_to_notification_without_duplicate_send(self):
        from types import SimpleNamespace
        from ui.main_window import MainWindow
        from ui.models import PollResult
        controller=Mock();controller.poll.return_value=PollResult();controller.proactive_status='等待'
        controller.proactive_enabled=False
        runtime=Mock();runtime.closed=False;event=ProactiveMessageEvent(7,11);runtime.pump.return_value=[event]
        controller.proactive_runtime=runtime
        desktop=Mock();desktop.closed=False
        root=SimpleNamespace(_closing=False,desktop=desktop,controller=controller,
            chat_page=Mock(),_connection_listeners=[],_proactive_value=Mock(),_proactive_switch=Mock(),
            settings_page=Mock(),after=Mock(),_poll=Mock())
        MainWindow._poll(root)
        desktop.committed.assert_called_once_with(event,runtime)
        runtime.acknowledge.assert_called_once_with(11)
        root.after.assert_called_once()

    def test_exit_during_poll_does_not_touch_ui_or_reschedule(self):
        from types import SimpleNamespace
        from ui.main_window import MainWindow
        desktop=Mock();desktop.closed=True
        root=SimpleNamespace(_closing=False,desktop=desktop,controller=Mock(),after=Mock())
        MainWindow._poll(root);root.controller.poll.assert_not_called();root.after.assert_not_called()

    def test_app_registers_close_to_tray_and_attaches_one_runtime(self):
        from ui.app import create_app
        with patch('core.proactive_delivery.SingleInstance') as owner, \
             patch('ui.app.get_ui_prefs_service'),patch('ui.app.ctk.set_appearance_mode'), \
             patch('ui.app.ctk.set_default_color_theme'),patch('ui.app.ensure_avatar_exists'), \
             patch('ui.app.ChatController') as controller,patch('ui.app.MainWindow') as window, \
             patch('core.companion_runtime.attach_companion') as attach, \
             patch('core.desktop_lifecycle.DesktopLifecycle') as desktop, \
             patch('ui.app.check_startup_configuration') as preflight:
            app=create_app()
            attach.assert_called_once_with(app,controller.return_value)
            app.protocol.assert_called_once_with('WM_DELETE_WINDOW',desktop.return_value.request_close)
            preflight.assert_called_once_with(app,controller.return_value)

    def test_failed_desktop_startup_destroys_partial_application(self):
        from ui.app import create_app
        with patch('core.proactive_delivery.SingleInstance'), \
             patch('ui.app.get_ui_prefs_service'),patch('ui.app.ctk.set_appearance_mode'), \
             patch('ui.app.ctk.set_default_color_theme'),patch('ui.app.ensure_avatar_exists'), \
             patch('ui.app.ChatController'),patch('ui.app.MainWindow') as window, \
             patch('core.companion_runtime.attach_companion'), \
             patch('core.desktop_lifecycle.DesktopLifecycle',side_effect=RuntimeError('synthetic startup')):
            with self.assertRaises(RuntimeError):create_app()
            window.return_value.destroy.assert_called_once()

    def test_run_always_cleans_resources_on_loop_error(self):
        from ui.app import run
        app=Mock();app.mainloop.side_effect=RuntimeError('synthetic loop end')
        with patch('ui.app.create_app',return_value=app):
            with self.assertRaises(RuntimeError):run()
        app.destroy.assert_called_once()


if __name__=='__main__':unittest.main()
