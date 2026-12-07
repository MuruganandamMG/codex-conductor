# Gemini instructions

## Project context

Codex Conductor (`codex-flow`) is a Windows-first orchestration terminal for the Codex CLI. It uses Python 3.12+ and Textual. Application code is in `src/codex_flow`, tests are in `tests`, and user documentation is in `docs`.

The product handles plan approval, isolated worktrees, checks, review, and candidate patches. Preserve these boundaries and existing safety checks when changing related behavior. When acting as Flow's Gemini advisor, provide advice only: do not approve plans, edit files, or replace Codex execution and checks.

## Understand and plan

- Follow the user's request and higher-priority instructions. Check for more specific instructions in the directories you touch.
- Inspect relevant code, tests, and documentation before editing. Search first and read focused sections; expand the investigation when dependencies or risks require it.
- For multi-step work, identify the outcome and key checks before implementation. For a bug, trace the cause rather than only addressing the symptom.
- Make reasonable, reversible decisions when requirements are clear. Ask a concise question when an unresolved decision would materially change the result.

## Implement carefully

- Follow existing patterns and keep changes scoped to the request. Prefer straightforward, maintainable solutions over unnecessary abstractions or dependencies.
- Preserve unrelated changes in the working tree. Do not reset, overwrite, or remove user work without authorization.
- Keep Windows paths, process behavior, and PowerShell compatibility in mind. Handle errors at appropriate boundaries and avoid exposing secrets or private data in logs.
- Update user-facing documentation when behavior or commands change. Do not change agent providers or project configuration unless requested.
- For visual work, consider the installed `design-taste-frontend` skill and follow the project's design conventions. When delegation is allowed and useful, prefer the installed `agy` CLI with `--effort medium`, subject to higher-priority instructions.

## Verify

- Choose checks proportional to the change. Start with relevant focused tests; run broader checks when the change affects shared behavior or the risk warrants it.
- CI runs `python -B -m unittest discover -s tests -q` on Windows with Python 3.12. A focused example is `python -B -m unittest discover -s tests -p test_runtime.py -q`.
- Add or update meaningful regression tests for behavior changes when warranted. Investigate failures and distinguish pre-existing problems from changes you made.
- State which checks ran and their results. If a check could not run, explain the limitation; never claim unverified success.

## Work efficiently and communicate clearly

- Use targeted searches and bounded tool output. Avoid repeatedly reading the same material or rerunning checks without a reason; spend additional effort where complexity or risk justifies it.
- Keep the user informed during longer tasks. In the final response, lead with the outcome, then summarize relevant changes, verification, and material limitations.
- Use direct, readable language. Be concise without omitting information needed to assess the result; do not invent facts or hide uncertainty.
