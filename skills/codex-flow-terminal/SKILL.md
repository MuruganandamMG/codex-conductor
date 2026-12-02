---
name: codex-flow-terminal
description: Develop, debug, and verify Codex Flow's live orchestration terminal, including human decision forms, stage and agent visibility, and execution-provider adapters.
---

# Codex Flow terminal

Use this skill for changes to Flow itself. Discover the checkout from the current
workspace or Git root; require `src/codex_flow/` and `pyproject.toml`. Work on the
user's project through its normal workflow rather than treating that project as
the Flow source. Preserve existing local edits.

## Product behavior

- Keep a persistent composer and show stage cards from startup. Distinguish queued,
  running, blocked, completed, and unverified work. Never present planned execution
  as a live worker. Preserve the input draft and session-local recall during updates.
- Prefer visible buttons and forms for project selection, plan review/approval,
  recovery, manual acceptance/waivers, and patch/report review. Advanced slash
  commands may remain, but ordinary users should not need hashes, IDs, or quoting.
- Bind each decision to the run and exact plan hash or candidate shown in its form.
  Let the controller reject stale snapshots. Do not infer approval from navigation,
  selecting a folder, opening a report, or a model's output.
- Keep workers read-only to the human UI: inspect, expand, toggle raw, pause, cancel.
  Typed backend actions are distinct from worker stdin and shell command strings.
- Keep the stage overview visible at ordinary attention boundaries; explain the
  reason and expose relevant actions. Invalid planning output cannot be accepted
  or waived as a manual criterion. Recovery retains existing budgets and records.

## Source map and boundaries

Read the relevant files before editing: `tui.py` owns overview and controls;
`ui_dialogs.py` owns forms; `live.py` is presentation state; `backend.py` bridges
typed UI actions; `controller.py`, `runtime.py`, and `store.py` own execution and
durability. `process.py`, `windows_job.py`, and `privacy.py` enforce native ownership
and isolation. `capabilities.py` pins supported Codex behavior and authentication.

Do not weaken exact-hash approval, candidate-bound evidence, Windows Job/process
identity checks, ACLs, worktree ownership, fail-closed protocol validation, or
noninteractive CLI output/exit-code contracts to make a UI error disappear.
Release a quarantined slot only with positive stopped-process/job evidence.

## Agents and providers

Report provider, agent identity, parent identity, role/task, and status from actual
observations. Render nested agents independently when reported; do not invent
subagents to fill a dashboard. Current verified Codex worker controls disable
nested CLI agents. Flow's isolated stage workers are controlled by its controller.

Antigravity is planned unless the user explicitly requests execution integration.
Prepare an adapter contract without changing the project's agent provider or
configuration. A future adapter needs its own launcher/version/login capability
checks, noninteractive protocol, cancellation and Windows ownership, bounded
streams, safe tool/worktree scopes, durable attempts, and equivalent approval
semantics. A label or disabled UI option does not establish execution support.

## Verification

Run focused UI/backend checks with the checkout on `PYTHONPATH`, for example:
`python -m unittest discover -s tests -p test_live_ui.py` and the corresponding
`test_live_backend.py` checks. On Windows, process-identity checks should use a
direct native Python executable; a venv launcher may introduce another process.

Exercise real keyboard/click behavior: startup stages; folder selection including
spaces/Unicode; approve the displayed plan; stale plan/run/candidate rejection;
manual evidence; retry/cancel scope; modal draft preservation; raw inspection;
multiple worker/child-agent cards; and explicit unsupported-provider states.
Test that browsing and review never dispatch work. Use deterministic inference
fixtures and disposable repositories for writable lifecycle checks. Identify
which checks used live account inference and which used fixtures.

If delegation helps, use the installed `agy` CLI with `--effort medium` according
to the user's workflow preference. Scope delegated edits by file and use
session-only permissions when necessary; do not alter project provider settings.
