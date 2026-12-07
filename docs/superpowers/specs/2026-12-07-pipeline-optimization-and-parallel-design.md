# Pipeline Optimization, Parallel Compatibility, and Output Readability Design

Date: 2026-12-07
Branch: `codex/adaptive-orchestrator`

## 1. Intent and Scope

Resolve the verified bottlenecks and gaps in the `codex-flow` orchestration pipeline:

1. **Parallel worker admission (`parallel_compatibility`):** `Runtime._parallel_proven` currently has no production producer, keeping all runs serial despite verified two-worker scheduler support.
2. **Pipeline latency & test suite speed:** `WorkspaceManager.fingerprint()` currently runs a full `_snapshot()` (`git check-ignore` per directory, `git hash-object -w` per file, `git update-index`, `git write-tree`, `git commit-tree`) and `_owned()` spawns three `git rev-parse` processes on every call (~20 calls per task), causing 15–60s+ slowdowns per test module and minutes of overhead on real repos.
3. **Token, context, and model-call efficiency:**
   - Planning prompts duplicate the full 5.2 KB `plan.json` schema already passed via `--output-schema`.
   - Hybrid Gemini advisory calls perform blind UTF-8 byte slicing on the worker prompt, duplicate task/criteria JSON, inject raw `json.dumps` back into Codex, and re-hash `agy.exe` on every call.
   - Single-task runs duplicate checks and independent review + Gemini advice at both task level and `finalize()`, contrary to the adaptive design rule ("For a one-task run, one fresh final review can also satisfy task review; do not duplicate equivalent calls").
   - Large skills up to 24 KB are inlined into worker prompts even when `shell` tool access allows file-reference loading.
4. **Hook & local MCP isolation visibility:** Live raw `codex` calls fail session hooks and `127.0.0.1:9010` (`browseros-neo`); Flow's `worker_controls` isolates them, and `doctor` / `CapabilityReport` should explicitly surface which local hooks/MCP servers are isolated.
5. **Output readability:** Improve `LiveState.plan_summary()`, `Card.summary_lines()`, TUI `completed` / `needs_attention` panels, and human-readable CLI output (`status` without `--json`, `doctor --text`, `report --text`) without breaking existing JSON contracts.

## 2. Constraints and Invariants

- Preserve all security and approval boundaries:
  - `_parallel_proven` continues to require two distinct completed, PID+creation-filetime-owned attempts in the current run's event stream plus proven concurrent overlap.
  - `WorkspaceManager.fingerprint()` must continue to return the exact 40-char Git tree SHA-1 matching `git rev-parse <commit>^{tree}`, while preserving `_owned()`, `_validate_repo()`, and `_source_fingerprint()` safety checks.
  - `Store._connection()` continues to enforce `private_root` and `managed_file` DACL/reparse checks on every database access.
  - `_review_check_evidence()` preserves its exact JSON payload structure (`Controller check evidence (JSON):`) and secret-scrubbing guarantees.
  - Existing JSON stdout behavior for `start`, `run`, `config`, `doctor` (default), `status --json`, and `report` (default file) remains intact.

## 3. Architecture Summary

- **Task 1 (`workspace.py`):** Batch `_owned()` into a single `git rev-parse`, batch `_validate_repo()` directory ignore checks via `git check-ignore --stdin -z`, add pure-Python `_tree_hash()` matching `git write-tree` bit-for-bit without mutating `.git/objects` or spawning per-file `git hash-object` calls, and batch blob writes in `_snapshot()` via `git hash-object -w --stdin-paths`.
- **Task 2 (`runtime.py`):** Add `Runtime._ensure_parallel_compatibility(run_id)` to run a bounded, budget-checked, two-slot concurrent probe only when `max_model_processes >= 2` and `>= 2` parallel-eligible tasks exist, proving actual overlap from slot distinctness and monotonic spawn/finish timestamps, and persisting `parallel_compatibility` (falling back gracefully to serial if overlap is not proven). Offload synchronous `fingerprint()` calls in `runtime.py` via `asyncio.to_thread`.
- **Task 3 (`runtime.py`, `hybrid.py`, `context.py`):** Cache `resolve_launcher` per runtime; trim duplicate `plan.json` schema dump in `Runtime.plan()`; build structured deduplicated advisory briefs in `_execution_advice()` and `_review()`; format `_gemini_advice()` output as concise Markdown bullets; skip redundant task-level review on 1-task runs so `finalize()` performs the single fresh review; lower `reference_large_skills` threshold in `context.py` when `shell` is available.
- **Task 4 (`capabilities.py`, `cli.py`):** Add `isolated_controls_summary(cwd, env)` and expose `isolated_controls` on `CapabilityReport` (with backward-compatible default) so `doctor` clearly documents disabled hooks, plugins, and local MCP servers (e.g., `browseros-neo` on `127.0.0.1:9010`).
- **Task 5 (`live.py`, `tui.py`, `cli.py`, `report.py`):** Enrich `LiveState.plan_summary()`, `Card.summary_lines()`, TUI `completed`/`needs_attention` summaries, human-readable `cli.py status` (when `--json` is omitted), and `--text` human output for `doctor` and `report`.
- **Task 6:** Full regression suite verification with per-module timings + bounded live `doctor --live` and end-to-end verification.
