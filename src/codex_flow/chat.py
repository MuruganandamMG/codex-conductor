"""Noninteractive read-only Codex chat and intent classification."""

import asyncio
import json
import os
from pathlib import Path
from uuid import UUID

from .capabilities import (
    Unavailable,
    discover_launcher,
    file_digest,
    local_inventory,
    metadata,
    pin_credential_store,
    server_names,
    stage_environment,
    verify_launcher,
    verify_login,
    worker_controls,
)
from .codex import _ModelRerouted, _SCHEMAS, _json, _parse_event_stream, _valid, _verify_controls, preview_telemetry
from .process import private_capture

CHAT_TIMEOUT_SECONDS = 120
_MAX_HISTORY_TURNS = 12
_MAX_HISTORY_ITEM_CHARS = 4096
_MAX_HISTORY_TOTAL_CHARS = 32768


def _guard_worker():
    if os.environ.get("CODEX_FLOW_WORKER") or os.environ.get("CODEX_FLOW_WORKER_RUN_ID"):
        raise ValueError("Workers cannot open Codex chat")


def _bound_history(history):
    entries = list(history or ())[-_MAX_HISTORY_TURNS:]
    bounded = []
    total = 0
    for item in reversed(entries):
        if not isinstance(item, dict):
            raise ValueError("History entries must be mappings")
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            raise ValueError("History entries require role ('user'|'assistant') and string content")
        text = content[:_MAX_HISTORY_ITEM_CHARS]
        if total + len(text) > _MAX_HISTORY_TOTAL_CHARS:
            remaining = _MAX_HISTORY_TOTAL_CHARS - total
            if remaining > 0:
                bounded.append({"role": role, "content": text[:remaining]})
            break
        bounded.append({"role": role, "content": text})
        total += len(text)
    bounded.reverse()
    return bounded


def _chat_prompt(prompt, history, *, context_summary="", pinned_context=()):
    lines = [
        "You are in read-only repository inspection and intent-classification mode.",
        "Do not edit files, apply patches, or execute mutating commands.",
        "Return JSON matching the output schema with version=1, intent, message, and request:",
        '- intent="answer": For questions, explanations, or read-only inspection requests. '
        'Inspect the repository if needed, answer inline in "message", and set "request" to "".',
        '- intent="change": For requests to modify code, fix bugs, add features, or refactor. '
        'Do NOT implement the change; briefly state what will be planned in "message" and '
        'summarize the requested change in "request".',
        '- intent="clarify": For ambiguous requests where the goal or target is unclear. '
        'Ask a concise clarifying question in "message" and set "request" to "".',
    ]
    pins = [str(item).strip() for item in (pinned_context or ()) if str(item).strip()]
    if pins:
        lines.append(
            "Pinned session context (user-specified notes):\n"
            + "\n".join(f"- {item}" for item in pins)
        )
    if isinstance(context_summary, str) and context_summary.strip():
        lines.append(f"Compacted conversation summary:\n{context_summary.strip()}")
    if history:
        lines.append("Recent conversation (bounded in memory):")
        for entry in history:
            lines.append(f"{entry['role']}: {entry['content']}")
    lines.append(f"User message:\n{prompt}")
    return "\n\n".join(lines)


async def _prepare_chat(repo, cancel_event, model_override=None):
    env = stage_environment(os.environ)
    env['CODEX_FLOW_WORKER'] = '1'
    launcher = discover_launcher(env)
    servers = local_inventory(repo, env)
    await verify_launcher(launcher, repo, env, cancel_event)
    for _ in range(2):
        controls = worker_controls(servers, allow_shell_tool=True)
        controls.extend(("-c", 'sandbox_mode="read-only"', "-c", 'model_provider="openai"'))
        if model_override is not None:
            model, effort = model_override
            controls.extend(("-c", f"model={json.dumps(model)}",
                             "-c", f"model_reasoning_effort={json.dumps(effort)}"))
        prefix = [str(launcher.executable), *controls]
        effective, requirements, _ = await metadata(prefix, repo, env, cancel_event=cancel_event)
        extra = server_names(effective) - servers
        if not extra:
            model = effective.get("model")
            effort = effective.get("model_reasoning_effort")
            if isinstance(model, str) and model.startswith("-"):
                raise Unavailable("chat-controls-unverified")
            if model_override is not None and (model, effort) != model_override:
                raise Unavailable("chat-controls-unverified")
            _verify_controls(
                effective,
                controls,
                "read-only",
                model,
                effort,
                requirements=requirements,
                allow_shell_tool=True,
            )
            prefix = pin_credential_store(prefix, effective)
            await verify_login(prefix, repo, env, cancel_event)
            if file_digest(launcher.executable) != launcher.sha256:
                raise Unavailable("launcher-changed")
            return prefix, env
        servers.update(extra)
    raise Unavailable("chat-controls-unverified")


async def ask(
    repo,
    prompt,
    *,
    history=(),
    context_summary="",
    pinned_context=(),
    resume=None,
    cancel_event=None,
    model_override=None,
) -> dict:
    """Run one noninteractive read-only Codex exec turn and classify intent."""
    _guard_worker()
    repo = Path(repo).resolve()
    if not repo.is_dir():
        raise ValueError(f"Project folder does not exist: {repo}")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode("utf-8")) > 1024 * 1024:
        raise ValueError("Prompt must be nonempty and no larger than 1 MiB")
    if resume is not None and (not isinstance(resume, str) or str(UUID(resume)) != resume):
        raise ValueError("Use an explicit canonical Codex session UUID")
    bounded_history = _bound_history(history)
    schema_path = _SCHEMAS / "chat.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))

    deadline = asyncio.get_running_loop().time() + CHAT_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout_at(deadline):
            prefix, env = await _prepare_chat(repo, cancel_event, model_override)
    except TimeoutError:
        raise Unavailable("timeout") from None

    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise Unavailable("timeout")

    argv = [
        *prefix,
        "exec",
        "--cd",
        str(repo),
        "--sandbox",
        "read-only",
        "--json",
        "--ephemeral",
        "--skip-git-repo-check",
        "--output-schema",
        str(schema_path),
    ]
    if resume is not None:
        argv.extend(("resume", resume))
    argv.append("-")

    stdin_text = _chat_prompt(
        prompt,
        bounded_history,
        context_summary=context_summary,
        pinned_context=pinned_context,
    )
    with preview_telemetry():
        result, stdout_bytes, _ = await private_capture(
            argv,
            repo,
            remaining,
            env=env,
            stdin_text=stdin_text,
            cancel_event=cancel_event,
            observe=True,
        )

    if result.error and result.error != "nonzero-exit":
        raise Unavailable(result.error, process_result=result)
    try:
        _, final = _parse_event_stream(stdout_bytes.splitlines(keepends=True), resume)
        if result.error:
            raise Unavailable(result.error, process_result=result)
        output = _json(final)
        if not _valid(output, schema) or not output["message"].strip():
            raise Unavailable("invalid-output")
        return {
            "intent": output["intent"],
            "message": output["message"],
            "request": output["request"],
        }
    except _ModelRerouted:
        raise Unavailable("model-rerouted", process_result=result) from None
    except Unavailable as error:
        category = str(error)
        if result.error and category not in {
            "quota-exhausted",
            "subscription-auth-required",
            "turn-failed",
            "unsupported-model",
            "rate-limited",
        }:
            raise Unavailable(result.error, process_result=result) from None
        raise
    except (ValueError, RecursionError):
        raise Unavailable("invalid-output") from None


def open_chat(repo, *, resume=None, prompt=None):
    """Compatibility entry point; delegates lazily to the Textual orchestration shell."""
    _guard_worker()
    from .shell import run_shell

    return run_shell(repo, resume=resume)
