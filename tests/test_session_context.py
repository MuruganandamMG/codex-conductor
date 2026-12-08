import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch

import _support
import test_cli
from codex_flow import chat
from codex_flow.backend import FlowBackend
from codex_flow.contracts import canonical_data
from codex_flow.memory import Memory
from codex_flow.runtime import Runtime
from codex_flow.session_context import SessionContext


class SessionContextUnitTest(unittest.TestCase):
    def test_record_turn_and_compact_preserves_recent_turns_and_focus(self):
        ctx = SessionContext()
        padding = " ".join(["details"] * 45)
        for idx in range(5):
            tag = "auth token refresh" if idx == 1 else f"topic {idx}"
            ctx.record_turn(
                f"User asks about {tag} with {padding}",
                f"Assistant explains {tag} with {padding}",
            )

        self.assertEqual(len(ctx.history), 10)
        res = ctx.compact("auth", keep_recent=2)
        self.assertEqual(res.compacted_messages, 6)
        self.assertEqual(res.kept_messages, 4)
        self.assertLess(res.after_chars, res.before_chars)
        self.assertIn("Compaction focus: auth", ctx.summary)
        self.assertIn("auth token refresh", ctx.summary)
        self.assertTrue(ctx.history[0]["content"].startswith("User asks about topic 3"))

    def test_compact_empty_history_is_noop(self):
        ctx = SessionContext()
        res = ctx.compact()
        self.assertEqual(res.compacted_messages, 0)
        self.assertEqual(res.kept_messages, 0)
        self.assertEqual(res.before_chars, 0)
        self.assertEqual(res.after_chars, 0)

    def test_pin_unpin_and_clear_semantics(self):
        ctx = SessionContext()
        self.assertEqual(ctx.pin("Keep Windows path handling"), 1)
        self.assertEqual(ctx.pin("Keep Windows path handling"), 1)
        self.assertEqual(ctx.pin("Prefer unittest"), 2)
        self.assertEqual(len(ctx.pins), 2)

        with self.assertRaises(ValueError):
            ctx.pin("   ")
        with self.assertRaises(ValueError):
            ctx.unpin("99")

        self.assertEqual(ctx.unpin("1"), 1)
        self.assertEqual(ctx.pins, ["Prefer unittest"])

        ctx.record_turn("hello", "world")
        ctx.compact()
        ctx.clear(include_pins=False)
        self.assertEqual(ctx.history, [])
        self.assertEqual(ctx.summary, "")
        self.assertEqual(ctx.pins, ["Prefer unittest"])

        ctx.clear(include_pins=True)
        self.assertEqual(ctx.pins, [])


class SessionContextIntegrationTest(unittest.IsolatedAsyncioTestCase):
    setUp = test_cli.CliTest.setUp

    def backend(self, **kwargs):
        return FlowBackend(
            self.repo,
            store=self.store,
            runtime_root=self.store.path.parent,
            workspace_manager=self.manager,
            **kwargs,
        )

    async def test_chat_prompt_includes_pins_and_summary_only_when_present(self):
        plain = chat._chat_prompt("Check status", [])
        self.assertNotIn("Pinned session context", plain)
        self.assertNotIn("Compacted conversation summary", plain)

        enriched = chat._chat_prompt(
            "Check status",
            [{"role": "user", "content": "hi"}],
            context_summary="- User: earlier question",
            pinned_context=("Use PowerShell syntax",),
        )
        self.assertIn("Pinned session context (user-specified notes):", enriched)
        self.assertIn("- Use PowerShell syntax", enriched)
        self.assertIn("Compacted conversation summary:\n- User: earlier question", enriched)

    async def test_backend_context_compact_pin_and_clear_commands(self):
        seen_calls = []

        async def fake_ask(repo, prompt, *, history=(), cancel_event=None, **kwargs):
            seen_calls.append((prompt, list(history), dict(kwargs)))
            return {"intent": "answer", "message": f"Answer for {prompt}", "request": ""}

        backend = self.backend(ask=fake_ask)
        (self.repo / "AGENTS.md").write_text("Follow repo rules.\n", encoding="utf-8")

        await backend.handle("/context pin Always preserve AGENTS.md")
        await backend.handle("First question")
        await backend.handle("Second question")
        await backend.handle("Third question")

        self.assertEqual(seen_calls[-1][2].get("pinned_context"), ("Always preserve AGENTS.md",))
        self.assertNotIn("context_summary", seen_calls[-1][2])

        await backend.handle("/compact")
        await backend.handle("Fourth question")
        self.assertIn("context_summary", seen_calls[-1][2])
        self.assertIn("First question", seen_calls[-1][2]["context_summary"])

        backend.drain()
        await backend.handle("/context")
        events = backend.drain()
        doc = next(e for e in events if e.get("type") == "document")
        self.assertEqual(doc["title"], "Context")
        self.assertIn("Always preserve AGENTS.md", doc["text"])
        self.assertIn("AGENTS.md", doc["text"])

        await backend.handle("/clear")
        self.assertEqual(backend.history, [])
        self.assertEqual(backend._context.summary, "")
        self.assertEqual(backend._context.pins, ["Always preserve AGENTS.md"])

        await backend.handle("/context unpin all")
        self.assertEqual(backend._context.pins, [])

    async def test_backend_plan_includes_pins_only_when_pinned(self):
        planner = AsyncMock(return_value=self.plan)
        backend = self.backend(planner=planner)
        await backend.handle("/context pin Do not alter public API")
        with patch("codex_flow.config.load_config", return_value=self.config):
            await backend.handle("/run update feature")
        run = self.store.read_run(backend.run_id)
        self.assertIn("update feature", run.request_ref)
        self.assertIn("Do not alter public API", run.request_ref)

    async def test_runtime_wires_memory_into_build_context(self):
        runtime = Runtime(self.store, self.store.path.parent, workspace_manager=self.manager)
        run = self.store.create_run(self.config, "update file")
        plan_payload = canonical_data(self.plan)
        self.store.transition(
            run.run_id,
            run.version,
            {
                "type": "plan_ready",
                "plan": plan_payload,
                "approval_hash": "a" * 64,
                "inputs_hash": "b" * 64,
            },
        )
        task = self.plan.tasks[0]
        plan_hash = __import__("hashlib").sha256(
            json.dumps(plan_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        task_hash = __import__("hashlib").sha256(
            json.dumps(canonical_data(task), sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        runtime._memory_store().record_decision(
            str(self.repo.resolve()),
            "task_summary",
            "Earlier milestone summary for task",
            {f"task:{task.id}": task_hash, "plan": plan_hash},
        )

        workspace = self.manager.capture_baseline(self.repo, run.run_id)
        from types import SimpleNamespace
        spec = SimpleNamespace(
            attempt_id="11111111-1111-4111-8111-111111111111",
            required_tools=(),
        )
        bundle = await runtime._context(run.run_id, task, "implementation", workspace, self.plan, spec)
        self.assertIn("Earlier milestone summary for task", bundle.prompt)
