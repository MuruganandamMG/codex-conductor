"""Offline coverage for the inline-request, exact-approval command."""
import json
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

import _support
import test_cli
from codex_flow.contracts import canonical_data
from codex_flow.recovery import latest_event, run_state
from support.repos import git


def objects(output):
    """Read JSON summaries even when a human prompt separates them."""
    decoder = json.JSONDecoder()
    result = []
    while output:
        position = output.find("{")
        if position < 0:
            break
        output = output[position:]
        try:
            value, end = decoder.raw_decode(output)
        except ValueError:
            output = output[1:]
            continue
        result.append(value)
        output = output[end:]
    return result


class RunCommandTest(unittest.TestCase):
    setUp = test_cli.CliTest.setUp
    call = test_cli.CliTest.call

    def invoke(self, request="change file", *, answer="no", tty=True, extra=(), **kwargs):
        create_run = self.store.create_run

        def remember(*args, **kw):
            run = create_run(*args, **kw)
            self.run_id = run.run_id
            return run

        planner = kwargs.pop("planner", AsyncMock(return_value=self.plan))
        with patch.object(self.store, "create_run", side_effect=remember), \
                patch("codex_flow.cli.load_config", return_value=self.config), \
                patch("sys.stdin.isatty", return_value=tty), \
                patch("builtins.input", side_effect=answer if callable(answer) else None,
                      return_value=answer) as prompt:
            code, output = self.call(["run", request, "--repo", str(self.repo), *extra],
                                     planner=planner, **kwargs)
        return code, output, planner, prompt

    def test_inline_request_prints_actual_plan_and_hash_without_request_file(self):
        self.request.unlink()

        def decline(*args):
            run = self.store.read_run(self.run_id)
            event = latest_event(run, "plan_ready")
            import sys
            displayed = objects(sys.stdout.getvalue())
            self.assertTrue(any(item.get("approval_hash") == event["approval_hash"] and
                                item.get("plan") == canonical_data(self.plan) for item in displayed))
            return "no"

        code, output, planner, prompt = self.invoke("literal inline request\nwith details", answer=decline)
        self.assertEqual(code, 2, output)
        planner.assert_awaited_once_with("literal inline request\nwith details", self.config)
        prompt.assert_called_once()
        self.assertEqual(run_state(self.store.read_run(self.run_id)), "awaiting_approval")

    def test_decline_empty_eof_and_noninteractive_never_approve_or_dispatch(self):
        for answer, tty in (("n", True), ("", True), ("yes", False), (EOFError, True)):
            with self.subTest(answer=answer, tty=tty):
                advance = AsyncMock()
                dispatch = Mock()

                def response(*args):
                    if answer is EOFError:
                        raise EOFError
                    return answer

                with patch("codex_flow.controller.advance_run", advance):
                    code, output, _, prompt = self.invoke(answer=response, tty=tty, dispatch=dispatch)
                self.assertEqual(code, 2, output)
                run = self.store.read_run(self.run_id)
                self.assertEqual(run_state(run), "awaiting_approval")
                self.assertIsNone(latest_event(run, "approved"))
                advance.assert_not_awaited()
                dispatch.assert_not_called()
                self.assertEqual(prompt.call_count, int(tty))

    def test_yes_approves_displayed_hash_before_existing_runtime_continuation_and_exports(self):
        source_before = git(self.repo, "status", "--porcelain")
        runtime = object()
        dispatch = Mock()
        attempt_factory = Mock()

        async def complete(run_id, **kwargs):
            run = self.store.read_run(run_id)
            self.assertEqual(run_state(run), "approved")
            self.assertEqual(latest_event(run, "approved")["approval_hash"],
                             latest_event(run, "plan_ready")["approval_hash"])
            self.assertTrue(kwargs["resume"])
            self.assertIs(kwargs["runtime"], runtime)
            self.assertIs(kwargs["store"], self.store)
            self.assertIs(kwargs["dispatch"], dispatch)
            self.assertIs(kwargs["attempt_factory"], attempt_factory)
            workspace = self.manager._load(self.manager._run(run_id) / "integration.json")
            (workspace.root / "file.txt").write_text("completed candidate\n", encoding="utf-8")
            return self.store.transition(run_id, run.version, {"type": "completed"})

        for answer in ("y", "yes"):
            with self.subTest(answer=answer), patch("codex_flow.controller.advance_run", side_effect=complete) as advance:
                code, output, _, _ = self.invoke(answer=answer, runtime=runtime,
                                                dispatch=dispatch, attempt_factory=attempt_factory)
            self.assertEqual(code, 0, output)
            advance.assert_awaited_once()
            summary = objects(output)[-1]
            self.assertEqual(summary["state"], "completed")
            from pathlib import Path
            report = Path(summary["report"])
            candidate_patch = Path(summary["patch"])
            self.assertEqual(json.loads(report.read_text())["run_id"], self.run_id)
            self.assertIn("+completed candidate", candidate_patch.read_text())
            self.assertEqual(git(self.repo, "status", "--porcelain"), source_before)
            self.assertEqual((self.repo / "file.txt").read_bytes(), b"original\n")

    def test_request_validation_precedes_planner_and_runtime_creation(self):
        for request in ("", " \n\t", "x" * (1024 * 1024 + 1), "é" * (512 * 1024 + 1)):
            with self.subTest(length=len(request)), patch("codex_flow.runtime.create_runtime") as factory:
                planner = AsyncMock(return_value=self.plan)
                code, output, _, prompt = self.invoke(request, planner=planner)
                self.assertEqual(code, 64, output)
                planner.assert_not_awaited()
                factory.assert_not_called()
                prompt.assert_not_called()

    def test_worker_markers_reject_before_planner(self):
        for marker in ("CODEX_FLOW_WORKER", "CODEX_FLOW_WORKER_RUN_ID"):
            with self.subTest(marker=marker), patch.dict(os.environ, {marker: "worker"}):
                code, output, planner, prompt = self.invoke()
            self.assertEqual(code, 64, output)
            planner.assert_not_awaited()
            prompt.assert_not_called()

    def test_changed_plan_while_reading_approval_cannot_be_approved(self):
        def change_plan(*args):
            run = self.store.read_run(self.run_id)
            event = dict(latest_event(run, "plan_ready"))
            event["approval_hash"] = "changed-after-display"
            self.store.transition(self.run_id, run.version, event)
            return "yes"

        with patch("codex_flow.controller.advance_run", new_callable=AsyncMock) as advance:
            code, output, _, _ = self.invoke(answer=change_plan, runtime=object())
        self.assertEqual(code, 2, output)
        run = self.store.read_run(self.run_id)
        self.assertEqual(run_state(run), "awaiting_approval")
        self.assertIsNone(latest_event(run, "approved"))
        advance.assert_not_awaited()

    def test_default_repository_and_project_config(self):
        planner = AsyncMock(return_value=self.plan)
        config_file = self.tmp / "project.toml"
        config_file.write_text("[budget]\nmax_model_calls=40\n", encoding="utf-8")
        previous = os.getcwd()
        try:
            os.chdir(self.repo)
            with patch("codex_flow.cli.load_config", return_value=self.config) as load, \
                    patch("sys.stdin.isatty", return_value=False):
                code, output = self.call(["run", "change file", "--project-config", str(config_file)], planner=planner)
        finally:
            os.chdir(previous)
        self.assertEqual(code, 2, output)
        self.assertEqual(load.call_args.args[0].resolve(), self.repo)
        self.assertEqual(load.call_args.args[1], {"project_config": config_file})
        planner.assert_awaited_once_with("change file", self.config)


if __name__ == "__main__":
    unittest.main()
