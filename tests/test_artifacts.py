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

    def test_reference_detects_corruption_and_registry_does_not_infer_success(self):
        from codex_flow.store import Store
        from test_store import config
        store = Store(self.root / 'store.db')
        run = store.create_run(config(self.root), 'request')
        artifacts = self.root / 'artifacts'
        reference = write_artifact(artifacts, 'accepted', b'evidence')
        store.record_artifact(run.run_id, reference)
        write_artifact(artifacts, 'unaccepted', b'orphan')
        self.assertEqual(store.reconcile_artifacts(run.run_id), ('unaccepted',))
        self.assertEqual(store.read_run(run.run_id).events, ())
        (artifacts / 'accepted').write_bytes(b'corrupted')
        with self.assertRaises(OSError): store.reconcile_artifacts(run.run_id)
        store.check_integrity()
