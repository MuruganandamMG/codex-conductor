# Task 4 workspace report

Implemented `src/codex_flow/workspace.py`, disposable repository support and focused workspace tests.

## Interfaces

`WorkspaceManager(runtime_root: Path)` supplies `capture_baseline(repo, run_id)`, `create_worker(run_id, task, integration_head)`, `fingerprint(workspace)`, `checkpoint(workspace, label)`, `restore(workspace, checkpoint_id)`, and `export_patch(workspace, target)`.

Equivalent module functions use a lazy default manager from `CODEX_FLOW_RUNTIME_ROOT` or `Path.home() / ".codex-flow"`. No default runtime is created on import. Tests use only injected temporary directories. Check runners using injected roots should receive `manager.fingerprint` or set the runtime environment variable.

`Workspace` is frozen with root, repository, repository_identity, run_id, baseline, ref, worker_task, parent_integration_commit, checkpoint (optional), and excluded_inputs. Root/repository are Paths; persisted JSON uses strings. Fingerprints are exact Git tree object IDs, independent of checkpoint timestamps.

## Behavior and safeguards

Snapshots use temporary alternate indexes, raw blob hashing and commit-tree. No source stash/reset/checkouts, user index writes or source branch changes occur. Index bytes, branch identity and selected file hashes are checked around captures; concurrent source changes reject capture. Tracked/nonignored untracked files are captured including binary data. Ignored paths are recorded as excluded provisioning inputs, without copying their bytes. Symlinks, Windows junctions, nested repositories, submodules and unresolved indexes produce actionable errors.

Managed linked worktrees use exact blob materialization rather than checkout filters/CRLF conversion. UUID run identity and validated task IDs constrain paths. Git common-directory identity, linked-worktree Git directory and persisted ownership records guard operations. OS locks serialize shared Git administration and release on process exit. Capture/worker journals precede ref/worktree creation; retries reconcile existing intended worktrees and reject unexpected edits. Checkpoints have distinct IDs per creation and reject cross-worker restore. Restore first retains partial edits/untracked nonignored files in an archive commit/ref plus manifest, preserves ignored files, and rejects ignored-file collisions. Binary patch export compares candidate tree with the immutable captured baseline.

## Exact validation evidence

RED: `python -m unittest discover -s tests -p test_workspace.py -v` failed with ModuleNotFoundError for codex_flow.workspace before implementation.

First GREEN: 6 focused tests passed in 11.501 seconds. Expanded GREEN: 9 tests passed in 19.078 seconds. Final focused suite: 10 tests (see commit-associated final tool output). `python -m compileall -q src/codex_flow/workspace.py tests/test_workspace.py tests/support/repos.py` passed.

Coverage: staged/unstaged same-file boundary preservation, deletion/rename and spaced binary input, ignored secret exclusion, unborn HEAD, exact dependency commits for two workers, binary patch replay, wrong worker/source restore rejection, source-race rejection with unchanged source index, crashes before persistence and before byte materialization, Windows junction outside-root rejection, nested/gitlink rejection, runtime/source overlap and unrelated dependency head rejection.

## Integration and limits

Private runtime ACL validation and Store registration are deliberately external: the controller must pass the storage private-root gate before invoking WorkspaceManager mutations. No contract/config/process/CLI files were changed. Existing contracts.Workspace was not touched; use workspace.Workspace until deliberate integration migration.

Controller must stop worker processes before checkpoint/restore. Before/after hashes detect cooperative races; they are not a filesystem sandbox against hostile simultaneous replacement of files between individual syscalls. Git operations require the installed Git CLI. No cleanup/prune API is exposed, and no user/global settings, installs, inference, pushes or live Codex calls occurred.

The pre-existing parallel commit f32593f included initial test/support files from this task. This history was preserved; the task commit adds implementation and remaining test hardening with explicit path-only staging/commit. Final commit ID is reported to the parent separately to avoid a self-referential commit hash in this file.
