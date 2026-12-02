"""Planner capability handoff and run-local native executable resolution."""
import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import _support
from codex_flow.contracts import (Budget, CheckSpec, Criterion, ExecutionPolicy,
    Plan, Requirement, RunConfig, TaskSpec, canonical_data)
from codex_flow.runtime import Runtime
from codex_flow.process import private_capture


class PlannerContractTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config = RunConfig(self.root, Budget(), ExecutionPolicy(allowed_tools=('shell',)), {}, {}, 'fixture')
        self.plan = Plan(1, (Requirement('r', 'Print hello.'),), (),
            (TaskSpec('hello', 'Implement hello.', write_scopes=(Path('hello.py'),),
                criterion_ids=('c',), check_ids=('check',), tools=('shell',)),),
            (Criterion('c', 'r', 'Prints hello.'),),
            (CheckSpec('check', (sys.executable, 'hello.py'), Path('.'), 10, ('c',), replay_safe=True),))
        self.runtime = Runtime(SimpleNamespace(read_run=lambda _: SimpleNamespace(events=[])), self.root/'runtime', env={'PATH':'caller-path'})
        self.runtime._selection = AsyncMock(return_value=(None, None))
        self.runtime._spec = Mock(return_value=None)
        self.runtime._invoke = AsyncMock(return_value=SimpleNamespace(outcome='completed', output=canonical_data(self.plan)))

    async def test_plan_handoff_exposes_policy_and_future_execution_roles(self):
        result = await self.runtime.plan('run', 'Print hello.', self.config, None)
        self.assertEqual(result, self.plan)
        context = self.runtime._invoke.call_args.args[3]
        self.assertIn('Allowed logical task tools (exact policy names): ["shell"]', context.prompt)
        self.assertIn('read-only', context.prompt)
        self.assertIn('controller provisions', context.prompt)
        self.assertIn('workspace-write', context.prompt)
        self.assertIn('Do not add requirements or tasks for framework planning, review, workspace provisioning, or permission changes', context.prompt)
        self.assertIn('manual criteria only when the user explicitly requires human acceptance', context.prompt)
        self.assertIn(str(Path(sys.executable).resolve()), context.prompt)
        self.assertEqual(self.runtime._spec.call_args.kwargs['tools'], ('shell',))

    async def test_actual_invalid_tool_names_are_still_rejected(self):
        response = canonical_data(self.plan)
        response['tasks'][0]['tools'] = ['functions.exec', 'exec_command', 'apply_patch']
        self.runtime._invoke.return_value.output = response
        with self.assertRaisesRegex(ValueError, 'outside the execution policy'):
            await self.runtime.plan('run', 'Print hello.', self.config, None)

    async def test_invalid_plan_gets_one_readonly_correction_with_contract_feedback(self):
        self.runtime._invoke.side_effect=[SimpleNamespace(outcome='failed',error='invalid-output',validation_error='write_scopes contains an unsafe Windows path component'),
                                         SimpleNamespace(outcome='completed',output=canonical_data(self.plan))]
        self.assertEqual(await self.runtime.plan('run','Print hello.',self.config,None),self.plan)
        self.assertEqual(self.runtime._invoke.await_count,2)
        context=self.runtime._invoke.call_args.args[3]
        self.assertIn('never globs',context.prompt)
        self.assertIn('variable NAMES only',context.prompt)
        self.assertIn('never SKILL.md paths',context.prompt)
        self.assertIn('unsafe Windows path component',context.prompt)

    async def test_invalid_plan_correction_is_bounded(self):
        self.runtime._invoke.return_value=SimpleNamespace(outcome='failed',error='invalid-output',validation_error='bad scope')
        with self.assertRaisesRegex(Exception,'one bounded correction'):
            await self.runtime.plan('run','Print hello.',self.config,None)
        self.assertEqual(self.runtime._invoke.await_count,2)


class RuntimePythonEnvironmentTest(unittest.TestCase):
    def test_native_python_resolves_in_worker_and_check_environments_without_global_edits(self):
        executable = Path(sys.executable).resolve()
        if executable.name.lower() != 'python.exe' or 'windowsapps' in (p.lower() for p in executable.parts):
            self.skipTest('Requires an ordinary native Windows Python')
        with tempfile.TemporaryDirectory() as temporary:
            supplied = {'Path':str(Path(temporary)/'WindowsApps'), 'SYSTEMROOT':os.environ['SYSTEMROOT']}
            original = dict(supplied)
            global_path = os.environ.get('PATH')
            runtime = Runtime(None, Path(temporary)/'runtime', env=supplied)
            for env in (runtime.check_env, runtime.env):
                path = next(value for key,value in env.items() if key.upper() == 'PATH')
                self.assertEqual(path.split(os.pathsep), [str(executable.parent), original['Path']])
                self.assertEqual(Path(shutil.which('python.exe', path=path)).resolve(), executable)
                completed, stdout, stderr = asyncio.run(private_capture(
                    ['python.exe','-c','import sys; print(sys.executable)'], Path(temporary).resolve(), 10, env=env))
                self.assertEqual(completed.exit_code, 0, stderr.decode())
                self.assertEqual(Path(stdout.decode().strip()).resolve(), executable)
            self.assertEqual(supplied, original)
            self.assertEqual(os.environ.get('PATH'), global_path)

    def test_alias_and_non_python_files_do_not_change_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in ('WindowsApps/python.exe', 'normal/launcher.exe'):
                executable = root/relative
                executable.parent.mkdir(exist_ok=True)
                executable.write_bytes(b'fixture')
                with patch('codex_flow.runtime.sys.executable', str(executable)):
                    runtime = Runtime(None, root/'runtime', env={'PATH':'original'})
                    self.assertEqual(runtime.check_env['PATH'], 'original')
                    self.assertEqual(runtime.env['PATH'], 'original')
