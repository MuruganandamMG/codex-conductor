# Adaptive Codex Orchestrator Implementation Plan

> **For agentic workers:** After approval, use Superpowers `subagent-driven-development` for independent bounded units or `executing-plans` for tightly coupled implementation. Steps use checkboxes. Do not execute this proposed plan before the user's approval.

**Goal:** Deliver a Windows-first local orchestrator with adaptive task graphs, controlled parallel Codex coding, durable project memory, verified integration, bounded repair and crash recovery through the user's existing ChatGPT login.

**Architecture:** Python owns durable state, scheduling, process/resource ownership and verification. Bounded Codex sessions propose plans, implement leaves and independently review candidates. SQLite and immutable artifacts preserve provenance; isolated Git worktrees and a serial integrator protect the user's checkout.

**Tech Stack:** Python 3.12+, standard library, Git, installed Codex CLI, SQLite WAL, TOML, JSON/JSONL, Windows Job Objects, `unittest`. Minimal packaging build dependency only if required by installation.

**Spec:** [Adaptive design](../specs/2026-11-30-adaptive-orchestrator-design.md).

**Status (2026-12-01):** Implementation and observed Windows acceptance are complete. The installed main live workflow passed scoped parallel coding, authenticated check handoff, task/final reviews and integration. Actual installed skill read and sandbox CLI launch passed. The separate live repair candidate passed both native checks and fresh independent final review with no findings. The full current suite passed 216 tests with one known Windows privilege skip. After the user instructed completion following the additional-call request, the same shared validation cap was revised to 25 and finished at 25/25 without counter resets. See the [acceptance evidence](../../verification/2026-11-30-windows-acceptance.md) for exact tests, exercised cases and operating limits; source implementation alone is not a universal compatibility guarantee.

**Plan revision:** This verification pass clarified active-run control requests, configuration revision commands, explicit process environment/cancellation inputs, Windows scope normalization and early live feasibility testing. These are proposed contracts; no runtime pass is implied.

## Global constraints

- Windows-first Python 3.12+ CLI named `codex-flow`.
- Proposed project root: `D:/CLI-Main`; runtime root: `~/.codex-flow`; installed skill: `~/.codex/skills/codex-orchestrate`.
- Use existing CLI-managed ChatGPT authentication; no API-key/provider fallback or separate API billing.
- Default maximum two simultaneous model processes; start with one until the two-worker compatibility gate passes.
- Default limits: three repair calls per task; eight repair calls per run (including integration and reviewer fixes); eighty total model calls per run; thirty minutes per model invocation; ten minutes per check; 200 executable tasks.
- Original live acceptance budget: at most twenty-four Codex calls total, at most two concurrent, shared across all demonstrations and probes. The final user-authorized review extended that same run to twenty-five total; all consumed counters were preserved.
- Preserve source bytes, staged index, staged/unstaged boundaries, untracked files and source branch.
- Full mode requires the matching approval hash before product edits. A material plan/policy revision requires renewed approval.
- No approval/sandbox/hook-trust bypass flags or global policy replacements.
- Local managed recovery commits are allowed after approval; unrelated source commits, pushes and deployment require task-specific authorization.
- Controller scheduling, SQLite and Git recovery are deterministic code. Agent assertions never substitute for evidence.
- A validated sequential core is a milestone, not fulfillment of this adaptive release.

## Review Focus

1. Worker tool processes may escape the immediate CLI process tree, including through daemon behavior. Task 2 must prove cancellation on this Windows host; otherwise the transport is blocked.
2. A dirty source tree can change while being captured; an integration can complete before its database acknowledgment. Tasks 3, 4 and 7 must reconcile both without data loss or duplicate effects.
3. Two clean independent patches can be incompatible together. Tasks 5 and 7 must run checks on the actual candidate combined tree and enforce shared-resource ownership.
4. A worktree can lose inherited instructions or desktop pipe dependencies; a discovered model can still reject inference. Tasks 2 and 10 must distinguish discovery from operational evidence.
5. Tests can mutate source, consume credentials, or perform non-replayable side effects. Tasks 6 and 8 must track the resulting fingerprint and retry contract, invalidate stale manual acceptance and stop ambiguous replay.

## File ownership map

Create files only as their owning task needs them. This is the proposed layout, not a request to generate empty scaffolding.

```text
pyproject.toml                         package/entry point and Python floor
README.md                             installation, usage, operational limits
src/codex_flow/
  __init__.py, __main__.py, cli.py      entry points and command presentation
  contracts.py, config.py              typed records, parsing, effective policy
  capabilities.py, routing.py          environment discovery and model rules
  process.py, windows_job.py           subprocess ownership and Windows APIs
  codex.py                            JSONL/output-contract execution adapter
  store.py, artifacts.py, privacy.py  SQLite, immutable files and private ACLs
  workspace.py                        source snapshots, worktrees, checkpoints
  graph.py, scheduler.py, resources.py  DAG validation, dispatch, host locks
  checks.py, review.py                 check evidence and independent review
  integration.py                      serial integration and reconciliation
  recovery.py, controller.py           workflow ownership and retry decisions
  memory.py, context.py                project knowledge and worker handoffs
  report.py                           evidence/patch/report presentation
  prompts/{plan,work,repair,review}.md stage-specific prompts
  schemas/{plan,worker,review}.json     CLI final-output schemas
skills/codex-orchestrate/
  SKILL.md, agents/openai.yaml         thin user-facing entry point
tests/
  support/fake_codex.py                deterministic local process fixture
  support/repos.py                    temporary Git fixtures
  test_contracts.py, test_config.py, test_routing.py
  test_process.py, test_codex.py, test_capabilities.py
  test_store.py, test_artifacts.py, test_workspace.py
  test_graph.py, test_scheduler.py, test_resources.py
  test_checks.py, test_review.py, test_integration.py
  test_recovery.py, test_memory.py, test_context.py
  test_cli.py, test_skill.py, test_acceptance.py
```

Combine small neighboring units if clearer, but keep the following contracts consistent. Use standard-library types/dataclasses and explicit validation; do not add a generic framework or arbitrary provider extension points.

## Shared contracts

Use UUID strings as run/attempt IDs and validated plan-local strings as task/criterion/check IDs. Paths are `pathlib.Path` inside Python and explicit UTF-8 strings in persisted JSON. UTC timestamps are recorded with timezone; CLI presentation uses the user's local timezone.

Records: `RunConfig`, `ExecutionPolicy`, `ApprovalInputs`, `RoleConfig`, `Budget`, `CapabilityReport`, `ModelCandidate`, `ModelSelection`, `Plan`, `TaskSpec`, `Criterion`, `CheckSpec`, `Workspace`, `AttemptSpec`, `AttemptResult`, `CheckEvidence`, `ReviewResult`, `IntegrationResult`, `RunRecord`, `ContextBundle`, `ControlRequest`.

- `TaskSpec`: ID, parent group, dependencies, write scopes, interface contracts, criteria/check IDs, skills, tools, resources, risk and priority.
- `CheckSpec`: ID, argv, relative cwd, timeout, criteria, resource names, replay safety and environment/provisioning contract.
- `AttemptResult`: attempt ID, exit status, terminal outcome, session ID, raw artifact references, validated output and categorized error. Missing output is never success.
- `CheckEvidence`: check ID, candidate fingerprint, command/config/environment hashes, result, logs and artifact hashes.
- `ReviewResult`: reviewed candidate fingerprint, findings with severity/location/reason/criterion/disposition, terminal outcome.
- `Workspace`: canonical owned root, repository identity, baseline/ref, worker task, parent integration commit and checkpoint.
- `ControlRequest`: immutable ID, run ID, requested action (`pause` or `cancel`), timestamp and observed/applied status; duplicate delivery is idempotent.
- Approval hash: canonical plan, captured baseline, policy/check registry, routing pools and skill/instruction revisions. Serialize canonically and hash SHA-256; never hash display Markdown as the authority.
- `ApprovalInputs`: `baseline_fingerprint`, `policy_hash`, `check_registry_hash`, `routing_pools_hash`, `instruction_manifest_hash`, `skill_manifest_hash`, `config_revision_hash`. Hash these controller-derived fields with the canonical plan; they must not be omitted or trusted from planner output.

## Milestone A — Trustworthy single-worker execution substrate

### Task 1: Configuration, contracts and routing rules

**Files:** `pyproject.toml`, entry points, `contracts.py`, `config.py`, `routing.py`; tests `test_contracts.py`, `test_config.py`, `test_routing.py`.

**Consumes:** Spec sections 2, 7, 10 and 11; local audit as discovery evidence only.

**Produces:** `load_config(repo: Path, overrides: dict[str, object]) -> RunConfig`; `parse_plan(payload: dict[str, object], config: RunConfig) -> Plan`; `plan_hash(plan: Plan, inputs: ApprovalInputs) -> str`; `select_model(task: TaskSpec, role: str, report: CapabilityReport, config: RunConfig) -> ModelSelection`.

- [x] Write tests for config precedence (CLI > selected project > global > defaults), exact numeric defaults, invalid/nonpositive limits, independent role settings and project policy that cannot widen authority. Assert changed command/scope/baseline/routing inputs change approval hash and display-only formatting does not.
- [x] Fix config discovery to `~/.codex-flow/config.toml` and repository `.codex-flow.toml`; explicitly supplied revision files are inputs to a new immutable revision, not silent overrides of an active approved run. Record resolved config origins without secret values.
- [x] Add routing cases: unavailable effort cannot dispatch; risk selects the configured pool; only an approved compatible fallback is eligible; quota never escalates; no exact model is invented from an abstract tier. Assert group nodes do not count as executable leaves and graph cap rejects 201 default leaves.
- [x] Run `python -m unittest discover -s tests -p test_config.py -v` and corresponding contracts/routing files; confirm new behaviors fail for the expected missing implementation.
- [x] Implement validated dataclasses/config parsing, canonical hashing and deterministic routing. Pin the effective provider/auth requirement; preserve default settings as unverified candidates until Task 2 evidence exists.
- [x] Re-run those three test files and inspect help/defaults. Initialize this tool's own Git repository only after approval; commit only the reviewed task files and planning artifacts belonging to it.

### Task 2: Capability discovery and owned Codex processes

**Files:** `capabilities.py`, `process.py`, `windows_job.py`, `codex.py`, output schemas, fake CLI fixture; corresponding tests.

**Consumes:** Task 1 records and exact role configuration.

**Produces:** `probe_environment(repo: Path, config: RunConfig, live: bool = False) -> CapabilityReport`; async `run_process(argv: list[str], cwd: Path, stdin_text: str | None, timeout_s: int, artifact_dir: Path, *, env: dict[str, str], cancel_event: asyncio.Event | None = None) -> AttemptResult`; async `run_stage(spec: AttemptSpec, context: ContextBundle) -> AttemptResult`.

- [ ] Write process fixtures covering UTF-8, spaces/Unicode/quotes/backticks/metacharacters in paths, noisy stdout+stderr, partial JSONL, unknown informational events, invalid final schema, no terminal result, nonzero exit, timeout and disk/log limit errors. Assert `shell=False` and literal argv preservation.
- [ ] Test effective model/effort/provider propagation, explicit read-only vs workspace-write permissions, no bypass flags, key/profile rejection in subscription-only mode and exact session identity. Use harmless fake sentinels for environment-precedence tests, not real credentials.
- [ ] Test that the caller supplies the explicit environment, checks receive no credential variables, environment values are not persisted in process specs/log summaries, and setting `cancel_event` interrupts a running process before its timeout. Stage and check adapters must pass these same keyword arguments.
- [ ] Add a real local child/grandchild cancellation fixture and a spawn/assignment race fixture on Windows. Prove no owned descendant continues after completion is reported; never select processes by name. Add a later live gate for actual Codex/daemon ownership and nested-delegation disabling.
- [ ] Implement native/verified-Node launcher discovery, pinned version/hash, concurrent stream capture, terminal/final-contract validation and race-free Windows process ownership. `doctor` performs only metadata/read-only checks by default; an optional bounded app-server initialize/model-list query must have no turn creation. A failed metadata query is discovery-unavailable, not inferred entitlement.
- [ ] Run focused tests in the actual Windows host. Document explicit outcomes for unsupported process ownership or transport behavior. Preserve existing config/hooks/skills; do not make global edits to get tests passing.

### Task 3: Durable records, artifacts and ownership

**Files:** `store.py`, `artifacts.py`, `privacy.py`, state/privacy-related test files.

**Consumes:** Versioned Task 1 contracts, Task 2 process identity records.

**Produces:** `ensure_private_root(root: Path) -> None`; `Store(path: Path)` with `create_run(config: RunConfig, request_ref: str) -> RunRecord`, `reserve_attempt(run_id: str, task_id: str, spec: AttemptSpec) -> str`, `transition(run_id: str, expected_version: int, event: dict[str, object]) -> RunRecord`, `read_run(run_id: str) -> RunRecord`; `write_artifact(root: Path, name: str, data: bytes) -> str` returning a verified artifact hash/reference.

- [ ] Write tests for transaction rollback, schema mismatch, migration backup, foreign-key violations, version races, two controllers claiming one run, artifact write interrupted before/after replace, missing referenced artifacts and orphan files. SQLite integrity checks must pass after each injected crash.
- [ ] Assert attempt reservations and repair/model counters survive crashes and cannot be double-spent by concurrent callers. Approval/history records are immutable revisions; changed settings cannot silently update an approved run.
- [ ] On Windows, test private-root DACL creation before any prompt/database write, inherited ACLs on SQLite/WAL/log files, rejection of permissive existing roots and junction/reparse-point roots, and no ACL changes outside the owned root. Add two-process migration/old-controller races: every active controller holds a compatible schema lease, migration requires the exclusive lease and no active workers, and start/resume cannot enter during it. SQLite backup/restore must include committed records still in uncheckpointed WAL, not merely create a backup file.
- [ ] Run the focused store/artifact tests to confirm expected failures.
- [ ] Implement local SQLite WAL/foreign keys/FULL sync, guarded transactional state changes, OS-backed run locks and immutable flushed/atomic artifacts. Recover orphan artifacts without promoting them to successful attempts. Keep volatile subprocess handles separate from durable records.
- [ ] Re-run tests including process termination/reopen fixtures. Verify database backup/unsupported-newer-schema behavior and local-only path checks; commit the reviewed task.
- [ ] Before Tasks 4–11, use Tasks 2–3's adapter/private artifact storage to perform the spec's bounded early live feasibility gate: actual saved-auth/schema behavior, negative role/tool probes and actual owned cancellation in a disposable repo. Charge every inference call against the shared twenty-four-call acceptance allowance and persist it. Failure of core ownership/restrictions stops further implementation pending a concrete transport/policy revision; do not discover that first in Task 12. CLI probe presentation can be completed later in Task 10.

### Task 4: Source snapshot, worker worktrees and checkpoints

**Files:** `workspace.py`, repository fixtures, `test_workspace.py`.

**Consumes:** Store/artifact APIs, process runner, canonical config policy.

**Produces:** `capture_baseline(repo: Path, run_id: str) -> Workspace`; `create_worker(run_id: str, task: TaskSpec, integration_head: str) -> Workspace`; `fingerprint(workspace: Workspace) -> str`; `checkpoint(workspace: Workspace, label: str) -> str`; `restore(workspace: Workspace, checkpoint_id: str) -> None`; `export_patch(workspace: Workspace, target: Path) -> None`.

- [ ] Create temporary repos containing staged and unstaged edits to the same file, delete/rename, untracked text/binary, ignored config, spaced paths and an unborn branch. Assert source bytes, original index/status and branch identity remain unchanged; selected nonignored inputs appear in the managed baseline.
- [ ] Inject a source edit during capture and a crash between ref/worktree creation and state persistence. Assert retry/reconciliation retains provenance without double creation or source reset. Add link/junction/outside-root, submodule and nested-repo rejection fixtures.
- [ ] Test two workers start at exact intended dependency heads; checkpoint/restore rejects source or wrong-owned directories; partial edits/untracked outputs are archived before restore. Binary patch replay must reproduce the candidate tree relative to baseline.
- [ ] Run red tests, then implement temporary alternate-index snapshotting, managed refs and per-run integration/per-leaf worktrees. Serialize shared Git administration. Do not copy ignored secrets/dependency trees. Record excluded required provisioning inputs explicitly.
- [ ] Re-run the full workspace suite, compare source index/file hashes after injected failures and inspect all path-operation guards. Recovery and cleanup never delete outside identity-checked owned roots.

## Milestone B — Adaptive parallel work and verified integration

### Task 5: Dependency graph, host resources and adaptive scheduler

**Files:** `graph.py`, `scheduler.py`, `resources.py`, graph/scheduler/resource tests.

**Consumes:** Validated plans, Store transitions, workspace identities, model-selection rules.

**Produces:** `validate_graph(plan: Plan, max_leaves: int) -> None`; `ready_tasks(plan: Plan, run: RunRecord) -> list[str]`; `dispatchable(run: RunRecord, config: RunConfig) -> list[str]`; async context manager `acquire_resources(names: tuple[str, ...], owner: str)`; `close_subscription_gate(reason: str) -> None`; async `scheduler_tick(run_id: str) -> RunRecord`.

- [ ] Test cycles, duplicate IDs, missing dependencies, hierarchy, unmapped requirements/criteria and deterministic critical-path/priority/ID order. Dependencies must be integrated, not merely worker-accepted. Quick mode is allowed only by the spec's exact gates; scope expansion creates a revision.
- [ ] Test two disjoint leaves may run together, same file/shared lockfile/interface scope serializes, and every nested result is checked against actual changed paths. A worker's out-of-scope diff cannot integrate automatically.
- [ ] Test Windows case/separator aliases, directory-descendant overlap, new output paths, existing junction ancestors, traversal, reserved device names and alternate data streams. Scope entries are relative file/directory paths without wildcards; canonicalization must prevent `src` and `SRC/module.py` from being scheduled as independent ownership.
- [ ] Use two controller processes to prove host-global two-model capacity and exclusive desktop/browser/integration resources; crash releases OS locks and recovered ownership requires process identity reconciliation. Unknown tool filtering prevents unattended desktop dispatch.
- [ ] Hard-kill a controller while its child/grandchild is live and a second controller requests admission. Assert its slot stays reserved/quarantined until owned activity is confirmed stopped. Persist a shared quota gate in one controller and assert another run cannot dispatch or reopen it; only explicit bounded recovery probing can reopen it. Exercise quota/launch races under the shared dispatch lock.
- [ ] Run red tests, then implement deterministic ready selection, persisted reservations and resource acquisition with stable lock ordering to avoid deadlock. Runtime worker native delegation is disabled where proven supported; marker/guard prevents nested controller startup.
- [ ] Run focused tests and a no-model synthetic 1,000-node DAG with an explicitly raised graph cap. Terminate/reopen the controller mid-graph and finish it, preserving counters, dependency order and slot maxima. Record measured scheduling time and assert no starvation in a finite acyclic graph. Default cap remains 200.

### Task 6: Check evidence and independent review

**Files:** `checks.py`, `review.py`, reviewer prompt/schema, check/review tests.

**Consumes:** Approved check registry, candidate workspace fingerprint, Stage adapter, criteria and budget reservations.

**Produces:** async `run_checks(checks: tuple[CheckSpec, ...], workspace: Workspace, run_id: str) -> list[CheckEvidence]`; `criteria_status(plan: Plan, evidence: list[CheckEvidence], manual: dict[str, str], fingerprint: str) -> dict[str, str]`; async `review_candidate(workspace: Workspace, context: ContextBundle) -> ReviewResult`; `waive_finding(run_id: str, finding_id: str, candidate_hash: str, reason: str) -> None`.

- [ ] Test passing/failing/missing executable/timeout, unapproved argv, cwd escape, credential stripping, shared test-port lock and declared non-replay-safe check behavior. Baseline failures are disclosed without being silently fixed or credited as passes.
- [ ] Assert a source-mutating test cannot verify its starting fingerprint, stale command/environment/source evidence cannot pass, and a human-only criterion needs matching fingerprint-bound acceptance/evidence. Any subsequent source change invalidates it conservatively.
- [ ] Test fresh review context against exact diff/criteria/evidence; malformed/missing review blocks completion; unresolved P0/P1/P2 block; P3 is reported. Human waiver requires an existing finding, current candidate hash and nonempty reason, is immutable/disclosed, and becomes stale after source change; worker output cannot create it. A one-leaf final review may fulfill both task and final review without duplicate calls.
- [ ] Run red tests, then implement checks through owned processes, captured environment/provisioning identity, structured review and conservative evidence invalidation. Reviewers receive no author-session history and cannot change permissions or mark checks passed by prose.
- [ ] Run focused suites and inspect generated evidence/report fragments for exact command, candidate identity, logs, omissions and manual decisions. No model inference is needed for these deterministic tests.

### Task 7: Serial integration and combined verification

**Files:** `integration.py`, `test_integration.py`.

**Consumes:** Accepted worker result commit, expected integration parent, Store intent transaction, checks/review and resource locks.

**Produces:** async `integrate_result(run_id: str, task_id: str, result_commit: str) -> IntegrationResult`; `reconcile_integration(run_id: str, intent_id: str) -> IntegrationResult`.

- [ ] Test parallel disjoint results integrate in stable order and correct dependency heads. A worker finishing on a stale parent must run compatibility/combined checks on the actual new candidate tree before integration is credited.
- [ ] Add a semantic-conflict fixture where both patches apply cleanly but combined tests fail; assert bounded integration repair or needs-attention, never false completion. Text conflicts retain both results without choosing a side automatically.
- [ ] Inject crashes before Git mutation, after mutation/before DB commit, and after DB commit. Assert exactly one accepted integration effect and reconciliation of refs/intent IDs; changed prerequisites block affected unfinished dependents.
- [ ] Run red tests, then implement a single integration writer, persisted intent with expected parent/result, candidate tree checks and immutable result provenance. Internal recovery commits stay on managed branches.
- [ ] Re-run integration/workspace suites. Export and replay the final binary patch in another disposable worktree and compare resulting trees; original user branch/index must remain intact.

## Milestone C — Recovery, project memory and practical entry points

### Task 8: Controller transitions, repair and restart reconciliation

**Files:** `controller.py`, `recovery.py`, planner/work/repair prompts and schemas, `test_recovery.py` and controller acceptance fixtures.

**Consumes:** Tasks 1–7; all model calls go through durable reservations.

**Produces:** async `start_run(repo: Path, request: str, config: RunConfig) -> RunRecord`; `approve_run(run_id: str, approval_hash: str) -> RunRecord`; `revise_run(run_id: str, config_file: Path) -> RunRecord`; async `advance_run(run_id: str) -> RunRecord`; `reconcile_run(run_id: str) -> RunRecord`; `submit_control(run_id: str, action: str) -> str` returning a control-request ID; async `apply_control_requests(run_id: str) -> RunRecord` owned by the executing controller.

- [ ] Test full planning/approval through a dependent multi-leaf graph, task checks/review, integration and final review. A changed approval hash must prevent work. Cooperative pause launches no new attempts; cancellation confirms owned work stopped and preserves resume history.
- [ ] With the foreground controller holding its run lock and a child still running, use a second CLI process to read status and submit pause/cancel. Assert submission does not wait on the long-lived ownership lock, requests survive restart, duplicates are idempotent, and the controller observes cancellation while awaiting the child using Task 2's event. CLI cancellation is reported as requested until owned process exit is confirmed. Idle approval/revision/restore/manual-decision operations reject concurrent execution.
- [ ] Test `revise_run` with a larger budget preserves usage, a below-usage budget blocks new dispatch, a changed scope/check/routing policy invalidates approval, and invalid input leaves the prior revision intact. Revision and approval do not launch workers; explicit resume is required.
- [ ] Test exactly three task repairs/eight run repairs/eighty total calls, including reviewer and integration fixes. Counters survive crash, resume, fallback and replanning. Exhaustion reports the exact budget/action instead of restarting it.
- [ ] Inject quota/auth/unavailable tool/model, timeout, unknown event, disk full, invalid output and crash after partial edits. Quota blocks new account dispatch; a transport retry occurs at most once only when replay safety is proven; ambiguous edits/checks/external actions require attention.
- [ ] Run red tests, then implement the guarded state machine, persisted operation reservations and process/workspace reconciliation. No global latest-session resume; optional exact session continuation cannot replace controller-owned records.
- [ ] Run full deterministic suites to this point and inspect generated failure/recovery instructions. Test two controllers cannot resume one active run or bypass a resource lease.

### Task 9: Persistent project memory and precise context handoffs

**Files:** `memory.py`, `context.py`, memory/context tests.

**Consumes:** Accepted interfaces, instruction/skill revisions, source commits, plan requirements and artifacts.

**Produces:** `record_decision(project_id: str, kind: str, content: str, provenance: dict[str, str]) -> str`; `invalidate_memory(project_id: str, changed_sources: tuple[str, ...]) -> list[str]`; `build_context(run_id: str, task_id: str, role: str) -> ContextBundle`.

- [ ] Test cross-session reload of architecture decisions and milestone/task summaries with source provenance. Changed prerequisite contracts, commits, skill files and instructions invalidate affected context before new dispatch.
- [ ] Assert source/project guidance outranks generated memory, summaries cannot widen permissions, and workers receive only relevant dependencies/interfaces/log tails instead of all prior chat output or hundreds of skill bodies.
- [ ] Add instruction-resolution fixtures for root/nested `AGENTS.md`, source parent guidance lost by a relocated worktree, explicit user constraints and changed files on resume. Preserve origins/precedence rather than blindly copying instruction files.
- [ ] Run red tests, then implement versioned local memory and context manifests with hashes. Save exact context references per attempt for diagnosis; limit model-generated summaries to what the run requires.
- [ ] Run memory/context/recovery tests and demonstrate an interrupted milestone continuing with current context and prior decisions. No vector store, extra service or embedding calls.

### Task 10: Standalone skill/tool compatibility and CLI commands

**Files:** `capabilities.py`, `cli.py`, `report.py`, CLI/capability tests; update README.

**Consumes:** Controller APIs, current capability matrix and report/evidence data.

**Produces:** All design-section-5 CLI commands; `render_report(run_id: str, destination: Path) -> None`; updated matrix per selected skill/tool.

- [ ] Write CLI tests for doctor/start/status/approve/resume/revise/pause/cancel/diff/accept/waive/restore/report, literal paths and explicit run IDs. `revise RUN --config FILE` uses Task 8's immutable revision API; pause/cancel submit Task 8 control requests rather than taking its ownership lock. `waive --finding ID --candidate HASH --reason-file FILE` uses Task 6's exact-candidate API and rejects stale/missing reasons. Exit codes: 0 successful command/query or accepted control request; 2 waiting approval; 3 paused/needs attention; 4 failed; 5 confirmed cancelled; 64 invalid invocation. A start/resume reaching completion uses 0; accepting a cancel request is not evidence that cancellation finished.
- [ ] Test changed config requires a versioned revision and renewed approval for changed contracts. Required unavailable tools block only affected tasks; optional fallback is used only when approved. Discovery status never becomes `tested` without evidence.
- [ ] Add negative role/tool fixtures: repository write denied in read-only roles, outside-worktree write denied in coding roles, inherited fake MCP/plugin external write denied, and hook/startup behavior constrained. Use supported per-invocation controls; prompt refusal is not enforcement. Incompatible filtering blocks the affected unattended configuration. Task 12 repeats relevant probes against the real CLI with disposable targets.
- [ ] From a sandboxed worker, attempt controller DB/artifact tampering and administrative `approve`, `accept`, `waive`, restore and policy-changing commands, including after deleting the worker marker. Assert no decision/state mutation occurs because the protected runtime is outside all writable worker roots/tools. Guard those administrative commands against worker markers as additional protection; markers are not the security boundary. Test that outer skill launch access is not inherited by workers.
- [ ] Test CLI/core reports include every requirement's evidence, final candidate identity, branch/patch, usage counts, review findings/waivers and manual acceptances. Scrub credentials from examples/log summaries and report log truncation/disk issues honestly.
- [ ] Run red tests, then implement selected skill/plugin discovery and instruction hashes, CLI presentation and local reports. Separately classify stdio MCP, HTTP MCP, OAuth, browser/desktop and hook dependencies; do not read token values or auto-install/authorize external tools.
- [ ] Re-run focused suites and all deterministic tests. Document desktop-bound tools that require the app/session, no universal unattended compatibility promise and no quota-reset guess.

### Task 11: Reusable skill, packaging and installation

**Files:** tracked skill and `agents/openai.yaml`, package metadata/launcher, `test_skill.py`, README install/recovery instructions.

**Consumes:** Stable installed CLI contract from Task 10; Skill Creator and writing-skills instructions read at execution time.

**Produces:** Validated discoverable `$codex-orchestrate` skill and `codex-flow` executable from an isolated environment.

- [ ] Use isolated baseline scenarios for: start a large request, approve a mismatched hash, resume explicit run, quota interruption and worker seeing the orchestration skill. Record observed behavior before authoring the final skill; do not invent failed baselines.
- [ ] Author the short skill: locate repo/controller, doctor/start, show exact plan/hash, approve only under actual user instruction, status/resume/report, preserve future-run permission boundaries. Scheduler/retry logic stays in Python. A worker run marker refuses nested controller starts.
- [ ] Read Skill Creator UI metadata reference, generate minimal metadata with implicit discovery left enabled, then run its `quick_validate.py` and focused behavior scenarios with fresh reviewers. Validation alone is not behavioral proof.
- [ ] Install into a dedicated virtual environment and user-level launcher only after deterministic tests pass. Preserve existing CLI/skill collisions; back up owned previous versions on upgrade. Acquire Task 3's exclusive schema lease for upgrade and refuse while any active older controller holds a lease. No edits to global Codex model/MCP/permission settings or third-party skill files.
- [ ] Verify from a fresh PowerShell process and fresh Codex session. Confirm help/status do not trigger inference, command resolution is stable, and uninstall removes only owned launcher/environment/skill files while retaining run data by default.

## Milestone D — Release validation and independent whole-system review

### Task 12: Real compatibility, fault recovery and release evidence

**Files:** `test_acceptance.py`, sanitized protocol fixtures, release report under `docs/verification/`, final operational documentation.

**Consumes:** Installed tool, all deterministic tests, fresh independent review; live calls share the approved twenty-four-call acceptance budget.

**Produces:** Evidence for every R1–R14 or an explicit release-blocking report.

- [ ] Run `python -m unittest discover -s tests -v` on Windows. All deterministic tests pass, including crash windows, semantic integration conflict, source preservation, host locks and owned descendants. Re-run SQLite integrity checks and patch replay verification.
- [ ] Complete bounded real `doctor --live` checks for selected model/effort and required tools, reusing Tasks 2–3's early feasibility evidence if its executable/policy/config inputs are unchanged. Repeat affected probes after relevant changes. Include harmless negative write/tool probes from Task 10 and hard-kill/admission from Task 5. Record account auth method without tokens; remaining subscription balance/tier stay unverified unless a supported account surface reports them. All early/final calls share the one twenty-four-call allowance.
- [ ] In a disposable repo, demonstrate one small request and a full approved two-worker request with a dependent integration task. Each worker edits a separate file, combined checks verify interaction, fresh review completes and source checkout remains intact. Prove actual overlap from process timestamps; do not infer parallelism from two queued tasks. If the account prevents overlap, report that blocker.
- [ ] Demonstrate a failed check/repair, a review-requested repair and renewed verification, sharing the same call budget. Simulate quota/crashes deterministically rather than exhausting usage. Confirm actual CLI cancellation/daemon ownership; unresolved ownership stops release or triggers a proposed transport revision.
- [ ] Have a fresh reviewer inspect the complete implementation and evidence for secret handling, Git/path safety, input validation, race conditions, stale acceptance, replay and budgets. Address blockers, rerun affected tests, and repeat final review for changed areas. Finish with a requirement-by-requirement report, installed paths, examples, known tool limits and retained demonstration branch. Do not call it production ready with an unpassed requirement or undisclosed waiver.

## Requirement coverage and release gates

| Requirement | Tasks | Required evidence |
| --- | --- | --- |
| R1 CLI + skill invocation | 10, 11, 12 | Fresh-shell and fresh-session demonstration |
| R2 exact plan approval | 1, 5, 8 | Hash/revision tests and full live run |
| R3 routing + subscription-only mode | 1, 2, 12 | Exact argv/auth-policy tests and selected live pair |
| R4 parallel coding + combined result | 4–7, 12 | Actual two-worker overlap, serialization and combined checks |
| R5 dirty source preservation | 4, 7, 12 | Original bytes/index/branch equality under injected failure |
| R6 recovery without duplicate effects | 2–4, 7, 8 | Crash-boundary reconciliation and durable counter tests |
| R7 bounded repair/review | 1, 6, 8, 12 | Counter tests, targeted repairs, renewed evidence |
| R8 honest acceptance | 1, 6, 8, 10 | Stale/missing/manual/review failure cases |
| R9 owned cancellation | 2, 8, 12 | Actual Windows descendants/daemon ownership stopped |
| R10 project memory | 9 | Cross-session provenance and invalidation fixtures |
| R11 tools/instructions | 2, 9, 10–12 | Standalone required-tool matrix and inherited instructions |
| R12 final evidence report | 6, 7, 10, 12 | Final-tree-bound requirement/report/patch |
| R13 scheduler scale | 5 | 1,000-node raised-cap synthetic run with mid-DAG recovery, no model calls |
| R14 installation + upgrade | 3, 11, 12 | Clean install, backup, unsupported schema and collision tests |

## Implementation order and delegation

Build A → B → C → D. Do not enable parallel worker dispatch until owned processes, durable attempts, source preservation and resource locking pass. Within milestones, delegate only genuinely independent units with explicit file ownership: for example Task 3 storage and Task 4 Git exploration can be reviewed independently after their contracts are fixed. Shared contracts, controller transitions and integration have one owner. Use fresh reviewers for process/Git recovery and the complete release.

Recommended implementation approach: focused subagent work for separable units plus one integrating owner. Avoid a fresh agent for every small edit and avoid unbounded native agent trees. Tests and verification are proportional to the persistence/concurrency risks, not superficial test-count targets.

## Plan self-review and approval

Before presenting this plan, check requirement coverage, interface names, step ambiguity, defaults versus the design, review-focus cases and link integrity. The independent builder check and re-verification results are recorded in the audit file. Planning verification does not prove the future tool works.

The user instructed work to start using agents after review. That authorizes the local Python CLI plus thin skill, SQLite, controlled parallel worktrees and serial integration, recorded budgets, managed local checkpoints, existing subscription-only authentication, isolated installation and bounded live acceptance calls. Task checkboxes track implementation; authorization does not waive capability checks, independent review or release acceptance. Broader scope, provider/billing changes and unrelated external actions are outside it.
