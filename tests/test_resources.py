import asyncio
from pathlib import Path
import tempfile
import unittest

import _support
from codex_flow.locks import LockBusy
from codex_flow.privacy import ensure_private_root
from codex_flow.resources import acquire_model_slot, acquire_resources, close_subscription_gate, quarantine_model_slot, reconcile_model_slot, reopen_subscription_gate, subscription_gate_reason


class ResourceTest(unittest.TestCase):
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
