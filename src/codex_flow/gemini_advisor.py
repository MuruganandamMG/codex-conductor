"""Bounded, context-only Gemini advisory inference via the installed agy CLI."""
import asyncio
from collections.abc import Mapping
import json
import math
import os
from pathlib import Path
import shutil
from typing import Any

from .live import safe_text
from .process import private_capture
from .report import redact


MAX_PROMPT_BYTES = 16000
MAX_OUTPUT_BYTES = 64000
DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_EFFORT = "medium"
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen-medium"
VERIFIED_GEMINI_MODELS = (
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-xhigh",
)

ADVISORY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "version": {"type": "integer", "const": 1},
        "summary": {"type": "string", "minLength": 1},
        "suggestions": {
            "type": "array",
            "items": {"type": "string", "minLength": 1},
        },
    },
    "required": ["version", "summary", "suggestions"],
}

SESSION_SETTINGS: dict[str, Any] = {
    "permissions": {
        "deny": [
            "read_file(*)",
            "write_file(*)",
            "read_url(*)",
            "execute_url(*)",
            "download_url(*)",
            "command(*)",
            "read(*)",
            "edit(*)",
            "write(*)",
            "mcp(*)",
        ]
    }
}

_ADVISORY_SCHEMA_JSON = json.dumps(ADVISORY_SCHEMA, separators=(",", ":"), ensure_ascii=True)
_SESSION_SETTINGS_JSON = json.dumps(SESSION_SETTINGS, separators=(",", ":"), ensure_ascii=True)


class GeminiAdvisorError(RuntimeError):
    """Explicit failure from bounded Gemini advisory execution or validation."""

    def __init__(self, message: str, *, category: str = "advisor-failed", process_result: Any = None):
        super().__init__(message)
        self.category = category
        self.process_result = process_result


def _normalize_env(env: Mapping[str, str] | None) -> dict[str, str]:
    source = os.environ if env is None else env
    if not isinstance(source, Mapping):
        raise ValueError("env must be a mapping of string keys to string values")
    normalized: dict[str, str] = {}
    seen: set[str] = set()
    for key, value in source.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("env keys and values must be strings")
        if not key or "=" in key or "\x00" in key or "\x00" in value:
            raise ValueError("invalid environment entry")
        upper = key.upper()
        if upper in seen:
            raise ValueError("duplicate environment key")
        seen.add(upper)
        normalized[key] = value
    return normalized


def _validate_inputs(
    prompt: str,
    cwd: Path | str,
    model: str | None,
    timeout: int | float,
) -> tuple[Path, str, float]:
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt must be a non-empty string")
    if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
        raise ValueError(f"prompt exceeds {MAX_PROMPT_BYTES} UTF-8 bytes")

    cwd_path = Path(cwd)
    if not cwd_path.is_absolute() or not cwd_path.is_dir():
        raise ValueError("cwd must be an existing absolute directory")

    if type(timeout) not in (int, float) or not 0 < timeout < math.inf:
        raise ValueError("timeout must be a finite positive number")

    selected_model = DEFAULT_GEMINI_MODEL if model is None else model
    if (
        not isinstance(selected_model, str)
        or not selected_model
        or selected_model.startswith("-")
        or any(char.isspace() or ord(char) < 32 for char in selected_model)
    ):
        raise ValueError("model must be a valid non-empty model identifier")

    return cwd_path, selected_model, float(timeout)


def _resolve_agy_executable(env: Mapping[str, str]) -> str:
    path_value = next((value for key, value in env.items() if key.upper() == "PATH"), "")
    executable = shutil.which("agy", path=path_value)
    if not executable:
        raise GeminiAdvisorError(
            "agy CLI is not installed or not available on PATH.",
            category="unavailable",
        )
    resolved = Path(executable)
    if resolved.suffix.lower() != ".exe" or not resolved.is_file():
        raise GeminiAdvisorError(
            "agy CLI must resolve to a native .exe executable.",
            category="unavailable",
        )
    return str(resolved)


def build_argv(executable: str, *, model: str) -> list[str]:
    """Build direct argv (never via shell) for bounded context-only agy print inference."""
    return [
        executable,
        "--print",
        "--model",
        model,
        "--effort",
        DEFAULT_EFFORT,
        "--disable-slash-commands",
        "--output-format",
        "json",
        "--json-schema",
        _ADVISORY_SCHEMA_JSON,
        "--settings",
        _SESSION_SETTINGS_JSON,
    ]


def _extract_payload(envelope: dict[str, Any]) -> dict[str, Any]:
    status = envelope.get("status")
    if isinstance(status, str) and status.upper() not in {"SUCCESS", "OK", "COMPLETED"}:
        raise GeminiAdvisorError(
            f"agy returned non-success status: {safe_text(redact(status))[:100]}",
            category="advisor-failed",
        )
    if envelope.get("error"):
        detail = safe_text(redact(str(envelope["error"])))[:200]
        raise GeminiAdvisorError(f"agy returned error: {detail}", category="advisor-failed")

    for key in ("structured_output", "result", "response"):
        if key not in envelope or envelope[key] is None:
            continue
        candidate = envelope[key]
        if isinstance(candidate, dict):
            return candidate
        if isinstance(candidate, str):
            try:
                parsed = json.loads(candidate)
            except (ValueError, RecursionError) as exc:
                raise GeminiAdvisorError(
                    f"agy {key} field is not valid JSON",
                    category="invalid-output",
                ) from exc
            if not isinstance(parsed, dict):
                raise GeminiAdvisorError(
                    f"agy {key} JSON must decode to an object",
                    category="invalid-output",
                )
            return parsed
        raise GeminiAdvisorError(
            f"agy {key} field must be an object or JSON string",
            category="invalid-output",
        )

    if {"version", "summary", "suggestions"} <= envelope.keys():
        return envelope

    raise GeminiAdvisorError(
        "agy JSON output did not contain structured_output, result, or response",
        category="invalid-output",
    )


def _validate_advisory(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise GeminiAdvisorError("advisory payload must be a JSON object", category="invalid-output")
    expected_keys = {"version", "summary", "suggestions"}
    if set(payload.keys()) != expected_keys:
        raise GeminiAdvisorError(
            "advisory payload keys must match version, summary, suggestions",
            category="invalid-output",
        )

    version = payload["version"]
    if type(version) is not int or version != 1:
        raise GeminiAdvisorError("advisory version must be integer 1", category="invalid-output")

    summary = payload["summary"]
    if not isinstance(summary, str) or not summary.strip():
        raise GeminiAdvisorError("advisory summary must be a non-empty string", category="invalid-output")

    suggestions = payload["suggestions"]
    if not isinstance(suggestions, list) or any(
        not isinstance(item, str) or not item.strip() for item in suggestions
    ):
        raise GeminiAdvisorError(
            "advisory suggestions must be a list of non-empty strings",
            category="invalid-output",
        )

    return {
        "version": 1,
        "summary": summary,
        "suggestions": list(suggestions),
    }


def _parse_output(stdout_bytes: bytes) -> dict[str, Any]:
    if len(stdout_bytes) > MAX_OUTPUT_BYTES:
        raise GeminiAdvisorError(
            f"agy output exceeded {MAX_OUTPUT_BYTES} bytes",
            category="output-limit",
        )
    try:
        text = stdout_bytes.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise GeminiAdvisorError("agy output is not valid UTF-8", category="invalid-output") from exc
    if not text:
        raise GeminiAdvisorError("agy returned empty output", category="invalid-output")
    try:
        envelope = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise GeminiAdvisorError("agy output is not valid JSON", category="invalid-output") from exc
    if not isinstance(envelope, dict):
        raise GeminiAdvisorError("agy JSON envelope must be an object", category="invalid-output")

    return _validate_advisory(_extract_payload(envelope))


def _format_stderr_detail(stderr_bytes: bytes) -> str:
    if not stderr_bytes:
        return ""
    decoded = stderr_bytes[:2048].decode("utf-8", errors="replace")
    cleaned = safe_text(redact(decoded)).strip()
    return cleaned[:300]


async def advise(
    prompt: str,
    *,
    cwd: Path | str,
    cancel_event: asyncio.Event | None = None,
    env: Mapping[str, str] | None = None,
    model: str | None = None,
    timeout: int | float = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run bounded context-only Gemini advisory inference via agy CLI."""
    cwd_path, selected_model, timeout_s = _validate_inputs(prompt, cwd, model, timeout)
    env_dict = _normalize_env(env)
    if cancel_event is not None and cancel_event.is_set():
        raise GeminiAdvisorError("Gemini advisory cancelled", category="cancelled")

    executable = _resolve_agy_executable(env_dict)
    argv = build_argv(executable, model=selected_model)
    argv.remove("--print")
    argv.append("--print="+prompt)

    result, stdout_bytes, stderr_bytes = await private_capture(
        argv,
        cwd_path,
        timeout_s,
        env=env_dict,
        stdin_text=None,
        cancel_event=cancel_event,
        observe=False,
    )

    if result.error:
        detail = _format_stderr_detail(stderr_bytes)
        suffix = f": {detail}" if detail else ""
        raise GeminiAdvisorError(
            f"agy advisory failed ({result.error}){suffix}",
            category=result.error,
            process_result=result,
        )

    return _parse_output(stdout_bytes)
