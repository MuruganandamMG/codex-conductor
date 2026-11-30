from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

import _support
from codex_flow.artifacts import reconcile_artifacts, write_artifact


class ArtifactsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private"

    def test_immutable_publish_and_reconciliation(self):
        reference = write_artifact(self.root, "log", b"evidence")
        self.assertIn(sha256(b"evidence").hexdigest(), reference)
        self.assertEqual(write_artifact(self.root, "log", b"evidence"), reference)
        with self.assertRaises(FileExistsError):
            write_artifact(self.root, "log", b"modified evidence")
        self.assertEqual(reconcile_artifacts(self.root, [reference]), ())
        self.assertEqual(reconcile_artifacts(self.root, []), ("log",))
        (self.root / "log").unlink()
        with self.assertRaises(OSError):
            reconcile_artifacts(self.root, [reference])

    def test_unsafe_names(self):
        for name in ("../escape", "C:/escape", "a:b", "NUL.txt", "name.", "a\\b"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                write_artifact(self.root, name, b"evidence")
