"""Guarded run lifecycle. Model execution is admitted through durable attempts."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
import asyncio
import os
from pathlib import Path
from typing import Any

from .config import load_config, prepare_default_runtime_root
from .contracts import ApprovalInputs, AttemptSpec, ContextBundle, Plan, RunConfig, canonical_data, canonical_hash, parse_plan, plan_hash
from .codex import run_stage
from .graph import validate_graph
from .recovery import latest_event, reconcile_run as _reconcile_run, run_state, TERMINAL
from .scheduler import scheduler_tick
from .resources import (acquire_model_slot, close_subscription_gate, quarantine_model_slot,
                        reconcile_model_slot)
from .store import Store
from .workspace import WorkspaceManager


class ApprovalRequired(PermissionError):
    pass


class RunNotReady(RuntimeError):
    pass


def _store(store: Store | None, root: Path | None) -> Store:
    if store is not None:
        return store
    runtime_root = root or prepare_default_runtime_root()
    return Store(runtime_root / "store.db")


def _manifest_hash(repo: Path, name: str) -> str:
    parts = []
    for path in sorted(repo.rglob(name)):
        if ".git" in path.parts:
            continue
        parts.append((path.relative_to(repo).as_posix(), canonical_hash(path.read_bytes().hex())))
    return canonical_hash(parts)


def _inputs(config: RunConfig, baseline: str) -> ApprovalInputs:
    # These values are derived by the controller, not accepted from planner JSON.
    return ApprovalInputs(
        baseline_fingerprint=baseline,
        policy_hash=canonical_hash(config.policy),
        check_registry_hash=canonical_hash("plan-checks-bound-at-plan-hash"),
        routing_pools_hash=canonical_hash(config.roles),
        instruction_manifest_hash=_manifest_hash(config.repo, "AGENTS.md"),
        skill_manifest_hash=_manifest_hash(config.repo, "SKILL.md"),
        config_revision_hash=config.revision_hash,
    )


def _planned(run: Any) -> tuple[Plan, str]:
    event = latest_event(run, "plan_ready")
    if event is None:
        raise RunNotReady("Run has no validated plan")
    plan = parse_plan(event["plan"], run.config)
    return plan, event["approval_hash"]


def _current_approval_inputs(run: Any) -> bool:
    plan_event = latest_event(run, "plan_ready")
    baseline = latest_event(run, "baseline_captured")
    if plan_event is None or baseline is None:
        return False
    return plan_event.get("approval_inputs") == canonical_data(_inputs(run.config, baseline["baseline"]))


async def start_run(repo: Path, request: str, config: RunConfig, *, store: Store | None = None,
                    runtime_root: Path | None = None, plan: Plan | None = None,
                    planner: Callable[[str, RunConfig], Awaitable[Plan]] | None = None,
                    workspace_manager: WorkspaceManager | None = None, runtime: Any | None = None) -> Any:
    if os.environ.get("CODEX_FLOW_WORKER_RUN_ID"):
        raise PermissionError("A worker cannot start a nested controller")
    if config.repo.resolve() != repo.resolve() or not request.strip():
        raise ValueError("Run request and repository must match the configuration")
    storage = _store(store, runtime_root)
    run = storage.create_run(config, request)
    state_root = Path(runtime_root or storage.path.parent)
    manager = workspace_manager or WorkspaceManager(state_root, checkout_root=state_root.parent / "worktrees")
    try:
        baseline = manager.capture_baseline(repo, run.run_id)
    except Exception as error:
        return storage.transition(run.run_id, run.version, {"type": "needs_attention", "reason": "baseline-capture-failed",
                                                        "detail": str(error)[:1000]})
    run = storage.transition(run.run_id, run.version, {"type": "baseline_captured", "baseline": baseline.baseline,
                                                        "repository_identity": baseline.repository_identity})
    try:
        if plan is None and planner is not None:
            plan = await planner(request, config)
        elif plan is None:
            if runtime is None:
                from .runtime import create_runtime
                runtime = create_runtime(storage, runtime_root or storage.path.parent)
            plan = await runtime.plan(run.run_id, request, config, baseline)
    except Exception as error:
        run = storage.read_run(run.run_id)
        if run_state(run) == "needs_attention":
            return run
        return storage.transition(run.run_id, run.version, {"type": "needs_attention", "reason": "planning-failed",
                                                        "category": type(error).__name__,
                                                        "detail": str(error)[:1000]})
    run = storage.read_run(run.run_id)
    if plan is None:
        return storage.transition(run.run_id, run.version, {"type": "planning_required"})
    validate_graph(plan, config.budget.max_executable_tasks)
    inputs = _inputs(config, baseline.baseline)
    return storage.transition(run.run_id, run.version, {"type": "plan_ready", "plan": canonical_data(plan),
                                                    "approval_inputs": canonical_data(inputs),
                                                    "approval_hash": plan_hash(plan, inputs)})


def approve_run(run_id: str, approval_hash: str, *, store: Store | None = None, runtime_root: Path | None = None) -> Any:
    storage = _store(store, runtime_root)
    with storage.claim_run(run_id):
        run = storage.read_run(run_id)
        _, expected = _planned(run)
        if not _current_approval_inputs(run):
            raise ApprovalRequired("Instructions, skills or policy changed after planning")
        if approval_hash != expected:
            raise ApprovalRequired("Approval hash does not match the current plan")
        if run_state(run) != "awaiting_approval":
            raise RunNotReady("Run is not awaiting approval")
        return storage.transition(run_id, run.version, {"type": "approved", "approval_hash": expected})


def revise_run(run_id: str, config_file: Path, *, store: Store | None = None, runtime_root: Path | None = None) -> Any:
    storage = _store(store, runtime_root)
    with storage.claim_run(run_id):
        run = storage.read_run(run_id)
        if run_state(run) in ("running", "cancelling"):
            raise RunNotReady("A running controller cannot be revised")
        config = load_config(run.config.repo, {"project_config": config_file})
        if not hasattr(storage, "revise_config"):
            raise RunNotReady("Store revision support is unavailable")
        revised = storage.revise_config(run_id, config, expected_version=run.version)
        prior_plan = latest_event(run, "plan_ready")
        if prior_plan is None:
            return revised
        plan = parse_plan(prior_plan["plan"], config)
        baseline = latest_event(run, "baseline_captured")
        inputs = _inputs(config, baseline["baseline"])
        return storage.transition(run_id, revised.version, {"type": "plan_ready", "plan": canonical_data(plan),
                                                           "approval_inputs": canonical_data(inputs),
                                                           "approval_hash": plan_hash(plan, inputs)})


def submit_control(run_id: str, action: str, *, store: Store | None = None,
                   runtime_root: Path | None = None, request_id: str | None = None) -> str:
    storage = _store(store, runtime_root)
    return storage.request_control(run_id, action, request_id).request_id


async def apply_control_requests(run_id: str, *, store: Store | None = None,
                                 runtime_root: Path | None = None,
                                 cancel_owned: Callable[[], Awaitable[bool]] | None = None) -> Any:
    storage = _store(store, runtime_root)
    run = storage.read_run(run_id)
    for request in storage.list_control_requests(run_id):
        if request.applied_at is not None:
            continue
        if request.action == "pause":
            if run_state(run) not in TERMINAL | {"paused"}:
                run = storage.transition(run_id, run.version, {"type": "paused", "request_id": request.request_id})
            storage.apply_control_request(request.request_id)
        else:
            if run_state(run) in TERMINAL:
                storage.apply_control_request(request.request_id)
                continue
            if run_state(run) not in TERMINAL | {"cancelling"}:
                run = storage.transition(run_id, run.version, {"type": "cancel_requested", "request_id": request.request_id})
            if cancel_owned is not None and await cancel_owned():
                run = storage.transition(run_id, run.version, {"type": "cancelled", "request_id": request.request_id})
                storage.apply_control_request(request.request_id)
    return run


def reconcile_run(run_id: str, *, store: Store | None = None, runtime_root: Path | None = None,
                  process_stopped=None, quarantine=None) -> Any:
    storage = _store(store, runtime_root)
    result = _reconcile_run(run_id, store=storage, process_stopped=process_stopped, quarantine=quarantine)
    if process_stopped is not None:
        for slot in (0, 1):
            try:
                reconcile_model_slot(slot, root=runtime_root or storage.path.parent,
                                     confirmed_stopped=process_stopped)
            except PermissionError:
                pass
    return result


async def execute_attempt(run_id: str, task_id: str, spec: AttemptSpec, context: ContextBundle, *,
                          store: Store, runtime_root: Path, runner=run_stage,
                          repair: bool = False, parallel_verified: bool = False,
                          _preapproval: bool = False, _defer_invalid_plan: bool = False) -> Any:
    """Charge the immutable invocation before host admission or process launch."""
    run = store.read_run(run_id)
    if context.config != run.config:
        raise RunNotReady("Attempt configuration differs from immutable run revision")
    if _preapproval:
        if run_state(run) not in ("created", "awaiting_approval") or spec.selection.role not in ("planning", "exploration", "review"):
            raise RunNotReady("Preapproval attempts must be read-only planning, exploration or review")
    elif run_state(run) != "running":
        raise RunNotReady("Attempt requires a running approved configuration")
    store.reserve_attempt(run_id, task_id, spec, repair=repair)
    run = store.read_run(run_id)
    run = store.transition(run_id, run.version, {"type": "attempt_reserved", "task_id": task_id,
                                                  "attempt_id": spec.attempt_id, "repair": repair})
    recorded = False
    spawned_identity = None
    prior_spawn = context.on_spawn
    cancel_event = context.cancel_event or asyncio.Event()
    async with acquire_model_slot(spec.attempt_id, root=runtime_root, capacity=2 if parallel_verified else 1) as slot:
        def record_spawn(identity):
            nonlocal recorded, spawned_identity
            quarantine_model_slot(slot, identity.pid, identity.creation_filetime, root=runtime_root)
            store.set_worker(run_id, spec.attempt_id, identity)
            recorded = True
            spawned_identity = identity
            current = store.read_run(run_id)
            store.transition(run_id, current.version, {"type": "worker_spawned", "task_id": task_id,
                                                       "attempt_id": spec.attempt_id, "slot": slot,
                                                       "pid": identity.pid,
                                                       "creation_filetime": identity.creation_filetime})
            if prior_spawn is not None:
                return prior_spawn(identity)
        context = replace(context, on_spawn=record_spawn, cancel_event=cancel_event)
        async def watch_controls():
            while not cancel_event.is_set():
                if any(request.action == "cancel" and request.applied_at is None
                       for request in store.list_control_requests(run_id)):
                    cancel_event.set()
                    return
                await asyncio.sleep(0.1)
        watcher = asyncio.create_task(watch_controls())
        try:
            result = await runner(spec, context)
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
    if recorded and result.error != "ownership-unconfirmed" and result.identity == spawned_identity:
        store.clear_worker(run_id, spec.attempt_id)
        reconcile_model_slot(slot, root=runtime_root,
                             confirmed_stopped=lambda pid, created: (pid, created) ==
                             (result.identity.pid, result.identity.creation_filetime))
    run = store.read_run(run_id)
    run = store.transition(run_id, run.version, {"type": "attempt_finished", "task_id": task_id,
                                                  "attempt_id": spec.attempt_id, "outcome": result.outcome,
                                                  "error": result.error, "session_id": result.session_id,
                                                  **({'validation_error':result.validation_error} if getattr(result,'validation_error',None) else {})})
    if result.error in ("quota-exhausted", "rate-limited"):
        close_subscription_gate(result.error, root=runtime_root)
    elif result.outcome != "completed" and not (_defer_invalid_plan and _preapproval
        and spec.selection.role == 'planning' and not spec.compatibility_probe and result.error == 'invalid-output') and not (spec.compatibility_probe and
                                                 result.error in ("unsupported-model", "model-rerouted")) and not (
        result.outcome == "cancelled" and any(request.action == "cancel" and request.applied_at is None
                                              for request in store.list_control_requests(run_id))):
        store.transition(run_id, run.version, {"type": "needs_attention", "reason": result.error or "attempt-failed"})
    if not _preapproval:
        await apply_control_requests(run_id, store=store,
                                     cancel_owned=lambda: asyncio.sleep(0, result=result.error != "ownership-unconfirmed"))
    return result


async def execute_planning_attempt(run_id: str, task_id: str, spec: AttemptSpec, context: ContextBundle, *,
                                   store: Store, runtime_root: Path, runner=run_stage,
                                   repair: bool = False, defer_invalid_plan: bool = False) -> Any:
    return await execute_attempt(run_id, task_id, spec, context, store=store,
                                 runtime_root=runtime_root, runner=runner, repair=repair,
                                 _preapproval=True, _defer_invalid_plan=defer_invalid_plan)


async def verify_and_integrate(run_id: str, task_id: str, worker: Any, result_commit: str, *,
                               store: Store, plan: Plan, workspace_manager: WorkspaceManager,
                               artifact_root: Path, env: dict[str, str],
                               review_attempt: AttemptSpec, review_context: ContextBundle,
                               combined_check, manual_acceptance: dict[str, str] | None = None) -> Any:
    """Require exact candidate checks and an independent charged review before integration."""
    from .checks import criteria_status, run_checks
    from .review import review_candidate
    from .integration import integrate_result

    task = next((item for item in plan.tasks if item.id == task_id), None)
    if task is None:
        raise ValueError("Unknown planned task")
    checks = tuple(check for check in plan.checks if check.id in task.check_ids)
    evidence = await run_checks(checks, worker, run_id, approved_checks=plan.checks,
                                artifact_root=artifact_root, env=env,
                                fingerprint_fn=workspace_manager.fingerprint,
                                resource_root=store.path.parent)
    candidate = workspace_manager.fingerprint(worker)
    current = store.read_run(run_id)
    store.transition(run_id, current.version, {"type": "checks_recorded", "task_id": task_id,
                                               "candidate_fingerprint": candidate,
                                               "evidence": canonical_data(evidence)})
    if manual_acceptance is None:
        manual_acceptance = {event["criterion_id"]: event["candidate_fingerprint"]
                             for event in store.read_run(run_id).events
                             if event.get("type") == "manual_acceptance" and event.get("actor") == "human"
                             and isinstance(event.get("criterion_id"), str)
                             and isinstance(event.get("candidate_fingerprint"), str)}
    status = criteria_status(plan, evidence, manual_acceptance, candidate)
    if any(status[item] not in ("verified", "human-accepted") for item in task.criterion_ids):
        current = store.read_run(run_id)
        return store.transition(run_id, current.version, {"type": "needs_attention", "reason": "criteria-not-verified",
                                                              "task_id": task_id, "status": status})
    if review_attempt.selection.role != "review" or review_context.config != store.read_run(run_id).config:
        raise ValueError("Review requires a fresh approved configuration")
    store.reserve_attempt(run_id, task_id, review_attempt, repair=False)
    current = store.read_run(run_id)
    store.transition(run_id, current.version, {"type": "attempt_reserved", "task_id": task_id,
                                               "attempt_id": review_attempt.attempt_id, "role": "review"})
    review_identity = None
    async with acquire_model_slot(review_attempt.attempt_id, root=store.path.parent, capacity=1) as slot:
        def record_review_spawn(identity):
            nonlocal review_identity
            quarantine_model_slot(slot, identity.pid, identity.creation_filetime, root=store.path.parent)
            store.set_worker(run_id, review_attempt.attempt_id, identity)
            review_identity = identity
            current = store.read_run(run_id)
            store.transition(run_id, current.version, {"type": "worker_spawned", "task_id": task_id,
                                                       "attempt_id": review_attempt.attempt_id, "slot": slot,
                                                       "pid": identity.pid,
                                                       "creation_filetime": identity.creation_filetime})
        review_context = replace(review_context, on_spawn=record_review_spawn)
        review = await review_candidate(worker, review_context, attempt=review_attempt,
                                        criteria_ids=task.criterion_ids,
                                        fingerprint_fn=workspace_manager.fingerprint)
    if review_identity is not None and review.error != "ownership-unconfirmed":
        store.clear_worker(run_id, review_attempt.attempt_id)
        reconcile_model_slot(slot, root=store.path.parent,
                             confirmed_stopped=lambda pid, created: (pid, created) ==
                             (review_identity.pid, review_identity.creation_filetime))
    if review.error in ("quota-exhausted", "rate-limited"):
        close_subscription_gate(review.error, root=store.path.parent)
    current = store.read_run(run_id)
    store.transition(run_id, current.version, {"type": "review_recorded", "task_id": task_id,
                                               "candidate_fingerprint": review.candidate_fingerprint,
                                               "outcome": review.outcome,
                                               "findings": canonical_data(review.findings),
                                               "error": review.error})
    if not review.accepted:
        current = store.read_run(run_id)
        return store.transition(run_id, current.version, {"type": "needs_attention", "reason": "review-not-accepted",
                                                              "task_id": task_id})
    return await integrate_result(run_id, task_id, result_commit, store=store,
                                  workspace_manager=workspace_manager,
                                  combined_check=combined_check, plan=plan)


async def advance_run(run_id: str, *, store: Store | None = None, runtime_root: Path | None = None,
                      dispatch: Callable[[str, str], Awaitable[None]] | None = None,
                      parallel_verified: bool = False, resume: bool = False,
                      attempt_factory: Callable[[str, str, RunConfig], Awaitable[tuple[AttemptSpec, ContextBundle]]] | None = None,
                      runner=run_stage, runtime: Any | None = None) -> Any:
    storage = _store(store, runtime_root)
    with storage.claim_run(run_id):
        run = await apply_control_requests(run_id, store=storage)
        if run_state(run) not in ("cancelled", "completed", "failed", "cancelling"):
            plan, expected = _planned(run)
            if not _current_approval_inputs(run):
                raise ApprovalRequired("Instructions, skills or policy changed after approval")
            approved = latest_event(run, "approved")
            if approved is None or approved.get("approval_hash") != expected:
                raise ApprovalRequired("Current plan needs matching approval")
            last_plan = max(index for index, event in enumerate(run.events) if event.get("type") == "plan_ready")
            last_approval = max(index for index, event in enumerate(run.events) if event.get("type") == "approved")
            if last_approval < last_plan:
                raise ApprovalRequired("Current revision needs renewed approval")
        if resume:
            # Reconciliation is mandatory before any resumed dispatch. A missing
            # positive process proof is deliberately treated as unresolved.
            from .recovery import owned_job_stopped
            workers = storage.list_workers(run_id)
            identities = {(item["identity"].pid, item["identity"].creation_filetime): item["identity"] for item in workers}
            run = reconcile_run(run_id, store=storage, runtime_root=runtime_root,
                                process_stopped=lambda pid, created: (pid, created) in identities and
                                owned_job_stopped(identities[(pid, created)]))
            if storage.list_workers(run_id):
                return run
            if run_state(run) == "cancelling":
                return await apply_control_requests(run_id, store=storage,
                                                    cancel_owned=lambda: asyncio.sleep(0, result=True))
            attention = latest_event(run, "needs_attention")
            if (workers and run_state(run) == "needs_attention" and attention is not None
                    and attention.get("reason") == "owned-worker-unresolved"):
                run = storage.transition(run_id, run.version, {"type": "running", "reason": "owned-worker-stop-confirmed"})
            events = run.events
            pending = {event["intent_id"] for event in events if event.get("type") == "integration_intent"}
            pending -= {event["intent_id"] for event in events if event.get("type") in
                        ("task_integrated", "integration_needs_attention") and event.get("intent_id")}
            if pending:
                if runtime is None or not hasattr(runtime, "reconcile_pending"):
                    if run_state(run) != "needs_attention":
                        run = storage.transition(run_id, run.version, {"type": "needs_attention", "reason": "integration-reconciliation-required"})
                    return run
                await runtime.reconcile_pending(run_id)
                run = storage.read_run(run_id)
                done = {event.get("intent_id") for event in run.events if event.get("type") == "task_integrated"}
                if not pending <= done:
                    if run_state(run) != "needs_attention":
                        run = storage.transition(run_id, run.version, {"type": "needs_attention", "reason": "integration-reconciliation-unresolved"})
                    return run
            if run_state(run) == "needs_attention":
                attention = latest_event(run, "needs_attention")
                if (attention is None or attention.get("reason") not in ("criteria-not-verified", "final-checks-not-verified")
                        or runtime is None or not hasattr(runtime, "resume_manual")):
                    return run
                # The runtime checks the existing candidate and evidence before
                # changing state; no generic needs-attention bypass is allowed.
                await runtime.resume_manual(run_id, attention.get("task_id"))
                return storage.read_run(run_id)
        if run_state(run) == "paused" and resume:
            run = storage.transition(run_id, run.version, {"type": "running", "reason": "explicit-resume"})
        if run_state(run) in TERMINAL | {"paused", "cancelling"}:
            return run
        if run_state(run) not in ("approved", "running"):
            raise RunNotReady("Run cannot advance from its current state")
        if run_state(run) == "approved":
            run = storage.transition(run_id, run.version, {"type": "running"})
        if dispatch is not None and attempt_factory is not None:
            raise ValueError("Choose one dispatch adapter")
        if dispatch is None and attempt_factory is None:
            if runtime is None:
                from .runtime import create_runtime
                runtime = create_runtime(storage, runtime_root or storage.path.parent)
            if hasattr(runtime, "advance"):
                await runtime.advance(run_id)
                return storage.read_run(run_id)
            dispatch = runtime.dispatch
        async def guarded_dispatch(target_run: str, task_id: str) -> None:
            if attempt_factory is None:
                if dispatch is not None:
                    await dispatch(target_run, task_id)
                return
            spec, context = await attempt_factory(target_run, task_id, run.config)
            await execute_attempt(target_run, task_id, spec, context, store=storage,
                                  runtime_root=runtime_root or storage.path.parent,
                                  runner=runner, parallel_verified=parallel_verified)
        await scheduler_tick(run_id, store=storage, plan=plan, dispatch=guarded_dispatch,
                             root=runtime_root or storage.path.parent, parallel_verified=parallel_verified)
        return storage.read_run(run_id)
