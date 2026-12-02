# Unified live orchestration terminal

The user approved Textual on 2026-12-02, including dependency packaging changes.
This design supersedes the native-chat handoff and line-shell portions of the
2026-12-01 terminal CLI plan. Its unrelated maintenance backlog remains separate.

## Runtime boundaries

- `shell.py` lazily opens `tui.FlowApp`. Bare invocation, `shell`, and `chat` use
  the same terminal. Redirected bare invocation still prints help. Ordinary
  commands retain their parser, JSON output, lifecycle logic, and exit codes.
- `backend.FlowBackend` runs an asyncio service on a dedicated thread. UI input
  submits commands without running SQLite, Git, or inference on the UI loop.
  Pipeline-changing actions are serialized; read-only questions and control
  requests remain available. No code attaches stdin to an active worker.
- `chat.ask` performs capability-verified read-only `codex exec` turns. Prompts
  arrive through stdin. Bounded conversation context stays in memory. Validated
  output answers, requests clarification, or classifies a change. The original
  user request goes to planning; model-rewritten text cannot expand its scope.
- Existing controller/runtime APIs remain authoritative for plan hashes,
  candidate fingerprints, model admission, managed worktrees and human evidence.
  Neither raw output nor the presentation reducer can authorize execution.

## Observation

`telemetry` provides an optional context-scoped observer, captured before pipe
reader threads start. Observer failures do not alter execution. The process
runner retains its byte caps, logs, deadlines, and owned Windows Job termination.
Live JSONL parsing supplies provisional command/file/activity previews; final
protocol validation is still required before accepting a result.

Committed store transitions publish run snapshots after their transaction closes.
Runtime attempt and check events supply task/stage attribution and repair/check
status. Existing run records need no schema migration. An attached UI refreshes
durable state automatically and reads validated private attempt log locations.

The raw preview queue and per-card buffers are bounded. Under load only preview
events may be dropped; retained model/check logs and durable events remain
authoritative. Large raw logs can be inspected in disk-backed 16 KiB pages per stream.
Terminal controls and bidi controls are neutralized, and Rich markup is rendered
literally. Test counts are not inferred from check counts.

## Interaction

The input bar stays visible in overview, inspector, and decision details.
Cards show five structured lines by default; raw output is optional.

| Control | Action |
| --- | --- |
| F6 / Shift+F6 | Select next / previous card |
| Tab | Navigate focusable controls |
| F2 | Toggle structured / raw output |
| F3 | Expand selected card |
| F4 | Focus input |
| Esc | Return to overview |
| Page Up / Down | Scroll inspector |
| Ctrl+Page Up / Down | Read older / newer retained log pages |
| Ctrl+P | Request run-wide pause |
| Ctrl+X | Request run-wide cancellation |
| Ctrl+C | Clear a draft; with no draft, request cancellation |
| /exit or Ctrl+Q | Cancel owned work, wait for shutdown, then restore terminal |

Plan approval, actionable failure/manual-evidence boundaries, and final candidate
review foreground an inspector without discarding the input draft. Approval
requires `/approve EXACT_PLAN_HASH`. Manual acceptance and waivers require exact
candidate fingerprints and inline evidence/reasons or evidence/reason files. Pause requests do not imply an
immediate stop; existing stage-boundary and controller acknowledgement semantics
remain intact. Exhausted budgets are not silently increased: `/revise --config`
requires renewed approval. `/resume` uses existing conservative reconciliation.

## Packaging and acceptance

Textual and transitive dependencies are pinned in `requirements-ui.lock`.
The owned installer stages hash-verified wheels before replacement, supports an
offline wheelhouse, validates imports, and records dependency files in the
ownership manifest. No package download happens at terminal startup.

Acceptance includes headless keyboard/resize tests, request routing, exact-hash
rejection, control acknowledgement, streaming UTF-8/protocol validation, complete
existing regression coverage, and disposable installation/PowerShell launchers.
Live account inference and classic console hosting must be reported separately
from offline fixtures; a headless test is not evidence of native-console rendering.
