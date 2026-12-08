import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from graphlib import CycleError, TopologicalSorter
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
import re
from typing import Literal


Risk = Literal["low", "medium", "high"]
CandidateStatus = Literal["unverified", "available", "unavailable"]
RoutingTier = Literal["normal", "strong"]
ConfigOrigin = Path | Literal["default", "cli"]

_PLAN_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]*")
_ENVIRONMENT_NAME = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_UNSAFE_WINDOWS_CHARACTERS = re.compile(r'[<>:"|?*\x00-\x1f]')


@dataclass(frozen=True, slots=True)
class Budget:
    max_repairs_per_task: int = 3
    max_repairs_per_run: int = 8
    max_model_calls: int = 80
    model_timeout_seconds: int = 1800
    check_timeout_seconds: int = 600
    max_executable_tasks: int = 200
    max_graph_nodes: int = 1000
    max_model_processes: int = 2

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"budget.{field.name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class ExecutionPolicy:
    provider: Literal["openai"] = "openai"
    auth_mode: Literal["chatgpt"] = "chatgpt"
    allow_quick: bool = False
    allowed_tools: tuple[str, ...] = ()
    gemini_assistance: bool = False
    gemini_model: str = ""

    def __post_init__(self) -> None:
        if self.provider != "openai" or self.auth_mode != "chatgpt":
            raise ValueError("Execution requires the OpenAI provider and CLI-managed ChatGPT authentication")
        if not isinstance(self.allow_quick, bool):
            raise ValueError("policy.allow_quick must be a boolean")
        if not isinstance(self.gemini_assistance, bool):
            raise ValueError("policy.gemini_assistance must be a boolean")
        if not isinstance(self.gemini_model, str):
            raise ValueError("policy.gemini_model must be a string")
        if self.gemini_model:
            if (
                not self.gemini_model.startswith("gemini-")
                or len(self.gemini_model) <= len("gemini-")
                or any(char.isspace() or ord(char) < 32 for char in self.gemini_model)
            ):
                raise ValueError("policy.gemini_model must be a valid Gemini model identifier")
        elif self.gemini_assistance:
            raise ValueError("policy.gemini_model is required when policy.gemini_assistance is enabled")


@dataclass(frozen=True, slots=True)
class ModelCandidate:
    model: str
    effort: str
    status: CandidateStatus = "unverified"
    evidence: str | None = None

    def __post_init__(self) -> None:
        for field, value in (("model", self.model), ("effort", self.effort)):
            if not isinstance(value, str) or not value or any(char.isspace() or ord(char) < 32 for char in value):
                raise ValueError(f"A routing candidate requires an exact {field}")
        if self.status not in ("unverified", "available", "unavailable"):
            raise ValueError("Unknown model candidate status")
        if self.status != "unverified" and (not isinstance(self.evidence, str) or not self.evidence.strip()):
            raise ValueError("A verified capability status needs evidence")


@dataclass(frozen=True, slots=True)
class RoleConfig:
    normal: tuple[ModelCandidate, ...] = ()
    strong: tuple[ModelCandidate, ...] = ()


@dataclass(frozen=True, slots=True)
class CapabilityReport:
    cli_version: str | None = None
    provider: str | None = None
    auth_mode: str | None = None
    candidates: tuple[ModelCandidate, ...] = ()
    failure: str | None = None
    config_revision_hash: str | None = None
    launcher: "Launcher | None" = None
    catalog_pairs: tuple[tuple[str, str], ...] = ()
    disabled_features: tuple[str, ...] = ()
    disabled_mcp_servers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        pairs = {(candidate.model, candidate.effort) for candidate in self.candidates}
        if len(pairs) != len(self.candidates):
            raise ValueError("Capability evidence must identify each model and effort pair once")


@dataclass(frozen=True, slots=True)
class ModelSelection:
    role: str
    rule: RoutingTier
    candidate: ModelCandidate | None
    reason: str
    cli_version: str | None
    provider: str | None
    auth_mode: str | None
    config_revision_hash: str


@dataclass(frozen=True, slots=True)
class Launcher:
    executable: Path
    sha256: str
    version: str


@dataclass(frozen=True, slots=True)
class ProcessIdentity:
    pid: int
    # Windows FILETIME from the process handle. Never use a PID alone for recovery.
    creation_filetime: int | None
    job_name: str | None = None


@dataclass(frozen=True, slots=True)
class AttemptResult:
    attempt_id: str
    exit_code: int | None
    outcome: Literal["completed", "failed", "cancelled"]
    error: str | None = None
    identity: ProcessIdentity | None = None
    stdout_path: Path | None = None
    stderr_path: Path | None = None
    session_id: str | None = None
    output: dict[str, object] | None = None
    validation_error: str | None = None


@dataclass(frozen=True, slots=True)
class AttemptSpec:
    attempt_id: str
    selection: ModelSelection
    launcher: Launcher
    cwd: Path
    artifact_dir: Path
    timeout_s: int
    expected_session_id: str | None = None
    required_tools: tuple[str, ...] = ()
    compatibility_probe: bool = False


@dataclass(frozen=True, slots=True)
class ContextBundle:
    prompt: str = field(repr=False)
    config: "RunConfig"
    # Transient inputs; persist only the controller-generated attempt spec.
    env: Mapping[str, str] = field(repr=False)
    cancel_event: "asyncio.Event | None" = field(default=None, repr=False)
    on_spawn: "object | None" = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class RunConfig:
    repo: Path
    budget: Budget
    policy: ExecutionPolicy
    roles: Mapping[str, RoleConfig]
    origins: Mapping[str, ConfigOrigin]
    revision_hash: str
    conversation: ModelCandidate | None = None

    @property
    def initial_model_processes(self) -> int:
        return 1


@dataclass(frozen=True, slots=True)
class ApprovalInputs:
    baseline_fingerprint: str
    policy_hash: str
    check_registry_hash: str
    routing_pools_hash: str
    instruction_manifest_hash: str
    skill_manifest_hash: str
    config_revision_hash: str

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Approval requires {field.name}")


@dataclass(frozen=True, slots=True)
class Requirement:
    id: str
    description: str


@dataclass(frozen=True, slots=True)
class TaskGroup:
    id: str
    parent_group: str | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class TaskSpec:
    id: str
    description: str
    parent_group: str | None = None
    dependencies: tuple[str, ...] = ()
    write_scopes: tuple[Path, ...] = ()
    interface_contracts: tuple[str, ...] = ()
    criterion_ids: tuple[str, ...] = ()
    check_ids: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()
    risk: Risk = "low"
    priority: int = 0
    routing_hint: str = ""


@dataclass(frozen=True, slots=True)
class Criterion:
    id: str
    requirement_id: str
    description: str
    manual: bool = False


@dataclass(frozen=True, slots=True)
class CheckSpec:
    id: str
    argv: tuple[str, ...]
    cwd: Path
    timeout_seconds: int
    criterion_ids: tuple[str, ...]
    resources: tuple[str, ...] = ()
    replay_safe: bool = False
    environment: tuple[str, ...] = ()
    provisioning: str = ""


@dataclass(frozen=True, slots=True)
class Plan:
    version: int
    requirements: tuple[Requirement, ...]
    groups: tuple[TaskGroup, ...]
    tasks: tuple[TaskSpec, ...]
    criteria: tuple[Criterion, ...]
    checks: tuple[CheckSpec, ...]


def canonical_data(value: object) -> object:
    """Convert contract records to JSON values, using explicit portable paths."""
    if isinstance(value, ContextBundle):
        raise ValueError("Transient stage context cannot be persisted as a process spec")
    if isinstance(value, Path):
        return value.as_posix()
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: canonical_data(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {key: canonical_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [canonical_data(item) for item in value]
    return value


def canonical_hash(value: object) -> str:
    payload = json.dumps(canonical_data(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode("utf-8")).hexdigest()


def plan_hash(plan: Plan, inputs: ApprovalInputs) -> str:
    return canonical_hash({"plan": plan, "approval_inputs": inputs})


def _text(value: object, name: str, *, optional: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value or (not optional and not value.strip()):
        raise ValueError(f"{name} must be a string" if optional else f"{name} must be a nonblank string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{name} must be valid UTF-8 text") from None
    return value


def _id(value: object, name: str) -> str:
    text = _text(value, name)
    if not _PLAN_ID.fullmatch(text):
        raise ValueError(f"{name} must be a plan-local ID")
    return text


def _boolean(value: object, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be a boolean")
    return value


def _integer(value: object, name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer")
    return value


def _list(value: object, name: str) -> list[object]:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be an array")
    return value


def _strings(value: object, name: str, *, ids: bool = False) -> tuple[str, ...]:
    parse = _id if ids else _text
    values = [parse(item, name) for item in _list(value, name)]
    if len(set(values)) != len(values):
        raise ValueError(f"{name} contains duplicate entries")
    return tuple(sorted(values))


def _object(value: object, name: str, allowed: Iterable[str]) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    if not set(value).issubset(allowed):
        raise ValueError(f"{name} has unknown fields")
    return value


def _path(value: object, name: str, repo: Path) -> Path:
    text = _text(value, name)
    windows_path = PureWindowsPath(text)
    if windows_path.anchor:
        raise ValueError(f"{name} must be repository-relative")
    for part in windows_path.parts:
        if (
            part == ".." or part.endswith((" ", ".")) or
            _UNSAFE_WINDOWS_CHARACTERS.search(part) or PureWindowsPath(part).is_reserved()
        ):
            raise ValueError(f"{name} contains an unsafe Windows path component")
    relative = Path(*windows_path.parts)
    try:
        resolved = (repo / relative).resolve()
    except (OSError, RuntimeError, ValueError):
        raise ValueError(f"{name} cannot be resolved") from None
    # The filesystem supplies canonical spelling for existing components.
    # WindowsPath comparisons apply Python lowercasing, which can equate distinct names.
    root_length = len(repo.parts)
    if resolved.parts[:root_length] != repo.parts:
        raise ValueError(f"{name} resolves outside the repository")
    relative = Path(*resolved.parts[root_length:])
    _text(relative.as_posix(), name)
    return relative


def _parent_group(data: dict[str, object]) -> str | None:
    value = data.get("parent_group")
    return None if value is None else _id(value, "parent_group")


def _task(value: object, config: RunConfig) -> TaskSpec:
    data = _object(value, "task", (field.name for field in fields(TaskSpec)))
    paths = (_path(path, "write_scopes", config.repo) for path in _list(data.get("write_scopes", []), "write_scopes"))
    scopes = {path.as_posix(): path for path in paths}
    tools = _strings(data.get("tools", []), "tools")
    if not set(tools).issubset(config.policy.allowed_tools):
        raise ValueError("Task requests tools outside the execution policy")
    risk = data.get("risk", "low")
    if risk not in ("low", "medium", "high"):
        raise ValueError("Task risk must be low, medium or high")
    return TaskSpec(
        id=_id(data.get("id"), "task.id"),
        description=_text(data.get("description"), "task.description"),
        parent_group=_parent_group(data),
        dependencies=_strings(data.get("dependencies", []), "dependencies", ids=True),
        write_scopes=tuple(scopes[name] for name in sorted(scopes)),
        interface_contracts=_strings(data.get("interface_contracts", []), "interface_contracts"),
        criterion_ids=_strings(data.get("criterion_ids", []), "criterion_ids", ids=True),
        check_ids=_strings(data.get("check_ids", []), "check_ids", ids=True),
        skills=_strings(data.get("skills", []), "skills"),
        tools=tools,
        resources=_strings(data.get("resources", []), "resources"),
        risk=risk,
        priority=_integer(data.get("priority", 0), "priority"),
        routing_hint=_text(data.get("routing_hint", ""), "routing_hint", optional=True),
    )


def _check(value: object, config: RunConfig) -> CheckSpec:
    data = _object(value, "check", (field.name for field in fields(CheckSpec)))
    argv = tuple(_text(arg, "argv", optional=True) for arg in _list(data.get("argv"), "argv"))
    if not argv or not argv[0].strip():
        raise ValueError("A check needs an executable as its first argv entry")
    timeout = _integer(data.get("timeout_seconds", config.budget.check_timeout_seconds), "timeout_seconds")
    if not 0 < timeout <= config.budget.check_timeout_seconds:
        raise ValueError("Check timeout exceeds the allowed range")
    environment = _strings(data.get("environment", []), "environment")
    if any(not _ENVIRONMENT_NAME.fullmatch(name) for name in environment):
        raise ValueError("Check environment entries must be variable names")
    criterion_ids = _strings(data.get("criterion_ids"), "criterion_ids", ids=True)
    if not criterion_ids:
        raise ValueError("A check needs at least one criterion")
    return CheckSpec(
        id=_id(data.get("id"), "check.id"),
        argv=argv,
        cwd=_path(data.get("cwd", "."), "cwd", config.repo),
        timeout_seconds=timeout,
        criterion_ids=criterion_ids,
        resources=_strings(data.get("resources", []), "resources"),
        replay_safe=_boolean(data.get("replay_safe", False), "replay_safe"),
        environment=environment,
        provisioning=_text(data.get("provisioning", ""), "provisioning", optional=True),
    )


def _requirement(value: object) -> Requirement:
    data = _object(value, "requirement", ("id", "description"))
    return Requirement(_id(data.get("id"), "requirement.id"), _text(data.get("description"), "requirement.description"))


def _group(value: object) -> TaskGroup:
    data = _object(value, "group", ("id", "parent_group", "description"))
    return TaskGroup(
        _id(data.get("id"), "group.id"), _parent_group(data),
        _text(data.get("description", ""), "group.description", optional=True),
    )


def _criterion(value: object) -> Criterion:
    data = _object(value, "criterion", ("id", "requirement_id", "description", "manual"))
    return Criterion(
        _id(data.get("id"), "criterion.id"), _id(data.get("requirement_id"), "requirement_id"),
        _text(data.get("description"), "criterion.description"), _boolean(data.get("manual", False), "manual"),
    )


def _acyclic(graph: dict[str, tuple[str, ...]], name: str) -> None:
    for dependencies in graph.values():
        if not set(dependencies).issubset(graph):
            raise ValueError(f"{name} references an unknown ID")
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError:
        raise ValueError(f"{name} contains a cycle") from None


def _check_references(plan: Plan) -> None:
    node_ids = [node.id for node in (*plan.groups, *plan.tasks)]
    requirements = {requirement.id for requirement in plan.requirements}
    criteria = {criterion.id: criterion for criterion in plan.criteria}
    checks = {check.id: check for check in plan.checks}
    if (
        len(set(node_ids)) != len(node_ids) or len(requirements) != len(plan.requirements) or
        len(criteria) != len(plan.criteria) or len(checks) != len(plan.checks)
    ):
        raise ValueError("Plan contains duplicate IDs")
    if requirements != {criterion.requirement_id for criterion in plan.criteria}:
        raise ValueError("Requirements and criteria must have matching references")
    _acyclic({group.id: (group.parent_group,) if group.parent_group else () for group in plan.groups}, "Group hierarchy")
    _acyclic({task.id: task.dependencies for task in plan.tasks}, "Task dependencies")
    group_ids = {group.id for group in plan.groups}
    used_criteria: set[str] = set()
    used_checks: set[str] = set()
    for task in plan.tasks:
        if task.parent_group is not None and task.parent_group not in group_ids:
            raise ValueError("Task references an unknown group")
        if not task.criterion_ids or not set(task.criterion_ids).issubset(criteria):
            raise ValueError("Task needs valid criteria")
        if not set(task.check_ids).issubset(checks):
            raise ValueError("Task references an unknown check")
        covered = {criterion_id for check_id in task.check_ids for criterion_id in checks[check_id].criterion_ids}
        required = {criterion_id for criterion_id in task.criterion_ids if not criteria[criterion_id].manual}
        if not required.issubset(covered) or not covered.issubset(task.criterion_ids):
            raise ValueError("Task criteria and check coverage must agree")
        used_criteria.update(task.criterion_ids)
        used_checks.update(task.check_ids)
    if used_criteria != criteria.keys() or used_checks != checks.keys():
        raise ValueError("Plan contains unreferenced criteria or checks")


def parse_plan(payload: dict[str, object], config: RunConfig) -> Plan:
    data = _object(payload, "plan", ("version", "requirements", "groups", "tasks", "criteria", "checks", "display"))
    if _integer(data.get("version"), "version") != 1:
        raise ValueError("Unsupported plan version")
    task_data = _list(data.get("tasks"), "tasks")
    group_data = _list(data.get("groups", []), "groups")
    if not 0 < len(task_data) <= config.budget.max_executable_tasks:
        raise ValueError("Plan exceeds the executable task bounds")
    if len(task_data) + len(group_data) > config.budget.max_graph_nodes:
        raise ValueError("Plan exceeds the total graph node cap")

    plan = Plan(
        version=1,
        requirements=tuple(sorted(map(_requirement, _list(data.get("requirements"), "requirements")), key=lambda item: item.id)),
        groups=tuple(sorted(map(_group, group_data), key=lambda item: item.id)),
        tasks=tuple(sorted((_task(item, config) for item in task_data), key=lambda item: item.id)),
        criteria=tuple(sorted(map(_criterion, _list(data.get("criteria"), "criteria")), key=lambda item: item.id)),
        checks=tuple(sorted((_check(item, config) for item in _list(data.get("checks", []), "checks")), key=lambda item: item.id)),
    )
    _check_references(plan)
    return plan


@dataclass(frozen=True, slots=True)
class RunRecord:
    run_id: str
    config: RunConfig
    request_ref: str
    version: int
    model_calls: int
    repair_calls: int
    created_at: str
    updated_at: str
    events: tuple[dict[str, object], ...] = ()


@dataclass(frozen=True, slots=True)
class ControlRequest:
    request_id: str
    run_id: str
    action: Literal['pause', 'cancel']
    requested_at: str
    observed_at: str | None = None
    applied_at: str | None = None
