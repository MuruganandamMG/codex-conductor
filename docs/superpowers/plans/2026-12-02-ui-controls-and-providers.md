# UI-first decisions and agent visibility

The user requested on-screen decisions and path selection, a default visible
stage overview, and a specialized maintenance skill. They selected future
Antigravity support while retaining current Codex execution.

## Human interaction

The toolbar opens forms for project browsing, saved-run selection, plan review,
manual evidence/waivers, and configuration-file selection. Retry/resume, pause,
cancel, patch, report, details and agent information are visible controls. Keyboard
focus and existing advanced commands remain supported. Selecting a path or opening
a plan does not approve execution.

`PlanDialog` displays requirements, work descriptions, literal file scopes, risks,
dependencies and check commands. Approve submits the captured run UUID and exact
hash as structured data. Manual decisions carry the displayed candidate and ID;
the person supplies evidence or a reason. The backend rejects a changed run,
stale hash, or stale fingerprint using existing controller APIs. UI strings are
never composed into a shell command or forwarded into worker stdin.

The overview shows queued Planning, Workers, Checks, Repair, Review and Integration
cards before work starts. Queued cards are not claimed as running terminals. Plan
tasks populate worker cards before dispatch. Attention notices preserve the
overview and draft; Details is explicitly opened. Dialogs leave background status
updates active. The full-screen raw inspector remains an explicit user choice.

## Providers and parent/child activity

Codex is the enabled execution provider, with existing version, authentication,
tool, sandbox and ownership checks unchanged. Runtime attempts report provider,
agent identity and parent controller identity. Reported nested child-agent events
get distinct cards rather than overwriting the parent task. Flow does not invent
children, infer them from raw text, or enable nested Codex CLI agents; current
verified worker controls keep those disabled.

Antigravity is visibly marked planned. No Antigravity execution path or provider
configuration is enabled in this change. A future adapter must define verified
launcher/version/login discovery, compatible noninteractive events, durable
attempt accounting, Windows-owned process cancellation, bounded output, and
equivalent sandbox/worktree/approval behavior. It must publish provider, agent ID,
parent ID, stage/task and lifecycle status through the observer contract. A
provider label in the dashboard is not execution support.

## Specialized skill

`skills/codex-flow-terminal` contains the portable maintenance skill. A discoverable
copy is created under the user's Codex skills directory. The existing
`codex-orchestrate` run-operation skill and installation ownership records are
preserved. The new skill is not automatically added to existing owned installer
manifests; its source is maintained independently for future packaging work.

Verification covers click-based approval and folder selection, draft preservation,
manual evidence requirements, stale run/hash/candidate rejection, default stages,
distinct child cards, and the real controller/worktree/check/export lifecycle with
inference fixtures. Native PowerShell startup and safe shutdown are smoke-checked.
