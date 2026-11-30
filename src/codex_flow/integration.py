"""Persisted, serial integration of accepted worker commits into managed Git refs."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
import inspect
from pathlib import Path
import re
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid5

from .workspace import WorkspaceManager, WorkspaceError, _default, _git, _text


@dataclass(frozen=True, slots=True)
class IntegrationResult:
    run_id: str
    intent_id: str
    task_id: str
    result_commit: str
    expected_parent: str
    status: str
    integration_commit: str | None = None
    candidate_fingerprint: str | None = None
    reason: str | None = None


def _append(store, run_id, event):
    from .store import VersionConflict
    for _ in range(30):
        run = store.read_run(run_id)
        try:
            return store.transition(run_id, run.version, event)
        except VersionConflict:
            continue
    raise RuntimeError("Run events remain busy; retry integration")


def _events(store, run_id, intent_id):
    return [event for event in store.read_run(run_id).events if event.get("intent_id") == intent_id]


def _result(event):
    return IntegrationResult(**{name: event.get(name) for name in IntegrationResult.__dataclass_fields__})


@asynccontextmanager
async def _serial(store, workspace):
    from .locks import file_lock
    lock = file_lock(store.path.parent / (".integration-" + workspace.repository_identity + ".lock"), timeout=30)
    # Waiting for the process-owned lock must not block other async check callbacks.
    pending = asyncio.create_task(asyncio.to_thread(lock.__enter__))
    try:
        await asyncio.shield(pending)
    except BaseException:
        await pending
        lock.__exit__(None, None, None)
        raise
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _dependencies(plan, task_id, events):
    if plan is None:
        return []
    accepted = {event["task_id"] for event in events if event["type"] == "task_integrated"}
    affected = {task_id}
    while True:
        previous = set(affected)
        affected.update(task.id for task in plan.tasks if set(task.dependencies) & affected)
        if previous == affected:
            break
    return sorted(affected - {task_id} - accepted)


def _invalidate(store, run_id, accepted):
    events = store.read_run(run_id).events
    done = {event.get("task_id") for event in events if event["type"] == "dependent_invalidated"
            and event.get("intent_id") == accepted["intent_id"]}
    for task_id in accepted.get("invalidated_tasks", []):
        if task_id not in done:
            _append(store, run_id, {"type": "dependent_invalidated", "intent_id": accepted["intent_id"],
                                   "task_id": task_id, "prerequisite": accepted["task_id"],
                                   "integration_commit": accepted["integration_commit"]})


def _terminal(store, run_id, intent_id):
    for event in reversed(_events(store, run_id, intent_id)):
        if event["type"] == "task_integrated":
            _invalidate(store, run_id, event)
            return _result(event)
        if event["type"] == "integration_needs_attention":
            return _result(event)
    return None


def _attention(store, intent, reason, candidate=None, fingerprint=None):
    result = IntegrationResult(intent["run_id"], intent["intent_id"], intent["task_id"],
        intent["result_commit"], intent["expected_parent"], "needs_attention", candidate, fingerprint, reason)
    _append(store, result.run_id, {"type": "integration_needs_attention", **asdict(result)})
    return result


def _context(run_id, store, manager):
    manager = manager or _default()
    if store is None:
        from .store import Store
        store = Store(manager.root / "store.db")
    run = store.read_run(run_id)
    integration = manager._load(manager._run(run_id) / "integration.json")
    manager._owned(integration)
    if run.config.repo.resolve() != integration.repository:
        raise WorkspaceError("Store run and managed source repository do not match")
    return store, manager, integration


def _validate_result(manager, integration, task_id, result_commit, plan, events=()):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", task_id) or task_id in (".", ".."):
        raise ValueError("Invalid task identifier")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", result_commit):
        raise ValueError("Result must be an exact commit ID")
    state = manager._run(integration.run_id) / ("worker-" + task_id + ".json")
    if not state.exists():
        raise ValueError("Result has no owned worker provenance")
    worker = manager._load(state)
    manager._owned(worker, worker=True)
    actual = _text(worker.repository, "rev-parse", "--verify", result_commit + "^{commit}")
    if actual != result_commit or _git(worker.repository, "merge-base", "--is-ancestor",
            worker.parent_integration_commit, result_commit, check=False).returncode:
        raise ValueError("Result is not descended from the worker dependency head")
    checkpoint = manager._run(worker.run_id) / "checkpoints" / (result_commit + ".json")
    import json
    owned_checkpoint = checkpoint.exists() and json.loads(checkpoint.read_text())["root"] == str(worker.root)
    if not owned_checkpoint and _text(worker.root, "rev-parse", "HEAD") != result_commit:
        raise ValueError("Result commit does not belong to the declared worker")
    if plan is not None:
        from .graph import changed_paths_within_scopes
        task = next((task for task in plan.tasks if task.id == task_id), None)
        changed = tuple(name.decode() for name in _git(worker.repository, "diff", "--no-renames", "--name-only", "-z",
            worker.parent_integration_commit, result_commit, "--").split(b"\0") if name)
        if task is None or not changed_paths_within_scopes(changed, task.write_scopes, repo=worker.root):
            raise ValueError("Result changes files outside the approved task scopes")
        accepted = {event["task_id"]: event for event in events if event["type"] == "task_integrated"}
        for dependency in task.dependencies:
            prior = accepted.get(dependency)
            if prior is None or _git(worker.repository, "merge-base", "--is-ancestor",
                    prior["integration_commit"], worker.parent_integration_commit, check=False).returncode:
                raise ValueError("Worker dependency head is stale or missing an integrated prerequisite")
    return worker


async def integrate_result(run_id: str, task_id: str, result_commit: str, *, store=None,
                           workspace_manager: WorkspaceManager | None = None, combined_check=None,
                           plan=None, expected_parent: str | None = None, crash_hook=None) -> IntegrationResult:
    store, manager, integration = _context(run_id, store, workspace_manager)
    if not isinstance(task_id, str) or not isinstance(result_commit, str):
        raise ValueError("Task/result must be strings")
    intent_id = str(uuid5(NAMESPACE_URL, "codex-flow:" + run_id + ":" + task_id + ":" + result_commit))
    async with _serial(store, integration):
        terminal = _terminal(store, run_id, intent_id)
        if terminal:
            return terminal
        worker = _validate_result(manager, integration, task_id, result_commit, plan, store.read_run(run_id).events)
        events = _events(store, run_id, intent_id)
        intent = next((event for event in events if event["type"] == "integration_intent"), None)
        if intent is None:
            ref = f"refs/codex-flow/{run_id}/integration"
            head = _git(integration.repository, "rev-parse", "--verify", ref, check=False)
            parent = head.stdout.decode().strip() if head.returncode == 0 else integration.baseline
            if expected_parent is not None and parent != expected_parent:
                raise ValueError("Expected integration parent changed; recompute dependency selection")
            intent = {"type": "integration_intent", "run_id": run_id, "intent_id": intent_id,
                      "task_id": task_id, "result_commit": result_commit, "expected_parent": parent,
                      "worker_parent": worker.parent_integration_commit, "ref": ref,
                      "invalidated_tasks": _dependencies(plan, task_id, store.read_run(run_id).events)}
            _append(store, run_id, intent)
            if crash_hook:
                crash_hook("intent")
        return await _resume(store, manager, integration, intent, combined_check, crash_hook)


async def reconcile_integration(run_id: str, intent_id: str, *, store=None,
                                workspace_manager: WorkspaceManager | None = None,
                                combined_check=None, crash_hook=None) -> IntegrationResult:
    if str(UUID(intent_id)) != intent_id:
        raise ValueError("Invalid integration intent UUID")
    store, manager, integration = _context(run_id, store, workspace_manager)
    async with _serial(store, integration):
        terminal = _terminal(store, run_id, intent_id)
        if terminal:
            return terminal
        intent = next((event for event in _events(store, run_id, intent_id)
                       if event["type"] == "integration_intent"), None)
        if intent is None:
            raise KeyError(intent_id)
        return await _resume(store, manager, integration, intent, combined_check, crash_hook)


async def _resume(store, manager, integration, intent, combined_check, crash_hook):
    run_id = intent["run_id"]
    repo = integration.repository
    events = _events(store, run_id, intent["intent_id"])
    prepared = next((event for event in events if event["type"] == "integration_prepared"), None)
    ref = intent["ref"]
    existing = _git(repo, "rev-parse", "--verify", ref, check=False)
    actual = existing.stdout.decode().strip() if existing.returncode == 0 else integration.baseline
    if actual != intent["expected_parent"] and (prepared is None or actual != prepared["candidate_commit"]):
        return _attention(store, intent, "integration-parent-changed")
    if prepared is None:
        if (_text(integration.root, "rev-parse", "HEAD") != intent["expected_parent"] or
                manager.fingerprint(integration) != _text(repo, "rev-parse", intent["expected_parent"] + "^{tree}")):
            return _attention(store, intent, "integration-worktree-changed")
        # No Git mutation occurs before the immutable intent above is durable.
        _git(repo, "update-ref", f"refs/codex-flow/{run_id}/results/{intent['task_id']}/{intent['result_commit']}", intent["result_commit"])
        merged = _git(repo, "merge-tree", "--write-tree", "--merge-base=" + intent["worker_parent"],
                      intent["expected_parent"], intent["result_commit"], check=False)
        if merged.returncode == 1:
            return _attention(store, intent, "text-conflict")
        if merged.returncode:
            raise WorkspaceError("Git cannot construct the integration candidate")
        tree = merged.stdout.splitlines()[0].decode()
        candidate = _git(repo, "commit-tree", tree, "-p", intent["expected_parent"], "-p", intent["result_commit"],
                        data=("codex-flow integration " + intent["intent_id"] + "\n").encode()).decode().strip()
        workspace = manager.create_worker(run_id, SimpleNamespace(id="integration-" + intent["intent_id"].replace("-", "")), candidate)
        if combined_check is None:
            return _attention(store, intent, "combined-check-unavailable", candidate, tree)
        before = manager.fingerprint(workspace)
        try:
            evidence = combined_check(workspace)
            if inspect.isawaitable(evidence):
                evidence = await evidence
        except Exception:
            return _attention(store, intent, "combined-check-error", candidate, tree)
        after = manager.fingerprint(workspace)
        if isinstance(evidence, (list, tuple)):
            passed = bool(evidence) and all(getattr(item, "status", None) == "passed" and
                getattr(item, "candidate_fingerprint", None) == tree for item in evidence)
            check_ids = [getattr(item, "check_id", "") for item in evidence]
        else:
            passed = evidence is True
            check_ids = []
        if before != tree or after != tree:
            return _attention(store, intent, "combined-check-mutated-candidate", candidate, tree)
        if not passed:
            return _attention(store, intent, "combined-check-failed", candidate, tree)
        prepared = {"type": "integration_prepared", "intent_id": intent["intent_id"],
                    "candidate_commit": candidate, "candidate_fingerprint": tree,
                    "expected_parent": intent["expected_parent"], "result_commit": intent["result_commit"],
                    "combined_checks_passed": True, "check_ids": check_ids}
        _append(store, run_id, prepared)
        if crash_hook:
            crash_hook("prepared")
    candidate = prepared["candidate_commit"]
    if not prepared.get("combined_checks_passed") or prepared["expected_parent"] != intent["expected_parent"] or prepared["result_commit"] != intent["result_commit"]:
        return _attention(store, intent, "prepared-provenance-mismatch")
    if (_text(repo, "rev-parse", candidate + "^{tree}") != prepared["candidate_fingerprint"] or
            _git(repo, "merge-base", "--is-ancestor", intent["expected_parent"], candidate, check=False).returncode):
        return _attention(store, intent, "prepared-candidate-changed")
    # Preserve externally edited integration worktrees by refusing destructive recovery.
    # A crash at the ref/DB boundary leaves either the old or new complete tree.
    current_tree = manager.fingerprint(integration)
    if current_tree not in (prepared["candidate_fingerprint"],
                            _text(repo, "rev-parse", intent["expected_parent"] + "^{tree}")):
        return _attention(store, intent, "integration-worktree-changed")
    with manager._lock(repo):
        manager._owned(integration)
        current = _git(repo, "rev-parse", "--verify", ref, check=False)
        if current.returncode:
            _git(repo, "update-ref", ref, intent["expected_parent"], "0" * len(intent["expected_parent"]))
            current_head = intent["expected_parent"]
        else:
            current_head = current.stdout.decode().strip()
        if current_head == intent["expected_parent"]:
            # Candidate tree checks are already durable before this atomic CAS.
            _git(repo, "update-ref", ref, candidate, intent["expected_parent"])
        elif current_head != candidate:
            return _attention(store, intent, "integration-parent-changed")
        if crash_hook:
            crash_hook("git")
        # Recovery is idempotent if a crash interrupted checkout after the ref CAS.
        manager._checkout_bytes(integration, candidate)
        _git(integration.root, "update-ref", "HEAD", candidate)
    result = IntegrationResult(run_id, intent["intent_id"], intent["task_id"], intent["result_commit"],
        intent["expected_parent"], "integrated", candidate, prepared["candidate_fingerprint"])
    accepted = {"type": "task_integrated", **asdict(result), "invalidated_tasks": intent["invalidated_tasks"]}
    _append(store, run_id, accepted)
    if crash_hook:
        crash_hook("committed")
    _invalidate(store, run_id, accepted)
    return result
