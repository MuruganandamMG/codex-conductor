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
    Launcher,ModelCandidate,Plan,Requirement,RoleConfig,RunConfig,TaskSpec,canonical_data)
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
        return AttemptResult(spec.attempt_id,0,'completed',output=output,session_id=str(__import__('uuid').uuid4()))

    async def start(self):
        runtime=create_runtime(self.store,self.root,workspace_manager=self.manager,runner=self.runner,reporter=self.reporter,env=os.environ)
        self.assertEqual(self.calls,[])
        run=await start_run(self.repo,'Update file.txt to updated.',self.config,store=self.store,runtime_root=self.root,runtime=runtime)
        self.run_id=run.run_id
        return runtime,run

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
        self.assertEqual(sum(spec.selection.role=='review' for spec in self.calls),2)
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

    async def test_final_review_repairs_are_charged_and_rechecked_before_completion(self):
        runtime,run=await self.start()
        self.final_review_failures=1
        approve_run(run.run_id,run.events[-1]['approval_hash'],store=self.store)
        result=await advance_run(run.run_id,store=self.store,runtime_root=self.root,runtime=runtime)
        self.assertEqual(run_state(result),'completed')
        self.assertEqual(result.repair_calls,1)
        self.assertEqual(sum(event.get('type')=='final_repair_reserved' for event in result.events),1)
        self.assertTrue(any(event.get('type')=='checks_recorded' and event.get('phase')=='combined-repair' for event in result.events))
