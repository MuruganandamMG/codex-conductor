# Codex Conductor

<p align="center">
  <strong>A human-approved change pipeline for Codex CLI.</strong><br />
  Plan repository work, approve the exact plan, and review a verified patch while execution stays in managed Git worktrees.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&amp;logo=python&amp;logoColor=white" alt="Python 3.12 or newer" />
  <img src="https://img.shields.io/badge/Platform-Windows-0078D6?style=for-the-badge&amp;logo=windows&amp;logoColor=white" alt="Windows-first" />
  <img src="https://img.shields.io/badge/Terminal-PowerShell-5391FE?style=for-the-badge&amp;logo=powershell&amp;logoColor=white" alt="PowerShell terminal" />
  <img src="https://img.shields.io/badge/UI-Textual%208.2.8-6E56CF?style=for-the-badge" alt="Textual 8.2.8 terminal interface" />
  <img src="https://img.shields.io/badge/Isolation-Git%20worktrees-F05032?style=for-the-badge&amp;logo=git&amp;logoColor=white" alt="Managed Git worktrees" />
  <img src="https://img.shields.io/badge/Codex%20CLI-0.172.0%20verified-10A37F?style=for-the-badge&amp;logo=openai&amp;logoColor=white" alt="Codex CLI 0.172.0 verified" />
</p>

<p align="center">
  <img src="docs/images/codex-conductor-hero.png" alt="Codex Conductor plans repository changes, coordinates isolated workers, and verifies the candidate" width="960" />
</p>

<p align="center"><em>Codex Conductor is the project name; <code>codex-flow</code> is the Python package and terminal command.</em></p>

<details>
<summary>Jump to a section</summary>

- [Start here](#start-here)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Run a change from request to patch](#run-a-change-from-request-to-patch)
- [Plan and approve in separate commands](#plan-and-approve-in-separate-commands)
- [Inspect, pause, or recover a run](#inspect-pause-or-recover-a-run)
- [Command reference](#command-reference)
- [Configuration and files](#configuration-and-files)
- [Installing Flow](#installing-flow)
- [Upgrading Flow](#upgrading-flow)
- [Troubleshooting](#troubleshooting)
- [Isolation and evidence](#isolation-and-evidence)
- [Verification](#verification)
- [Development and roadmap](#development-and-roadmap)
</details>

## The live terminal

<p align="center">
  <img src="docs/images/codex-conductor-terminal.svg" alt="Codex Flow's Textual terminal with planning, worker, check, and review cards" width="100%" />
</p>

<p align="center"><em>Screenshot of the current Textual interface with illustrative sample run data.</em></p>

## How it works

Questions follow a read-only path. Change requests go through exact-plan approval, isolated execution, checks, and review. The candidate stays in Flow's managed worktree until you choose to apply its patch to your source checkout.

```mermaid
flowchart TD
    A[Ask a question or describe a change] --> B{What kind of request?}
    B -->|Question| C[Read-only Codex turn]
    C --> D[Answer in the live terminal]
    B -->|Change| E[Prepare a scoped plan]
    E --> F{Approve the exact plan hash?}
    F -->|Revise or stop| G[Change settings or end the run]
    F -->|Approve| H[Run workers in managed Git worktrees]
    H --> I[Checks and bounded repair]
    I --> J[Independent review and evidence]
    J --> K[Export candidate patch and JSON report]
    K --> L[Review, then choose whether to apply]
```

The package is **Codex Conductor** and the command is `codex-flow`.

## Start here

Open PowerShell in your project and run:

```powershell
codex-flow
```

```text
CODEX FLOW · D:\My Project
Planning → Workers → Debugging / Repair → Review → Integration
[Live stage cards and inline answers]
[Ask anything, or describe the change to make…]
```

| What you want to do | In the live terminal |
| --- | --- |
| Ask how the project works | Type your question; the answer appears inline |
| Ask a quick question | Type a plain message such as `How is login tested?` |
| Create or change files through Flow | Type `Add regression tests for login`; planning starts automatically |
| Switch projects | `/project "D:\My Project"` |
| Check a saved run | `/attach RUN_UUID`; state refreshes automatically |
| See available commands | `/help` |
| Close Flow | `/exit` |

The input bar stays available during planning, workers, checks, repair, and review. Questions use verified read-only, noninteractive Codex execution. Change requests enter the managed pipeline; writable workers wait for `/approve EXACT_PLAN_HASH` after you inspect `/plan`. `/run TEXT` remains an optional shortcut. Flow never hands the terminal to native Codex.

Questions travel through stdin, with bounded in-memory conversation context and no Flow chat transcript on disk. Native Codex session continuation is not supported by this UI; `/attach` accepts a Flow run UUID. Existing CLI-managed ChatGPT authentication and capability checks remain in effect.

In the input bar, **↑ / ↓** recalls previous questions and commands. Moving down past the newest entry restores your unfinished draft. History stays in memory for the current terminal session and is never saved to disk.

Use **F6 / Shift+F6** to select a card, **F2** to switch structured status/raw output, **F3** to zoom, **F4** to focus the input, and **Esc** to return to the overview. The zoomed inspector scrolls with Page Up/Down. Retained raw logs are paged from disk; **Ctrl+Page Up/Down** loads older/newer pages. Worker panes accept no raw typing. **Ctrl+P** requests a run-wide pause; **Ctrl+X** requests cancellation. A request is shown separately from confirmed controller state. Pause may wait for a safe boundary.

Attention opens automatically for plan approval, blocked repair/checks, manual criteria, and final candidate review. Record evidence directly with `/accept CRITERION_ID CANDIDATE_HASH evidence text` or `/waive FINDING_ID CANDIDATE_HASH reason text`. The CLI evidence-file flags also work, with the active run UUID supplied automatically. Relative evidence/config paths resolve against the selected project. `/revise --config "PATH"` prepares renewed approval when limits or policy must change. `/diff` and `/report` open the exported candidate artifacts inside the terminal.

Bare `codex-flow` opens the shell when both input and output are interactive terminals. With redirected input or output it prints help and exits successfully. All ordinary subcommands also run directly from PowerShell. Use `codex-flow shell --repo 'D:\My Project'` to open the shell for an explicit folder.

## Requirements

- Windows and a local fixed volume with persistent Windows ACL support.
- Python 3.12 or newer and Git. The interactive terminal uses pinned Textual dependencies; ordinary subcommands load without importing the UI. Windows Terminal is recommended; classic Windows console hosts require separate acceptance checks.
- A supported Codex CLI installation and an active CLI-managed ChatGPT sign-in. This checkout verifies Codex CLI **0.172.0**. Check compatibility before applying a native Codex update shown in the chat interface. [Version check in source](src/codex_flow/capabilities.py)
- A directly runnable Python executable if the installed launcher must work inside a Codex sandbox. See [Installing Flow](#installing-flow).

Flow uses the existing CLI-managed ChatGPT login. There is no API-key fallback or separate API billing route. Planning, execution, and live capability probes can use account capacity. Availability depends on the installed Codex build, the account, and the tools the task needs.

## Run a change from request to patch

1. In the live input bar, enter `Add regression tests for login`. From PowerShell, the existing standalone command accepts the request as one quoted argument:

   ```powershell
   codex-flow run 'Add regression tests for login' --repo 'D:\My Project'
   ```

2. Review `/plan`, including tasks, checks, scopes, and the exact hash. In the live UI enter `/approve EXACT_PLAN_HASH`. The standalone `codex-flow run` command retains its existing `y/N` approval prompt and exit codes. Declining leaves the run in `awaiting_approval`.
3. After approval, Flow schedules managed workers, runs checks, repairs within budget, reviews changes, and integrates the candidate. The live UI opens final review attention; inspect `/diff` and `/report`. The standalone `run` command prints the patch and report paths. Review both before bringing the patch into your source checkout.

`run` uses the current directory when `--repo` is omitted. It initializes Git if the project has no repository. Flow keeps candidate changes in its managed worktrees. When `run` has no interactive input, it saves the plan and exits with code `2` instead of waiting for approval.

### Plan and approve in separate commands

Use this sequence for scripts, handoffs, or an approval decision in a later terminal session. Create a nonempty UTF-8 request file first. Replace `RUN_UUID` and `APPROVAL_HASH` with the values returned by Flow.

```powershell
codex-flow doctor --repo 'D:\My Project'
codex-flow start --repo 'D:\My Project' --request-file 'D:\Requests\change.md'
codex-flow status RUN_UUID --json
codex-flow approve RUN_UUID --plan-hash APPROVAL_HASH
codex-flow resume RUN_UUID
codex-flow status RUN_UUID --json
codex-flow diff RUN_UUID
codex-flow report RUN_UUID
```

`start` returns JSON with the run ID, state, current plan, and approval hash. To supply an existing plan, pass a validated JSON file with `--plan-file FILE` alongside `--request-file FILE`. Approval binds to the current plan hash. If it changes after a configuration revision, fetch the current status and review that plan before approving again. Flow requires explicit run UUIDs.

### Inspect, pause, or recover a run

| Situation | What to do |
| --- | --- |
| You want to interrupt execution | Use `pause RUN_UUID` or `cancel RUN_UUID`. The command records a request. Recheck `status` to confirm it took effect. Cancellation is complete when status confirms `cancelled`. |
| The run needs attention | Read the state and reason from `status`, inspect `report`, and resolve the reported issue before using `resume RUN_UUID`. |
| You need to change the run configuration | Use `revise RUN_UUID --config FILE` to create an immutable revision. Check for a new approval requirement. |
| A criterion needs a human decision | Use `accept` with the criterion and an evidence file, or `waive` with the finding, candidate, and reason file. |
| A worker checkout needs recovery | Use `restore` with an explicit task and checkpoint commit. The owned worker must be quiescent. Resolve any outstanding owned workers first. |
| You want the output | `diff` exports a candidate patch and `report` writes a JSON evidence file. Both accept `--destination FILE`. The commands print the saved path. |

The report records checks, candidate identity, findings, manual evidence, waivers, usage, and configured limits. Use these fields to verify the result. After reviewing the patch, you can check whether it applies to your current source checkout with `git apply --check PATH_TO_PATCH`. Applying the patch and committing to the source repository are separate decisions.

## Command reference

Run `codex-flow COMMAND --help` for all standalone flags. In the live terminal, `/help` lists supported controls; they target the attached run without repeatedly typing its UUID. All existing standalone subcommands remain available to scripts.

| Command | Purpose |
| --- | --- |
| `--help` / `--version` | Show help or the Flow package version |
| `shell [--repo REPO]` | Open the interactive prompt |
| `chat [--repo REPO]` | Open the same unified live terminal |
| `run "REQUEST" [--repo REPO]` | Plan, request approval, execute, and export |
| `doctor [--repo REPO] [--live]` | Discover capabilities. `--live` runs bounded probes that can use account capacity |
| `config [--repo REPO] [--project-config FILE]` | Show effective settings and their origins |
| `start --request-file FILE [--repo REPO] [--plan-file FILE]` | Create a run and prepare its plan |
| `status RUN_UUID --json` | Read a run's state, plan, and approval details |
| `approve RUN_UUID --plan-hash HASH` | Approve the current plan by its exact hash |
| `resume RUN_UUID` | Continue the specified run |
| `pause RUN_UUID` / `cancel RUN_UUID` | Submit a durable control request |
| `revise RUN_UUID --config FILE` | Create a new configuration revision |
| `diff RUN_UUID [--destination FILE]` | Export the candidate patch |
| `report RUN_UUID [--destination FILE]` | Write the JSON evidence report |
| `accept RUN_UUID --criterion ID --evidence-file FILE [--candidate ID]` | Record evidence for a manual criterion |
| `waive RUN_UUID --finding ID --candidate ID --reason-file FILE` | Record a specific review finding waiver |
| `restore RUN_UUID --task ID --checkpoint COMMIT` | Restore an owned worker checkpoint |

For automation, read JSON `state` alongside the PowerShell exit code `$LASTEXITCODE`. For managed run commands, `2` means approval is required, `3` means the run needs attention or is paused, pending cancellation, or newly created, `4` signals failure, and `5` means confirmed cancellation. `64` signals an invalid invocation. Status, report, and control commands can succeed while the run is still in progress.

## Configuration and files

Flow layers built-in settings, global configuration, project configuration, and explicit CLI settings. Use `codex-flow config --repo 'D:\My Project'` to inspect the effective values and their origins. The global file and project file have `[budget]`, `[policy]`, and `[roles]` sections. Project settings may tighten tool policy. An explicit `--project-config FILE` on `config`, `run`, or `start` selects a project file relative to the repository or by absolute path.

| Path | Contents |
| --- | --- |
| `~/.codex-flow/config.toml` | Optional user-wide Flow configuration |
| `REPO/.codex-flow.toml` | Optional checked-in project configuration |
| `~/.codex-flow/state` | Protected run database, approval and ownership records, and run artifacts |
| `~/.codex-flow/worktrees` | Managed integration and worker checkouts under the default layout |

To use a custom state directory, place `--runtime-root PATH` before the command name, or set `CODEX_FLOW_RUNTIME_ROOT`. The flag selects the exact private state directory. New worktrees use a `worktrees` sibling of that directory. Use the same root for all commands that address the run, and retain the original state root when upgrading an installation.

A minimal project configuration can set run and concurrency limits:

```toml
[budget]
max_model_calls = 20
max_model_processes = 2
```

The supported routing roles are `exploration`, `planning`, `implementation`, `repair`, and `review`. Each has optional `normal` and `strong` pools of exact model and reasoning-effort pairs. When the local Codex configuration supplies a model and effort, Flow uses that pair as its initial normal pool. Use `doctor` to check the installed CLI and its capabilities before choosing overrides.

## Installing Flow

From the repository root in PowerShell, expose the source package and prepare a dry run. These paths are examples for a fresh installation. For an existing installation, use the recorded paths in [Upgrading Flow](#upgrading-flow).

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
$installArgs = @(
    '--source', (Get-Location).Path,
    '--environment', "$HOME\.codex-flow\installation\venv",
    '--skill-dir', "$HOME\.codex\skills\codex-orchestrate",
    '--launcher', "$HOME\.local\bin\codex-flow.cmd",
    '--runtime-root', "$HOME\.codex-flow\state"
)
python -m codex_flow.installer @installArgs
```

After reviewing the targets, apply the installation and check which launcher PowerShell finds:

```powershell
python -m codex_flow.installer @installArgs --apply
$env:Path = "$HOME\.local\bin;$env:Path"
Get-Command codex-flow | Select-Object Source
codex-flow --version
codex-flow --help
```

The PATH change above applies to the current PowerShell session. To use the launcher in new terminals, add its directory to your user PATH. The installer preserves Codex authentication, native configuration, MCP settings, and third-party skills. It also installs the tracked `$codex-orchestrate` skill as an entry point for managing Flow runs from Codex. [Skill instructions](skills/codex-orchestrate/SKILL.md)

Installation stages the Textual dependencies listed in `requirements-ui.lock`, checks wheel SHA-256 hashes, validates imports, and includes them in the owned-file manifest. Installation may download these pinned wheels; application startup does not access a package index. For an offline installation, add `--wheelhouse 'D:\Flow Wheels'` with all locked wheels. The pip-free environment and external-runtime launcher both load dependencies from the owned site-packages directory.

If Python runs in PowerShell but fails from a Codex sandbox, add `--runtime-python 'C:\Path\To\Python\python.exe'` to the installer arguments. Use a directly runnable interpreter accessible from the sandbox. The installer records its path and SHA-256, and later upgrades retain that selection. A changed interpreter requires resolving the manifest mismatch before an upgrade or uninstall.

### Run from source without installing

From the repository root, set `PYTHONPATH` and use the module entry point:

```powershell
python -m pip install -r requirements-ui.lock --require-hashes
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
python -m codex_flow
python -m codex_flow doctor --repo 'D:\My Project'
```

This is also a way to try checkout changes before updating the launcher PowerShell finds on PATH.

## Upgrading Flow

**Codex Flow and Codex CLI have separate versions.** The Flow installer upgrades the Flow package, dependencies, launcher, and skill. A newer Codex binary can be refused by this Flow checkout until compatibility is verified.

From the new Flow source checkout, repeat the source installer using the installation's original environment, skill, launcher, and state-root paths. For a custom installation, the manifest in the environment directory identifies those paths. Set `$environment` to your actual environment if you chose a different folder during installation.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
$environment = "$HOME\.codex-flow\installation\venv"
$owned = Get-Content -Raw -LiteralPath (Join-Path $environment '.codex-flow-install.json') | ConvertFrom-Json
$upgradeArgs = @(
    '--source', (Get-Location).Path,
    '--environment', $owned.environment,
    '--skill-dir', $owned.skill,
    '--launcher', $owned.launcher,
    '--runtime-root', $owned.schema_root
)
python -m codex_flow.installer @upgradeArgs
```

After checking the preview, run `python -m codex_flow.installer @upgradeArgs --apply`. The installer validates the owned files and saves the previous environment, skill, and launcher in the backup directory printed in its result. Then run `Get-Command codex-flow` and `codex-flow --help` to confirm that PowerShell is using the upgraded launcher.

### Uninstalling Flow

From the source checkout with `PYTHONPATH` set as above, preview removal using the installed environment:

```powershell
python -m codex_flow.installer --environment $environment --uninstall
```

After checking the preview, repeat with `--apply`. The installer removes the manifest-verified Flow environment, skill, and launcher. Run data, upgrade backups, and any pinned external Python interpreter are retained.

## Troubleshooting

| What you see | What to check |
| --- | --- |
| `codex-flow` prints help and has no `shell` or `chat` commands | Run `Get-Command codex-flow -All` to locate older launchers. Use the source module or upgrade the owned install PowerShell resolves. |
| `codex-flow` prints help even though `shell` and `chat` are listed | Start it in an interactive PowerShell terminal with input and output attached. |
| You see `›` instead of Flow stage cards | Check `Get-Command codex-flow -All`; an older launcher may still use native handoff. |
| Chat refuses to open | Run `codex-flow doctor --repo 'D:\My Project'`. Check the installed Codex version and the reported configuration or discovery issue. |
| Flow can't find a known run | Check the full run UUID and the original state root. Check both the global `--runtime-root` option and `CODEX_FLOW_RUNTIME_ROOT`. |
| An upgrade or uninstall refuses the targets | Check the owned manifest, selected state root, and whether a Flow operation holds the schema lease. Preserve the installer error message and any backup path. |
| A worker is blocked on a tool or external app | Inspect the report and capability evidence. Native desktop-dependent tools can require an available desktop session. `doctor --live` can collect bounded probe evidence when account use is acceptable. |

## Isolation and evidence

- Flow captures a repository baseline, creates managed worktrees, and bounds worker tools and write access. Ignored inputs are excluded and recorded for explicit provisioning.
- Private state uses Windows permissions and a schema lease. The worker environment marker guards administrative commands, while isolation is enforced separately.
- Status and reports redact credential-like summary values. Reports retain checks and evidence references without including full request bodies, environment values, or log contents.
- The Windows acceptance record covers an approved two-worker run, integration and independent review, a bounded repair demonstration, and observed recovery behavior. [Windows acceptance evidence](docs/verification/2026-11-30-windows-acceptance.md)

## Verification

The latest Windows record covers the Textual terminal, managed lifecycle, installation, and regression suite: [unified terminal verification — 2026-12-02](docs/verification/2026-12-02-unified-live-terminal.md). It distinguishes live read-only account checks from deterministic worker/repair fixtures, and lists the host and installer limits that still apply.

## Development and roadmap

Run the test suite from the checkout in PowerShell:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
python -m unittest discover -s tests
```

The unified live terminal and approved run lifecycle are implemented. Run inventory, worktree and disk-usage inspection, cleanup, and unified maintenance commands remain planned. The source installer is the current entry point for installation, upgrades, and uninstall.
