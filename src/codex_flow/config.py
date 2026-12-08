from dataclasses import fields, replace
import os
import json
import tempfile
from pathlib import Path
import tomllib
from types import MappingProxyType

from .contracts import Budget, ConfigOrigin, ExecutionPolicy, ModelCandidate, RoleConfig, RunConfig, canonical_hash


_ROLES = ("exploration", "planning", "implementation", "repair", "review")
_TIERS = ("normal", "strong")
_SECTIONS = ("budget", "policy", "roles", "conversation")
_DEFAULT_MODELS = {
    "exploration": ("gpt-6.1-terra", "gpt-6-luna"),
    "planning": ("gpt-6.2-astra",),
    "implementation": ("gpt-6.2-sol",),
    "repair": ("gpt-6-luna",),
    "review": ("gpt-6-luna", "gpt-6.1-terra"),
}


def _read_toml(path: Path, *, required: bool = False) -> dict[str, object]:
    try:
        with path.open("rb") as stream:
            return tomllib.load(stream)
    except FileNotFoundError:
        if not required:
            return {}
        raise ValueError(f"Selected project configuration does not exist: {path}") from None
    except (OSError, ValueError):
        raise ValueError(f"Could not read TOML configuration at {path}") from None


def _table(value: object, valid_fields: tuple[str, ...], name: str) -> dict[str, object]:
    if not isinstance(value, dict) or not set(value).issubset(valid_fields):
        raise ValueError(f"{name} must be a table with supported fields")
    return value


def _pool(value: object, name: str) -> tuple[ModelCandidate, ...]:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be an array of exact model and effort pairs")
    candidates = []
    for item in value:
        entry = _table(item, ("model", "effort"), name)
        if not isinstance(entry.get("model"), str) or not isinstance(entry.get("effort"), str):
            raise ValueError(f"{name} requires a model and an effort for every entry")
        candidates.append(ModelCandidate(model=entry["model"], effort=entry["effort"]))
    if len(set(candidates)) != len(candidates):
        raise ValueError(f"{name} contains duplicate model and effort pairs")
    return tuple(candidates)


def _policy(previous: ExecutionPolicy, values: dict[str, object], *, project: bool) -> ExecutionPolicy:
    values = values.copy()
    if "allowed_tools" in values:
        tools = values["allowed_tools"]
        if not isinstance(tools, list) or any(
            not isinstance(tool, str) or not tool.strip() or "\x00" in tool for tool in tools
        ):
            raise ValueError("policy.allowed_tools must be an array of tool names")
        values["allowed_tools"] = tuple(sorted(set(tools)))
    policy = replace(previous, **values)
    if project and (
        (policy.allow_quick and not previous.allow_quick)
        or (policy.gemini_assistance and not previous.gemini_assistance)
        or not set(policy.allowed_tools).issubset(previous.allowed_tools)
    ):
        raise ValueError("Project configuration cannot widen execution policy")
    return policy


def codex_model_settings(home: Path) -> tuple[str, str, Path]:
    configured_home = os.environ.get("CODEX_HOME")
    codex_home = Path(configured_home).expanduser() if configured_home else home / ".codex"
    path = (codex_home / "config.toml").resolve()
    settings = _read_toml(path)
    model = settings.get("model")
    effort = settings.get("model_reasoning_effort")
    return (model if isinstance(model, str) else "",
            effort if isinstance(effort, str) else "", path)


def load_config(repo: Path, overrides: dict[str, object]) -> RunConfig:
    """Resolve a fresh configuration revision from defaults, global, project, and CLI settings."""
    repo = repo.resolve()
    home = Path.home().resolve()
    global_path = home / ".codex-flow" / "config.toml"
    cli = _table(overrides, (*_SECTIONS, "project_config"), "CLI overrides").copy()
    project_path = repo / ".codex-flow.toml"
    selected = cli.pop("project_config", None)
    if selected is not None:
        if not isinstance(selected, (str, Path)) or not str(selected).strip():
            raise ValueError("project_config must identify a TOML file")
        project_path = (repo / Path(selected).expanduser()).resolve()

    budget = Budget()
    policy = ExecutionPolicy(gemini_assistance=True, gemini_model="gemini-4-hydrogen-medium")
    roles = {}
    for role, models in _DEFAULT_MODELS.items():
        pool = tuple(ModelCandidate(model, "medium") for model in models)
        roles[role] = RoleConfig(normal=pool, strong=pool)
    conversation = ModelCandidate("gpt-6-sol", "medium")
    budget_fields = tuple(field.name for field in fields(Budget))
    policy_fields = tuple(field.name for field in fields(ExecutionPolicy))
    origins: dict[str, ConfigOrigin] = {
        **{f"budget.{name}": "default" for name in budget_fields},
        **{f"policy.{name}": "default" for name in policy_fields},
        **{f"roles.{role}.normal": "default" for role in _ROLES},
        **{f"roles.{role}.strong": "default" for role in _ROLES},
        "conversation": "default",
    }
    layers: tuple[tuple[dict[str, object], ConfigOrigin, bool], ...] = (
        (_read_toml(global_path), global_path, False),
        (_read_toml(project_path, required=selected is not None), project_path, True),
        (cli, "cli", False),
    )
    for data, origin, project in layers:
        settings = _table(data, _SECTIONS, "Configuration")
        if "conversation" in settings:
            conversation, = _pool([settings["conversation"]], "conversation")
            if conversation.model.startswith("-"):
                raise ValueError("conversation requires an exact model ID")
            origins["conversation"] = origin
        budget_values = _table(settings.get("budget", {}), budget_fields, "budget")
        budget = replace(budget, **budget_values)
        origins.update((f"budget.{name}", origin) for name in budget_values)

        policy_values = _table(settings.get("policy", {}), policy_fields, "policy")
        policy = _policy(policy, policy_values, project=project)
        origins.update((f"policy.{name}", origin) for name in policy_values)

        role_values = _table(settings.get("roles", {}), _ROLES, "roles")
        for role, value in role_values.items():
            name = f"roles.{role}"
            pools = _table(value, _TIERS, name)
            roles[role] = replace(roles[role], **{tier: _pool(pool, f"{name}.{tier}") for tier, pool in pools.items()})
            origins.update((f"{name}.{tier}", origin) for tier in pools)

    revision_hash = canonical_hash({
        "repo": repo,
        "budget": budget,
        "policy": policy,
        "roles": roles,
        "conversation": conversation,
        "origins": origins,
        "selected_project_config": project_path if selected is not None else None,
    })
    return RunConfig(repo, budget, policy, MappingProxyType(roles), MappingProxyType(origins), revision_hash, conversation)


def save_model_defaults(changes, hybrid=None) -> Path:
    """Atomically save user model preferences, preserving other configuration values."""
    path = Path.home() / ".codex-flow" / "config.toml"
    data = _read_toml(path)
    # Work on parsed data only; never write until the complete batch is valid.
    for change in changes:
        role, tier = change["role"], change["tier"]
        if role not in (*_ROLES, "conversation") or tier not in _TIERS:
            raise ValueError("Choose a supported model stage and tier")
        candidate, = _pool([{"model": change["model"], "effort": change["effort"]}], "model default")
        if candidate.model.startswith("-") or (role == "conversation" and tier != "normal"):
            raise ValueError("Choose a supported exact model default")
        pair = {"model": candidate.model, "effort": candidate.effort}
        if role == "conversation":
            data[role] = pair
        else:
            pool = change.get("pool", [pair])
            parsed = _pool(pool, "model default pool")
            if not parsed or parsed[0] != candidate or any(item.model.startswith("-") for item in parsed):
                raise ValueError("Invalid model default pool")
            data.setdefault("roles", {}).setdefault(role, {})[tier] = pool
    if hybrid is not None:
        if set(hybrid) != {"gemini_assistance", "gemini_model"}:
            raise ValueError("Invalid Gemini settings")
        ExecutionPolicy(**hybrid)
        data.setdefault("policy", {}).update(hybrid)

    def value(item):
        if isinstance(item, dict):
            return "{ " + ", ".join(f"{json.dumps(key)} = {value(val)}" for key, val in item.items()) + " }"
        if isinstance(item, list):
            return "[" + ", ".join(value(val) for val in item) + "]"
        if type(item) in (str, bool, int):
            return json.dumps(item, ensure_ascii=False)
        raise ValueError("Unsupported configuration value")

    content = "\n".join(f"{json.dumps(key)} = {value(item)}" for key, item in data.items()) + "\n"
    tomllib.loads(content)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".model-defaults-", suffix=".toml", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def default_runtime_root() -> Path:
    """Private state lives below the ordinary user configuration directory."""
    return Path(os.environ.get("CODEX_FLOW_RUNTIME_ROOT", str(Path.home() / ".codex-flow" / "state")))


def prepare_default_runtime_root() -> Path:
    """Create only the ordinary default config parent; private storage creates state."""
    root = default_runtime_root()
    if "CODEX_FLOW_RUNTIME_ROOT" not in os.environ:
        from .workspace import _safe_path
        parent = _safe_path(root.parent)
        parent.mkdir(exist_ok=True)
    return root
