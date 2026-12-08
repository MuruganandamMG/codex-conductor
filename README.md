<div align="center">

# Codex Conductor

**Plan, approve, and ship AI-assisted code changes from one Windows terminal.**

`codex-flow` gives the Codex CLI a structured human-in-the-loop workflow: read-only planning, explicit plan approval, isolated Git worktrees, real checks, bounded repair, and a clean candidate patch you can inspect before touching your main branch.

[Quick Start](#quick-start) · [Why Conductor](#why-codex-conductor) · [How It Works](#how-it-works) · [Models & Config](#model-defaults) · [Docs](#documentation) · [Report Issue](https://github.com/MuruganandamMG/codex-conductor/issues)

[![GitHub stars](https://img.shields.io/github/stars/MuruganandamMG/codex-conductor?style=flat-square&logo=github)](https://github.com/MuruganandamMG/codex-conductor/stargazers)
[![GitHub issues](https://img.shields.io/github/issues/MuruganandamMG/codex-conductor?style=flat-square&logo=github)](https://github.com/MuruganandamMG/codex-conductor/issues)
[![License](https://img.shields.io/github/license/MuruganandamMG/codex-conductor?style=flat-square)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Platform Windows](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat-square&logo=windows&logoColor=white)](#requirements)

<br />

<img src="docs/images/codex-flow-workflow.gif" alt="Animated overview of planning, human approval, managed workers, checks and repair, review, and a candidate patch." width="100%" />

<sub>Illustrative workflow, not a recording of a live run.</sub>

</div>

---

## Why Codex Conductor?

Most AI coding CLIs let edits happen immediately in your working tree. **Codex Conductor** (`codex-flow` / `flow`) keeps every stage visible, bounded, and reviewable from a single terminal:

- **One input, two modes:** Ask questions in read-only mode, or describe a change to enter structured planning.
- **Explicit human approval:** Inspect proposed tasks, file scopes, and checks before any worker touches a file.
- **Isolated Git worktrees:** Workers run inside Flow-managed worktrees—never directly on your active checkout.
- **Evidence-backed candidates:** Automated checks, bounded repair, and independent review are recorded against each candidate before you export a `.patch` and JSON report.
- **Full run control:** Switch projects, resume saved runs, follow live Activity logs, and pause or stop execution anytime.

---

## How It Works

| Stage | What happens |
| :--- | :--- |
| **1. Plan** | Flow inspects your codebase in read-only mode and drafts scoped tasks, target files, and verification checks. |
| **2. Approve** | You review the exact plan in the TUI and approve it—revised plans require fresh approval. |
| **3. Execute** | Managed workers implement tasks in isolated Git worktrees while Flow runs checks and bounded repair. |
| **4. Review** | An independent review evaluates the candidate, and Flow exports a clean patch and JSON report for inspection. |

---

## Quick Start

### Requirements

- **OS:** Windows on a local fixed volume with persistent Windows ACL support.
- **Runtime:** Python 3.12+, Git, and Windows Terminal (recommended).
- **Codex CLI:** Version **0.172.0** with an active CLI-managed ChatGPT sign-in (`flow doctor` verifies your setup).
- **Gemini advice (optional):** The `agy` CLI for default Gemini advisory calls (or run `/hybrid off` to disable).

> Codex planning and execution use your CLI-managed ChatGPT account. Optional Gemini advice uses your installed `agy` CLI configuration. Both can consume account capacity.

### Install

Install with [pipx](https://pipx.pypa.io/) for your Windows user account:

```powershell
python -m pip install --user pipx
python -m pipx ensurepath
git clone https://github.com/MuruganandamMG/codex-conductor.git
cd codex-conductor
python -m pipx install .
```

### Run

Open a terminal inside any project repository and launch Flow:

```powershell
flow
```

Try a request like `Add regression tests for login`, review the generated plan, and select **Approve plan**. Once complete, use **View patch** and **View report** to inspect the output.

> Both `flow` and `codex-flow` commands are installed. See the [operating guide](docs/guide.md) for upgrades, offline installs, standalone commands, and troubleshooting.

---

## Approval & Safety Boundaries

- **Exact-plan approval:** Approval applies strictly to the plan shown on screen; revised plans require new approval.
- **Worktree isolation:** Candidate changes stay in Flow-managed worktrees until you export and review them.
- **Bounded repair:** Failures never silently expand repair budgets or allowed file scopes.
- **Advisory-only Gemini:** Gemini suggestions never approve plans, edit files, or replace Codex execution and checks.

---

## Model Defaults

Flow ships with these defaults across both routing tiers (medium effort; verified model availability is checked before worker execution):

| Stage | Default Model |
| :--- | :--- |
| **Inline Q&A** | Sol 6 |
| **Exploration** | Terra 6.1 *(Luna 6 fallback)* |
| **Planning** | Astra 6.2 |
| **Execution** | Sol 6.2 |
| **Debug / Repair** | Luna 6 *(with Gemini Hydrogen advice)* |
| **Review** | Luna 6 *(Terra 6.1 fallback)* |

Use **Models** or `/model` in the terminal:
- **Apply for session** updates new work in the current project temporarily.
- **Save as default** persists settings to `~/.codex-flow/config.toml` for future sessions. Project `.codex-flow.toml` overrides user defaults, and session choices override project config.

To customize inline Q&A separately in `~/.codex-flow/config.toml`:

```toml
[conversation]
model = "gpt-6-sol"
effort = "medium"
```

---

## Gemini Advice (Hybrid Mode)

Gemini Hydrogen (`medium`) advice is enabled by default for planning, execution, repair, and review. Toggle it per project session with `/hybrid off` or `/hybrid on`.

To disable Gemini advice globally in `~/.codex-flow/config.toml`:

```toml
[policy]
gemini_assistance = false
gemini_model = "gemini-4-hydrogen-medium"
```

**How hybrid consultation works:**
- Before each managed GPT implementation or repair attempt (including task workers and final integration repair), Flow consults Hydrogen with bounded task, acceptance, context, and failure-feedback excerpts.
- Session tool permissions are denied for Gemini; GPT retains sole file-writing responsibility so the two CLIs never edit the same task concurrently.
- Each consultation shares the run's call budget, cancellation, process ownership, and Activity history. Native checks and independent review remain mandatory.
- This is a two-model collaboration workflow—not a trained mixture-of-experts model or unrestricted nested agents—and adds one bounded consultation per worker attempt without claiming measured token savings or guaranteed output quality.

---

## Technology

Also available as a [stack diagram](docs/images/codex-flow-stack.svg).

![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Windows](https://img.shields.io/badge/Platform-Windows-0078D4?style=for-the-badge&logo=windows&logoColor=white)
![PowerShell](https://img.shields.io/badge/PowerShell-Terminal-5391FE?style=for-the-badge&logo=powershell&logoColor=white)
![Textual 8.2.8](https://img.shields.io/badge/Textual-8.2.8-4B5563?style=for-the-badge)
![Git](https://img.shields.io/badge/Git-Managed_worktrees-F05032?style=for-the-badge&logo=git&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-Run_state-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Codex CLI](https://img.shields.io/badge/Codex_CLI-0.172.0-111111?style=for-the-badge&logo=openai&logoColor=white)
![Gemini advice via agy](https://img.shields.io/badge/Gemini_advice-via_agy-8E75B2?style=for-the-badge&logo=google&logoColor=white)

---

## Documentation

| Guide | Contents |
| :--- | :--- |
| [Operating guide](docs/guide.md) | Installation, commands, configuration, recovery, and troubleshooting |
| [Development & roadmap](docs/guide.md#development-and-roadmap) | Local dev setup and upcoming work |
| [Latest terminal verification](docs/verification/2026-12-03-terminal-redesign.md) | Verified UI behavior, test results, and environment |
| [Terminal maintenance skill](skills/codex-flow-terminal/SKILL.md) | Guidance for developing and debugging Flow's terminal |

---

## Project Status

- **Available:** Unified interactive terminal, plan approval, project & saved-run pickers, managed execution, checks & bounded repair, candidate review, patch/report export, and Gemini advisory calls via `agy`.
- **Planned:** Worktree and disk-usage views, cleanup, and unified maintenance commands. *(macOS and Linux support is deferred; Flow currently targets Windows.)*

---

## License

Codex Conductor is released under the [MIT License](LICENSE).
