import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import _support
from codex_flow.cli import main
from codex_flow.contracts import Budget, ExecutionPolicy, RunConfig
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
            with patch('codex_flow.cli.load_config', return_value=config), contextlib.redirect_stdout(output):
                code = main(['run', 'Create hello.py', '--repo', str(repo)], store=store, planner=planner)
            result = json.loads(output.getvalue())
            self.assertEqual(code, 3)
            self.assertEqual(result['reason'], 'baseline-capture-failed')
            self.assertIn('not a git repository', result['detail'])
            self.assertEqual(result['model_calls'], 0)
            planner.assert_not_awaited()
