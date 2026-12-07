"""Isolated Git workspaces. Source checkouts are read-only except managed Git objects/refs.

Use WorkspaceManager(runtime_root) for an injected private runtime. The application must
apply its private-root gate before handing this component a runtime directory.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
from uuid import UUID, uuid4


class WorkspaceError(ValueError):
    pass


class SourceChanged(WorkspaceError):
    pass


@dataclass(frozen=True, slots=True)
class Workspace:
    root: Path
    repository: Path
    repository_identity: str
    run_id: str
    baseline: str
    ref: str
    worker_task: str | None
    parent_integration_commit: str | None
    checkpoint: str | None = None
    excluded_inputs: tuple[str, ...] = ()


def _git(repo, *args, data=None, env=None, check=True):
    settings = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "codex-flow", "GIT_AUTHOR_EMAIL": "local@codex-flow.invalid",
                "GIT_COMMITTER_NAME": "codex-flow", "GIT_COMMITTER_EMAIL": "local@codex-flow.invalid"}
    # Do not inherit an alternate repository/index from the invoking shell.
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        settings.pop(key, None)
    settings.update(env or {})
    result = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull,
                             "-C", str(repo), *args], input=data, env=settings,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and result.returncode:
        raise WorkspaceError(f"Git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout if check else result


def _text(repo, *args):
    return _git(repo, *args).decode().strip()


def _reparse(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _safe_path(path):
    path = Path(path).absolute()
    for item in (path, *path.parents):
        if (item.exists() or item.is_symlink()) and _reparse(item):
            raise WorkspaceError(f"Symlink/junction is unsupported; provision a regular owned directory: {item}")
    return path.resolve()


def _dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _tracked_modes(repo: Path) -> dict[str, str]:
    """Return index-recorded Git file modes keyed by repository-relative path."""
    tracked: dict[str, str] = {}
    for row in _git(repo, "ls-files", "--stage", "-z").split(b"\0"):
        if row:
            meta, name = row.split(b"\t", 1)
            tracked[name.decode()] = meta.split()[0].decode()
    return tracked


def _git_tree_hash(root: Path, inputs: list[str], tracked_modes: dict[str, str]) -> str:
    """Compute the Git tree SHA-1 for working-tree inputs without writing Git objects."""
    tree_root: dict[str, tuple] = {}
    for name in inputs:
        path = root / name
        if not path.exists():
            if path.is_symlink():
                raise WorkspaceError(f"Unsupported snapshot input: {path}")
            continue
        if not path.is_file() or _reparse(path):
            raise WorkspaceError(f"Unsupported snapshot input: {path}")
        data = path.read_bytes()
        blob_digest = hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).digest()
        mode = ("100755" if path.stat().st_mode & 0o111 else "100644") if os.name != "nt" else tracked_modes.get(name, "100644")
        parts = name.split("/")
        node = tree_root
        for part in parts[:-1]:
            child = node.get(part)
            if child is None:
                child_dict: dict[str, tuple] = {}
                node[part] = (True, child_dict)
                node = child_dict
            else:
                if not child[0]:
                    raise WorkspaceError(f"Path conflict between file and directory: {name}")
                node = child[1]
        if parts[-1] in node and node[parts[-1]][0]:
            raise WorkspaceError(f"Path conflict between file and directory: {name}")
        node[parts[-1]] = (False, mode, blob_digest)

    def _hash_node(node: dict[str, tuple]) -> bytes:
        chunks = []
        for entry_name, item in sorted(
            node.items(),
            key=lambda kv: (kv[0] + "/") if kv[1][0] else kv[0],
        ):
            if item[0]:
                entry_mode = "40000"
                digest = _hash_node(item[1])
            else:
                entry_mode = item[1]
                digest = item[2]
            chunks.append(f"{entry_mode} {entry_name}\0".encode("utf-8") + digest)
        body = b"".join(chunks)
        return hashlib.sha1(f"tree {len(body)}\0".encode("ascii") + body).digest()

    return _hash_node(tree_root).hex()


class WorkspaceManager:
    def __init__(self, runtime_root: Path, *, checkout_root: Path | None = None):
        self.root = _safe_path(runtime_root)
        self.checkout_root = _safe_path(checkout_root) if checkout_root is not None else None
        if self.checkout_root is not None and (self.checkout_root.is_relative_to(self.root) or self.root.is_relative_to(self.checkout_root)):
            raise WorkspaceError("Private metadata and ordinary checkout roots must be separate")

    def _checkout_run(self, run_id):
        run = self._run(run_id)
        layout = run / "checkout-layout.json"
        configured = self.checkout_root
        if layout.exists():
            data = json.loads(layout.read_text(encoding="utf-8"))
            if data.get("schema") != 1:
                raise WorkspaceError("Unsupported checkout ownership layout")
            recorded = _safe_path(Path(data["checkout_root"]))
            if configured is not None and recorded != configured:
                raise WorkspaceError("Checkout root differs from retained ownership layout")
            configured = recorded
        return _safe_path((configured or self.root) / "runs" / run_id)

    def _run(self, run_id):
        try:
            if str(UUID(run_id)) != run_id:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise WorkspaceError("run_id must be a canonical UUID") from None
        return _safe_path(self.root / "runs" / run_id)

    @contextmanager
    def _lock(self, repo):
        common = Path(_text(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
        # OS byte locks release on process death; no stale PID-based lock deletion.
        path = _safe_path(common / "codex-flow-admin.lock")
        with path.open("a+b") as stream:
            # Windows can lock past EOF. Do not read the contested byte before
            # acquiring it: another handle's lock also denies that read.
            deadline = time.monotonic() + 30
            while True:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise WorkspaceError("Git administration is busy; retry capture")
                    time.sleep(.05)
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == "nt":
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def _validate_repo(self, repo):
        repo = _safe_path(repo)
        if Path(_text(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
            raise WorkspaceError("Capture requires the repository root")
        stages = _git(repo, "ls-files", "--stage", "-z").split(b"\0")
        if any(row.startswith(b"160000 ") for row in stages):
            raise WorkspaceError("Provision submodule inputs separately; submodules are unsupported")
        if any(row and row.split(b"\t", 1)[0].split()[-1] != b"0" for row in stages):
            raise WorkspaceError("Resolve unmerged index entries before capture")
        pending = [repo]
        while pending:
            next_candidates = []
            for current in pending:
                with os.scandir(current) as it:
                    entries = list(it)
                if current != repo and any(entry.name == ".git" for entry in entries):
                    raise WorkspaceError(f"Remove or provision nested repository separately: {current}")
                for entry in entries:
                    if entry.name == ".git":
                        continue
                    path = Path(entry.path)
                    if _reparse(path):
                        label = "Symlink/junction/outside-root" if entry.is_dir(follow_symlinks=False) else "Symlink/outside-root"
                        raise WorkspaceError(f"{label} input is unsupported: {path}")
                    if entry.is_dir(follow_symlinks=False):
                        next_candidates.append((path, path.relative_to(repo).as_posix()))
            if not next_candidates:
                break
            payload = b"\0".join(rel.encode("utf-8") for _, rel in next_candidates) + b"\0"
            ignored = _git(repo, "check-ignore", "-z", "--stdin", data=payload, check=False)
            if ignored.returncode not in (0, 1):
                raise WorkspaceError(f"Git check-ignore failed: {ignored.stderr.decode('utf-8', 'replace').strip()}")
            ignored_set = {p.decode("utf-8") for p in ignored.stdout.split(b"\0") if p}
            pending = [path for path, rel in next_candidates if rel not in ignored_set]
        return repo

    def _inputs(self, repo):
        raw = _git(repo, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
        return sorted(set(p.decode("utf-8") for p in raw.split(b"\0") if p))

    def _source_fingerprint(self, repo):
        digest = hashlib.sha256()
        for args in (("symbolic-ref", "-q", "HEAD"), ("rev-parse", "--verify", "HEAD")):
            result = _git(repo, *args, check=False)
            digest.update(result.stdout)
        index = Path(_text(repo, "rev-parse", "--path-format=absolute", "--git-path", "index"))
        digest.update(index.read_bytes() if index.exists() else b"unborn-index")
        for name in self._inputs(repo):
            path = _safe_path(repo / name)
            if not path.is_relative_to(repo):
                raise WorkspaceError("Input escapes repository")
            digest.update(name.encode() + b"\0")
            digest.update(path.read_bytes() if path.is_file() else b"missing")
            if path.exists():
                digest.update(str(path.stat().st_mode).encode())
        return digest.hexdigest()

    def _snapshot(self, repo, parent=None):
        self._validate_repo(repo)
        self.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="index-", dir=self.root) as temporary:
            env = {"GIT_INDEX_FILE": str(Path(temporary) / "index")}
            _git(repo, "read-tree", "--empty", env=env)
            tracked = _tracked_modes(repo)
            items = []
            batch_names = []
            for name in self._inputs(repo):
                path = repo / name
                if not path.exists():
                    continue
                if not path.is_file() or _reparse(path):
                    raise WorkspaceError(f"Unsupported snapshot input: {path}")
                mode = ("100755" if path.stat().st_mode & 0o111 else "100644") if os.name != "nt" else tracked.get(name, "100644")
                items.append((name, path, mode))
                if "\n" not in name and "\r" not in name and not name.startswith('"'):
                    batch_names.append(name)
            batched_blobs = {}
            if batch_names:
                payload = "\n".join(batch_names).encode("utf-8") + b"\n"
                stdout = _git(repo, "hash-object", "-w", "--no-filters", "--stdin-paths", data=payload)
                oids = [line for line in stdout.splitlines() if line]
                if len(oids) != len(batch_names):
                    raise WorkspaceError("Unexpected git hash-object output count")
                batched_blobs = dict(zip(batch_names, oids))
            records = []
            for name, path, mode in items:
                blob = batched_blobs.get(name)
                if blob is None:
                    blob = _git(repo, "hash-object", "-w", "--stdin", data=path.read_bytes()).strip()
                records.append(mode.encode() + b" " + blob + b"\t" + name.encode() + b"\0")
            _git(repo, "update-index", "-z", "--index-info", data=b"".join(records), env=env)
            tree = _git(repo, "write-tree", env=env).decode().strip()
        args = ["commit-tree", tree]
        if parent:
            args.extend(("-p", parent))
        commit = _git(repo, *args, data=b"codex-flow managed snapshot\n").decode().strip()
        return tree, commit

    def _persist_workspace(self, path, workspace):
        data = asdict(workspace)
        for name in ("root", "repository"):
            data[name] = str(data[name])
        _dump(path, data)

    def _load(self, path):
        data = json.loads(path.read_text(encoding="utf-8"))
        for name in ("root", "repository"):
            data[name] = Path(data[name])
        data["excluded_inputs"] = tuple(data["excluded_inputs"])
        return Workspace(**data)

    def _checkout_bytes(self, workspace, commit):
        """Populate exact Git blob bytes without user filters or CRLF conversion."""
        root = workspace.root
        self._validate_repo(root)
        current = self._inputs(root)
        entries = []
        for row in _git(root, "ls-tree", "-rz", commit).split(b"\0"):
            if not row:
                continue
            meta, name = row.split(b"\t", 1)
            mode, kind, oid = meta.split()
            if kind != b"blob" or mode not in (b"100644", b"100755"):
                raise WorkspaceError("Checkpoint contains unsupported link/submodule inputs")
            path = _safe_path(root / name.decode())
            if not path.is_relative_to(root):
                raise WorkspaceError("Checkpoint escapes owned root")
            if path.exists() and str(path.relative_to(root)).replace("\\", "/") not in current:
                raise WorkspaceError(f"Restore would overwrite an ignored provisioning input: {path}")
            entries.append((path, mode, oid))
        for name in current:
            path = root / name
            if path.is_file():
                path.unlink()
        # Remove only empty directories left by tracked file/directory transitions.
        for current_dir, directories, files in os.walk(root, topdown=False):
            path = Path(current_dir)
            if path != root and not files and not directories:
                path.rmdir()
        _git(root, "read-tree", "--reset", commit)
        for path, mode, oid in entries:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_git(root, "cat-file", "blob", oid.decode()))
            if os.name != "nt":
                path.chmod(0o755 if mode == b"100755" else 0o644)

    def _materialize(self, workspace, state):
        root = _safe_path(workspace.root)
        if root.exists():
            if not (root / ".git").is_file():
                raise WorkspaceError(f"Refusing unowned existing workspace: {root}")
            actual = Path(_text(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
            expected = Path(_text(workspace.repository, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
            if actual != expected:
                raise WorkspaceError("Existing worktree belongs to another repository")
            if Path(_text(root, "rev-parse", "--show-toplevel")).resolve() != root:
                raise WorkspaceError("Existing directory is not a registered worktree root")
            if _text(root, "rev-parse", "HEAD") != (workspace.parent_integration_commit or workspace.baseline):
                raise WorkspaceError("Interrupted worker changed before registration; inspect manually")
            expected_files = {}
            commit = workspace.parent_integration_commit or workspace.baseline
            for row in _git(root, "ls-tree", "-rz", commit).split(b"\0"):
                if row:
                    meta, name = row.split(b"\t", 1)
                    expected_files[name.decode()] = meta.split()[2]
            for name in self._inputs(root):
                path = root / name
                if path.is_file() and (name not in expected_files or path.read_bytes() !=
                        _git(root, "cat-file", "blob", expected_files[name].decode())):
                    raise WorkspaceError("Interrupted worktree has unexpected edits; inspect manually")
            self._checkout_bytes(workspace, commit)
        else:
            root.parent.mkdir(parents=True, exist_ok=True)
            _git(workspace.repository, "worktree", "add", "--no-checkout", "--detach", str(root), workspace.parent_integration_commit or workspace.baseline)
            self._checkout_bytes(workspace, workspace.parent_integration_commit or workspace.baseline)
        self._persist_workspace(state, workspace)
        return workspace

    def capture_baseline(self, repo: Path, run_id: str) -> Workspace:
        run = self._run(run_id)
        checkout = self._checkout_run(run_id)
        repo = self._validate_repo(repo)
        if self.root.is_relative_to(repo) or repo.is_relative_to(self.root):
            raise WorkspaceError("Runtime root and source repository must be separate directories")
        if checkout.is_relative_to(repo) or repo.is_relative_to(checkout):
            raise WorkspaceError("Owned checkouts and source repository must be separate")
        with self._lock(repo):
            state = run / "integration.json"
            if state.exists():
                workspace = self._load(state)
                if workspace.repository != repo:
                    raise WorkspaceError("Run is already bound to another repository")
                self._owned(workspace)
                return workspace
            if self.checkout_root is not None:
                _dump(run / "checkout-layout.json", {"schema": 1, "checkout_root": str(self.checkout_root)})
            journal = run / "capture.json"
            if journal.exists():
                data = json.loads(journal.read_text())
                if data["repository"] != str(repo):
                    raise WorkspaceError("Capture journal belongs to another repository")
                baseline = data["baseline"]
                excluded = tuple(data["excluded"])
            else:
                before = self._source_fingerprint(repo)
                head = _git(repo, "rev-parse", "--verify", "HEAD", check=False)
                parent = head.stdout.decode().strip() if head.returncode == 0 else None
                _, baseline = self._snapshot(repo, parent)
                if before != self._source_fingerprint(repo):
                    raise SourceChanged("Source changed during capture; retry with a quiescent checkout")
                excluded = tuple(p.decode() for p in _git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z").split(b"\0") if p)
                _dump(journal, {"repository": str(repo), "baseline": baseline, "excluded": excluded,
                                "source_fingerprint": before})
            ref = f"refs/codex-flow/{run_id}/baseline"
            existing = _git(repo, "rev-parse", "--verify", ref, check=False)
            if existing.returncode == 0 and existing.stdout.decode().strip() != baseline:
                raise WorkspaceError("Managed baseline ref has conflicting ownership")
            _git(repo, "update-ref", ref, baseline)
            identity = hashlib.sha256(str(Path(_text(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()).encode()).hexdigest()
            workspace = Workspace(checkout / "integration", repo, identity, run_id, baseline, ref, None, None,
                                  excluded_inputs=excluded)
            return self._materialize(workspace, state)

    def create_worker(self, run_id: str, task, integration_head: str) -> Workspace:
        run = self._run(run_id)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", task.id) or task.id in (".", ".."):
            raise WorkspaceError("Invalid task identifier")
        baseline = self._load(run / "integration.json")
        with self._lock(baseline.repository):
            self._owned(baseline)
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", integration_head):
                raise WorkspaceError("integration_head must be an exact commit ID")
            resolved = _text(baseline.repository, "rev-parse", "--verify", integration_head + "^{commit}")
            if resolved != integration_head:
                raise WorkspaceError("integration_head is not an exact commit")
            if _git(baseline.repository, "merge-base", "--is-ancestor", baseline.baseline, integration_head, check=False).returncode:
                raise WorkspaceError("Worker head is not descended from this run baseline")
            state = run / ("worker-" + task.id + ".json")
            if state.exists():
                workspace = self._load(state)
                if workspace.parent_integration_commit != integration_head:
                    raise WorkspaceError("Worker already belongs to a different dependency head")
                self._owned(workspace)
                return workspace
            workspace = Workspace(self._checkout_run(run_id) / "workers" / task.id, baseline.repository, baseline.repository_identity,
                                  run_id, baseline.baseline, f"refs/codex-flow/{run_id}/workers/{task.id}", task.id,
                                  integration_head, excluded_inputs=baseline.excluded_inputs)
            journal = run / ("worker-" + task.id + ".pending.json")
            if journal.exists() and self._load(journal) != workspace:
                raise WorkspaceError("Worker journal has a different dependency head")
            self._persist_workspace(journal, workspace)
            existing = _git(workspace.repository, "rev-parse", "--verify", workspace.ref, check=False)
            if existing.returncode == 0 and existing.stdout.decode().strip() != integration_head:
                raise WorkspaceError("Managed worker ref has conflicting ownership")
            _git(workspace.repository, "update-ref", workspace.ref, integration_head)
            return self._materialize(workspace, state)

    def _owned(self, workspace, *, worker=False):
        run = self._run(workspace.run_id)
        if workspace.worker_task and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", workspace.worker_task):
            raise WorkspaceError("Invalid workspace task identity")
        checkout = self._checkout_run(workspace.run_id)
        expected = checkout / "workers" / workspace.worker_task if workspace.worker_task else checkout / "integration"
        if _safe_path(workspace.root) != expected:
            raise WorkspaceError("Operation requires an identity-checked owned workspace")
        state = run / ("worker-" + workspace.worker_task + ".json" if workspace.worker_task else "integration.json")
        if not state.exists() or self._load(state) != workspace:
            raise WorkspaceError("Workspace ownership record does not match")
        if worker and not workspace.worker_task:
            raise WorkspaceError("Restore is restricted to owned worker workspaces")
        rev_lines = _text(
            workspace.root,
            "rev-parse",
            "--path-format=absolute",
            "--show-toplevel",
            "--git-dir",
            "--git-common-dir",
        ).splitlines()
        if len(rev_lines) != 3:
            raise WorkspaceError("Unexpected rev-parse output for workspace")
        toplevel, gitdir, common = (Path(p).resolve() for p in rev_lines)
        if toplevel != expected:
            raise WorkspaceError("Owned directory is not a worktree root")
        if not gitdir.is_relative_to(common / "worktrees"):
            raise WorkspaceError("Operation requires a managed linked worktree")
        if hashlib.sha256(str(common).encode()).hexdigest() != workspace.repository_identity:
            raise WorkspaceError("Workspace repository identity changed")
        return run

    def fingerprint(self, workspace: Workspace) -> str:
        with self._lock(workspace.repository):
            self._owned(workspace)
            before = self._source_fingerprint(workspace.root)
            self._validate_repo(workspace.root)
            tree = _git_tree_hash(workspace.root, self._inputs(workspace.root), _tracked_modes(workspace.root))
            if before != self._source_fingerprint(workspace.root):
                raise SourceChanged("Worker changed while fingerprinting")
            return tree

    def checkpoint(self, workspace: Workspace, label: str) -> str:
        if not isinstance(label, str) or not label.strip() or len(label) > 200:
            raise WorkspaceError("Checkpoint label must contain 1 to 200 characters")
        with self._lock(workspace.repository):
            run = self._owned(workspace)
            before = self._source_fingerprint(workspace.root)
            _, commit = self._snapshot(workspace.root, _text(workspace.root, "rev-parse", "HEAD"))
            if before != self._source_fingerprint(workspace.root):
                raise SourceChanged("Worker changed during checkpoint")
            # A checkpoint belongs to one worker even when two trees/parents match.
            tree = _text(workspace.repository, "rev-parse", commit + "^{tree}")
            commit = _git(workspace.repository, "commit-tree", tree, "-p", commit,
                          data=("checkpoint " + uuid4().hex + " " + label + "\n").encode()).decode().strip()
            record = {"root": str(workspace.root), "label": label, "commit": commit}
            _dump(run / "checkpoints" / (commit + ".json"), record)
            _git(workspace.repository, "update-ref", f"refs/codex-flow/{workspace.run_id}/checkpoints/{commit}", commit)
            return commit

    def restore(self, workspace: Workspace, checkpoint_id: str) -> None:
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", checkpoint_id):
            raise WorkspaceError("Invalid checkpoint ID")
        with self._lock(workspace.repository):
            run = self._owned(workspace, worker=True)
            path = run / "checkpoints" / (checkpoint_id + ".json")
            if not path.exists() or json.loads(path.read_text())["root"] != str(workspace.root):
                raise WorkspaceError("Checkpoint does not belong to this worker")
            before = self._source_fingerprint(workspace.root)
            _, archive = self._snapshot(workspace.root, _text(workspace.root, "rev-parse", "HEAD"))
            if before != self._source_fingerprint(workspace.root):
                raise SourceChanged("Worker changed before restore")
            _dump(run / "archives" / (uuid4().hex + ".json"), {"commit": archive, "root": str(workspace.root)})
            _git(workspace.repository, "update-ref", f"refs/codex-flow/{workspace.run_id}/archives/{archive}", archive)
            self._checkout_bytes(workspace, checkpoint_id)
            _git(workspace.root, "update-ref", "HEAD", checkpoint_id)

    def export_patch(self, workspace: Workspace, target: Path) -> None:
        with self._lock(workspace.repository):
            self._owned(workspace)
            target = _safe_path(target)
            if target.is_relative_to(workspace.repository) or target.is_relative_to(workspace.root):
                raise WorkspaceError("Export patch outside source and candidate checkout")
            before = self._source_fingerprint(workspace.root)
            _, commit = self._snapshot(workspace.root)
            data = _git(workspace.repository, "diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index", workspace.baseline, commit, "--")
            if before != self._source_fingerprint(workspace.root):
                raise SourceChanged("Worker changed during export")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


# Lazy default: importing never creates or accesses the user runtime directory.
def _default():
    return WorkspaceManager(Path(os.environ.get("CODEX_FLOW_RUNTIME_ROOT", str(Path.home() / ".codex-flow" / "state"))),
                            checkout_root=Path.home() / ".codex-flow" / "worktrees")


def capture_baseline(repo: Path, run_id: str) -> Workspace:
    return _default().capture_baseline(repo, run_id)


def create_worker(run_id: str, task, integration_head: str) -> Workspace:
    return _default().create_worker(run_id, task, integration_head)


def fingerprint(workspace: Workspace) -> str:
    return _default().fingerprint(workspace)


def checkpoint(workspace: Workspace, label: str) -> str:
    return _default().checkpoint(workspace, label)


def restore(workspace: Workspace, checkpoint_id: str) -> None:
    _default().restore(workspace, checkpoint_id)


def export_patch(workspace: Workspace, target: Path) -> None:
    _default().export_patch(workspace, target)
