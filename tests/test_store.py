import sqlite3
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

import _support
from codex_flow.contracts import AttemptSpec, Budget, ExecutionPolicy, Launcher, ModelSelection, RunConfig
from codex_flow.store import BudgetExceeded, Store, VersionConflict


def config(root, **budget):
    return RunConfig(root, Budget(**budget), ExecutionPolicy(), {}, {}, "fixture-config")


def attempt(root, role="implementation"):
    return AttemptSpec(str(uuid4()), ModelSelection(role, "normal", None, "fixture", None, "openai", "chatgpt",
                                                  "fixture-config"), Launcher(root / "codex.exe", "hash", "fixture"),
                       root, root / "logs", 60)


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private"
        self.store = Store(self.root / "store.db")

    def test_reservation_idempotency_and_persistent_limits(self):
        run = self.store.create_run(config(self.root, max_model_calls=2, max_repairs_per_task=1), "request")
        first = attempt(self.root, "repair")
        self.assertEqual(self.store.reserve_attempt(run.run_id, "task-a", first), first.attempt_id)
        reopened = Store(self.store.path)
        self.assertEqual(reopened.reserve_attempt(run.run_id, "task-a", first), first.attempt_id)
        with self.assertRaises(ValueError):
            reopened.reserve_attempt(run.run_id, "task-b", first)
        with self.assertRaises(BudgetExceeded):
            reopened.reserve_attempt(run.run_id, "task-a", attempt(self.root, "repair"))
        reopened.reserve_attempt(run.run_id, "task-b", attempt(self.root, "repair"))
        with self.assertRaises(BudgetExceeded):
            reopened.reserve_attempt(run.run_id, "task-b", attempt(self.root))
        self.assertEqual(reopened.read_run(run.run_id).model_calls, 2)
        reopened.check_integrity()

    def test_version_race_and_immutable_config(self):
        run = self.store.create_run(config(self.root), "request")
        moved = self.store.transition(run.run_id, run.version, {"type": "planning"})
        self.assertEqual(moved.version, run.version + 1)
        with self.assertRaises(VersionConflict):
            self.store.transition(run.run_id, run.version, {"type": "running"})
        with self.assertRaises(ValueError):
            self.store.create_run(config(self.root, max_model_calls=1), "other")
        self.assertEqual(self.store.read_run(run.run_id).config.budget.max_model_calls, 80)

    def test_rollback_after_debit_and_foreign_keys(self):
        run = self.store.create_run(config(self.root), "request")
        with self.store._connection() as conn:
            conn.execute("CREATE TRIGGER reject_attempt BEFORE INSERT ON attempts BEGIN SELECT RAISE(ABORT, 'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.reserve_attempt(run.run_id, "task-a", attempt(self.root, "repair"))
        with self.store._connection() as conn:
            conn.execute("DROP TRIGGER reject_attempt")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO events VALUES ('missing', 1, '{}')")
        current = self.store.read_run(run.run_id)
        self.assertEqual((current.model_calls, current.repair_calls), (0, 0))
        self.store.check_integrity()
