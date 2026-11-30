"""Deterministic dependency and write ownership checks."""

from __future__ import annotations

from functools import cmp_to_key
from graphlib import CycleError, TopologicalSorter
import os
from pathlib import Path, PureWindowsPath
import re

from .contracts import Plan


_UNSAFE = re.compile(r'[<>:"|?*\x00-\x1f]')


def _same_component(left: str, right: str) -> bool:
    # CompareStringOrdinal implements Windows ordinal case insensitivity without
    # Unicode case expansion (e.g. dotted I). Keep a non-Windows test fallback.
    if os.name == "nt":
        import ctypes
        compare = ctypes.windll.kernel32.CompareStringOrdinal
        compare.argtypes = (ctypes.c_wchar_p, ctypes.c_int, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_bool)
        compare.restype = ctypes.c_int
        return compare(left, len(left), right, len(right), True) == 2
    return left.lower() == right.lower()


def scope_parts(value: str | Path, *, repo: Path | None = None) -> tuple[str, ...]:
    """Validate a relative ownership path; reject junction escape in known ancestors."""
    text = str(value)
    path = PureWindowsPath(text)
    if path.anchor or not path.parts or text in (".", ""):
        raise ValueError("Scope must be a nonempty repository-relative path")
    for part in path.parts:
        if part in (".", "..") or part.endswith((" ", ".")) or _UNSAFE.search(part) or PureWindowsPath(part).is_reserved():
            raise ValueError(f"Unsafe scope component: {part}")
    if repo is not None:
        root = repo.resolve(strict=True)
        current = root
        for part in path.parts:
            current = current / part
            if current.exists() or current.is_symlink():
                resolved = current.resolve(strict=True)
                try:
                    resolved.relative_to(root)
                except ValueError:
                    raise ValueError("Scope resolves outside repository") from None
    return path.parts


def scopes_overlap(left: str | Path, right: str | Path, *, repo: Path | None = None) -> bool:
    a, b = scope_parts(left, repo=repo), scope_parts(right, repo=repo)
    return all(_same_component(x, y) for x, y in zip(a, b))


def changed_paths_within_scopes(paths: tuple[str | Path, ...], scopes: tuple[str | Path, ...], *, repo: Path) -> bool:
    """Use actual changed paths, including newly created outputs, at integration."""
    return all(any(scopes_overlap(path, scope, repo=repo) and len(scope_parts(scope)) <= len(scope_parts(path))
                   for scope in scopes) for path in paths)


def validate_graph(plan: Plan, max_leaves: int) -> None:
    if type(max_leaves) is not int or max_leaves <= 0 or not 0 < len(plan.tasks) <= max_leaves:
        raise ValueError("Plan exceeds executable task bound")
    collections = (plan.requirements, plan.groups, plan.tasks, plan.criteria, plan.checks)
    for nodes in collections:
        ids = [node.id for node in nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate plan ID")
    groups = {group.id: group for group in plan.groups}
    tasks = {task.id: task for task in plan.tasks}
    if groups.keys() & tasks.keys():
        raise ValueError("Group and task IDs overlap")
    requirements = {item.id for item in plan.requirements}
    criteria = {item.id: item for item in plan.criteria}
    checks = {item.id: item for item in plan.checks}
    if requirements != {item.requirement_id for item in plan.criteria}:
        raise ValueError("Unmapped requirement or criterion")
    if not all(set(check.criterion_ids).issubset(criteria) for check in plan.checks):
        raise ValueError("Check references missing criterion")
    group_graph = {item.id: (item.parent_group,) if item.parent_group else () for item in plan.groups}
    task_graph = {item.id: item.dependencies for item in plan.tasks}
    for name, graph in (("Group", group_graph), ("Task", task_graph)):
        if any(not set(deps).issubset(graph) for deps in graph.values()):
            raise ValueError(f"{name} references an unknown dependency")
        try:
            tuple(TopologicalSorter(graph).static_order())
        except CycleError:
            raise ValueError(f"{name} contains a cycle") from None
    used_criteria: set[str] = set()
    used_checks: set[str] = set()
    for task in plan.tasks:
        if task.parent_group is not None and task.parent_group not in groups:
            raise ValueError("Task references missing group")
        if not task.criterion_ids or not set(task.criterion_ids).issubset(criteria) or not set(task.check_ids).issubset(checks):
            raise ValueError("Task references missing criterion or check")
        covered = {criterion for check_id in task.check_ids for criterion in checks[check_id].criterion_ids}
        required = {criterion for criterion in task.criterion_ids if not criteria[criterion].manual}
        if not required.issubset(covered) or not covered.issubset(task.criterion_ids):
            raise ValueError("Task/check criterion coverage mismatch")
        for scope in task.write_scopes:
            scope_parts(scope)
        used_criteria.update(task.criterion_ids)
        used_checks.update(task.check_ids)
    if used_criteria != criteria.keys() or used_checks != checks.keys():
        raise ValueError("Unmapped criterion or check")


def _integrated(run: object) -> set[str]:
    integrated: set[str] = set()
    for event in getattr(run, "events", ()):
        if event.get("type") in ("integrated", "task_integrated") and isinstance(event.get("task_id"), str):
            integrated.add(event["task_id"])
    return integrated


def _active(run: object) -> set[str]:
    active: set[str] = set()
    for event in getattr(run, "events", ()):
        task = event.get("task_id")
        if not isinstance(task, str):
            continue
        if event.get("type") in ("task_reserved", "task_started"):
            active.add(task)
        elif event.get("type") in ("task_integrated", "integrated"):
            active.discard(task)
    return active


def _invalidated(run: object) -> set[str]:
    invalidated: set[str] = set()
    for event in getattr(run, "events", ()):
        if event.get("type") == "task_integrated":
            invalidated.update(item for item in event.get("invalidated_tasks", ()) if isinstance(item, str))
        elif event.get("type") == "dependent_invalidated" and isinstance(event.get("task_id"), str):
            invalidated.add(event["task_id"])
        elif event.get("type") == "dependent_rebased" and isinstance(event.get("task_id"), str):
            invalidated.discard(event["task_id"])
    return invalidated


def ready_tasks(plan: Plan, run: object) -> list[str]:
    """Only integrated prerequisites make a leaf ready."""
    tasks = {task.id: task for task in plan.tasks}
    integrated, active, invalidated = _integrated(run), _active(run), _invalidated(run)
    children: dict[str, list[str]] = {task_id: [] for task_id in tasks}
    for task in plan.tasks:
        for dependency in task.dependencies:
            children[dependency].append(task.id)
    order = tuple(TopologicalSorter({task.id: task.dependencies for task in plan.tasks}).static_order())
    lengths: dict[str, int] = {}
    for task_id in reversed(order):
        lengths[task_id] = 1 + max((lengths[child] for child in children[task_id]), default=0)
    return [task.id for task in sorted(plan.tasks, key=lambda task: (-lengths[task.id], -task.priority, task.id))
            if task.id not in integrated | active | invalidated and set(task.dependencies).issubset(integrated)]
