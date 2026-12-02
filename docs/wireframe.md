# Codex Conductor terminal wireframe

Codex Conductor is a Windows terminal for working with a local repository. A developer can ask a read-only question or describe a change from the same input. Conductor routes the request, prepares a plan for changes, waits for approval of the exact plan, and coordinates isolated workers, checks, repair, review, and integration. The developer gets a candidate patch and a JSON report to review before applying changes.

![Codex Conductor wireframe showing the run overview, selected worker status, activity, and persistent input](images/conductor-wireframe-overview.png)

## Goals

- **Start from the task.** Show the current project and accept questions, change requests, and slash commands from the same input.
- **Make the decision visible.** When work needs human input, show why it stopped and the next available action. Plan approval identifies the run, exact hash, tasks, allowed writes, and checks.
- **Make work inspectable.** Show stage status and the selected worker or check first. Keep raw output available on demand. Show a control request immediately and wait for controller confirmation before labeling the run paused or cancelled.
- **Make the result reviewable.** Tie the patch, report, checks, and human decisions to the appropriate candidate fingerprint.

## Views and entry points

| View | What the developer can do | Where it opens |
| --- | --- | --- |
| **Project and session** | Verify project context, change folders, open a saved run for the current project, or read help. | Header actions. The prototype uses two example projects and one saved run. |
| **Conversation** | Ask questions, read inline answers and clarification prompts, enter a change request, and recall earlier input. | Activity and the persistent input. |
| **Run overview** | See the current run state, next action, and the six stage groups. Select a stage to inspect the work. | Main view after a change request or saved-run attachment. |
| **Plan review** | Read the proposed request, scope, check, and exact plan hash. Approve the displayed plan or go back. | **Review plan** or `/plan`. The approval button is available only at the approval boundary. |
| **Stage inspector** | Read the selected stage, owner, task, command or file, result, and repair attempt when available. Expand the view or toggle raw output. | Stage list, `F6` / `Shift+F6`, `F3`, and `F2`. |
| **Agents and providers** | See the controller, supported providers, and the provider and parent of reported activity. Codex is enabled and Antigravity is planned. | **Agents** in the header. |
| **Run controls and decisions** | Request a pause or cancellation, resume a paused run, or record evidence for an exact candidate. | Contextual action and existing keyboard shortcuts. The prototype includes a separate manual-acceptance scenario. |
| **Configuration revision** | Choose a revision file, inspect the resulting scope, and review the new approval hash when approval is required. | Existing `/revise` path. A file-picker view is part of the implementation design. |
| **Candidate patch and report** | Inspect the change, check outcomes, and manual acceptance when applicable. Move between the patch and report. | **View patch** on completion, `/diff`, or `/report`. |

![Compact plan review specimen showing the exact plan hash, write scope, approved check, and approval action](images/conductor-wireframe-approval.png)

## Flow

```mermaid
flowchart TD
    Input[Project input] --> Route{Request routing}
    Route -->|Question| Answer[Read-only answer in Activity]
    Route -->|Clarification needed| Clarify[Follow-up in Activity]
    Clarify --> Input
    Route -->|Change| Plan[Read-only planning]
    Plan --> Approval[Review plan and exact hash]
    Approval -->|Approve| Workers[Isolated workers]
    Workers --> Checks[Approved checks]
    Checks -->|Repair available| Repair[Bounded repair]
    Repair --> Checks
    Checks -->|Manual evidence required| Evidence[Record candidate-bound evidence]
    Evidence -->|Resume and revalidate| Checks
    Checks -->|Verified| Review[Independent task review]
    Review -->|Accepted| Integration[Managed integration and final verification]
    Integration -->|Completed| Result[Candidate patch and JSON report]
```

Task checks, review, and integration can repeat across workers. The stage list is a navigation aid. For runs with concurrent workers, the production inspector should list individual tasks and attempts under their stage and preserve the selection as events arrive. Review findings, rejected plans, and interrupted workers use the same attention area with the action their durable state permits.

## Implementation mapping

| UI responsibility | Existing integration point |
| --- | --- |
| Persistent input, shortcuts, responsive layout, read-only views | `FlowApp` and `HistoryInput` in `src/codex_flow/tui.py` |
| Stage grouping and structured status | `LiveState` and `Card` in `src/codex_flow/live.py`. Group by stage and retain task, attempt, and agent identities. |
| Provider and agent visibility | Use provider and parent IDs reported by the live event model. Show nested activity only when reported by the provider. |
| Approval, project selection, saved runs, and human decisions | Typed UI actions under development in `src/codex_flow/backend.py`. Bind approval to run ID and plan hash, and evidence to run ID, criterion or finding ID, and candidate fingerprint. Keep the backend validation authoritative. |
| Pause, cancellation, and recovery | Existing run controls and durable events in `src/codex_flow/controller.py` and `src/codex_flow/recovery.py`. Preserve request and confirmation as separate states. |
| Patch, report, and output | Existing artifact documents and bounded, sanitized log paging in `src/codex_flow/backend.py`. Keep full identifiers and artifact paths reachable from the inspector. |

At a compact terminal size, the run body scrolls while the input stays visible. Long data belongs in the inspector, with raw logs paged by attempt. The overview uses one action appropriate to the current run state and retains keyboard access to run controls. A later product pass can add full run inventory, disk and worktree usage, cleanup, and unified maintenance once the corresponding commands exist.

## Run the prototype

From the repository root in PowerShell with the project virtual environment available, run

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
.\.venv\Scripts\python.exe docs\wireframe.py
```

1. Enter `How is login tested?` for the inline answer.
2. Enter `Add regression tests for expired login sessions.` and press `F8` to finish sample planning. Choose **Review plan**, then **Approve exact plan**.
3. Press `F8` to step through workers, an initial check failure, bounded repair, review, and integration. Open **View patch**, then **View report**. Use `F2` and `F3` for the raw and expanded inspector views.
4. Run the script with `--scenario attention` to try the separate manual-acceptance example. Record evidence, choose **Resume run**, and step through review and integration.

The prototype runs on sample data in memory. It exercises the interface without invoking a model, editing a project, creating Git worktrees, or persisting decisions. `F8` steps through sample events, including confirmation after a pause or cancel request. Use `Ctrl+Q` to exit.

Textual can capture any starting scenario with `--capture <path.svg>`. Add `--scenario approval --view plan --size 86 30` to capture the compact plan detail.
