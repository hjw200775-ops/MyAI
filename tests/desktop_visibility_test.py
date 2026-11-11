"""Real UI adapter through autonomous delivery; synthetic windows/model only."""
from dataclasses import replace
from types import SimpleNamespace
import unittest

import autonomous_presence_test as fixtures
from core.companion_runtime import read_desktop_ui
from core.proactive_status import pause_status, switch_label
from user_activity import ActivityState


class Desktop:
    def __init__(self, page='settings', mode='normal', focused=True, viewable=True):
        self.current_page = page
        self.mode, self.focused, self.viewable = mode, focused, viewable
        self.exists, self.text = True, ''
        self.chat_page = SimpleNamespace(input_panel=SimpleNamespace(get_text=lambda: self.text))

    def winfo_exists(self): return self.exists
    def winfo_viewable(self): return self.viewable
    def state(self): return self.mode
    def focus_displayof(self): return self if self.focused else None


class AdapterTests(unittest.TestCase):
    def test_navigation_pages_are_visible_windows(self):
        for page in ('chat', 'settings', 'memory'):
            with self.subTest(page=page):
                ui = read_desktop_ui(Desktop(page))
                self.assertTrue(ui.visible)
                self.assertFalse(ui.background)

    def test_other_application_uses_background_permission(self):
        ui = read_desktop_ui(Desktop(focused=False))
        self.assertTrue(ui.visible)
        self.assertTrue(ui.background)

    def test_minimize_and_tray_remain_background(self):
        for mode in ('iconic', 'withdrawn'):
            with self.subTest(mode=mode):
                ui = read_desktop_ui(Desktop(mode=mode, viewable=False))
                self.assertFalse(ui.visible)
                self.assertTrue(ui.background)

    def test_destroyed_window_has_no_delivery_context(self):
        app = Desktop()
        app.exists = False
        ui = read_desktop_ui(app)
        self.assertFalse(ui.visible)
        self.assertFalse(ui.background)


class NativePageTests(unittest.TestCase):
    setUp = fixtures.RuntimeTests.setUp
    advance = fixtures.RuntimeTests.advance
    start = fixtures.RuntimeTests.start
    finish = fixtures.RuntimeTests.finish
    sent = fixtures.RuntimeTests.sent
    user = fixtures.RuntimeTests.user

    def desktop(self, **kwargs):
        app = Desktop(**kwargs)
        self.runtime.read_ui = lambda: read_desktop_ui(app)
        return app

    def assert_delivered(self):
        self.start()
        self.finish()
        self.assertEqual(self.sent(), 1)

    def assert_waiting(self, code):
        self.runtime.evaluate()
        self.assertEqual(self.runtime.status_info.code, code)
        self.assertFalse(self.jobs.jobs)
        self.assertEqual(self.sent(), 0)

    def test_settings_page_can_generate_and_commit(self):
        self.desktop(page='settings')
        self.assert_delivered()

    def test_memory_page_can_generate_and_commit(self):
        self.desktop(page='memory')
        self.assert_delivered()

    def test_repeated_ticks_on_settings_do_not_disable_saved_preferences(self):
        self.desktop(page='settings')
        before = self.controller.user_settings
        self.assert_delivered()
        for _ in range(5):
            self.advance(30)
            self.runtime.evaluate()
            self.assertTrue(self.controller.proactive_enabled)
            self.assertEqual(self.controller.user_settings, before)
            self.assertFalse(self.runtime.status_info.paused, self.runtime.status)
            self.assertIn('已开启', switch_label(True, paused=self.runtime.status_info.paused))

    def test_other_application_can_receive_with_background_permission(self):
        self.desktop(focused=False)
        self.assert_delivered()

    def test_minimized_window_can_receive_with_background_permission(self):
        self.desktop(mode='iconic', viewable=False)
        self.assert_delivered()

    def test_tray_window_can_receive_with_background_permission(self):
        self.desktop(mode='withdrawn', viewable=False)
        self.assert_delivered()

    def test_background_setting_still_blocks_unfocused_window(self):
        self.desktop(focused=False)
        self.controller.user_settings = replace(self.controller.user_settings, background_enabled=False)
        self.assert_waiting('background_disabled')
        self.assertTrue(self.runtime.status_info.paused)

    def test_background_proactivity_setting_still_blocks_tray(self):
        self.desktop(mode='withdrawn', viewable=False)
        self.controller.user_settings = replace(self.controller.user_settings, background_proactive_enabled=False)
        self.assert_waiting('background_disabled')

    def test_foreground_settings_works_with_background_permission_off(self):
        self.desktop(page='settings')
        self.controller.user_settings = replace(self.controller.user_settings, background_proactive_enabled=False)
        self.assert_delivered()

    def test_unsent_draft_on_settings_still_waits(self):
        app = self.desktop()
        app.text = '还没写完'
        self.assert_waiting('draft')

    def test_reply_in_progress_reports_actual_reason(self):
        self.desktop()
        self.controller.request_in_progress = True
        self.assert_waiting('reply_in_progress')

    def test_away_reports_actual_reason(self):
        self.desktop()
        self.activity_state = ActivityState(1800, None, 'pid:other', False, False, True)
        self.runtime.evaluate()
        self.assertEqual(self.runtime.status_info.code,'away')
        self.assertIsNone(self.runtime.inflight)
        self.assertEqual(self.sent(),0)

    def test_unavailable_window_still_prevents_send(self):
        app = self.desktop()
        app.exists = False
        self.assert_waiting('window_hidden')

    def test_ui_read_error_still_prevents_send(self):
        self.desktop()
        self.runtime.read_ui = lambda: (_ for _ in ()).throw(RuntimeError('synthetic UI error'))
        self.assert_waiting('window_hidden')

    def test_explicit_mute_is_not_bypassed_by_settings_page(self):
        self.desktop()
        self.user('今天别主动找我')
        self.assert_waiting('mute')
        self.assertTrue(self.runtime.status_info.paused)

    def test_preview_still_never_calls_model_or_commits(self):
        self.desktop()
        self.controller.user_settings = replace(self.controller.user_settings, presence_shadow_mode=True)
        self.assert_waiting('preview')
        self.assertEqual(self.model.calls, [])
        self.assertIn('仅预览', switch_label(True, paused=True, preview=True))


class DisplayTests(unittest.TestCase):
    def test_ordinary_policy_waiting_keeps_switch_enabled(self):
        for code in ('cooldown', 'restart_cooldown', 'resume_observation', 'unanswered',
                     'motivation_wait', 'night_mode', 'away', 'draft', 'reply_in_progress'):
            with self.subTest(code=code):
                status = pause_status(code)
                self.assertFalse(status.paused)
                self.assertIn('已开启', switch_label(True, paused=status.paused))
                self.assertTrue(status.text)

    def test_explicit_controls_and_faults_still_show_pause(self):
        for code in ('busy', 'mute', 'background_disabled', 'unknown_commit', 'clock_rollback',
                     'database_busy', 'provider_fault', 'presence_storage_failed'):
            with self.subTest(code=code):
                status = pause_status(code)
                self.assertTrue(status.paused)
                self.assertIn('已暂停', switch_label(True, paused=status.paused))


if __name__ == '__main__':
    unittest.main()
