import asyncio
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import _support
from support.repos import git, repository
from codex_flow.contracts import RunConfig, Budget, ExecutionPolicy
from codex_flow.store import Store
from codex_flow.workspace import WorkspaceManager
from codex_flow.integration import integrate_result, reconcile_integration


class IntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = repository(self.tmp / "source")
        self.store = Store(self.tmp / "private" / "store.db")
        config = RunConfig(self.repo, Budget(), ExecutionPolicy(), {}, {}, "fixture")
        self.run = self.store.create_run(config, "test").run_id
        self.manager = WorkspaceManager(self.tmp / "runtime")
        self.baseline = self.manager.capture_baseline(self.repo, self.run)
        self.source_index = (self.repo / ".git/index").read_bytes()
        self.source_branch = git(self.repo, "symbolic-ref", "HEAD")

    def result(self, task, filename, content, parent=None):
        worker = self.manager.create_worker(self.run, SimpleNamespace(id=task), parent or self.baseline.baseline)
        (worker.root / filename).write_bytes(content)
        return self.manager.checkpoint(worker, "accepted worker result")

    async def integrate(self, task, result, **kwargs):
        return await integrate_result(self.run, task, result, store=self.store, workspace_manager=self.manager,
                                      combined_check=kwargs.pop("combined_check", lambda workspace: True), **kwargs)

    def assert_source_unchanged(self):
        self.assertEqual(self.source_index, (self.repo / ".git/index").read_bytes())
        self.assertEqual(self.source_branch, git(self.repo, "symbolic-ref", "HEAD"))
        self.assertEqual((self.repo / "file.txt").read_bytes(), b"original\n")

    async def test_disjoint_stale_results_check_actual_combined_tree_and_replay(self):
        one = self.result("one", "one.bin", b"\x00\xff")
        two = self.result("two", "two.txt", b"second\n")
        entered = asyncio.Event()
        release = asyncio.Event()
        async def first_check(workspace):
            entered.set()
            await release.wait()
            return True
        first_job = asyncio.create_task(self.integrate("one", one, combined_check=first_check))
        await entered.wait()
        seen = []
        def combined(workspace):
            seen.append((workspace.root / "one.bin").read_bytes())
            return (workspace.root / "two.txt").read_bytes() == b"second\n"
        second_job = asyncio.create_task(self.integrate("two", two, combined_check=combined))
        await asyncio.sleep(.05)
        self.assertEqual(seen, [])
        release.set()
        first, second = await asyncio.gather(first_job, second_job)
        self.assertEqual(first.status, "integrated")
        self.assertEqual(second.status, "integrated")
        self.assertEqual(second.expected_parent, first.integration_commit)
        self.assertEqual(seen, [b"\x00\xff"])
        patch_path = self.tmp / "final.patch"
        self.manager.export_patch(self.baseline, patch_path)
        replay = self.manager.create_worker(self.run, SimpleNamespace(id="replay"), self.baseline.baseline)
        git(replay.root, "apply", "--binary", str(patch_path))
        self.assertEqual(self.manager.fingerprint(replay), second.candidate_fingerprint)
        self.assert_source_unchanged()

    async def test_semantic_conflict_never_credited_and_text_conflict_retained(self):
        one = self.result("one", "one.txt", b"enabled")
        two = self.result("two", "two.txt", b"enabled")
        first = await self.integrate("one", one)
        second = await self.integrate("two", two, combined_check=lambda workspace: not (
            (workspace.root / "one.txt").exists() and (workspace.root / "two.txt").exists()))
        self.assertEqual(second.status, "needs_attention")
        self.assertEqual(git(self.baseline.root, "rev-parse", "HEAD").decode().strip(), first.integration_commit)
        accepted = [e for e in self.store.read_run(self.run).events if e["type"] == "task_integrated"]
        self.assertEqual([e["task_id"] for e in accepted], ["one"])
        left = self.result("left", "file.txt", b"left\n")
        right = self.result("right", "file.txt", b"right\n")
        self.assertEqual((await self.integrate("left", left)).status, "integrated")
        conflict = await self.integrate("right", right)
        self.assertEqual(conflict.status, "needs_attention")
        self.assertEqual(conflict.reason, "text-conflict")
        self.assertEqual(git(self.repo, "cat-file", "-t", right).strip(), b"commit")
        self.assert_source_unchanged()

    async def test_crashes_reconcile_once_at_all_persistence_boundaries(self):
        for number, stage in enumerate(("intent", "prepared", "git", "committed")):
            task = "task" + str(number)
            commit = self.result(task, task + ".txt", stage.encode())
            def crash(actual):
                if actual == stage:
                    raise RuntimeError("simulated crash")
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                await self.integrate(task, commit, crash_hook=crash)
            intents = [e for e in self.store.read_run(self.run).events if e["type"] == "integration_intent" and e["task_id"] == task]
            recovered = await reconcile_integration(self.run, intents[0]["intent_id"], store=self.store,
                workspace_manager=self.manager, combined_check=lambda workspace: True)
            self.assertEqual(recovered.status, "integrated")
            duplicate = await self.integrate(task, commit)
            self.assertEqual(recovered, duplicate)
            accepted = [e for e in self.store.read_run(self.run).events if e["type"] == "task_integrated" and e["task_id"] == task]
            self.assertEqual(len(accepted), 1)
        self.assert_source_unchanged()

    async def test_missing_checks_and_foreign_result_never_integrate(self):
        commit = self.result("one", "one.txt", b"one")
        result = await integrate_result(self.run, "one", commit, store=self.store, workspace_manager=self.manager)
        self.assertEqual(result.status, "needs_attention")
        with self.assertRaises(ValueError):
            await self.integrate("other", commit)

    async def test_changed_candidate_and_changed_integration_are_not_overwritten(self):
        commit = self.result("mutating", "mutating.txt", b"one")
        def mutate(workspace):
            (workspace.root / "injected.txt").write_bytes(b"changed during check")
            return True
        rejected = await self.integrate("mutating", commit, combined_check=mutate)
        self.assertEqual(rejected.reason, "combined-check-mutated-candidate")
        second = self.result("second", "second.txt", b"two")
        (self.baseline.root / "manual.txt").write_bytes(b"retain manual data")
        rejected = await self.integrate("second", second)
        self.assertEqual(rejected.reason, "integration-worktree-changed")
        self.assertEqual((self.baseline.root / "manual.txt").read_bytes(), b"retain manual data")
        self.assert_source_unchanged()

    async def test_plan_dependency_and_scope_provenance_are_required(self):
        parent_commit = self.result("parent", "parent.txt", b"parent")
        child_commit = self.result("child", "child.txt", b"stale child")
        parent_task = SimpleNamespace(id="parent", dependencies=(), write_scopes=(Path("parent.txt"),))
        child_task = SimpleNamespace(id="child", dependencies=("parent",), write_scopes=(Path("child.txt"),))
        plan = SimpleNamespace(tasks=(parent_task, child_task))
        await self.integrate("parent", parent_commit, plan=plan)
        with self.assertRaisesRegex(ValueError, "dependency head"):
            await self.integrate("child", child_commit, plan=plan)
        with self.assertRaisesRegex(ValueError, "scopes"):
            await self.integrate("child", child_commit,
                plan=SimpleNamespace(tasks=(SimpleNamespace(id="child", dependencies=(), write_scopes=(Path("elsewhere"),)),)))

    async def test_changed_prerequisite_invalidates_unfinished_transitive_dependents(self):
        commit = self.result("parent", "parent.txt", b"parent")
        plan = SimpleNamespace(tasks=(SimpleNamespace(id="parent", dependencies=(), write_scopes=(Path("parent.txt"),)),
                                     SimpleNamespace(id="child", dependencies=("parent",)),
                                     SimpleNamespace(id="grandchild", dependencies=("child",))))
        result = await self.integrate("parent", commit, plan=plan)
        self.assertEqual(result.status, "integrated")
        events = self.store.read_run(self.run).events
        invalid = [e["task_id"] for e in events if e["type"] == "dependent_invalidated"]
        self.assertEqual(invalid, ["child", "grandchild"])


if __name__ == "__main__":
    unittest.main()
