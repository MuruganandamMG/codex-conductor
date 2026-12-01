# Windows acceptance evidence

Updated 2026-12-01 (Asia/Kolkata). The installed core workflow and skill invocation now pass their live checks. The repair demonstration also passed its fresh independent final review with no findings. Following the user instruction to finish the fixes after the one-additional-call request, the same shared validation cap was revised from 24 to 25 without resetting counters. The final review used reservation **25/25**.

## Observed environment and installation

- Windows; Python 3.12.10; SQLite 3.49.1; Git 2.55; Codex CLI 0.172.0.
- Actual live turns selected `gpt-6.1-sol` with medium reasoning and the saved CLI-managed ChatGPT login. No API-key/provider fallback or separate API billing route was used. The desktop account surface subsequently reported ordinary usage allowed; the successful recovery inference confirmed access.
- CLI package environment: `C:\Users\Muruganandam\.codex-flow\environment`.
- Launcher on the existing PATH: `C:\Users\Muruganandam\AppData\Roaming\npm\codex-flow.cmd`.
- Skill: `C:\Users\Muruganandam\.codex\skills\codex-orchestrate`.
- Ordinary direct Python runtime: `C:\Users\Muruganandam\.codex-flow\python-runtime\python.exe`.
- Configuration: `~/.codex-flow/config.toml`; private state: `~/.codex-flow/state`; ordinary code checkouts: `~/.codex-flow/worktrees`. Authority-bearing checkout metadata remains private.
- Normal configured roles use Sol 6.1/medium; stronger roles use high after compatibility checks. GPT-6.2 Sol and Astra are absent. PATH, registry settings, Codex authentication/configuration, MCP configuration and third-party skills were preserved.

The Windows Store execution alias could run in a normal terminal but failed inside the model sandbox. A user-owned copy of the already installed signed CPython runtime, including its license, now supplies the direct launcher executable. Its 841 files (37,335,668 bytes) have a retained hash manifest; Python binaries have valid Python Software Foundation signatures, and VC runtime binaries have valid Microsoft signatures. No download was required.

The installer supports `--runtime-python`, pins its path/hash, retains it on upgrade, verifies it before upgrade/uninstall, and leaves the external runtime in place on uninstall. The launcher uses `-B -I` and an explicit isolated package path. Actual owned upgrades preserved previous environments/skills/launchers in backups. A fresh PowerShell launch from another directory with a poisoned PYTHONPATH passed.

## Requirement evidence

| Requirement | Observed evidence | Result |
| --- | --- | --- |
| R1 CLI and skill | Fresh PowerShell help/doctor/status; actual model read installed SKILL.md; installed help exited zero inside actual model sandbox on review19 and repair 22 | Passed selected host/session |
| R2 exact approval | Immutable revision/hash tests and the retained real approved plan; approval remained current through continuation | Passed |
| R3 routing/auth | Exact selected model/effort, saved ChatGPT login, official resolved endpoint, reroute/API/custom-endpoint rejection tests | Passed selected pair |
| R4 parallel coding/integration | Actual coding attempts overlapped 24.671 seconds; scoped changes; both independent task reviews accepted; serial integration and original combined/final checks passed | Passed two-worker demonstration |
| R5 source preservation | Dirty/index/untracked/branch fixtures; real source stayed clean and fixed tests matched baseline bytes | Passed exercised cases |
| R6 recovery | Native hard-kill/job/PID/time/quarantine fixtures; retained partial candidates inspected and continued without coding reruns or counter resets | Passed exercised boundaries |
| R7 bounded repair/review | Actual failing native check, model repair, real medium reviewer finding, second model repair, renewed native checks; deterministic counter/final-repair fixtures | Passed live check/review repair demonstration |
| R8 honest acceptance | Missing/stale/manual/mutated evidence rejection; new authenticated review handoff rejects invalid evidence before inference; original rejected review preserved | Passed exercised cases |
| R9 owned cancellation | Actual Codex cancellation after turn start; native descendants/hard-kill fixtures; running native check interrupted before delayed write | Passed observed cases |
| R10 memory | Provenance, reload, instruction chains and invalidation fixtures | Passed deterministic fixtures |
| R11 tools | Actual shell and role write denials, positive code write, protected-state read/write denial with identical binary ACL; unavailable capabilities block their tasks | Passed selected capabilities |
| R12 reporting | Completed candidate-bound native checks/reviews, final tree/commit, real patch, usage/findings/coverage and retained original failures | Passed main workflow |
| R13 scale | Raised-cap 1,000-node DAG with mid-run reopen and zero model calls; measured 123.047 seconds during the final concurrent suite (earlier serial aggregate: 46.578 seconds) | Passed measured fixture |
| R14 installation | Isolated install, collision preservation, schema lease refusal, owned backups, external interpreter pinning, fresh shell and actual sandbox launch | Passed exercised install/upgrade cases |

## Actual completed main workflow

Project run: `6005d616-9a10-4b42-880d-fded43177a81`. The actual planner and exact approval were retained. After correcting private-state/ordinary-checkout separation, real workers edited only their assigned files; both fixed test files stayed unchanged. They stopped because their explicit approved WindowsApps check executable was inaccessible inside the sandbox. The controller subsequently ran the unchanged approved commands successfully as the trusted check executor and recorded exact candidate evidence before continuation.

Actual review 18 correctly exposed a controller defect: the reviewer received check contracts without the private passing results. Production change `27e9398` now authenticates latest check contracts, environment/candidate hashes, actual exit status and complete log digests before handing bounded, scrubbed outcomes to the reviewer. Missing, stale or modified evidence blocks before model selection. The original finding was retained; no waiver or fabricated human acceptance was used.

Actual fresh reviews 19, 20 and 21 all accepted with no findings. Production native combined/final checks passed and both tasks integrated. The project is completed at 12/12 model calls, with zero workers, current approval and unchanged source checkout:

- Final tree: `ca5fc7fc96a1413c4c2346c2c8747c310fcfc57b`.
- Integration commit: `de41aab3f3238543ec63eda59683ef8ac09858fb`.
- Patch 470 bytes, SHA256 `94a5e925e24a1914b17377e14ecbe2ea5a02a558fe43268c935fa5bbe1c7d592`.
- Changed paths: exactly `left.py`, `right.py`; fixed tests match baseline.

The recovery used explicit controller inspection of retained blocked candidates and the production review/check/integration APIs. It does not claim those earlier blocked worker responses were successful or that every arbitrary interrupted operation can resume unattended.

## Completed live repair demonstration

All demonstrations share master run `7f8b5533-1541-444c-8754-90f0d5471730`; failed preflights and the earlier quota response remain charged. The provider limit later cleared; recovery 17 read the installed skill. A launcher denial found in that probe was corrected and actual sandbox launches subsequently passed. No quota reset time was assumed and no API fallback was used.

The repair fixture used the three remaining authorized reservations:

1. Native left test failed (`0 != 8`); actual repair 22 fixed its narrow left-only scope and the test passed.
2. Fresh actual review 23 found `right.py:2` always returned 0, a material correctness defect against the original triple requirement.
3. Actual repair 24 addressed that finding; both unchanged native tests then passed exit0.

The repaired candidate fingerprint is `93969b28873ef6eed2c645f21c3d3b0704af261501bffaaddb9ab93198be6e4d`. It is preserved with the original finding, actual tool streams, unchanged tests and current passing evidence. Fresh review 25 (attempt `728dbdfc-20de-4b57-bc7a-10b36fe2917c`) accepted that exact candidate with no findings. Its context carried fresh native check outcomes, hashes and bounded scrubbed logs; the reviewer independently inspected the source. The same master now records 25/25 reservations. Earlier failures, findings and consumed counters remain intact; no new allowance or automatic retry was created.

## Verification and limits

Before the single-command entry point was added, the full core suite ran **216 tests in 386.657 seconds**, across four isolated process groups. All groups passed; one native file-symlink test was skipped because Windows denied that privilege (WinError 1314). The run includes the current installer, authenticated review handoff and repeated-secret regression, native process ownership, recovery, integration, scheduler, CLI, memory and privacy cases. Both retained databases passed integrity and foreign-key checks; the installed package matches all 32 source package files, its ownership manifest verified, and all 841 owned runtime files match their recorded hashes.

An additional native regression demonstrated and fixed repeated long-secret leakage across an excerpt boundary; `2c6705e` masks known secret spans within the original visible window before replacement. Focused tests passed and an independent scoped review found no actionable issue. The fixed source is installed with retained upgrade backups.

Generic workers do not inherit arbitrary desktop, plugin, hook or MCP authority. Required unsupported capabilities block the affected task. Native skill-context-budget warnings remain recorded, so explicit observed skill invocation does not guarantee every installed skill is automatically discoverable. Dependency/rebase and shared-resource behavior are covered by deterministic fixtures; the live coding demonstration used two independent leaves and controller-managed serial integration.

Detailed evidence remains under `.superpowers/sdd/2026-11-30-adaptive-orchestrator-plan/`, including `live-workflow/retained-review-completed-summary.json`, `early-live/installed-skill-recovery-1-report.md`, copied-runtime reports and native test logs. Repair evidence and the completed successor summary are under the locally ignored `scratch/repair-acceptance/` tree. Raw streams remain private.

The main workflow, installed skill invocation and live repair/review acceptance checks described here passed on this Windows host. No unresolved finding remains in these demonstrations. The scope and operating limits above still apply; this is not a claim that every project or integration has been verified. No push or deployment occurred.


## Single-command global entry point

The installed CLI now supports `codex-flow run "REQUEST" --repo "D:\My Project"`, or `codex-flow run "REQUEST"` from the project folder. It plans, displays the exact plan/hash, obtains interactive confirmation, continues execution and exports report/patch paths in one invocation. Noninteractive input does not approve; refusal, EOF and a changed plan leave approval pending. Worker markers block the entry point.

Seven new focused tests and the combined 19-test CLI suite passed using real temporary repositories and Store approval events; they verify source preservation, report/patch export, stale approval rejection, request size, worker guards, cwd/project config and refusal paths. The installed upgrade was verified from a fresh PowerShell in another directory with `codex-flow run --help`. This wrapper verification made no additional live model calls; the prior live core acceptance remains recorded above.


## New-folder and planner capability correction

A reported first-use failure exposed two missing contracts: `run` expected preexisting Git metadata, and the planner was not given the allowed logical tool names or the distinction between its read-only role and future writable worker workspaces. Its generated plan requested unsupported raw tool names and treated the Windows Store Python alias as a provisioning problem.

`run` now initializes Git for an existing selected folder that is not yet in a repository, preserving existing files. Invalid folders and inaccessible Git metadata remain errors. Planning now receives exact logical capabilities, the ordinary controller Python executable, future workspace permissions, and instructions to avoid invented framework provisioning/manual criteria. The selected ordinary Python directory is prepended only to copied run/check environments; caller and global PATH remain unchanged. Plan validation still rejects unsupported tools.

The installed CLI was tested against the actual reported hello.py request and produced a valid one-task plan using only `shell`, explicit ordinary Python checks and no unrequested manual criteria. It reached `awaiting_approval` with a current approval hash; the diagnostic test did not approve or execute product changes. Four new planner/PATH tests, 14 CLI tests, seven single-command tests, three review-handoff tests and the full 11-test runtime/control group passed. No previous failed plan was rewritten as successful.
