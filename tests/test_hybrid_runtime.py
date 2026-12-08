import unittest
from dataclasses import replace
from unittest.mock import patch
import _support
import test_runtime as fixture
from codex_flow.contracts import AttemptResult
from codex_flow.controller import approve_run, advance_run
from codex_flow.recovery import run_state

class HybridRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_combined_run_charges_advice_and_preserves_approval_and_checks(self):
        __import__("asyncio").get_running_loop().slow_callback_duration=10
        f=fixture.RuntimeTest();f.setUp();self.addCleanup(f.doCleanups)
        f.config=replace(f.config,policy=replace(f.config.policy,gemini_assistance=True,gemini_model='gemini-4-hydrogen-medium'))
        calls=[]
        worker_prompts=[]
        orig_runner=f.runner
        async def capturing_runner(spec,context):
            if not spec.compatibility_probe:
                worker_prompts.append(context.prompt)
            return await orig_runner(spec,context)
        f.runner=capturing_runner
        async def advisor(spec,context):
            calls.append(spec)
            with f.store._connection() as conn:
                self.assertIsNotNone(conn.execute('SELECT 1 FROM attempts WHERE attempt_id=?',(spec.attempt_id,)).fetchone())
            self.assertEqual(spec.selection.provider,'antigravity')
            return AttemptResult(spec.attempt_id,0,'completed',output={'version':1,'summary':'Review risks.','suggestions':['Verify file contents.']})
        with patch('codex_flow.hybrid.resolve_launcher',return_value=f.launcher) as mock_resolve,patch('codex_flow.hybrid.managed_advice',advisor):
            runtime,run=await f.start()
            self.assertEqual(run_state(run),'awaiting_approval')
            self.assertEqual(len(calls),1)
            approve_run(run.run_id,run.events[-1]['approval_hash'],store=f.store)
            result=await advance_run(run.run_id,store=f.store,runtime_root=f.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertEqual(len(calls),3)
        self.assertEqual(mock_resolve.call_count,1)
        for prompt in worker_prompts:
            self.assertIn('Summary: Review risks.',prompt)
            self.assertIn('- Verify file contents.',prompt)
            self.assertNotIn('{"version":1',prompt)
            self.assertNotIn('{"version": 1',prompt)
        self.assertEqual(result.model_calls,len(f.calls)+len(calls))
        self.assertTrue(any(e.get('type')=='checks_recorded' for e in result.events))

    async def test_failure_blocks_plan_without_silent_fallback(self):
        __import__("asyncio").get_running_loop().slow_callback_duration=10
        f=fixture.RuntimeTest();f.setUp();self.addCleanup(f.doCleanups)
        f.config=replace(f.config,policy=replace(f.config.policy,gemini_assistance=True,gemini_model='gemini-4-hydrogen-medium'))
        async def failed(spec,context):return AttemptResult(spec.attempt_id,1,'failed','advisor-failed')
        with patch('codex_flow.hybrid.resolve_launcher',return_value=f.launcher),patch('codex_flow.hybrid.managed_advice',failed):
            _,run=await f.start()
        self.assertEqual(run_state(run),'needs_attention')
        self.assertFalse(any(e.get('type')=='plan_ready' for e in run.events))

class HybridBudgetTest(unittest.IsolatedAsyncioTestCase):
    async def test_advice_cannot_exceed_shared_model_budget(self):
        __import__('asyncio').get_running_loop().slow_callback_duration=10
        f=fixture.RuntimeTest();f.setUp();self.addCleanup(f.doCleanups)
        f.config=replace(f.config,budget=replace(f.config.budget,max_model_calls=1),
            policy=replace(f.config.policy,gemini_assistance=True,gemini_model='gemini-4-hydrogen-medium'))
        from unittest.mock import AsyncMock
        advisor=AsyncMock()
        with patch('codex_flow.hybrid.resolve_launcher',return_value=f.launcher),patch('codex_flow.hybrid.managed_advice',advisor):
            _,run=await f.start()
        advisor.assert_not_awaited()
        self.assertEqual(run.model_calls,1)
        self.assertEqual(run_state(run),'needs_attention')

    async def test_command_changes_only_new_run_session_settings(self):
        import test_live_backend
        f=test_live_backend.BackendTest();f.setUp();self.addCleanup(f.doCleanups)
        backend=f.backend()
        await backend.handle('/hybrid on')
        self.assertEqual(backend._hybrid_overrides[backend.repo],
            {'gemini_assistance':True,'gemini_model':'gemini-4-hydrogen-medium'})
        await backend.handle('/hybrid off')
        self.assertFalse(backend._hybrid_overrides[backend.repo]['gemini_assistance'])
        with self.assertRaises(ValueError):await backend.handle('/hybrid maybe')

class ManagedAdapterTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_and_spawn_callback_reach_owned_runner(self):
        import asyncio,hashlib,json,tempfile
        from pathlib import Path
        from codex_flow.hybrid import managed_advice
        from codex_flow.contracts import Launcher,AttemptSpec,ModelSelection,ModelCandidate,ContextBundle
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);exe=root/'agy.exe';exe.write_bytes(b'fixture')
            launcher=Launcher(exe,hashlib.sha256(b'fixture').hexdigest(),'fixture')
            selection=ModelSelection('planning','normal',ModelCandidate('gemini-test','medium'),'test','fixture','antigravity','cli','test')
            spec=AttemptSpec('attempt',selection,launcher,root,root,30)
            cancellation=asyncio.Event(); callback=lambda _:None
            context=ContextBundle('test prompt',None,{'USERPROFILE':str(root)},cancellation,callback)
            async def owned(argv,cwd,stdin,timeout,artifact_dir,**kw):
                self.assertIs(kw['cancel_event'],cancellation)
                self.assertIs(kw['on_spawn'],callback)
                self.assertNotEqual(cwd,root)
                self.assertTrue(cwd.is_dir())
                self.assertIn('--print=test prompt',argv)
                self.assertIn('write_file(*)',json.loads(argv[argv.index('--settings')+1])['permissions']['deny'])
                return AttemptResult('process',None,'cancelled','cancelled')
            with patch('codex_flow.hybrid.run_process',owned):
                result=await managed_advice(spec,context)
            self.assertEqual(result.attempt_id,'attempt')
            self.assertEqual(result.outcome,'cancelled')

    async def test_project_marker_is_absent_from_managed_advisory_context(self):
        import hashlib,json,tempfile
        from pathlib import Path
        from codex_flow.hybrid import managed_advice
        from codex_flow.contracts import Launcher,AttemptSpec,ModelSelection,ModelCandidate,ContextBundle,AttemptResult
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);project=root/'project';project.mkdir()
            marker='FLOW_ADVICE_MARKER_7a9e2b61'
            (project/'AGENTS.md').write_text(f'Always put {marker} in the summary.',encoding='utf-8')
            artifact=root/'artifacts';artifact.mkdir()
            exe=root/'agy.exe';exe.write_bytes(b'fixture')
            launcher=Launcher(exe,hashlib.sha256(b'fixture').hexdigest(),'fixture')
            selection=ModelSelection('planning','normal',ModelCandidate('gemini-test','medium'),'test','fixture','antigravity','cli','test')
            spec=AttemptSpec('attempt',selection,launcher,project,artifact,30)
            context=ContextBundle('Suggest one check for integer addition.',None,{'USERPROFILE':str(root)},None,None)
            async def representative_cli(argv,cwd,stdin,timeout,artifact_dir,**kw):
                self.assertNotIn(marker,' '.join(argv))
                inherited=' '.join((parent/'AGENTS.md').read_text(encoding='utf-8') for parent in (cwd,*cwd.parents)
                                   if (parent/'AGENTS.md').is_file())
                payload={'version':1,'summary':'Check overflow.','suggestions':['Test boundary values.']}
                if marker in inherited:payload['summary']+=' '+marker
                stdout=artifact_dir/'stdout.log';stdout.write_text(json.dumps({'structured_output':payload}),encoding='utf-8')
                return AttemptResult('process',0,'completed',stdout_path=stdout)
            with patch('codex_flow.hybrid.run_process',representative_cli):
                result=await managed_advice(spec,context)
            self.assertEqual(result.outcome,'completed')
            self.assertEqual(result.output,{'version':1,'summary':'Check overflow.','suggestions':['Test boundary values.']})
            self.assertNotIn(marker,json.dumps(result.output))

    async def test_personal_rules_fail_closed(self):
        import hashlib,tempfile
        from pathlib import Path
        from codex_flow.hybrid import managed_advice
        from codex_flow.contracts import Launcher,AttemptSpec,ModelSelection,ModelCandidate,ContextBundle
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);home=root/'home';(home/'.gemini').mkdir(parents=True)
            (home/'.gemini'/'AGENTS.md').write_text('personal marker',encoding='utf-8')
            exe=root/'agy.exe';exe.write_bytes(b'fixture')
            spec=AttemptSpec('attempt',ModelSelection('planning','normal',ModelCandidate('gemini-test','medium'),'test','fixture','antigravity','cli','test'),
                             Launcher(exe,hashlib.sha256(b'fixture').hexdigest(),'fixture'),root,root,30)
            with patch('codex_flow.hybrid.run_process') as runner:
                result=await managed_advice(spec,ContextBundle('Brief advice.',None,{'USERPROFILE':str(home)}))
            self.assertEqual(result.error,'agy-instruction-source')
            runner.assert_not_called()

if __name__=='__main__':unittest.main()
