import asyncio
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

import _support
from codex_flow.contracts import Budget, Criterion, ExecutionPolicy, Plan, Requirement, RunConfig, TaskSpec
from codex_flow.scheduler import dispatchable, scheduler_tick
from codex_flow.graph import validate_graph
from codex_flow.privacy import ensure_private_root
from codex_flow.store import Store


class FakeStore:
    def __init__(self, run):
        self.run = run

    def read_run(self, run_id):
        return self.run

    def transition(self, run_id, expected_version, event):
        assert expected_version == self.run.version
        self.run.events += (event,)
        self.run.version += 1
        return self.run


class Run:
    def __init__(self, config):
        self.run_id = "run"
        self.config = config
        self.version = 0
        self.model_calls = 0
        self.events = ()


def fixture(root):
    config = RunConfig(root, Budget(), ExecutionPolicy(), {}, {}, "fixture")
    tasks = (TaskSpec("a", "a", write_scopes=(Path("src/a.py"),), criterion_ids=("c",)),
             TaskSpec("b", "b", write_scopes=(Path("src/b.py"),), criterion_ids=("c",)),
             TaskSpec("c", "c", dependencies=("a",), write_scopes=(Path("src/c.py"),), criterion_ids=("c",)))
    return config, Plan(1, (Requirement("r", "r"),), (), tasks, (Criterion("c", "r", "done", True),), ())


class SchedulerTest(unittest.TestCase):
    def test_persist_before_dispatch_and_integrated_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            config, plan = fixture(Path(directory))
            run = Run(config)
            store = FakeStore(run)
            observed = []
            async def dispatch(run_id, task_id):
                observed.append((task_id, store.read_run(run_id).events[-1]["type"]))
            asyncio.run(scheduler_tick("run", store=store, plan=plan, dispatch=dispatch))
            self.assertEqual(observed, [("a", "task_reserved")])
            self.assertEqual(dispatchable(run, config, plan=plan), [])
            run.events += ({"type": "task_integrated", "task_id": "a"},)
            self.assertEqual(dispatchable(run, config, plan=plan), ["b"])

    def test_conflicting_scopes_serialize(self):
        with tempfile.TemporaryDirectory() as directory:
            config, plan = fixture(Path(directory))
            config = RunConfig(config.repo, config.budget, config.policy, {}, {}, "fixture")
            run = Run(config)
            run.events = ({"type": "task_reserved", "task_id": "a"},)
            tasks = list(plan.tasks)
            tasks[1] = TaskSpec("b", "b", write_scopes=(Path("SRC"),), criterion_ids=("c",))
            plan = Plan(1, plan.requirements, (), tuple(tasks), plan.criteria, ())
            self.assertEqual(dispatchable(run, config, plan=plan), [])

    def test_parallel_verified_disjoint_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            config, plan = fixture(Path(directory))
            run = Run(config)
            self.assertEqual(dispatchable(run, config, plan=plan, parallel_verified=True), ["a", "b"])
            tasks = list(plan.tasks)
            tasks[1] = TaskSpec("b", "b", write_scopes=(Path("SRC"),), criterion_ids=("c",))
            overlapping = Plan(1, plan.requirements, (), tuple(tasks), plan.criteria, ())
            self.assertEqual(dispatchable(run, config, plan=overlapping, parallel_verified=True), ["a"])

    def test_verified_parallel_dispatches_two_reserved_leaves_together(self):
        with tempfile.TemporaryDirectory() as directory:
            config, plan = fixture(Path(directory))
            store = FakeStore(Run(config))
            async def scenario():
                both_started = asyncio.Event()
                started = []
                async def dispatch(run_id, task_id):
                    started.append(task_id)
                    self.assertEqual(len(store.read_run(run_id).events), 2)
                    if len(started) == 2:
                        both_started.set()
                    await both_started.wait()
                return await asyncio.wait_for(scheduler_tick("run", store=store, plan=plan,
                                                            dispatch=dispatch, parallel_verified=True), 2)
            result = asyncio.run(scenario())
            self.assertEqual(set(started := [event["task_id"] for event in result.events]), {"a", "b"})

    def test_thousand_node_no_model_restart(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private"
        ensure_private_root(root)
        config = RunConfig(root, Budget(max_executable_tasks=1000, max_graph_nodes=1000, max_model_calls=1000),
                           ExecutionPolicy(), {}, {}, "scale-fixture")
        tasks = tuple(TaskSpec(f"t{i:04}", "task", dependencies=(f"t{i-1:04}",) if i else (),
                               write_scopes=(Path(f"src/f{i:04}.py"),), criterion_ids=("c",)) for i in range(1000))
        plan = Plan(1, (Requirement("r", "r"),), (), tasks, (Criterion("c", "r", "done", True),), ())
        validate_graph(plan, 1000)
        store = Store(root / "store.db")
        run = store.create_run(config, "synthetic")
        start = time.monotonic()
        for i in range(1000):
            if i == 500:
                store = Store(root / "store.db")
            run = asyncio.run(scheduler_tick(run.run_id, store=store, plan=plan))
            expected = f"t{i:04}"
            self.assertEqual(run.events[-1], {"type": "task_reserved", "task_id": expected})
            run = store.transition(run.run_id, run.version, {"type": "task_integrated", "task_id": expected})
        self.assertEqual(len([e for e in run.events if e["type"] == "task_integrated"]), 1000)
        self.assertEqual(run.model_calls, 0)
        print(f"1000-node synthetic scheduling: {time.monotonic() - start:.3f}s")
