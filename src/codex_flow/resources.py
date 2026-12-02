"""Host-wide resource admission using storage's native process-owned locks."""

from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
import asyncio
from hashlib import sha256
from pathlib import Path
import sqlite3

from .locks import file_lock, LockBusy
from .privacy import private_root, managed_file


def _recorded_worker_stopped(root, pid, creation_filetime):
    """Legacy quarantine lacks a job name; require matching durable provenance."""
    if not (root / 'store.db').is_file(): return False
    import json
    from .store import Store
    from .contracts import ProcessIdentity
    from .recovery import owned_job_stopped
    try:
        with Store(root / 'store.db')._connection() as conn:
            identities = [json.loads(row[0]) for row in conn.execute('SELECT identity FROM workers')]
        matches = [ProcessIdentity(**item) for item in identities
                   if (item.get('pid'),item.get('creation_filetime')) == (pid,creation_filetime)]
        return bool(matches) and all(owned_job_stopped(identity) for identity in matches)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return False


@contextmanager
def _db(root: Path):
    path = root / "resource-state.sqlite3"
    with private_root(root) as user:
        if path.exists():
            with managed_file(path, user):
                pass
        conn = sqlite3.connect(path, timeout=5)
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("CREATE TABLE IF NOT EXISTS gate (id INTEGER PRIMARY KEY CHECK(id=1), reason TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS quarantine (slot INTEGER PRIMARY KEY, pid INTEGER NOT NULL, creation_filetime INTEGER NOT NULL)")
        conn.commit()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def _lock_path(root: Path, name: str) -> Path:
    digest = sha256(name.encode("utf-8")).hexdigest()
    return root / f"resource-{digest}.lock"


def subscription_gate_reason(*, root: Path) -> str | None:
    with file_lock(_lock_path(root, "dispatch")):
        with _db(root) as conn:
            row = conn.execute("SELECT reason FROM gate WHERE id=1").fetchone()
            return row[0] if row else None


def close_subscription_gate(reason: str, *, root: Path) -> None:
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("A quota gate needs a reason")
    with file_lock(_lock_path(root, "dispatch")):
        with _db(root) as conn:
            conn.execute("INSERT INTO gate(id,reason) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET reason=excluded.reason", (reason,))


def reopen_subscription_gate(*, root: Path, probe_confirmed: bool = False) -> None:
    if probe_confirmed is not True:
        raise PermissionError("A confirmed bounded recovery probe is required")
    with file_lock(_lock_path(root, "dispatch")):
        with _db(root) as conn:
            conn.execute("DELETE FROM gate WHERE id=1")


def quarantine_model_slot(slot: int, pid: int, creation_filetime: int, *, root: Path) -> None:
    if slot not in (0, 1) or pid <= 0 or creation_filetime <= 0:
        raise ValueError("A quarantined slot needs a verified process identity")
    with file_lock(_lock_path(root, "dispatch")):
        with _db(root) as conn:
            conn.execute("INSERT INTO quarantine VALUES(?,?,?) ON CONFLICT(slot) DO UPDATE SET pid=excluded.pid, creation_filetime=excluded.creation_filetime",
                         (slot, pid, creation_filetime))


def reconcile_model_slot(slot: int, *, root: Path, confirmed_stopped) -> None:
    """Release quarantine only after the caller positively checks the exact PID/time."""
    with file_lock(_lock_path(root, "dispatch")):
        with _db(root) as conn:
            row = conn.execute("SELECT pid,creation_filetime FROM quarantine WHERE slot=?", (slot,)).fetchone()
            if row and not confirmed_stopped(*row):
                raise PermissionError("Owned process activity is not confirmed stopped")
            conn.execute("DELETE FROM quarantine WHERE slot=?", (slot,))


@asynccontextmanager
async def acquire_resources(names: tuple[str, ...], owner: str, *, root: Path, timeout_s: float = 5.0):
    """Acquire exclusive host resources in stable order; release on exit/crash."""
    if not owner or any(not name or name.strip() != name for name in names):
        raise ValueError("Invalid resource or owner")
    ordered = sorted(set(names))
    stack = AsyncExitStack()
    try:
        for name in ordered:
            lock = file_lock(_lock_path(root, name), timeout=timeout_s)
            await asyncio.to_thread(lock.__enter__)
            stack.push_async_callback(asyncio.to_thread, lock.__exit__, None, None, None)
        yield
    finally:
        await stack.aclose()


@asynccontextmanager
async def acquire_model_slot(owner: str, *, root: Path, capacity: int = 2, timeout_s: float = 0.0):
    """Claim one of the two host slots while keeping a process-owned native lock."""
    if capacity not in (1, 2):
        raise ValueError("Model capacity must be one or two")
    if subscription_gate_reason(root=root) is not None:
        raise PermissionError("Subscription gate is closed")
    for index in range(capacity):
        with file_lock(_lock_path(root, "dispatch")):
            with _db(root) as conn:
                gated = conn.execute("SELECT 1 FROM gate WHERE id=1").fetchone() is not None
        if gated:
            raise PermissionError("Subscription gate is closed")
        lease = acquire_resources((f"model-slot-{index}",), owner, root=root, timeout_s=timeout_s)
        try:
            await lease.__aenter__()
        except LockBusy:
            continue
        try:
            # A free native lease alone does not prove descendants exited. Reap
            # only a quarantine whose exact recorded Windows job is now empty.
            with file_lock(_lock_path(root, 'dispatch')):
                with _db(root) as conn:
                    row = conn.execute('SELECT pid,creation_filetime FROM quarantine WHERE slot=?',(index,)).fetchone()
                    if row:
                        if not _recorded_worker_stopped(root,*row): continue
                        conn.execute('DELETE FROM quarantine WHERE slot=?',(index,))
            if subscription_gate_reason(root=root) is not None:
                raise PermissionError("Subscription gate is closed")
            yield index
            return
        finally:
            await lease.__aexit__(None, None, None)
    raise LockBusy("All model process slots are occupied")
