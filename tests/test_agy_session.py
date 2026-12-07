from pathlib import Path
import unittest
from unittest.mock import patch, Mock
import _support
from codex_flow.agy_session import open_session


class AgySessionTest(unittest.TestCase):
    def test_visible_interactive_launch_uses_project_and_medium_effort(self):
        repo = Path.cwd()
        with patch('codex_flow.agy_session.shutil.which', return_value='C:/tools/agy.exe'), \
             patch('codex_flow.agy_session.subprocess.Popen', return_value=Mock(pid=123)) as launch:
            self.assertEqual(open_session(repo), 123)
        self.assertEqual(launch.call_args.args[0], ['C:/tools/agy.exe', '--effort', 'medium'])
        self.assertEqual(launch.call_args.kwargs['cwd'], str(repo.resolve()))
        self.assertNotIn('shell', launch.call_args.kwargs)

    def test_missing_agy_reports_clear_error_without_launching(self):
        with patch('codex_flow.agy_session.shutil.which', return_value=None), \
             patch('codex_flow.agy_session.subprocess.Popen') as launch:
            with self.assertRaisesRegex(ValueError, 'not installed'):
                open_session(Path.cwd())
            launch.assert_not_called()
