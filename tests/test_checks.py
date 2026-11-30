from dataclasses import replace
import unittest

from _support import IsolatedRepositoryTest
from codex_flow.contracts import CheckSpec, Criterion, Plan, Requirement
from codex_flow.checks import CheckEvidence, criteria_status, check_contract_hash


class CriteriaTests(IsolatedRepositoryTest):
    def setUp(self):
        super().setUp()
        from pathlib import Path
        self.check = CheckSpec('tests', ('python', '-m', 'unittest'), Path('.'), 30, ('works',))
        self.plan = Plan(1, (Requirement('r', 'works'),), (), (),
                         (Criterion('works', 'r', 'automated'), Criterion('visual', 'r', 'inspect', True)),
                         (self.check,))
        self.evidence = CheckEvidence('tests', 'tree-a', check_contract_hash(self.check),
                                      'env-a', 'passed', 0, None, None)

    def test_passing_command_cannot_accept_human_criterion(self):
        self.assertEqual(criteria_status(self.plan, [self.evidence], {}, 'tree-a'),
                         {'works': 'verified', 'visual': 'manual-required'})

    def test_code_change_invalidates_both_test_and_manual_acceptance(self):
        result = criteria_status(self.plan, [self.evidence], {'visual': 'tree-a'}, 'tree-b')
        self.assertEqual(result, {'works': 'stale', 'visual': 'manual-required'})

    def test_command_change_and_failed_check_are_not_verified(self):
        changed = replace(self.check, argv=('python', '-m', 'other'))
        self.assertEqual(criteria_status(replace(self.plan, checks=(changed,)),
                                        [self.evidence], {}, 'tree-a')['works'], 'stale')
        failed = replace(self.evidence, status='failed', exit_code=1)
        self.assertEqual(criteria_status(self.plan, [failed], {}, 'tree-a')['works'], 'failed')

    def test_matching_manual_decision_is_explicit_and_fingerprint_bound(self):
        self.assertEqual(criteria_status(self.plan, [], {'visual': 'tree-a'}, 'tree-a')['visual'],
                         'human-accepted')

    def test_new_failed_evidence_supersedes_older_pass(self):
        failed = replace(self.evidence, status='failed', exit_code=1)
        self.assertEqual(criteria_status(self.plan, [self.evidence, failed], {}, 'tree-a')['works'],
                         'failed')

    def test_changed_environment_invalidates_old_results(self):
        self.assertEqual(criteria_status(self.plan, [self.evidence], {}, 'tree-a',
                                        environment_hashes={'tests': 'env-b'})['works'], 'stale')


class CheckRunnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from uuid import uuid4
        from support.repos import repository
        from codex_flow.workspace import WorkspaceManager
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = repository(self.root / 'source')
        self.manager = WorkspaceManager(self.root / 'runtime')
        self.run_id = str(uuid4())
        self.workspace = self.manager.capture_baseline(self.repo, self.run_id)
        self.logs = self.root / 'logs'
        self.logs.mkdir()

    def spec(self, code, *, check_id='check', timeout=5, replay_safe=True):
        import sys
        from pathlib import Path
        return CheckSpec(check_id, (sys.executable, '-c', code), Path('.'), timeout,
                         ('works',), (), replay_safe)

    async def run_specs(self, checks, **kwargs):
        import os
        from codex_flow.checks import run_checks
        return await run_checks(checks, self.workspace, self.run_id,
                                approved_checks=checks, artifact_root=self.logs,
                                env=dict(os.environ), fingerprint_fn=self.manager.fingerprint,
                                **kwargs)

    async def test_actual_pass_failure_and_missing_executable(self):
        from pathlib import Path
        a = self.spec('print("ok")', check_id='pass')
        b = self.spec('raise SystemExit(7)', check_id='fail')
        c = CheckSpec('missing', (str(self.root / 'missing.exe'),), Path('.'), 3, ('works',))
        results = await self.run_specs((a, b, c))
        self.assertEqual([r.status for r in results], ['passed', 'failed', 'unavailable'],
                         [str(p.relative_to(self.workspace.root)) for p in self.workspace.root.rglob('*')
                          if p.name != '.git'])
        self.assertEqual(results[0].stdout_path.read_text().strip(), 'ok')
        self.assertEqual(results[1].exit_code, 7)
        self.assertTrue(results[0].artifact_hashes)

    async def test_source_mutating_check_cannot_verify_starting_tree(self):
        check = self.spec('from pathlib import Path; Path("file.txt").write_text("changed")')
        result, = await self.run_specs((check,))
        self.assertEqual(result.status, 'source-mutated')

    async def test_unapproved_command_and_outside_cwd_are_rejected(self):
        import os
        from pathlib import Path
        from codex_flow.checks import run_checks
        check = self.spec('print("unauthorized")')
        with self.assertRaises(ValueError):
            await run_checks((check,), self.workspace, self.run_id, approved_checks=(),
                             artifact_root=self.logs, env=dict(os.environ),
                             fingerprint_fn=self.manager.fingerprint)
        outside = replace(check, cwd=Path('..'))
        with self.assertRaises(ValueError):
            await self.run_specs((outside,))

    async def test_timeout_and_non_replay_safe_restart_are_not_passes(self):
        slow = self.spec('import time; time.sleep(20)', timeout=1)
        timed, = await self.run_specs((slow,))
        self.assertEqual(timed.status, 'failed')
        self.assertEqual(timed.error, 'timeout')
        unsafe = self.spec('raise SystemExit(99)', check_id='unsafe', replay_safe=False)
        result, = await self.run_specs((unsafe,), replay=True)
        self.assertEqual(result.status, 'interrupted')
        self.assertIsNone(result.stdout_path)

    async def test_cancelled_check_is_interrupted_and_credentials_are_filtered(self):
        import asyncio, os
        from codex_flow.checks import run_checks
        event = asyncio.Event()
        event.set()
        check = self.spec('import time; time.sleep(20)')
        result, = await self.run_specs((check,), cancel_event=event)
        self.assertEqual(result.status, 'interrupted')
        self.assertEqual(result.error, 'cancelled')
        safe = replace(self.spec('import os; print(os.getenv("MYSQL_PWD"))', check_id='safe'),
                       environment=('MYSQL_PWD',))
        result, = await run_checks((safe,), self.workspace, self.run_id, approved_checks=(safe,),
            artifact_root=self.logs, env={**os.environ, 'MYSQL_PWD': 'harmless-sentinel'},
            fingerprint_fn=self.manager.fingerprint)
        self.assertEqual(result.status, 'passed')
        self.assertEqual(result.stdout_path.read_text().strip(), 'None')
