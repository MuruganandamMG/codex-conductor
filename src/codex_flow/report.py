"""Evidence-based local reports; no request bodies, environment or raw logs."""
import json
import hashlib
import os
from pathlib import Path
import re

from .contracts import canonical_data
from .recovery import latest_event, run_state
from .workspace import WorkspaceManager


_SECRET = re.compile(r'(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|token|password|secret|authorization)\s*[=:]\s*["\x27]?)([^\s"\x27&,;]+)')
_BEARER = re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*')
_URL_USER = re.compile(r'(https?://)[^/\s@]+@', re.I)


def redact(value):
    if isinstance(value, dict):
        return {str(key): ("[REDACTED]" if re.fullmatch(r'(?i)(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|token|password|secret|authorization|environment|env)', str(key))
                          else redact(item)) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        result = []
        hide_next = False
        for item in value:
            result.append("[REDACTED]" if hide_next else redact(item))
            hide_next = isinstance(item, str) and bool(re.fullmatch(
                r'(?i)--?(?:api[-_]?key|access[-_]?token|refresh[-_]?token|client[-_]?secret|token|password|secret|authorization)', item))
        return result
    if isinstance(value, str):
        return _URL_USER.sub(r'\1[REDACTED]@', _SECRET.sub(r'\1[REDACTED]', _BEARER.sub('Bearer [REDACTED]', value)))
    return value


def report_data(run_id: str, *, store, workspace_manager=None):
    run = store.read_run(run_id)
    manager = workspace_manager or WorkspaceManager(store.path.parent)
    workspace = manager._load(manager._run(run_id) / "integration.json")
    candidate = manager.fingerprint(workspace)
    plan_event = latest_event(run, "plan_ready")
    plan = plan_event.get("plan", {}) if plan_event else {}
    checks = []
    for event in run.events:
        if event.get("type") in ("checks_recorded", "check_recorded"):
            evidence = event.get("evidence", [])
            checks.extend(evidence if isinstance(evidence, list) else [evidence])
    manual = [event for event in run.events if event.get("type") == "manual_acceptance" and event.get("actor") == "human" and event.get("evidence_ref") and event.get("candidate_fingerprint") == candidate]
    requirements = []
    for requirement in plan.get("requirements", []):
        criteria = []
        for criterion in plan.get("criteria", []):
            if criterion.get("requirement_id") != requirement["id"]:
                continue
            assigned = [check for check in plan.get("checks", []) if criterion["id"] in check.get("criterion_ids", [])]
            evidence = [item for item in checks if item.get("candidate_fingerprint") == candidate and item.get("check_id") in {check["id"] for check in assigned}]
            latest = {item["check_id"]: item for item in evidence}
            accepted = any(item.get("criterion_id") == criterion["id"] for item in manual)
            status = ("human-accepted" if criterion.get("manual") and accepted else
                      "verified" if not criterion.get("manual") and assigned and
                      all(latest.get(check["id"], {}).get("status") == "passed" and
                          latest.get(check["id"], {}).get("command_hash") == hashlib.sha256(json.dumps(check, sort_keys=True,
                              separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
                          for check in assigned) else "unverified")
            criteria.append({"id": criterion["id"], "status": status, "manual": bool(criterion.get("manual")),
                             "checks": assigned, "evidence": evidence})
        requirements.append({"id": requirement["id"], "description": requirement.get("description", ""), "criteria": criteria})
    reviews = [event for event in run.events if event.get("type") == "review_recorded"]
    waivers = [event for event in run.events if event.get("type") == "finding_waived"]
    integration = latest_event(run, "task_integrated")
    issues = [event for event in run.events if event.get("type") in ("needs_attention", "artifact_issue", "logs_truncated", "disk_issue", "integration_needs_attention")]
    return redact(canonical_data({"run_id": run_id, "state": run_state(run), "version": run.version,
        "candidate_fingerprint": candidate, "baseline": workspace.baseline, "branch": f"refs/codex-flow/{run_id}/integration" if integration else workspace.ref,
        "baseline_ref": workspace.ref,
        "integration_commit": integration.get("integration_commit") if integration else None,
        "patch": str(manager._run(run_id) / "candidate.patch"), "patch_exported": (manager._run(run_id) / "candidate.patch").is_file(),
        "config_revision": run.config.revision_hash, "approval_hash": plan_event.get("approval_hash") if plan_event else None,
        "requirements": requirements, "actual_checks": checks, "reviews": reviews, "waivers": waivers,
        "manual_acceptances": manual, "usage": {"model_calls": run.model_calls, "repair_calls": run.repair_calls, "tokens": None,
          "account_usage": "Unavailable; local counts are charged model attempts.",
          "limits": canonical_data(run.config.budget)}, "issues": issues, "excluded_inputs": workspace.excluded_inputs,
        "tools": [{"task_id": task["id"], "tool": tool, "status": "unverified",
                   "classification": ("browser/desktop" if tool in ("browser", "desktop") else
                       "MCP transport/auth requires capability evidence" if "mcp" in tool.lower() else "configured tool"),
                   "optional_fallback": "only an approved task contract can authorize fallback"}
                  for task in plan.get("tasks", []) for tool in task.get("tools", [])],
        "limitations": ["Only current-candidate evidence verifies a criterion.",
          "A completed state alone is not requirement evidence.",
          "Desktop/browser/OAuth tools can require an active app or user session.",
          "Discovery does not prove unattended tool compatibility; no quota-reset time is inferred." ]}))


def render_report(run_id: str, destination: Path, *, store=None, runtime_root=None, workspace_manager=None) -> None:
    if store is None:
        from .store import Store
        from .config import prepare_default_runtime_root
        root = runtime_root or prepare_default_runtime_root()
        store = Store(root / "store.db")
    manager = workspace_manager or WorkspaceManager(runtime_root or store.path.parent)
    from .workspace import _safe_path
    destination = _safe_path(destination)
    workspace = manager._load(manager._run(run_id) / "integration.json")
    if destination.is_relative_to(workspace.repository) or destination.is_relative_to(workspace.root):
        raise ValueError("Report destination must be outside source and candidate checkouts")
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(report_data(run_id, store=store, workspace_manager=manager), indent=2, sort_keys=True, ensure_ascii=False)
    with destination.open("x", encoding="utf-8") as output:
        output.write(data + "\n")
