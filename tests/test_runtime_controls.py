"""Durable user controls must interrupt a running native verification command."""
import asyncio
from pathlib import Path
import sys
import tempfile
import time
import unittest

import _support
from support.repos import repository
from codex_flow.contracts import Budget, CheckSpec, Criterion, ExecutionPolicy, Plan, Requirement, RunConfig
from codex_flow.recovery import latest_event, run_state
from codex_flow.runtime import RuntimeUnavailable, create_runtime
from codex_flow.store import Store
from codex_flow.workspace import WorkspaceManager


class RuntimeControlTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_during_native_check_stops_before_delayed_effect(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary).resolve()
            repo = repository(parent / 'source')
            root = parent / 'state'
            store = Store(root / 'store.db')
            config = RunConfig(repo, Budget(), ExecutionPolicy(), {}, {}, 'controls-fixture')
            run = store.create_run(config, 'native verification control')
            store.transition(run.run_id, run.version, {'type': 'running'})
            manager = WorkspaceManager(root, checkout_root=parent / 'code')
            workspace = manager.capture_baseline(repo, run.run_id)
            check = CheckSpec('long-check', (sys.executable, '-B', '-c',
                "from pathlib import Path; import time; Path('started').write_text('ready'); "
                "time.sleep(15); Path('late-effect').write_text('unsafe')"),
                Path('.'), 25, ('verified',), replay_safe=True)
            plan = Plan(1, (Requirement('request', 'Verify candidate'),), (), (),
                (Criterion('verified', 'request', 'Check passes'),), (check,))
            runtime = create_runtime(store, root, workspace_manager=manager)
            start = time.monotonic()
            pending = asyncio.create_task(runtime._checks(run.run_id, workspace, plan))
            while not (workspace.root / 'started').exists():
                if pending.done():
                    await pending
                    self.fail('Verification stopped before the native command started')
                if time.monotonic() - start > 10:
                    self.fail('Native command did not start')
                await asyncio.sleep(.05)
            store.request_control(run.run_id, 'cancel')
            with self.assertRaises(RuntimeUnavailable):
                await asyncio.wait_for(pending, timeout=8)
            evidence = latest_event(store.read_run(run.run_id), 'checks_recorded')['evidence']
            self.assertEqual(evidence[0]['status'], 'interrupted')
            self.assertEqual(run_state(store.read_run(run.run_id)), 'cancelled')
            self.assertFalse((workspace.root / 'late-effect').exists())
            self.assertLess(time.monotonic() - start, 12)
