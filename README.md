# Codex Conductor

**A local, Windows-first control plane for substantial Codex CLI work.** Give it a repository and a request; Codex Flow plans the work, waits for your approval, coordinates workers in owned Git worktrees, verifies the result, and keeps recovery evidence.

![Codex Conductor coordinates isolated workers and verifies their changes](docs/images/codex-conductor-hero.png)

### The CLI in action

CLI help preview. Run `codex-flow --help` for the current command list.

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

When the CLI runs inside a Codex sandbox, its Python executable must also be runnable there. A Windows Store execution alias may work in an ordinary terminal yet fail inside the sandbox. If so, install with `--runtime-python` pointing to a directly runnable Python executable (see below).

Installed Codex capabilities, account usage, desktop sessions, and external tool availability can affect unattended execution. `doctor` reports discovery; only bounded live probes provide probe evidence, and those can consume account usage.

## Quick start

Run `codex-flow` in an interactive PowerShell terminal to open the `flow>` prompt. Use `/chat` to open read-only native Codex chat, or type a question to start chat with that text. The initial question is passed as a process argument when typed at `flow>`. For sensitive questions, open `/chat` first and type directly into Codex. Exit Codex to return to Flow.

Use `/project "D:\My Project"` to switch folders, `/run Add regression tests` to plan a managed project change, and `/help` to see the commands. `/chat` opens native Codex before you type; `/chat --resume SESSION_ID` resumes a specific saved session. `/exit` closes Flow. Other CLI commands, such as `/doctor` and `/status RUN_UUID --json`, are available at the prompt too. Native chat requires the supported Windows Codex executable and a local configuration that passes the read-only checks. When input or output is redirected, bare `codex-flow` prints help.

`run` initializes Git automatically when the selected folder is not yet a repository. Existing files are preserved; no separate `git init` command is needed.

After global installation, run one command from any PowerShell terminal:

```powershell
codex-flow run "Fix the login bug and add regression tests" --repo 'D:\My Project'
```

From inside your Git project, omit `--repo`:

```powershell
codex-flow run "Build the feature described here"
```

The command creates the plan, shows its exact approval hash, and asks `Approve this exact plan and run? [y/N]`. Enter `y` to execute checks, independent review and integration in the same command. On completion it prints the report and patch paths. No request file or separate approve/resume command is needed. The original checkout stays unchanged; inspect the generated patch before applying it.

A noninteractive terminal does not approve automatically: the run remains saved awaiting approval and exits with code 2. If execution needs attention, use the printed run ID to resume later.

### Manual lifecycle (optional)

For scripts or separate planning/execution, prepare a nonempty UTF-8 request file and use:

```powershell
codex-flow doctor --repo 'D:\My Project'
codex-flow start --repo 'D:\My Project' --request-file 'D:\Requests\change.md'
```

`start` returns JSON containing `run_id`, `state`, `approval_hash`, and the proposed `plan`. Planning may consume account usage. Review the plan and save the returned values; an awaiting-approval result exits with code 2. Then approve that exact plan and continue:

```powershell
codex-flow status RUN_UUID --json
codex-flow approve RUN_UUID --plan-hash EXACT_CURRENT_APPROVAL_HASH
codex-flow resume RUN_UUID
codex-flow status RUN_UUID --json
codex-flow report RUN_UUID
```

Use the `approval_hash` from the current `start` or `status` output as `EXACT_CURRENT_APPROVAL_HASH`. `report` prints the path of its JSON evidence file; add `--destination 'D:\Reports\run.json'` to choose a path. Inspect `state` and the report before treating a run as complete. A run needing attention may require a decision or a later `resume`.

Run IDs must be explicit; the CLI never guesses the latest run. Approval applies only to the current plan. Configuration changes use `revise RUN_UUID --config FILE` and may require approval again. To run from this checkout without installing, set `$env:PYTHONPATH = Join-Path (Get-Location) 'src'` from the repository root and replace `codex-flow` above with `python -m codex_flow`.

For offline or controller use, `start --plan-file FILE` accepts validated plan JSON instead of invoking a planner.

## How a managed run works

1. **Inspect and snapshot.** Flow checks the local Codex CLI and project instructions, captures the Git baseline and applicable checks, and records a run outside the source checkout. If needed, `run` initializes Git in the chosen project folder without replacing its files.
2. **Plan and approve.** The planner produces a validated dependency graph, requirements, completion criteria, checks, write scopes, and risk labels. The approval hash binds the plan to the source baseline, execution policy, checks, routing pools, instructions, skills, and configuration revision. Any material change makes the old approval stale.
3. **Execute bounded work.** The scheduler runs eligible tasks in owned Git worktrees, observes configured resource/model limits, routes roles across discovered model and reasoning pairs, and uses bounded repair attempts. Work does not modify the original checkout.
4. **Verify and review.** Declared checks run with time limits. Task and final candidate reviews use fingerprints so findings and evidence apply to the exact candidate they reviewed. Stale evidence must be re-established; manual criteria and finding waivers require human evidence.
5. **Integrate and report.** Flow integrates accepted task commits, performs final verification, and records the candidate patch and evidence report. Inspect those artifacts before applying changes to the original checkout.

Pause and cancel are durable requests; a request being accepted does not mean a worker has stopped. Flow verifies owned process termination before marking cancellation complete. If a worker or integration is interrupted, status and reports retain the run state and recovery evidence.

## Configuration

Settings layer from built-in defaults, `~/.codex-flow/config.toml`, an optional project `.codex-flow.toml` (or `--project-config FILE`), then supported CLI overrides. `codex-flow config --repo PATH` shows effective values and their origins. Project settings cannot widen the inherited execution policy. Model candidates are exact model/effort pairs and remain unverified until capability evidence is collected.

Example user configuration:

```toml
[budget]
max_model_calls = 80
max_repairs_per_run = 8
max_model_processes = 2

[roles.planning]
normal = [{ model = "YOUR_MODEL", effort = "YOUR_EFFORT" }]
strong = []
```

The remaining budget fields, execution policy fields, and roles (`exploration`, `planning`, `implementation`, `repair`, `review`) are validated against the installed version. Use `doctor` to discover local support; `doctor --live` requests bounded probes and may consume account usage. Configuration does not grant unsupported tools or authorize external integrations.

## Commands

| Command | Purpose |
| --- | --- |
| `shell [--repo REPO]` | Open the interactive `flow>` prompt |
| `chat [--repo REPO] [--resume SESSION_ID]` | Open verified native Codex chat in read-only mode |
| `run "REQUEST" [--repo REPO]` | Plan, confirm, execute and export results in one command |
| `--version` | Print the installed CLI version |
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

The interactive `flow>` prompt accepts bare text as a native Codex chat question, `/chat` to enter the native chat before typing, `/run REQUEST` to plan and execute a change, `/project PATH` to switch the active folder, `/help [COMMAND]` for contextual help, and `/exit` to quit. Slash commands can also invoke the normal CLI commands. Native chat is a separate, read-only Codex mode; it does not create a managed run or change its approval rules.

See `codex-flow COMMAND --help` for each command's required arguments. A successful `pause` or `cancel` command means the request was accepted; cancellation is complete only after status confirms `cancelled` and owned process termination is verified.

## Install the CLI and skill

The source installer is dry-run by default. Review its proposed targets before adding `--apply`:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
python -m codex_flow.installer `
  --source (Get-Location).Path `
  --environment "$HOME\.codex-flow\installation\venv" `
  --skill-dir "$HOME\.codex\skills\codex-orchestrate" `
  --launcher "$HOME\.local\bin\codex-flow.cmd" `
  --runtime-root "$HOME\.codex-flow\state"
```

Run this from the checkout root. The command prints a dry-run proposal; repeat it with `--apply` only after reviewing its targets. Open a new PowerShell session or add the selected launcher directory to PATH, then check `codex-flow --help`. The installer does not add that directory to PATH.

The installer and CLI use `~/.codex-flow/state` by default for the schema lease and private run data. `--runtime-root` or `CODEX_FLOW_RUNTIME_ROOT` selects an exact custom private state root; use the same root for installation and CLI operations. New runs place worktrees in a `worktrees` sibling of the selected state root. Existing installations with a different schema root must retain that root for an upgrade and explicitly select it when running the CLI. The config parent is ordinary user configuration, not the private state root.

Installation does not edit PATH, Codex authentication, Codex configuration, MCP settings, permissions, or third-party skills. Add the chosen launcher directory to the current process PATH when testing command resolution. The tracked `$codex-orchestrate` skill is at [`skills/codex-orchestrate/SKILL.md`](skills/codex-orchestrate/SKILL.md).

Upgrades validate hashes for owned files and preserve backups. Modified installed files cause refusal. Uninstall is also a dry run until `--apply` is provided; it removes only identity- and hash-verified targets. Run data and upgrade backups remain for recovery.

To pin a directly runnable Python executable, add `--runtime-python 'C:\Path\To\Python\python.exe'` to the installer command. Choose an executable accessible in the Codex sandbox; test the installed launcher there if workers need to invoke it. The launcher uses isolated imports from its owned package environment. The manifest records the executable path and SHA-256; upgrades retain the selection, and upgrades/uninstall refuse a changed executable. Uninstall retains that external runtime. For the verified Windows host, a user-owned copy of the existing signed Python installation, with its license and file hash manifest, supplied this executable; PATH and registry settings were preserved.

## Safety and evidence

- Workers operate in owned worktrees with bounded writable roots and tool policy. A worker marker adds an administrative guard; it is not the isolation boundary.
- Ignored repository inputs are excluded from workspaces and recorded for explicit provisioning.
- Runtime storage uses protected private permissions and an exclusive schema lease.
- Reports include checks, candidate identity, findings, waivers, manual acceptances, usage, and configured limits. Completion prose alone does not prove a criterion passed.
- Request bodies, environment values, and log bodies are not copied into reports. Credential-like summaries are redacted; truncation and disk errors remain visible.
- Run records use a versioned SQLite store with append-only lifecycle events; artifacts, worker process identities, workspace ownership, and resource leases support restart and crash recovery.
- Project snapshots exclude ignored inputs. Those inputs are recorded for explicit provisioning and do not silently enter worker worktrees.
- The installer previews changes by default, copies a hash-checked package and skill into an isolated environment, and retains verified backups for upgrades. Uninstall also previews first and removes only identity- and hash-verified targets.

The tracked skill provides a discoverable `$codex-orchestrate` entry point while delegating scheduling, process ownership, retries, and recovery to the CLI. Native chat is explicitly read-only; managed code changes happen through approved runs.

Supported CLI versions, model settings, plugin transport, OAuth, desktop sessions, and external tools can limit unattended operation. Desktop-bound integrations may need their app or session available. Capabilities are not guaranteed compatible without evidence.

## Development status

On the verified Windows host, the installed CLI and skill were invoked inside an actual Codex sandbox. An approved two-worker run passed task reviews, combined checks, integration and final review while preserving the source checkout. A separate live repair demonstration passed both native checks and a fresh independent final review with no findings. See the [Windows verification report](docs/verification/2026-11-30-windows-acceptance.md) for the exercised cases and limits. Unsupported tool or desktop capabilities can still block a task; these observations do not establish compatibility with every installation or integration.
