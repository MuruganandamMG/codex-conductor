"""Native check outcomes must reach independent review without trusting stale logs."""
import json
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

import _support
from support.repos import repository
from codex_flow.contracts import (AttemptResult, Budget, CheckSpec, Criterion,
    ExecutionPolicy, Plan, Requirement, RunConfig, TaskSpec)
from codex_flow.runtime import create_runtime, RuntimeUnavailable
from codex_flow.store import Store
from codex_flow.workspace import WorkspaceManager


class ReviewHandoffTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = repository(self.parent / 'source')
        self.root = self.parent / 'runtime'
        self.store = Store(self.root / 'store.db')
        self.config = RunConfig(self.repo, Budget(), ExecutionPolicy(), {}, {}, 'handoff')
        self.run = self.store.create_run(self.config, 'Verify the original approved check.')
        self.manager = WorkspaceManager(self.root)
        self.workspace = self.manager.capture_baseline(self.repo, self.run.run_id)
        self.task = TaskSpec('task', 'Inspect file', write_scopes=(Path('file.txt'),),
                             criterion_ids=('c',), check_ids=('native',))
        self.check = CheckSpec('native', (sys.executable, '-B', '-c',
            "import sys; print('native-out token=log-secret'); print('private-'+'value'); print('x'*10000); print('native-err', file=sys.stderr)"),
            Path('.'), 10, ('c',), replay_safe=True)
        self.plan = Plan(1, (Requirement('r', 'Native verification'),), (), (self.task,),
                         (Criterion('c', 'r', 'Native check succeeds'),), (self.check,))
        self.runtime = create_runtime(self.store, self.root, workspace_manager=self.manager,
                                      env={**os.environ, 'EXAMPLE_SECRET': 'private-value'})
        self.runtime._append(self.run.run_id, {'type': 'running'})
        self.runtime._selection = AsyncMock(return_value=(None, None))
        self.runtime._spec = lambda *args, **kwargs: SimpleNamespace(attempt_id='review-fixture', required_tools=())
        self.prompts = []

        async def inspect(run_id, task_id, spec, context):
            self.prompts.append(context.prompt)
            payload = json.loads(context.prompt.split('Controller check evidence (JSON):\n', 1)[1])
            accepted = all(item['credited'] and item['status'] == 'passed' and item['exit_code'] == 0
                           for item in payload)
            findings = [] if accepted else [{'severity': 'medium', 'location': 'native',
                'reason': 'Current authenticated check evidence is unavailable.',
                'criterion': 'c', 'disposition': 'Obtain current evidence.'}]
            return AttemptResult('review-fixture', 0, 'completed', output={
                'version': 1, 'candidate_fingerprint': self.manager.fingerprint(self.workspace),
                'outcome': 'accepted' if accepted else 'changes-required', 'findings': findings})
        self.runtime._invoke = inspect

    async def asyncSetUp(self):
        __import__('asyncio').get_running_loop().slow_callback_duration = 10

    async def run_check(self):
        passed, evidence, _ = await self.runtime._checks(self.run.run_id, self.workspace,
                                                       self.plan, task=self.task)
        self.assertTrue(passed)
        return evidence[0]

    async def review(self):
        return await self.runtime._review(self.run.run_id, self.task, self.workspace, self.plan)

    async def test_native_pass_and_actual_scrubbed_logs_reach_review(self):
        evidence = await self.run_check()
        review = await self.review()
        self.assertTrue(review.accepted)
        prompt = self.prompts[-1]
        self.assertIn('native-out', prompt)
        self.assertIn('native-err', prompt)
        self.assertNotIn('log-secret', prompt)
        self.assertNotIn('private-value', prompt)
        self.assertIn(evidence.environment_hash, prompt)
        self.assertIn(evidence.command_hash, prompt)
        payload = json.loads(prompt.split('Controller check evidence (JSON):\n')[1])[0]
        self.assertEqual(payload['approved_contract']['argv'][:3], list(self.check.argv[:3]))
        self.assertTrue(payload['logs']['stdout']['truncated'])
        self.assertLessEqual(len(payload['logs']['stdout']['excerpt']), 2100)
        self.assertEqual(payload['candidate_fingerprint'], self.manager.fingerprint(self.workspace))

    @unittest.skipUnless(os.name == 'nt', 'Windows 8.3 path spelling')
    async def test_review_accepts_long_spelling_of_owned_short_artifact_root(self):
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(self.root), buffer, len(buffer))
        if not length or length >= len(buffer) or buffer.value.casefold() == str(self.root).casefold():
            self.skipTest('No distinct 8.3 path is available')
        self.runtime.root = Path(buffer.value)
        await self.run_check()
        self.assertTrue((await self.review()).accepted)

    async def test_repeated_long_secret_cannot_leak_after_excerpt_redaction(self):
        self.runtime.check_env['EXAMPLE_SECRET'] = 'S' * 3000
        self.check = replace(self.check, argv=(sys.executable, '-B', '-c',
            "print('S'*3000); print('S'*3000)"))
        self.plan = replace(self.plan, checks=(self.check,))
        await self.run_check()
        self.assertTrue((await self.review()).accepted)
        payload = json.loads(self.prompts[-1].split('Controller check evidence (JSON):\n')[1])
        excerpt = payload[0]['logs']['stdout']['excerpt']
        self.assertNotIn('S' * 40, excerpt)
        self.assertIn('[REDACTED]', excerpt)

    async def test_missing_stale_changed_logs_and_environment_do_not_credit_a_pass(self):
        async def refused():
            calls = len(self.prompts)
            selections = self.runtime._selection.await_count
            with self.assertRaises(RuntimeUnavailable):
                await self.review()
            self.assertEqual(len(self.prompts), calls)
            self.assertEqual(self.runtime._selection.await_count, selections)
        await refused()
        evidence = await self.run_check()
        original = evidence.stdout_path.read_bytes()
        evidence.stdout_path.write_bytes(b'tampered-passed')
        await refused()
        evidence.stdout_path.write_bytes(original)
        evidence.stderr_path.unlink()
        await refused()
        await self.run_check()
        self.runtime.check_env['PATH'] = self.runtime.check_env.get('PATH', '') + os.pathsep + 'changed'
        await refused()
        await self.run_check()
        latest = self.store.read_run(self.run.run_id).events[-1]
        stale = {**latest['evidence'][0], 'candidate_fingerprint': 'stale-tree'}
        self.runtime._append(self.run.run_id, {**latest, 'evidence': [stale]})
        await refused()
        for changed in ({'command_hash': 'wrong-contract'}, {'status': 'source-mutated'}, {'exit_code': 7}):
            self.runtime._append(self.run.run_id, {**latest, 'evidence': [{**latest['evidence'][0], **changed}]})
            await refused()
        await self.run_check()
        (self.workspace.root / 'file.txt').write_text('candidate changed')
        await refused()


if __name__ == '__main__':
    unittest.main()
