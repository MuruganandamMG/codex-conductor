"""Durable, deterministic task admission for an approved run."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import asyncio
from pathlib import Path
from typing import Any

from .contracts import Plan, RunConfig
from .graph import _active, _integrated, ready_tasks, scopes_overlap
from .resources import subscription_gate_reason


_UNATTENDED_TOOLS = frozenset({"desktop", "browser"})


def dispatchable(run: object, config: RunConfig, *, plan: Plan | None = None, root: Path | None = None,
                 parallel_verified: bool = False) -> list[str]:
    """Select ready leaves without colliding with active write/interface ownership."""
    if plan is None:
        plan = getattr(run, "plan", None)
    if plan is None:
        return []
    if root is not None and subscription_gate_reason(root=root) is not None:
        return []
    if getattr(run, "model_calls", 0) >= config.budget.max_model_calls:
        return []
    tasks = {task.id: task for task in plan.tasks}
    selected: list[str] = []
    active = _active(run)
    capacity = 2 if parallel_verified else config.initial_model_processes
    available = max(0, min(capacity, config.budget.max_model_processes) - len(active))
    for task_id in ready_tasks(plan, run):
        if len(selected) >= available:
            break
        task = tasks[task_id]
        if any(tool not in config.policy.allowed_tools for tool in task.tools):
            continue
        if _UNATTENDED_TOOLS.intersection(task.tools) and not _UNATTENDED_TOOLS.intersection(config.policy.allowed_tools):
            continue
        contenders = [tasks[other] for other in active | set(selected)]
        if any(
            any(scopes_overlap(left, right, repo=config.repo) for left in task.write_scopes for right in other.write_scopes)
            or bool(set(task.interface_contracts) & set(other.interface_contracts))
            or bool(set(task.resources) & set(other.resources))
            for other in contenders
        ):
            continue
        selected.append(task_id)
    return selected


async def scheduler_tick(
    run_id: str, *, store: Any, plan: Plan,
    dispatch: Callable[[str, str], Awaitable[None]] | None = None,
    root: Path | None = None,
    parallel_verified: bool = False,
) -> object:
    """Persist admission before asking an injected runtime adapter to launch.

    The controller owns process launch and attempt reservations. A tick only
    records task admission; it never counts an unstarted model invocation.
    """
    run = store.read_run(run_id)
    selected = dispatchable(run, run.config, plan=plan, root=root, parallel_verified=parallel_verified)
    for task_id in selected:
        run = store.transition(run_id, run.version, {"type": "task_reserved", "task_id": task_id})
    if dispatch is not None:
        async with asyncio.TaskGroup() as group:
            for task_id in selected:
                group.create_task(dispatch(run_id, task_id))
    return store.read_run(run_id)
