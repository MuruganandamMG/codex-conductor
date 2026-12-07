import unittest
import _support
from test_live_ui import StubBackend
from codex_flow.tui import FlowApp
from textual import events


class PaneDividerTest(unittest.IsolatedAsyncioTestCase):
    async def test_drag_keyboard_bounds_and_compact_restore_preserve_draft(self):
        app = FlowApp(StubBackend())
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            app._ui('#composer').value = 'keep my draft'
            divider = app._ui('#pane-divider')
            initial = app._ui('#workbench').region.width
            divider.post_message(events.MouseDown(divider, 0, 1, 0, 0, 1, False, False, False))
            await pilot.pause()
            divider.post_message(events.MouseMove(divider, 0, 1, 0, 0, 1, False, False, False, screen_x=90, screen_y=10))
            await pilot.pause()
            divider.post_message(events.MouseUp(divider, 0, 1, 0, 0, 1, False, False, False))
            await pilot.pause()
            self.assertFalse(divider.dragging)
            self.assertGreater(app._ui('#workbench').region.width, initial)
            await pilot.press('left')
            await pilot.pause()
            ratio = app._pane_ratio
            await pilot.resize_terminal(60, 24)
            await pilot.pause()
            self.assertFalse(divider.display)
            await pilot.resize_terminal(140, 40)
            await pilot.pause()
            self.assertTrue(divider.display)
            self.assertAlmostEqual(app._pane_ratio, ratio)
            app.resize_panes(1)
            await pilot.pause()
            self.assertGreaterEqual(app._ui('#chat').region.width, 29)
            app.resize_panes(0)
            await pilot.pause()
            self.assertGreaterEqual(app._ui('#workbench').region.width, 29)
            divider.focus()
            await pilot.press('home')
            self.assertAlmostEqual(app._pane_ratio, .4)
            self.assertEqual(app._ui('#composer').value, 'keep my draft')
