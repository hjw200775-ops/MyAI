"""Release boundary regressions; synthetic files only, no model or user data."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location(
    'release_builder', Path(__file__).resolve().parents[1] / 'scripts/build_release.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class ReleasePackagingTests(unittest.TestCase):
    def test_full_zip_keeps_source_root_and_excludes_private_runtime_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'source'
            fixtures = {
                'gui.py': '# public entry', 'core/presence.py': '# public core',
                '.env.example': 'API_KEY=your_key_here',
                '.env': 'private', '.ENV.local': 'private',
                'work/.env.example': 'private evidence', 'WORK/snapshot.py': 'private',
                '.git/config': 'private', '.venv/pyvenv.cfg': 'private',
                'memory.db-wal': 'private', 'memory.sqlite3-shm': 'private',
                'memory.before-presence-v1.db': 'private',
                'memory.db.app.lock': 'private', 'memory.db.proactive.lock': 'private',
                'other.app.lock': 'private', 'memory.sqlite3.backup': 'private',
                'settings.json': 'private', 'ui_prefs.json': 'private',
                'logs/current.log': 'private', 'history/messages.json': 'private',
                '__pycache__/gui.pyc': 'private',
            }
            for name, content in fixtures.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding='utf-8')
            archive = Path(folder) / 'release.zip'
            self.assertEqual(builder.build(root, '1.7', archive, False), 0)
            import zipfile
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(set(z.namelist()), {
                    'MyAI/gui.py', 'MyAI/core/presence.py', 'MyAI/.env.example'})
                self.assertIsNone(z.testzip())

    def test_build_identity_takes_precedence_over_old_changelog(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'app_version.py').write_text('APP_VERSION = "1.7 Complete"')
            (root / 'CHANGELOG.md').write_text('## 1.6.2\n')
            self.assertEqual(builder.detect_version(root), '1.7')

    def test_secret_rejection_does_not_echo_secret(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            value = 'sk-' + 'Z' * 32
            (root / 'config.txt').write_text(value)
            problems = builder.scan_secrets(root, [Path('config.txt')])
            self.assertTrue(problems)
            self.assertNotIn(value, '\n'.join(problems))
            self.assertEqual(builder.build(root, '1.7', root / 'out.zip', False), 1)
            self.assertFalse((root / 'out.zip').exists())


if __name__ == '__main__':
    unittest.main()
