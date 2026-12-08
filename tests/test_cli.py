import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import _support
from support.repos import repository
from codex_flow.cli import main
from codex_flow.contracts import (Budget, Criterion, ExecutionPolicy, Plan, Requirement, RunConfig, TaskSpec)
from codex_flow.store import Store
from codex_flow.workspace import WorkspaceManager


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = repository(self.tmp / "repo with spaces")
        self.store = Store(self.tmp / "private" / "store.db")
        self.config = RunConfig(self.repo, Budget(), ExecutionPolicy(), {}, {}, "fixture")
        self.plan = Plan(1, (Requirement("r", "inspect"),), (),
            (TaskSpec("a", "a", write_scopes=(Path("file.txt"),), criterion_ids=("c",)),),
            (Criterion("c", "r", "manual inspection", True),), ())
        self.request = self.tmp / "request file.md"
        self.request.write_text("change file", encoding="utf-8")
        self.manager = WorkspaceManager(self.tmp / "workspaces")

    def call(self, args, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = main(args, store=self.store, workspace_manager=self.manager, **kwargs)
        return code, output.getvalue()

    def start(self):
        async def planner(request, config): return self.plan
        with patch("codex_flow.cli.load_config", return_value=self.config):
            code, output = self.call(["start", "--repo", str(self.repo), "--request-file", str(self.request)], planner=planner)
        self.assertEqual(code, 2, output)
        data = json.loads(output)
        return data["run_id"], data["approval_hash"]

    def test_explicit_approval_status_controls_and_invalid_invocations(self):
        run, approval = self.start()
        self.assertEqual(self.call(["approve", run, "--plan-hash", "wrong"])[0], 2)
        self.assertEqual(self.call(["approve", run, "--plan-hash", approval])[0], 0)
        before = self.store.read_run(run).version
        code, output = self.call(["cancel", run])
        self.assertEqual(code, 0)
        self.assertIn("requested", output)
        self.assertEqual(self.store.read_run(run).version, before)
        self.assertEqual(self.call(["status", run, "--json"])[0], 0)
        self.assertEqual(self.call(["status"])[0], 64)
        self.assertEqual(self.call(["status", "not-a-uuid"])[0], 64)
        self.assertEqual(self.call(["resume", run, "--config", "bad.toml"])[0], 64)

    def test_resume_requires_adapter_and_cancel_is_not_confirmed_stop(self):
        run, approval = self.start()
        self.call(["approve", run, "--plan-hash", approval])
        from codex_flow.runtime import RuntimeUnavailable
        with patch("codex_flow.runtime.create_runtime", side_effect=RuntimeUnavailable("execution-adapter-unavailable")):
            code, output = self.call(["resume", run])
        self.assertEqual(code, 3)
        self.assertIn("execution-adapter-unavailable", output)
        self.assertEqual(self.call(["pause", run])[0], 0)

    def test_worker_markers_reject_administrative_commands_without_mutation(self):
        run, approval = self.start()
        before = self.store.read_run(run).version
        for marker in ("CODEX_FLOW_WORKER", "CODEX_FLOW_WORKER_RUN_ID"):
            with patch.dict("os.environ", {marker: run}):
                for args in (["approve", run, "--plan-hash", approval], ["resume", run], ["cancel", run],
                             ["accept", run, "--criterion", "c", "--evidence-file", str(self.request)],
                             ["restore", run, "--task", "a", "--checkpoint", "a" * 40],
                             ["doctor", "--repo", str(self.repo), "--live"]):
                    self.assertEqual(self.call(args)[0], 64)
        self.assertEqual(self.store.read_run(run).version, before)

    def test_exact_candidate_acceptance_waiver_and_report_redaction(self):
        run, approval = self.start()
        candidate = self.manager.fingerprint(self.manager._load(self.manager._run(run) / "integration.json"))
        code, output = self.call(["accept", run, "--criterion", "c", "--candidate", candidate,
                                  "--evidence-file", str(self.request)])
        self.assertEqual(code, 0, output)
        current = self.store.read_run(run)
        self.store.transition(run, current.version, {"type": "review_recorded", "candidate_fingerprint": candidate,
            "findings": [{"id": "finding", "severity": "high", "reason": "token=secretvalue"}]})
        self.assertEqual(self.call(["waive", run, "--finding", "finding", "--candidate", "stale", "--reason-file", str(self.request)])[0], 64)
        self.assertEqual(self.call(["waive", run, "--finding", "finding", "--candidate", candidate, "--reason-file", str(self.request)])[0], 0)
        destination = self.tmp / "report.json"
        code, output = self.call(["report", run, "--destination", str(destination)])
        self.assertEqual(code, 0, output)
        report = json.loads(destination.read_text())
        self.assertEqual(report["requirements"][0]["id"], "r")
        self.assertEqual(report["candidate_fingerprint"], candidate)
        self.assertNotIn("secretvalue", destination.read_text())
        self.assertEqual(report["requirements"][0]["criteria"][0]["status"], "human-accepted")

    def test_revision_diff_restore_and_confirmed_cancelled_exit(self):
        from dataclasses import replace
        from types import SimpleNamespace
        run, approval = self.start()
        self.call(["approve", run, "--plan-hash", approval])
        baseline = self.manager._load(self.manager._run(run) / "integration.json")
        worker = self.manager.create_worker(run, SimpleNamespace(id="a"), baseline.baseline)
        checkpoint = self.manager.checkpoint(worker, "safe")
        (worker.root / "output.bin").write_bytes(b"partial")
        code, output = self.call(["restore", run, "--task", "a", "--checkpoint", checkpoint])
        self.assertEqual(code, 0, output)
        self.assertFalse((worker.root / "output.bin").exists())
        destination = self.tmp / "literal patch file.patch"
        self.assertEqual(self.call(["diff", run, "--destination", str(destination)])[0], 0)
        self.assertTrue(destination.is_file())
        revision = self.tmp / "revised config.toml"
        revision.write_text("[budget]\nmax_model_calls=40\n")
        updated = replace(self.config, budget=replace(self.config.budget, max_model_calls=40), revision_hash="revised")
        with patch("codex_flow.controller.load_config", return_value=updated):
            code, output = self.call(["revise", run, "--config", str(revision)])
        self.assertEqual(code, 2, output)
        self.assertEqual(self.store.read_run(run).config.revision_hash, "revised")
        current = self.store.read_run(run)
        cancelled = self.store.transition(run, current.version, {"type": "cancelled"})
        async def advance(*args, **kwargs): return cancelled
        with patch("codex_flow.controller.advance_run", side_effect=advance):
            self.assertEqual(self.call(["resume", run], runtime=object())[0], 5)

    def test_waiver_uses_current_reviewed_worker_candidate(self):
        from types import SimpleNamespace
        run, approval = self.start()
        baseline = self.manager._load(self.manager._run(run) / "integration.json")
        worker = self.manager.create_worker(run, SimpleNamespace(id="a"), baseline.baseline)
        (worker.root / "file.txt").write_bytes(b"review this candidate")
        candidate = self.manager.fingerprint(worker)
        current = self.store.read_run(run)
        self.store.transition(run, current.version, {"type": "review_recorded", "task_id": "a",
            "candidate_fingerprint": candidate, "findings": [{"id": "worker-finding"}]})
        code, output = self.call(["waive", run, "--finding", "worker-finding", "--candidate", candidate,
                                  "--reason-file", str(self.request)])
        self.assertEqual(code, 0, output)

    def test_report_scrubs_authorization_headers_and_query_credentials(self):
        from codex_flow.report import redact
        original = {"summary": "Authorization: Bearer headersecret https://user:pass@example.test/?token=querysecret",
                    "environment": {"OPENAI_API_KEY": "envsecret"},
                    "argv": ["cmd", "--api-key", "flagsecret", "--secret=inlinesecret"]}
        rendered = json.dumps(redact(original))
        for secret in ("headersecret", "user:pass", "querysecret", "envsecret", "flagsecret", "inlinesecret"):
            self.assertNotIn(secret, rendered)

    def test_default_runtime_factory_is_wired_without_live_inference(self):
        from types import SimpleNamespace
        async def plan(run_id, request, config, baseline): return self.plan
        runtime = SimpleNamespace(plan=plan)
        with patch("codex_flow.cli.load_config", return_value=self.config), patch("codex_flow.runtime.create_runtime", return_value=runtime) as factory:
            code, output = self.call(["start", "--repo", str(self.repo), "--request-file", str(self.request)])
        self.assertEqual(code, 2, output)
        self.assertIs(factory.call_args.kwargs["workspace_manager"], self.manager)

    def test_resume_manual_attention_invokes_candidate_continuation_only(self):
        run, approval = self.start()
        self.call(["approve", run, "--plan-hash", approval])
        current = self.store.read_run(run)
        current = self.store.transition(run, current.version, {"type": "running"})
        self.store.transition(run, current.version, {"type": "needs_attention", "reason": "criteria-not-verified", "task_id": "a"})
        calls = []
        class Runtime:
            async def resume_manual(inner, run_id, task_id):
                calls.append((run_id, task_id))
                # Stale or missing acceptance must remain blocked.
            async def advance(inner, run_id):
                raise AssertionError("must not dispatch without current acceptance")
        code, output = self.call(["resume", run], runtime=Runtime())
        self.assertEqual(code, 3, output)
        self.assertEqual(calls, [(run, "a")])
        self.assertEqual(self.store.read_run(run).events[-1]["type"], "needs_attention")

    def test_resume_blocks_unresolved_owned_worker_and_reconciles_intent(self):
        from codex_flow.contracts import ProcessIdentity
        from uuid import uuid4
        run, approval = self.start()
        self.call(["approve", run, "--plan-hash", approval])
        current = self.store.read_run(run)
        current = self.store.transition(run, current.version, {"type": "running"})
        attempt = str(uuid4())
        worker = {"attempt_id": attempt, "identity": ProcessIdentity(12345, 67890)}
        class Runtime:
            async def advance(inner, run_id):
                raise AssertionError("unresolved writer must block dispatch")
        with patch.object(self.store, "list_workers", return_value=(worker,)):
            code, output = self.call(["resume", run], runtime=Runtime())
        self.assertEqual(code, 3, output)
        self.assertEqual(self.store.read_run(run).events[-1]["reason"], "owned-worker-unresolved")

        run2, approval2 = self.start()
        self.call(["approve", run2, "--plan-hash", approval2])
        current = self.store.read_run(run2)
        current = self.store.transition(run2, current.version, {"type": "running"})
        self.store.transition(run2, current.version, {"type": "integration_intent", "intent_id": "intent"})
        calls = []
        class Reconciler:
            async def reconcile_pending(inner, run_id):
                calls.append(run_id)
                current = self.store.read_run(run_id)
                self.store.transition(run_id, current.version, {"type": "task_integrated", "intent_id": "intent", "task_id": "a"})
            async def advance(inner, run_id): calls.append("advance")
        self.call(["resume", run2], runtime=Reconciler())
        self.assertEqual(calls, [run2, "advance"])

    def test_default_start_uses_external_checkout_sibling_of_custom_state(self):
        async def planner(request, config): return self.plan
        output = io.StringIO()
        with patch("codex_flow.cli.load_config", return_value=self.config), contextlib.redirect_stdout(output):
            code = main(["start", "--repo", str(self.repo), "--request-file", str(self.request)],
                        store=self.store, planner=planner)
        self.assertEqual(code, 2, output.getvalue())
        run = json.loads(output.getvalue())["run_id"]
        layout = json.loads((self.store.path.parent / "runs" / run / "checkout-layout.json").read_text())
        self.assertEqual(Path(layout["checkout_root"]), self.store.path.parent.parent / "worktrees")

    def test_doctor_is_read_only_without_live_and_config_command_retained(self):
        from codex_flow.contracts import CapabilityReport
        with patch("codex_flow.cli.load_config", return_value=self.config), patch("codex_flow.cli.probe_environment") as probe:
            probe.return_value = {"discovery": "available", "tested": False}
            code, output = self.call(["doctor", "--repo", str(self.repo)])
            self.assertEqual(code, 0, output)
            self.assertEqual(probe.call_args.kwargs["live"], False)
            self.assertEqual(self.call(["config", "--repo", str(self.repo)])[0], 0)

    def test_status_human_text_vs_json_and_doctor_report_text(self):
        from codex_flow.contracts import CapabilityReport
        run, approval = self.start()

        code, text_output = self.call(["status", run])
        self.assertEqual(code, 0, text_output)
        self.assertFalse(text_output.lstrip().startswith("{"))
        self.assertIn("Run", text_output)
        self.assertIn(run, text_output)
        self.assertIn("State:", text_output)
        self.assertIn("Model calls:", text_output)

        code, json_output = self.call(["status", run, "--json"])
        self.assertEqual(code, 0, json_output)
        parsed_status = json.loads(json_output)
        self.assertEqual(parsed_status["run_id"], run)

        report_obj = CapabilityReport(
            cli_version="0.172.0",
            provider="openai",
            auth_mode="chatgpt",
            disabled_features=("hooks", "apps"),
            disabled_mcp_servers=("github",),
        )
        with patch("codex_flow.cli.load_config", return_value=self.config), patch("codex_flow.cli.probe_environment", return_value=report_obj):
            code, doc_text = self.call(["doctor", "--repo", str(self.repo), "--text"])
            self.assertEqual(code, 0, doc_text)
            self.assertFalse(doc_text.lstrip().startswith("{"))
            self.assertIn("CLI:", doc_text)
            self.assertIn("0.172.0", doc_text)
            self.assertIn("Disabled features:", doc_text)
            self.assertIn("hooks", doc_text)
            self.assertIn("Disabled MCP:", doc_text)
            self.assertIn("github", doc_text)

            code, doc_json = self.call(["doctor", "--repo", str(self.repo)])
            self.assertEqual(code, 0, doc_json)
            parsed_doc = json.loads(doc_json)
            self.assertEqual(parsed_doc["cli_version"], "0.172.0")

        dest = self.tmp / "human-report.json"
        code, report_text = self.call(["report", run, "--destination", str(dest), "--text"])
        self.assertEqual(code, 0, report_text)
        self.assertTrue(dest.is_file())
        written = json.loads(dest.read_text(encoding="utf-8"))
        self.assertEqual(written["run_id"], run)
        self.assertFalse(report_text.lstrip().startswith("{"))
        self.assertIn("State:", report_text)
        self.assertIn("unverified", report_text.lower())
        self.assertIn("Usage:", report_text)


if __name__ == "__main__": unittest.main()
