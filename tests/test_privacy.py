import os
from pathlib import Path
import tempfile
import unittest

import _support
from codex_flow.privacy import ensure_private_root


class PrivacyTest(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_existing_unmanaged_root_and_hard_link_are_refused(self):
        ordinary = self.parent / "ordinary"
        ordinary.mkdir()
        with self.assertRaises(OSError):
            ensure_private_root(ordinary)
        self.assertEqual(list(ordinary.iterdir()), [])
        private = self.parent / "private"
        ensure_private_root(private)
        ensure_private_root(private)
        data = self.parent / "public.db"
        data.write_bytes(b"public bytes")
        os.link(data, private / "store.db")
        from codex_flow.store import Store
        with self.assertRaises(OSError):
            Store(private / "store.db")
        self.assertEqual(data.read_bytes(), b"public bytes")
