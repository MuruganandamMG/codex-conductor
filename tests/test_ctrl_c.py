import unittest
from unittest.mock import patch
from concurrent.futures import Future
import _support
from test_live_ui import StubBackend
from codex_flow.tui import FlowApp
from textual.widgets.text_area import Selection


class CtrlCTest(unittest.IsolatedAsyncioTestCase):
    async def test_copy_in_composer_and_stop_then_safe_close_outside(self):
        backend = StubBackend()
        closing = Future()
        backend.close = lambda: closing
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            composer = app._ui('#composer')
            composer.value = 'copy this draft'
            composer.selection = Selection((0, 0), (0, 4))
            with patch.object(app, 'copy_to_clipboard') as copy:
                await pilot.press('ctrl+c', 'ctrl+c', 'ctrl+c')
                self.assertEqual(copy.call_count, 3)
                copy.assert_called_with('copy')
            self.assertEqual(composer.value, 'copy this draft')
            self.assertEqual(backend.inputs, [])
            self.assertIsNone(app._close_future)
            app.live.run_id = 'run'
            app._ui('#ui-more').focus()
            await pilot.press('ctrl+c')
            self.assertEqual(backend.inputs, ['/cancel'])
            await pilot.press('ctrl+c', 'ctrl+c')
            self.assertIs(app._close_future, closing)
            self.assertEqual(composer.value, 'copy this draft')

    async def test_slow_presses_reset_the_exit_count(self):
        app = FlowApp(StubBackend())
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app._ui('#ui-more').focus()
            await pilot.pause()
            with patch('codex_flow.tui.monotonic', side_effect=[1, 4, 7]):
                app.action_interrupt()
                app.action_interrupt()
                app.action_interrupt()
            self.assertEqual(app._ctrl_c_count, 1)
            self.assertIsNone(app._close_future)
