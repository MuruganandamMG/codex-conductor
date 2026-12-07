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
| **Activity at a glance** | Follow current work on the left, with plain summaries and clear next actions. Open technical details only when needed. |
| **Structured status first** | See the current task, command or file when available, check outcomes, and repair iteration. Open raw logs on demand. |
| **Click-based approval** | Review the proposed work and choose Approve plan. Flow carries the exact hash automatically; writable workers wait for that decision. |
| **Project and run pickers** | Browse project folders and select saved runs through the UI. |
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

Install once from Command Prompt or PowerShell:

```cmd
python -m pip install --user pipx
python -m pipx ensurepath
git clone https://github.com/MuruganandamMG/codex-conductor.git
cd codex-conductor
python -m pipx install .
```

Open a new terminal in any project folder and run `flow`. To switch folders from the terminal UI, choose **Project**.

Both `flow` and `codex-flow` are available to your Windows account. After pulling updates, run `python -m pipx install --force .` from the checkout. To remove the installation, run `python -m pipx uninstall codex-flow`. For offline wheels or an installation that also installs the Codex skill, see the [owned installation guide](docs/guide.md#installing-flow).

If you update Codex CLI, run `flow doctor` in your project folder before starting a run. If it reports an unsupported version, keep using the verified CLI 0.172.0 or report the version and diagnostic category in a [compatibility issue](https://github.com/MuruganandamMG/codex-conductor/issues). Model turns and live probes can consume account capacity. Flow uses the CLI-managed ChatGPT route.

## Your first change

1. **Describe the work.** Type `Add regression tests for login` in the input bar. Flow prepares a plan.
2. **Review the scope.** Choose **Review plan** and inspect the tasks, file scopes, and checks in the review dialog.
3. **Approve that plan.** Choose **Approve plan**. Flow binds the decision to the exact displayed plan; you do not need to copy a hash or type a command.
4. **Follow the run.** Use **Activity** to see current work, progress, and anything needing your attention. Conversation stays on the right on wide terminals.
5. **Review the candidate.** Choose **View patch** or **View report** when the changes are ready. Applying the patch to your source checkout is your next decision.

A question such as `How is login tested?` returns an inline read-only answer instead of opening a change pipeline.

## The terminal

<img src="docs/images/codex-conductor-terminal.svg" alt="Codex Flow with Activity open, showing the current stage, worker output, conversation, and Send button." width="100%" />

*Rendered from the Textual interface with illustrative sample data; not a live execution recording.*

### Everyday controls

| Control | What happens |
| --- | --- |
| **Project** | Browse folders and select the project to work on. |
| **Open run** | Select a saved run for the current project. |
| **Activity** | View current work and progress; switch tabs on compact terminals. |
| **Models** | Choose the model and reasoning effort for new work. |
| **Run actions** | Find saved runs, model settings, review actions, plan permissions, and agent details. |
| **Open agy** | Open the installed agy CLI in a separate project terminal with medium effort. This session is independent of the managed Codex pipeline. On compact screens, find it under Run actions. |
| **Review plan** | Read requirements, tasks, file scopes, risks, dependencies, and checks. **Approve plan** approves that exact snapshot. |
| **Retry planning / Resume / Continue** | Retry eligible planning failures or continue an approved run, according to its current state. |
| **Pause / Stop work** | Request a run-wide pause or safe cancellation. Stopping is confirmed by the controller. |
| **View changes / View report** | Open the proposed patch or JSON evidence report. |
| **Record manual decision** | Select a manual criterion or finding and enter evidence or a waiver reason. Flow supplies the candidate identity. |
| **Choose configuration** | Browse to a configuration file. A revised plan requires renewed review. |

The terminal uses warm paper surfaces, dark text, coral actions, and blue focus indicators. On wide terminals, **Activity** is on the left and **Conversation** is on the right, with the message box inside Conversation. Below 100 columns, use the **Activity** and **Conversation** tabs; drafts stay when you switch. Activity shows a welcome state before work starts, readable summaries during work, and clear actions when a decision is needed. **All steps** reveals upcoming steps and reported subtasks; **Tools** reveals optional controls: **Details** shows internal context, and **Technical log** shows recent process output. Hiding Tools returns to the readable summary. **Follow current** returns from an earlier selected step to active work; **Latest output** scrolls the current view to its latest entry.

Flow binds decisions to the selected run, plan hash, and candidate. Updates preserve your draft and scrollback. The stage selection follows active work until you choose a stage. Messages rewrap when you resize the terminal.

The same inspector handles planning, execution, checks, repair, review, and integration. Additional stages such as deployment appear only when reported by the event source; Flow does not currently implement a deployment executor. Agent rows describe observations, not enabled provider capabilities.

### Keyboard shortcuts

| Key | Action |
| --- | --- |
| **Enter / Shift+Enter** | Send the message / insert a new line. Long pasted messages wrap and scroll vertically. |
| **Alt+↑ / Alt+↓** | Recall previous input; return to your unfinished draft after the newest entry |
| **↑ / ↓** | Move through a multiline draft; recall history for a short single-line draft |
| **F6 / Shift+F6** | Select the next / previous stage or agent |
| **F2** | Toggle structured status and raw output |
| **F3 / Esc** | Hide step list / return to progress view |
| **F4** | Focus the input bar |
| **F7** | Return the inspector to its latest output |
| **F8** | Open model settings |
| **F9** | Show or hide Activity |
| **F10** | Open Run actions |
| **Ctrl+C** | Copy selected text in the message box. Outside Conversation, request a stop; three quick presses close safely. |
| **Page Up / Down** | Scroll the focused inspector or conversation |
| **Ctrl+Page Up / Down** | Load older / newer retained log pages |
| **Ctrl+P / Ctrl+X** | Request a run-wide pause / cancellation |

Worker panes are read-only inspectors. Pause can wait for a safe boundary; a control request is distinct from confirmed controller state. Input recall stays in memory for the current terminal session.

<details>
<summary><strong>Advanced: optional slash commands and scripting</strong></summary>

The controls above cover ordinary use. These commands remain available for experienced users and existing workflows.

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

## Agents and provider support

| Provider | Current status |
| --- | --- |
| **Codex CLI** | Enabled. Uses verified CLI capabilities and existing CLI-managed ChatGPT sign-in. |
| **Antigravity** | Planned. No execution adapter is enabled yet. |

Flow controls isolated stage agents and workers. Cards and the **Agents** view expose reported identities and parent relationships; separately reported child agents can have distinct cards. Current verified Codex worker controls disable nested CLI agents. Agent labels and queued cards do not imply that an additional process is executing.

Future Antigravity integration must preserve approval, capability checks, bounded streams, process ownership, and worktree isolation. The [UI and provider design](docs/superpowers/plans/2026-12-02-ui-controls-and-providers.md) records that boundary.

## Specialized maintenance skill

The [codex-flow-terminal skill](skills/codex-flow-terminal/SKILL.md) helps agents develop and debug Flow's terminal: UI-first decisions, default stage visibility, draft preservation, stale-decision rejection, and provider integration boundaries.

Invoke it as **`$codex-flow-terminal`** in a Codex environment where the skill is installed. Its source is included under `skills/codex-flow-terminal/`; installation and discovery are separate from the application's runtime dependencies. It supports maintaining Flow itself, while the existing `codex-orchestrate` skill supports operating managed runs.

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

The [UI controls verification record](docs/verification/2026-12-02-ui-controls.md) covers the newer forms, default stage cards, typed decision binding, specialized skill, and provider-status presentation.

## Project status

**Implemented:** the unified Textual terminal, folder and run pickers, plan approval and manual-decision forms, default stage cards, input recall, reported agent relationships, inline Q&A, managed execution, bounded repair/review, candidate export, and owned installation tooling.

**Planned:** Antigravity execution, disk/worktree usage views, cleanup, and unified maintenance commands. Saved runs are already available through **Open run** in the terminal.

### macOS and Linux support

Deferred until the port is requested.

- [ ] Discover and verify native Codex CLI installations on macOS and Linux.
- [ ] Add private state storage and process-owned locks for both platforms.
- [ ] Add worker process containment, cancellation, and crash recovery.
- [ ] Test installation, launcher discovery, and the full run lifecycle on Windows, macOS, and Linux.

To work on the project, see [development instructions](docs/guide.md#development-and-roadmap). To regenerate the visual assets, install Pillow in a development environment and run `python docs/render_readme.py`; Pillow is not a runtime dependency.

The project is released under the [MIT License](LICENSE).

---

[Operating guide](docs/guide.md) · [Design notes](docs/superpowers/plans/2026-12-02-unified-live-terminal.md) · [Report an issue](https://github.com/MuruganandamMG/codex-conductor/issues)
