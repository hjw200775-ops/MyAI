"""Presentation regressions; no GUI, settings or model calls."""
import unittest
from core.proactive_status import pause_status,delivery_status,switch_label


class StatusTests(unittest.TestCase):
    def test_deadlines_and_indefinite_pause(self):
        self.assertIn('至 ',pause_status('busy',1792300000).text)
        self.assertIn('明确截止',pause_status('mute',1e30).text)

    def test_clock_and_ledger_errors_never_claim_database_failure(self):
        for code in ('clock_rollback','clock_discontinuity','unknown_commit','reconciliation_required'):
            with self.subTest(code=code):
                status=delivery_status(code)
                self.assertEqual(status.code,code)
                self.assertNotIn('数据库',status.text)

    def test_top_switch_shows_pause_and_preview(self):
        self.assertIn('已关闭',switch_label(False,paused=True))
        self.assertIn('已暂停',switch_label(True,paused=True))
        self.assertIn('仅预览',switch_label(True,paused=True,preview=True))
        self.assertIn('已暂停',switch_label(True,paused=True,preview=True,blocked=True))
        self.assertIn('已开启',switch_label(True))

    def test_all_user_facing_versions_share_complete_source_identity(self):
        from app_version import APP_VERSION_LABEL
        from ui.theme import APP_VERSION_LABEL as theme_label
        from ui.main_window import WINDOW_TITLE
        self.assertEqual(APP_VERSION_LABEL,theme_label)
        self.assertEqual(WINDOW_TITLE,APP_VERSION_LABEL)
        self.assertIn('V1.7 Complete',APP_VERSION_LABEL)
        self.assertIn('源码整合验收',APP_VERSION_LABEL)
        self.assertNotIn('Stable',APP_VERSION_LABEL)


if __name__=='__main__':unittest.main()
