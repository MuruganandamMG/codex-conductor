# Codex Conductor

**A local, Windows-first control plane for substantial Codex CLI work.** Give it a repository and a request; Codex Flow plans the work, waits for your approval, coordinates isolated workers, verifies the result, and keeps durable recovery evidence.

![Codex Conductor coordinates isolated workers and verifies their changes](docs/images/codex-conductor-hero.png)

### The CLI in action

This terminal preview is rendered from the current checkout's actual `python -m codex_flow --help` output.

![Codex Flow CLI help running in PowerShell](docs/images/cli-help-preview.svg)

> The GitHub repository is named `codex-conductor`. The Python package and command remain `codex-flow`.

Codex Flow uses your existing Codex CLI sign-in. It has no API-key fallback and does not create a separate API billing path.

## What it does

- Plans work against a Git repository and requires approval of the **exact current plan** before full execution.
- Schedules bounded work across owned Git worktrees, with model and reasoning choices based on discovered capabilities.
- Runs checks and independent review, records evidence, and preserves checkpoints for recovery.
- Stores durable run state and artifacts outside the source checkout, under the protected `~/.codex-flow/state` directory by default. Configuration remains at `~/.codex-flow/config.toml`; ordinary managed worktrees use `~/.codex-flow/worktrees`.
- Provides explicit pause, cancel, resume, restore, report, and uninstall workflows.
- Keeps human decisions human: manual acceptance and review finding waivers require explicit evidence.

## Requirements

- Windows with a local fixed volume that supports persistent Windows ACLs
- Python 3.12 or newer
- Git
- A supported Codex CLI installation and an active CLI-managed ChatGPT sign-in

When the CLI runs inside a Codex sandbox, its Python executable must also be runnable there. On this host the Windows Store execution alias could run in the user's terminal but failed inside the sandbox. The installed launcher now uses a separately owned, directly runnable Python runtime.

Installed Codex capabilities, account usage, desktop sessions, and external tool availability can affect unattended execution. `doctor` reports discovery; only bounded live probes provide probe evidence, and those can consume account usage.

## Try it from this checkout

In PowerShell, from the repository root:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
python -m codex_flow --help
python -m codex_flow doctor --repo 'D:\My Project'
```

Prepare a UTF-8 request file, then start a run:

```powershell
python -m codex_flow start --repo 'D:\My Project' --request-file 'D:\Requests\change.md'
```

Starting can use account usage to plan. The run waits for approval before full execution. Use the returned run UUID and exact approval hash:

```powershell
python -m codex_flow status RUN_UUID --json
python -m codex_flow approve RUN_UUID --plan-hash EXACT_CURRENT_HASH
python -m codex_flow resume RUN_UUID
python -m codex_flow report RUN_UUID
```

Run IDs must be explicit; the CLI never guesses the latest run. Approval applies only to the current plan. Configuration changes use `revise RUN_UUID --config FILE` and may require approval again.

For offline or controller use, `start --plan-file FILE` accepts validated plan JSON instead of invoking a planner.

## Commands

| Command | Purpose |
| --- | --- |
| `doctor --repo REPO` | Read-only local capability discovery |
| `doctor --repo REPO --live` | Request bounded live capability probes; may consume account usage |
| `config --repo REPO` | Show effective settings and where they came from |
| `start --repo REPO --request-file FILE` | Create a run and prepare its plan |
| `status RUN_UUID --json` | Read the state and current approval details |
| `approve RUN_UUID --plan-hash HASH` | Approve the exact current plan |
| `resume RUN_UUID` | Continue the explicitly named run |
| `pause RUN_UUID` / `cancel RUN_UUID` | Submit durable control requests |
| `revise RUN_UUID --config FILE` | Create a new immutable configuration revision |
| `diff RUN_UUID` | Export the final candidate patch |
| `report RUN_UUID` | Write an evidence-based JSON report |
| `accept RUN_UUID ...` | Record evidence for a manual criterion |
| `waive RUN_UUID ...` | Record a reason for a specific reviewed finding |
| `restore RUN_UUID --task TASK --checkpoint COMMIT` | Restore an owned, quiescent worker checkpoint |

See `python -m codex_flow COMMAND --help` for each command's required arguments. A successful `pause` or `cancel` command means the request was accepted; cancellation is complete only after status confirms `cancelled` and owned process termination is verified.

## Install the CLI and skill

The source installer is dry-run by default. Review its proposed targets before adding `--apply`:

```powershell
python -m codex_flow.installer `
  --source 'D:\CLI-Main' `
  --environment "$HOME\.codex-flow\installation\venv" `
  --skill-dir "$HOME\.codex\skills\codex-orchestrate" `
  --launcher "$HOME\.local\bin\codex-flow.cmd" `
  --runtime-root "$HOME\.codex-flow\state"
```

The installer and CLI use `~/.codex-flow/state` by default for the schema lease and private run data. `--runtime-root` or `CODEX_FLOW_RUNTIME_ROOT` selects an exact custom private state root; use the same root for installation and CLI operations. New runs place worktrees in a `worktrees` sibling of the selected state root. Existing installations with a different schema root must retain that root for an upgrade and explicitly select it when running the CLI. The config parent is ordinary user configuration, not the private state root.

Installation does not edit PATH, Codex authentication, Codex configuration, MCP settings, permissions, or third-party skills. Add the chosen launcher directory to the current process PATH when testing command resolution. The tracked `$codex-orchestrate` skill is at [`skills/codex-orchestrate/SKILL.md`](skills/codex-orchestrate/SKILL.md).

Upgrades validate hashes for owned files and preserve backups. Modified installed files cause refusal. Uninstall is also a dry run until `--apply` is provided; it removes only identity- and hash-verified targets. Run data and upgrade backups remain for recovery.

To pin a directly runnable Python executable, add `--runtime-python 'C:\Path\To\Python\python.exe'` to the installer command. The launcher uses isolated imports from its owned package environment. The manifest records the executable path and SHA-256; upgrades retain the selection, and upgrades/uninstall refuse a changed executable. Uninstall retains that external runtime. This host uses `C:\Users\Muruganandam\.codex-flow\python-runtime\python.exe`, copied from the existing signed Python installation with its license and a file hash manifest; PATH and registry settings were preserved.

## Safety and evidence

- Workers operate in owned worktrees with bounded writable roots and tool policy. A worker marker adds an administrative guard; it is not the isolation boundary.
- Ignored repository inputs are excluded from workspaces and recorded for explicit provisioning.
- Runtime storage uses protected private permissions and an exclusive schema lease.
- Reports include checks, candidate identity, findings, waivers, manual acceptances, usage, and configured limits. Completion prose alone does not prove a criterion passed.
- Request bodies, environment values, and log bodies are not copied into reports. Credential-like summaries are redacted; truncation and disk errors remain visible.

Supported CLI versions, model settings, plugin transport, OAuth, desktop sessions, and external tools can limit unattended operation. Desktop-bound integrations may need their app or session available. Capabilities are not guaranteed compatible without evidence.

## Development status

The installed CLI, actual skill-file read and sandboxed launcher invocation have been observed. The approved two-worker live workflow passed independent task reviews, combined checks, integration and final review while preserving the source checkout. The remaining live repair acceptance is tracked in the [Windows verification report](docs/verification/2026-11-30-windows-acceptance.md). Source or installer tests alone do not establish production acceptance.
