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

    def test_reparse_ancestors_and_untrusted_children_are_refused(self):
        from _winapi import CreateJunction
        from codex_flow.store import Store
        target = self.parent / 'target'
        target.mkdir()
        junction = self.parent / 'junction'
        CreateJunction(str(target), str(junction))
        for path in (junction, junction / 'private'):
            with self.assertRaises(OSError): ensure_private_root(path)
        self.assertEqual(list(target.iterdir()), [])
        private = self.parent / 'private'
        ensure_private_root(private)
        public = self.parent / 'public'
        public.write_bytes(b'untrusted')
        public.rename(private / 'store.db')
        with self.assertRaises(OSError): Store(private / 'store.db')

    def test_child_acls_are_private_and_parent_acl_unchanged(self):
        import ctypes as C
        from ctypes import wintypes as W
        from codex_flow import privacy as p
        from codex_flow.store import Store
        convert = p._function(p._security, 'ConvertSecurityDescriptorToStringSecurityDescriptorW', W.BOOL,
                              W.LPVOID, W.DWORD, W.DWORD, p._ptr, p._dword)
        def descriptor(path):
            with p._open_checked(path, directory=True) as handle:
                value, output = W.LPVOID(), W.LPVOID()
                status = p._security_info(handle, 1, 5, None, None, None, None, C.byref(value))
                if status: raise C.WinError(status)
                try:
                    p._check(convert(value, 1, 5, C.byref(output), None))
                    try: return C.wstring_at(output)
                    finally: p._free(output)
                finally: p._free(value)
        before = descriptor(self.parent)
        root = self.parent / 'private'
        store = Store(root / 'store.db')
        with store._connection() as conn:
            conn.execute('CREATE TABLE acl_fixture(value)')
            conn.execute('INSERT INTO acl_fixture VALUES (1)')
            user = p._user_sid()
            for name in ('store.db', 'store.db-wal', 'store.db-shm', '.schema.lock', '.database.lock'):
                with p.managed_file(root / name, user): pass
        self.assertEqual(before, descriptor(self.parent))

    def test_dangling_database_and_sidecar_symlinks_never_create_outside_targets(self):
        from codex_flow.store import Store
        private = self.parent / 'private'
        ensure_private_root(private)
        target = self.parent / 'outside.db'
        link = private / 'store.db'
        try:
            os.symlink(target, link)
        except OSError as error:
            if getattr(error, 'winerror', None) == 1314:
                self.skipTest('Windows symlink privilege unavailable')
            raise
        with self.assertRaises(OSError): Store(link)
        self.assertFalse(target.exists())
        link.unlink()
        store = Store(link)
        sidecar = private / 'store.db-wal'
        os.symlink(target, sidecar)
        with self.assertRaises(OSError): store.read_run('00000000-0000-0000-0000-000000000000')
        self.assertFalse(target.exists())
        sidecar.unlink()
