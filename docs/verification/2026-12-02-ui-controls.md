# UI controls verification — 2026-12-02

This records the UI-first controls change following the initial unified-terminal
implementation. Runtime model execution remains Codex-only; Antigravity is planned.

- **39 focused tests passed** across UI interactions, backend actions, shell
  contracts, and planner handoff. Coverage includes folder selection, saved-run
  choices, click-based approval, draft preservation, manual evidence, stale
  run/hash/candidate rejection, default stages, and distinct reported child cards.
- **30 Codex transport and resource tests passed**, retaining protocol validation,
  native ownership, subscription-gate behavior, and quarantine safeguards.
- **12 UI tests passed** after the final focus-restoration adjustment.
- The backend lifecycle fixture replaces inference while exercising production
  approval, worktrees, native checks, review, integration, and patch/report export.
- A native PowerShell pseudoterminal opened the updated source UI and exited
  cleanly with Ctrl+Q. This does not establish rendering acceptance for every
  console host or prove live multi-provider execution.
- Both repository and discoverable copies of `codex-flow-terminal` passed the
  bundled skill validator. The skill has automatic discovery enabled by default.
- `git diff --check` passed. The README preview uses illustrative data rendered by
  the updated Textual application, rather than a recorded live run.

The tests use a direct Python 3.12 executable on Windows with the source, test
directory, and pinned UI dependencies on `PYTHONPATH`. Antigravity execution and
nested Codex CLI agents were not enabled or claimed as live-tested capabilities.
