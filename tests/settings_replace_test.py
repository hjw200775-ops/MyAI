"""Real Windows sharing contention on synthetic JSON; no live application."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from settings import SettingsService,UserSettings

@unittest.skipUnless(os.name=='nt','Windows sharing semantics')
class ReplaceTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.path=Path(self.folder.name)/'settings.json'
        self.service=SettingsService(self.path,{})
        self.old=self.service.save(UserSettings())
        self.bytes=self.path.read_bytes()
        self.wanted=replace(self.old,ollama_model='synthetic-new',background_enabled=False)

    def test_short_lived_reader_allows_bounded_retry(self):
        reader=self.path.open('r',encoding='utf-8')
        self.addCleanup(reader.close)
        original=os.replace;observed=[]
        def contend(src,dst):
            try:return original(src,dst)
            except OSError as exc:
                observed.append(getattr(exc,'winerror',None))
                self.assertEqual(self.path.read_bytes(),self.bytes)
                reader.close()
                raise
        with patch('settings.os.replace',side_effect=contend):
            self.service.save(self.wanted)
        self.assertEqual(observed,[5])
        self.assertEqual(self.service.load(),self.wanted)
        self.assertEqual(list(self.path.parent.glob('.settings.json.*.tmp')),[])

    def test_persistent_reader_preserves_original_and_raises(self):
        with self.path.open('r',encoding='utf-8'):
            with self.assertRaises(PermissionError) as caught:self.service.save(self.wanted)
        self.assertEqual(caught.exception.winerror,5)
        self.assertEqual(self.path.read_bytes(),self.bytes)
        self.assertEqual(list(self.path.parent.glob('.settings.json.*.tmp')),[])

    def test_readonly_target_remains_unchanged_and_failure_is_bounded(self):
        import stat
        self.path.chmod(stat.S_IREAD)
        original=os.replace
        try:
            with patch('settings.os.replace',wraps=original) as calls, patch('settings.time.sleep') as sleep:
                with self.assertRaises(PermissionError):self.service.save(self.wanted)
            self.assertEqual(calls.call_count,3)
            self.assertEqual(sleep.call_count,2)
            self.assertEqual(self.path.read_bytes(),self.bytes)
        finally:
            self.path.chmod(stat.S_IREAD|stat.S_IWRITE)
        self.assertEqual(list(self.path.parent.glob('.settings.json.*.tmp')),[])

    def test_nonretryable_error_preserves_config_without_sleep(self):
        import errno
        with patch('settings.os.replace',side_effect=OSError(errno.ENOSPC,'synthetic disk full')) as calls, patch('settings.time.sleep') as sleep:
            with self.assertRaises(OSError):self.service.save(self.wanted)
        calls.assert_called_once();sleep.assert_not_called()
        self.assertEqual(self.path.read_bytes(),self.bytes)
        self.assertEqual(list(self.path.parent.glob('.settings.json.*.tmp')),[])

    def test_write_failure_never_attempts_replace(self):
        with patch('settings.os.fsync',side_effect=OSError('synthetic flush failure')), patch('settings.os.replace') as calls:
            with self.assertRaises(OSError):self.service.save(self.wanted)
        calls.assert_not_called()
        self.assertEqual(self.path.read_bytes(),self.bytes)
        self.assertEqual(list(self.path.parent.glob('.settings.json.*.tmp')),[])

    def test_reader_retry_uses_same_complete_closed_temp_file(self):
        import json
        original=os.replace;attempts=[]
        reader=self.path.open('r',encoding='utf-8');self.addCleanup(reader.close)
        def replace_file(src,dst):
            attempts.append(Path(src))
            self.assertEqual(json.loads(Path(src).read_text(encoding='utf-8'))['ollama_model'],'synthetic-new')
            try:return original(src,dst)
            except OSError:
                reader.close();raise
        with patch('settings.os.replace',side_effect=replace_file):self.service.save(self.wanted)
        self.assertEqual(len(attempts),2)
        self.assertEqual(attempts[0],attempts[1])

    def test_sharing_and_lock_violation_retry_but_do_not_change_policy(self):
        original=os.replace
        for code in (32,33):
            with self.subTest(code=code):
                error=OSError(13,'synthetic contention',None,code)
                with patch('settings.os.replace',side_effect=[error,None]) as calls, patch('settings.time.sleep') as sleep:
                    from settings import _replace_settings_file
                    _replace_settings_file(self.path,self.path)
                self.assertEqual(calls.call_count,2)
                sleep.assert_called_once_with(.01)

class ControllerFailureProtection(unittest.TestCase):
    def setUp(self):
        from presence_a_test import SliceA
        SliceA.setUp(self)
        self.service=self.controller.settings_service
        self.service.save(self.controller.user_settings)
        self.path=self.service.path
        self.original=self.path.read_bytes()

    @unittest.skipUnless(os.name=='nt','Windows sharing semantics')
    def test_disable_stays_disabled_in_memory_when_file_is_locked(self):
        with self.path.open('r',encoding='utf-8'):
            with self.assertRaises(PermissionError):self.controller.set_proactive_enabled(False)
        self.assertFalse(self.controller.proactive_enabled)
        self.assertFalse(self.controller.companion.proactive_enabled)
        self.assertEqual(self.path.read_bytes(),self.original)

    @unittest.skipUnless(os.name=='nt','Windows sharing semantics')
    def test_background_off_remains_off_on_persistent_failure(self):
        with self.path.open('r',encoding='utf-8'):
            with self.assertRaises(PermissionError):self.controller.set_background_settings(background_enabled=False)
        self.assertFalse(self.controller.user_settings.background_enabled)
        self.assertEqual(self.path.read_bytes(),self.original)

    @unittest.skipUnless(os.name=='nt','Windows sharing semantics')
    def test_model_save_failure_does_not_switch_provider_or_revive_request(self):
        self.assertTrue(self.controller.send('synthetic'))
        old=self.controller._current_reply;saved=self.controller.user_settings
        with self.path.open('r',encoding='utf-8'):
            with self.assertRaises(PermissionError):
                self.controller.save_settings(self.controller.draft_settings('ollama','synthetic','http://127.0.0.1:11434'))
        self.assertEqual(self.controller.user_settings,saved)
        self.assertTrue(old[9].is_set())
        self.assertFalse(self.controller.request_in_progress)
        self.assertEqual(self.path.read_bytes(),self.original)
        while self.jobs.jobs:self.jobs.run()
        self.controller.poll()
        self.model.assert_not_called()

if __name__=='__main__':unittest.main()
