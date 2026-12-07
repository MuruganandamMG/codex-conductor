import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import _support
import test_cli
from codex_flow.backend import FlowBackend
from codex_flow.recovery import latest_event, run_state
from codex_flow.telemetry import bind_sink


class PipelineBusyTest(unittest.IsolatedAsyncioTestCase):
    setUp = test_cli.CliTest.setUp

    def backend(self, **kwargs):
        return FlowBackend(
            self.repo,
            store=self.store,
            runtime_root=self.store.path.parent,
            workspace_manager=self.manager,
            **kwargs,
        )

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def test_busy_acknowledgements_skip_ask_and_do_not_approve(self):
        planning_started = asyncio.Event()
        release_planning = asyncio.Event()

        async def blocking_planner(request, config):
            planning_started.set()
            await release_planning.wait()
            return self.plan

        ask = AsyncMock(return_value={'intent': 'change', 'message': 'Should not be called', 'request': 'ignored'})
        backend = self.backend(planner=blocking_planner, ask=ask)

        with patch('codex_flow.config.load_config', return_value=self.config), bind_sink(backend.publish):
            plan_task = asyncio.create_task(backend.handle('/run update file.txt'))
            await asyncio.wait_for(planning_started.wait(), timeout=5)
            self.assertTrue(backend._busy)

            for ack in ('yup', 'OK!', 'go ahead'):
                await backend.handle(ack)

            ask.assert_not_awaited()
            notices = [e['message'] for e in backend.drain() if e['type'] == 'notice']
            self.assertEqual(len(notices), 3)
            for message in notices:
                self.assertIn('progress continues', message)
                self.assertIn('Review plan', message)

            release_planning.set()
            await asyncio.wait_for(plan_task, timeout=5)

        run = self.store.read_run(backend.run_id)
        self.assertEqual(run_state(run), 'awaiting_approval')
        self.assertIsNone(latest_event(run, 'approved'))

    async def test_genuine_questions_are_still_answered_while_busy(self):
        planning_started = asyncio.Event()
        release_planning = asyncio.Event()

        async def blocking_planner(request, config):
            planning_started.set()
            await release_planning.wait()
            return self.plan

        ask = AsyncMock(return_value={'intent': 'answer', 'message': 'file.txt has original content.', 'request': ''})
        backend = self.backend(planner=blocking_planner, ask=ask)

        with patch('codex_flow.config.load_config', return_value=self.config), bind_sink(backend.publish):
            plan_task = asyncio.create_task(backend.handle('/run update file.txt'))
            await asyncio.wait_for(planning_started.wait(), timeout=5)

            await backend.handle('What is currently in file.txt?')
            await backend.handle('yup?')

            self.assertEqual(ask.await_count, 2)
            answers = [e['message'] for e in backend.drain() if e['type'] == 'answer']
            self.assertEqual(answers, ['file.txt has original content.', 'file.txt has original content.'])

            release_planning.set()
            await asyncio.wait_for(plan_task, timeout=5)

    async def test_change_intent_during_busy_publishes_notice_without_second_pipeline(self):
        planning_started = asyncio.Event()
        release_planning = asyncio.Event()
        planner_calls = []

        async def blocking_planner(request, config):
            planner_calls.append(request)
            planning_started.set()
            await release_planning.wait()
            return self.plan

        ask = AsyncMock(return_value={'intent': 'change', 'message': 'I can start that change.', 'request': 'SECOND'})
        backend = self.backend(planner=blocking_planner, ask=ask)

        with patch('codex_flow.config.load_config', return_value=self.config), bind_sink(backend.publish):
            plan_task = asyncio.create_task(backend.handle('/run first change'))
            await asyncio.wait_for(planning_started.wait(), timeout=5)

            await backend.handle('Can you also explain how errors are handled?')

            events = backend.drain()
            self.assertFalse(any(e['type'] == 'answer' for e in events))
            notices = [e['message'] for e in events if e['type'] == 'notice']
            self.assertTrue(any('progress continues' in msg and 'Review plan' in msg for msg in notices))
            self.assertEqual(len(planner_calls), 1)

            release_planning.set()
            await asyncio.wait_for(plan_task, timeout=5)
            first_run_id = backend.run_id

            await backend.handle('Should we also touch README?')
            events = backend.drain()
            notices = [e['message'] for e in events if e['type'] == 'notice']
            self.assertTrue(any('awaiting approval' in msg and 'Review plan' in msg for msg in notices))
            self.assertEqual(len(planner_calls), 1)
            self.assertEqual(backend.run_id, first_run_id)

    async def test_no_stale_run_or_acknowledgement_approval(self):
        ask = AsyncMock(return_value={'intent': 'change', 'message': 'Approved!', 'request': 'ignored'})
        backend = self.backend(planner=AsyncMock(return_value=self.plan), ask=ask)

        with patch('codex_flow.config.load_config', return_value=self.config), bind_sink(backend.publish):
            await backend.handle('/run update file')
            first_run_id = backend.run_id
            first_hash = latest_event(self.store.read_run(first_run_id), 'plan_ready')['approval_hash']

            await backend.handle('yup')
            ask.assert_not_awaited()
            self.assertEqual(run_state(self.store.read_run(first_run_id)), 'awaiting_approval')
            self.assertIsNone(latest_event(self.store.read_run(first_run_id), 'approved'))

            await backend.handle('/cancel')
            await backend.handle('/run update file again')
            second_run_id = backend.run_id
            self.assertNotEqual(second_run_id, first_run_id)

            with self.assertRaisesRegex(ValueError, 'selected run changed'):
                await backend.handle_action('approve', run_id=first_run_id, plan_hash=first_hash)
            with self.assertRaises(Exception):
                await backend.handle(f'/approve {first_hash}')

            self.assertEqual(run_state(self.store.read_run(second_run_id)), 'awaiting_approval')
            self.assertIsNone(latest_event(self.store.read_run(second_run_id), 'approved'))


if __name__ == '__main__':
    unittest.main()
