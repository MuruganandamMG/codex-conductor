import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4
from unittest.mock import patch

import _support
from support.repos import git, repository
import codex_flow.workspace as workspace_mod
from codex_flow.workspace import WorkspaceManager, WorkspaceError, SourceChanged, _text


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = repository(self.tmp / "source")
        self.manager = WorkspaceManager(self.tmp / "runtime")
        self.run = str(uuid4())

    def source_state(self):
        return (git(self.repo, "status", "--porcelain=v1", "-z"),
                (self.repo / ".git/index").read_bytes(),
                git(self.repo, "symbolic-ref", "HEAD"),
                {str(p.relative_to(self.repo)): p.read_bytes() for p in self.repo.rglob("*")
                 if p.is_file() and ".git" not in p.relative_to(self.repo).parts})

    def test_dirty_capture_preserves_source_and_ignores_secrets(self):
        (self.repo / "file.txt").write_bytes(b"staged\n")
        git(self.repo, "add", "file.txt")
        (self.repo / "file.txt").write_bytes(b"unstaged\n")
        (self.repo / "remove.txt").unlink()
        (self.repo / "renamed.txt").write_bytes(b"renamed\n")
        git(self.repo, "add", "remove.txt", "renamed.txt")
        (self.repo / "space name.bin").write_bytes(bytes(range(256)))
        (self.repo / "secret.env").write_bytes(b"private")
        before = self.source_state()
        workspace = self.manager.capture_baseline(self.repo, self.run)
        self.assertEqual(before, self.source_state())
        self.assertEqual((workspace.root / "file.txt").read_bytes(), b"unstaged\n")
        self.assertFalse((workspace.root / "remove.txt").exists())
        self.assertFalse((workspace.root / "secret.env").exists())
        self.assertIn("secret.env", workspace.excluded_inputs)
        self.assertEqual((workspace.root / "space name.bin").read_bytes(), bytes(range(256)))
        self.assertEqual(workspace, self.manager.capture_baseline(self.repo, self.run))

    def test_unborn_and_exact_worker_heads_and_restore_archive(self):
        unborn = repository(self.tmp / "unborn", unborn=True)
        baseline = self.manager.capture_baseline(unborn, self.run)
        one = self.manager.create_worker(self.run, SimpleNamespace(id="one"), baseline.baseline)
        (one.root / "file.txt").write_bytes(b"candidate\n")
        checkpoint = self.manager.checkpoint(one, "candidate")
        two = self.manager.create_worker(self.run, SimpleNamespace(id="two"), checkpoint)
        self.assertEqual(git(two.root, "rev-parse", "HEAD").decode().strip(), checkpoint)
        (one.root / "extra.bin").write_bytes(b"\x00\xff")
        changed = self.manager.fingerprint(one)
        self.manager.restore(one, checkpoint)
        self.assertFalse((one.root / "extra.bin").exists())
        self.assertNotEqual(changed, self.manager.fingerprint(one))
        self.assertTrue(list((self.manager.root / "runs" / self.run / "archives").glob("*.json")))
        with self.assertRaises(WorkspaceError):
            self.manager.restore(baseline, checkpoint)

    def test_binary_patch_replays_candidate(self):
        baseline = self.manager.capture_baseline(self.repo, self.run)
        worker = self.manager.create_worker(self.run, SimpleNamespace(id="binary"), baseline.baseline)
        (worker.root / "binary.dat").write_bytes(bytes(range(256)))
        (worker.root / "file.txt").unlink()
        patch_path = self.tmp / "candidate.patch"
        self.manager.export_patch(worker, patch_path)
        replay = self.manager.create_worker(self.run, SimpleNamespace(id="replay"), baseline.baseline)
        git(replay.root, "apply", "--binary", str(patch_path))
        self.assertEqual(self.manager.fingerprint(worker), self.manager.fingerprint(replay))

    def test_source_race_rejected_and_source_index_unchanged(self):
        index = (self.repo / ".git/index").read_bytes()
        original = self.manager._snapshot
        def racing(repo, parent=None):
            result = original(repo, parent)
            (repo / "file.txt").write_bytes(b"concurrent edit\n")
            return result
        with patch.object(self.manager, "_snapshot", side_effect=racing):
            with self.assertRaises(SourceChanged):
                self.manager.capture_baseline(self.repo, self.run)
        self.assertEqual(index, (self.repo / ".git/index").read_bytes())
        self.assertEqual((self.repo / "file.txt").read_bytes(), b"concurrent edit\n")

    def test_crash_reconciliation_and_ownership_rejection(self):
        original = self.manager._persist_workspace
        with patch.object(self.manager, "_persist_workspace", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.manager.capture_baseline(self.repo, self.run)
        with patch.object(self.manager, "_persist_workspace", wraps=original):
            baseline = self.manager.capture_baseline(self.repo, self.run)
        self.assertTrue(baseline.root.is_dir())
        from dataclasses import replace
        with self.assertRaises(WorkspaceError):
            self.manager.fingerprint(replace(baseline, root=self.repo))

    def test_distinct_checkpoint_ownership_and_changed_dependency_rejected(self):
        baseline = self.manager.capture_baseline(self.repo, self.run)
        one = self.manager.create_worker(self.run, SimpleNamespace(id="one"), baseline.baseline)
        two = self.manager.create_worker(self.run, SimpleNamespace(id="two"), baseline.baseline)
        first = self.manager.checkpoint(one, "same")
        second = self.manager.checkpoint(two, "same")
        self.assertNotEqual(first, second)
        with self.assertRaises(WorkspaceError):
            self.manager.restore(two, first)
        with self.assertRaises(WorkspaceError):
            self.manager.create_worker(self.run, SimpleNamespace(id="one"), first)
        (one.root / "secret.env").write_bytes(b"preserve ignored")
        self.manager.restore(one, first)
        self.assertEqual((one.root / "secret.env").read_bytes(), b"preserve ignored")

    def test_junction_outside_root_rejected_without_reading_target(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_bytes(b"outside-private")
        link = self.repo / "escape"
        import os
        import subprocess
        if os.name == "nt":
            result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                                    capture_output=True)
            if result.returncode:
                self.skipTest("junction creation unavailable")
        else:
            link.symlink_to(outside, target_is_directory=True)
        self.addCleanup(lambda: link.rmdir() if os.name == "nt" else link.unlink())
        with self.assertRaisesRegex(WorkspaceError, "junction|outside-root"):
            self.manager.capture_baseline(self.repo, self.run)
        self.assertEqual((outside / "secret.txt").read_bytes(), b"outside-private")

    def test_worker_materialization_crash_reconciles_exact_bytes(self):
        baseline = self.manager.capture_baseline(self.repo, self.run)
        original = self.manager._checkout_bytes
        with patch.object(self.manager, "_checkout_bytes", side_effect=RuntimeError("crash")):
            with self.assertRaises(RuntimeError):
                self.manager.create_worker(self.run, SimpleNamespace(id="crash"), baseline.baseline)
        worker = self.manager.create_worker(self.run, SimpleNamespace(id="crash"), baseline.baseline)
        self.assertEqual((worker.root / "file.txt").read_bytes(), b"original\n")

    def test_runtime_inside_source_and_foreign_commit_rejected(self):
        with self.assertRaisesRegex(WorkspaceError, "separate"):
            WorkspaceManager(self.repo / "runtime").capture_baseline(self.repo, self.run)
        baseline = self.manager.capture_baseline(self.repo, self.run)
        original_head = git(self.repo, "rev-parse", "HEAD").decode().strip()
        with self.assertRaisesRegex(WorkspaceError, "descended"):
            self.manager.create_worker(self.run, SimpleNamespace(id="foreign"), original_head)

    def test_nested_repo_and_gitlink_rejected(self):
        repository(self.repo / "nested")
        with self.assertRaisesRegex(WorkspaceError, "nested"):
            self.manager.capture_baseline(self.repo, self.run)
        # A staged gitlink is sufficient to detect a submodule even without checkout.
        other = repository(self.tmp / "other")
        head = git(other, "rev-parse", "HEAD").decode().strip()
        git(other, "update-index", "--add", "--cacheinfo", "160000," + head + ",sub")
        with self.assertRaisesRegex(WorkspaceError, "submodule"):
            self.manager.capture_baseline(other, str(uuid4()))

    def test_fingerprint_matches_git_write_tree_across_nested_and_edge_names(self):
        baseline = self.manager.capture_baseline(self.repo, self.run)
        worker = self.manager.create_worker(self.run, SimpleNamespace(id="tree-order"), baseline.baseline)
        (worker.root / ".gitignore").write_text("secret.env\nignored_dir/\n", encoding="utf-8")
        (worker.root / "a").write_bytes(b"file-a\n")
        (worker.root / "a-").mkdir()
        (worker.root / "a-" / "f.txt").write_bytes(b"dir-a-dash\n")
        (worker.root / "a-a").write_bytes(b"file-a-a\n")
        (worker.root / "a-b").mkdir()
        (worker.root / "a-b" / "f.txt").write_bytes(b"dir-a-b\n")
        (worker.root / "a0").write_bytes(b"file-a0\n")
        (worker.root / "b").mkdir()
        (worker.root / "b" / "x.txt").write_bytes(b"dir-b\n")
        (worker.root / "sub" / "deep").mkdir(parents=True)
        (worker.root / "sub" / "deep" / "bin.dat").write_bytes(bytes(range(256)))
        (worker.root / "ignored_dir").mkdir()
        (worker.root / "ignored_dir" / "nested.txt").write_bytes(b"ignored")
        (worker.root / "secret.env").write_bytes(b"secret")

        commit = self.manager.checkpoint(worker, "nested-edge-names")
        self.assertEqual(
            self.manager.fingerprint(worker),
            _text(worker.repository, "rev-parse", commit + "^{tree}"),
        )

        # Empty worktree matches Git's empty tree SHA-1.
        empty_repo = self.tmp / "empty-src"
        empty_repo.mkdir()
        git(empty_repo, "init", "-q")
        empty_baseline = self.manager.capture_baseline(empty_repo, str(uuid4()))
        empty_worker = self.manager.create_worker(empty_baseline.run_id, SimpleNamespace(id="empty"), empty_baseline.baseline)
        self.assertEqual(
            self.manager.fingerprint(empty_worker),
            "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
        )

    def test_fingerprint_avoids_git_object_writes_and_per_file_hash_object(self):
        baseline = self.manager.capture_baseline(self.repo, self.run)
        worker = self.manager.create_worker(self.run, SimpleNamespace(id="no-writes"), baseline.baseline)
        (worker.root / "extra.txt").write_bytes(b"hello\n")

        seen_subcommands = []
        original_git = workspace_mod._git

        def spy_git(repo, *args, **kwargs):
            if args:
                seen_subcommands.append(args[0])
            return original_git(repo, *args, **kwargs)

        with patch.object(workspace_mod, "_git", side_effect=spy_git):
            tree = self.manager.fingerprint(worker)

        self.assertEqual(len(tree), 40)
        self.assertNotIn("hash-object", seen_subcommands)
        self.assertNotIn("write-tree", seen_subcommands)
        self.assertNotIn("commit-tree", seen_subcommands)


if __name__ == "__main__":
    unittest.main()
