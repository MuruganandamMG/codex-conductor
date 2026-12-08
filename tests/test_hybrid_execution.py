import unittest
from dataclasses import replace
from unittest.mock import patch
import _support
import test_runtime as fixture
from codex_flow.contracts import AttemptResult
from codex_flow.controller import advance_run, approve_run
from codex_flow.recovery import run_state
from codex_flow.runtime import RuntimeUnavailable


class HybridExecutionTest(unittest.IsolatedAsyncioTestCase):
    async def test_execution_and_repair_advice_order_budget_and_checks(self):
        __import__('asyncio').get_running_loop().slow_callback_duration = 10
        f = fixture.RuntimeTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.review_failures = 1
        f.config = replace(
            f.config,
            policy=replace(
                f.config.policy,
                gemini_assistance=True,
                gemini_model='gemini-4-hydrogen-medium',
            ),
        )
        advice_calls = []
        order = []
        orig_runner = f.runner

        async def tracked_runner(spec, context):
            if not spec.compatibility_probe:
                order.append(('gpt', spec.selection.role))
            return await orig_runner(spec, context)

        f.runner = tracked_runner

        async def advisor(spec, context):
            advice_calls.append(spec)
            order.append(('gemini', spec.selection.role))
            with f.store._connection() as conn:
                self.assertIsNotNone(
                    conn.execute(
                        'SELECT 1 FROM attempts WHERE attempt_id=?',
                        (spec.attempt_id,),
                    ).fetchone()
                )
            self.assertEqual(spec.selection.provider, 'antigravity')
            return AttemptResult(
                spec.attempt_id,
                0,
                'completed',
                output={'version': 1, 'summary': 'Execution advice.', 'suggestions': []},
            )

        with patch('codex_flow.hybrid.resolve_launcher', return_value=f.launcher), patch(
            'codex_flow.hybrid.managed_advice', advisor
        ):
            runtime, run = await f.start()
            self.assertEqual(run_state(run), 'awaiting_approval')
            approve_run(run.run_id, run.events[-1]['approval_hash'], store=f.store)
            result = await advance_run(
                run.run_id, store=f.store, runtime_root=f.root, runtime=runtime
            )

        self.assertEqual(run_state(result), 'completed')
        self.assertLess(
            order.index(('gemini', 'implementation')),
            order.index(('gpt', 'implementation')),
        )
        self.assertLess(
            order.index(('gemini', 'repair')),
            order.index(('gpt', 'repair')),
        )
        self.assertEqual(result.model_calls, len(f.calls) + len(advice_calls))
        self.assertTrue(any(e.get('type') == 'checks_recorded' for e in result.events))

    async def test_implementation_advice_failure_blocks_gpt_implementation(self):
        __import__('asyncio').get_running_loop().slow_callback_duration = 10
        f = fixture.RuntimeTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.config = replace(
            f.config,
            policy=replace(
                f.config.policy,
                gemini_assistance=True,
                gemini_model='gemini-4-hydrogen-medium',
            ),
        )
        advice_calls = []

        async def advisor(spec, context):
            advice_calls.append(spec)
            if spec.selection.role == 'implementation':
                return AttemptResult(
                    spec.attempt_id, 1, 'failed', 'implementation-advice-failed'
                )
            return AttemptResult(
                spec.attempt_id,
                0,
                'completed',
                output={'version': 1, 'summary': 'Plan advice.', 'suggestions': []},
            )

        with patch('codex_flow.hybrid.resolve_launcher', return_value=f.launcher), patch(
            'codex_flow.hybrid.managed_advice', advisor
        ):
            runtime, run = await f.start()
            self.assertEqual(run_state(run), 'awaiting_approval')
            approve_run(run.run_id, run.events[-1]['approval_hash'], store=f.store)
            with self.assertRaises((ExceptionGroup, RuntimeUnavailable)):
                await advance_run(
                    run.run_id, store=f.store, runtime_root=f.root, runtime=runtime
                )
        result = f.store.read_run(run.run_id)

        self.assertEqual(run_state(result), 'needs_attention')
        self.assertFalse(
            any(
                spec.selection.role == 'implementation' and not spec.compatibility_probe
                for spec in f.calls
            )
        )
        self.assertEqual(result.model_calls, len(f.calls) + len(advice_calls))

    async def test_execution_advice_uses_structured_brief_without_raw_prompt_slicing(self):
        __import__('asyncio').get_running_loop().slow_callback_duration = 10
        f = fixture.RuntimeTest()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.review_failures = 1
        f.config = replace(
            f.config,
            policy=replace(
                f.config.policy,
                gemini_assistance=True,
                gemini_model='gemini-4-hydrogen-medium',
            ),
        )
        advice_prompts = []

        async def advisor(spec, context):
            advice_prompts.append((spec.selection.role, context.prompt))
            return AttemptResult(
                spec.attempt_id,
                0,
                'completed',
                output={'version': 1, 'summary': 'Execution advice.', 'suggestions': ['Check scope.']},
            )

        with patch('codex_flow.hybrid.resolve_launcher', return_value=f.launcher), patch(
            'codex_flow.hybrid.managed_advice', advisor
        ):
            runtime, run = await f.start()
            approve_run(run.run_id, run.events[-1]['approval_hash'], store=f.store)
            result = await advance_run(
                run.run_id, store=f.store, runtime_root=f.root, runtime=runtime
            )

        self.assertEqual(run_state(result), 'completed')
        exec_prompts = [(role, prompt) for role, prompt in advice_prompts if role in ('implementation', 'repair')]
        self.assertEqual([role for role, _ in exec_prompts], ['implementation', 'repair'])
        for role, prompt in exec_prompts:
            self.assertNotIn('Authority: explicit user request', prompt)
            self.assertNotIn('Execution policy:', prompt)
            self.assertIn('Text is updated.', prompt)
            self.assertLess(len(prompt), 6000)
        self.assertIn('Update file.txt', exec_prompts[0][1])
        self.assertIn('Improve implementation.', exec_prompts[1][1])


if __name__ == '__main__':
    unittest.main()
