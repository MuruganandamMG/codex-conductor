# Codex Flow Terminal CLI Implementation Plan

> The user approved a unified Textual terminal on 2026-12-02. The line-shell and
> native-chat design below is superseded by
> [the unified live terminal design](2026-12-02-unified-live-terminal.md).
> Unrelated inventory and maintenance work below remains a separate backlog.

**Goal** Make `codex-flow` a daily-use terminal for project chat, managed project work, and Codex Flow maintenance.

**Architecture** Keep `codex_flow.cli:main` as the entry point. A small terminal shell dispatches the same commands that PowerShell and scripts use. Chat hands the terminal to the installed Codex CLI. Run execution stays in the controller, cleanup stays with the owner of each resource, and installation changes run through the installer.

**Stack** Python 3.12+, standard library, argparse, SQLite, Git, installed Codex CLI. Release acceptance targets the existing Windows and PowerShell installation path.

**Status** Proposed design and implementation plan, based on the interview defaults. Product implementation is a separate step.

## Terminal experience

```text
PS D:\My Project> codex-flow
Codex Flow · D:\My Project
  /chat     Ask Codex about this project
  /run      Plan and execute a project change
  /runs     Browse managed runs
  /help     Show commands

flow> /chat
[Codex opens in this terminal. Exiting returns to Flow.]

flow> /run Add regression tests for login
[Flow shows the plan and asks for approval before executing.]

flow> /runs list --state paused
[Flow lists matching runs and their explicit UUIDs.]

flow> /cleanup worktrees RUN_UUID
[Flow previews the worktrees eligible for removal.]
```

Start with a line-based shell and native Codex chat. A full-screen Flow dashboard could display chat, active work, and storage together, but would add terminal state, rendering, and input handling. A Flow-owned chat adapter would keep everything at one prompt, but would also need to manage Codex session continuation and protocol compatibility. The line shell plus native handoff ships conversational follow-up and low dependency overhead in the first release.

The default Flow prompt accepts bare text as an initial Codex chat question. `/chat` opens Codex before any text is entered, so the entire conversation can be typed directly in the child session. Bare-text launch sends the first question as a process argument, so `/chat` is the entry point for sensitive text. Native Codex owns chat session data and authentication. Flow stores no duplicate chat transcript or persistent prompt history. `/chat --resume SESSION_ID` selects a specific native session. `/run` uses managed worktrees and the existing exact-plan approval sequence.

## Command contract

| Invocation | Behavior |
| --- | --- |
| `codex-flow` | Enter the shell when stdin and stdout are terminals. Otherwise print help and exit successfully. |
| `codex-flow --help`, `codex-flow --version` | Show command help or the package version without opening state. |
| `codex-flow shell [--repo PATH]` | Open the shell for an explicit project. `/project PATH` changes the current project for future commands. `/exit`, EOF, and Ctrl+C at the prompt have predictable behavior. |
| `codex-flow chat [--repo PATH] [--resume SESSION_ID]` | Open native project chat with read-only sandbox and escalation disabled. Use `/run` to initiate managed project changes. |
| `codex-flow runs list [--repo PATH] [--state STATE] [--limit N] [--json]` | Show run UUID, repository, state, and most recent update, newest first. Default limit 20. |
| `codex-flow worktrees list [--run RUN_UUID] [--json]` | Show known worker and integration checkouts, ownership or missing status, and cleanup eligibility. |
| `codex-flow disk usage [--environment PATH] [--json]` | Summarize logical bytes for private state, in-scope checkouts, and installation data. Report inaccessible or skipped entries explicitly. |
| `codex-flow install status [--environment PATH] [--json]` | Inspect the owned installation and its recorded runtime root. |
| `python -m codex_flow install setup --source PATH --environment PATH --skill-dir PATH --launcher PATH [--runtime-python PATH] [--apply]` | Preview or create a fresh owned installation from the source entry point. |
| `codex-flow install upgrade --source PATH [--environment PATH] [--apply]` | Preview or apply an upgrade from the specified local checkout, using manifest-bound targets. |
| `codex-flow install uninstall [--environment PATH] [--apply]` | Preview or remove the owned launcher, package environment, and skill. Report the retained run data and backups. |
| `codex-flow backups list [--environment PATH] [--json]` | Show candidate install backups, sizes, and whether ownership can be verified. |
| `codex-flow cleanup worktrees RUN_UUID [--apply]` | Preview or remove eligible owned worktrees for a finished run. Keep the audited run record, reports, patches, and managed refs. |
| `codex-flow cleanup backup BACKUP_ID [--environment PATH] [--apply]` | Preview or remove one verified installation backup. |

Use the existing global `--runtime-root` and environment override. Standard profile install lookup uses the documented default environment, with explicit `--environment` for a custom installation. Preserve all current subcommands, flags, output, and exit codes, including `status --json`, explicit UUID validation, and plan hash checks. Maintenance actions preview by default and require an explicit `--apply`. In the shell, preview the target before an interactive apply confirmation. Slash commands reuse the parser and its help. `/run` consumes the rest of the line as literal request text. Parse paths with Windows-style quoting on Windows and pass all arguments as structured values.

## Implementation sequence

### 1. Shell entry point and native chat

**Files** Modify `src/codex_flow/cli.py`. Add `src/codex_flow/shell.py` and `src/codex_flow/chat.py`. Extend `tests/test_cli.py` and add `tests/test_shell.py` for TTY and parsing behavior. Update the quick start in `README.md`.

- [ ] Keep `main(argv, ...)` compatible with current callers. Dispatch shell entry only after global parsing, help handling, and the controller-worker guard. Pass the chosen repo and private root to dispatched commands without globally changing the parent process directory.
- [ ] Implement project selection, contextual help, text input, prompt recovery, and repeatable chat sessions. Resolve and invoke an actual Codex executable through a Windows-compatible, shell-free process boundary. Use explicit project directory, read-only sandbox, and approval policy `never`. Verify the native resume command's flags locally. Give clear terminal messages for missing binaries, unsupported capabilities, and native errors. Confirm that writable Codex integrations are disabled for this mode before presenting it as read-only. Resolve `--version` in both pip installs and the owned copy-based installation, which may omit distribution metadata.
- [ ] Guard native handoff against workers, keep the child attached to the terminal, and restore Flow on exit or Ctrl+C. When a prompt is supplied on launch, use an argument terminator so text beginning with a flag cannot change Codex options. Confirm native read-only mode on the supported Windows Codex build before release.
- [ ] Verify interactive and piped inputs, repeated slash commands, unknown commands, quoted paths with spaces and Unicode, literal `%`, `$`, and backticks, flag-like chat text, child exit and interruption, and custom root propagation. Check that no-argument help and existing JSON behavior survive redirection.

### 2. Run and storage inventory

**Files** Modify `src/codex_flow/store.py`, `src/codex_flow/recovery.py` if the state reducer needs a shared helper, and `src/codex_flow/cli.py`. Add `src/codex_flow/maintenance.py` and `tests/test_maintenance.py`. Extend `tests/test_store.py` and document the commands in `README.md`.

- [ ] Add a store inventory query under the existing operation gate. Use one ordered read of run metadata and the state-changing events. Reuse controller state semantics, apply repo and state filters before the limit, and break timestamp ties by UUID for stable ordering. Missing state should return an empty inventory without bootstrapping a database. An existing unreadable or invalid store should surface an error.
- [ ] Expose workspace inventory using recorded checkout layouts and legacy paths. Derive expected paths from verified run and workspace records. Return entries for missing worktrees and unresolved ownership, alongside healthy entries. Avoid probing every repository for the basic run listing.
- [ ] Add disk accounting with non-following traversal, counting each file once across overlapping roots where feasible. Describe it as logical size and report incomplete totals on access errors. Use a stable JSON object with `schema_version: 1` and either `items` or `categories`. Keep table rendering separate from inventory logic.
- [ ] Verify empty and legacy stores, deterministic sorting and filtering before the limit, invalid filters, custom and legacy roots, missing/unreadable directories, junctions, and overlapping roots. Verify that listing across multiple runs avoids a per-run database connection.

### 3. Run cleanup and worktree removal

**Files** Modify `src/codex_flow/workspace.py`, `src/codex_flow/maintenance.py`, and `src/codex_flow/cli.py`. Extend `tests/test_workspace.py` and `tests/test_maintenance.py`.

- [ ] Permit worktree cleanup only for `completed`, `cancelled`, or `failed` runs with no unresolved workers. Recheck run state and worker records while holding the run claim. Recheck the path, ownership record, Git common directory, and file status under the repository lock. Preserve dirty, untracked, or ignored contents by skipping affected checkouts. Report held locks, failed checks, and retries per entry.
- [ ] Export completed-run patch and report before removing integration or worker checkouts. Persist the export references in a cleanup record, and have `diff` and `report` use retained artifacts after cleanup. Reuse Git's non-forced worktree removal. Record per-worktree progress so a retry can distinguish prior cleanup from an externally missing checkout. Leave managed refs in place for recovery. Explain that Git object storage may outlive worktree reclamation.
- [ ] Verify a concurrent claimant, unresolved workers, dirty and ignored files, missing and replaced paths, export failure, interrupted multi-worktree removal, harmless repeated apply, and successful `status`, `diff`, and `report` for a completed cleaned run. Compare source checkout status before and after fixture cleanup.

### 4. Installation and backup lifecycle

**Files** Modify `src/codex_flow/installer.py`, `src/codex_flow/cli.py`, and `src/codex_flow/maintenance.py`. Extend the existing installer fixtures in `tests/test_skill.py`. Update the install section of `README.md`.

- [ ] Reuse `installer.install()` for setup and retain the installer validation, dry-run contract, recorded schema root, and external Python pin. Add install status and backup inventory. A legacy backup is removable only when its stored manifest can be validated against the backup's relocated environment, skill files, and launcher. Leave incomplete or unverified backups visible for inspection.
- [ ] Stage the new installation and validate its package and launcher before replacement. Apply upgrade or uninstall from an explicitly verified Python process outside the target environment, after the installed launcher and its parent command have released relevant files. Preserve the existing installer command for recovery. Make the apply operation record a completion result, and surface partial failure without claiming success. Journal the upgrade under the existing schema lease so a failed swap can restore the old installation or be recovered from the verified backup.
- [ ] For backup removal, take the relevant installation lease, revalidate the precise backup ID and resolved path, and use a same-volume quarantine rename before deleting a verified tree. Track a partially reclaimed quarantine so retries cannot pick a different directory. Report bytes as estimates until the filesystem operation succeeds.
- [ ] Verify default and custom installations, a modified launcher, pinned runtime preservation, legacy backups, tampered backup metadata, a shim still running from the target, failed replacement and rollback, busy leases, and non-interactive preview behavior. Smoke-test applied operations only against a disposable owned install and private state root.

### 5. Release verification

**Files** Update `README.md` and add a Windows acceptance record in `docs/verification/` after execution.

- [ ] Run focused unittest discovery for each changed area and the full suite using `python -m unittest discover -s tests` with the checkout's `src` on `PYTHONPATH`, or an isolated installation of the checkout.
- [ ] In a clean PowerShell session, use the disposable `.cmd` launcher to open Flow and native chat from a different directory. Exercise an ordinary chat follow-up, one approved managed run, readable JSON readback, worktree preview and cleanup, upgrade, backup cleanup, and uninstall. Use offline fixtures for destructive scenarios and a disposable repository for the live chat and managed run.
- [ ] Measure cold shell startup and `runs list` with 1,000 fixture runs. Check that opening the shell makes no Git or model calls and that `runs list` uses a bounded number of database queries. Publish observed timings alongside the Windows acceptance result.
