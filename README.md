# codex-flow

A Windows-first Python controller for bounded Codex CLI work in owned Git worktrees. It uses the existing CLI-managed ChatGPT sign-in. There is no API-key/provider fallback or separate API billing path.

Requires Python 3.12+, Git, a supported installed Codex CLI, and a local fixed volume with persistent Windows ACLs. Runtime data defaults to `~/.codex-flow`; repository source bytes, staged index, branch and untracked files are preserved. Ignored inputs are excluded and recorded for explicit provisioning.

From this checkout, set `PYTHONPATH` to its `src` directory in the current PowerShell process, then use `python -m codex_flow --help`. This only changes that process environment. An installed launcher uses its dedicated environment directly.

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
python -m codex_flow doctor --repo 'D:\My Project'
python -m codex_flow start --repo 'D:\My Project' --request-file 'D:\Requests\change.md'
python -m codex_flow status RUN_UUID --json
python -m codex_flow approve RUN_UUID --plan-hash EXACT_CURRENT_HASH
python -m codex_flow resume RUN_UUID
```

Start can consume account usage for planning. Full execution waits for exact current-plan approval. Changes to configuration use `revise RUN_UUID --config FILE` and can require renewed approval; resume has no implicit configuration override. The optional `start --plan-file FILE` accepts validated plan JSON for offline/controller use. Always name the run UUID; commands never guess a latest run.

`doctor` performs read-only local discovery by default. Discovery remains unverified until bounded probes supply evidence. `doctor --live` requests live capability checks and reports account-usage implications. Installed CLI versions, model/effort support, plugin transport, OAuth, browser/desktop sessions and hooks can prevent an affected unattended configuration from working. Desktop-bound tools may need the app/session. No universal tool compatibility or quota-reset time is promised; external tools are not automatically installed or authorized.

Additional commands:

| Command | Effect |
| --- | --- |
| `config --repo REPO` | Display effective settings and revision origins |
| `revise RUN --config FILE` | Persist a new immutable configuration revision |
| `pause RUN` / `cancel RUN` | Submit durable control requests |
| `diff RUN [--destination FILE]` | Export the final candidate's binary patch |
| `accept RUN --criterion ID --evidence-file FILE [--candidate HASH]` | Record human evidence for a current manual criterion |
| `waive RUN --finding ID --candidate HASH --reason-file FILE` | Record a reason for the exact current reviewed finding |
| `restore RUN --task TASK --checkpoint COMMIT` | Restore an owned quiescent worker, retaining partial work in recovery commits |
| `report RUN [--destination FILE]` | Write an evidence-based JSON report outside source/candidate trees |

A successful pause/cancel command means its request was accepted. Cancellation is complete only when status confirms `cancelled` after owned process termination is verified. Worker environment markers reject administrative commands as an additional guard; protected private runtime storage and per-invocation sandbox/tool policy form the enforcement boundary. Removing a marker does not expand a worker's writable roots or tools.

Exit codes are 0 for a successful command/query or accepted control request, 2 for waiting approval, 3 for paused/needs-attention conditions, 4 for failure, 5 for confirmed cancellation and 64 for invalid invocation. Status is a successful query and returns 0 while its JSON contains the actual state. Reports show exact-candidate requirement evidence, actual commands/check hashes, findings/waivers, manual acceptances, managed ref/patch and charged usage/limits. Prose and completed state alone cannot verify a criterion. Raw request bodies, environment values and log bodies are not included; credential-like summaries are redacted and truncation/disk issues remain visible.

Installation is explicit and dry-run by default. The source installer copies this standard-library package, including schemas, into a dedicated virtual environment and copies the tracked skill to the selected discoverable skills directory. Choose literal paths outside the checkout. The selected runtime root supplies the exclusive schema lease, so an active older controller blocks upgrade.

```powershell
python -m codex_flow.installer --source 'D:\CLI-Main' --environment "$HOME\.codex-flow\installation\venv" --skill-dir "$HOME\.codex\skills\codex-orchestrate" --launcher "$HOME\.local\bin\codex-flow.cmd" --runtime-root "$HOME\.codex-flow"
```

Inspect the dry-run result. Append `--apply` only when actual installation is authorized and release checks pass. The installer does not edit PATH, authentication, Codex configuration, MCP settings, permissions or third-party skills. Add the chosen launcher directory to the current process PATH when testing command resolution; persistent PATH configuration is a separate user choice. The skill keeps automatic discovery enabled and remains explicitly invocable as `$codex-orchestrate`.

An unowned skill, launcher or environment collision is preserved. Upgrade validates hashes of owned files and backs up the previous environment/skill/launcher before replacing them. Modified installed files cause refusal. If an interrupted upgrade leaves a partial target, retain the backup and inspect its ownership manifest before recovery; the installer does not delete an unidentified partial tree. Backups are retained for explicit recovery.

```powershell
python -m codex_flow.installer --environment "$HOME\.codex-flow\installation\venv" --uninstall
```

Review the uninstall dry-run, then append `--apply` when authorized. Uninstall removes only identity/hash-checked environment, launcher and skill targets. Run data and upgrade backups remain. Stop/reconcile owned workers before restore or upgrade; an abandoned controller lock alone does not prove a child exited.

The source and isolated installer tests do not constitute installed global command resolution, a fresh Codex discovery session, live role/tool sandbox probes, or account demonstrations. Those release gates must be observed separately before claiming the full adaptive release accepted.
