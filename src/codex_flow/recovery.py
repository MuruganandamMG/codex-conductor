"""Event-derived controller state and conservative restart reconciliation."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


TERMINAL = frozenset({"completed", "cancelled", "needs_attention", "failed"})


def run_state(run: Any) -> str:
    state = "created"
    for event in run.events:
        kind = event.get("type")
        if kind == "plan_ready":
            state = "awaiting_approval"
        elif kind == "approved":
            state = "approved"
        elif kind == "running":
            state = "running"
        elif kind == "paused":
            state = "paused"
        elif kind == "cancel_requested":
            state = "cancelling"
        elif kind in TERMINAL:
            state = kind
    return state


def latest_event(run: Any, kind: str) -> dict[str, object] | None:
    return next((event for event in reversed(run.events) if event.get("type") == kind), None)


def reconcile_run(run_id: str, *, store: Any, process_stopped: Callable[[int, int], bool] | None = None,
                  quarantine: Callable[[int, int], None] | None = None) -> Any:
    """A released controller lock never proves that a worker exited."""
    run = store.read_run(run_id)
    if not hasattr(store, "list_workers"):
        return run
    workers = store.list_workers(run_id)
    for worker in workers:
        identity = worker["identity"] if isinstance(worker, dict) else worker.identity
        pid = identity["pid"] if isinstance(identity, dict) else identity.pid
        created = identity["creation_filetime"] if isinstance(identity, dict) else identity.creation_filetime
        if not isinstance(created, int) or created <= 0 or process_stopped is None or not process_stopped(pid, created):
            if quarantine is not None and isinstance(created, int) and created > 0:
                quarantine(pid, created)
            if run_state(run) != "needs_attention":
                run = store.transition(run_id, run.version, {"type": "needs_attention", "reason": "owned-worker-unresolved"})
            return run
        store.clear_worker(run_id, worker["attempt_id"] if isinstance(worker, dict) else worker.attempt_id)
    return run
