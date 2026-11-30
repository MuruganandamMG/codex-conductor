"""One local embedded Codex exec turn with bounded transport and verified output."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import re
from uuid import UUID

from .capabilities import (Unavailable, file_digest, local_inventory, metadata, pin_credential_store, server_names,
                           stage_environment, verify_launcher, verify_login, worker_controls)
from .contracts import AttemptResult, AttemptSpec, ContextBundle, parse_plan
from .process import run_process


_SCHEMAS = Path(__file__).with_name("schemas")
_TYPE = {"integer": int, "string": str, "null": type(None), "array": list, "object": dict, "boolean": bool}


def _json(text):
    def object_pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate JSON key")
        return result
    def invalid(_):
        raise ValueError("nonfinite JSON number")
    return json.loads(text, object_pairs_hook=object_pairs, parse_constant=invalid)


def _valid(value, schema):
    # Validate only the small vocabulary used by our shipped contracts. Fail
    # closed if a future schema introduces a keyword the validator cannot check.
    supported = {"type", "enum", "items", "required", "properties", "additionalProperties"}
    types = schema["type"]
    if not set(schema) <= supported or type(value) not in (
            _TYPE[t] for t in (types if isinstance(types, list) else [types])):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    if isinstance(value, dict):
        return (schema["additionalProperties"] is False and set(value) == set(schema["required"])
                and all(_valid(item, schema["properties"][k]) for k, item in value.items()))
    if isinstance(value, list):
        return all(_valid(item, schema["items"]) for item in value)
    return True


def _uuid(text):
    try:
        return isinstance(text, str) and str(UUID(text)) == text
    except ValueError:
        return False


def _stage_error(event):
    info = event.get("error", event)
    if not isinstance(info, dict):
        return "turn-failed"
    text = str(info.get("code", "")) + " " + str(info.get("message", ""))
    text = text.lower()
    if any(s in text for s in ("usage_limit_reached", "insufficient_quota", "usage limit", "quota exceeded")):
        return "quota-exhausted"
    if any(s in text for s in ("unauthorized", "authentication", "token_expired", "401 ")):
        return "subscription-auth-required"
    if any(s in text for s in ("model_not_found", "unsupported_model", "not supported when using codex with a chatgpt account")):
        return "unsupported-model"
    if any(s in text for s in ("rate_limit_exceeded", "rate limit reached", "too many requests")):
        return "rate-limited"
    return "turn-failed"


def _parse_events(path, expected_session):
    session = None
    started = terminal = False
    final = None
    with path.open("rb") as stream:
        for line in stream:
            try:
                if not line.endswith(b"\n"):
                    raise ValueError
                event = _json(line.decode("utf-8"))
                if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                    raise ValueError
            except (ValueError, RecursionError):
                raise Unavailable("invalid-jsonl") from None
            kind = event["type"]
            if kind == "thread.started":
                if session or not _uuid(event.get("thread_id")):
                    raise Unavailable("invalid-session")
                session = event["thread_id"]
                if expected_session and expected_session != session:
                    raise Unavailable("session-mismatch")
            elif kind == "turn.started":
                if not session or started:
                    raise Unavailable("unexpected-terminal")
                started = True
            elif kind in {"error", "turn.failed"}:
                raise Unavailable(_stage_error(event))
            elif kind == "turn.completed":
                if not started or terminal:
                    raise Unavailable("unexpected-terminal")
                terminal = True
            elif kind in {"item.started", "item.updated", "item.completed"}:
                if not started or terminal or not isinstance(event.get("item"), dict):
                    raise Unavailable("invalid-jsonl")
                item = event["item"]
                if kind == "item.completed" and item.get("type") == "agent_message":
                    final = item.get("text")
            elif (kind.startswith(("turn.", "thread.")) or "error" in event or event.get("terminal")
                  or re.search(r"(?:error|fail|cancel|abort|finish|complet|terminat|ended|done|fatal|success)", kind, re.I)
                  or str(event.get("status", "")).lower() in {"failed", "completed", "cancelled", "aborted", "done"}
                  or not (re.search(r"(?:info|notice|progress|debug|trace|metric|usage|heartbeat|warn|delta)", kind, re.I)
                          or event.get("level") in ("info", "debug", "trace", "warning"))):
                raise Unavailable("unexpected-terminal")
            # Other informational events remain in the original stream.
    if not terminal:
        raise Unavailable("missing-terminal")
    if not isinstance(final, str) or not final.strip():
        raise Unavailable("missing-output")
    return session, final


def _validate_spec(spec, context):
    choice = spec.selection
    if not _uuid(spec.attempt_id):
        raise Unavailable("invalid-attempt")
    if spec.expected_session_id is not None and (not _uuid(spec.expected_session_id) or choice.role == "review"):
        raise Unavailable("invalid-session")
    if not 0 < spec.timeout_s <= context.config.budget.model_timeout_seconds:
        raise Unavailable("invalid-timeout")
    pool = context.config.roles.get(choice.role)
    candidate = choice.candidate
    if (pool is None or choice.rule not in {"normal", "strong"} or candidate is None
            or (choice.provider, choice.auth_mode) != ("openai", "chatgpt")
            or choice.cli_version != spec.launcher.version or choice.config_revision_hash != context.config.revision_hash
            or candidate.status not in ({"available", "unverified"} if spec.compatibility_probe else {"available"})
            or candidate.model.startswith("-")
            or not any((c.model, c.effort) == (candidate.model, candidate.effort) for c in getattr(pool, choice.rule))):
        raise Unavailable("selection-mismatch")
    if not (set(spec.required_tools) <= {"shell"} and set(spec.required_tools) <= set(context.config.policy.allowed_tools)):
        raise Unavailable("required-capability-unavailable")
    if (not spec.cwd.is_absolute() or not spec.cwd.is_dir() or not spec.artifact_dir.is_absolute()
            or spec.artifact_dir.resolve().is_relative_to(spec.cwd.resolve())):
        raise Unavailable("invalid-workspace")


def _verify_controls(config, common, sandbox, model, effort):
    required = {"model": model, "model_reasoning_effort": effort, "model_provider": "openai",
                "sandbox_mode": sandbox, "approval_policy": "never", "approvals_reviewer": "user",
                "web_search": "disabled", "allow_login_shell": False, "notify": []}
    features = config.get("features", {})
    write = config.get("sandbox_workspace_write") or {}
    if (any(config.get(key) != value for key, value in required.items())
            or not isinstance(features, dict)
            or any(features.get(common[i + 1]) is not False for i, arg in enumerate(common) if arg == "--disable")
            or not isinstance(config.get("agents"), dict) or config["agents"].get("enabled") is not False
            or not isinstance(write, dict) or write.get("writable_roots") != [] or write.get("network_access") is not False
            or write.get("exclude_tmpdir_env_var") is not True or write.get("exclude_slash_tmp") is not True):
        raise Unavailable("worker-controls-unverified")
    for entry in config.get("mcp_servers", {}).values():
        if not isinstance(entry, dict) or entry.get("enabled") is not False:
            raise Unavailable("worker-controls-unverified")


async def _prepare(spec, context):
    choice = spec.selection
    candidate = choice.candidate
    env = stage_environment(context.env)
    env["CODEX_FLOW_WORKER"] = "1"
    servers = local_inventory(spec.cwd, env)
    await verify_launcher(spec.launcher, spec.cwd, env, context.cancel_event)
    writable = choice.role in {"implementation", "repair"}
    sandbox = "workspace-write" if writable else "read-only"
    for _ in range(2):
        common = worker_controls(servers, shell="shell" in spec.required_tools)
        for key, value in (("model", candidate.model), ("model_reasoning_effort", candidate.effort),
                           ("model_provider", "openai"), ("sandbox_mode", sandbox)):
            common.extend(("-c", key + "=" + json.dumps(value, ensure_ascii=False)))
        prefix = [str(spec.launcher.executable), *common]
        effective, _ = await metadata(prefix, spec.cwd, env, cancel_event=context.cancel_event)
        extra = server_names(effective) - servers
        if not extra:
            _verify_controls(effective, common, sandbox, candidate.model, candidate.effort)
            break
        servers.update(extra)
    else:
        raise Unavailable("worker-controls-unverified")
    prefix = pin_credential_store(prefix, effective)
    await verify_login(prefix, spec.cwd, env, context.cancel_event)
    if file_digest(spec.launcher.executable) != spec.launcher.sha256:
        raise Unavailable("launcher-changed")
    name = {"planning": "plan", "review": "review"}.get(choice.role, "worker")
    schema_path = _SCHEMAS / (name + ".json")
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    argv = [*prefix, "exec", "--cd", str(spec.cwd), "--sandbox", sandbox, "--model", candidate.model,
            "--json", "--ephemeral", "--output-schema", str(schema_path)]
    if spec.expected_session_id is not None:
        argv.extend(("resume", spec.expected_session_id))
    argv.append("-")
    return argv, env, name, schema


def _read_result(result, spec, context, name, schema):
    result = replace(result, attempt_id=spec.attempt_id)
    if result.error and result.error != "nonzero-exit":
        return result
    try:
        session, final = _parse_events(result.stdout_path, spec.expected_session_id)
        if result.error:
            return result
        output = _json(final)
        if not _valid(output, schema):
            raise Unavailable("invalid-output")
        if name == "plan":
            parse_plan(output, context.config)
        elif name == "worker":
            if not output["summary"].strip():
                raise Unavailable("invalid-output")
            if output["status"] == "blocked":
                return replace(result, session_id=session, output=output, outcome="failed", error="stage-blocked")
        return replace(result, session_id=session, output=output)
    except Unavailable as error:
        category = str(error)
        if result.error and category not in {"quota-exhausted", "subscription-auth-required", "turn-failed",
                                             "unsupported-model", "rate-limited"}:
            category = result.error
    except (ValueError, RecursionError):
        category = "invalid-output"
    except OSError:
        category = "artifact-io"
    return replace(result, outcome="failed", error=category)


async def run_stage(spec: AttemptSpec, context: ContextBundle) -> AttemptResult:
    try:
        _validate_spec(spec, context)
        deadline = asyncio.get_running_loop().time() + spec.timeout_s
        async with asyncio.timeout_at(deadline):
            argv, env, name, schema = await _prepare(spec, context)
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError
        # The owned runner enforces the remaining deadline and retains the
        # process identity and partial logs even on an execution timeout.
        result = await run_process(argv, spec.cwd, context.prompt, remaining, spec.artifact_dir,
                                   env=env, cancel_event=context.cancel_event)
        return _read_result(result, spec, context, name, schema)
    except Unavailable as error:
        category = str(error)
    except TimeoutError:
        category = "timeout"
    except OSError:
        category = "artifact-io"
    return AttemptResult(spec.attempt_id, None, "cancelled" if category == "cancelled" else "failed", category)
