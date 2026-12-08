import asyncio
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import _support  # noqa: F401
from codex_flow.tui import HistoryInput
from codex_flow.contracts import ModelCandidate, RoleConfig
from codex_flow.ui_dialogs import ModelDialog
from textual.app import App
from textual.widgets import Input, OptionList, Select, Static


def _default_roles():
    return {
        "exploration": RoleConfig(
            normal=(ModelCandidate("explore-norm", "low"),),
            strong=(ModelCandidate("explore-strong", "medium"),),
        ),
        "planning": RoleConfig(
            normal=(ModelCandidate("plan-norm", "medium"),),
            strong=(ModelCandidate("plan-strong", "high"),),
        ),
        "implementation": RoleConfig(
            normal=(ModelCandidate("impl-init-norm", "medium"),),
            strong=(ModelCandidate("impl-init-strong", "high"),),
        ),
        "repair": RoleConfig(
            normal=(ModelCandidate("repair-norm", "medium"),),
            strong=(ModelCandidate("repair-strong", "high"),),
        ),
        "review": RoleConfig(
            normal=(ModelCandidate("review-norm", "medium"),),
            strong=(ModelCandidate("review-init-strong", "high"),),
        ),
    }


class _ModelDialogHarness(App):
    def __init__(self, dialog):
        super().__init__()
        self._dialog = dialog
        self.results = []

    def on_mount(self):
        self.push_screen(self._dialog, self.results.append)


class ModelDialogTests(unittest.IsolatedAsyncioTestCase):
    async def test_save_defaults_includes_current_settings_and_preserves_fallbacks(self):
        roles = _default_roles()
        roles['review'] = RoleConfig(normal=(ModelCandidate('review-a', 'medium'), ModelCandidate('review-b', 'medium')))
        dialog = ModelDialog(Path('D:/mock-repo'), roles, ('chat-init', 'medium'),
                             load_catalog=lambda _repo: ((), None))
        app = _ModelDialogHarness(dialog)
        async with app.run_test(size=(80, 30)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertTrue(await pilot.click('#save-model-default'))
            await pilot.pause()
            result, = app.results
            self.assertTrue(result['save_default'])
            review = next(item for item in result['changes'] if item['role'] == 'review')
            self.assertEqual([item['model'] for item in review['pool']], ['review-a', 'review-b'])

    async def test_visiting_unsupported_saved_effort_does_not_create_an_edit(self):
        dialog = ModelDialog(
            Path('D:/mock-repo'), _default_roles(), ('chat-init', 'high'),
            load_catalog=lambda _repo: ((('chat-init', 'medium'),), None),
        )
        app = _ModelDialogHarness(dialog)
        async with app.run_test(size=(60, 24)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            stages = dialog.query_one('#model-role', OptionList)
            stages.highlighted = 2
            await pilot.pause()
            stages.highlighted = 0
            await pilot.pause()
            self.assertTrue(await pilot.click('#apply-model'))
            await pilot.pause()
            self.assertEqual(app.results, [None])

    async def test_navigation_preserves_drafts_across_stages_and_tiers(self):
        repo = Path("D:/mock-repo")
        catalog = (
            ("chat-init", "low"),
            ("chat-draft", "high"),
            ("impl-init-norm", "medium"),
            ("impl-init-strong", "high"),
            ("impl-draft-norm", "low"),
            ("impl-draft-strong", "xhigh"),
            ("plan-norm", "medium"),
        )
        dialog = ModelDialog(
            repo,
            _default_roles(),
            ("chat-init", "low"),
            load_catalog=lambda _repo: (catalog, None),
        )
        app = _ModelDialogHarness(dialog)

        async with app.run_test(size=(100, 34)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertIsInstance(app.screen, ModelDialog)
            self.assertFalse(dialog.query_one("#model-tier", Select).display)

            dialog.query_one("#model-picker", Select).value = "chat-draft"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "high"
            await pilot.pause()

            stages = dialog.query_one("#model-role", OptionList)
            stages.highlighted = 3  # implementation
            await pilot.pause()
            self.assertEqual(dialog.role, "implementation")
            self.assertTrue(dialog.query_one("#model-tier", Select).display)
            self.assertEqual(dialog.query_one("#model-tier", Select).value, "normal")

            dialog.query_one("#model-picker", Select).value = "impl-draft-norm"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "low"
            await pilot.pause()

            dialog.query_one("#model-tier", Select).value = "strong"
            await pilot.pause()
            self.assertEqual(dialog.query_one("#model-id", Input).value, "impl-init-strong")
            dialog.query_one("#model-picker", Select).value = "impl-draft-strong"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "xhigh"
            await pilot.pause()

            # Visit an unedited stage to ensure drafts do not bleed across stages.
            stages.highlighted = 2  # planning
            await pilot.pause()
            self.assertEqual(dialog.role, "planning")
            dialog.query_one("#model-tier", Select).value = "normal"
            await pilot.pause()
            self.assertEqual(dialog.query_one("#model-id", Input).value, "plan-norm")
            self.assertEqual(dialog.query_one("#model-effort", Select).value, "medium")

            # Return to implementation and verify both tiers preserved their drafts.
            stages.highlighted = 3  # implementation
            await pilot.pause()
            self.assertEqual(dialog.query_one("#model-id", Input).value, "impl-draft-norm")
            self.assertEqual(dialog.query_one("#model-effort", Select).value, "low")

            dialog.query_one("#model-tier", Select).value = "strong"
            await pilot.pause()
            self.assertEqual(dialog.query_one("#model-id", Input).value, "impl-draft-strong")
            self.assertEqual(dialog.query_one("#model-effort", Select).value, "xhigh")

            # Return to conversation (normal tier, tier selector hidden).
            stages.highlighted = 0  # conversation
            await pilot.pause()
            self.assertFalse(dialog.query_one("#model-tier", Select).display)
            self.assertEqual(dialog.query_one("#model-id", Input).value, "chat-draft")
            self.assertEqual(dialog.query_one("#model-effort", Select).value, "high")

    async def test_apply_all_dismisses_all_edited_stages_and_tiers(self):
        repo = Path("D:/mock-repo")
        catalog = (
            ("chat-new", "high"),
            ("impl-new-norm", "low"),
            ("impl-new-strong", "xhigh"),
        )
        dialog = ModelDialog(
            repo,
            _default_roles(),
            ("chat-init", "medium"),
            load_catalog=lambda _repo: (catalog, None),
        )
        app = _ModelDialogHarness(dialog)

        async with app.run_test(size=(100, 34)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            # Edit conversation (always normal tier).
            dialog.query_one("#model-picker", Select).value = "chat-new"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "high"
            await pilot.pause()

            # Edit implementation normal & strong tiers.
            stages = dialog.query_one("#model-role", OptionList)
            stages.highlighted = 3  # implementation
            await pilot.pause()
            dialog.query_one("#model-picker", Select).value = "impl-new-norm"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "low"
            await pilot.pause()

            dialog.query_one("#model-tier", Select).value = "strong"
            await pilot.pause()
            dialog.query_one("#model-picker", Select).value = "impl-new-strong"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "xhigh"
            await pilot.pause()

            # Edit review strong tier with a custom typed model ID.
            stages.highlighted = 5  # review
            await pilot.pause()
            dialog.query_one("#model-tier", Select).value = "strong"
            await pilot.pause()
            dialog.query_one("#model-picker", Select).value = ""
            await pilot.pause()
            dialog.query_one("#model-id", Input).value = "review-custom-strong"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "max"
            await pilot.pause()

            self.assertTrue(await pilot.click("#apply-model"))
            await pilot.pause()

            self.assertEqual(len(app.results), 1)
            payload = app.results[0]
            self.assertEqual(payload["action"], "model")
            self.assertEqual(payload["repo"], repo)
            expected = {
                ("conversation", "normal"): ("chat-new", "high"),
                ("implementation", "normal"): ("impl-new-norm", "low"),
                ("implementation", "strong"): ("impl-new-strong", "xhigh"),
                ("review", "strong"): ("review-custom-strong", "max"),
            }
            actual = {
                (item["role"], item["tier"]): (item["model"], item["effort"])
                for item in payload["changes"]
            }
            self.assertEqual(actual, expected)
            self.assertEqual(len(payload["changes"]), 4)

    async def test_delayed_catalog_loading_preserves_in_progress_drafts(self):
        repo = Path("D:/mock-repo")
        catalog_started = threading.Event()
        allow_catalog = threading.Event()

        def delayed_catalog(_repo):
            catalog_started.set()
            allow_catalog.wait(timeout=5)
            return (
                (
                    ("chat-custom", "medium"),
                    ("chat-custom", "high"),
                    ("impl-delayed", "xhigh"),
                    ("other-model", "low"),
                ),
                None,
            )

        dialog = ModelDialog(
            repo,
            _default_roles(),
            ("chat-init", "medium"),
            load_catalog=delayed_catalog,
        )
        app = _ModelDialogHarness(dialog)

        async with app.run_test(size=(100, 34)) as pilot:
            await pilot.pause()
            self.assertTrue(catalog_started.wait(timeout=2))
            self.assertFalse(dialog.query_one("#model-picker", Select).display)

            # Edit conversation before catalog finishes loading.
            dialog.query_one("#model-id", Input).value = "chat-custom"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "high"
            await pilot.pause()

            # Navigate to implementation strong and enter a draft before catalog arrives.
            dialog.query_one("#model-role", OptionList).highlighted = 3
            await pilot.pause()
            dialog.query_one("#model-tier", Select).value = "strong"
            await pilot.pause()
            dialog.query_one("#model-id", Input).value = "impl-delayed"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "xhigh"
            await pilot.pause()

            # Unblock delayed catalog load and wait for completion.
            allow_catalog.set()
            await app.workers.wait_for_complete()
            await pilot.pause()

            status = str(dialog.query_one("#model-catalog-status", Static).render())
            self.assertIn("3 models reported by Codex", status)
            self.assertTrue(dialog.query_one("#model-picker", Select).display)
            self.assertEqual(dialog.query_one("#model-picker", Select).value, "impl-delayed")
            self.assertEqual(dialog.query_one("#model-id", Input).value, "impl-delayed")
            self.assertEqual(dialog.query_one("#model-effort", Select).value, "xhigh")

            # Verify earlier conversation draft survived catalog arrival too.
            dialog.query_one("#model-role", OptionList).highlighted = 0
            await pilot.pause()
            self.assertEqual(dialog.query_one("#model-picker", Select).value, "chat-custom")
            self.assertEqual(dialog.query_one("#model-id", Input).value, "chat-custom")
            self.assertEqual(dialog.query_one("#model-effort", Select).value, "high")

            self.assertTrue(await pilot.click("#apply-model"))
            await pilot.pause()
            self.assertEqual(
                {(c["role"], c["tier"]): (c["model"], c["effort"]) for c in app.results[0]["changes"]},
                {
                    ("conversation", "normal"): ("chat-custom", "high"),
                    ("implementation", "strong"): ("impl-delayed", "xhigh"),
                },
            )

    async def test_cancel_and_escape_dismiss_none_without_applying(self):
        repo = Path("D:/mock-repo")
        for trigger in ("button", "escape"):
            with self.subTest(trigger=trigger):
                dialog = ModelDialog(
                    repo,
                    _default_roles(),
                    ("chat-init", "medium"),
                    load_catalog=lambda _repo: ((("chat-new", "high"),), None),
                )
                app = _ModelDialogHarness(dialog)
                async with app.run_test(size=(100, 34)) as pilot:
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    dialog.query_one("#model-picker", Select).value = "chat-new"
                    await pilot.pause()
                    dialog.query_one("#model-effort", Select).value = "high"
                    await pilot.pause()

                    if trigger == "button":
                        self.assertTrue(await pilot.click("#back"))
                    else:
                        await pilot.press("escape")
                    await pilot.pause()

                    self.assertEqual(app.results, [None])

    async def test_apply_all_validates_offscreen_draft_without_dismissing(self):
        repo = Path("D:/mock-repo")
        dialog = ModelDialog(
            repo,
            _default_roles(),
            ("chat-init", "medium"),
            load_catalog=lambda _repo: ((), "unavailable"),
        )
        app = _ModelDialogHarness(dialog)

        async with app.run_test(size=(100, 34)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()

            # Leave an invalid model ID on conversation, then navigate away.
            dialog.query_one("#model-id", Input).value = "-invalid-flag"
            await pilot.pause()

            dialog.query_one("#model-role", OptionList).highlighted = 3
            await pilot.pause()
            dialog.query_one("#model-id", Input).value = "valid-impl"
            await pilot.pause()
            dialog.query_one("#model-effort", Select).value = "high"
            await pilot.pause()

            self.assertTrue(await pilot.click("#apply-model"))
            await pilot.pause()

            self.assertEqual(app.results, [])
            self.assertIsInstance(app.screen, ModelDialog)
            error_text = str(dialog.query_one("#model-error", Static).render())
            self.assertIn("Inline Q&A / normal", error_text)


class ModelDialogFlowBackendIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_isolation_and_multi_edit_apply_with_flow_app(self):
        from codex_flow.backend import FlowBackend
        from codex_flow.tui import FlowApp

        with tempfile.TemporaryDirectory() as temporary:
            home = (Path(temporary) / "home").resolve()
            repo = (Path(temporary) / "repo").resolve()
            home.mkdir()
            repo.mkdir()
            with patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}, clear=True):
                backend = FlowBackend(repo)
                backend.model_catalog = lambda _repo: (
                    (
                        ("chat-applied", "high"),
                        ("impl-norm-applied", "low"),
                        ("impl-strong-applied", "xhigh"),
                    ),
                    None,
                )

                async def close_backend():
                    await asyncio.wrap_future(backend.close())

                self.addAsyncCleanup(close_backend)
                submitted = []
                original_submit_action = backend.submit_action

                def tracked_submit_action(action, **values):
                    future = original_submit_action(action, **values)
                    submitted.append(future)
                    return future

                backend.submit_action = tracked_submit_action
                app = FlowApp(backend)

                async with app.run_test(size=(100, 34)) as pilot:
                    initial_repo, initial_roles, initial_chat = backend.model_settings()

                    # Open dialog, edit multiple stages/tiers, then Cancel.
                    app._ui(HistoryInput).value = "/model"
                    await pilot.press("enter")
                    await pilot.pause()
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    self.assertIsInstance(app.screen, ModelDialog)

                    app.screen.query_one("#model-picker", Select).value = "chat-applied"
                    await pilot.pause()
                    app.screen.query_one("#model-effort", Select).value = "high"
                    await pilot.pause()

                    app.screen.query_one("#model-role", OptionList).highlighted = 3
                    await pilot.pause()
                    app.screen.query_one("#model-tier", Select).value = "strong"
                    await pilot.pause()
                    app.screen.query_one("#model-picker", Select).value = "impl-strong-applied"
                    await pilot.pause()
                    app.screen.query_one("#model-effort", Select).value = "xhigh"
                    await pilot.pause()

                    self.assertTrue(await pilot.click("#back"))
                    await pilot.pause()
                    self.assertNotIsInstance(app.screen, ModelDialog)
                    self.assertEqual(backend.model_settings(), (initial_repo, initial_roles, initial_chat))

                    # Reopen dialog: cancelled drafts must not persist.
                    self.assertTrue(await pilot.click("#ui-models"))
                    await pilot.pause()
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    self.assertIsInstance(app.screen, ModelDialog)
                    self.assertEqual(app.screen.query_one("#model-id", Input).value, initial_chat[0] or "")

                    # Now edit multiple stages/tiers and Apply all.
                    app.screen.query_one("#model-picker", Select).value = "chat-applied"
                    await pilot.pause()
                    app.screen.query_one("#model-effort", Select).value = "high"
                    await pilot.pause()

                    app.screen.query_one("#model-role", OptionList).highlighted = 3
                    await pilot.pause()
                    app.screen.query_one("#model-picker", Select).value = "impl-norm-applied"
                    await pilot.pause()
                    app.screen.query_one("#model-effort", Select).value = "low"
                    await pilot.pause()

                    app.screen.query_one("#model-tier", Select).value = "strong"
                    await pilot.pause()
                    app.screen.query_one("#model-picker", Select).value = "impl-strong-applied"
                    await pilot.pause()
                    app.screen.query_one("#model-effort", Select).value = "xhigh"
                    await pilot.pause()

                    self.assertTrue(await pilot.click("#apply-model"))
                    await pilot.pause()
                    self.assertNotIsInstance(app.screen, ModelDialog)
                    self.assertEqual(len(submitted), 1)
                    await asyncio.wrap_future(submitted[0])

                    _, updated_roles, updated_chat = backend.model_settings()
                    self.assertEqual(updated_chat, ("chat-applied", "high"))
                    self.assertEqual(updated_roles["implementation"].normal[0].model, "impl-norm-applied")
                    self.assertEqual(updated_roles["implementation"].normal[0].effort, "low")
                    self.assertEqual(updated_roles["implementation"].strong[0].model, "impl-strong-applied")
                    self.assertEqual(updated_roles["implementation"].strong[0].effort, "xhigh")
