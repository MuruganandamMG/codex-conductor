# Sequential Codex Orchestrator Implementation Plan

> For agentic workers, use `superpowers:executing-plans` to implement this plan task by task. Keep runtime model execution sequential. Implementation can use focused independent reviews. Checkboxes track implementation after user approval.

**Goal** — Build a globally reusable local Codex workflow with per-stage model settings, verifiable outcomes, bounded repair, durable resume, and a thin skill entry point.

**Architecture** — A Python CLI owns the run state, subprocesses, Git workspace, and verification evidence. Codex sessions perform bounded planning, editing, debugging, and review. A discoverable skill invokes the same CLI.

**Tech stack** — Python 3.12+, standard library, Git, the installed Codex CLI, TOML configuration, JSON/JSONL artifacts, and `unittest`. Windows is the acceptance platform.

**Spec** — [Sequential Codex Orchestrator Design](../specs/2026-11-30-design.md).

**Approval state** — Draft. This document authorizes no implementation until the user approves it.

## Global constraints

- Proposed project root is `D:/CLI-Main`.
- Global config/runtime root is `~/.codex-flow` and the new skill installs at `~/.codex/skills/codex-orchestrate`.
- All model work is sequential. One persistent worktree is used per run.
- Source branches, existing source files, and the original staging index are preserved.
- Existing ChatGPT login is reused. Model and tool access must be probed, not assumed.
- Stage model/effort defaults inherit current settings. Unsupported combinations fail with evidence.
- Default limits are three repairs per task, six repairs per run, thirty model calls per run, thirty minutes per model invocation, and ten minutes per check.
- Approval-bypass and hook-trust-bypass flags are excluded.
- New workflow logic receives focused regression tests before implementation. Most tests use a deterministic fake Codex process and temporary Git repositories.
- Local checkpoint commits are permitted within managed run state. Source commits, pushes, merges, and publishing need task-specific authorization.
- Every task ends with focused verification and a diff review. Commit the new tool's implementation only when authorized, never stage the portfolio's unrelated edits.

## Review focus

1. Paths with spaces, Unicode, quotes, and shell metacharacters must reach child processes intact. Task 2 owns these tests.
2. An interrupted attempt can have valid partial edits, stale evidence, and no terminal event. Tasks 3 and 6 own reconciliation tests.
3. Dirty source snapshots must preserve staged/unstaged boundaries and untracked files without race-driven data loss. Task 4 owns these tests.
4. Cached desktop tool availability and stale model/skill choices must not be mistaken for current capabilities. Tasks 1, 2, and 7 own these tests.
5. A zero-exit child, a review message, or an old test result must not incorrectly complete a task. Tasks 5, 6, and 8 own these tests.

## Proposed files

```text
pyproject.toml
README.md
src/codex_flow/__init__.py
src/codex_flow/__main__.py
src/codex_flow/cli.py
src/codex_flow/config.py
src/codex_flow/contracts.py
src/codex_flow/capabilities.py
src/codex_flow/processes.py
src/codex_flow/codex.py
src/codex_flow/state.py
src/codex_flow/workspace.py
src/codex_flow/verification.py
src/codex_flow/workflow.py
src/codex_flow/report.py
src/codex_flow/prompts/plan.md
src/codex_flow/prompts/implement.md
src/codex_flow/prompts/debug.md
src/codex_flow/prompts/review.md
src/codex_flow/schemas/plan.json
src/codex_flow/schemas/stage-result.json
skills/codex-orchestrate/SKILL.md
skills/codex-orchestrate/agents/openai.yaml
tests/fake_codex.py
tests/test_config.py
tests/test_capabilities.py
tests/test_processes.py
tests/test_codex.py
tests/test_state.py
tests/test_workspace.py
tests/test_verification.py
tests/test_workflow.py
tests/test_skill.py
tests/test_end_to_end.py
```

Files can be combined if the first implementation is clearer that way. Keep the contracts below stable across tasks. Do not create unused extension interfaces.

## Task 1 — Establish configuration and run contracts

Create `pyproject.toml`, package entry points, `config.py`, `contracts.py`, and the config tests. Document the commands and initial configuration in `README.md` as they become usable.

Interfaces are `load_config(repo: Path, overrides: dict) -> RunConfig`, `parse_plan(payload: dict) -> Plan`, and `parse_stage_result(payload: dict) -> StageResult`. Use typed records for StageConfig, Task, Criterion, CheckSpec, AttemptResult, CheckResult, Workspace, RunState, and CapabilityReport.

A check specifies an ID, argv list, relative cwd, timeout, and criterion IDs. A plan specifies a schema version, request hash, mode, tasks, skills, checks, scope, and human criteria. State stores its schema version, immutable run identity, config revisions, approval hash, stage/task, counters, workspace, attempts, and artifact references. Unknown required schema versions produce needs-attention.

- [ ] Write config tests asserting precedence, independent stage settings, inherited empty values, numeric budget bounds, invalid cwd rejection, and explicit handling of an unknown schema version.
- [ ] Run `python -m unittest discover -s tests -p test_config.py -v` and confirm the intended missing behavior fails.
- [ ] Implement the config and contract parsers. Reject duplicate task/check IDs, unknown dependencies, dependency cycles, and criteria without a verifier or human-inspection entry.
- [ ] Run the focused tests and review the default config and help text. The CLI entry point must support help without starting a model session.

## Task 2 — Build the capability and process adapter

Create `capabilities.py`, `processes.py`, `codex.py`, schemas, fake Codex, and their tests.

Interfaces are `probe_environment(repo: Path, config: RunConfig, live: bool = False) -> CapabilityReport`, `run_process(argv: list[str], cwd: Path, stdin: str | None, timeout_s: int, artifact_dir: Path) -> AttemptResult`, and `run_stage(stage: str, context: dict, config: StageConfig, workspace: Workspace, artifact_dir: Path) -> AttemptResult`.

- [ ] Write fake-process tests for UTF-8 stdin, paths with spaces, quotes and backticks, simultaneous noisy stdout/stderr, partial JSONL lines, unknown informational events, malformed final JSON, nonzero exit, and apparent success without a terminal result.
- [ ] Add tests proving independent model/effort/profile arguments arrive intact, unsupported flags/settings are actionable, and wrapper discovery never requires `shell=True`.
- [ ] Test that inherited effective model/effort settings are captured and remain stable after a global config edit. An unresolved setting must come from probe evidence or an explicit user configuration.
- [ ] Add timeout/cancel tests that launch a child and grandchild and confirm both stop before the runner reports termination. Use Windows Job Objects and mock host APIs only for unavailable-platform tests.
- [ ] Run the focused tests to expose the missing adapter, then implement native/Node launcher resolution, argv construction, concurrent log draining, terminal-event validation, structured-result parsing, and owned-process cleanup.
- [ ] Implement `doctor` read-only checks. `doctor --live` uses tiny calls in a disposable repo after approval, explicitly testing the selected model/effort pairs, schemas, and required tools.
- [ ] Run focused tests. Capture a small sanitized example of the actual event/error shapes during the later live acceptance task. Do not turn unknown error strings into success.

## Task 3 — Persist runs and enforce single ownership

Create `state.py` and state tests. Interfaces are `create_run(request: str, config: RunConfig) -> RunState`, `save_state(state: RunState) -> None`, `load_state(run_dir: Path) -> RunState`, and context manager `run_lock(run_dir: Path)`.

- [ ] Write tests for atomic replacement, a crash before replacement, truncated state, schema mismatch, lock contention, and release after process exit.
- [ ] Include tests that preserve attempt counters and the exact approval hash through pause/resume, and require a config revision before changed settings can be used.
- [ ] Run the tests to see failures, then implement same-directory write/flush/replace, OS-backed exclusive locks, immutable request/config artifacts, and append-only diagnostic events.
- [ ] Run focused tests and verify that the state file can reconstruct progress without depending on conversational history.

## Task 4 — Capture the input safely and prepare one worktree

Create `workspace.py` and workspace tests. Interfaces are `prepare_workspace(repo: Path, run_dir: Path, run_id: str) -> Workspace`, `fingerprint_workspace(workspace: Workspace) -> str`, `checkpoint(workspace: Workspace, label: str) -> str`, `restore_checkpoint(workspace: Workspace, checkpoint_id: str) -> None`, and `export_patch(workspace: Workspace, destination: Path) -> None`.

- [ ] Build a newly initialized repository fixture and assert that a parentless managed baseline preserves the unborn source branch, source files, and index. Also build temporary repo fixtures with staged edits, unstaged edits to the same file, deletion, rename, untracked text/binary files, ignored files, and a path containing spaces.
- [ ] Assert baseline capture includes intended tracked/nonignored inputs while original source bytes, branch, status, and index remain unchanged. A source edit during capture must invalidate capture.
- [ ] Assert rejected outside-root links, submodules, and nested repos get a clear outcome. Confirm ignored configuration/dependencies are excluded and reported.
- [ ] Assert repeat preparation reuses the same worktree, checkpoint restore refuses a source checkout or wrong worktree identity, and failed changes are archived before restore.
- [ ] Run the tests, then implement an alternate Git index snapshot, internal baseline ref, `codex/flow-RUN` branch, one managed worktree, checkpoints, and binary-capable final patch export.
- [ ] Re-run all workspace tests. Confirm source-index integrity after both a successful run and a deliberately interrupted preparation.

## Task 5 — Execute checks and bind evidence to the code

Create `verification.py`, `report.py`, and verification tests. Interfaces are `run_checks(plan: Plan, workspace: Workspace, artifact_dir: Path) -> list[CheckResult]`, `evaluate_criteria(plan: Plan, results: list[CheckResult], accepted_manual: set[str], fingerprint: str) -> dict`, and `write_report(state: RunState, destination: Path) -> None`.

- [ ] Write tests for a passing command, nonzero exit, missing executable, timeout, unapproved command ID, cwd escaping the worktree, and stale fingerprints.
- [ ] Assert that passing tests cannot satisfy a human-only visual criterion. Explicit human acceptance must be recorded by criterion ID with a note.
- [ ] Assert that changing files after tests invalidates their evidence and that baseline failures are disclosed without being called introduced or silently repaired.
- [ ] Run the tests, then implement check execution through Task 2's runner, scoped criteria evaluation, failure fingerprints, and reports linked to logs and code fingerprints.
- [ ] Run focused tests. Reports must distinguish verified, failed, unavailable, stale, and human-accepted results.

## Task 6 — Implement sequential execution, repair, and resume

Create `workflow.py`, stage prompts, and workflow tests. Interfaces are `start_run(repo: Path, request: str, config: RunConfig) -> RunState`, `approve_run(run_dir: Path, plan_hash: str) -> RunState`, `advance_run(run_dir: Path) -> RunState`, and `reconcile_run(run_dir: Path) -> RunState`.

- [ ] Write a full fake-run test from plan approval through two implementation tasks, verification, fresh review, and report.
- [ ] Test a short quick-mode task, unknown-scope fallback to full, expanded-scope reapproval, and stale-plan approval rejection.
- [ ] Test three failed repairs on one task, six across a run, review-requested fixes sharing those counters, model-call exhaustion, and counters surviving restart.
- [ ] Test usage-limited pause, authentication failure, missing model/tool, timeout, malformed output, unknown error, and crash after file edits but before a success event.
- [ ] Test reconciliation retaining partial edits, rerunning safe checks, avoiding ambiguous editing replay, and preventing a second controller from resuming an active run.
- [ ] Test optional fallback routing only when explicitly configured and available. It must consume existing budgets and must not treat quota exhaustion as a model-quality problem.
- [ ] Run the tests, then implement the state machine and task dependency order using Tasks 1–5. Persist a running attempt before launch and its result after validation.
- [ ] Implement fresh review against the captured baseline. A reviewer requests targeted fixes or accepts criteria, but only controller evidence can finalize completion.
- [ ] Run workflow tests and inspect failure reports for a specific recovery action in every non-complete outcome.

## Task 7 — Finish the CLI and reusable skill

Complete `cli.py`, `README.md`, the skill template and UI metadata, and skill tests. Wire every command listed in the design to the preceding interfaces.

- [ ] Add CLI tests for start, status, approve, resume, pause, cancel, diff, restore, and manual acceptance of a criterion. Use explicit run IDs and plan hashes.
- [ ] Implement human-readable output and an optional machine-readable JSON mode. Exit codes are 0 for complete/successful query, 2 for awaiting approval, 3 for paused/needs-attention, 4 for failed, 5 for cancelled, and 64 for invalid invocation.
- [ ] Add an explicit config-update path for resume which archives the previous effective config and revalidates changed models, skills, checks, and scope. Changed check/scope contracts require plan approval again.
- [ ] Resolve required skill names/paths from the target environment and selected plugin metadata. Record hashes and recheck changed inputs on resume.
- [ ] Use Skill Creator and Superpowers writing-skills to author `codex-orchestrate`. Test representative baseline prompts, then check that the skill starts the right run, reports pending approval, resumes the explicit run, and preserves existing permission boundaries.
- [ ] Implement a worker run marker and nested-controller guard. Test that loading the new skill inside a worker cannot recursively start another flow.
- [ ] Validate the skill using the installed creator's validator. Only then install its copy at the proposed user-skill path. Preserve any existing skill of that name and report a collision.
- [ ] Install the CLI in an isolated virtual environment with a user-level launcher. Verify invocation from a fresh terminal without relying on the portfolio's working directory or replacing global Codex configuration.

## Task 8 — Validate recovery and real CLI compatibility

Create `tests/test_end_to_end.py` and finish the usage/recovery documentation. Use `superpowers:verification-before-completion` and a fresh code review before claiming completion.

- [ ] Run `python -m unittest discover -s tests -v`. All deterministic tests must pass, including injected crashes and Windows process-tree cleanup.
- [ ] In a disposable repo, run a tiny complete real Codex flow using the current login and inherited model. Record actual CLI version, schema result, skills loaded, and available required tools.
- [ ] Run a real full-mode task through plan approval. Confirm no product edits happen before approval and that the final report covers every criterion.
- [ ] Demonstrate a deliberate failing check followed by a successful repair and renewed review. Confirm the patch applies to the captured baseline in another disposable worktree.
- [ ] Simulate a quota event and a controller crash with the fake adapter. Resume both and verify their counters and partial edits. Do not intentionally consume the subscription to test exhaustion.
- [ ] Test each user-selected nondefault model/effort pair once. If any is unavailable, report the limitation and preserve the user's selection until they choose a replacement.
- [ ] Exercise the installed skill from a fresh Codex session in the disposable repo. Confirm selected skills and tools work outside the original desktop session.
- [ ] Review the complete tool diff for accidental secret copying, shell-string interpolation, ignored failures, stale evidence, unbounded loops, and destructive source operations.
- [ ] Produce a final report with installed paths, verified commands, examples, remaining limitations, and a complete demonstration run. Retain the demo branch/worktree for inspection.

## Evidence required before calling the tool complete

| Requirement | Owning tasks | Evidence |
| --- | --- | --- |
| Per-stage model/effort settings | 1, 2, 8 | Exact fake argv assertions and real selected-pair probes |
| Real checks and acceptance coverage | 5, 6, 8 | Commands/logs bound to a final fingerprint |
| Bounded repair/escalation | 6 | Counter tests across review, crash, and resume |
| Usage pause/resume | 3, 6, 8 | Simulated event and successful continued run |
| Original dirty-work preservation | 4, 8 | Byte/index/status equality and replayable patch |
| Windows process handling | 2, 8 | Metacharacter and child/grandchild cleanup tests |
| Adaptive scope and approval | 1, 6, 8 | Quick/full routing and stale approval tests |
| Skills and plugin compatibility | 2, 7, 8 | Discovery plus standalone capability demonstration |
| Global CLI and skill entry points | 7, 8 | Fresh-terminal and fresh-session demonstration |
| Honest completion and report | 5, 6, 8 | Stale/missing evidence cannot complete a run |

## Execution and approval

Recommended implementation method is native sequential development with focused reviews of process/Git recovery and a final independent review. The runtime itself remains sequential. Model choices for implementing this tool follow the session unless the user selects otherwise.

The user requested review before implementation. Present the design, defaults, task order, and acceptance tests, then wait for approval. No product scaffolding, installation, configuration changes, or real model probes belong in this planning turn.
