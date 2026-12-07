from pathlib import Path
import unittest

import _support  # noqa: F401
from codex_flow.gemini_advisor import VERIFIED_GEMINI_MODELS
from codex_flow.ui_dialogs import ModelDialog
from test_model_settings import _ModelDialogHarness, _default_roles
from textual.widgets import Button, OptionList, Select, Static


class GeminiModelSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_gemini_settings_visible_and_separate_from_codex_across_sizes(self):
        repo = Path("D:/mock-repo")
        catalog = (("chat-init", "medium"), ("codex-alt", "high"))
        for size in ((100, 34), (60, 24)):
            with self.subTest(size=size):
                dialog = ModelDialog(
                    repo,
                    _default_roles(),
                    ("chat-init", "medium"),
                    load_catalog=lambda _repo: (catalog, None),
                    hybrid={
                        "gemini_assistance": True,
                        "gemini_model": "gemini-4-hydrogen-medium",
                    },
                )
                app = _ModelDialogHarness(dialog)
                async with app.run_test(size=size) as pilot:
                    await app.workers.wait_for_complete()
                    await pilot.pause()

                    gemini_group = dialog.query_one("#gemini-settings")
                    gemini_status = dialog.query_one("#gemini-status", Static)
                    gemini_select = dialog.query_one("#gemini-model", Select)
                    codex_picker = dialog.query_one("#model-picker", Select)

                    self.assertTrue(gemini_group.display)
                    self.assertGreater(gemini_group.region.height, 0)
                    self.assertLess(
                        gemini_group.region.y,
                        dialog.query_one("#model-layout").region.y,
                    )
                    self.assertTrue(gemini_status.display)
                    self.assertTrue(gemini_select.display)
                    self.assertIn("On", str(gemini_status.render()))
                    self.assertEqual(gemini_select.value, "gemini-4-hydrogen-medium")

                    gemini_values = {
                        option[1] for option in gemini_select._options if option[1] is not None
                    }
                    codex_values = {
                        option[1] for option in codex_picker._options if option[1]
                    }
                    self.assertEqual(gemini_values, set(VERIFIED_GEMINI_MODELS))
                    self.assertTrue(gemini_values.isdisjoint(codex_values))
                    self.assertEqual(codex_values, {"chat-init", "codex-alt"})

                    for button in dialog.query(Button):
                        self.assertNotIn("agy", (button.id or "").lower())
                        self.assertNotIn("agy", str(button.label).lower())

    async def test_editing_gemini_model_preserves_draft_across_stages_and_tiers_and_applies(self):
        repo = Path("D:/mock-repo")
        dialog = ModelDialog(
            repo,
            _default_roles(),
            ("chat-init", "medium"),
            load_catalog=lambda _repo: ((("chat-init", "medium"),), None),
            hybrid={
                "gemini_assistance": True,
                "gemini_model": "gemini-4-hydrogen-medium",
            },
        )
        app = _ModelDialogHarness(dialog)
        async with app.run_test(size=(100, 34)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            gemini_select = dialog.query_one("#gemini-model", Select)
            gemini_select.value = "gemini-4-hydrogen-low"
            await pilot.pause()

            stages = dialog.query_one("#model-role", OptionList)
            stages.highlighted = 3  # implementation
            await pilot.pause()
            self.assertEqual(gemini_select.value, "gemini-4-hydrogen-low")

            dialog.query_one("#model-tier", Select).value = "strong"
            await pilot.pause()
            self.assertEqual(gemini_select.value, "gemini-4-hydrogen-low")

            stages.highlighted = 2  # planning
            await pilot.pause()
            self.assertEqual(gemini_select.value, "gemini-4-hydrogen-low")

            stages.highlighted = 0  # conversation
            await pilot.pause()
            self.assertEqual(gemini_select.value, "gemini-4-hydrogen-low")

            self.assertTrue(await pilot.click("#apply-model"))
            await pilot.pause()

            self.assertEqual(len(app.results), 1)
            payload = app.results[0]
            self.assertEqual(payload["action"], "model")
            self.assertEqual(payload["changes"], [])
            self.assertEqual(
                payload["hybrid"],
                {
                    "gemini_assistance": True,
                    "gemini_model": "gemini-4-hydrogen-low",
                },
            )

    async def test_unchanged_hybrid_produces_none_payload(self):
        repo = Path("D:/mock-repo")
        dialog = ModelDialog(
            repo,
            _default_roles(),
            ("chat-init", "medium"),
            load_catalog=lambda _repo: ((("chat-init", "medium"),), None),
            hybrid={
                "gemini_assistance": True,
                "gemini_model": "gemini-4-hydrogen-medium",
            },
        )
        app = _ModelDialogHarness(dialog)
        async with app.run_test(size=(100, 34)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            stages = dialog.query_one("#model-role", OptionList)
            stages.highlighted = 3
            await pilot.pause()
            stages.highlighted = 0
            await pilot.pause()

            self.assertTrue(await pilot.click("#apply-model"))
            await pilot.pause()
            self.assertEqual(app.results, [None])
