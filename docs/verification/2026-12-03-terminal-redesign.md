# Terminal redesign verification — 2026-12-03

The production Textual UI now places a compact stage/agent list beside a live
inspector, with a separate conversation and persistent composer underneath.
Reported children are independently selectable within each stage. Raw output,
expansion, follow-tail, exact-plan approval, recovery and review use existing
backend actions. Deployment is displayed if reported, not implemented as an executor.

Validation on Windows with Textual 8.2.8:

- Final focused UI suite: 20 tests passed in 36.280 seconds.
- Full regression run: 292 tests in 739.105 seconds, two errors and one skip.
  Both errors were review fixtures missing `required_tools`, now read by the
  existing local runtime changes. Added the field to the fixture; all three
  review-handoff tests then passed in 26.183 seconds. The full suite was not rerun.
- Visual captures checked at 140×44 and 80×24; layout and reflow also exercised
  at 60×32, 100×36, 120×40 and 150×50.
- Native PowerShell pseudoterminal opened the UI, displayed `/help`, and exited
  through `/exit` with code zero. A subsequent idle-render check observed zero
  inspector refreshes over half a second after settling.
- `git diff --check` passed.

UI tests use deterministic events; lifecycle tests use fixtures and native Git/
process checks. No paid model execution or deployment was performed. The README
capture is the actual interface populated with illustrative fixture events.
Existing local edits were preserved; the separate installed Flow copy was not upgraded.

Launch this checkout from PowerShell:

```powershell
$env:PYTHONPATH = 'D:\CLI-Main\src'
& 'D:\CLI-Main\.venv\Scripts\python.exe' -m codex_flow shell --repo 'D:\CLI-Main'
```
