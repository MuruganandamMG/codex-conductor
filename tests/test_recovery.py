import asyncio
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import _support
from support.repos import repository
from codex_flow.contracts import (AttemptResult, AttemptSpec, Budget, ContextBundle, Criterion, ExecutionPolicy,
                                  Launcher, ModelSelection, Plan, ProcessIdentity, Requirement, RunConfig, TaskSpec)
from codex_flow.controller import (ApprovalRequired, advance_run, apply_control_requests, approve_run,
                                   execute_attempt, revise_run, start_run, submit_control)
from codex_flow.privacy import ensure_private_root
from codex_flow.recovery import reconcile_run, run_state
from codex_flow.store import Store


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = repository(self.parent / "repo")
        self.private = self.parent / "private"
        ensure_private_root(self.private)
        self.store = Store(self.private / "store.db")
        self.config = RunConfig(self.repo, Budget(), ExecutionPolicy(), {}, {}, "test-config")
        self.plan = Plan(1, (Requirement("r", "r"),), (),
                         (TaskSpec("a", "a", write_scopes=(Path("file.txt"),), criterion_ids=("c",)),),
                         (Criterion("c", "r", "done", True),), ())

    def _start(self):
        return asyncio.run(start_run(self.repo, "change file", self.config, store=self.store,
                                     runtime_root=self.private, plan=self.plan))

    def test_matching_approval_and_persisted_admission(self):
        run = self._start()
        self.assertEqual(run_state(run), "awaiting_approval")
        expected = run.events[-1]["approval_hash"]
        with self.assertRaises(ApprovalRequired):
            approve_run(run.run_id, "wrong", store=self.store)
        approved = approve_run(run.run_id, expected, store=self.store)
        self.assertEqual(run_state(approved), "approved")
        advanced = asyncio.run(advance_run(run.run_id, store=self.store, runtime_root=self.private,
                                           dispatch=lambda *args: asyncio.sleep(0)))
        self.assertEqual(advanced.events[-1], {"type": "task_reserved", "task_id": "a"})
        self.assertEqual(advanced.model_calls, 0)

    def test_runtime_plan_events_preserve_version_before_plan_ready(self):
        class Runtime:
            async def plan(inner, run_id, request, config, baseline):
                current = self.store.read_run(run_id)
                self.store.transition(run_id, current.version, {"type": "attempt_finished", "task_id": "planning"})
                return self.plan
        run = asyncio.run(start_run(self.repo, "change file", self.config, store=self.store,
                                    runtime_root=self.private, runtime=Runtime()))
        self.assertEqual([item["type"] for item in run.events],
                         ["baseline_captured", "attempt_finished", "plan_ready"])

    def test_planning_failure_returns_durable_run_identity(self):
        class Runtime:
            async def plan(inner, run_id, request, config, baseline):
                raise RuntimeError("synthetic unavailable")
        run = asyncio.run(start_run(self.repo, "change file", self.config, store=self.store,
                                    runtime_root=self.private, runtime=Runtime()))
        self.assertEqual(run_state(run), "needs_attention")
        self.assertEqual(self.store.read_run(run.run_id).run_id, run.run_id)

    def test_pause_cancel_are_durable_and_idempotent(self):
        run = self._start()
        approve_run(run.run_id, run.events[-1]["approval_hash"], store=self.store)
        request = submit_control(run.run_id, "pause", store=self.store)
        self.assertEqual(request, submit_control(run.run_id, "pause", store=self.store, request_id=request))
        paused = asyncio.run(apply_control_requests(run.run_id, store=self.store))
        self.assertEqual(run_state(paused), "paused")
        self.assertEqual(asyncio.run(advance_run(run.run_id, store=self.store, runtime_root=self.private,
                                                 dispatch=lambda *args: asyncio.sleep(0))).version,
                         paused.version)
        resumed = asyncio.run(advance_run(run.run_id, store=self.store, runtime_root=self.private, resume=True,
                                          dispatch=lambda *args: asyncio.sleep(0)))
        self.assertEqual(run_state(resumed), "running")
        submit_control(run.run_id, "cancel", store=self.store)
        pending = asyncio.run(apply_control_requests(run.run_id, store=self.store))
        self.assertEqual(run_state(pending), "cancelling")
        self.assertEqual(run_state(asyncio.run(apply_control_requests(run.run_id, store=self.store,
                                                                      cancel_owned=lambda: asyncio.sleep(0, result=True)))),
                         "cancelled")

    def test_config_revision_renews_approval(self):
        run = self._start()
        old_hash = run.events[-1]["approval_hash"]
        approve_run(run.run_id, old_hash, store=self.store)
        revision = self.repo / "revision.toml"
        revision.write_text("[budget]\nmax_model_calls = 90\n", encoding="utf-8")
        revised = revise_run(run.run_id, revision, store=self.store)
        self.assertEqual(run_state(revised), "awaiting_approval")
        self.assertNotEqual(revised.events[-1]["approval_hash"], old_hash)
        with self.assertRaises(ApprovalRequired):
            approve_run(run.run_id, old_hash, store=self.store)
        self.assertEqual(revised.model_calls, 0)

    def test_changed_instruction_manifest_invalidates_approval(self):
        run = self._start()
        (self.repo / "AGENTS.md").write_text("Changed local guidance", encoding="utf-8")
        with self.assertRaisesRegex(ApprovalRequired, "changed"):
            approve_run(run.run_id, run.events[-1]["approval_hash"], store=self.store)

    def test_unresolved_worker_requires_attention(self):
        run = self._start()
        class WorkerStore:
            def __init__(self, actual): self.actual = actual
            def read_run(self, run_id): return self.actual.read_run(run_id)
            def list_workers(self, run_id): return ({"attempt_id": "id", "identity": {"pid": 42, "creation_filetime": 100}},)
            def transition(self, *args): return self.actual.transition(*args)
        recovered = reconcile_run(run.run_id, store=WorkerStore(self.store), process_stopped=lambda pid, created: False)
        self.assertEqual(run_state(recovered), "needs_attention")

    def test_named_owned_job_requires_exact_stopped_process(self):
        import os
        import sys
        if os.name != "nt": self.skipTest("Windows job ownership")
        from dataclasses import replace
        from codex_flow.recovery import owned_job_stopped
        from codex_flow.windows_job import OwnedProcess
        child = OwnedProcess([sys.executable, "-c", "import time; time.sleep(60)"], self.repo, dict(os.environ))
        try:
            identity = child.identity
            self.assertIsNotNone(identity.creation_filetime)
            self.assertFalse(owned_job_stopped(identity))
            self.assertFalse(owned_job_stopped(replace(identity, job_name=None)))
            child.stop_tree()
        finally:
            child.close()
        import time
        deadline = time.monotonic() + 5
        while not owned_job_stopped(identity) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(owned_job_stopped(identity))

    def test_hard_killed_controller_releases_named_job(self):
        import json, os, subprocess, sys, time
        if os.name != "nt": self.skipTest("Windows job ownership")
        from codex_flow.recovery import owned_job_stopped
        record = self.parent / "identity.json"
        script = ("import json,os,sys,time; from dataclasses import asdict; "
                  "from codex_flow.windows_job import OwnedProcess; "
                  "p=OwnedProcess([sys.executable,'-c','import time;time.sleep(60)'],os.getcwd(),dict(os.environ)); "
                  "open(sys.argv[1],'w').write(json.dumps(asdict(p.identity))); time.sleep(60)")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        controller = subprocess.Popen([sys.executable, "-c", script, str(record)], env=env)
        try:
            deadline = time.monotonic() + 10
            while not record.exists() and time.monotonic() < deadline: time.sleep(0.05)
            identity = ProcessIdentity(**json.loads(record.read_text()))
            self.assertFalse(owned_job_stopped(identity))
            controller.kill()
            controller.wait(timeout=5)
            deadline = time.monotonic() + 5
            while not owned_job_stopped(identity) and time.monotonic() < deadline: time.sleep(0.05)
            self.assertTrue(owned_job_stopped(identity))
        finally:
            if controller.poll() is None: controller.kill(); controller.wait()

    def test_failed_is_terminal(self):
        run = self._start()
        failed = self.store.transition(run.run_id, run.version, {"type": "failed", "reason": "fixture"})
        self.assertEqual(run_state(failed), "failed")

    def test_attempt_is_charged_before_runner(self):
        run = self._start()
        approve_run(run.run_id, run.events[-1]["approval_hash"], store=self.store)
        observed = []
        async def factory(run_id, task_id, config):
            selection = ModelSelection("implementation", "normal", None, "fixture", None, "openai", "chatgpt", config.revision_hash)
            spec = AttemptSpec(str(uuid4()), selection, Launcher(self.private / "codex.exe", "hash", "fixture"),
                               self.repo, self.private, 30)
            return spec, ContextBundle("fixture", config, {})
        async def runner(spec, context):
            current = self.store.read_run(run.run_id)
            observed.append((current.model_calls, current.events[-1]["type"]))
            return AttemptResult(spec.attempt_id, 0, "completed")
        advanced = asyncio.run(advance_run(run.run_id, store=self.store, runtime_root=self.private,
                                           attempt_factory=factory, runner=runner))
        self.assertEqual(observed, [(1, "attempt_reserved")])
        self.assertEqual(advanced.model_calls, 1)
        self.assertEqual(advanced.events[-1]["type"], "attempt_finished")

    def test_spawn_identity_is_durable_before_runner_input_and_cleared_after_stop(self):
        run = self._start()
        approve_run(run.run_id, run.events[-1]["approval_hash"], store=self.store)
        running = self.store.read_run(run.run_id)
        self.store.transition(run.run_id, running.version, {"type": "running"})
        current = self.store.read_run(run.run_id)
        selection = ModelSelection("implementation", "normal", None, "fixture", None, "openai", "chatgpt", current.config.revision_hash)
        spec = AttemptSpec(str(uuid4()), selection, Launcher(self.private / "codex.exe", "hash", "fixture"),
                           self.repo, self.private, 30)
        context = ContextBundle("fixture", current.config, {})
        identity = ProcessIdentity(1234, 5678)
        async def runner(spec, context):
            context.on_spawn(identity)
            self.assertEqual(self.store.list_workers(run.run_id)[0]["identity"], identity)
            return AttemptResult(spec.attempt_id, 0, "completed", identity=identity)
        asyncio.run(execute_attempt(run.run_id, "a", spec, context, store=self.store,
                                    runtime_root=self.private, runner=runner))
        self.assertEqual(self.store.list_workers(run.run_id), ())
        self.assertEqual(self.store.read_run(run.run_id).model_calls, 1)

    def test_active_cancel_reaches_runner_and_confirms_after_exit(self):
        run = self._start()
        approve_run(run.run_id, run.events[-1]["approval_hash"], store=self.store)
        current = self.store.read_run(run.run_id)
        self.store.transition(run.run_id, current.version, {"type": "running"})
        current = self.store.read_run(run.run_id)
        selection = ModelSelection("implementation", "normal", None, "fixture", None, "openai", "chatgpt", current.config.revision_hash)
        spec = AttemptSpec(str(uuid4()), selection, Launcher(self.private / "codex.exe", "hash", "fixture"),
                           self.repo, self.private, 30)
        async def scenario():
            async def runner(spec, context):
                await context.cancel_event.wait()
                return AttemptResult(spec.attempt_id, None, "cancelled", "cancelled")
            pending = asyncio.create_task(execute_attempt(run.run_id, "a", spec,
                ContextBundle("fixture", current.config, {}), store=self.store,
                runtime_root=self.private, runner=runner))
            await asyncio.sleep(0.2)
            submit_control(run.run_id, "cancel", store=self.store)
            await asyncio.wait_for(pending, 4)
        asyncio.run(scenario())
        self.assertEqual(run_state(self.store.read_run(run.run_id)), "cancelled")
