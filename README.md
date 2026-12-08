<div align="center">

# Codex Conductor

### Plan, approve, and ship AI-assisted code changes from one terminal.

**Codex Conductor** (`codex-flow` / `flow`) is a Windows-first orchestration terminal for the Codex CLI. Review the exact plan before any file is touched, run managed workers in isolated Git worktrees, verify with real checks, and inspect a clean candidate patch before merging.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Technology](#technology) · [Documentation](#documentation) · [Report an issue](https://github.com/MuruganandamMG/codex-conductor/issues)

[![GitHub stars](https://img.shields.io/github/stars/MuruganandamMG/codex-conductor?style=flat-square&logo=github)](https://github.com/MuruganandamMG/codex-conductor/stargazers)
[![GitHub issues](https://img.shields.io/github/issues/MuruganandamMG/codex-conductor?style=flat-square&logo=github)](https://github.com/MuruganandamMG/codex-conductor/issues)
[![License](https://img.shields.io/github/license/MuruganandamMG/codex-conductor?style=flat-square)](LICENSE)

<br />

<img src="docs/images/codex-flow-workflow.gif" alt="Animated overview of planning, human approval, managed workers, checks and repair, review, and a candidate patch." width="100%" />

<sub>Illustrative workflow, not a recording of a live run.</sub>

</div>

## Why Codex Conductor

Keep the whole change process visible in one place. Ask a question or describe a change in the terminal, review the plan before work begins, then follow execution through checks, review, and a patch you can inspect.

- **One input for questions and changes.** Questions use read-only execution; change requests move into planning.
- **Clear human approval.** Review the proposed tasks, file scopes, and checks, then approve the exact plan shown in the UI.
- **Managed work.** Workers use isolated Git worktrees. Checks, bounded repair, and independent review contribute evidence to the candidate.
- **Reviewable output.** Inspect a candidate patch and JSON report before bringing changes into your project.
- **Useful run controls.** Browse projects and saved runs, follow activity, and pause or stop work from the terminal.

## How it works

1. **Plan:** Flow inspects the request and prepares scoped tasks and checks without editing project files.
2. **Approve:** Review the plan in the UI and approve that exact plan.
3. **Execute:** Managed workers perform eligible tasks in isolated worktrees. Flow runs checks and bounded repair.
4. **Review:** An independent review checks the candidate; Flow exports a patch and report for you to inspect.

## Technology

These badges show the project’s runtime and tools. The stack is also available as a [custom graphic](docs/images/codex-flow-stack.svg).

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Windows](https://img.shields.io/badge/Platform-Windows-0078D4?style=for-the-badge&logo=windows&logoColor=white)
![PowerShell](https://img.shields.io/badge/PowerShell-Terminal-5391FE?style=for-the-badge&logo=powershell&logoColor=white)
![Textual 8.2.8](https://img.shields.io/badge/Textual-8.2.8-4B5563?style=for-the-badge)
![Git](https://img.shields.io/badge/Git-Managed_worktrees-F05032?style=for-the-badge&logo=git&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-Run_state-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Codex CLI](https://img.shields.io/badge/Codex_CLI-0.172.0-111111?style=for-the-badge&logo=openai&logoColor=white)
![Gemini advice via agy](https://img.shields.io/badge/Gemini_advice-via_agy-8E75B2?style=for-the-badge&logo=google&logoColor=white)

## Quick start

### Requirements

- Windows and a local fixed volume with persistent Windows ACL support.
- Python 3.12 or newer, Git, and Windows Terminal (recommended).
- Codex CLI **0.172.0** with an active CLI-managed ChatGPT sign-in. This is the version verified by this checkout; run `flow doctor` after changing your Codex CLI installation.
- The `agy` CLI for the default Gemini advisory calls. Use `/hybrid off` to run without Gemini advice.

Codex planning and execution use the existing CLI-managed ChatGPT account. Optional Gemini advice uses your installed `agy` CLI and its account configuration. Both can use account capacity.

### Install

Install Flow for your Windows account with [pipx](https://pipx.pypa.io/):

```powershell
python -m pip install --user pipx
python -m pipx ensurepath
git clone https://github.com/MuruganandamMG/codex-conductor.git
cd codex-conductor
python -m pipx install .
```

Open a new terminal in the project you want to work on, then start Flow:

```powershell
flow
```

Type a request such as `Add regression tests for login`. Review the plan in Flow and choose **Approve plan** to begin. When the candidate is ready, use **View patch** and **View report** to inspect the result.

Both `flow` and `codex-flow` commands are installed. For standalone commands, upgrades, uninstall, offline installation, and troubleshooting, see the [operating guide](docs/guide.md).

## Approval and execution boundaries

- Approval applies to the exact plan on screen. A revised plan can require a new approval.
- Candidate changes stay in Flow-managed worktrees and are exported for review.
- Check results and human decisions are recorded against a candidate identity.
- Repair has defined limits; failures do not silently expand its budget or file scope.
- Gemini suggestions are advisory context only. They cannot approve plans, edit files, or replace Codex execution and checks.

## Model defaults

Flow ships with these defaults for both routing tiers. All use medium effort; models still require verified availability before worker execution.

| Stage | Default model |
|---|---|
| Inline Q&A | Sol 6 |
| Exploration | Terra 6.1; Luna 6 fallback |
| Planning | Astra 6.2 |
| Execution | Sol 6.2 |
| Debug / repair | Luna 6, with Gemini Hydrogen advice |
| Review | Luna 6; Terra 6.1 fallback |

Open **Models** or `/model`. **Apply for session** changes new work in the current project temporarily. **Save as default** saves the displayed settings for future sessions and projects in `~/.codex-flow/config.toml`. Existing project configuration and session choices take precedence. Saving does not change approved runs. Fallback pools use verified availability; they do not classify simple tasks automatically.

Save inline Q&A defaults separately from worker models in `~/.codex-flow/config.toml`:

```toml
[conversation]
model = "gpt-6-sol"
effort = "medium"
```

Project `.codex-flow.toml` settings override user defaults; session choices override project settings. Without a conversation setting, Q&A uses Sol 6 medium.

## Gemini advice

Gemini Hydrogen medium advice is enabled by default for planning, execution, repair, and review. Use `/hybrid off` to turn it off for new runs in the current project session, or `/hybrid on` to turn it back on. There is no separate agy button or terminal.

To disable it by default for this user account, add this to `~/.codex-flow/config.toml`:

```toml
[policy]
gemini_assistance = false
gemini_model = "gemini-4-hydrogen-medium"
```

Gemini runs at medium effort and receives bounded request, task, and check context with session tool permissions denied. Its calls share the run budget, Activity history, cancellation, and process ownership. Gemini failures require attention. Codex implements the work, performs independent review, and the controller executes approved checks. Gemini advice never counts as approval or check evidence.

**How hybrid consultation works:**
- Before each managed GPT implementation or repair attempt (including individual task workers and final integration repair), Flow consults Hydrogen with bounded task, acceptance, context, and failure-feedback excerpts.
- GPT retains file-writing responsibility; the two CLIs do not edit the same task concurrently.
- Each consultation shares the existing call budget, cancellation, process ownership, and Activity history. Native checks and independent review remain required.
- This is a two-model collaboration workflow, not a trained mixture-of-experts model or unrestricted nested CLI agents. It adds one bounded consultation per worker attempt; no claim of measured token savings or guaranteed output quality is made.

## Documentation

| Guide | What you’ll find |
| --- | --- |
| [Operating guide](docs/guide.md) | Installation, commands, configuration, recovery, and troubleshooting |
| [Development and roadmap](docs/guide.md#development-and-roadmap) | Set up a development environment and see planned work |
| [Latest terminal verification](docs/verification/2026-12-03-terminal-redesign.md) | UI behavior, test results, and the verified environment |
| [Terminal maintenance skill](skills/codex-flow-terminal/SKILL.md) | Guidance for developing and debugging Flow’s terminal |

## Project status

**Available:** unified interactive terminal, plan approval, project and saved-run pickers, managed execution, checks and bounded repair, candidate review, patch/report export, and optional Gemini planning/review advice through `agy`.

Codex CLI handles managed execution and checks. Gemini via `agy` provides advisory suggestions only; it is not a worker or execution provider.

**Planned:** worktree and disk-usage views, cleanup, and unified maintenance commands. macOS and Linux support is deferred; Flow currently targets Windows.

## License

Codex Conductor is released under the [MIT License](LICENSE).
