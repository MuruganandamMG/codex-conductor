"""Durable run accounting. Every connection lifetime holds the operation gate."""
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from .contracts import (RunRecord, ControlRequest, RunConfig, Budget, ExecutionPolicy,
                        RoleConfig, ModelCandidate, ProcessIdentity, canonical_data)
from .privacy import private_root, managed_file, validate_name
from .locks import file_lock

SCHEMA_VERSION = 1
APPLICATION_ID = 0x43464C57

class BudgetExceeded(RuntimeError): pass
class VersionConflict(RuntimeError): pass
class SchemaMismatch(RuntimeError): pass


def _json(value):
    return json.dumps(canonical_data(value), ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _now(): return datetime.now(timezone.utc).isoformat()

def _uuid(value):
    if str(UUID(value)) != value:
        raise ValueError('Expected canonical UUID')
    return value


def _config(data):
    data = json.loads(data)
    return RunConfig(Path(data['repo']), Budget(**data['budget']), ExecutionPolicy(**{**data['policy'], 'allowed_tools': tuple(data['policy']['allowed_tools'])}),
        {key: RoleConfig(**{tier: tuple(ModelCandidate(**item) for item in pool) for tier, pool in role.items()}) for key, role in data['roles'].items()},
        {key: value if value in ('default', 'cli') else Path(value) for key, value in data['origins'].items()}, data['revision_hash'],
        ModelCandidate(**data['conversation']) if data.get('conversation') is not None else None)


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        validate_name(self.path.name)
        existed = os.path.lexists(self.path)
        with private_root(self.path.parent):
            pass
        with file_lock(self.path.parent / '.schema.lock', exclusive=not existed):
            with self._connection(lease=False, bootstrap=True) as conn:
                version = conn.execute('PRAGMA user_version').fetchone()[0]
                app = conn.execute('PRAGMA application_id').fetchone()[0]
                if version == 0 and app == 0 and not conn.execute("SELECT 1 FROM sqlite_master").fetchone():
                    if existed:
                        raise SchemaMismatch('Existing database has no recognized store identity')
                    # Serialized bootstrap is atomic; all subsequent schema changes require exclusive lease.
                    with self._transaction(conn):
                        for statement in _SCHEMA:
                            conn.execute(statement)
                        conn.execute(f'PRAGMA application_id={APPLICATION_ID}')
                        conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                elif version != SCHEMA_VERSION or app != APPLICATION_ID:
                    raise SchemaMismatch(f'Unsupported store identity/schema: {app}/{version}')
                conn.execute('PRAGMA journal_mode=WAL')

    @contextmanager
    def _connection(self, *, lease=True, bootstrap=False):
        with ExitStack() as stack:
            user = stack.enter_context(private_root(self.path.parent))
            if lease:
                stack.enter_context(file_lock(self.path.parent / '.schema.lock', exclusive=False))
            stack.enter_context(file_lock(self.path.parent / '.database.lock'))
            for suffix in ('', '-wal', '-shm', '-journal'):
                target = Path(str(self.path) + suffix)
                if os.path.lexists(target):
                    with managed_file(target, user): pass
            conn = sqlite3.connect(self.path, autocommit=True, timeout=5)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute('PRAGMA foreign_keys=ON')
                conn.execute('PRAGMA synchronous=FULL')
                conn.execute('PRAGMA temp_store=MEMORY')
                if conn.execute('PRAGMA foreign_keys').fetchone()[0] != 1 or conn.execute('PRAGMA synchronous').fetchone()[0] != 2:
                    raise RuntimeError('Required SQLite durability settings are unavailable')
                if not bootstrap:
                    if conn.execute('PRAGMA user_version').fetchone()[0] != SCHEMA_VERSION or conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
                        raise SchemaMismatch('Store schema changed')
                    if conn.execute('PRAGMA journal_mode').fetchone()[0] != 'wal':
                        raise SchemaMismatch('Store requires WAL journal mode')
                yield conn
            finally:
                conn.close()

    @staticmethod
    @contextmanager
    def _transaction(conn):
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise

    def create_run(self, config, request_ref):
        encoded = _json(config)
        run_id, now = str(uuid4()), _now()
        with self._connection() as conn, self._transaction(conn):
            previous = conn.execute('SELECT config FROM config_revisions WHERE revision=?', (config.revision_hash,)).fetchone()
            if previous and previous[0] != encoded:
                raise ValueError('Configuration revision is immutable')
            conn.execute('INSERT OR IGNORE INTO config_revisions VALUES (?,?)', (config.revision_hash, encoded))
            conn.execute('INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)', (run_id, config.revision_hash, request_ref, 0, 0, 0, now, now))
        result = self.read_run(run_id)
        from .telemetry import emit
        emit({'type': 'run', 'run': result})
        return result

    def _read(self, conn, run_id):
        row = conn.execute('SELECT runs.*,config FROM runs JOIN config_revisions USING(revision) WHERE run_id=?', (_uuid(run_id),)).fetchone()
        if row is None: raise KeyError(run_id)
        events = tuple(json.loads(item[0]) for item in conn.execute('SELECT payload FROM events WHERE run_id=? ORDER BY version', (run_id,)))
        return RunRecord(run_id, _config(row['config']), row['request_ref'], row['version'], row['model_calls'], row['repair_calls'], row['created_at'], row['updated_at'], events)

    def read_run(self, run_id):
        with self._connection() as conn:
            return self._read(conn, run_id)

    def list_attempts(self, run_id):
        """Read immutable attempt locations for a live, read-only inspector."""
        with self._connection() as conn:
            self._read(conn, run_id)
            return [dict(task_id=row['task_id'], spec=json.loads(row['spec'])) for row in
                    conn.execute('SELECT task_id,spec FROM attempts WHERE run_id=? ORDER BY rowid', (_uuid(run_id),))]

    def transition(self, run_id, expected_version, event):
        if not isinstance(event, dict) or not isinstance(event.get('type'), str) or not event['type']:
            raise ValueError('Transition requires an event type')
        payload = _json(event)
        with self._connection() as conn, self._transaction(conn):
            if conn.execute('UPDATE runs SET version=version+1,updated_at=? WHERE run_id=? AND version=?', (_now(), _uuid(run_id), expected_version)).rowcount != 1:
                raise VersionConflict(run_id)
            conn.execute('INSERT INTO events VALUES (?,?,?)', (run_id, expected_version+1, payload))
            result = self._read(conn, run_id)
        from .telemetry import emit
        emit({'type': 'run', 'run': result})
        return result

    def reserve_attempt(self, run_id, task_id, spec, *, repair=None):
        validate_name(task_id)
        _uuid(spec.attempt_id)
        repair = spec.selection.role == 'repair' if repair is None else repair
        if type(repair) is not bool: raise ValueError('repair must be boolean')
        payload = _json(spec)
        with self._connection() as conn, self._transaction(conn):
            old = conn.execute('SELECT run_id,task_id,spec,repair FROM attempts WHERE attempt_id=?', (spec.attempt_id,)).fetchone()
            if old:
                if tuple(old) != (run_id, task_id, payload, int(repair)):
                    raise ValueError('Attempt reservation is immutable')
                return spec.attempt_id
            run = self._read(conn, run_id)
            budget = run.config.budget
            task_repairs = conn.execute('SELECT COUNT(*) FROM attempts WHERE run_id=? AND task_id=? AND repair=1', (run_id, task_id)).fetchone()[0]
            if run.model_calls >= budget.max_model_calls or (repair and (run.repair_calls >= budget.max_repairs_per_run or task_repairs >= budget.max_repairs_per_task)):
                raise BudgetExceeded(run_id)
            conn.execute('UPDATE runs SET model_calls=model_calls+1,repair_calls=repair_calls+?,updated_at=? WHERE run_id=?', (int(repair), _now(), run_id))
            conn.execute('INSERT INTO attempts VALUES (?,?,?,?,?)', (spec.attempt_id, run_id, task_id, payload, int(repair)))
        return spec.attempt_id

    @contextmanager
    def claim_run(self, run_id, *, timeout=0):
        _uuid(run_id)
        with file_lock(self.path.parent / '.schema.lock', exclusive=False), file_lock(self.path.parent / f'.run-{run_id}.lock', timeout=timeout):
            self.read_run(run_id)
            yield self

    def set_worker(self, run_id, attempt_id, identity):
        with self._connection() as conn, self._transaction(conn):
            conn.execute('INSERT INTO workers VALUES (?,?,?)', (_uuid(run_id), _uuid(attempt_id), _json(identity)))

    def clear_worker(self, run_id, attempt_id):
        with self._connection() as conn, self._transaction(conn):
            conn.execute('DELETE FROM workers WHERE run_id=? AND attempt_id=?', (_uuid(run_id), _uuid(attempt_id)))

    def list_workers(self, run_id):
        with self._connection() as conn:
            self._read(conn, run_id)
            return tuple({'run_id': row['run_id'], 'attempt_id': row['attempt_id'],
                          'identity': ProcessIdentity(**json.loads(row['identity']))}
                         for row in conn.execute('SELECT * FROM workers WHERE run_id=? ORDER BY attempt_id', (run_id,)))

    def revise_config(self, run_id, config, *, expected_version):
        encoded = _json(config)
        with self._connection() as conn, self._transaction(conn):
            previous = self._read(conn, run_id)
            if previous.version != expected_version: raise VersionConflict(run_id)
            existing = conn.execute('SELECT config FROM config_revisions WHERE revision=?', (config.revision_hash,)).fetchone()
            if existing and existing[0] != encoded: raise ValueError('Configuration revision is immutable')
            if (config.budget.max_model_calls < previous.model_calls or
                    config.budget.max_repairs_per_run < previous.repair_calls or
                    conn.execute('SELECT 1 FROM attempts WHERE run_id=? AND repair=1 GROUP BY task_id HAVING COUNT(*)>?',
                                 (run_id, config.budget.max_repairs_per_task)).fetchone()):
                raise ValueError('Revised budget is below durable expenditure')
            conn.execute('INSERT OR IGNORE INTO config_revisions VALUES (?,?)', (config.revision_hash, encoded))
            conn.execute('UPDATE runs SET revision=?,version=version+1,updated_at=? WHERE run_id=? AND version=?',
                         (config.revision_hash, _now(), run_id, expected_version))
            event = {'type': 'config_revised', 'previous_revision': previous.config.revision_hash,
                     'config_revision_hash': config.revision_hash}
            conn.execute('INSERT INTO events VALUES (?,?,?)', (run_id, expected_version + 1, _json(event)))
            return self._read(conn, run_id)

    def request_control(self, run_id, action, request_id=None):
        request_id = _uuid(request_id or str(uuid4()))
        if action not in ('pause', 'cancel'): raise ValueError('Unknown control action')
        with self._connection() as conn, self._transaction(conn):
            row = conn.execute('SELECT * FROM controls WHERE request_id=?', (request_id,)).fetchone()
            if row and (row['run_id'], row['action']) != (run_id, action): raise ValueError('Control request is immutable')
            if not row:
                conn.execute('INSERT INTO controls VALUES (?,?,?,?,NULL,NULL)', (request_id, _uuid(run_id), action, _now()))
            return ControlRequest(*conn.execute('SELECT * FROM controls WHERE request_id=?', (request_id,)).fetchone())

    def list_control_requests(self, run_id):
        with self._connection() as conn:
            return tuple(ControlRequest(*row) for row in conn.execute('SELECT * FROM controls WHERE run_id=? ORDER BY requested_at,request_id', (_uuid(run_id),)))

    def apply_control_request(self, request_id):
        with self._connection() as conn, self._transaction(conn):
            now = _now()
            if conn.execute('UPDATE controls SET observed_at=COALESCE(observed_at,?),applied_at=COALESCE(applied_at,?) WHERE request_id=?', (now, now, _uuid(request_id))).rowcount != 1: raise KeyError(request_id)

    def record_artifact(self, run_id, reference, *, root=None):
        from .artifacts import reconcile_artifacts
        reconcile_artifacts(root or self.path.parent / 'artifacts', [reference])
        with self._connection() as conn, self._transaction(conn):
            conn.execute('INSERT OR IGNORE INTO artifacts VALUES (?,?)', (_uuid(run_id), reference))

    def reconcile_artifacts(self, run_id, root=None):
        from .artifacts import reconcile_artifacts
        with self._connection() as conn:
            references = [row[0] for row in conn.execute('SELECT reference FROM artifacts WHERE run_id=?', (_uuid(run_id),))]
        return reconcile_artifacts(root or self.path.parent / 'artifacts', references)

    def check_integrity(self):
        with self._connection() as conn:
            if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or conn.execute('PRAGMA foreign_key_check').fetchone():
                raise OSError('Store integrity check failed')

    def _destination(self, destination):
        destination = Path(destination)
        validate_name(destination.name)
        # Backups belong to the same pinned private root. No lexical case folding.
        if not os.path.samefile(destination.parent, self.path.parent):
            raise ValueError('Backup destination must be inside the store root')
        if os.path.lexists(destination): raise FileExistsError(destination)
        return destination

    @staticmethod
    def _verify_database(conn, version):
        if (conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID or
                conn.execute('PRAGMA user_version').fetchone()[0] != version or
                conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or
                conn.execute('PRAGMA foreign_key_check').fetchone()):
            raise SchemaMismatch('Backup identity, schema or integrity check failed')

    def _backup(self, source, destination, version):
        destination = self._destination(destination)
        staging = self.path.parent / f'.backup-{uuid4()}'
        try:
            # The caller holds the operation gate for both connections, through close.
            target = sqlite3.connect(staging, autocommit=True)
            try:
                source.backup(target)
                target.execute('PRAGMA journal_mode=DELETE')
                self._verify_database(target, version)
            finally:
                target.close()
            with staging.open('r+b') as stream: os.fsync(stream.fileno())
            staging.rename(destination)
            return destination
        finally:
            for suffix in ('', '-wal', '-shm', '-journal'):
                temporary = Path(str(staging) + suffix)
                if os.path.lexists(temporary): temporary.unlink()

    def backup(self, destination):
        with self._connection() as source:
            return self._backup(source, destination, SCHEMA_VERSION)

    def restore(self, source, *, timeout=0):
        source = Path(source)
        if not os.path.samefile(source.parent, self.path.parent) or source.name == self.path.name:
            raise ValueError('Restore requires a separate private backup')
        with file_lock(self.path.parent / '.schema.lock', timeout=timeout):
            with self._connection(lease=False) as live:
                if live.execute('SELECT 1 FROM workers LIMIT 1').fetchone():
                    raise RuntimeError('Workers must be positively cleared before restore')
                with private_root(self.path.parent) as user, managed_file(source, user):
                    for suffix in ('-wal', '-shm', '-journal'):
                        if os.path.lexists(Path(str(source) + suffix)):
                            raise ValueError('Restore source must be standalone')
                    saved = sqlite3.connect(f'{source.as_uri()}?mode=ro', uri=True, autocommit=True)
                    try:
                        self._verify_database(saved, SCHEMA_VERSION)
                        if saved.execute('SELECT 1 FROM workers LIMIT 1').fetchone():
                            raise RuntimeError('Backup contains unresolved worker ownership')
                        # Pager-level restore handles the live WAL set; never swap only the main file.
                        saved.backup(live)
                        self._verify_database(live, SCHEMA_VERSION)
                        live.execute('PRAGMA journal_mode=WAL')
                    finally:
                        saved.close()

    @classmethod
    def migrate(cls, path, from_version, statements, *, backup_path, timeout=0):
        """Upgrade a recognized old schema with a verified pre-upgrade snapshot.

        Only explicit controller-owned SQL is accepted, targeting this release's schema.
        Callers cannot migrate an unidentified or newer database.
        """
        store = object.__new__(cls)
        store.path = Path(path)
        if type(from_version) is not int or not 0 <= from_version < SCHEMA_VERSION:
            raise SchemaMismatch('No supported forward migration')
        with private_root(store.path.parent), file_lock(store.path.parent / '.schema.lock', timeout=timeout):
            with store._connection(lease=False, bootstrap=True) as conn:
                store._verify_database(conn, from_version)
                if conn.execute('SELECT 1 FROM workers LIMIT 1').fetchone():
                    raise RuntimeError('Workers must be positively cleared before migration')
                store._backup(conn, backup_path, from_version)
                with store._transaction(conn):
                    for statement in statements: conn.execute(statement)
                    conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                    store._verify_database(conn, SCHEMA_VERSION)
        return cls(path)

_SCHEMA = (
    'CREATE TABLE config_revisions(revision TEXT PRIMARY KEY,config TEXT NOT NULL)',
    'CREATE TABLE runs(run_id TEXT PRIMARY KEY,revision TEXT NOT NULL REFERENCES config_revisions,request_ref TEXT NOT NULL,version INTEGER NOT NULL,model_calls INTEGER NOT NULL,repair_calls INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)',
    'CREATE TABLE events(run_id TEXT REFERENCES runs,version INTEGER,payload TEXT NOT NULL,PRIMARY KEY(run_id,version))',
    'CREATE TABLE attempts(attempt_id TEXT PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runs,task_id TEXT NOT NULL,spec TEXT NOT NULL,repair INTEGER NOT NULL CHECK(repair IN (0,1)),UNIQUE(run_id,attempt_id))',
    'CREATE TABLE workers(run_id TEXT NOT NULL REFERENCES runs,attempt_id TEXT PRIMARY KEY,identity TEXT NOT NULL,FOREIGN KEY(run_id,attempt_id) REFERENCES attempts(run_id,attempt_id))',
    'CREATE TABLE controls(request_id TEXT PRIMARY KEY,run_id TEXT NOT NULL REFERENCES runs,action TEXT NOT NULL CHECK(action IN (\'pause\',\'cancel\')),requested_at TEXT NOT NULL,observed_at TEXT,applied_at TEXT)',
    'CREATE TABLE artifacts(run_id TEXT NOT NULL REFERENCES runs,reference TEXT NOT NULL,PRIMARY KEY(run_id,reference))',
    'CREATE TRIGGER immutable_config_update BEFORE UPDATE ON config_revisions BEGIN SELECT RAISE(ABORT,\'immutable config\'); END',
    'CREATE TRIGGER immutable_config_delete BEFORE DELETE ON config_revisions BEGIN SELECT RAISE(ABORT,\'immutable config\'); END',
    'CREATE TRIGGER immutable_event_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,\'immutable event\'); END',
    'CREATE TRIGGER immutable_event_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,\'immutable event\'); END',
    'CREATE TRIGGER immutable_attempt_update BEFORE UPDATE ON attempts BEGIN SELECT RAISE(ABORT,\'immutable attempt\'); END',
    'CREATE TRIGGER immutable_attempt_delete BEFORE DELETE ON attempts BEGIN SELECT RAISE(ABORT,\'immutable attempt\'); END',
    'CREATE TRIGGER immutable_artifact_update BEFORE UPDATE ON artifacts BEGIN SELECT RAISE(ABORT,\'immutable artifact\'); END',
    'CREATE TRIGGER immutable_artifact_delete BEFORE DELETE ON artifacts BEGIN SELECT RAISE(ABORT,\'immutable artifact\'); END',
)


