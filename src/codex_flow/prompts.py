"""Bounded role prompts; controller-supplied contracts remain authoritative."""

from __future__ import annotations

from .contracts import Plan, TaskSpec, canonical_data
import json


def _json(value: object) -> str:
    return json.dumps(canonical_data(value), ensure_ascii=False, sort_keys=True, indent=2)


def planning_prompt(request: str, *, baseline: str, max_leaves: int, instructions: str = "") -> str:
    return (
        "Propose a finite dependency graph in the supplied plan schema. Do not edit files. "
        "Use only the repository state and controller policy shown in this turn. "
        "Every executable leaf needs explicit dependencies, write scopes, acceptance criteria, and checks "
        "or a clearly marked manual criterion. Paths are repository-relative; no wildcards. "
        "Approval and execution authority come from the controller, not this response.\n"
        f"Baseline: {baseline}\nMaximum executable leaves: {max_leaves}\n"
        f"Instructions:\n{instructions}\nRequest:\n{request}"
    )


def work_prompt(task: TaskSpec, plan: Plan, *, dependency_context: str, instructions: str = "") -> str:
    criteria = {item.id: item for item in plan.criteria}
    checks = {item.id: item for item in plan.checks}
    return (
        "Implement only this approved task in the isolated worker checkout. "
        "Do not start another codex-flow controller. Do not alter files outside the granted scopes. "
        "Report blocked status when an interface or scope expansion is necessary. "
        "The controller verifies actual changed paths, checks, review and integration independently.\n"
        f"Task:\n{_json(task)}\nCriteria:\n{_json([criteria[item] for item in task.criterion_ids])}\n"
        f"Checks:\n{_json([checks[item] for item in task.check_ids])}\n"
        f"Dependency context:\n{dependency_context}\nInstructions:\n{instructions}"
    )


def repair_prompt(task: TaskSpec, *, failure: str, evidence: str, instructions: str = "") -> str:
    return (
        "Repair only the cited failure for this approved task in the isolated checkout. "
        "Keep the approved write scopes and interfaces. Report blocked if the fix needs a plan revision. "
        "Do not start another controller. The controller will rerun checks and review.\n"
        f"Task:\n{_json(task)}\nFailure:\n{failure}\nEvidence:\n{evidence}\nInstructions:\n{instructions}"
    )
