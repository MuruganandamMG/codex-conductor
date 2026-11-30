# Adaptive Codex Orchestrator Design

Status: implementation authorized and in progress; release unverified. Date: November 30, 2026 (Asia/Calcutta).

## 1. Intent and approval boundary

Build a reusable local development orchestrator for substantial Git projects. The user gives one request; the controller plans dependencies, assigns bounded work, selects compatible model settings, verifies changes, coordinates integration, and preserves recoverable progress. Small changes use fewer stages and workers. Larger projects can use controlled parallel coding and a hierarchy of plans.

This is the proposed production release, not a throwaway prototype. Implementation proceeds in testable milestones, but the release is incomplete until parallel execution, integration, recovery, review, installation, and the release checks below pass.

This document and its companion implementation plan were prepared and reviewed before implementation. The user subsequently instructed work to start using agents. That authorizes implementation of this adaptive design and its planned local operations, subject to the remaining capability and release gates. The earlier sequential documents remain untouched and are historical alternatives rather than the active implementation target.

The implementation authorization covers building/testing at `D:/CLI-Main`, its own local Git repository, local recovery commits, an isolated Python environment, and eventual installation of its validated CLI and skill. It includes small real Codex acceptance calls using the existing ChatGPT login within the reported acceptance budget. It does not authorize unrelated project changes, remote messages, pushes, deployment, purchases, account switching, or blanket permission for future runs.

## 2. Requirements and decisions

User requirements: production quality; large-project support; adaptive orchestration; automatic model/reasoning routing; hierarchical tasks; safe parallel coding; persistent project memory; bounded recovery; independent review; economical usage; crash recovery; reuse existing Codex login, skills, plugins, MCP and project instructions where compatible; no separate API billing.

Proposed engineering decisions, not prior user selections:

- Windows-first Python 3.12+ CLI named `codex-flow`, using standard-library `asyncio`, `sqlite3`, `argparse`, `tomllib`, `unittest`, and focused Windows APIs through `ctypes`.
- One durable controller per active run, one host-wide model-slot allocator, one serial integration writer per repository. No distributed worker service.
- Use `codex exec` subprocesses for bounded stages. A small optional app-server metadata query can discover models; do not build a general app-server client unless a release gate demonstrates exec is insufficient.
- SQLite is authoritative; immutable files hold prompts, plans, patches and evidence. No vector database or orchestration framework.
- Default maximum two simultaneous model processes; start with one until the two-worker compatibility gate passes. Auto routing can use any number of sequential tasks within the approved budget; total graph nodes have a separate configurable limit.
- Keep the first release local and terminal based. A dashboard, multi-host scheduling, automatic deployment, autonomous external messaging, and other model providers are outside this release.

## 3. Approaches considered

| Approach | Advantage | Limitation |
| --- | --- | --- |
| Skill and native agent delegation alone | Reuses built-in collaboration with little new code | A skill cannot independently guarantee durable scheduling, recovery or evidence ownership across processes |
| Durable Python controller with bounded Codex workers | Explicit state, controlled parallelism, reusable CLI and thin skill | Requires carefully tested Git, process and integration logic |
| Full app-server client and service | Rich interactive events and approval handling | Greater protocol/lifecycle surface; local help currently labels app-server experimental |

Recommend the Python controller. Native subagents can still be used while building it. At runtime the controller owns worker creation: a worker must not silently create another unbudgeted agent tree. If the installed CLI cannot enforce the required runtime constraints, the affected capability is unavailable until that gate is resolved; do not hide the limitation with prompts.

## 4. Verified basis and uncertainty

The separate capability audit records commands, observed values and documentation references. Locally observed: Codex CLI 0.172.0; ChatGPT login; Python 3.12.10; Git 2.55.0.windows.5; model/config overrides, JSONL, output-schema and explicit resume options; installed Superpowers and Ponytail skill files. `D:/CLI-Main` contains planning documents and is not yet a Git repository.

Important local conditions: multiple Codex launchers exist; the default config currently permits broad execution; plugins include desktop-bound dependencies. The runner must resolve and record the exact executable and explicitly set role permissions. It must not inherit broad access just to achieve unattended execution.

CLI help, a cache, or a model catalog does not establish successful inference, account tier, remaining quota, parallel allowance, or plugin operation. Live acceptance must establish the selected combinations. No claim of unlimited Pro usage or universal tool compatibility is part of this design.

## 5. User workflow

These commands are design targets, not installed commands:

```text
codex-flow doctor --repo "D:\My Project"
codex-flow doctor --repo "D:\My Project" --live
codex-flow start --repo "D:\My Project" --request-file request.md
codex-flow status RUN --json
codex-flow approve RUN --plan-hash HASH
codex-flow resume RUN
codex-flow revise RUN --config revised.toml
codex-flow pause RUN
codex-flow cancel RUN
codex-flow diff RUN
codex-flow accept RUN --criterion ID --evidence-file inspection.md
codex-flow waive RUN --finding ID --candidate HASH --reason-file waiver.md
codex-flow restore RUN --task TASK --checkpoint CHECKPOINT
codex-flow report RUN
```

`doctor` is read-only by default. `--live` performs bounded inference and tool checks in a disposable repository and explicitly reports that it consumes account usage. `start` records the request, captures inputs and produces a plan. Full mode waits for its exact approval hash. `resume` runs the approved graph, stops on actionable uncertainty and reports progress. The default foreground controller runs until complete or an explicit wait condition; no background Windows service is needed.

Status reports active tasks, dependencies, process activity, durable counters, current integration head, evidence freshness, pending human actions and the next permitted action. `pause` cooperatively prevents new attempts and lets active bounded work finish; `cancel` stops owned activity and retains progress. A cancelled run can be explicitly resumed after reconciliation, creating a recorded state transition rather than silently restarting it.

Only the executing controller holds the long-lived run-ownership lock. Status reads use short database reads. Pause/cancel commands submit durable, idempotent control requests in short database transactions without taking that ownership lock; the active controller observes them both between stages and while awaiting subprocess completion. Cancellation signals the process runner immediately after observation rather than waiting for its timeout. If no controller is alive, the next explicit resume reconciles pending control requests before launching anything. A crash cannot lose a committed request; repeated request delivery cannot duplicate effects. Approval, revision, restore, manual acceptance and waiver require an idle/waiting run or a coordinated stop, never concurrent mutation of an executing candidate.

Configuration defaults are read from `~/.codex-flow/config.toml`, then the selected repository's `.codex-flow.toml`, with explicit CLI overrides taking precedence. Record the resolved files and effective policy. `revise RUN --config FILE` works only while idle/paused/waiting, stores the new effective configuration and approval-input revision, and shows the exact change. Increased budgets preserve all consumed counters; decreasing a limit below usage blocks new dispatch. Any changed approval contract returns to awaiting approval, and neither revise nor approve launches model work; explicit resume does. Invalid revisions leave the old approved revision intact. Project configuration cannot grant new authority.

The new `$codex-orchestrate` skill invokes these commands and reads their artifacts. Large tasks receive plan approval once, not repeated permission for every coding step. Further approval is required only for a material scope/check/authority change or an actual supported permission interaction.

## 6. Controller architecture

```mermaid
flowchart TD
    A[Request and repository policy] --> B[Capability audit and input snapshot]
    B --> C[Planner: modules, tasks, criteria and dependencies]
    C --> D[Validate graph, scope, budgets and approval]
    D --> E[Durable scheduler]
    E --> F[Worker A in isolated worktree]
    E --> G[Worker B in isolated worktree]
    F --> H[Task checks and fresh task review]
    G --> H
    H -->|accepted| I[Serial integration on managed branch]
    H -->|failure within budget| J[Targeted repair]
    J --> H
    I --> K[Integrated checks and final independent review]
    K -->|changes required| E
    K -->|all criteria current| L[Branch, patch and evidence report]
    E --> M[Persisted wait or recovery state]
```

AI proposes plans and edits. Deterministic code validates graphs, selects eligible work, enforces budgets, owns processes, applies state transitions, runs registered checks, integrates changes, and evaluates completion. Agent prose cannot approve its own completion or broaden its permissions.

## 7. Planning, routing and scheduling

### Planning contract

The planner returns versioned structured data: requirement IDs, module/group IDs, task IDs, dependency IDs, expected file scopes, interface contracts, relevant skills/tools, resource requests, risks, checks, manual criteria and routing hints. Each criterion maps to executable checks or explicit human inspection. Group nodes organize hierarchy; only leaf tasks execute. The entire initial graph must be finite and acyclic. Reject duplicate/missing IDs, cycles, dangling criteria, unchecked requirements and unbounded decomposition.

Initial default graph cap: 200 executable tasks per run. Very large projects use bounded approved run milestones with durable project memory; no silent truncation. Read-only exploration may precede detailed decomposition. It consumes the same usage budget and cannot edit product files.

### Adaptive behavior

`auto` chooses a short one-task graph for clearly bounded low-risk changes; it chooses full planning when dependencies, broad edits, migrations, external actions, new tools, or uncertainty appear. `full` forces approval. Quick mode must be enabled by a user profile, have known checks and at most three intended files, and contain no dependency changes, migration, secrets handling or publishing. Any expansion requires a revised plan. Explicit repository/skill approval requirements still apply.

Full approval is the hash of canonical plan JSON, input baseline, effective execution policy, check registry, skill/instruction revisions and routing pools. A replan creates an immutable revision and invalidates approvals for changed contracts; unchanged completed tasks may retain provenance. It cannot silently spend more budget or extend authority. Model quality hints are advisory; policy selection is deterministic and logged.

### Routing

Maintain configured pools by role: exploration, planning, implementation, repair and review. Each entry is an exact model and supported reasoning setting with discovery evidence, live-probe status and explicit fallback order. Defaults use the currently configured model/effort as a candidate until tested. No invented model names, reasoning levels, price ranking, or assumption that a catalog proves access.

Risk rules choose a pool and effort tier: narrow isolated edits use the normal implementation tier; cross-module contracts, security-sensitive changes and repeated failures use a configured stronger tier. The independent reviewer uses a fresh context; a different model is optional, not a guarantee of independence or correctness. Save the selected rule, pair, CLI version, effective provider and configuration revision.

Quota/authentication failures never trigger model hopping. Unsupported models may use only an approved compatible fallback. Escalation and retries consume the original counters.

### Scheduling and resource ownership

A leaf task becomes runnable only after dependencies are integrated and its materialized context matches the current approved revision. Sort by critical dependency path, then declared priority, then stable task ID. Default two model slots globally across controllers. Initially enable only one until acceptance proves safe two-worker operation; raising the configured limit never establishes subscription entitlement.

Concurrent tasks require disjoint declared write scopes and no exclusive shared resource. Schema contracts, dependency manifests/lockfiles, migrations, root build config and generated shared outputs serialize unless the plan explicitly sequences their owners. Compare actual changes to declared scope before accepting a worker; out-of-scope edits are retained for inspection and cannot integrate automatically.

Write scopes in this release are repository-relative file or directory paths, without wildcard expressions. Normalize Windows case and separators, compare directory ancestry, and resolve existing ancestors to detect aliases/junctions. Reject traversal, alternate data streams, reserved device names and outside-root targets; apply the same rules to new output paths and actual diff paths. `src` and `SRC/module.py` overlap, as do a directory and any descendant. File-scope comparisons must never rely only on literal string equality.

The single-account release uses one conservative host-wide subscription gate for all runs. Gate states and an epoch are durable in the shared local database; supported nonsecret account metadata may label it but token parsing is unnecessary. Quota/auth failure closes that gate under the dispatch lock. Each launch reserves budget, checks the current gate and claims a slot under the same dispatch coordination; no new launch is admitted after the closed-gate transition. In-flight work may finish. Explicit user resume can authorize one bounded recovery probe; a supported successful response reopens the gate. No timer guesses a reset, and another run cannot clear the gate by starting.

A model slot remains durably reserved until its actual owned activity is confirmed stopped. Releasing a controller's OS lock alone does not release a model slot. A controller crash closes its noninherited kill-on-close process job, but the next controller must reconcile the attempt and verify termination before admitting replacement work; uncertain ownership quarantines the slot. Test hard controller termination while descendants are alive and a second controller is requesting admission. Across controllers, never infer that an absent lock implies an absent child.

Named exclusive resources include integration, repository snapshot, desktop/computer control, browser profile, migration target, database fixture and test port. Host-wide OS-backed locks arbitrate them across runs, not just one in-memory semaphore. Locks are controller coordination, not a security boundary against arbitrary trusted shell commands. Desktop actions only run in dedicated serialized tasks after compatibility and ownership checks; generic coding workers do not get desktop control by default. If required tool filtering is unavailable, block unattended desktop use and offer an explicit manual step. Manual user computer activity cannot be prevented by a lock.

## 8. Git workspaces and integration

Preserve the source checkout, index, staged/unstaged boundaries and untracked files. Capture HEAD plus tracked changes and selected nonignored untracked inputs with a temporary alternate index and managed baseline ref. Do not stash or reset user work. Record a source manifest and detect changes during capture. Reject/report nested repositories, submodules, outside-root links and unsupported file types rather than silently losing them. Ignored environment files and dependency directories are not automatically copied. Provision dependencies/configuration explicitly without copying credential files into artifacts.

Each run owns an integration branch/worktree based on the captured baseline. Each active leaf owns a separate branch/worktree based on a recorded integration head containing its prerequisites. No worker writes to the user's checkout or another worker directory. Preserve untracked input provenance and export binary-capable patches.

Before launch, checkpoint the worker. On return, inspect the actual diff, task checks, declared scope and fresh reviewer result; then create an owned local result commit. The controller alone integrates accepted result commits in deterministic order under the integration lock. Persist the intent (source result, expected parent and task) before the Git mutation, and reconcile the resulting ref before recording completion.

A worker that finishes against an older integration head must pass compatibility checks on the new candidate integrated tree. Clean patch application alone is insufficient. Semantic conflicts or failed combined checks produce a bounded integration-repair task; they never auto-resolve by taking one side. If a task depends on a prerequisite whose contract changes, invalidate/replan unfinished dependents. Keep accepted commits and rejected candidates for inspection.

After every integration, execute impacted checks; before final completion run the approved combined suite against the full integrated tree and obtain final independent review. The deliverable is this managed branch/worktree, patch and report. Applying it to the user's active checkout, pushing, or deploying requires the future task's explicit authorization. An unborn repo gets an internal parentless baseline without making the source branch appear committed; this behavior receives its own test.

`restore` operates only on identity-checked owned worktrees, archives partial edits and untracked results first, and invalidates dependent evidence. Never delete/move a computed directory before checking its resolved path and Git ownership. Retain failed artifacts until explicit cleanup; report disk usage instead of deleting them opportunistically.

## 9. Durable state, memory and crash recovery

Private runtime root: `~/.codex-flow/state`; one local SQLite database in WAL mode with foreign keys, transactional transitions and a single controller writer per run. Configuration remains at `~/.codex-flow/config.toml`. Code checkouts use a separate ordinary directory, default `~/.codex-flow/worktrees`, outside the protected state's ancestor chain. Owned checkout identities and approval/context metadata remain in private state. This separation follows actual Windows sandbox evidence: code beneath a protected state ancestor cannot be entered by the sandbox user, while an ordinary code checkout permits edits and the protected state child remains inaccessible. Explicit state and checkout roots must preserve that separation.

Use `synchronous=FULL` for durable state. SQLite is on a local disk, not a network/synchronized shared database. Serialize each complete database connection lifetime across processes, including reads/checkpoints/backups, because this host's SQLite version is affected by the upstream WAL-reset concurrency issue. Active controllers hold compatible host-wide schema leases; migration requires the exclusive maintenance lease and no active workers. Start/resume/installation cannot race that lease. Use SQLite's backup API to capture committed data including uncheckpointed WAL, verify backup integrity, and reject newer unsupported versions. No cross-machine recovery promise.

Core records: projects, runs, plan revisions, tasks, dependencies, attempts, integration intents, checkpoints, check evidence, findings, approval decisions, manual acceptances, resource ownership and event references. Events are diagnostic; database transactions are authoritative. Files are written to same-volume temporary paths, flushed, atomically replaced, hashed and then referenced by committed records. Crash-orphaned files can be reconciled but cannot advance state by existing alone.

Project memory lives under `projects/PROJECT/`: versioned architecture decisions, coding conventions, accepted interfaces and milestone summaries. Every entry has provenance (source commit/plan/run), scope and a content hash. Source and repository instructions outrank summaries. Changed prerequisites or source hashes mark summaries stale; rebuild affected context before scheduling dependents. Memory content is context, never new execution authority. No full-repository text dump into every worker.

Before launch reserve the model call, persist attempt ID, task revision, worktree identity, input fingerprint and intended operation. Then spawn. A crash between persistence and spawn consumes the reservation conservatively until reconciliation; it never frees retries silently. Record PIDs with creation-time identity and any protocol thread IDs; a PID number alone never authorizes termination.

On restart acquire OS-backed run/resource locks, inspect owned process identity, reconcile workspace/ref state and outstanding operation intents, then classify each interrupted attempt. Retain partial edits. Repeat only known replay-safe operations. Tests are not automatically pure: a check declares `replay_safe` and resources. Ambiguous edits, integration or external actions require reconciliation or human attention before retry. Model sessions are optional context aids; never resume the globally latest chat. Controller recovery works from its own artifacts.

Run states: `planning`, `awaiting_approval`, `running`, `paused`, `needs_attention`, `completed`, `failed`, `cancelled`. Task states: `pending`, `ready`, `running`, `checking`, `reviewing`, `accepted`, `integrating`, `integrated`, `blocked`, `failed`, `cancelled`. Persist explicit transition guards. A worker result is not a task integration result.

## 10. Verification and bounded recovery

Checks are approved argv lists with executable resolution, worktree-relative cwd, timeout, relevant criterion IDs, environment/provisioning fingerprint, declared resources and replay safety. No shell interpolation of model text. The controller executes checks and records exit code, complete local log references, duration, source tree/diff fingerprint, command identity and resulting artifact hashes. Run baseline checks where practical and disclose pre-existing failures.

A passing command proves only its declared criterion. Human-only criteria require `accept` with evidence tied to the exact candidate fingerprint; any later relevant change invalidates that acceptance. Default evidence invalidation is conservative across all source changes; optimization to impact-specific invalidation must preserve final integrated verification. A check that changes tracked source cannot verify its starting tree: record the mutation, recompute the fingerprint and rerun/inspect before acceptance. Logs have bounded tails in memory and explicit disk limits; truncation or disk exhaustion cannot become a pass.

Independent review uses a fresh non-authoring context with requirements, baseline-to-candidate diff, interface contracts and actual check evidence. Structured findings record severity, location, reason, criterion and disposition. Block unresolved P0/P1/P2 findings by default; minor P3 findings are disclosed. `waive` records an explicit human decision by finding ID, exact candidate hash and reason; only that candidate is covered, and reports disclose it. Worker/reviewer prose cannot waive findings. Reviewer failure/unavailability cannot silently skip review. Repairs invalidate checks, waivers and review for the changed candidate. For a one-task run, one fresh final review can also satisfy task review; do not duplicate equivalent calls.

Default limits: three repair calls per task; eight repair calls per run (including integration and reviewer fixes); eighty total model calls per run; thirty minutes per model invocation; ten minutes per check; 200 executable tasks; two global model slots after validation. Every limit is configurable before approval. Larger projects use explicit higher budgets or successive milestones, never silent budget expansion. Counters persist across crashes, reroutes and resume. No claim that call count equals subscription credits or currency.

Failure taxonomy: quota, authentication, unavailable model/effort/tool, invalid output, timeout, cancellation, test failure, scope drift, merge conflict, disk/state error, interrupted operation and unknown transport error. Quota pauses all new model dispatch for the affected account; authentication needs attention; test/review failures may invoke bounded repair; ambiguity pauses for inspection. At most one transport retry is allowed only with evidence that no edits/external action occurred, within the same total budget. Unknown errors are not retried forever. Failure fingerprints combine normalized error, task revision and source hash so repeated failure can escalate to the next approved tier or stop.

Self-healing means these bounded, inspectable recovery paths. It does not promise automatic recovery from every defect.

## 11. Process, permissions and authentication

Resolve the native Codex binary or verified Node entry point; avoid PowerShell shim/shell-string quoting. Record launcher path, hash and version. Use argv arrays, `shell=False`, UTF-8 stdin, concurrent stdout/stderr draining, JSONL event parsing and versioned final output contracts. Unknown informational events are logged; unknown terminal/error events fail conservatively. CLI zero exit without valid terminal output and required artifacts cannot pass.

After the minimal process adapter and private artifact storage are testable (Tasks 2–3), run an early bounded live compatibility gate in a disposable repo: saved subscription authentication, output contracts, worker permission/tool restrictions and owned cancellation. These calls consume the same twenty-four-call acceptance allowance. If core restrictions or cancellation cannot be demonstrated, stop before building the remaining engine and propose the narrow transport/policy revision. The final release gate reuses unchanged evidence and repeats probes only after relevant changes; do not defer the first feasibility check until packaging is finished.

Use a Windows Job Object or equivalent tested ownership mechanism with a race-free spawn/assignment strategy. Cancellation must stop the owned CLI, its work and descendants, including any CLI shared-daemon behavior exposed during tests. Job assignment/daemon escape is a release-blocking issue: no arbitrary process killing and no claim of cancellation while work continues. Test on this Windows host before accepting the transport. If exec cannot meet this, propose a narrow app-server transport revision for approval rather than silently reducing requirements.

Set read-only permissions for exploration/planning/review and workspace-scoped editing for coding/repair, using capabilities actually supported by the installed CLI. Do not copy the machine's current broad permission defaults. Checks run as trusted local code and require approved command contracts; Git worktrees are filesystem separation, not a security sandbox. Permission profiles and sandbox boundaries must be checked independently. No approval/sandbox/hook-trust bypass flags or global policy replacements.

Permission acceptance includes negative probes: a read-only role attempts a repository write; a coding role attempts an outside-worktree write; each attempts a forbidden external-action tool exposed by inherited MCP/plugins/hooks. Use disposable targets and harmless fake tools. Supported per-invocation tool filtering must deny those actions, not just an instruction in a prompt. Hooks/MCP startup also need policy review because they can run outside shell sandboxing. If required restrictions cannot be expressed and demonstrated, unattended use of the affected role/tool configuration is a release blocker or needs an explicitly approved architecture/scope revision.

The controller's runtime/approval database and authority-bearing artifacts stay outside every worker's writable sandbox and are never exposed through writable extra directories or an unsandboxed tool. Workers receive read-only context bundles and owned workspaces, not controller administrative access. Test direct DB/artifact tampering and `approve`, `accept`, `waive`, restore and policy-changing CLI calls from a worker, including after clearing the run marker: they must not manufacture human decisions. Apply the marker guard to all administrative mutations as defense in depth, but rely on tested OS/tool restrictions for enforcement. If the launch environment cannot isolate this boundary, do not claim unattended authorization enforcement. The outer skill/controller caller may need separately scoped access to the runtime root; it must never propagate that permission to child workers.

Use the existing CLI-managed ChatGPT authentication. Never copy or read auth token contents into logs/artifacts. Verify the effective provider and authentication for the exact worker configuration. Reject API-key-only/provider/profile overrides in subscription-only mode; do not silently fall back to API keys or other providers. Test key-environment precedence with fake harmless sentinels, never actual keys. Ordinary tests do not inherit credential environment variables. Supported CLI login may still need user renewal; report it.

Prompt/event logs can contain proprietary source or secrets emitted by tools. Before the first sensitive write, create and verify a private runtime root with a Windows DACL granting ordinary access only to the current user (plus normal SYSTEM/administrator control), and inherit that protection for the database/WAL, locks, prompts and logs. Reject reparse-point roots and permissive existing roots with an actionable error; never alter unrelated home-directory ACLs. Redact identified credentials, exclude auth/environment dumps, and document retention. Redaction cannot guarantee removal of every secret from arbitrary command output. Sharing a report is separate from sharing raw logs. No telemetry collector in this release.

## 12. Skills, plugins and the new skill

Use installed Superpowers brainstorming/planning, focused TDD, debugging and verification workflows where applicable; Ponytail keeps solutions focused. Frontend specialist skills load only for frontend tasks, including the user's global design-taste preference. Do not load hundreds of skills into each prompt.

Resolve only selected skill names/paths through the actual target CLI discovery mechanism and plugin metadata. Pin content hashes, applicable `AGENTS.md` chain and relevant config revisions. Worktree instruction resolution must preserve source project guidance, including inherited parent instructions that a different worktree parent would otherwise lose. Do not copy arbitrary parent instructions without origin/precedence metadata. A changed instruction/skill/config revision triggers unfinished-stage reassessment.

Maintain a capability matrix with states `discovered`, `tested`, `requires_user`, `unsupported`; presence is not a test. Validate filesystem skills, stdio MCP, HTTP MCP, OAuth connectors, desktop/browser tools and hook behavior separately. Preserve existing setup; no blanket installation or mutation. Required unavailable capability blocks the relevant task. Optional capability may use an already approved fallback with disclosure.

Create tracked `skills/codex-orchestrate/SKILL.md` plus minimal UI metadata only during implementation. The skill collects request/repo, runs doctor/start/status/approve/resume, presents exact plan hashes, reports evidence and invokes the existing CLI. It never duplicates scheduler/permission logic or treats report text as authorization. Workers carry a run marker and controller-start guard; disable native nested delegation where supported and verify it. A worker encountering the skill performs its assigned leaf and cannot recursively invoke the controller.

Before installation: validate frontmatter/references, test behavior in isolated fresh contexts, and exercise a real installed entry point. Preserve a pre-existing skill of that name and report the collision instead of overwriting it. Do not label a text-only skill as a production orchestrator.

## 13. Release acceptance

| ID | Required behavior and proof |
| --- | --- |
| R1 | Fresh terminal and fresh Codex session can invoke CLI and installed skill without changing global Codex config |
| R2 | Full-mode product work waits for matching plan hash; changed scope/check policy invalidates it |
| R3 | Exact configured model/effort reaches the CLI; selected combinations and subscription-only auth pass bounded live probes |
| R4 | Two genuinely independent coding leaves execute in isolated worktrees; dependencies/shared resources serialize; final combined checks pass |
| R5 | Dirty source bytes, staged index, untracked files and source branch remain unchanged during success, failure and interrupted snapshot capture |
| R6 | Crash at launch, result persistence and integration boundaries resumes without double integration, leaked writers or reset counters |
| R7 | Test failure and reviewer finding cause bounded repair, renewed checks/review and an honest terminal outcome |
| R8 | Missing/stale evidence, human-only criteria and invalid reviewer output cannot produce completion |
| R9 | Timeout/cancel stops owned activity on this Windows host; no unrelated process or user directory is touched |
| R10 | Project memory is versioned/provenanced; changed source/instructions invalidate stale context |
| R11 | Required skills/MCP/browser capabilities have standalone-session evidence or explicitly block their tasks |
| R12 | Reports include final tree identity, patch/branch, requirement coverage, commands/results, usage counters, findings, manual decisions and limitations |
| R13 | Controller schedules a 1,000-node synthetic DAG under a raised explicit cap without model calls, exceeds no slots and recovers its state; record measured runtime rather than inventing a throughput promise |
| R14 | Clean installation/upgrade backup, unsupported-schema refusal and preserved prior skill behavior are demonstrated |

Live acceptance budget proposal: at most twenty-four Codex calls total, at most two concurrent, including routing/tool checks and end-to-end demonstrations; share that budget across demonstrations, do not run twenty-four per model. This allows separate planning, coding, task/final review and repair demonstrations without pretending one model call covers them all. If it cannot prove required behaviors within the budget, report what remains and request a specific extension. Simulate quota exhaustion and transport faults; never burn the account allowance to induce real exhaustion.

All release requirements must pass or have an explicitly approved scope revision before calling the system production ready. A validated sequential core is a milestone, not fulfillment of this adaptive release.

## 14. References and linked deliverables

- [Implementation plan](../plans/2026-11-30-adaptive-orchestrator-plan.md)
- [Capability audit and verification record](../audits/2026-11-30-adaptive-orchestrator-audit.md)
- [Official non-interactive execution](https://learn.chatgpt.com/docs/non-interactive-mode): saved authentication, JSONL and output schemas.
- [Official authentication](https://learn.chatgpt.com/docs/auth): ChatGPT subscription login and API-key billing are different modes.
- [Official app-server model discovery](https://learn.chatgpt.com/docs/app-server#list-models-modellist): account-dependent catalog and reasoning efforts; no inference entitlement guarantee.

Documentation establishes supported interfaces; local tests establish this installation's behavior. Task 1's configuration/contracts/routing are implemented and independently reviewed; process execution and later runtime features remain to be implemented and release-tested. See the implementation plan for progress.
