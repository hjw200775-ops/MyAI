"""Startup failures and real settings callbacks, with synthetic DB and no UI/API."""
import builtins
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfoNotFoundError

import memory
from ui.controller import ChatController
from ui.pages import SettingsPage
from core.companion_runtime import attach_companion


class StartupFeedbackTests(unittest.TestCase):
    def setUp(self):
        with memory.database_connection() as c:
            c.execute('DELETE FROM conversations')
            for table in ('autonomy_receipt','proactive_sent','proactive_quota','proactive_control','proactive_fault'):
                if c.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone():c.execute('DELETE FROM '+table)
        self.controller=ChatController()
        self.app=Mock();self.app.current_page='chat'
        self.app.state.return_value='normal';self.app.chat_page.input_panel.get_text.return_value=''
        self.controller._runtime_factory=lambda:attach_companion(self.app,self.controller)
        self.addCleanup(self.close)

    def close(self):
        runtime=getattr(self.controller,'proactive_runtime',None)
        if runtime is not None and not runtime.closed:runtime.close()

    def page(self):
        p=SimpleNamespace(controller=self.controller,_background_values={},_desktop_status=Mock(),
            _proactive_value=Mock(),_presence_value=Mock(),_presence_shadow=Mock(),_proactive_status=Mock())
        p.sync_proactive=lambda:SettingsPage.sync_proactive(p)
        return p

    def missing_tzlocal(self):
        original=builtins.__import__
        def guarded(name,*a,**kw):
            if name=='tzlocal':raise ModuleNotFoundError('synthetic missing dependency',name='tzlocal')
            return original(name,*a,**kw)
        return patch('builtins.__import__',side_effect=guarded)

    def test_missing_tzlocal_is_visible_and_does_not_claim_started(self):
        with self.missing_tzlocal():self.assertIsNone(self.controller.retry_proactive_runtime())
        self.assertIn('tzlocal',self.controller.proactive_runtime_error)
        self.assertIsNone(self.controller.proactive_runtime)
        p=self.page();p.sync_proactive()
        text=p._proactive_status.configure.call_args.kwargs['text']
        self.assertIn('tzlocal',text);self.assertIn('尚未初始化',text)

    def test_enable_toggle_cannot_hide_startup_error(self):
        with self.missing_tzlocal():self.controller.retry_proactive_runtime()
        with self.missing_tzlocal():self.controller.set_proactive_enabled(True)
        p=self.page();p.sync_proactive()
        self.assertIn('tzlocal',p._proactive_status.configure.call_args.kwargs['text'])

    def test_missing_zone_data_is_not_silently_replaced_with_utc(self):
        with patch('tzlocal.get_localzone_name',return_value='Asia/Shanghai'),\
             patch('core.companion_runtime.DeliveryService',side_effect=ZoneInfoNotFoundError('synthetic')):
            self.assertIsNone(self.controller.retry_proactive_runtime())
        self.assertEqual(self.controller.proactive_zone,'Asia/Shanghai')
        self.assertIn('tzdata',self.controller.proactive_runtime_error)

    def test_enable_switch_recovers_when_dependency_comes_back(self):
        with self.missing_tzlocal():self.controller.retry_proactive_runtime()
        with patch('tzlocal.get_localzone_name',return_value='UTC'):
            self.controller.set_proactive_enabled(True)
        self.assertIsNotNone(self.controller.proactive_runtime)
        self.assertEqual(self.controller.proactive_runtime_error,'')

    def test_database_error_is_classified_without_user_data(self):
        with patch('tzlocal.get_localzone_name',return_value='UTC'),\
             patch('core.companion_runtime.DeliveryService',side_effect=sqlite3.OperationalError('private detail')):
            self.controller.retry_proactive_runtime()
        self.assertIn('账本',self.controller.proactive_runtime_error)
        self.assertNotIn('private detail',self.controller.proactive_runtime_error)

    def test_retry_button_recovers_after_dependency_is_available(self):
        with self.missing_tzlocal():self.controller.retry_proactive_runtime()
        p=self.page()
        with patch('tzlocal.get_localzone_name',return_value='UTC'):
            SettingsPage._review_proactive(p)
        self.assertIsNotNone(self.controller.proactive_runtime)
        self.assertFalse(self.controller.proactive_runtime.closed)
        self.assertEqual(self.controller.proactive_runtime_error,'')
        self.assertEqual(self.controller.proactive_zone,'UTC')
        self.assertIn('已重新检查',self.controller.proactive_feedback)

    def test_failed_retry_button_has_feedback(self):
        p=self.page()
        with self.missing_tzlocal():SettingsPage._review_proactive(p)
        self.assertIn('启动未成功',self.controller.proactive_feedback)

    def test_clear_button_changes_persistent_boundary_and_shows_feedback(self):
        self.controller.presence.accept('以后不要主动问我作业')
        p=self.page();SettingsPage._clear_presence_boundaries(p)
        with self.controller.presence.connection() as c:self.assertEqual(list(self.controller.presence.blocked_topics(c)),[])
        self.assertIn('已解除',self.controller.proactive_feedback)
        self.assertIn('已解除',p._proactive_status.configure.call_args.kwargs['text'])

    def test_clear_button_failure_is_visible(self):
        p=self.page()
        with patch.object(self.controller,'clear_presence_boundaries',side_effect=sqlite3.OperationalError('synthetic')):
            SettingsPage._clear_presence_boundaries(p)
        self.assertIn('未能保存',self.controller.proactive_feedback)

    def test_settings_sync_restores_actual_preview_switch_state(self):
        p=self.page();p.sync_proactive()
        p._presence_shadow.set.assert_called_with(self.controller.user_settings.presence_shadow_mode)
        p._presence_value.set.assert_called_with(self.controller.user_settings.presence_enabled)

    def test_repeated_successful_retry_reuses_single_runtime(self):
        with patch('tzlocal.get_localzone_name',return_value='UTC'):
            first=self.controller.retry_proactive_runtime()
            self.assertIs(self.controller.retry_proactive_runtime(),first)


if __name__=='__main__':unittest.main()
