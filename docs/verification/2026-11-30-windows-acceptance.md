# Windows acceptance evidence — 2026-11-30

Updated 2026-12-01 (Asia/Kolkata). Release acceptance remains blocked by the saved account's observed usage limit; no further inference was attempted after that response.

This record distinguishes observed behavior from release gates. The final aggregate suite after the workspace-layout correction passed 209 tests in 411.072 seconds, with one native file-symlink test skipped because Windows denied symlink creation (WinError 1314). The later integration-control preservation change has an additional passing focused regression. Test totals are evidence of exercised cases, not a reliability guarantee.

## Environment and boundaries

- Windows; Python 3.12.10; SQLite 3.49.1; Git 2.55; Codex CLI 0.172.0.
- Actual live turns used `gpt-6.1-sol` with medium reasoning and the saved CLI-managed ChatGPT login. No API-key fallback was used. Subscription tier, remaining allowance and reset time were not independently verified.
- All live acceptance attempts share one durable 24-reservation budget, including failed preflights. The master run is `7f8b5533-1541-444c-8754-90f0d5471730`; counters are never reset between demonstrations.
- Configuration is separate from private state: `~/.codex-flow/config.toml`, protected `~/.codex-flow/state`, ordinary owned code checkouts in `~/.codex-flow/worktrees`. Checkout ownership metadata remains private. Existing explicit state roots and retained checkout bindings are preserved.
- Generic workers do not inherit desktop, plugin, hook or arbitrary MCP access. A required capability without standalone evidence blocks its task. This release does not establish universal unattended compatibility with installed plugins.

## Observed gates

| Gate | Evidence | Status |
| --- | --- | --- |
| Exact approval and immutable revisions | Config, contract, recovery and CLI tests reject stale hashes and changed instruction/configuration inputs; real planner and exact approval recorded | Passed exercised cases |
| Subscription-only model transport | Actual structured responses; exact configured model/effort; official resolved ChatGPT endpoint accepted, custom routing/API fallback rejected | Passed selected pair |
| Role sandbox | Actual shell writes denied in read-only role and outside coding workspace; controller/admin decoy mutations denied and bytes unchanged | Passed selected host/configuration |
| Private state versus writable code | Actual coding write succeeded in ordinary checkout; protected sentinel read/write denied, contents and exact three-trustee binary ACL unchanged | Passed boundary probe |
| Source preservation and integration | Real Git fixtures cover staged/dirty/untracked bytes, source branch/index, stale-parent combined checks, semantic/text conflicts and patch replay | Passed deterministic fixtures |
| Crash recovery and ownership | Native hard-killed controller/child/descendant fixtures, exact PID/creation time/named job reconciliation, retained reservations and host-slot quarantine | Passed deterministic/native fixtures |
| Actual CLI cancellation | Owned live Codex process stopped after thread/turn start; durable worker cleared after positive stop proof | Passed; did not interrupt an active shell command |
| Native check cancellation | Durable cancel request interrupts a running native verification command before its delayed write; interrupted evidence retained | Passed focused regression |
| Bounded repair and honest acceptance | Runtime, check and review fixtures exercise failed checks, independent/final review repair, fresh evidence, manual continuation, stale/missing evidence and bounded counters | Passed deterministic fixtures; live repair scenarios pending |
| Project memory/instructions | Versioned provenance, cross-session reload and invalidation; source/worktree instruction chains and selected skill hashes | Passed deterministic fixtures |
| Scheduler scale | 1,000-node raised-cap DAG with mid-run reopen, zero model calls; final aggregate measured 46.578 seconds on this host | Passed measured fixture |
| Installation | Isolated install, collision preservation, active schema lease refusal, hashed upgrade backup and uninstall retaining run state; actual user installation and fresh PowerShell discovery/help/doctor/status | Passed installation and shell checks |
| Actual parallel product coding | Original protected-ancestor attempt blocked; after separation both real workers edited their respective files, preserved fixed tests, and stopped because sandbox access to the approved Python executable was denied. Both exact approved commands subsequently passed in the trusted controller | Code/check evidence passed; review/integration pending |
| Fresh installed skill/session | Source metadata and local shell checks pass. Actual one-shot fresh Codex probe hit the provider usage limit before any shell command | Blocked by quota; model discovery unverified |

## Retained evidence

Detailed sanitized reports and disposable fixtures are retained locally under `.superpowers/sdd/2026-11-30-adaptive-orchestrator-plan/`: `live-sandbox-report.md`, `live-layout-report.md`, `live-workflow-report.md`, `release-review.md`, `release-fixes-report.md`, module reports, and the acceptance database/artifacts under `early-live/`. Raw tool logs and model output remain private and are not copied into this public report.

The independent review identified production parallel wiring, manual continuation and crash-resume gaps. Changes addressed those paths and targeted regressions passed. The subsequent Windows live run exposed the protected-ancestor layout issue, which led to the separate checkout/state layout above.

## Installed paths

- CLI environment: `C:\Users\Muruganandam\.codex-flow\environment`.
- Launcher already on the existing PATH: `C:\Users\Muruganandam\AppData\Roaming\npm\codex-flow.cmd`.
- Skill: `C:\Users\Muruganandam\.codex\skills\codex-orchestrate`.
- Orchestrator configuration: `C:\Users\Muruganandam\.codex-flow\config.toml`; normal roles use `gpt-6.1-sol` / medium, stronger roles use high after compatibility checks. GPT-6.2 Sol and Astra are absent.
- Private default state: `C:\Users\Muruganandam\.codex-flow\state`.

Installation did not change PATH, Codex authentication/configuration, MCP configuration, third-party skills or external services. Default `doctor` was observed to return discovery-only `unverified` model entries without inference; it does not misrepresent the separate live acceptance evidence as current configuration proof.

## Retained live candidates and account block

The same approved project run remains `6005d616-9a10-4b42-880d-fded43177a81`. Coding attempts `b991d47a-9911-4c93-b770-dbc78d0e83af` and `b53ba74f-5d8a-4a24-be2c-562cd02c22e6` produced the actual `double(value)` and `triple(value)` implementations in separate owned worktrees. Each changed only its assigned file; both fixed test files match the baseline bytes. Worker-reported tests remained unverified because the approved WindowsApps Python executable was inaccessible inside the sandbox.

On continuation, the controller ran both unchanged approved check contracts through the production native-check path. Both exited zero, with evidence bound to these exact Git tree fingerprints:

- Left: `022f44bfa8bfe588ed442cbe02fd0067b4ef677c`.
- Right: `5b23f274b79dcb8aecd0a87943ccf381c86223d1`.

The controller did not reinterpret a worker's blocked response as completion. No review, integration, source modification or completed event was manufactured. Both candidate diffs are preserved in `live-workflow/retained-workers.patch`; check evidence and inspection are in `live-workflow/controller-inspection.json`.

Fresh installed-skill attempt `0c4d9332-3006-4e4b-adfc-9a79f62ad40d` was charged as reservation 16 of the shared 24-call cap. The provider returned `quota-exhausted` before any command execution. Its text suggested Dec 7, 2026 at 7:12 PM without a timezone; this is not a guaranteed availability time. It also emitted a skill-context-budget warning. A successful local shell read of the installed skill does not establish automatic model discovery.

The shared master has 16 reservations, the project has 8, and both have zero recorded workers. Durable subscription gates were closed and read back at the project runtime, shared acceptance root, its actual probe resource root, and the installed default state root. Existing budget counters, approval, edits and artifacts remain intact. No further retry or API/provider fallback occurred.

Remaining acceptance work after account availability is verified: two task reviews and final combined review/integration of retained candidates; a fresh installed-skill model probe preserving the prior failed attempt; and the prepared four-call live repair/review fixture. These eight calls fit the eight remaining reservations only if each succeeds. Do not silently increase the cap or reset counters. Live dependent-task coverage remains distinct from the passing deterministic dependency/rebase fixtures.

## Final verification

Final aggregate command: `python -m unittest discover -s tests -q` — 209 tests, 411.072 seconds, `OK (skipped=1)`. The integration-control boundary regression added afterward passed separately in 0.109 seconds. After the final evidence writes, both acceptance/project SQLite databases passed `integrity_check` and `foreign_key_check`, and the installed environment/skill/launcher ownership manifest and hashes verified without mutation. The installed implementation is available, but the full adaptive release is **not production accepted** while the live review/integration, skill discovery and repair gates remain unpassed.
