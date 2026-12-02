import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

import _support
from codex_flow.locks import LockBusy
from codex_flow.privacy import ensure_private_root
from codex_flow.resources import acquire_model_slot, acquire_resources, close_subscription_gate, quarantine_model_slot, reconcile_model_slot, reopen_subscription_gate, subscription_gate_reason
from unittest.mock import patch


class ResourceTest(unittest.TestCase):
    def test_quarantine_recovery_requires_positive_job_proof_and_free_lease(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / 'private'
        ensure_private_root(root)
        quarantine_model_slot(0,1234,5678,root=root)
        async def scenario():
            with patch('codex_flow.resources._recorded_worker_stopped',return_value=False):
                with self.assertRaises(LockBusy):
                    async with acquire_model_slot('unverified',root=root,capacity=1): pass
            with patch('codex_flow.resources._recorded_worker_stopped',return_value=True) as proof:
                async with acquire_model_slot('recovered',root=root,capacity=1) as slot:
                    self.assertEqual(slot,0)
                    proof.assert_called_once_with(root,1234,5678)
                    with self.assertRaises(LockBusy):
                        async with acquire_model_slot('concurrent',root=root,capacity=1): pass
        asyncio.run(scenario())

    def test_exclusive_resource_and_gate_survive_reopen(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private"
        ensure_private_root(root)
        async def scenario():
            async with acquire_resources(("browser",), "one", root=root):
                with self.assertRaises(LockBusy):
                    async with acquire_resources(("browser",), "two", root=root, timeout_s=0):
                        pass
            async with acquire_model_slot("one", root=root, capacity=2) as first:
                async with acquire_model_slot("two", root=root, capacity=2) as second:
                    self.assertNotEqual(first, second)
                    with self.assertRaises(LockBusy):
                        async with acquire_model_slot("three", root=root, capacity=2):
                            pass
        asyncio.run(scenario())
        close_subscription_gate("quota", root=root)
        self.assertEqual(subscription_gate_reason(root=root), "quota")
        with self.assertRaises(PermissionError):
            reopen_subscription_gate(root=root)
        reopen_subscription_gate(root=root, probe_confirmed=True)
        self.assertIsNone(subscription_gate_reason(root=root))
        quarantine_model_slot(0, 1234, 5678, root=root)
        with self.assertRaises(PermissionError):
            reconcile_model_slot(0, root=root, confirmed_stopped=lambda pid, created: False)
        async def quarantine_scenario():
            async with acquire_model_slot("another", root=root, capacity=2) as slot:
                self.assertEqual(slot, 1)
        asyncio.run(quarantine_scenario())
        reconcile_model_slot(0, root=root, confirmed_stopped=lambda pid, created: (pid, created) == (1234, 5678))

    @unittest.skipUnless(os.name == "nt", "requires Windows job objects")
    def test_controller_kill_keeps_live_tree_slot_quarantined(self):
        from ctypes import wintypes as W
        from codex_flow import windows_job as win
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private"
        ensure_private_root(root)
        fixture = Path(__file__).with_name("fixtures") / "fake_codex.py"
        helper = Path(__file__).with_name("fixtures") / "scheduler_controller.py"
        controller = subprocess.Popen([sys.executable, str(helper), str(root), str(fixture)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
        open_process = win._function("OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        handles = []
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                if all((root / name).exists() for name in ("spawned.json", "parent", "child", "grandchild")):
                    break
                if controller.poll() is not None:
                    self.fail(controller.stderr.read().decode(errors="replace"))
                time.sleep(0.02)
            else:
                self.fail("Controller tree did not start")
            identity = json.loads((root / "spawned.json").read_text(encoding="utf-8"))
            for name in ("parent", "child", "grandchild"):
                pid = int((root / name).read_text())
                handle = open_process(0x100000 | 0x1000, False, pid)
                self.assertTrue(handle)
                handles.append(handle)
            controller.kill()
            controller.wait(timeout=5)
            async def second_controller():
                with self.assertRaises(LockBusy):
                    async with acquire_model_slot("second-controller", root=root, capacity=1):
                        pass
            asyncio.run(second_controller())
            self.assertEqual([win._wait(handle, 5000) for handle in handles], [0, 0, 0])
            reconcile_model_slot(identity["slot"], root=root,
                                 confirmed_stopped=lambda pid, created: (pid, created) ==
                                 (identity["pid"], identity["creation_filetime"]) and
                                 all(win._wait(handle, 0) == 0 for handle in handles))
            async def recovered():
                async with acquire_model_slot("second-controller", root=root, capacity=1):
                    pass
            asyncio.run(recovered())
        finally:
            if controller.poll() is None:
                controller.kill()
            controller.wait(timeout=5)
            controller.stderr.close()
            for handle in handles:
                win._close(handle)

    def test_quota_gate_from_other_controller_blocks_admission(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "private"
        ensure_private_root(root)
        helper = Path(__file__).with_name("fixtures") / "scheduler_controller.py"
        subprocess.run([sys.executable, str(helper), str(root), "close-gate"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.assertEqual(subscription_gate_reason(root=root), "quota")
        async def denied():
            with self.assertRaises(PermissionError):
                async with acquire_model_slot("another-controller", root=root, capacity=1):
                    pass
        asyncio.run(denied())
