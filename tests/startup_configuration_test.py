"""Offline startup/configuration regressions; synthetic env files only."""
from pathlib import Path
from types import SimpleNamespace
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from llm import config
from llm.config import LLMConfig, text_configuration_issue
from llm.deepseek import DeepSeekProvider
from llm.diagnostics import ProviderCallError, report_error
from settings import UserSettings
from ui.app import check_startup_configuration


class StartupConfigurationTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'MYAI_LOAD_DOTENV': '0'}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_missing_blank_and_placeholder_keys_have_actionable_diagnostic(self):
        for key in (None, '', '  ', 'your_deepseek_api_key_here', 'your_key_here'):
            with self.subTest(key=key):
                issue = text_configuration_issue(LLMConfig(api_key=key))
                for word in ('DEEPSEEK_API_KEY', '.env.example', '.env.txt', 'Ollama'):
                    self.assertIn(word, issue)

    def test_missing_key_never_constructs_sdk_client_or_reaches_network(self):
        for key in (None, '  ', 'your_deepseek_api_key_here'):
            with self.subTest(key=key), patch('openai.OpenAI') as client:
                with self.assertRaises(ProviderCallError) as caught:
                    DeepSeekProvider(LLMConfig(api_key=key)).chat([
                        {'role': 'user', 'content': 'synthetic'}])
                self.assertTrue(caught.exception.configuration)
                self.assertIn('.env.example', report_error(caught.exception))
                self.assertNotIn('HTTP N/A', report_error(caught.exception))
                client.assert_not_called()

    def test_ollama_does_not_require_cloud_key(self):
        self.assertEqual(text_configuration_issue(LLMConfig(provider='ollama')), '')

    def test_environment_key_does_not_require_env_file(self):
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'synthetic-env-key'}):
            self.assertEqual(text_configuration_issue(LLMConfig.from_env()), '')

    def test_saved_ollama_selection_wins_over_deepseek_environment_default(self):
        with patch.dict(os.environ, {'TEXT_PROVIDER': 'deepseek'}):
            app = Mock()
            controller = SimpleNamespace(user_settings=UserSettings(text_provider='ollama'), closed=False)
            check_startup_configuration(app, controller)
            app.after_idle.assert_not_called()

    def test_startup_warning_is_parented_and_deferred_without_changing_settings(self):
        app = Mock()
        settings = UserSettings()
        controller = SimpleNamespace(user_settings=settings, closed=False)
        with patch('ui.app.messagebox.showwarning') as warning:
            check_startup_configuration(app, controller)
            warning.assert_not_called()
            app.after_idle.assert_called_once()
            app.after_idle.call_args.args[0]()
            self.assertEqual(warning.call_args.kwargs['parent'], app)
            self.assertIn('.env.example', warning.call_args.args[1])
            self.assertIs(controller.user_settings, settings)

    def test_queued_warning_does_not_open_after_exit(self):
        app = Mock()
        controller = SimpleNamespace(user_settings=UserSettings(), closed=False)
        with patch('ui.app.messagebox.showwarning') as warning:
            check_startup_configuration(app, controller)
            controller.closed = True
            app.after_idle.call_args.args[0]()
            warning.assert_not_called()

    def test_valid_configuration_has_no_warning_and_does_not_echo_key(self):
        key = 'synthetic-private-value'
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': key}):
            app = Mock()
            controller = SimpleNamespace(user_settings=UserSettings(), closed=False)
            check_startup_configuration(app, controller)
            app.after_idle.assert_not_called()
            self.assertNotIn(key, repr(LLMConfig.from_env()))

    def test_dotenv_uses_only_project_file_and_preserves_environment_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / 'project'
            (project / 'llm').mkdir(parents=True)
            (root / '.env').write_text('DEEPSEEK_API_KEY=synthetic-parent\n', encoding='utf-8')
            (project / '.env.example').write_text('DEEPSEEK_API_KEY=synthetic-template\n', encoding='utf-8')
            (project / '.env.txt').write_text('DEEPSEEK_API_KEY=synthetic-wrong-name\n', encoding='utf-8')
            with patch.object(config, '__file__', str(project / 'llm' / 'config.py')), \
                    patch.dict(os.environ, {'MYAI_LOAD_DOTENV': '1'}):
                self.assertIsNone(LLMConfig.from_env().api_key)
                (project / '.env').write_text('DEEPSEEK_API_KEY=synthetic-project\n', encoding='utf-8')
                self.assertEqual(LLMConfig.from_env().api_key, 'synthetic-project')
                os.environ['DEEPSEEK_API_KEY'] = 'synthetic-system'
                self.assertEqual(LLMConfig.from_env().api_key, 'synthetic-system')


if __name__ == '__main__':
    unittest.main()
