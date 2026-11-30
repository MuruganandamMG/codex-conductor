# Capability Audit and Plan Verification

Date: November 30, 2026, Asia/Calcutta. Scope: planning and read-only capability investigation, not implementation acceptance.

## Deliverables

- [Adaptive design](../specs/2026-11-30-adaptive-orchestrator-design.md)
- [Twelve-task implementation plan](../plans/2026-11-30-adaptive-orchestrator-plan.md)

Existing `2026-11-30-design.md` and `2026-11-30-implementation-plan.md` describe a sequential release. They were read and left untouched. The new files propose the broader adaptive release and become the implementation target only on approval.

## Local observations

Primary-agent recheck commands were `codex --version`, `codex login status`, `python --version`, `git --version` and `codex exec --help`. An independent read-only audit also inspected executable resolution, app-server help, selected nonsecret config fields and installed skill/plugin inventories. No auth token content or environment variable values were displayed.

| Item | Observed evidence | What this does not establish |
| --- | --- | --- |
| Codex | `codex-cli 0.172.0` | Compatibility with every proposed behavior |
| Authentication | `Logged in using ChatGPT` | Pro tier, remaining quota, worker config/provider authentication precedence |
| Python | `Python 3.12.10` | Installed tool/package or future test success |
| Git | `git version 2.55.0.windows.5` | Worktree recovery correctness |
| Launcher | npm PowerShell shim wins; a direct npm native executable and Desktop copy also exist | Safe shell-free launcher selection until implemented/tested |
| CLI output | `--json`, `--output-schema`, `--output-last-message`, stdin `-` | Actual event/terminal/error shapes in this account |
| Configuration | `--model`, `--config`, `--profile`, `--cd`, sandbox choices | Effective auth, model or reasoning acceptance |
| Workflow interfaces | `exec resume`, `exec fork`, `--worktree`, `--enable/--disable` | Native agent disable behavior, process ownership or automatic recovery |
| app-server | Local help labels it experimental; stdio available | Successful metadata handshake, catalog or inference entitlements |
| Project | `D:/CLI-Main` has docs and is not a Git repo | Product implementation; Git initialization remains proposed |

Relevant local config observations, not copied wholesale: default candidate model `gpt-6.1-sol`, reasoning `low`; current approval `never` and sandbox `danger-full-access`; configured stdio `node_repl` has desktop/native-pipe dependencies; `browseros-neo` is HTTP; twelve enabled plugin entries; hooks/notify configured. Approximately 882 direct `.codex/skills` entries and three `.agents/skills` entries were inventoried; plugin-contained skills are additional. These counts are discovery context, not capabilities to load into every worker.

The model cache has a November 30 fetch date but records client 0.171.0, older than active CLI 0.172.0. Cached model/effort entries are candidates only. No app-server metadata handshake or inference entitlement probe was completed in this planning turn.

The plan therefore pins executable/version, explicitly sets worker permissions, distinguishes discovery from testing, rejects API fallback and tests standalone tool dependencies. Those are proposed controls, not claims of existing enforcement.

## Skills applied to planning

Read and applied Superpowers using-superpowers, brainstorming, writing-plans, dispatching-parallel-agents and verification-before-completion; Ponytail; Skill Creator; and OpenAI documentation guidance. Read relevant writing-skills guidance to plan the new skill's validation. The new skill is an implementation deliverable, not an installed planning shortcut.

The user's instruction was to create/show a detailed plan and obtain approval afterward. That controls this turn: use recommendations/defaults clearly marked, deliver the reviewable proposal, and defer product/skill implementation rather than introducing extra design-approval rounds. The proposal records architectural alternatives and does not claim the user has already selected one.

## Official interface verification

The bundled OpenAI manual fetch helper completed and reported an updated local manual. Current official pages were also opened and relevant sections read:

- [Non-interactive execution](https://learn.chatgpt.com/docs/non-interactive-mode): JSONL events, schema-shaped output and reuse of saved CLI auth. This supports the proposed execution adapter; it does not verify every skill/plugin in standalone workers.
- [Authentication](https://learn.chatgpt.com/docs/auth): subscription sign-in and API key sign-in are different modes. The plan must verify worker-effective settings rather than infer no API billing from a parent session alone.
- [App-server model discovery](https://learn.chatgpt.com/docs/app-server#list-models-modellist): available catalog entries and reasoning efforts depend on account/client. A metadata query is proposed as optional discovery, not a production execution dependency or proof that inference will succeed.

The official authentication guide generally recommends API auth for programmatic CI jobs. The non-interactive guide separately describes saved/ChatGPT-managed account authentication. This project is a local user-operated subscription workflow, not an API-backed public CI service; it must preserve that boundary and pass live acceptance using the actual CLI login.

## Independent review and self-check

1. A fresh builder received only the adaptive design and was asked which material questions prevented planning. Result: **“nothing important left.”** This assesses design sufficiency, not runtime correctness.
2. A separate fresh reviewer checked spec-to-plan coverage, interface consistency, recovery, permissions, scheduling and release evidence. It found material gaps; the design and owning tasks were revised as listed below. These revisions still require implementation evidence.
3. Primary-agent self-check verified twelve unique sequential task IDs; R1–R14 coverage in design and plan; matching numeric defaults; balanced Markdown fences; and the shared twenty-four-call live acceptance budget.
4. The first link check found this audit link unresolved before this file was created. A subsequent check found zero missing local links across all three planning artifacts. A final check follows review revisions.

### Independent findings and plan corrections

| Finding | Correction in design and implementation plan |
| --- | --- |
| Original twelve-call live cap was too small for separate demonstrations and review/repairs | Increased shared proposal to twenty-four; reviewer re-read and confirmed budget mismatch resolved |
| Controller crash could release a lock before its actual child stops | Added durable slot reservation/quarantine and hard-kill/second-controller admission test (design section 7; Tasks 2, 5, 12) |
| Quota pause was not explicitly shared across controllers | Added durable host-wide subscription gate, serialized launch/gate transitions and bounded explicit reopening probe (section 7; Tasks 5, 8) |
| Permission flags alone do not prove capability restrictions | Added negative file/tool/MCP/hook probes with disposable targets; missing enforcement blocks unattended configuration (section 11; Tasks 2, 10, 12) |
| Human blocker waiver had no command/API | Added candidate-bound `waive` command, `waive_finding` API, immutable reason and stale-candidate rejection (sections 5/10; Tasks 6/10) |
| Shared schema upgrade could race older active runs | Added controller schema leases, exclusive migration gate, two-process race tests and SQLite-aware WAL-inclusive backup restoration (section 9; Tasks 3/11) |
| User-private artifact access lacked an implementation task | Added `privacy.py`, Windows DACL provisioning/verification before sensitive writes and unsafe-root rejection (section 11; Task 3) |
| Large synthetic DAG test omitted recovery | Added terminate/reopen/continue with preserved counters, dependency order and slot bounds (R13; Task 5) |
| Worker might forge approvals through administrative commands or writable state | Added protected runtime boundary outside worker write/tool access, negative tampering/admin-command tests even with marker removed, and marker checks only as defense in depth (section 11; Tasks 10–12) |

The builder check and independent verification are different checks. The builder found the initial design sufficiently specified; the verifier subsequently exposed operational and test-coverage gaps. Those findings improved the proposal rather than being treated as implementation failures. After revisions, the verifier re-read the affected sections and reported: **“No unresolved material gaps or new contradictions found in the revised sections.”** It explicitly confirmed plan coverage only; implementation and runtime enforcement remain unverified.

Final primary-agent verification found all three documents readable, Markdown fences balanced, every local document link resolved, twelve unique sequential implementation tasks, R1–R14 mapped in both design and plan, and matching twenty-four-call acceptance budgets. The earlier sequential document byte lengths remain equal to their initial observed lengths (17,784 and 18,362 bytes); no edits targeted them. This is artifact/coverage verification, not a test of an implemented orchestrator.

Self-review increased the proposed live acceptance allowance from twelve to twenty-four calls. The smaller allowance did not leave enough room for separate planning/coding/review plus repair demonstrations. This is a proposed account-usage cap, not a price estimate, and is shared across all probes/demonstrations rather than multiplied per model.

## Additional file verification requested by the user

The primary agent re-read the adaptive plan against the design and audit, rather than relying only on the earlier reviewer result. This pass found and corrected the following implementation gaps:

- Active-run control: durable idempotent pause/cancel requests are submitted without acquiring the executing controller's long-lived run lock. Cancellation must be observed during a running child, and CLI output distinguishes a requested cancellation from confirmed process exit. Added two-process tests and exact control-request APIs.
- Configuration revision: added `revise RUN --config FILE`, exact default config paths, idle-run guards, immutable revisions, preserved consumed budgets and renewed approval for changed contracts. Neither revision nor approval implicitly starts execution.
- Process inputs: `run_process` now explicitly takes the environment and cancellation event, supporting the existing credential-stripping and cancellation requirements without hidden global state.
- Approval inputs: `plan_hash` now takes an explicit controller-derived `ApprovalInputs` record containing baseline, policy, checks, routing, instruction/skill manifests and config revision, rather than relying on an unspecified policy object to include them all.
- Windows scope identity: added case/separator/ancestor normalization, no-wildcard file/directory scopes and rejection tests for traversal, junction aliases and alternate data streams so apparently different paths cannot evade ownership checks.
- Early feasibility: moved the first actual subscription/permission/process-ownership checks to after the minimal adapter/private-storage tasks, before the rest of the engine. They use the same overall twenty-four-call budget; final acceptance reuses unchanged evidence.

These changes were self-reviewed in this pass. The earlier independent review applies to the earlier revision and is not represented as a fresh independent review of these additions. Document checks are repeated after the edits. No product execution or new model capability claims follow from this file review.

## Runtime testing still pending

No product code or global skill was created/installed. No dependencies or settings were changed. No new CLI model inference calls were launched. Review subagents were used within this chat for auditing; that is separate from executing the proposed orchestrator.

Still unverified: actual selected model/effort acceptance; subscription tier/remaining allowance; true two-worker account execution; real quota error shape; Windows cancellation including daemon-owned work; schema/event behavior; native nested-agent disabling; worktree-specific trust/instruction behavior; plugin/MCP/OAuth/desktop operation; actual scheduler, persistence, integration, recovery, skill behavior and installation. The implementation plan has explicit tests/release gates for these.

Planning artifacts can be reviewed now. The system cannot be described as built, tested or production ready until implementation and release acceptance pass.
