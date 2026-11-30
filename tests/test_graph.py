from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import _support
from codex_flow.contracts import Criterion, Plan, Requirement, TaskGroup, TaskSpec
from codex_flow.graph import changed_paths_within_scopes, ready_tasks, scopes_overlap, validate_graph


def plan(tasks):
    return Plan(1, (Requirement("r", "required"),), (), tuple(tasks),
                (Criterion("c", "r", "done", True),), ())


def task(id, dependencies=(), scope="src/a.py", priority=0):
    return TaskSpec(id, id, dependencies=dependencies, write_scopes=(Path(scope),), criterion_ids=("c",), priority=priority)


class Run:
    def __init__(self, events=()):
        self.events = events


class GraphTest(unittest.TestCase):
    def test_integrated_dependencies_and_critical_path(self):
        graph = plan((task("a"), task("b", ("a",)), task("c", ("b",)), task("z", priority=100)))
        validate_graph(graph, 200)
        self.assertEqual(ready_tasks(graph, Run()), ["a", "z"])
        self.assertEqual(ready_tasks(graph, Run(({"type": "task_finished", "task_id": "a"},))), ["a", "z"])
        self.assertEqual(ready_tasks(graph, Run(({"type": "task_reserved", "task_id": "a"},
                                                 {"type": "task_finished", "task_id": "a"}))), ["z"])
        self.assertEqual(ready_tasks(graph, Run(({"type": "task_integrated", "task_id": "a"},))), ["b", "z"])
        self.assertEqual(ready_tasks(graph, Run(({"type": "task_integrated", "task_id": "a",
                                                  "invalidated_tasks": ["b"]},))), ["z"])

    def test_reject_invalid_graph(self):
        graph = plan((task("a", ("b",)), task("b", ("a",))))
        with self.assertRaisesRegex(ValueError, "cycle"):
            validate_graph(graph, 200)
        with self.assertRaisesRegex(ValueError, "unknown"):
            validate_graph(plan((task("a", ("missing",)),)), 200)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validate_graph(plan((task("a"), task("a"))), 200)
        with self.assertRaisesRegex(ValueError, "bound"):
            validate_graph(plan((task("a"), task("b"))), 1)

    def test_windows_scope_aliases_and_actual_outputs(self):
        self.assertTrue(scopes_overlap("src", "SRC\\module.py"))
        self.assertTrue(scopes_overlap("src/a.py", "SRC\\A.PY"))
        self.assertFalse(scopes_overlap("src/a.py", "src/b.py"))
        for unsafe in ("../other", "CON", "src/file:stream", "src/*.py", "C:\\tmp\\a"):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                scopes_overlap(unsafe, "src")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.assertTrue(changed_paths_within_scopes(("src/new.py",), ("src",), repo=root))
            self.assertFalse(changed_paths_within_scopes(("other/new.py",), ("src",), repo=root))
