# Codex Flow operating guide

[Back to the project overview](../README.md)

Installation, command reference, configuration, recovery, and development details.

## Requirements

- Windows and a local fixed volume with persistent Windows ACL support.
- Python 3.12 or newer and Git. The interactive terminal uses pinned Textual dependencies; ordinary subcommands load without importing the UI. Windows Terminal is recommended; classic Windows console hosts require separate acceptance checks.
- A supported Codex CLI installation and an active CLI-managed ChatGPT sign-in. This checkout verifies Codex CLI **0.172.0**. Check compatibility before updating the installed Codex binary. [Version check in source](../src/codex_flow/capabilities.py)
- A directly runnable Python executable if the installed launcher must work inside a Codex sandbox. See [Installing Flow](#installing-flow).

Flow uses the existing CLI-managed ChatGPT login. There is no API-key fallback or separate API billing route. Planning, execution, and live capability probes can use account capacity. Availability depends on the installed Codex build, the account, and the tools the task needs.

## Run a change from request to patch

1. In the live input bar, enter `Add regression tests for login`. From PowerShell, the existing standalone command accepts the request as one quoted argument:

   ```powershell
   codex-flow run 'Add regression tests for login' --repo 'D:\My Project'
   ```

2. In the live UI, choose **Review plan**, inspect tasks, checks, and file scopes, then choose **Approve plan**. Flow supplies the exact displayed hash automatically. The standalone `codex-flow run` command retains its existing `y/N` approval prompt and exit codes. Declining leaves the run in `awaiting_approval`.
3. After approval, Flow schedules managed workers, runs checks, repairs within budget, reviews changes, and integrates the candidate. Stage cards remain visible. When the candidate is ready, choose **Patch** and **Report**. The standalone `run` command prints the patch and report paths. Review both before bringing the patch into your source checkout.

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
| `run "REQUEST" [--repo REPO] [--project-config FILE]` | Plan, request approval, execute, and export |
| `doctor [--repo REPO] [--live] [--text]` | Discover capabilities and isolated controls. `--live` runs bounded probes that can use account capacity; `--text` prints a readable summary |
| `config [--repo REPO] [--project-config FILE]` | Show effective settings and their origins |
| `start --request-file FILE [--repo REPO] [--project-config FILE] [--plan-file FILE]` | Create a run and prepare its plan |
| `status RUN_UUID [--json]` | Read a run's state, plan, and approval details (`--json` for machine-readable output) |
| `approve RUN_UUID --plan-hash HASH` | Approve the current plan by its exact hash |
| `resume RUN_UUID` | Continue the specified run |
| `pause RUN_UUID` / `cancel RUN_UUID` | Submit a durable control request |
| `revise RUN_UUID --config FILE` | Create a new configuration revision |
| `diff RUN_UUID [--destination FILE]` | Export the candidate patch |
| `report RUN_UUID [--destination FILE] [--text]` | Write the JSON evidence report (`--text` also prints a readable summary) |
| `accept RUN_UUID --criterion ID --evidence-file FILE [--candidate ID]` | Record evidence for a manual criterion |
| `waive RUN_UUID --finding ID --candidate ID --reason-file FILE` | Record a specific review finding waiver |
| `restore RUN_UUID --task ID --checkpoint COMMIT` | Restore an owned worker checkpoint |

For automation, read JSON `state` alongside the PowerShell exit code `$LASTEXITCODE`. For managed run commands, `2` means approval is required, `3` means the run needs attention or is paused, pending cancellation, or newly created, `4` signals failure, and `5` means confirmed cancellation. `64` signals an invalid invocation. Status, report, and control commands can succeed while the run is still in progress.

Choose **Record manual decision** from **Run actions** to enter evidence or a waiver reason. Flow supplies the selected run, criterion or finding, and displayed candidate. Standalone `accept` checks the current candidate when `--candidate` is omitted. The `/accept` command requires an explicit candidate hash, including its evidence-file form.

## Configuration and files

In the terminal, choose **Models**, enter `/model`, or press **F8**. Select a stage, choose a model or enter its exact ID, and choose the reasoning effort. For orchestration roles, pick **Normal** or **Strong** to edit that risk tier. Drafts stay when you switch stages or tiers; an asterisk marks edited stages and a counter shows pending changes. **Apply for session** applies every edited entry to new work in this project temporarily. **Save as default** saves the displayed model and Gemini settings in `~/.codex-flow/config.toml` for future sessions and projects, and applies them to this session. **Cancel** discards the drafts. Invalid entries are shown before anything is saved; a failed write leaves session settings unchanged. Existing project configuration takes precedence over saved user defaults when reopening Flow. Approved runs keep their existing settings.

The built-in defaults use medium effort: Sol 6 for inline Q&A, Terra 6.1 for exploration (Luna 6 fallback), Astra 6.2 for planning, Sol 6.2 for execution, Luna 6 for repair, and Luna 6 for review (Terra 6.1 fallback). Both risk tiers use these defaults. Gemini Hydrogen medium supplies advisory context by default; `/hybrid off` disables it for new runs in the current session. Models remain subject to capability verification before execution.

Choose **Run actions**, then **Plan permissions**, or enter `/permissions` to choose between manual approval and auto-approval. The current approval mode stays visible in the top bar. Use `/permissions auto-approve` or `/permissions manual` to switch directly. Auto-approval starts work on new validated plans created in the current project and terminal session. Plans already waiting for approval still require review.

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

The PATH change above applies to the current PowerShell session. To use the launcher in new terminals, add its directory to your user PATH. The installer preserves Codex authentication, native configuration, MCP settings, and third-party skills. It also installs the tracked `$codex-orchestrate` skill as an entry point for managing Flow runs from Codex. [Skill instructions](../skills/codex-orchestrate/SKILL.md)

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

After changing Codex CLI, run `codex-flow doctor --repo 'D:\My Project'` before starting a run. If the version is unsupported, use the verified CLI 0.172.0 until Flow has a compatibility update. Open an issue with the new CLI version and the doctor's diagnostic category; do not include authentication tokens, local config values, or private run logs. `doctor --live` performs bounded account-using probes and is optional.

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

Upgrade backup targets currently require the environment, skill, and launcher to share a volume. A cross-volume upgrade is refused before replacement; fresh installations can copy the skill to a different volume.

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
| Planning reports `All model process slots are occupied` | Active or unverified workers retain their slots. Confirmed stopped Windows jobs can be recovered automatically. In the live UI, `/resume` retries this preapproval planning failure in a new run while retaining the old record. Do not delete lock files to bypass ownership checks. |
| Planning reports `invalid-output` | The response failed schema or plan-contract validation. Inspect the validation detail or planning raw log. Flow allows one read-only correction within the model-call budget. If still rejected, `/resume` can retry planning in a new run; its plan still requires exact-hash approval. `/accept` and `/waive` cannot approve invalid output. |
| Execution reports a context-size failure | Large selected skills can be passed as hash-validated file references when the worker has shell/read access. Full skill guidance must still be read; it is not truncated or waived. If the remaining authoritative context is too large, narrow the task through a newly reviewed plan. Details expose underlying parallel-stage errors rather than only the `ExceptionGroup` wrapper. |
| An upgrade or uninstall refuses the targets | Check the owned manifest, selected state root, and whether a Flow operation holds the schema lease. Preserve the installer error message and any backup path. |
| A worker is blocked on a tool or external app | Inspect the report and capability evidence. Native desktop-dependent tools can require an available desktop session. `doctor --live` can collect bounded probe evidence when account use is acceptable. |

## Isolation and evidence

- Flow captures a repository baseline, creates managed worktrees, and bounds worker tools and write access. Ignored inputs are excluded and recorded for explicit provisioning.
- Private state uses Windows permissions and a schema lease. The worker environment marker guards administrative commands, while isolation is enforced separately.
- Status and reports redact credential-like summary values. Reports retain checks and evidence references without including full request bodies, environment values, or log contents.
- The Windows acceptance record covers an approved two-worker run, integration and independent review, a bounded repair demonstration, and observed recovery behavior. [Windows acceptance evidence](verification/2026-11-30-windows-acceptance.md)

## Verification

The latest Windows record covers the Textual terminal, managed lifecycle, installation, and regression suite: [unified terminal verification — 2026-12-02](verification/2026-12-02-unified-live-terminal.md). It distinguishes live read-only account checks from deterministic worker/repair fixtures, and lists the host and installer limits that still apply.

## Development and roadmap

Run the test suite from the checkout in PowerShell:

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
python -m unittest discover -s tests
```

Use a direct Python interpreter for the full Windows suite. A virtual environment's `python.exe` launcher can create an additional process and make two native process-identity assertions fail. With the checkout's `.venv` installed as shown in the README, run the base interpreter with the venv's dependencies on `PYTHONPATH`:

```powershell
$repo = (Get-Location).Path
$basePython = & .\.venv\Scripts\python.exe -c 'import sys; print(sys._base_executable)'
$env:PYTHONPATH = "$repo\src;$repo\.venv\Lib\site-packages"
& $basePython -B -m unittest discover -s tests
```

The [Windows CI workflow](../.github/workflows/windows-tests.yml) uses `actions/setup-python` to provide a direct interpreter. The suite uses fixtures and does not sign in to Codex.

Hybrid advice starts `agy` in a fresh temporary directory, so repository `AGENTS.md` and `GEMINI.md` files cannot enter its prompt through CLI instruction discovery. Flow still sends the bounded task brief, denies tools, enforces a timeout, and validates the structured reply. If the temporary directory inherits instruction files or Antigravity has personal or plugin rules, Flow fails that advisory attempt instead of using advice with hidden instructions. Remove those rules or turn off hybrid advice for that run.

The unified live terminal and approved run lifecycle are implemented, including saved-run selection in the terminal. Worktree and disk-usage inspection, cleanup, and unified maintenance commands remain planned. The source installer is the current entry point for installation, upgrades, and uninstall.
