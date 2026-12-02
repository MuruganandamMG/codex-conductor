from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import unittest
from unittest.mock import patch

import _support
from codex_flow import cli, shell


class ShellTests(unittest.TestCase):
    def test_terminal_dispatch_and_redirected_help(self):
        with patch('sys.stdin.isatty',return_value=True), patch.object(shell,'run_shell',return_value=0) as run:
            with patch('sys.stdout.isatty',return_value=True): self.assertEqual(cli.main([]),0)
            run.assert_called_once()
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(cli.main([]),0)
                self.assertIn('usage:',output.getvalue())
            self.assertEqual(run.call_count,1)

    def test_chat_and_shell_enter_same_ui_with_private_root(self):
        root = Path('D:/private-flow')
        with patch('sys.stdin.isatty',return_value=True), patch('sys.stdout.isatty',return_value=True), \
                patch.object(shell,'run_shell',return_value=0) as ui:
            self.assertEqual(cli.main(['--runtime-root',str(root),'chat']),0)
            self.assertEqual(ui.call_args.kwargs['runtime_root'],root)
            self.assertIsNone(ui.call_args.kwargs['resume'])

    def test_version_does_not_open_state(self):
        with redirect_stdout(StringIO()) as output, patch('codex_flow.controller._store') as store:
            self.assertEqual(cli.main(['--version']),0)
        self.assertTrue(output.getvalue().startswith('codex-flow '))
        store.assert_not_called()

    def test_windows_paths_and_metacharacters_are_literal(self):
        args = shell._arguments('--evidence-file "D:\\my project\\café.txt" --candidate abc')
        self.assertEqual(args,['--evidence-file','D:\\my project\\café.txt','--candidate','abc'])
        self.assertEqual(shell._arguments('"%PATH% $var `literal`"'),['%PATH% $var `literal`'])

    def test_worker_cannot_enter_chat_or_shell(self):
        for marker in ('CODEX_FLOW_WORKER','CODEX_FLOW_WORKER_RUN_ID'):
            with patch.dict('os.environ',{marker:'1'}), redirect_stdout(StringIO()):
                self.assertEqual(cli.main(['chat']),64)
                self.assertEqual(cli.main(['shell']),64)
                with self.assertRaisesRegex(ValueError,'Workers cannot'): shell.run_shell(Path.cwd())

    def test_native_resume_never_hands_off_terminal(self):
        with self.assertRaisesRegex(ValueError,'Native Codex sessions'):
            shell.run_shell(Path.cwd(),resume='native-session')
