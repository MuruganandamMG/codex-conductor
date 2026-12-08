"""Literal-argument CLI; protected lifecycle decisions stay in controller APIs."""
import argparse
import asyncio
from collections.abc import Sequence
import hashlib
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

from . import __version__
from .capabilities import probe_environment
from .config import load_config
from .contracts import canonical_data, parse_plan
from .live import safe_text
from .recovery import latest_event, run_state
from .report import redact


class InvocationError(ValueError): pass
class _Parser(argparse.ArgumentParser):
    def error(self, message): raise InvocationError(message)


def _parser():
    parser = _Parser(prog="codex-flow", description="Local Codex orchestration with exact plan approval.")
    parser.add_argument("--runtime-root", type=Path, help="private state root (default: ~/.codex-flow/state)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")
    for command in ("shell", "chat"):
        child = commands.add_parser(command)
        child.add_argument("--repo", type=Path, default=Path.cwd())
        if command == "chat":
            child.add_argument("--resume", metavar="SESSION_ID")
    for command in ("config", "doctor", "start", "run"):
        child = commands.add_parser(command)
        child.add_argument("--repo", type=Path, default=Path.cwd())
        if command in ("config", "start", "run"):
            child.add_argument("--project-config", type=Path)
        if command == "doctor":
            child.add_argument("--live", action="store_true")
            child.add_argument("--text", action="store_true")
        if command == "start":
            child.add_argument("--request-file", type=Path, required=True)
            child.add_argument("--plan-file", type=Path, help="validated plan JSON instead of invoking a planner")
        if command == "run":
            child.add_argument("prompt", help="describe the change to plan and execute")
    for command in ("status", "approve", "resume", "revise", "pause", "cancel", "diff", "accept", "waive", "restore", "report"):
        child = commands.add_parser(command)
        child.add_argument("run_id")
        if command == "status": child.add_argument("--json", action="store_true")
        if command == "approve": child.add_argument("--plan-hash", required=True)
        if command == "revise": child.add_argument("--config", type=Path, required=True)
        if command == "accept":
            child.add_argument("--criterion", required=True)
            child.add_argument("--candidate")
            child.add_argument("--evidence-file", type=Path, required=True)
        if command == "waive":
            child.add_argument("--finding", required=True)
            child.add_argument("--candidate", required=True)
            child.add_argument("--reason-file", type=Path, required=True)
        if command == "restore":
            child.add_argument("--task", required=True)
            child.add_argument("--checkpoint", required=True)
        if command == "report":
            child.add_argument("--destination", type=Path)
            child.add_argument("--text", action="store_true")
        if command == "diff": child.add_argument("--destination", type=Path)
    return parser


def _read(path, label):
    from .workspace import _safe_path
    path = _safe_path(path)
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise InvocationError(label + " must be a regular UTF-8 file no larger than 1 MiB")
    content = path.read_text(encoding="utf-8")
    if not content.strip(): raise InvocationError(label + " must not be empty")
    return content


def _print(value): print(json.dumps(redact(canonical_data(value)), indent=2, sort_keys=True))


def _format_status_text(summary):
    """Format a run status summary as readable human text."""
    data = redact(canonical_data(summary))
    if not isinstance(data, dict):
        data = {}
    lines = [f"Run {safe_text(data.get('run_id', ''))} (v{data.get('version', 0)})",
             f"State: {safe_text(data.get('state', ''))}"]
    if data.get("approval_hash"):
        lines.append(f"Approval hash: {safe_text(data['approval_hash'])}")
    lines.append(f"Model calls: {data.get('model_calls', 0)} (repairs: {data.get('repair_calls', 0)})")
    for key, label in (("reason", "Reason"), ("category", "Category"), ("detail", "Detail")):
        if data.get(key):
            lines.append(f"{label}: {safe_text(data[key])}")
    plan = data.get("plan")
    if isinstance(plan, dict):
        reqs = len(plan.get("requirements") or ())
        tasks = len(plan.get("tasks") or ())
        checks = len(plan.get("checks") or ())
        lines.append(f"Plan: {reqs} requirement(s), {tasks} task(s), {checks} check(s)")
    return safe_text("\n".join(lines))


def _format_doctor_text(report):
    """Format environment capability probe output as readable human text."""
    data = redact(canonical_data(report))
    if not isinstance(data, dict):
        data = {}
    lines = [f"CLI: {safe_text(data.get('cli_version') or 'unknown')}"]
    if data.get("provider") or data.get("auth_mode"):
        lines.append(
            f"Provider: {safe_text(data.get('provider') or 'unknown')} "
            f"(auth: {safe_text(data.get('auth_mode') or 'unknown')})"
        )
    if data.get("failure"):
        lines.append(f"Failure: {safe_text(data['failure'])}")
    if data.get("discovery") is not None:
        lines.append(f"Discovery: {safe_text(data['discovery'])}")
    candidates = data.get("candidates") or ()
    if candidates:
        lines.append("Candidates:")
        for item in candidates:
            if isinstance(item, dict):
                lines.append(f"  - {safe_text(item.get('model', ''))} ({safe_text(item.get('effort', ''))}): {safe_text(item.get('status', ''))}")
    disabled_features = [item for item in (safe_text(entry).strip() for entry in (data.get("disabled_features") or ())) if item]
    lines.append("Disabled features: " + (", ".join(disabled_features) if disabled_features else "none"))
    disabled_mcp = [item for item in (safe_text(entry).strip() for entry in (data.get("disabled_mcp_servers") or ())) if item]
    lines.append("Disabled MCP: " + (", ".join(disabled_mcp) if disabled_mcp else "none"))
    return safe_text("\n".join(lines))


def _format_report_text(report_payload, destination):
    """Format a run verification report payload as readable human text."""
    data = redact(canonical_data(report_payload))
    if not isinstance(data, dict):
        data = {}
    lines = [f"Run {safe_text(data.get('run_id', ''))}",
             f"State: {safe_text(data.get('state', ''))}",
             f"Report: {safe_text(redact(str(destination)))}"]
    candidate = data.get("candidate_fingerprint")
    if candidate:
        lines.append(f"Candidate: {safe_text(str(candidate)[:12])}")
    requirements = data.get("requirements") or ()
    verified_reqs = 0
    unverified_reqs = 0
    req_lines = []
    for req in requirements:
        if not isinstance(req, dict):
            continue
        criteria = req.get("criteria") or ()
        statuses = [c.get("status", "unverified") for c in criteria if isinstance(c, dict)]
        is_verified = bool(statuses) and all(s in ("verified", "human-accepted") for s in statuses)
        if is_verified:
            verified_reqs += 1
        else:
            unverified_reqs += 1
        req_lines.append(
            f"  - {safe_text(req.get('id', ''))}: {safe_text(req.get('description', ''))} "
            f"[{'verified' if is_verified else 'unverified'}]"
        )
        for criterion in criteria:
            if isinstance(criterion, dict):
                req_lines.append(f"      * {safe_text(criterion.get('id', ''))}: {safe_text(criterion.get('status', 'unverified'))}")
    lines.append(f"Requirements: {verified_reqs} verified, {unverified_reqs} unverified")
    lines.extend(req_lines)
    usage = data.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    lines.append(f"Usage: {usage.get('model_calls', 0)} model calls, {usage.get('repair_calls', 0)} repair calls")
    issues = data.get("issues") or ()
    if issues:
        lines.append(f"Issues: {len(issues)}")
    return safe_text("\n".join(lines))


def _summary(run):
    event = latest_event(run, "plan_ready")
    result = {"run_id": run.run_id, "state": run_state(run), "version": run.version,
            "approval_hash": event.get("approval_hash") if event else None,
            "plan": event.get("plan") if event else None,
            "model_calls": run.model_calls, "repair_calls": run.repair_calls}
    if result['state'] in ('needs_attention', 'failed'):
        failure = latest_event(run, result['state']) or {}
        result.update({key: failure[key] for key in ('reason', 'detail', 'category') if key in failure})
    return result


def _prepare_repository(path, *, announce=True):
    from .workspace import _git, _safe_path
    repo = _safe_path(path)
    if not repo.is_dir():
        raise InvocationError('Project folder does not exist: ' + str(repo))
    result = _git(repo, 'rev-parse', '--show-toplevel', check=False, env={'LC_ALL': 'C'})
    if result.returncode:
        if 'not a git repository' not in result.stderr.decode('utf-8', 'replace'):
            raise InvocationError('Cannot access project Git metadata')
        _git(repo, 'init')
        if announce: print('Initialized Git repository: ' + str(repo), file=sys.stderr)
    return repo


def _exit(run):
    state = run_state(run)
    if state == "awaiting_approval": return 2
    if state == "cancelled": return 5
    if state in ("paused", "needs_attention", "cancelling", "created"): return 3
    if state == "failed": return 4
    return 0


def _decision_workspace(run, manager, *, task_id=None):
    if task_id:
        from .privacy import validate_name
        validate_name(task_id)
        state = manager._run(run.run_id) / ("worker-" + task_id + ".json")
        if state.is_file():
            workspace = manager._load(state)
            manager._owned(workspace, worker=True)
            return workspace
    return manager._load(manager._run(run.run_id) / "integration.json")


def _human_accept(run_id, criterion_id, candidate, evidence, *, store, manager):
    from .artifacts import write_artifact
    if os.environ.get("CODEX_FLOW_WORKER") or os.environ.get("CODEX_FLOW_WORKER_RUN_ID"):
        raise PermissionError("Workers cannot record human decisions")
    with store.claim_run(run_id):
        run = store.read_run(run_id)
        event = latest_event(run, "plan_ready")
        if event is None: raise InvocationError("Run has no current plan")
        criterion = next((item for item in event["plan"]["criteria"] if item["id"] == criterion_id), None)
        if criterion is None or not criterion.get("manual"):
            raise InvocationError("Acceptance requires an explicit manual criterion")
        task = next((item for item in event["plan"]["tasks"] if criterion_id in item["criterion_ids"]), None)
        workspace = _decision_workspace(run, manager, task_id=task["id"] if task else None)
        current = manager.fingerprint(workspace)
        if candidate is not None and candidate != current: raise InvocationError("Acceptance candidate is stale")
        data = evidence.encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        reference = write_artifact(store.path.parent / "artifacts", "acceptance-" + uuid4().hex + ".txt", data)
        store.record_artifact(run_id, reference)
        run = store.read_run(run_id)
        if manager.fingerprint(workspace) != current:
            raise InvocationError("Acceptance candidate changed while evidence was recorded")
        return store.transition(run_id, run.version, {"type": "manual_acceptance", "criterion_id": criterion_id,
            "candidate_fingerprint": current, "evidence_ref": reference, "evidence_hash": digest, "actor": "human"})


def main(argv: Sequence[str] | None = None, *, store=None, runtime_root=None, workspace_manager=None,
         planner=None, dispatch=None, attempt_factory=None, runtime=None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
        worker = os.environ.get("CODEX_FLOW_WORKER") or os.environ.get("CODEX_FLOW_WORKER_RUN_ID")
        interactive = args.command in (None, "shell", "chat") and sys.stdin.isatty() and sys.stdout.isatty()
        if args.command is None and (worker or not interactive):
            parser.print_help()
            return 0
        if worker and (args.command not in ("doctor", "config") or (args.command == "doctor" and args.live)):
            raise InvocationError("Workers cannot administer controller runs")
        if args.command in (None, "shell", "chat"):
            if not interactive:
                raise InvocationError("This command requires an interactive terminal")
            from .shell import run_shell
            repo = getattr(args, "repo", Path.cwd())
            selected_root = args.runtime_root or runtime_root
            return run_shell(repo, runtime_root=selected_root, store=store, workspace_manager=workspace_manager,
                             planner=planner, dispatch=dispatch, attempt_factory=attempt_factory, runtime=runtime,
                             resume=getattr(args, 'resume', None))
        if hasattr(args, "run_id") and str(UUID(args.run_id)) != args.run_id:
            raise InvocationError("Use an explicit canonical run UUID")
        if args.command == "run" and (not args.prompt.strip() or len(args.prompt.encode('utf-8')) > 1024 * 1024):
            raise InvocationError("Request must be nonempty and no larger than 1 MiB")
        if args.command == "run":
            args.repo = _prepare_repository(args.repo)
        if args.command in ("config", "doctor", "start", "run"):
            overrides = {"project_config": args.project_config} if getattr(args, "project_config", None) else {}
            config = load_config(args.repo, overrides)
            if args.command == "config":
                settings = canonical_data(config)
                settings["initial_model_processes"] = config.initial_model_processes
                _print(settings)
                return 0
            if args.command == "doctor":
                if args.live: print("Live checks consume account usage; bounded disposable probes requested.")
                report = probe_environment(args.repo, config, live=args.live)
                if args.text:
                    print(_format_doctor_text(report))
                else:
                    _print(report)
                return 3 if getattr(report, "failure", None) else 0
        from . import controller
        from .workspace import WorkspaceManager
        storage = controller._store(store, args.runtime_root or runtime_root)
        root = args.runtime_root or runtime_root or storage.path.parent
        manager = workspace_manager or WorkspaceManager(
            root, checkout_root=root.parent / "worktrees" if args.command in ("start", "run") else None)
        if args.command in ("start", "run"):
            request = args.prompt if args.command == "run" else _read(args.request_file, "Request")
            plan_file = getattr(args, 'plan_file', None)
            plan = parse_plan(json.loads(_read(plan_file, "Plan")), config) if plan_file else None
            if runtime is None and planner is None and plan is None:
                from .runtime import create_runtime
                runtime = create_runtime(storage, root, workspace_manager=manager)
            kwargs = dict(store=storage, runtime_root=root, workspace_manager=manager, planner=planner, plan=plan)
            if runtime is not None: kwargs["runtime"] = runtime
            run = asyncio.run(controller.start_run(args.repo, request, config, **kwargs))
            _print(_summary(run))
            if args.command == "run" and run_state(run) == "awaiting_approval":
                if not sys.stdin.isatty():
                    return 2
                try:
                    approval = input("Approve this exact plan and run? [y/N]: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 2
                if approval not in ("y", "yes"):
                    return 2
                run = controller.approve_run(run.run_id, _summary(run)['approval_hash'], store=storage)
                if runtime is None and dispatch is None and attempt_factory is None:
                    from .runtime import create_runtime
                    runtime = create_runtime(storage, root, workspace_manager=manager)
                options = dict(store=storage, runtime_root=root, dispatch=dispatch,
                               attempt_factory=attempt_factory, resume=True)
                if runtime is not None: options['runtime'] = runtime
                run = asyncio.run(controller.advance_run(run.run_id, **options))
                result = _summary(run)
                if run_state(run) == "completed":
                    from .report import render_report
                    destination = manager._run(run.run_id)
                    workspace = manager._load(destination / "integration.json")
                    patch = destination / "candidate.patch"
                    manager.export_patch(workspace, patch)
                    report = destination / ("report-" + uuid4().hex + ".json")
                    render_report(run.run_id, report, store=storage, workspace_manager=manager)
                    result.update(patch=str(patch), report=str(report))
                _print(result)
            return _exit(run)
        run = storage.read_run(args.run_id)
        if args.command == "status":
            summary = _summary(run)
            if args.json:
                _print(summary)
            else:
                print(_format_status_text(summary))
            return 0
        if args.command in ("pause", "cancel"):
            request_id = controller.submit_control(args.run_id, args.command, store=storage)
            _print({"run_id": args.run_id, "action": args.command, "status": "requested", "request_id": request_id,
                    "stopped_confirmed": False})
            return 0
        if args.command == "approve":
            run = controller.approve_run(args.run_id, args.plan_hash, store=storage)
        elif args.command == "revise":
            run = controller.revise_run(args.run_id, args.config, store=storage)
        elif args.command == "resume":
            if run_state(run) in ("awaiting_approval", "completed", "cancelled", "failed"):
                _print(_summary(run))
                return _exit(run)
            if dispatch is None and attempt_factory is None and runtime is None:
                from .runtime import create_runtime
                runtime = create_runtime(storage, root, workspace_manager=manager)
            kwargs = dict(store=storage, runtime_root=root, dispatch=dispatch, attempt_factory=attempt_factory, resume=True)
            if runtime is not None: kwargs["runtime"] = runtime
            run = asyncio.run(controller.advance_run(args.run_id, **kwargs))
        elif args.command == "accept":
            run = _human_accept(args.run_id, args.criterion, args.candidate, _read(args.evidence_file, "Acceptance evidence"), store=storage, manager=manager)
        elif args.command == "waive":
            from .review import waive_finding
            review = latest_event(run, "review_recorded")
            workspace = _decision_workspace(run, manager, task_id=review.get("task_id") if review else None)
            waive_finding(args.run_id, args.finding, args.candidate, _read(args.reason_file, "Waiver reason"), store=storage,
                          current_fingerprint=manager.fingerprint(workspace))
            run = storage.read_run(args.run_id)
        elif args.command == "restore":
            with storage.claim_run(args.run_id):
                run = storage.read_run(args.run_id)
                if run_state(run) in ("running", "cancelling"): raise InvocationError("Pause and reconcile owned workers before restore")
                if hasattr(storage, "list_workers") and storage.list_workers(args.run_id): raise InvocationError("Owned workers remain unresolved")
                from .privacy import validate_name
                validate_name(args.task)
                workspace = manager._load(manager._run(args.run_id) / ("worker-" + args.task + ".json"))
                manager.restore(workspace, args.checkpoint)
                run = storage.transition(args.run_id, run.version, {"type": "workspace_restored", "task_id": args.task, "checkpoint": args.checkpoint})
        elif args.command == "diff":
            workspace = manager._load(manager._run(args.run_id) / "integration.json")
            destination = args.destination or manager._run(args.run_id) / "candidate.patch"
            manager.export_patch(workspace, destination)
            _print({"run_id": args.run_id, "patch": str(destination), "candidate_fingerprint": manager.fingerprint(workspace)})
            return 0
        elif args.command == "report":
            from .report import render_report
            destination = args.destination or manager._run(args.run_id) / ("report-" + uuid4().hex + ".json")
            render_report(args.run_id, destination, store=storage, workspace_manager=manager)
            if args.text:
                payload = json.loads(destination.read_text(encoding="utf-8"))
                print(_format_report_text(payload, destination))
            else:
                _print({"run_id": args.run_id, "report": str(destination)})
            return 0
        _print(_summary(run))
        return _exit(run) if args.command in ("resume", "revise") else 0
    except SystemExit as error:
        return int(error.code or 0)
    except Exception as error:
        from .controller import ApprovalRequired, RunNotReady
        if isinstance(error, ApprovalRequired):
            _print({"error": "approval-required", "detail": str(error)})
            return 2
        from .runtime import RuntimeUnavailable
        if isinstance(error, (RunNotReady, RuntimeUnavailable)):
            _print({"error": "needs-attention", "detail": str(error)})
            return 3
        if isinstance(error, (ValueError, KeyError, PermissionError, FileNotFoundError)):
            _print({"error": "invalid-invocation", "detail": str(error)})
            return 64
        _print({"error": "command-failed", "category": type(error).__name__})
        return 4
