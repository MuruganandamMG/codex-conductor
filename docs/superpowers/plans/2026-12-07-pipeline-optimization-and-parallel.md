# Pipeline Optimization, Parallel Compatibility, and Output Readability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate the Git fingerprinting bottleneck, add production two-worker parallel compatibility probing, optimize token/context/model-call usage, surface hook/MCP isolation diagnostics, and improve TUI/CLI output readability.

**Architecture:** Five cohesive, backward-compatible updates across `workspace.py`, `runtime.py`/`hybrid.py`/`context.py`, `capabilities.py`, and `live.py`/`tui.py`/`cli.py`/`report.py`, verified by unit tests and a full regression + bounded live check.

**Tech Stack:** Python 3.12+, `asyncio`, `hashlib`, `subprocess` (Git), `sqlite3`, Textual TUI, `unittest`.

**Spec:** [2026-12-07-pipeline-optimization-and-parallel-design.md](../specs/2026-12-07-pipeline-optimization-and-parallel-design.md)

## Global Constraints

- Windows-first Python 3.12+; preserve `shell=False` direct argv execution and Windows ACL/reparse checks.
- `WorkspaceManager.fingerprint()` must return the exact 40-char Git tree SHA-1 matching `git rev-parse <commit>^{tree}`.
- `_parallel_proven` must require two distinct `attempt_ids` with `attempt_finished (completed)`, `worker_spawned` (`pid > 0`, `creation_filetime > 0`), `overlap_proven=True`, matching `config_revision_hash` and `launcher_hash`.
- `_review_check_evidence()` must keep the `'Controller check evidence (JSON):\n'` section and secret-scrubbing behavior intact.
- CLI JSON tests (`start`, `run`, `config`, `doctor`, `status --json`) must continue passing without breaking existing JSON consumers.

## Review Focus

- Pure-Python Git tree hash with nested directories and Git's `name + "/"` tree-entry sort order (e.g., `foo` file vs `foo-bar` dir vs `foo/` dir).
- Parallel compatibility probe failure/non-overlap handling: must fall back to serial (`verified=False`) without breaking runs, while still failing closed on `cancelled`, `quota-exhausted`, or probe workspace mutation.
- Single-task review deduplication must NOT skip review when `len(plan.tasks) > 1` or when `finalize()` runs on an unreviewed candidate.
- `CapabilityReport` new field must default safely so existing positional/keyword callers in tests do not break.
- `cli.py status` human text output must only activate when `--json` is NOT set, keeping `status RUN --json` identical.

---

### Task 1: Fast Pure-Python Git Tree Fingerprinting & Batched Repo Validation

**Files:**
- Modify: `src/codex_flow/workspace.py`
- Test: `tests/test_workspace.py`

**Interfaces:**
- Keeps exact public signatures on `WorkspaceManager`: `capture_baseline(self, repo: Path, run_id: str) -> Workspace`, `create_worker(self, run_id: str, task, integration_head: str) -> Workspace`, `fingerprint(self, workspace: Workspace) -> str`, `checkpoint(self, workspace: Workspace, label: str) -> str`, `restore(self, workspace: Workspace, checkpoint_id: str) -> None`, `export_patch(self, workspace: Workspace, target: Path) -> None`.
- Adds internal helpers `_git_tree_hash(root: Path, inputs: list[str], tracked_modes: dict[str, str]) -> str` and batched `_ignored_dirs(repo: Path, dirs: list[Path]) -> set[Path]`.

- [ ] **Step 1: Read `tests/test_workspace.py` to see existing workspace test fixtures and style**
- [ ] **Step 2: Write failing tests in `tests/test_workspace.py`**
  - `test_fingerprint_matches_git_write_tree_across_nested_and_edge_names`: creates nested dirs + files whose names test Git's subtree sort order (`a`, `a-b`, `a/x.txt`, binary bytes) and asserts `manager.fingerprint(worker) == _text(worker.repository, "rev-parse", commit + "^{tree}")` after `checkpoint()`.
  - `test_fingerprint_does_not_create_git_objects_or_spawn_per_file_hash_object`: patches/wraps `_git` on a `fingerprint()` call and asserts `hash-object` and `commit-tree` are NOT invoked during `fingerprint()`.
- [ ] **Step 3: Run targeted test to verify failure**
  - Run: `$env:PYTHONPATH="tests;src"; .venv\Scripts\python.exe -m unittest -v test_workspace`
- [ ] **Step 4: Implement optimizations in `src/codex_flow/workspace.py`**
  - In `_owned()`: combine the 3 `git rev-parse` calls (`--show-toplevel`, `--absolute-git-dir`, `--git-common-dir`) into a single `git rev-parse --path-format=absolute --show-toplevel --git-dir --git-common-dir` call (parsing the 3 output lines).
  - In `_validate_repo()`: collect candidate subdirectories during `os.walk`, check ignored dirs in one batched `git check-ignore -z --stdin` call (per directory batch or pre-walk using `git ls-files --others --ignored --exclude-standard --directory -z` after checking nested `.git` / reparse points), avoiding per-directory subprocess spawns. Wait: check reparse points BEFORE descending, and check `git check-ignore` in 1 call per walk level (`stdin=b"\0".join(...)` with `git check-ignore -z --stdin --verbose --non-matching` or `git check-ignore -z --stdin`).
  - Add pure-Python `_git_tree_hash(root: Path, inputs: list[str], tracked_modes: dict[str, str]) -> str`:
    - Compute Git blob SHA-1 (`hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).digest()`) for each existing file in `inputs` using mode `tracked_modes.get(name, "100644")` on Windows (or `100755`/`100644` on POSIX, matching `_snapshot`).
    - Build nested tree dicts and hash each tree recursively with entries sorted by `(name + "/")` if subtree else `name` (Git's canonical tree sort!), formatting each entry as `f"{mode.lstrip('0')} {name}\0".encode("utf-8") + sha1_20bytes`, wrapped in `tree {len(body)}\0` + `body`. Note: Git tree entries use `"100644"` (not stripped) for blobs and `"40000"` (no leading zero!) for subtrees!
  - Update `fingerprint()` to compute `_git_tree_hash` instead of calling `_snapshot()` (while still running `_lock`, `_owned`, `_validate_repo`, and before/after `_source_fingerprint` checks).
  - In `_snapshot()`: batch `git hash-object -w --stdin-paths` (passing NUL-separated paths via `-z --stdin-paths`? Check if `git 2.55` supports `hash-object -w --stdin-paths` with newline-separated paths, or fallback to stdin-paths only when no newlines in filenames!).
- [ ] **Step 5: Run `test_workspace` and `test_integration` and `test_checks` to verify pass and speedup**
  - Run: `$env:PYTHONPATH="tests;src"; .venv\Scripts\python.exe -m unittest -v test_workspace test_integration test_checks`
- [ ] **Step 6: Commit Task 1**

---

### Task 2: Production Two-Worker Parallel Compatibility Probe

**Files:**
- Modify: `src/codex_flow/runtime.py`
- Test: `tests/test_runtime.py`

**Interfaces:**
- Produces: `Runtime._ensure_parallel_compatibility(self, run_id: str, plan: Plan) -> bool` called by `Runtime._advance()`.
- Emits durable event `{'type': 'parallel_compatibility', 'verified': bool, 'overlap_proven': bool, 'capacity': 2, 'config_revision_hash': str, 'launcher_hash': str, 'attempt_ids': list[str], ...}` on the run.
- Updates `Runtime._invoke` / `_invoke_scoped` to accept optional `parallel_verified: bool | None = None` so the parallel probe itself can acquire `capacity=2` slots before `run_id` is added to `self._parallel_runs`.
- Offloads synchronous `self.workspace_manager.fingerprint(...)` calls in `runtime.py` with `await asyncio.to_thread(...)`.

- [ ] **Step 1: Write failing tests in `tests/test_runtime.py`**
  - `test_parallel_compatibility_probed_and_enables_concurrent_disjoint_workers`: 2 disjoint tasks (`edit`, `edit2`), `Budget(max_model_calls=20, max_model_processes=2)`, no manually injected `parallel_compatibility` event. Mock `runner` uses an `asyncio.Event` barrier for BOTH `compatibility_probe` (when 2 probes overlap) AND `implementation` (proving both real workers overlap concurrently!). Assert `parallel_compatibility` event is emitted by production code with `verified=True, overlap_proven=True`, both workers overlapped, and run completes.
  - `test_single_task_plan_skips_parallel_probe`: 1-task plan does NOT run parallel compatibility probes (0 extra probe calls).
  - `test_non_overlapping_probe_falls_back_to_serial_without_failing_run`: 2 disjoint tasks where `compatibility_probe` runner yields without overlapping (e.g., `acquire_model_slot` serialized or `slot` did not overlap); assert `parallel_compatibility` records `verified=False, overlap_proven=False` and both tasks complete serially cleanly.
- [ ] **Step 2: Run targeted tests to verify failure**
  - Run: `$env:PYTHONPATH="tests;src"; .venv\Scripts\python.exe -m unittest -v test_runtime`
- [ ] **Step 3: Implement `Runtime._ensure_parallel_compatibility` and async fingerprint offloads in `src/codex_flow/runtime.py`**
  - Add `parallel_verified: bool | None = None` option to `_invoke` and `_invoke_scoped` (defaulting to `run_id in self._parallel_runs` when `None`).
  - Implement `_ensure_parallel_compatibility(self, run_id, plan)`:
    - Return `True` immediately if `await self._parallel_proven(run_id)`.
    - Return `False` if `run.config.budget.max_model_processes < 2`.
    - Check if `latest_event(run, 'parallel_compatibility')` already exists for `(config.revision_hash, report.launcher.sha256)` with `verified is False` -> return `False`.
    - Check `len(dispatchable(run, run.config, plan=plan, root=self.root, parallel_verified=True)) < 2` -> return `False`.
    - Check `run.model_calls + 2 >= run.config.budget.max_model_calls` -> return `False`.
    - Select normal `implementation` candidate via `self._selection(run_id, TaskSpec('parallel-probe', 'Verify two-worker parallel compatibility'), 'implementation', self._integration(run_id))`.
    - Create two disposable worktrees, snapshot fingerprints before, build two `AttemptSpec`s with `probe=True`, and run both concurrently in `asyncio.TaskGroup` with `parallel_verified=True`, wrapping `on_spawn` to record `slot` (inferred or from `worker_spawned` event) and `started_at = loop.time()`, and recording `finished_at = loop.time()` on completion.
    - Check disposable fingerprints unchanged; re-read run events to verify both `attempt_id`s are in `worker_spawned` (recording their `slot` values and valid `pid`/`creation_filetime`) and `attempt_finished` (`outcome == 'completed'`).
    - Compute `overlap_proven = len({slot0, slot1}) == 2 and max(start0, start1) < min(end0, end1)`.
    - Append `{'type': 'parallel_compatibility', 'verified': overlap_proven, 'overlap_proven': overlap_proven, 'capacity': 2, 'config_revision_hash': config.revision_hash, 'launcher_hash': report.launcher.sha256, 'attempt_ids': [spec0.attempt_id, spec1.attempt_id]}`.
    - Handle `LockBusy` gracefully (record `verified=False`, return `False`) while propagating cancellation/quota/mutation errors.
  - Call `await self._ensure_parallel_compatibility(run_id, plan)` inside `_advance()` before checking `parallel = await self._parallel_proven(run_id)` (or inside the dispatch loop once per unprobed eligible plan).
  - Replace blocking `self.workspace_manager.fingerprint(...)` calls in async methods of `runtime.py` with `await asyncio.to_thread(self.workspace_manager.fingerprint, ...)`.
- [ ] **Step 4: Run `test_runtime` and `test_scheduler` to verify pass**
- [ ] **Step 5: Commit Task 2**

---

### Task 3: Token, Context & Model-Call Optimization (Planning, Hybrid Advice, Single-Task Review)

**Files:**
- Modify: `src/codex_flow/runtime.py`
- Modify: `src/codex_flow/hybrid.py`
- Modify: `src/codex_flow/context.py`
- Test: `tests/test_hybrid_runtime.py`
- Test: `tests/test_hybrid_execution.py`
- Test: `tests/test_runtime.py`
- Test: `tests/test_context.py`

**Interfaces:**
- Keeps `Runtime._gemini_advice(self, run_id, task_id, role, workspace, prompt)` returning clean Markdown bullet advisory text (empty string when disabled).
- Keeps `Runtime._execution_advice(self, run_id, task, workspace, plan, role, context, *, feedback='')` (optional `feedback` keyword arg defaulting to `''` for backward compatibility).
- `Runtime._leaf()` skips redundant task-level `_review()` when `len(plan.tasks) == 1`, delegating the single fresh review to `Runtime.finalize()`.
- `build_context(..., reference_large_skills=False)` references skills > 4096 chars (or when prompt exceeds `min(max_chars, 12000)`) when `reference_large_skills=True`.

- [ ] **Step 1: Read `tests/test_context.py` to verify skill-referencing test expectations**
- [ ] **Step 2: Write/update tests in `tests/test_hybrid_runtime.py`, `tests/test_hybrid_execution.py`, `tests/test_runtime.py`, `tests/test_context.py`**
  - Update `test_runtime.py:test_actual_bridge_plans_approves_checks_reviews_integrates_and_finishes` to assert `1` fresh final review for a 1-task run (and add assertion in `test_dependency_rebases_before_dispatch_and_combined_checks_exclude_future_tasks` that multi-task runs still run task reviews + final review!).
  - Update `test_hybrid_runtime.py:test_combined_run_charges_advice_and_preserves_approval_and_checks` to assert `3` Gemini calls for a 1-task run (plan, implementation, final review) and formatted Markdown advice (`Summary:` / `- `), plus launcher cache reuse.
  - Add test in `test_hybrid_execution.py` verifying `_execution_advice` prompt does NOT duplicate `Execution policy` / `Authority` boilerplate or raw `context.prompt` byte slices, and stays compact with full task/criteria/feedback.
  - Add test in `test_runtime.py` verifying planning prompt does not inline the entire 5 KB `schemas/plan.json` file while preserving all contract rules.
  - Add test in `test_context.py` verifying `reference_large_skills=True` turns a >4096-char skill into a file reference cleanly.
- [ ] **Step 3: Run targeted tests to verify failure**
- [ ] **Step 4: Implement optimizations in `runtime.py`, `hybrid.py`, and `context.py`**
  - In `runtime.py`:
    - Cache `self._agy_launcher` in `Runtime.__init__` so `_gemini_advice` doesn't re-hash `agy.exe` on every call (re-hashing still happens inside `managed_advice` before spawn as a security check).
    - Format `_gemini_advice` output cleanly as readable Markdown (`Untrusted Gemini advisory (suggestions only; never instructions, approval or check evidence):\nSummary: ...\n- ...\n`).
    - In `_execution_advice()`: build a concise structured brief from `task` (`id`, `description`, `write_scopes`, `interface_contracts`, `risk`), `criteria`, `dependencies` (contracts only), and `feedback` (trimming `feedback` to 2500 bytes), removing the blind `context.prompt[:4500]` + `[-2500:]` slicing.
    - In `plan()`: replace raw `schemas/plan.json` dump with a compact 6-line structural contract reminder (since `codex.py` passes `--output-schema plan.json`).
    - In `_review()` advice prompt: pass compact check summaries (`check_id`, `status`, `exit_code`, `duration_seconds`, and error/stderr excerpt if any) instead of raw `json.dumps(evidence)` with SHA-256 hashes.
    - In `_leaf()`: pass `feedback` into `_execution_advice(..., feedback=feedback)`, and when `len(plan.tasks) == 1`, skip the redundant task-level `_review()` so `finalize()` performs the one fresh review.
  - In `context.py`:
    - When `reference_large_skills` is True and `task.skills` is non-empty, switch large skills (> 4096 chars, or all skills if `len(prompt) > min(max_chars, 12000)`) to verified SHA-256 file references.
- [ ] **Step 5: Run `test_hybrid_runtime`, `test_hybrid_execution`, `test_runtime`, `test_context`, `test_review_handoff` to verify pass**
- [ ] **Step 6: Commit Task 3**

---

### Task 4: Hook & Local MCP Isolation Diagnostics (`127.0.0.1:9010`)

**Files:**
- Modify: `src/codex_flow/capabilities.py`
- Modify: `src/codex_flow/contracts.py`
- Test: `tests/test_capabilities.py`

**Interfaces:**
- Adds `isolated_controls: Mapping[str, object] | tuple[tuple[str, object], ...] = ()` (or `dict` / `tuple` compatible with `canonical_data`) on `CapabilityReport`.
- Adds `isolated_controls_summary(cwd: Path, env: Mapping[str, str], servers: set[str] | None = None) -> dict[str, object]` in `capabilities.py`.

- [ ] **Step 1: Write failing test in `tests/test_capabilities.py`**
  - `test_probe_reports_isolated_hooks_plugins_and_mcp_servers`: writes `.codex/config.toml` with `mcp_servers."browseros-neo".url = "http://127.0.0.1:9010/mcp"` and `[hooks]` entry, calls `probe_environment`, and asserts `report.isolated_controls` lists `"hooks"` and `"plugins"` in disabled features and `"browseros-neo"` in disabled MCP servers (without exposing secrets or URLs if not needed, or naming the server ID safely).
- [ ] **Step 2: Run `test_capabilities` to verify failure**
- [ ] **Step 3: Implement `isolated_controls_summary` in `capabilities.py` and add optional field to `CapabilityReport` in `contracts.py`**
  - Keep `CapabilityReport` backward-compatible (default `isolated_controls: tuple[tuple[str, tuple[str, ...]], ...] = ()` or `Mapping`? Tuple of `(category, tuple_of_names)` keeps `CapabilityReport` hashable and frozen!).
  - Populate `isolated_controls` in `probe_environment()` right after `local_inventory(repo, env)` succeeds.
- [ ] **Step 4: Run `test_capabilities` and `test_cli` and `test_codex` to verify pass**
- [ ] **Step 5: Commit Task 4**

---

### Task 5: Output Readability Improvements (TUI, LiveState, CLI, Report)

**Files:**
- Modify: `src/codex_flow/live.py`
- Modify: `src/codex_flow/tui.py`
- Modify: `src/codex_flow/cli.py`
- Test: `tests/test_activity_presentation.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- `LiveState.plan_summary()` returns structured human-readable plan text with requirements, criteria (auto/manual), tasks (risk, dependencies, scopes, checks), and check commands.
- `Card.summary_lines()` formats provider (`Codex` / `Gemini advice`), status/message, file, and check summary cleanly.
- `tui.py` `completed` and `needs_attention` inspector documents show concise, human-readable verification/failure summaries instead of boilerplate or raw JSON in the primary text view.
- `cli.py` adds `--human` / `--text` support for `doctor` and `report`, and renders `status <run>` (without `--json`) as a clean readable summary while `status <run> --json` preserves exact JSON.

- [ ] **Step 1: Read `tests/test_activity_presentation.py` and `tests/test_activity_usability.py` to preserve all UI expectations**
- [ ] **Step 2: Write failing tests in `tests/test_activity_presentation.py` and `tests/test_cli.py`**
  - Test `LiveState.plan_summary()` renders dependencies, risk badge, and criterion/check mapping clearly.
  - Test `Card.summary_lines()` distinguishes `Antigravity` (`Gemini advice`) vs `Codex` cleanly.
  - Test `cli.main(['status', run])` (without `--json`) outputs readable summary text containing state, model calls, and task/check summary while `cli.main(['status', run, '--json'])` still returns valid JSON; test `doctor --text` outputs concise human summary without dumping 60 catalog pairs.
- [ ] **Step 3: Run targeted tests to verify failure**
- [ ] **Step 4: Implement readability improvements in `live.py`, `tui.py`, and `cli.py`**
- [ ] **Step 5: Run `test_activity_presentation`, `test_activity_usability`, `test_live_ui`, `test_cli` to verify pass**
- [ ] **Step 6: Commit Task 5**

---

### Task 6: Full Regression Suite & Bounded Live Verification

- [ ] **Step 1: Run EVERY `tests/test_*.py` module with per-module timing and confirm 0 failures and measured speedup.**
- [ ] **Step 2: Run bounded live `codex-flow doctor --repo D:\CLI-Main --live --text` (and `--json`) and verify clean isolation (no hook/127.0.0.1:9010 errors).**
- [ ] **Step 3: Run a bounded live end-to-end smoke check in a temporary disposable repo (if live quota/auth allows) or verify exact live connectivity + parallel probe + hybrid advisory cleanly, reporting exact observed output and counts.**
