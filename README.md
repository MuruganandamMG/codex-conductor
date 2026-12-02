<div align="center">

# Codex Conductor

**One terminal for questions, approved changes, and live orchestration.**

Ask about your project. Approve a scoped plan. Follow workers, checks, repair, and review from the same input bar.

[Get started](#get-started) · [Explore the terminal](#the-terminal) · [Operating guide](docs/guide.md) · [Verification](#verification)

<img src="docs/images/codex-flow-overview.png" alt="Six-stage workflow: read-only planning, human plan approval, isolated workers, checks and repair, independent review, then a candidate patch and JSON report." width="100%" />

The repository is **Codex Conductor**. The package and terminal command are **`codex-flow`**.

</div>

## Built with

<img src="docs/images/codex-flow-stack.svg" alt="Python 3.12+, PowerShell, Textual, Git, SQLite, and Codex CLI." width="100%" />

Python runs the controller. Textual renders the interface. Git provides managed worktrees; SQLite records run state. Model turns use the installed Codex CLI and its existing ChatGPT sign-in.

## What you get

| Capability | In practice |
| --- | --- |
| **One persistent input** | Ask questions or describe changes without choosing a chat/run mode. Use ↑ / ↓ to recall session history. |
| **Live stage cards** | Inspect planning, workers, checks, repair, review, and integration while work proceeds. |
| **Structured status first** | See the current task, command or file when available, check outcomes, and repair iteration. Open raw logs on demand. |
| **Approval before edits** | Writable workers wait for approval of the exact plan hash. |
| **Managed execution** | Workers use isolated Git worktrees. Parallel execution requires verified compatibility and eligible tasks. |
| **Reviewable output** | Inspect a candidate patch and a JSON report with checks, findings, and evidence. |

Questions use verified read-only execution. Change requests enter planning automatically. The terminal stays with Flow throughout.

<details>
<summary><strong>View the animated workflow</strong> — a 14-second illustrative walkthrough</summary>

<img src="docs/images/codex-flow-workflow.gif" alt="Animated walkthrough of planning, exact-hash approval, worker execution, checks and repair, review, and candidate export." width="100%" />

This is a workflow illustration, not a recording or evidence of a completed run. The static overview above shows the same stages without motion.

</details>

## Get started

You need **Windows**, **Python 3.12+**, **Git**, and **Codex CLI 0.172.0** with an existing CLI-managed ChatGPT sign-in. State storage requires a local fixed volume with persistent Windows ACL support. Windows Terminal is the recommended host.

From PowerShell:

```powershell
git clone https://github.com/MuruganandamMG/codex-conductor.git
cd codex-conductor
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-ui.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\.venv\Scripts\codex-flow.exe doctor --repo 'D:\My Project'
.\.venv\Scripts\codex-flow.exe shell --repo 'D:\My Project'
```

Replace `D:\My Project` with your project folder. This installs the checkout into a local environment. For a persistent `codex-flow` command on PATH, offline wheels, or an isolated external Python runtime, follow the [owned installation guide](docs/guide.md#installing-flow).

The Codex version is checked explicitly; a newer CLI may require a compatibility update. Model turns and live probes can consume account capacity. Flow uses the CLI-managed ChatGPT route, with no API-key fallback.

## Your first change

1. **Describe the work.** Type `Add regression tests for login` in the input bar. Flow prepares a plan.
2. **Review the scope.** Open `/plan` and inspect the tasks, write scopes, checks, and approval hash.
3. **Approve that plan.** Enter `/approve EXACT_PLAN_HASH` using the displayed hash. Eligible workers then execute in managed worktrees.
4. **Follow the result.** Inspect cards as checks, bounded repair, review, and integration proceed. Flow foregrounds decision points when human input is needed.
5. **Review the candidate.** Open `/diff` and `/report`. Applying the patch to your source checkout is your next decision.

A question such as `How is login tested?` returns an inline read-only answer instead of opening a change pipeline.

## The terminal

<img src="docs/images/codex-conductor-terminal.svg" alt="Illustrative Textual terminal showing stage cards above a persistent input bar." width="100%" />

*Rendered from the Textual interface with illustrative sample data; not a live execution recording.*

| Key | Action |
| --- | --- |
| **↑ / ↓** | Recall previous input; return to your unfinished draft after the newest entry |
| **F6 / Shift+F6** | Select the next / previous card |
| **F2** | Toggle structured status and raw output |
| **F3 / Esc** | Expand a card / return to the overview |
| **F4** | Focus the input bar |
| **Page Up / Down** | Scroll the expanded inspector |
| **Ctrl+Page Up / Down** | Load older / newer retained log pages |
| **Ctrl+P / Ctrl+X** | Request a run-wide pause / cancellation |

Worker panes are read-only inspectors. Pause can wait for a safe boundary; a control request is distinct from confirmed controller state. Input recall stays in memory for the current terminal session.

<details>
<summary><strong>Useful commands inside Flow</strong></summary>

| Command | Purpose |
| --- | --- |
| `/plan` | Read the current plan and its hash |
| `/approve EXACT_PLAN_HASH` | Approve the displayed plan and execute |
| `/attach RUN_UUID` | Attach to an existing run in this project |
| `/pause`, `/cancel`, `/resume` | Request a pause, cancel, or reconcile and continue |
| `/diff`, `/report` | Inspect candidate artifacts inside the terminal |
| `/accept CRITERION_ID HASH evidence text` | Record human acceptance for an exact candidate |
| `/waive FINDING_ID HASH reason text` | Record a candidate-bound finding waiver |
| `/revise --config "PATH"` | Revise configuration; an existing plan requires renewed approval |
| `/project "PATH"` | Switch projects before attaching a run |
| `/help`, `/exit` | Show controls / shut down safely |

The [operating guide](docs/guide.md#command-reference) documents the separate PowerShell subcommands and their flags. Scripts can continue using `start`, `status`, `approve`, `resume`, `pause`, `cancel`, `diff`, and `report` directly.

</details>

## Execution boundaries

- **Approval is specific.** The hash binds the plan and controller inputs. A revision can require renewed approval.
- **Checks are evidence.** Outcomes bind to a candidate fingerprint. Manual acceptance and waivers record explicit human decisions.
- **Work stays managed.** Flow prepares candidate changes in owned worktrees and exports a patch for review.
- **State is private.** Windows ACL checks, native process ownership, and durable records support recovery. Slot quarantine is released only with positive stopped-worker/job proof.
- **Repair is bounded.** Failures do not silently increase budgets or grant additional write scope.

See [configuration and storage](docs/guide.md#configuration-and-files), [recovery](docs/guide.md#inspect-pause-or-recover-a-run), and [troubleshooting](docs/guide.md#troubleshooting) for operational details.

## Verification

The [Windows verification record](docs/verification/2026-12-02-unified-live-terminal.md) records the full regression run, focused follow-up checks, native PowerShell launcher checks, and live read-only Codex Q&A. Worker and repair paths in that record use deterministic inference fixtures with real Git and native checks.

The [earlier Windows acceptance record](docs/verification/2026-11-30-windows-acceptance.md) documents additional orchestration exercises. The records describe the tested environments and evidence. Classic console hosts and cross-volume upgrade layouts have limits described in the operating guide and verification record.

## Project status

**Implemented:** the unified Textual terminal, inline Q&A, managed change pipeline, exact-hash approval, bounded repair and review, candidate export, and owned installation tooling.

**Planned:** run inventory, disk/worktree usage views, cleanup, and unified maintenance commands. These are roadmap items, not currently available commands.

To work on the project, see [development instructions](docs/guide.md#development-and-roadmap). To regenerate the visual assets, install Pillow in a development environment and run `python docs/render_readme.py`; Pillow is not a runtime dependency.

---

[Operating guide](docs/guide.md) · [Design notes](docs/superpowers/plans/2026-12-02-unified-live-terminal.md) · [Report an issue](https://github.com/MuruganandamMG/codex-conductor/issues)
