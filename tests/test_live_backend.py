import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import _support
import test_cli
from codex_flow.backend import FlowBackend
from codex_flow.recovery import run_state, latest_event
from codex_flow.telemetry import bind_sink


class BackendTest(unittest.IsolatedAsyncioTestCase):
    setUp = test_cli.CliTest.setUp

    def backend(self, **kwargs):
        return FlowBackend(self.repo,store=self.store,runtime_root=self.store.path.parent,
                           workspace_manager=self.manager,**kwargs)

    async def asyncSetUp(self): asyncio.get_running_loop().slow_callback_duration = 10

    async def test_typed_approval_rejects_stale_run_and_hash(self):
        backend=self.backend(planner=AsyncMock(return_value=self.plan))
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('/run update file')
            with self.assertRaisesRegex(ValueError,'selected run changed'):
                await backend.handle_action('approve',run_id='old-run',plan_hash='old-hash')
            with self.assertRaises(Exception):
                await backend.handle_action('approve',run_id=backend.run_id,plan_hash='old-hash')
        self.assertIsNone(latest_event(self.store.read_run(backend.run_id),'approved'))

    async def test_auto_approve_applies_only_to_new_validated_plans(self):
        backend = self.backend(planner=AsyncMock(return_value=self.plan))
        with (patch('codex_flow.config.load_config', return_value=self.config),
              patch.object(backend, '_advance', new_callable=AsyncMock) as advance,
              bind_sink(backend.publish)):
            await backend.handle('/run first change')
            pending = backend.run_id
            await backend.handle('/permissions auto-approve')
            self.assertEqual(run_state(self.store.read_run(pending)), 'awaiting_approval')
            advance.assert_not_awaited()
            await backend.handle('/cancel')
            await backend.handle('/run second change')
            run = self.store.read_run(backend.run_id)
            self.assertEqual(run_state(run), 'approved')
            self.assertEqual(latest_event(run, 'approved')['approval_hash'],
                             latest_event(run, 'plan_ready')['approval_hash'])
            advance.assert_awaited_once()
            await backend.handle('/permissions manual')
            self.assertFalse(backend.auto_approve)

    async def test_project_selection_uses_literal_path_and_saved_run_choices(self):
        backend=self.backend()
        run=self.store.create_run(self.config,'inspect')
        await backend.handle_action('runs')
        options=next(e for e in backend.drain() if e['type']=='ui_options')
        self.assertEqual(options['items'][0]['id'],run.run_id)
        child=self.tmp/'Unicode café %PATH%'
        child.mkdir()
        await backend.handle_action('project',path=str(child))
        self.assertEqual(backend.repo,child)

    async def test_typed_manual_decision_uses_displayed_candidate(self):
        backend=self.backend(planner=AsyncMock(return_value=self.plan))
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('/run update file')
            await backend.handle_action('decisions',run_id=backend.run_id)
            options=next(e for e in backend.drain() if e['type']=='ui_options')
            item=options['items'][0]
            with self.assertRaisesRegex(ValueError,'stale'):
                await backend.handle_action('decision',run_id=backend.run_id,kind='accept',identity=item['id'],candidate='old',evidence='Observed the result')
            await backend.handle_action('decision',run_id=backend.run_id,kind='accept',identity=item['id'],candidate=item['candidate'],evidence='Observed café %PATH% $value by hand')
        event=latest_event(self.store.read_run(backend.run_id),'manual_acceptance')
        self.assertEqual(event['candidate_fingerprint'],item['candidate'])

    async def test_resume_retries_slot_blocked_planning_without_approving(self):
        from codex_flow.locks import LockBusy
        planner = AsyncMock(side_effect=[LockBusy('All model process slots are occupied'),self.plan])
        backend = self.backend(planner=planner)
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('/run original request')
            previous = backend.run_id
            self.assertEqual(run_state(self.store.read_run(previous)),'needs_attention')
            await backend.handle('/resume')
        self.assertNotEqual(backend.run_id,previous)
        run = self.store.read_run(backend.run_id)
        self.assertEqual(run.request_ref,'original request')
        self.assertEqual(run_state(run),'awaiting_approval')
        self.assertIsNone(latest_event(run,'approved'))

    async def test_invalid_planning_output_cannot_be_human_accepted(self):
        backend=self.backend()
        run=self.store.create_run(self.config,'original request')
        self.store.transition(run.run_id,run.version,{'type':'needs_attention','reason':'invalid-output'})
        backend.run_id=run.run_id
        with self.assertRaisesRegex(ValueError,'no validated plan'):
            await backend.handle('/accept')

    async def test_readonly_answer_and_clarification_do_not_create_run(self):
        for intent in ('answer','clarify'):
            ask = AsyncMock(return_value={'intent':intent,'message':'Here is the answer','request':''})
            backend = self.backend(ask=ask)
            with bind_sink(backend.publish): await backend.handle('Explain this project')
            self.assertIsNone(backend.run_id)
            self.assertTrue(any(e['type']=='answer' for e in backend.drain()))

    async def test_change_reaches_exact_approval_without_writable_dispatch(self):
        ask = AsyncMock(return_value={'intent':'change','message':'I will prepare a plan','request':'MODEL REWRITE'})
        planner = AsyncMock(return_value=self.plan)
        backend = self.backend(ask=ask,planner=planner)
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('Update file.txt exactly as requested')
        planner.assert_awaited_once_with('Update file.txt exactly as requested',self.config)
        run = self.store.read_run(backend.run_id)
        self.assertEqual(run_state(run),'awaiting_approval')
        self.assertIsNone(latest_event(run,'approved'))
        with self.assertRaises(Exception): await backend.handle('/approve stale-hash')
        self.assertEqual(run_state(self.store.read_run(run.run_id)),'awaiting_approval')
        self.assertEqual((self.repo/'file.txt').read_text(),'original\n')

    async def test_pause_and_cancel_are_requests_and_do_not_signal_external_workers(self):
        backend = self.backend(planner=AsyncMock(return_value=self.plan))
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('/run update file')
            await backend.handle('/cancel')
        run = self.store.read_run(backend.run_id)
        self.assertEqual(run_state(run),'cancelled')
        self.assertTrue(all(r.applied_at for r in self.store.list_control_requests(run.run_id)))

    async def test_new_change_is_rejected_while_approval_is_pending(self):
        backend = self.backend(planner=AsyncMock(return_value=self.plan))
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('/run first')
            with self.assertRaisesRegex(ValueError,'Resolve or cancel'): await backend.handle('/run second')

    async def test_clarification_preserves_original_user_request(self):
        ask = AsyncMock(side_effect=[{'intent':'clarify','message':'Which file?','request':''},
                                     {'intent':'change','message':'Planning now','request':'UNTRUSTED REWRITE'}])
        planner = AsyncMock(return_value=self.plan)
        backend = self.backend(ask=ask,planner=planner)
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('Make the text blue')
            await backend.handle('file.txt')
        planner.assert_awaited_once_with('Make the text blue\n\nfile.txt',self.config)

    async def test_slow_chat_does_not_block_command_queue_and_shutdown_waits_for_cancel(self):
        entered = __import__('threading').Event()
        async def ask(repo,prompt,*,cancel_event,**kwargs):
            entered.set()
            await cancel_event.wait()
            return {'intent':'answer','message':'cancelled','request':''}
        backend = self.backend(ask=ask)
        future = backend.submit('slow question')
        self.assertTrue(await asyncio.to_thread(entered.wait,5))
        help_future = backend.submit('/help')
        await asyncio.wrap_future(help_future)
        self.assertFalse(future.done())
        closed = backend.close()
        await asyncio.wait_for(asyncio.wrap_future(closed),5)
        backend.join()
        self.assertFalse(backend._thread.is_alive())
        self.assertTrue(future.done())

    async def test_inline_acceptance_is_bound_to_exact_candidate(self):
        backend = self.backend(planner=AsyncMock(return_value=self.plan))
        with patch('codex_flow.config.load_config',return_value=self.config),bind_sink(backend.publish):
            await backend.handle('/run update file')
            workspace = self.manager._load(self.manager._run(backend.run_id)/'integration.json')
            candidate = self.manager.fingerprint(workspace)
            with self.assertRaisesRegex(ValueError,'stale'):
                await backend.handle('/accept c stale-hash Looks good')
            await backend.handle(f'/accept c {candidate} Checked %PATH% $var `literal` by hand')
        event = latest_event(self.store.read_run(backend.run_id),'manual_acceptance')
        self.assertEqual(event['candidate_fingerprint'],candidate)
        self.assertEqual(event['actor'],'human')

    async def test_backend_drops_out_of_order_run_notifications(self):
        from types import SimpleNamespace
        backend = self.backend()
        backend.publish({'type':'run','run':SimpleNamespace(run_id='run',version=2)})
        backend.publish({'type':'run','run':SimpleNamespace(run_id='run',version=1)})
        self.assertEqual(backend._seen_version,2)
        self.assertEqual(len(backend.drain()),1)

    async def test_retained_raw_pages_preserve_utf8_and_short_stderr(self):
        from uuid import uuid4
        from codex_flow.contracts import AttemptSpec,ModelSelection,ModelCandidate,Launcher
        from codex_flow.privacy import ensure_private_root
        backend = self.backend()
        run = self.store.create_run(self.config,'inspect')
        backend.publish({'type':'run','run':run})
        identity = str(uuid4())
        directory = self.store.path.parent / ('attempt-'+identity)
        ensure_private_root(directory)
        (directory/'stdout.log').write_bytes(('a'*16383+'€'+'b'*300).encode('utf-8'))
        (directory/'stderr.log').write_text('short diagnostic',encoding='utf-8')
        selection = ModelSelection('implementation','normal',ModelCandidate('fixture','medium'),'test',
                                   '0.172.0','openai','chatgpt',self.config.revision_hash)
        spec = AttemptSpec(identity,selection,Launcher(self.repo/'fixture.exe','hash','0.172.0'),self.repo,directory,10)
        self.store.reserve_attempt(run.run_id,'a',spec,repair=False)
        await backend.handle(f'/log {identity} 1')
        document = next(e for e in backend.drain() if e['type']=='document')
        self.assertNotIn('\ufffd',document['text'])
        self.assertIn('€',document['text'])
        self.assertIn('short diagnostic',document['text'])

    async def test_live_service_drives_real_controller_through_candidate_review(self):
        # Replace only inference: worktrees, checks, review binding, integration,
        # approval and patch/report export all execute through the production service.
        from test_runtime import RuntimeTest
        from codex_flow.runtime import create_runtime
        fixture = RuntimeTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        runtime = create_runtime(fixture.store,fixture.root,workspace_manager=fixture.manager,
                                 runner=fixture.runner,reporter=fixture.reporter)
        ask = AsyncMock(return_value={'intent':'change','message':'Preparing plan','request':'ignored'})
        backend = FlowBackend(fixture.repo,store=fixture.store,runtime_root=fixture.root,
                              workspace_manager=fixture.manager,runtime=runtime,ask=ask)
        with patch('codex_flow.config.load_config',return_value=fixture.config),bind_sink(backend.publish):
            await backend.handle('Update file.txt')
            run = fixture.store.read_run(backend.run_id)
            fixture.run_id = run.run_id
            self.assertEqual(run_state(run),'awaiting_approval')
            await backend.handle_action('approve',run_id=run.run_id,plan_hash=latest_event(run,'plan_ready')['approval_hash'])
            self.assertEqual(run_state(fixture.store.read_run(run.run_id)),'completed')
            await backend.handle_action('diff',run_id=run.run_id)
            await backend.handle_action('report',run_id=run.run_id)
        events = backend.drain(10000)
        stages = {event.get('stage') for event in events if event['type']=='stage'}
        self.assertTrue({'planning','implementation','checks','review'} <= stages)
        documents = {e['title']:e for e in events if e['type']=='document'}
        self.assertIn('+updated',documents['diff']['text'])
        self.assertIn(run.run_id,documents['report']['text'])
        self.assertEqual((fixture.repo/'file.txt').read_text(),'original\n')


if __name__ == '__main__': unittest.main()
