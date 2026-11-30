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


def owned_job_stopped(identity: Any) -> bool:
    """Prove a uniquely named owned Windows job is empty and the exact root exited.

    Unknown errors and legacy identities fail closed. Never signal a PID or job.
    """
    import os
    import re
    if (os.name != "nt" or not isinstance(identity.pid, int) or identity.pid <= 0
            or not isinstance(identity.creation_filetime, int) or identity.creation_filetime <= 0
            or not isinstance(identity.job_name, str)
            or re.fullmatch(r"Local\\CodexFlow-[0-9a-f]{32}", identity.job_name) is None):
        return False
    import ctypes as C
    from ctypes import wintypes as W
    from .windows_job import _Accounting
    kernel = C.WinDLL("kernel32", use_last_error=True)
    open_job = kernel.OpenJobObjectW
    open_job.argtypes, open_job.restype = [W.DWORD, W.BOOL, W.LPCWSTR], W.HANDLE
    query = kernel.QueryInformationJobObject
    query.argtypes, query.restype = [W.HANDLE, C.c_int, W.LPVOID, W.DWORD, W.LPVOID], W.BOOL
    close = kernel.CloseHandle
    close.argtypes, close.restype = [W.HANDLE], W.BOOL
    job = open_job(0x4, False, identity.job_name)  # JOB_OBJECT_QUERY
    if job:
        try:
            counts = _Accounting()
            if not query(job, 1, C.byref(counts), C.sizeof(counts), None) or counts.active != 0:
                return False
        finally:
            close(job)
    elif C.get_last_error() != 2:  # only a nonexistent named object proves destruction
        return False
    open_process = kernel.OpenProcess
    open_process.argtypes, open_process.restype = [W.DWORD, W.BOOL, W.DWORD], W.HANDLE
    process = open_process(0x1000 | 0x100000, False, identity.pid)
    if not process:
        return C.get_last_error() == 87  # ERROR_INVALID_PARAMETER: PID no longer exists
    try:
        times = [C.c_uint64() for _ in range(4)]
        get_times = kernel.GetProcessTimes
        get_times.argtypes, get_times.restype = [W.HANDLE, W.LPVOID, W.LPVOID, W.LPVOID, W.LPVOID], W.BOOL
        if not get_times(process, *(C.byref(value) for value in times)):
            return False
        if times[0].value != identity.creation_filetime:
            return True  # PID reused; it is not the recorded process
        wait = kernel.WaitForSingleObject
        wait.argtypes, wait.restype = [W.HANDLE, W.DWORD], W.DWORD
        return wait(process, 0) == 0
    finally:
        close(process)
