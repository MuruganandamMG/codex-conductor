"""Execute approved checks and bind their evidence to an exact candidate."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from collections.abc import Mapping
from contextlib import AsyncExitStack
from datetime import datetime, timezone
import re
import shutil
import time
import asyncio
from uuid import UUID, uuid4

from .contracts import CheckSpec, Plan, canonical_data


def check_contract_hash(check: CheckSpec) -> str:
    payload = json.dumps(canonical_data(check), sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


@dataclass(frozen=True, slots=True)
class CheckEvidence:
    check_id: str
    candidate_fingerprint: str
    command_hash: str
    environment_hash: str
    status: str
    exit_code: int | None
    stdout_path: Path | None
    stderr_path: Path | None
    error: str | None = None
    artifact_hashes: tuple[tuple[str, str], ...] = ()
    argv: tuple[str, ...] = ()
    cwd: Path | None = None
    timeout_seconds: int = 0
    started_at: str = ''
    duration_seconds: float = 0.0


async def run_checks(checks: tuple[CheckSpec, ...], workspace, run_id: str, *,
                     approved_checks: tuple[CheckSpec, ...], artifact_root: Path,
                     env: Mapping[str, str], fingerprint_fn=None,
                     resource_root: Path | None = None, replay: bool = False, cancel_event=None
                     ) -> list[CheckEvidence]:
    from .process import check_environment, run_check_process
    if fingerprint_fn is None:
        from .workspace import fingerprint as fingerprint_fn
    UUID(run_id)
    approved = {check.id: check for check in approved_checks}
    if len(approved) != len(approved_checks) or len({c.id for c in checks}) != len(checks):
        raise ValueError('Duplicate check IDs')
    root = workspace.root.resolve(strict=True)
    artifact_root = artifact_root.resolve(strict=True)
    if artifact_root.parts[:len(root.parts)] == root.parts:
        raise ValueError('Check artifacts must be outside the candidate tree')
    prepared = []
    # Validate the entire batch before any command can have side effects.
    for check in checks:
        if approved.get(check.id) != check or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', check.id):
            raise ValueError('Check is absent from approved registry')
        cwd = (root / check.cwd).resolve(strict=True)
        if cwd.parts[:len(root.parts)] != root.parts or not cwd.is_dir():
            raise ValueError('Check working directory escapes candidate')
        if check.resources and resource_root is None:
            raise ValueError('Check requires a configured resource owner')
        prepared.append((check, cwd))
    results = []
    for check, cwd in prepared:
        from .telemetry import emit
        emit({'type':'check','check_id':check.id,'state':'running','command':list(check.argv),'cwd':str(cwd)})
        current = await asyncio.to_thread(fingerprint_fn, workspace)
        filtered = check_environment(dict(env), check.environment)
        env_hash = hashlib.sha256(json.dumps(filtered, sort_keys=True,
                                            separators=(',', ':')).encode('utf-8')).hexdigest()
        common = dict(check_id=check.id, candidate_fingerprint=current,
                      command_hash=check_contract_hash(check), environment_hash=env_hash,
                      argv=check.argv, cwd=cwd, timeout_seconds=check.timeout_seconds)
        if replay and not check.replay_safe:
            results.append(CheckEvidence(**common, status='interrupted', exit_code=None,
                                         stdout_path=None, stderr_path=None,
                                         error='non-replay-safe-check-needs-inspection'))
            emit({'type':'check','check_id':check.id,'state':'interrupted'})
            continue
        executable = shutil.which(check.argv[0], path={k.upper(): v for k, v in filtered.items()}.get('PATH', ''))
        if executable is None:
            results.append(CheckEvidence(**common, status='unavailable', exit_code=None,
                                         stdout_path=None, stderr_path=None, error='executable-unavailable'))
            emit({'type':'check','check_id':check.id,'state':'unavailable'})
            continue
        async with AsyncExitStack() as stack:
            if check.resources:
                from .resources import acquire_resources
                await stack.enter_async_context(acquire_resources(check.resources,
                    f'{run_id}:check:{check.id}', root=resource_root))
            directory = artifact_root / f'{run_id}-{check.id}-{uuid4()}'
            from .privacy import ensure_private_root
            ensure_private_root(directory)
            started = datetime.now(timezone.utc).isoformat()
            start = time.monotonic()
            attempt = await run_check_process([executable, *check.argv[1:]], cwd,
                check.timeout_seconds, directory, env=dict(env), allowed_environment=check.environment,
                cancel_event=cancel_event)
            elapsed = time.monotonic() - start
            after = await asyncio.to_thread(fingerprint_fn, workspace)
            status = ('interrupted' if attempt.outcome == 'cancelled' else
                      'source-mutated' if after != current else
                      'passed' if attempt.outcome == 'completed' and attempt.exit_code == 0 else 'failed')
            hashes = []
            for path in (attempt.stdout_path, attempt.stderr_path):
                if path is not None and path.is_file():
                    with path.open('rb') as stream:
                        hashes.append((str(path), hashlib.file_digest(stream, 'sha256').hexdigest()))
            results.append(CheckEvidence(**common, status=status, exit_code=attempt.exit_code,
                stdout_path=attempt.stdout_path, stderr_path=attempt.stderr_path, error=attempt.error,
                artifact_hashes=tuple(hashes), started_at=started, duration_seconds=elapsed))
            emit({'type':'check','check_id':check.id,'state':status})
    return results


def criteria_status(plan: Plan, evidence: list[CheckEvidence], manual: dict[str, str],
                    fingerprint: str, *, environment_hashes: Mapping[str, str] | None = None
                    ) -> dict[str, str]:
    latest = {item.check_id: item for item in evidence}
    result = {}
    for criterion in plan.criteria:
        if criterion.manual:
            result[criterion.id] = ('human-accepted' if manual.get(criterion.id) == fingerprint
                                    else 'manual-required')
            continue
        checks = [check for check in plan.checks if criterion.id in check.criterion_ids]
        states = []
        for check in checks:
            item = latest.get(check.id)
            if item is None:
                states.append('missing')
            elif (item.candidate_fingerprint != fingerprint or
                  item.command_hash != check_contract_hash(check) or
                  (environment_hashes is not None and
                   item.environment_hash != environment_hashes.get(check.id))):
                states.append('stale')
            elif item.status == 'passed' and item.exit_code == 0:
                states.append('verified')
            else:
                states.append('failed' if item.status == 'failed' else item.status)
        result[criterion.id] = next((state for state in ('failed', 'stale', 'missing', 'unavailable',
                                                       'source-mutated', 'interrupted') if state in states),
                                    'verified' if states and all(s == 'verified' for s in states) else 'missing')
    return result
