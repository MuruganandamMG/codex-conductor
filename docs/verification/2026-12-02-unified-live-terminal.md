# Unified live terminal verification — 2026-12-02

The approved implementation was exercised on Windows with Python 3.12.10,
PowerShell, Textual 8.2.8, and the installed Codex CLI 0.172.0. Existing local
changes were retained. The user's existing Flow installation was not upgraded.

## Automated checks

- Full regression discovery: **262 tests, OK, one skipped**, 658.684 seconds.
  The skip requires unavailable Windows symlink privileges. This run covered
  controller/worktree isolation, persistent budgets and approvals, crash recovery,
  process cancellation, checks, repair, review, integration and installer ownership.
- Following review fixes, focused backend/UI/transport/installer/shell/Codex and
  CLI diagnostic coverage: **76 tests, OK**, 212.979 seconds.
- Additional service integration fixture: **one test, OK**, 25.347 seconds.
  It replaces inference only, then drives the production backend/controller through
  planning, exact-hash approval, native checks, candidate-bound review, managed
  integration, patch export and JSON report export, verifying the source file is
  unchanged. Separate presentation coverage uses multiple simultaneous worker cards.
- Final attention/draft-preservation and backend shutdown checks: **nine tests,
  OK**, 4.846 seconds.
- Targeted cases cover out-of-order snapshots, clarification context, stale
  approval/candidate rejection, inline manual acceptance, UTF-8 log page boundaries,
  shorter stderr streams, observer failure isolation, queue/error handling, resize,
  draft preservation, raw/zoom navigation, partial-upgrade rollback, offline
  hash-verified wheels and isolated external-runtime imports.
- `git diff --check` passed.

Use the direct Python executable for Windows process-identity tests:

```powershell
$env:PYTHONPATH = 'D:\CLI-Main\src;D:\CLI-Main\.venv\Lib\site-packages'
& "$HOME\.codex-flow\python-runtime\python.exe" -B -m unittest discover -s tests
```

The venv `python.exe` launches the base runtime as another process, which fails
two existing assertions that compare the spawned process with the fixture's
self-reported identity. Those tests pass with the direct interpreter. The venv
run was stopped and replaced by the direct-interpreter full regression run.

## Live and installation checks

- `doctor` found Codex 0.172.0 with no discovery failure.
- A real CLI-managed ChatGPT read-only turn answered the schema-validated question
  `2+2` with `intent=answer`, `message=4`. The disposable non-Git directory remained
  empty. This exposed and fixed the noninteractive exec Git/trust check by adding
  `--skip-git-repo-check` to the already verified read-only chat invocation.
- A source PowerShell pseudoterminal session opened the UI, accepted `/help`, and
  exited with code zero. It exposed redundant idle header redraws; these now update
  only when their text changes.
- A disposable offline installation used locked cached wheels and the external
  direct Python runtime. Its installed `.cmd` launcher opened the Textual UI in a
  PowerShell pseudoterminal and exited with code zero through `/exit`. The disposable
  installation was then removed using manifest-verified uninstall.

## Scope and limits

Live account verification covers read-only Q&A, not a paid multi-worker repair run.
Worker/repair/review paths were exercised with deterministic inference fixtures and
real Git/native check execution. Headless tests and PowerShell pseudoterminal tests
do not establish visual acceptance in every classic console host; Windows Terminal
is the recommended host. Pause remains a request that can wait for a safe boundary.

The installer supports fresh skill copies across volumes, but currently refuses
cross-volume upgrade backup targets before mutation. Existing installations using
that layout require a same-volume upgrade strategy. Native Codex session resume is
replaced by explicit Flow run attachment; no native terminal handoff remains.
