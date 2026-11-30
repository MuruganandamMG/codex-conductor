import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4
from unittest.mock import patch

import _support
from support.repos import git, repository
from codex_flow.workspace import WorkspaceManager, WorkspaceError, SourceChanged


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


if __name__ == "__main__":
    unittest.main()
