import unittest
import _support
from test_live_ui import StubBackend
from codex_flow.tui import FlowApp
from codex_flow.ui_dialogs import PermissionsDialog


class PermissionNavigationTest(unittest.IsolatedAsyncioTestCase):
    async def test_standalone_manual_selection_and_escape(self):
        from textual.app import App
        from pathlib import Path

        app, results = App(), []
        async with app.run_test(size=(60, 24)) as pilot:
            app.push_screen(PermissionsDialog(Path.cwd(), True), results.append)
            await pilot.pause()
            await pilot.press('right', 'enter')
            await pilot.pause()
            self.assertEqual(results[0]['mode'], 'manual')
            app.push_screen(PermissionsDialog(Path.cwd(), False), results.append)
            await pilot.pause()
            await pilot.press('left', 'escape')
            await pilot.pause()
            self.assertIsNone(results[1])

    async def test_arrows_wrap_without_applying_and_enter_selects(self):
        for size in ((60, 24), (120, 40)):
            with self.subTest(size=size):
                backend = StubBackend()
                app = FlowApp(backend)
                async with app.run_test(size=size) as pilot:
                    app._ui('#composer').value = 'preserve this draft'
                    app.push_screen(PermissionsDialog(backend.repo, False), app._ui_result)
                    await pilot.pause()
                    self.assertEqual(app.focused.id, 'back')
                    for key, expected in (('right', 'manual'), ('right', 'auto-approve'),
                                          ('right', 'back'), ('left', 'auto-approve')):
                        await pilot.press(key)
                        self.assertEqual(app.focused.id, expected)
                        self.assertEqual(backend.inputs, [])
                    await pilot.press('enter')
                    await pilot.pause()
                    self.assertEqual(backend.inputs, [dict(action='permissions', repo=backend.repo, mode='auto-approve')])
                    self.assertEqual(app._ui('#composer').value, 'preserve this draft')

    async def test_escape_and_back_cancel_after_navigation(self):
        for exit_key in ('escape', 'enter'):
            backend = StubBackend()
            app = FlowApp(backend)
            async with app.run_test(size=(60, 24)) as pilot:
                app.push_screen(PermissionsDialog(backend.repo, True), app._ui_result)
                await pilot.pause()
                await pilot.press('left', 'right', exit_key)
                await pilot.pause()
                self.assertNotIsInstance(app.screen, PermissionsDialog)
                self.assertEqual(backend.inputs, [])
