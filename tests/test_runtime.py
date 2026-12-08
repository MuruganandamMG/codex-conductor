"""Full runtime bridge with only the external model turn replaced."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from dataclasses import replace
import _support
from support.repos import repository,git
from codex_flow.contracts import (AttemptResult,Budget,CapabilityReport,CheckSpec,Criterion,ExecutionPolicy,
    Launcher,ModelCandidate,Plan,Requirement,RoleConfig,RunConfig,TaskSpec,ProcessIdentity,canonical_data)
from codex_flow.controller import start_run,approve_run,advance_run
from codex_flow.recovery import run_state
from codex_flow.runtime import create_runtime
from codex_flow.store import Store
from codex_flow.workspace import WorkspaceManager

class RuntimeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.parent=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo=repository(self.parent/'source')
        self.root=self.parent/'private'
        self.store=Store(self.root/'store.db')
        self.manager=WorkspaceManager(self.root)
        candidate=ModelCandidate('fixture-model','medium')
        self.config=RunConfig(self.repo,Budget(max_model_calls=20),ExecutionPolicy(),
            {role:RoleConfig((candidate,),()) for role in ('planning','implementation','repair','review')},{},'runtime-fixture')
        check=CheckSpec('verify',(sys.executable,'-c',"from pathlib import Path; assert Path('file.txt').read_text() == 'updated\\n'"),Path('.'),20,('c',),replay_safe=True)
        self.plan=Plan(1,(Requirement('r','Update text.'),),(),
            (TaskSpec('edit','Update file.txt',write_scopes=(Path('file.txt'),),criterion_ids=('c',),check_ids=('verify',)),),
            (Criterion('c','r','Text is updated.'),),(check,))
        self.calls=[]
        self.review_failures=0
        self.final_review_failures=0
        self.launcher=Launcher(self.parent/'fixture.exe','launcher-hash','fixture-version')

    async def asyncSetUp(self):
        __import__('asyncio').get_running_loop().slow_callback_duration=10

    def reporter(self,repo,config,live):
        self.assertTrue(live)
        return CapabilityReport('fixture-version','openai','chatgpt',(ModelCandidate('fixture-model','medium'),),
                                config_revision_hash=config.revision_hash,launcher=self.launcher,
                                catalog_pairs=(('fixture-model','medium'),))

    async def runner(self,spec,context):
        self.calls.append(spec)
        identity=ProcessIdentity(os.getpid(),123456)
        if context.on_spawn is not None: context.on_spawn(identity)
        # Every inference-like turn must already have a durable charge.
        with self.store._connection() as conn:
            self.assertIsNotNone(conn.execute('SELECT 1 FROM attempts WHERE attempt_id=?',(spec.attempt_id,)).fetchone())
        if spec.compatibility_probe:
            output=canonical_data(self.plan)
        elif spec.selection.role=='planning':
            output=canonical_data(self.plan)
        elif spec.selection.role in ('implementation','repair'):
            (spec.cwd/('remove.txt' if spec.cwd.name=='edit2' else 'file.txt')).write_text('updated\n',encoding='utf-8')
            output={'version':1,'status':'reported','summary':'Updated text.','referenced_files':['file.txt']}
        else:
            state='integration.json' if spec.cwd.name=='integration' else 'worker-'+spec.cwd.name+'.json'
            fingerprint=self.manager.fingerprint(self.manager._load(self.manager._run(self.run_id)/state))
            findings=[]
            if self.review_failures:
                self.review_failures-=1
                findings=[{'severity':'medium','location':'file.txt:1','reason':'Improve implementation.','criterion':'c','disposition':'fix'}]
            elif self.final_review_failures and spec.cwd.name=='integration':
                self.final_review_failures-=1
                findings=[{'severity':'medium','location':'file.txt:1','reason':'Fix final integration behavior.','criterion':'c','disposition':'fix'}]
            output={'version':1,'candidate_fingerprint':fingerprint,'outcome':'changes-required' if findings else 'accepted','findings':findings}
        return AttemptResult(spec.attempt_id,0,'completed',output=output,session_id=str(__import__('uuid').uuid4()),identity=identity)

    async def start(self):
        runtime=create_runtime(self.store,self.root,workspace_manager=self.manager,runner=self.runner,reporter=self.reporter,env=os.environ)
        self.assertEqual(self.calls,[])
        run=await start_run(self.repo,'Update file.txt to updated.',self.config,store=self.store,runtime_root=self.root,runtime=runtime)
        self.run_id=run.run_id
        return runtime,run

    async def test_invalid_planning_correction_is_charged_and_stays_before_approval(self):
        failures=1
        async def runner(spec,context):
            nonlocal failures
            if spec.selection.role=='planning' and not spec.compatibility_probe and failures:
                failures-=1
                return AttemptResult(spec.attempt_id,0,'failed','invalid-output',validation_error='write_scopes must be literal paths')
            return await self.runner(spec,context)
        runtime=create_runtime(self.store,self.root,workspace_manager=self.manager,runner=runner,reporter=self.reporter)
        run=await start_run(self.repo,'Update file.txt',self.config,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(run),'awaiting_approval')
        self.assertEqual(run.model_calls,3)  # compatibility, rejected plan, correction
        self.assertEqual(run.repair_calls,0)
        finished=[e for e in run.events if e.get('type')=='attempt_finished']
        self.assertEqual(finished[1]['validation_error'],'write_scopes must be literal paths')
        self.assertFalse(any(e.get('type') in ('approved','needs_attention') for e in run.events))
        self.assertEqual((self.repo/'file.txt').read_text(),'original\n')

    async def test_invalid_planning_correction_exhaustion_stops_without_approval(self):
        async def runner(spec,context):
            if spec.selection.role=='planning' and not spec.compatibility_probe:
                return AttemptResult(spec.attempt_id,0,'failed','invalid-output',validation_error='bad scope')
            return await self.runner(spec,context)
        runtime=create_runtime(self.store,self.root,workspace_manager=self.manager,runner=runner,reporter=self.reporter)
        run=await start_run(self.repo,'Update file.txt',self.config,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(run),'needs_attention')
        self.assertEqual(run.model_calls,3)
        self.assertFalse(any(e.get('type')=='approved' for e in run.events))

    async def test_actual_bridge_plans_approves_checks_reviews_integrates_and_finishes(self):
        original=git(self.repo,'status','--porcelain=v1','-z')
        runtime,run=await self.start()
        self.assertEqual(run_state(run),'awaiting_approval')
        self.assertEqual([spec.compatibility_probe for spec in self.calls],[True,False])
        self.assertEqual((self.repo/'file.txt').read_text(),'original\n')
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertEqual(result.model_calls,len(self.calls))
        self.assertEqual(sum(spec.selection.role=='review' for spec in self.calls),1)
        self.assertEqual((self.repo/'file.txt').read_text(),'original\n')
        self.assertEqual(git(self.repo,'status','--porcelain=v1','-z'),original)
        self.assertTrue(any(event.get('type')=='checks_recorded' and event.get('phase')=='final' for event in result.events))
        self.store.check_integrity()

    async def test_independent_review_failure_routes_bounded_repair_and_fresh_review(self):
        runtime,run=await self.start()
        self.review_failures=1
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertEqual(result.repair_calls,1)
        reviews=[event for event in result.events if event.get('type')=='review_recorded']
        self.assertEqual([event['outcome'] for event in reviews],['changes-required','accepted','accepted'])
        self.assertTrue(all(spec.expected_session_id is None for spec in self.calls))

    async def test_dependency_rebases_before_dispatch_and_combined_checks_exclude_future_tasks(self):
        second=TaskSpec('edit2','Update remove.txt',dependencies=('edit',),write_scopes=(Path('remove.txt'),),criterion_ids=('c2',),check_ids=('verify2',))
        check=replace(self.plan.checks[0],id='verify2',argv=(sys.executable,'-c',"from pathlib import Path; assert Path('remove.txt').read_text() == 'updated\\n'"),criterion_ids=('c2',))
        self.plan=replace(self.plan,tasks=(*self.plan.tasks,second),criteria=(*self.plan.criteria,Criterion('c2','r','Second text updated.')),checks=(*self.plan.checks,check))
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertTrue(any(event.get('type')=='dependent_rebased' and event.get('task_id')=='edit2' for event in result.events))
        combined=[event for event in result.events if event.get('type')=='checks_recorded' and event.get('phase')=='combined']
        self.assertEqual([len(event['evidence']) for event in combined],[1,2])
        self.assertEqual(sum(spec.selection.role=='review' for spec in self.calls),3)

    async def test_planning_prompt_is_compact_without_duplicating_full_json_schema(self):
        prompts=[]
        original=self.runner
        async def capturing_runner(spec,context):
            if spec.selection.role=='planning' and not spec.compatibility_probe:
                prompts.append(context.prompt)
            return await original(spec,context)
        runtime=create_runtime(self.store,self.root,workspace_manager=self.manager,runner=capturing_runner,reporter=self.reporter,env=os.environ)
        run=await start_run(self.repo,'Update file.txt to updated.',self.config,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(run),'awaiting_approval')
        self.assertEqual(len(prompts),1)
        prompt=prompts[0]
        self.assertNotIn('$schema',prompt)
        self.assertNotIn('additionalProperties',prompt)
        self.assertIn('write_scopes',prompt)
        self.assertIn('checks[].environment',prompt)
        self.assertIn('skills',prompt)
        self.assertLess(len(prompt),5000)

    async def test_final_review_repairs_are_charged_and_rechecked_before_completion(self):
        runtime,run=await self.start()
        self.final_review_failures=1
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertEqual(result.repair_calls,1)
        self.assertEqual(sum(event.get('type')=='final_repair_reserved' for event in result.events),1)
        self.assertTrue(any(event.get('type')=='checks_recorded' and event.get('phase')=='combined-repair' for event in result.events))

    async def test_positive_persisted_gate_admits_two_overlapping_isolated_workers(self):
        import asyncio
        second=TaskSpec('edit2','Update remove.txt',write_scopes=(Path('remove.txt'),),criterion_ids=('c2',),check_ids=('verify2',))
        check=replace(self.plan.checks[0],id='verify2',argv=(sys.executable,'-c',"from pathlib import Path; assert Path('remove.txt').read_text() == 'updated\\n'"),criterion_ids=('c2',))
        self.plan=replace(self.plan,tasks=(*self.plan.tasks,second),criteria=(*self.plan.criteria,Criterion('c2','r','Second text updated.')),checks=(*self.plan.checks,check))
        runtime,run=await self.start()
        self.assertFalse(await runtime._parallel_proven(run.run_id))
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        gate={'type':'parallel_compatibility','verified':True,'overlap_proven':True,'capacity':2,
              'config_revision_hash':self.config.revision_hash,'launcher_hash':self.launcher.sha256,
              'attempt_ids':[spec.attempt_id for spec in self.calls[:2]]}
        runtime._append(run.run_id,{**gate,'config_revision_hash':'stale'})
        self.assertFalse(await runtime._parallel_proven(run.run_id))
        runtime._append(run.run_id,gate)
        self.assertTrue(await runtime._parallel_proven(run.run_id))
        arrived=set()
        both=asyncio.Event()
        original=runtime.runner
        async def barrier_runner(spec,context):
            if not spec.compatibility_probe and spec.selection.role=='implementation':
                arrived.add(spec.cwd)
                if len(arrived)==2: both.set()
                await asyncio.wait_for(both.wait(),timeout=15)
            return await original(spec,context)
        runtime.runner=barrier_runner
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertEqual(len(arrived),2)
        self.assertEqual(sum(event.get('type')=='task_integrated' for event in result.events),2)
        self.assertEqual(result.model_calls,len(self.calls))
        self.store.check_integrity()

    def _setup_two_disjoint_tasks(self):
        self.config=replace(self.config,budget=Budget(max_model_calls=20,max_model_processes=2))
        second=TaskSpec('edit2','Update remove.txt',write_scopes=(Path('remove.txt'),),criterion_ids=('c2',),check_ids=('verify2',))
        check=replace(self.plan.checks[0],id='verify2',argv=(sys.executable,'-c',"from pathlib import Path; assert Path('remove.txt').read_text() == 'updated\\n'"),criterion_ids=('c2',))
        self.plan=replace(self.plan,tasks=(*self.plan.tasks,second),criteria=(*self.plan.criteria,Criterion('c2','r','Second text updated.')),checks=(*self.plan.checks,check))

    async def test_parallel_compatibility_probed_and_enables_concurrent_disjoint_workers(self):
        import asyncio
        self._setup_two_disjoint_tasks()
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        probe_arrived=set()
        probe_both=asyncio.Event()
        impl_arrived=set()
        impl_both=asyncio.Event()
        original=runtime.runner
        async def barrier_runner(spec,context):
            if spec.compatibility_probe:
                probe_arrived.add(spec.attempt_id)
                if len(probe_arrived)==2: probe_both.set()
                await asyncio.wait_for(probe_both.wait(),timeout=5)
            elif spec.selection.role=='implementation':
                impl_arrived.add(spec.cwd)
                if len(impl_arrived)==2: impl_both.set()
                await asyncio.wait_for(impl_both.wait(),timeout=5)
            return await original(spec,context)
        runtime.runner=barrier_runner
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        gates=[event for event in result.events if event.get('type')=='parallel_compatibility']
        self.assertEqual(len(gates),1)
        self.assertTrue(gates[0]['verified'])
        self.assertTrue(gates[0]['overlap_proven'])
        self.assertEqual(gates[0]['capacity'],2)
        self.assertEqual(len(probe_arrived),2)
        self.assertEqual(len(impl_arrived),2)
        self.assertEqual(sum(event.get('type')=='task_integrated' for event in result.events),2)
        self.assertEqual(result.model_calls,len(self.calls))
        self.store.check_integrity()

    async def test_single_task_plan_skips_parallel_probe(self):
        self.config=replace(self.config,budget=Budget(max_model_calls=20,max_model_processes=2))
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertFalse(any(event.get('type')=='parallel_compatibility' for event in result.events))
        self.assertEqual(sum(spec.compatibility_probe for spec in self.calls),1)
        self.store.check_integrity()

    async def test_non_overlapping_probe_falls_back_to_serial_without_failing_run(self):
        import asyncio
        self._setup_two_disjoint_tasks()
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        probe_count=0
        first_probe_done=asyncio.Event()
        original=runtime.runner
        async def serial_probe_runner(spec,context):
            nonlocal probe_count
            if spec.compatibility_probe:
                probe_count+=1
                if probe_count==2:
                    await asyncio.wait_for(first_probe_done.wait(),timeout=5)
                    while not any(e.get('type')=='attempt_finished' and e.get('task_id')=='parallel-compatibility'
                                  for e in self.store.read_run(run.run_id).events):
                        await asyncio.sleep(0.01)
                    await asyncio.sleep(0.02)
                result=await original(spec,context)
                if probe_count==1:
                    first_probe_done.set()
                return result
            return await original(spec,context)
        runtime.runner=serial_probe_runner
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        gates=[event for event in result.events if event.get('type')=='parallel_compatibility']
        self.assertEqual(len(gates),1)
        self.assertFalse(gates[0]['verified'])
        self.assertFalse(gates[0]['overlap_proven'])
        self.assertEqual(sum(event.get('type')=='task_integrated' for event in result.events),2)
        self.assertEqual(result.model_calls,len(self.calls))
        self.store.check_integrity()

    async def test_slot_busy_probe_falls_back_to_serial_without_failing_run(self):
        from codex_flow.resources import acquire_resources
        self._setup_two_disjoint_tasks()
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        async with acquire_resources(('model-slot-1',),'external-test',root=self.root):
            result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        gates=[event for event in result.events if event.get('type')=='parallel_compatibility']
        self.assertEqual(len(gates),1)
        self.assertFalse(gates[0]['verified'])
        self.assertFalse(gates[0]['overlap_proven'])
        self.assertEqual(gates[0]['reason'],'slot-busy')
        self.assertEqual(sum(event.get('type')=='task_integrated' for event in result.events),2)
        self.store.check_integrity()

    async def test_parallel_probe_quota_exhausted_fails_closed_without_poisoning_gate(self):
        import asyncio
        from codex_flow.resources import subscription_gate_reason
        from codex_flow.runtime import RuntimeUnavailable
        self._setup_two_disjoint_tasks()
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        arrived=set()
        both=asyncio.Event()
        async def quota_runner(spec,context):
            if spec.compatibility_probe:
                arrived.add(spec.attempt_id)
                if len(arrived)==2: both.set()
                await asyncio.wait_for(both.wait(),timeout=5)
                return AttemptResult(spec.attempt_id,1,'failed','quota-exhausted')
            return await self.runner(spec,context)
        runtime.runner=quota_runner
        with self.assertRaises((RuntimeUnavailable,ExceptionGroup)):
            await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        final_run=self.store.read_run(run.run_id)
        self.assertEqual(run_state(final_run),'needs_attention')
        self.assertFalse(any(event.get('type')=='parallel_compatibility' for event in final_run.events))
        self.assertEqual(subscription_gate_reason(root=self.root),'quota-exhausted')
        self.store.check_integrity()

    async def test_parallel_probe_workspace_mutation_fails_closed(self):
        from codex_flow.runtime import RuntimeUnavailable
        self._setup_two_disjoint_tasks()
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        mutated=False
        original=runtime.runner
        async def mutating_probe_runner(spec,context):
            nonlocal mutated
            if spec.compatibility_probe and not mutated:
                mutated=True
                (spec.cwd/'mutated.txt').write_text('dirty\n',encoding='utf-8')
            return await original(spec,context)
        runtime.runner=mutating_probe_runner
        with self.assertRaises((RuntimeUnavailable,ExceptionGroup)):
            await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        final_run=self.store.read_run(run.run_id)
        self.assertEqual(run_state(final_run),'needs_attention')
        self.assertTrue(any(event.get('type')=='needs_attention' and event.get('reason')=='compatibility-probe-mutated-workspace'
                            for event in final_run.events))
        self.assertFalse(any(event.get('type')=='parallel_compatibility' for event in final_run.events))
        self.store.check_integrity()

    async def test_review_retries_once_on_invalid_finding_and_fails_closed_when_repeated(self):
        from codex_flow.runtime import RuntimeUnavailable
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        invalid_reviews=1
        review_prompts=[]
        original=runtime.runner
        async def bad_once_runner(spec,context):
            nonlocal invalid_reviews
            if spec.selection.role=='review' and not spec.compatibility_probe:
                review_prompts.append(context.prompt)
                if invalid_reviews:
                    invalid_reviews-=1
                    return AttemptResult(spec.attempt_id,0,'completed',output={
                        'version':1,'candidate_fingerprint':'wrong','outcome':'changes-required',
                        'findings':[{'severity':'low','location':'file.txt','reason':'note','criterion':'unknown','disposition':'fix'}]})
            return await original(spec,context)
        runtime.runner=bad_once_runner
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertEqual(len(review_prompts),2)
        self.assertIn('Allowed criterion IDs: ["c"]',review_prompts[0])
        self.assertIn('Your prior review response was rejected',review_prompts[1])

        self.calls.clear()
        runtime2,run2=await self.start()
        approve_run(run2.run_id,run2.events[-1]['approval_hash'],store=self.store)
        async def always_bad_review(spec,context):
            if spec.selection.role=='review' and not spec.compatibility_probe:
                return AttemptResult(spec.attempt_id,0,'completed',output={
                    'version':1,'candidate_fingerprint':'wrong','outcome':'accepted','findings':[]})
            return await original(spec,context)
        runtime2.runner=always_bad_review
        with self.assertRaises(RuntimeUnavailable):
            await advance_run(run2.run_id,store=self.store,runtime_root=self.root,runtime=runtime2)
        self.assertEqual(run_state(self.store.read_run(run2.run_id)),'needs_attention')

    async def test_manual_resume_uses_exact_existing_candidate_without_reimplementation(self):
        self.plan=replace(self.plan,tasks=(replace(self.plan.tasks[0],check_ids=()),),criteria=(replace(self.plan.criteria[0],manual=True),),checks=())
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        blocked=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(blocked),'needs_attention')
        implementations=sum(spec.selection.role=='implementation' for spec in self.calls)
        worker=self.manager._load(self.manager._run(run.run_id)/'worker-edit.json')
        fingerprint=self.manager.fingerprint(worker)
        runtime._append(run.run_id,{'type':'manual_acceptance','actor':'human','criterion_id':'c','candidate_fingerprint':fingerprint,'evidence_ref':'fixture-human-evidence'})
        await runtime.resume_manual(run.run_id,'edit')
        self.assertEqual(run_state(self.store.read_run(run.run_id)),'completed')
        self.assertEqual(sum(spec.selection.role=='implementation' for spec in self.calls),implementations)

    async def test_stale_manual_evidence_never_resumes_or_reimplements(self):
        self.plan=replace(self.plan,tasks=(replace(self.plan.tasks[0],check_ids=()),),criteria=(replace(self.plan.criteria[0],manual=True),),checks=())
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        before=len(self.calls)
        runtime._append(run.run_id,{'type':'manual_acceptance','actor':'human','criterion_id':'c','candidate_fingerprint':'stale','evidence_ref':'fixture-human-evidence'})
        from codex_flow.runtime import RuntimeUnavailable
        with self.assertRaises(RuntimeUnavailable): await runtime.resume_manual(run.run_id,'edit')
        self.assertEqual(run_state(self.store.read_run(run.run_id)),'needs_attention')
        self.assertEqual(len(self.calls),before)

    async def test_ambiguous_existing_worker_is_preserved_without_reimplementation(self):
        runtime,run=await self.start()
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        runtime._append(run.run_id,{'type':'task_reserved','task_id':'edit'})
        integration=runtime._integration(run.run_id)
        from codex_flow.workspace import _text
        worker=self.manager.create_worker(run.run_id,self.plan.tasks[0],_text(integration.root,'rev-parse','HEAD'))
        (worker.root/'file.txt').write_bytes(b'partial uncertain output')
        await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        result=self.store.read_run(run.run_id)
        self.assertEqual(run_state(result),'needs_attention')
        self.assertEqual(result.events[-1]['reason'],'interrupted-worker-result-uncertain')
        self.assertEqual((worker.root/'file.txt').read_bytes(),b'partial uncertain output')
        self.assertEqual(len(self.calls),2)

class ExternalLayoutTest(unittest.TestCase):
    def test_checkout_paths_are_external_metadata_private_and_reload_is_bound(self):
        from uuid import uuid4
        from codex_flow.workspace import WorkspaceError
        with tempfile.TemporaryDirectory() as folder:
            parent=Path(folder).resolve()
            repo=repository(parent/'source')
            state=parent/'private-state'
            Store(state/'store.db')
            checkout=parent/'ordinary-checkouts'
            manager=WorkspaceManager(state,checkout_root=checkout)
            run_id=str(uuid4())
            integration=manager.capture_baseline(repo,run_id)
            worker=manager.create_worker(run_id,TaskSpec('leaf','Fixture'),integration.baseline)
            self.assertTrue(integration.root.is_relative_to(checkout))
            self.assertTrue(worker.root.is_relative_to(checkout))
            self.assertFalse(worker.root.is_relative_to(state))
            self.assertTrue((state/'runs'/run_id/'worker-leaf.json').exists())
            reloaded=WorkspaceManager(state)
            self.assertEqual(reloaded.fingerprint(worker),manager.fingerprint(worker))
            with self.assertRaises(WorkspaceError):
                WorkspaceManager(state,checkout_root=parent/'other').fingerprint(worker)
            self.assertEqual(git(repo,'status','--porcelain=v1'),b'')

class IntegrationControlBoundaryTest(unittest.IsolatedAsyncioTestCase):
    async def test_paused_state_from_interrupted_combined_check_is_preserved(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,patch
        from codex_flow.runtime import Runtime
        from codex_flow.contracts import ContextBundle
        from test_store import config
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()/'private'
            store=Store(root/'store.db')
            run=store.create_run(config(root),'fixture')
            task=TaskSpec('edit','Fixture',write_scopes=(Path('file.txt'),),criterion_ids=('c',))
            plan=Plan(1,(Requirement('r','fixture'),),(),(task,),(Criterion('c','r','fixture',True),),())
            worker=SimpleNamespace(root=root,repository=root)
            runtime=Runtime(store,root,workspace_manager=SimpleNamespace(create_worker=lambda *args:worker,checkpoint=lambda *args:'a'*40))
            runtime._plan=lambda rid:plan
            runtime._integration=lambda rid:worker
            runtime._selection=AsyncMock(return_value=(None,None))
            runtime._spec=lambda *args,**kwargs:SimpleNamespace(attempt_id='fixture')
            runtime._context=AsyncMock(return_value=ContextBundle('fixture',run.config,{}))
            runtime._invoke=AsyncMock(return_value=AttemptResult('fixture',0,'completed',output={'status':'reported'}))
            runtime._checks=AsyncMock(return_value=(True,[],{'c':'verified'}))
            runtime._review=AsyncMock(return_value=SimpleNamespace(accepted=True))
            runtime._control_gate=AsyncMock(return_value=True)
            store.transition(run.run_id,0,{'type':'running'})
            async def interrupted(*args,**kwargs):
                current=store.read_run(run.run_id)
                store.transition(run.run_id,current.version,{'type':'paused','reason':'combined-check-control'})
                return SimpleNamespace(status='needs_attention',reason='combined-check-error')
            with patch('codex_flow.runtime._text',return_value='a'*40),patch('codex_flow.runtime._git',return_value=b''),\
                 patch('codex_flow.context.context_manifest',return_value={}),patch('codex_flow.runtime.integrate_result',side_effect=interrupted):
                await runtime._leaf(run.run_id,'edit')
            self.assertEqual(run_state(store.read_run(run.run_id)),'paused')
            self.assertFalse(any(event.get('type')=='needs_attention' for event in store.read_run(run.run_id).events))
