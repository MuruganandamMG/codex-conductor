import asyncio
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import unittest

import _support
from codex_flow.live import LiveState, safe_text
from codex_flow.telemetry import bind_sink, capture, emit, scope


class PresentationTest(unittest.TestCase):
    def test_run_snapshots_do_not_regress_and_switch_preserves_new_integration(self):
        state = LiveState()
        first = SimpleNamespace(run_id='first',version=2,events=({'type':'plan_ready','approval_hash':'new','plan':{}},))
        state.consume({'type':'run','run':first})
        state.consume({'type':'run','run':SimpleNamespace(run_id='first',version=1,events=())})
        self.assertEqual(state.plan_hash,'new')
        state.consume({'type':'run','run':SimpleNamespace(run_id='second',version=1,events=(
            {'type':'task_integrated','task_id':'new-task'},))})
        self.assertIn('integration:new-task',state.cards)

    def test_telemetry_scope_survives_reader_thread_and_observer_failure(self):
        events = []
        with bind_sink(events.append), scope(task_id='one'):
            publish = capture()
        publish({'type':'output','text':'hello'})
        self.assertEqual(events[0]['task_id'],'one')
        def fail(event): raise RuntimeError('observer failed')
        with bind_sink(fail): emit({'type':'stage'})

    def test_check_results_are_not_fabricated_test_counts_and_raw_is_bounded(self):
        state = LiveState()
        for status in ('running','passed'):
            state.consume({'type':'check','stage':'checks','task_id':'one','check_id':'unit','state':status})
        card = state.cards['checks:one']
        self.assertIn('1 passed','\n'.join(card.lines()))
        self.assertEqual(card.state,'running')
        for _ in range(1000): state.consume({'type':'output','stage':'checks','task_id':'one','text':'x'*10000})
        self.assertEqual(len(card.raw),128)
        self.assertLessEqual(len(''.join(card.raw)),128*8192)
        state.consume({'type':'stage','stage':'checks','task_id':'one','state':'completed'})
        self.assertEqual(card.state,'completed')

    def test_control_sequences_and_markup_are_literal(self):
        text = safe_text('\x1b]52;c;secret\x07[red]hi[/red]\u202e\nnext')
        self.assertNotIn('\x1b',text)
        self.assertNotIn('\x07',text)
        self.assertNotIn('\u202e',text)
        self.assertIn('[red]hi[/red]',text)
        self.assertIn('\nnext',text)


class StubBackend:
    def __init__(self):
        self.repo = Path.cwd()
        self.events, self.inputs = [], []
    def start(self): pass
    def drain(self):
        events,self.events = self.events,[]
        return events
    def submit(self,line): self.inputs.append(line)
    def close(self):
        result = Future()
        result.set_result(None)
        return result


class UITest(unittest.IsolatedAsyncioTestCase):
    async def test_shortcut_submission_errors_leave_ui_available(self):
        from codex_flow.tui import FlowApp
        from textual.widgets import Input
        backend = StubBackend()
        def reject(line): raise ValueError('Queue full')
        backend.submit = reject
        app = FlowApp(backend)
        async with app.run_test(size=(80,30)) as pilot:
            await pilot.press('ctrl+p','ctrl+x','ctrl+c')
            await pilot.pause(.2)
            self.assertTrue(app.query_one(Input).display)

    async def test_execution_failure_foregrounds_details_without_losing_draft(self):
        from codex_flow.tui import FlowApp
        from textual.widgets import Input
        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            await pilot.press('d','r','a','f','t')
            backend.events.append({'type':'error','attention':True,'message':'repair-budget-exhausted'})
            await pilot.pause(.2)
            self.assertTrue(app.zoomed)
            self.assertEqual(app.document['title'],'Execution requires attention')
            self.assertEqual(app.query_one(Input).value,'draft')

    async def test_typing_navigation_zoom_raw_and_resize_preserve_draft(self):
        from codex_flow.tui import FlowApp
        from textual.widgets import Input
        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120,40)) as pilot:
            backend.events.extend([
                {'type':'stage','stage':'implementation','task_id':name,'attempt_id':name,'state':'running','cwd':'D:/work/'+name}
                for name in ('alpha','beta')])
            await pilot.pause(.2)
            await pilot.press('h','i')
            await pilot.press('f6','f2','f3')
            await pilot.pause(.2)
            self.assertTrue(app.zoomed)
            self.assertEqual(app.selected,'implementation:beta')
            self.assertTrue(app.live.cards[app.selected].raw_mode)
            self.assertTrue(app.query_one(Input).display)
            self.assertEqual(app.query_one(Input).value,'hi')
            await pilot.resize_terminal(80,30)
            await pilot.press('escape','enter')
            await pilot.pause(.2)
            self.assertFalse(app.zoomed)
            self.assertEqual(backend.inputs,['/log beta','hi'])
            await pilot.press('ctrl+p','ctrl+x')
            self.assertEqual(backend.inputs[-2:],['/pause','/cancel'])

    async def test_plan_attention_preserves_input_and_requires_exact_hash(self):
        from codex_flow.tui import FlowApp
        from textual.widgets import Input
        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            await pilot.press('d','r','a','f','t')
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='run',version=2,events=(
                {'type':'plan_ready','approval_hash':'exact-hash','plan':{'tasks':[{'id':'one'}]}},))})
            await pilot.pause(.2)
            self.assertTrue(app.zoomed)
            self.assertEqual(app.document['title'],'Plan approval')
            self.assertEqual(app.query_one(Input).value,'draft')
            self.assertEqual(backend.inputs,[])
            await pilot.press('escape','ctrl+c')
            self.assertEqual(app.query_one(Input).value,'')
            self.assertEqual(backend.inputs,[])


if __name__ == '__main__': unittest.main()
