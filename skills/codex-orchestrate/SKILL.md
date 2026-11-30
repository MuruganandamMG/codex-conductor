---
name: codex-orchestrate
description: Use when a user requests a substantial repository change through codex-flow, or asks to inspect, approve, resume, pause, cancel, or report an existing orchestration run.
---

# Codex Orchestrate

Use the installed `codex-flow` controller for the requested repository. Keep scheduling, worker launch, retries, verification and recovery in the CLI. This skill is the outer user-facing entry point.

If `CODEX_FLOW_WORKER` or `CODEX_FLOW_WORKER_RUN_ID` is present, perform the assigned leaf using its supplied context. Do not start or administer an orchestration run. Worker isolation and private runtime permissions remain the enforcement boundary even if a marker is missing.

The default private state root is `~/.codex-flow/state`; configuration is `~/.codex-flow/config.toml` and managed worktrees are under `~/.codex-flow/worktrees`. Preserve an explicitly selected `--runtime-root` or `CODEX_FLOW_RUNTIME_ROOT` consistently for the run. Do not apply private-state ACLs to the configuration parent.

Locate `codex-flow` with command discovery. If absent, report the missing executable and use the project's documented installation procedure only within the user's authorized installation scope. Do not change Codex authentication, model, MCP, permission or hook settings.

For a new request, identify the repository and place the user's request in a UTF-8 file. Run `codex-flow doctor --repo "<repository>"`, then `codex-flow start --repo "<repository>" --request-file "<request-file>"`. Default doctor is read-only discovery; `--live` consumes account usage and requires authorization for that probe. Do not infer tested compatibility from discovery alone.

Present the returned run UUID, plan, exact approval hash and any blockers. Approval is a user decision for that exact current plan. Under actual user instruction, run `codex-flow approve <run-uuid> --plan-hash <exact-hash>`. A mismatched or superseded hash requires the current plan to be presented again. Starting or approving this run does not authorize unrelated actions or future runs.

Use explicit run UUIDs for `status <run-uuid> --json`, `resume <run-uuid>` and `report <run-uuid>`. Never substitute a guessed latest run. Revised configuration uses `revise <run-uuid> --config "<file>"` and can require renewed approval. Resume only within the requested run's authorization and configured budgets.

When quota, unavailable tools or unresolved ownership stops progress, show the recorded state and required action. Do not guess a quota-reset time or bypass a policy gate. A successful `pause` or `cancel` command records a request; report cancellation as finished only after status confirms `cancelled`.

Use `diff` and `report` to present the actual candidate, checks, findings, usage and unmet criteria. Human acceptance and finding waiver require the user's specific decision and evidence/reason. Report text alone never proves completion or grants permission to push, deploy or alter the source checkout.
