"""Owned native children with explicit environments and bounded binary stream capture."""
import asyncio
import codecs
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
import io
import inspect
import math
import os
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from . import telemetry
from .contracts import AttemptResult


MAX_STREAM_BYTES = 32 * 1024 * 1024
_CHUNK = 65536
_OUTPUT_CHUNK = 8192
_CHECK_BASE = {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "TMP", "TEMP"}


class _LogLimit(Exception):
    pass


class _ArtifactIO(Exception):
    pass


def is_credential_name(name: str) -> bool:
    upper = name.upper()
    return (any(word in upper for word in ("TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "API_KEY",
                                           "APIKEY", "PRIVATE_KEY", "ACCESS_KEY", "AUTH", "COOKIE"))
            or upper in {"OPENAI_FEDERATION_RULE_ID", "SSH_ASKPASS", "GIT_ASKPASS", "MYSQL_PWD", "PGPASSFILE"})


def check_environment(env, allowed_environment):
    allowed = {key.upper() for key in allowed_environment} | _CHECK_BASE
    def has_url_credentials(value):
        # Inspect all allowlisted values: connection URLs can use arbitrary names
        # and driver-qualified schemes; secrets can be in userinfo or query keys.
        if "://" not in value:
            return False
        try:
            url = urlsplit(value)
            return ("@" in url.netloc or any(is_credential_name(key)
                    for key, _ in parse_qsl(url.query, keep_blank_values=True)))
        except ValueError:
            return True

    return {k: v for k, v in env.items() if k.upper() in allowed
            and not is_credential_name(k) and not has_url_credentials(v)}


def _spawn(argv, cwd, env):
    if os.name != "nt":
        raise NotImplementedError("Windows job ownership is required")
    from .windows_job import OwnedProcess
    if (not argv or any(not isinstance(arg, str) or "\x00" in arg for arg in argv)
            or not argv[0] or not cwd.is_absolute()):
        raise ValueError("invalid command")
    keys = set()
    for key, value in env.items():
        if not key or "=" in key or "\0" in key or "\0" in value or key.upper() in keys:
            raise ValueError("invalid environment")
        keys.add(key.upper())
    executable = Path(argv[0])
    if not executable.is_absolute():
        if executable.name != argv[0]:
            executable = cwd / executable
        else:
            # Resolve a literal .exe only from the caller's PATH. No parent PATH,
            # current-directory implicit lookup or shell/batch fallback.
            search = next((v for k, v in env.items() if k.upper() == "PATH"), "")
            name = argv[0] if executable.suffix else argv[0] + ".exe"
            executable = next((p / name for entry in search.split(os.pathsep)
                               if (p := Path(entry)).is_absolute() and (p / name).is_file()), None)
    if executable is None or executable.suffix.lower() != ".exe" or not executable.is_file():
        raise ValueError("native executable required")
    return OwnedProcess([str(executable.resolve()), *argv[1:]], cwd, env)


def _emit_text(observer, stream_name, text):
    if not text or observer is None or stream_name is None:
        return
    for index in range(0, len(text), _OUTPUT_CHUNK):
        try:
            observer({"type": "output", "stream": stream_name, "text": text[index:index + _OUTPUT_CHUNK]})
        except Exception:
            pass


def _drain(source, sink, limit, *, stream_name=None, observer=None):
    count = 0
    decoder = codecs.getincrementaldecoder("utf-8")("replace") if (observer is not None and stream_name is not None) else None
    while data := source.read(_CHUNK):
        available = limit - count
        accepted = data[:available]
        try:
            _write_all(sink, accepted)
        except OSError:
            raise _ArtifactIO from None
        if decoder is not None and accepted:
            _emit_text(observer, stream_name, decoder.decode(accepted, final=False))
        if len(data) > available:
            if decoder is not None:
                _emit_text(observer, stream_name, decoder.decode(b"", final=True))
            raise _LogLimit
        count += len(data)
    if decoder is not None:
        _emit_text(observer, stream_name, decoder.decode(b"", final=True))
    try:
        sink.flush()
    except OSError:
        raise _ArtifactIO from None


def _write_all(stream, data):
    pending = memoryview(data)
    while pending:
        written = stream.write(pending)
        if not written:
            raise OSError("incomplete write")
        pending = pending[written:]


def _send(stream, data):
    with stream:
        try:
            if data:
                _write_all(stream, data)
        except BrokenPipeError:
            pass


async def _execute(argv, cwd, stdin_bytes, timeout_s, *, env, cancel_event,
                   stdout, stderr, limit, exchange=None, on_spawn=None, observe=True):
    attempt_id = str(uuid4())
    if type(timeout_s) not in (int, float) or not 0 < timeout_s < math.inf:
        return AttemptResult(attempt_id, None, "failed", "invalid-timeout")
    if cancel_event is not None and cancel_event.is_set():
        return AttemptResult(attempt_id, None, "cancelled", "cancelled")
    try:
        child = _spawn(argv, cwd, env)
    except NotImplementedError:
        return AttemptResult(attempt_id, None, "failed", "ownership-unsupported")
    except (OSError, ValueError):
        return AttemptResult(attempt_id, None, "failed", "spawn-failed")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    observer = telemetry.capture() if observe else None
    # Keep an independent termination worker available even when all three
    # pipe operations are blocked or the caller's executor is saturated.
    workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="codex-flow-io")
    io_tasks = []
    status = None
    error = "process-identity-unavailable" if child.identity.creation_filetime is None else None
    try:
        if error is None and on_spawn is not None:
            try:
                recorded = on_spawn(child.identity)
                if inspect.isawaitable(recorded):
                    await recorded
            except Exception:
                error = "spawn-record-failed"
        if error is None:
            io_tasks.append(loop.run_in_executor(
                workers, lambda: _drain(child.stderr, stderr, limit, stream_name="stderr", observer=observer)))
            if exchange is None:
                io_tasks.append(loop.run_in_executor(
                    workers, lambda: _drain(child.stdout, stdout, limit, stream_name="stdout", observer=observer)))
                io_tasks.append(loop.run_in_executor(workers, _send, child.stdin, stdin_bytes))
            else:
                io_tasks.append(loop.run_in_executor(workers, exchange, child.stdin, child.stdout))
        while error is None:
            if cancel_event is not None and cancel_event.is_set():
                error = "cancelled"
                break
            if any(task.done() and task.exception() for task in io_tasks):
                break
            try:
                status = child.poll()
            except OSError:
                error = "process-status-unavailable"
                break
            if status is not None:
                break
            if loop.time() >= deadline:
                error = "timeout"
                break
            await asyncio.sleep(0.01)
    finally:
        try:
            # Descendants may still hold the pipe ends after the root exits.
            # Kill/quiesce the whole job before waiting for EOF on either stream.
            try:
                await loop.run_in_executor(workers, child.stop_tree)
            except OSError:
                error = "ownership-unconfirmed"
                child.close_job()
            results = await asyncio.gather(*io_tasks, return_exceptions=True)
            if error is None:
                for result in results:
                    if isinstance(result, Exception):
                        error = {_LogLimit: "log-limit", _ArtifactIO: "artifact-io"}.get(type(result), "stream-io")
                        break
            if status is None:
                try:
                    status = child.poll()
                except OSError:
                    error = error or "process-status-unavailable"
        finally:
            child.close()
            workers.shutdown()
    if error is None and status != 0:
        error = "nonzero-exit"
    outcome = "cancelled" if error == "cancelled" else "failed" if error else "completed"
    return AttemptResult(attempt_id, status, outcome, error, child.identity)


async def run_process(argv: list[str], cwd: Path, stdin_text: str | None, timeout_s: int,
                      artifact_dir: Path, *, env: dict[str, str],
                      cancel_event: asyncio.Event | None = None, on_spawn=None) -> AttemptResult:
    stdout_path, stderr_path = artifact_dir / "stdout.log", artifact_dir / "stderr.log"
    with ExitStack() as stack:
        try:
            stdout = stack.enter_context(stdout_path.open("xb", buffering=0))
            stderr = stack.enter_context(stderr_path.open("xb", buffering=0))
        except OSError:
            return AttemptResult(str(uuid4()), None, "failed", "artifact-io")
        data = stdin_text.encode("utf-8") if stdin_text is not None else b""
        result = await _execute(argv, cwd, data, timeout_s, env=env, cancel_event=cancel_event,
                                stdout=stdout, stderr=stderr, limit=MAX_STREAM_BYTES, on_spawn=on_spawn)
        return replace(result, stdout_path=stdout_path, stderr_path=stderr_path)


async def private_capture(argv, cwd, timeout_s, *, env, stdin_text: str | None = None,
                          cancel_event=None, exchange=None, observe=False):
    """Bounded memory only for login and protocol metadata; never persist these streams."""
    data = stdin_text.encode("utf-8") if stdin_text is not None else b""
    with io.BytesIO() as stdout, io.BytesIO() as stderr:
        result = await _execute(argv, cwd, data, timeout_s, env=env, cancel_event=cancel_event,
                                stdout=stdout, stderr=stderr, limit=1024 * 1024, exchange=exchange, observe=observe)
        return result, stdout.getvalue(), stderr.getvalue()


async def run_check_process(argv, cwd, timeout_s, artifact_dir, *, env, allowed_environment=(),
                            cancel_event=None):
    return await run_process(argv, cwd, None, timeout_s, artifact_dir,
                             env=check_environment(env, allowed_environment), cancel_event=cancel_event)
