import sqlite3
from contextlib import closing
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


class StoreFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private"
        self.store = Store(self.root / "store.db")


class StoreTest(StoreFixture):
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


class RecoveryTest(StoreFixture):
    def test_backup_restore_and_lease_exclusion(self):
        from codex_flow.locks import LockBusy
        run = self.store.create_run(config(self.root), 'original')
        backup = self.store.backup(self.root / 'snapshot.db')
        self.store.transition(run.run_id, 0, {'type': 'later'})
        with self.store.claim_run(run.run_id):
            with self.assertRaises(LockBusy):
                self.store.restore(backup, timeout=0)
        self.store.restore(backup)
        self.assertEqual(self.store.read_run(run.run_id).version, 0)
        self.store.check_integrity()

    def test_newer_schema_rejected_and_control_idempotent(self):
        from codex_flow.store import SchemaMismatch
        run = self.store.create_run(config(self.root), 'request')
        request = self.store.request_control(run.run_id, 'pause')
        self.assertEqual(self.store.request_control(run.run_id, 'pause', request.request_id), request)
        with self.store.claim_run(run.run_id):
            self.store.request_control(run.run_id, 'cancel')
        self.assertEqual(len(self.store.list_control_requests(run.run_id)), 2)
        with self.store._connection() as conn:
            conn.execute('PRAGMA user_version=900')
        with self.assertRaises(SchemaMismatch): Store(self.store.path)


class ProcessStorageTest(StoreFixture):
    def child(self, mode, *args):
        import subprocess, sys
        child = subprocess.Popen([sys.executable, str(Path(__file__).with_name('storage_fixture.py')), mode, str(self.store.path), *args],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(lambda: child.kill() if child.poll() is None else None)
        return child

    def ready(self, child):
        # Bounded read avoids wedging tests if a fixture fails before its barrier.
        import queue, threading
        output = queue.Queue()
        threading.Thread(target=lambda: output.put(child.stdout.readline()), daemon=True).start()
        line = output.get(timeout=15)
        if line != b'ready\r\n' and line != b'ready\n':
            raise AssertionError(f'Fixture failed: {line!r} {child.stderr.read()!r}')

    def stop(self, child):
        child.kill()
        child.wait(timeout=10)
        child.stdin.close()
        child.stdout.close()
        child.stderr.close()

    def test_crossprocess_gate_and_run_ownership_release_on_death(self):
        from codex_flow.locks import LockBusy, file_lock
        run = self.store.create_run(config(self.root), 'request')
        child = self.child('gate')
        self.ready(child)
        with self.assertRaises(LockBusy):
            with file_lock(self.root / '.database.lock', timeout=0): pass
        self.stop(child)
        self.store.check_integrity()
        child = self.child('claim', run.run_id)
        self.ready(child)
        with self.assertRaises(LockBusy):
            with self.store.claim_run(run.run_id): pass
        self.store.request_control(run.run_id, 'cancel')
        self.stop(child)
        with self.store.claim_run(run.run_id): pass

    def test_migration_backup_contains_uncheckpointed_wal(self):
        import shutil
        from codex_flow.store import APPLICATION_ID
        run = self.store.create_run(config(self.root), 'baseline')
        child = self.child('wal', run.run_id)
        self.ready(child)
        self.assertGreater(Path(str(self.store.path) + '-wal').stat().st_size, 0)
        # Copying only the DB while the owned fixture pins the WAL intentionally omits its commit.
        raw = self.root / 'raw.db'
        shutil.copyfile(self.store.path, raw)
        with closing(sqlite3.connect(raw)) as conn:
            self.assertEqual(conn.execute('SELECT request_ref FROM runs').fetchone()[0], 'baseline')
        self.stop(child)
        backup = self.root / 'migration-backup.db'
        migrated = Store.migrate(self.store.path, 0, (), backup_path=backup)
        self.assertEqual(migrated.read_run(run.run_id).request_ref, 'wal sentinel')
        with closing(sqlite3.connect(backup)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 0)
            self.assertEqual(conn.execute('SELECT request_ref FROM runs').fetchone()[0], 'wal sentinel')
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        migrated.check_integrity()

    def test_persisted_reservation_survives_controller_kill(self):
        run = self.store.create_run(config(self.root), 'request')
        child = self.child('reserve', run.run_id)
        attempt_id = child.stdout.readline().decode().strip()
        self.ready(child)
        self.stop(child)
        self.assertEqual(self.store.read_run(run.run_id).repair_calls, 1)
        with self.store._connection() as conn:
            self.assertEqual(conn.execute('SELECT attempt_id FROM attempts').fetchone()[0], attempt_id)
        self.store.check_integrity()

    def test_artifact_kill_brackets_publication(self):
        from codex_flow.artifacts import reconcile_artifacts
        for mode in ('artifact-before', 'artifact-after'):
            root = self.root / mode
            child = self.child(mode, str(root))
            self.ready(child)
            self.stop(child)
            orphans = reconcile_artifacts(root, [])
            self.assertEqual(len(orphans), 1)
            self.assertEqual(orphans[0] == 'interrupted', mode == 'artifact-after')
            self.store.check_integrity()

    def test_crossprocess_last_budget_unit_and_version_race(self):
        for mode, rejected in (('race-reserve', 'BudgetExceeded'), ('race-transition', 'VersionConflict')):
            # A unique immutable config revision for each run's different budget.
            run = self.store.create_run(config(self.root, max_model_calls=1), mode)
            children = [self.child(mode, run.run_id) for _ in range(2)]
            for child in children: self.ready(child)
            for child in children:
                child.stdin.write(b'x')
                child.stdin.flush()
            outcomes = [child.stdout.readline().decode().strip() for child in children]
            self.assertCountEqual(outcomes, ['success', rejected])
            for child in children:
                child.wait(timeout=10)
                child.stdin.close()
                child.stdout.close()
                child.stderr.close()
            self.store.check_integrity()

    def test_migration_is_excluded_by_active_controller_and_workers(self):
        from codex_flow.locks import LockBusy
        from codex_flow.contracts import ProcessIdentity
        run = self.store.create_run(config(self.root), 'request')
        child = self.child('claim', run.run_id)
        self.ready(child)
        with self.assertRaises(LockBusy):
            Store.migrate(self.store.path, 0, (), backup_path=self.root / 'excluded.db')
        self.stop(child)
        spec = attempt(self.root)
        self.store.reserve_attempt(run.run_id, 'task-a', spec)
        self.store.set_worker(run.run_id, spec.attempt_id, ProcessIdentity(123, 456))
        with self.store._connection() as conn: conn.execute('PRAGMA user_version=0')
        with self.assertRaisesRegex(RuntimeError, 'Workers'):
            Store.migrate(self.store.path, 0, (), backup_path=self.root / 'excluded.db')
        self.assertFalse((self.root / 'excluded.db').exists())

    def test_kill_before_reservation_commit_rolls_back_and_recorded_artifact_survives(self):
        run = self.store.create_run(config(self.root), 'request')
        child = self.child('debit-uncommitted', run.run_id)
        self.ready(child)
        self.stop(child)
        current = self.store.read_run(run.run_id)
        self.assertEqual((current.model_calls, current.repair_calls), (0, 0))
        self.store.check_integrity()
        child = self.child('artifact-recorded', run.run_id)
        self.ready(child)
        self.stop(child)
        self.assertEqual(self.store.reconcile_artifacts(run.run_id), ())
        self.assertEqual(self.store.read_run(run.run_id).events, ())
        self.store.check_integrity()

    def test_failed_migration_rolls_back_schema_and_preserves_backup(self):
        run = self.store.create_run(config(self.root), 'request')
        with self.store._connection() as conn: conn.execute('PRAGMA user_version=0')
        backup = self.root / 'failed-upgrade.db'
        with self.assertRaises(sqlite3.OperationalError):
            Store.migrate(self.store.path, 0, ('CREATE TABLE partial_upgrade(value)', 'INVALID SQL'), backup_path=backup)
        self.assertTrue(backup.exists())
        with self.store._connection(bootstrap=True) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 0)
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='partial_upgrade'").fetchone())
            self.assertEqual(conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        recovered = Store.migrate(self.store.path, 0, (), backup_path=self.root / 'retry-upgrade.db')
        self.assertEqual(recovered.read_run(run.run_id).request_ref, 'request')

class RevisionTest(StoreFixture):
    def test_config_revision_preserves_counters_and_prior_snapshot(self):
        from dataclasses import replace
        from codex_flow.contracts import ProcessIdentity
        run = self.store.create_run(config(self.root), 'request')
        spec = attempt(self.root, 'repair')
        self.store.reserve_attempt(run.run_id, 'task-a', spec)
        self.store.set_worker(run.run_id, spec.attempt_id, ProcessIdentity(12, 34))
        self.assertEqual(self.store.list_workers(run.run_id)[0]['identity'], ProcessIdentity(12, 34))
        revised_config = replace(run.config, revision_hash='next-config', budget=Budget(max_model_calls=2))
        revised = self.store.revise_config(run.run_id, revised_config, expected_version=0)
        self.assertEqual((revised.model_calls, revised.repair_calls, revised.version), (1, 1, 1))
        self.assertEqual(revised.events[-1]['previous_revision'], 'fixture-config')
        with self.assertRaises(VersionConflict):
            self.store.revise_config(run.run_id, revised_config, expected_version=0)
        with self.assertRaises(ValueError):
            self.store.revise_config(run.run_id, replace(revised_config, budget=Budget(max_model_calls=3)), expected_version=1)
        with self.store._connection() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM config_revisions').fetchone()[0], 2)
            original = conn.execute('SELECT config FROM config_revisions WHERE revision=\'fixture-config\'').fetchone()[0]
            self.assertIn('"max_model_calls":80', original)
        self.store.clear_worker(run.run_id, spec.attempt_id)
        self.assertEqual(self.store.list_workers(run.run_id), ())
        self.store.check_integrity()
