import unittest
import _support
from textual import events
from test_live_ui import StubBackend
from codex_flow.tui import FlowApp, HistoryInput


class ComposerPasteTest(unittest.IsolatedAsyncioTestCase):
    async def test_full_multiline_unicode_paste_wrap_edit_resize_and_send(self):
        backend = StubBackend()
        app = FlowApp(backend)
        text = 'First line\n' + ('தமிழ் long message ' * 30 + '\n') * 8 + 'LAST LINE'
        async with app.run_test(size=(120, 40)) as pilot:
            composer = app._ui(HistoryInput)
            composer.post_message(events.Paste(text))
            await pilot.pause()
            self.assertEqual(composer.text, text)
            self.assertGreater(composer.wrapped_document.height, composer.document.line_count)
            self.assertEqual(backend.inputs, [])
            await pilot.press('ctrl+home')
            composer.move_cursor((0, 0))
            await pilot.press('X')
            self.assertTrue(composer.text.startswith('XFirst line'))
            await pilot.resize_terminal(60, 24)
            await pilot.pause()
            self.assertEqual(composer.text, 'X' + text)
            self.assertGreater(composer.region.height, 3)
            await pilot.press('enter')
            await pilot.pause()
            self.assertEqual(backend.inputs, ['X' + text])
            self.assertEqual(composer.text, '')
            composer.value = 'replace this draft'
            await pilot.press('ctrl+a')
            composer.post_message(events.Paste('replacement\nsecond line'))
            await pilot.pause()
            self.assertEqual(composer.text, 'replacement\nsecond line')

    async def test_shift_enter_adds_line_without_submitting(self):
        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(60, 24)) as pilot:
            await pilot.press('a', 'shift+enter', 'b')
            self.assertEqual(app._ui(HistoryInput).text, 'a\nb')
            self.assertEqual(backend.inputs, [])
