"""Owned subprocess for deterministic storage interruption barriers."""
import os
from pathlib import Path
import sys
import _support
from codex_flow.store import Store


def ready():
    print('ready', flush=True)
    sys.stdin.buffer.read(1)

mode, path, *args = sys.argv[1:]
store = Store(Path(path))
if mode == 'gate':
    with store._connection(): ready()
elif mode == 'claim':
    with store.claim_run(args[0]): ready()
elif mode == 'wal':
    with store._connection() as conn:
        conn.execute('PRAGMA user_version=0')
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        conn.execute('PRAGMA wal_autocheckpoint=0')
        conn.execute('UPDATE runs SET request_ref=\'wal sentinel\' WHERE run_id=?', (args[0],))
        ready()
elif mode == 'reserve':
    from test_store import attempt
    spec = attempt(store.path.parent, 'repair')
    store.reserve_attempt(args[0], 'task-a', spec)
    print(spec.attempt_id, flush=True)
    ready()
elif mode == 'debit-uncommitted':
    with store._connection() as conn, store._transaction(conn):
        conn.execute('UPDATE runs SET model_calls=model_calls+1,repair_calls=repair_calls+1 WHERE run_id=?', (args[0],))
        ready()
elif mode == 'artifact-recorded':
    from codex_flow.artifacts import write_artifact
    reference = write_artifact(store.path.parent / 'artifacts', 'recorded', b'evidence')
    store.record_artifact(args[0], reference)
    ready()
elif mode in ('race-reserve', 'race-transition'):
    from test_store import attempt
    ready()
    try:
        if mode == 'race-reserve':
            store.reserve_attempt(args[0], 'task-a', attempt(store.path.parent))
        else:
            store.transition(args[0], 0, {'type': 'racing'})
        print('success', flush=True)
    except Exception as error:
        print(type(error).__name__, flush=True)
elif mode in ('artifact-before', 'artifact-after'):
    from codex_flow.artifacts import write_artifact
    original = Path.rename
    def rename(self, target):
        if mode == 'artifact-before': ready()
        result = original(self, target)
        if mode == 'artifact-after': ready()
        return result
    Path.rename = rename
    write_artifact(Path(args[0]), 'interrupted', b'evidence')
else:
    raise ValueError(mode)
