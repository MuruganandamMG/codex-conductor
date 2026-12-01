import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import _support
from codex_flow.cli import main
from codex_flow.contracts import Budget, ExecutionPolicy, RunConfig, Plan, TaskSpec, Criterion, Requirement
from codex_flow.store import Store


class DiagnosticTest(unittest.TestCase):
    def test_non_repository_reports_cause_without_calling_planner(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            repo = root / 'empty folder'
            repo.mkdir()
            store = Store(root / 'state/store.db')
            config = RunConfig(repo, Budget(), ExecutionPolicy(), {}, {}, 'diagnostic')
            planner = AsyncMock()
            output = io.StringIO()
            request = root / 'request.txt'
            request.write_text('Create hello.py', encoding='utf-8')
            with patch('codex_flow.cli.load_config', return_value=config), contextlib.redirect_stdout(output):
                code = main(['start', '--request-file', str(request), '--repo', str(repo)], store=store, planner=planner)
            result = json.loads(output.getvalue())
            self.assertEqual(code, 3)
            self.assertEqual(result['reason'], 'baseline-capture-failed')
            self.assertIn('not a git repository', result['detail'])
            self.assertEqual(result['model_calls'], 0)
            planner.assert_not_awaited()

    def test_run_initializes_git_before_planning_and_preserves_existing_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            repo = root / 'new project'
            repo.mkdir()
            original = repo / 'existing.txt'
            original.write_bytes(b'preserve this')
            store = Store(root / 'state/store.db')
            config = RunConfig(repo, Budget(), ExecutionPolicy(), {}, {}, 'new-project')
            plan = Plan(1, (Requirement('r', 'create'),), (),
                (TaskSpec('t', 'create', write_scopes=(Path('hello.py'),), criterion_ids=('c',)),),
                (Criterion('c', 'r', 'inspect', True),), ())
            async def planner(request, config):
                self.assertTrue((repo / '.git').is_dir())
                return plan
            output = io.StringIO()
            with patch('codex_flow.cli.load_config', return_value=config), patch('sys.stdin.isatty', return_value=False), contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                code = main(['run', 'Create hello.py', '--repo', str(repo)], store=store, planner=planner)
            self.assertEqual(code, 2, output.getvalue())
            self.assertEqual(json.loads(output.getvalue())['state'], 'awaiting_approval')
            self.assertEqual(original.read_bytes(), b'preserve this')
