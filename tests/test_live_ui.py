import asyncio
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import unittest

import _support
from codex_flow.tui import HistoryInput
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
    def submit_action(self,action,**values): self.inputs.append(dict(action=action,**values))
    def close(self):
        result = Future()
        result.set_result(None)
        return result


class UITest(unittest.IsolatedAsyncioTestCase):
    async def test_model_settings_open_and_submit_from_the_terminal(self):
        from textual.widgets import Input, OptionList, Select
        from codex_flow.backend import FlowBackend
        from codex_flow.tui import FlowApp
        from codex_flow.ui_dialogs import ModelDialog

        backend = FlowBackend(Path.cwd())
        backend.model_catalog = lambda _repo: ((('chat-example', 'medium'), ('chat-example', 'high')), None)
        async def close_backend():
            await asyncio.wrap_future(backend.close())
        self.addAsyncCleanup(close_backend)
        app = FlowApp(backend)
        async with app.run_test(size=(60, 24)) as pilot:
            app._ui(HistoryInput).value = '/model'
            await pilot.press('enter')
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertIsInstance(app.screen, ModelDialog)
            stages = app.screen.query_one('#model-role', OptionList)
            editor = app.screen.query_one('#model-editor')
            self.assertEqual(stages.option_count, 6)
            self.assertLessEqual(stages.region.right, editor.region.x)
            self.assertFalse(app.screen.query_one('#model-tier').display)
            await app.workers.wait_for_complete()
            app.screen.query_one('#model-picker', Select).value = 'chat-example'
            await pilot.pause()
            self.assertFalse(app.screen.query_one('#model-id', Input).display)
            effort = app.screen.query_one('#model-effort', Select)
            self.assertEqual([option[1] for option in effort._options if isinstance(option[1], str)],
                             ['medium', 'high'])
            effort.value = 'medium'
            self.assertTrue(await pilot.click('#apply-model'))
            await pilot.pause()
            self.assertEqual(backend.model_settings()[2], ('chat-example', 'medium'))

            self.assertTrue(await pilot.click('#ui-more'))
            await pilot.pause()
            self.assertTrue(await pilot.click('#menu-models'))
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press('down', 'down', 'down')
            self.assertEqual(app.screen.role, 'implementation')
            self.assertTrue(app.screen.query_one('#model-tier').display)
            await pilot.resize_terminal(120, 40)
            await pilot.pause()
            stages = app.screen.query_one('#model-role', OptionList)
            first_row = stages.content_region.y - stages.region.y
            self.assertTrue(await pilot.click('#model-role', offset=(2, first_row + 5)))
            self.assertEqual(app.screen.role, 'review')
            self.assertTrue(await pilot.click('#model-role', offset=(2, first_row + 3)))
            self.assertEqual(app.screen.role, 'implementation')
            app.screen.query_one('#model-tier', Select).value = 'strong'
            await pilot.pause()
            app.screen.query_one('#model-id', Input).value = 'worker-example'
            app.screen.query_one('#model-effort', Select).value = 'high'
            self.assertTrue(await pilot.click('#apply-model'))
            await pilot.pause()
            self.assertEqual(backend.model_settings()[1]['implementation'].strong[0].model,
                             'worker-example')
    async def test_permissions_slash_command_submits_selected_mode(self):
        from textual.widgets import Input
        from codex_flow.tui import FlowApp
        from codex_flow.ui_dialogs import PermissionsDialog

        backend = StubBackend()
        backend.auto_approve = False
        app = FlowApp(backend)
        async with app.run_test(size=(60, 24)) as pilot:
            app._ui(HistoryInput).value = '/permissions'
            await pilot.press('enter')
            self.assertIsInstance(app.screen, PermissionsDialog)
            self.assertTrue(await pilot.click('#auto-approve'))
            await pilot.pause()
            self.assertEqual(backend.inputs, [{'action':'permissions','repo':backend.repo,
                                               'mode':'auto-approve'}])
            app._ui(HistoryInput).value = 'draft'
            self.assertTrue(await pilot.click('#ui-more'))
            await pilot.pause()
            self.assertTrue(await pilot.click('#menu-permissions'))
            self.assertIsInstance(app.screen, PermissionsDialog)
            await pilot.press('escape')
            self.assertEqual(app._ui(HistoryInput).value, 'draft')

    async def test_go_reviews_pending_plan_without_submitting_chat_or_approval(self):
        from codex_flow.tui import FlowApp, HistoryInput
        from codex_flow.ui_dialogs import PlanDialog

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(80, 24)) as pilot:
            composer = app._ui(HistoryInput)
            composer.value = 'go'
            await pilot.press('enter')
            self.assertEqual(backend.inputs, ['go'])
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='pending',version=1,events=(
                {'type':'plan_ready','approval_hash':'pending-hash','plan':{'tasks':[]}},))})
            await pilot.pause(.2)
            composer.value = 'Go ahead'
            await pilot.press('enter')
            self.assertIsInstance(app.screen, PlanDialog)
            self.assertEqual(app.screen.plan_hash, 'pending-hash')
            await pilot.click('#back')
            await pilot.pause()
            await pilot.press('f5')
            self.assertIsInstance(app.screen, PlanDialog)
            self.assertEqual(backend.inputs, ['go'])
            await pilot.click('#confirm-plan')
            await pilot.pause()
            self.assertEqual(backend.inputs[-1], {'action':'approve','run_id':'pending','plan_hash':'pending-hash'})
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='pending',version=2,events=(
                {'type':'running'},))})
            await pilot.pause(.2)
            self.assertIsNone(app.document)
            self.assertFalse(app._ui('#ui-approve').display)
            self.assertFalse(app._ui('#ui-details').display)

    async def test_split_view_routes_each_stage_and_child_output_without_losing_chat(self):
        from codex_flow.tui import FlowApp, HistoryInput
        from textual.widgets import RichLog
        backend = StubBackend(); app = FlowApp(backend)
        async with app.run_test(size=(120,40)) as pilot:
            app._open_activity()
            app._ui(HistoryInput).value = 'keep this draft'
            for stage in ('planning','implementation','checks','repair','review','integration','deployment'):
                tags = dict(stage=stage, task_id='work', provider='codex', agent_id=stage+'-parent',
                            parent_agent_id='controller')
                child = dict(tags, agent_id=stage+'-child', parent_agent_id=stage+'-parent')
                backend.events.extend([
                    dict(tags, type='stage', state='running'),
                    dict(child, type='stage', state='running'),
                    dict(child, type='output', text=stage+' child output\n'),
                    dict(tags, type='output', text=stage+' parent output\n')])
            backend.events.append({'type':'answer','message':'Controller answer'})
            await pilot.pause(.3)
            await pilot.click('#view-stages')
            order = [card.key for card in app.live.ordered_cards()]
            for stage in ('planning','implementation','checks','repair','review','integration','deployment'):
                parent = stage+':work'; child = parent+':'+stage+'-child'
                self.assertEqual(order.index(child),order.index(parent)+1)
                widget = app._cards[child]
                widget.scroll_visible(animate=False)
                await pilot.pause(.1)
                await pilot.click(widget)
                self.assertEqual(app.selected,child)
                if not app._activity_tools:
                    await pilot.click('#view-tools')
                    await pilot.pause()
                await pilot.click('#view-raw')
                await pilot.pause(.1)
                output = '\n'.join(line.text for line in app._ui('#inspector',RichLog).lines)
                self.assertIn(stage+' child output',output)
                self.assertNotIn(stage+' parent output',output)
                self.assertTrue(app._ui('#overview').display)
                self.assertFalse(app.zoomed)
            self.assertIn('Controller answer','\n'.join(line.text for line in app._ui('#feed',RichLog).lines))
            self.assertEqual(app._ui(HistoryInput).value,'keep this draft')
            self.assertEqual(backend.inputs,[])

    async def test_split_controls_fit_and_draft_survives_resizing(self):
        from codex_flow.tui import FlowApp, HistoryInput
        backend = StubBackend(); app = FlowApp(backend)
        async with app.run_test(size=(150,50)) as pilot:
            self.assertTrue(app._ui('#workbench').display)
            await pilot.click('#view-stages')
            backend.events.append({'type':'stage','stage':'planning','task_id':'layout',
                                   'state':'running','message':'Checking the layout'})
            await pilot.pause(.2)
            app._ui(HistoryInput).value = 'draft after resize'
            for width,height in ((120,40),(80,24),(60,24),(150,50)):
                await pilot.resize_terminal(width,height)
                await pilot.pause(.2)
                if width < 100:
                    await pilot.click('#ui-conversation')
                    await pilot.pause(.1)
                for identity in ('#composer','#feed','#ui-project','#ui-send','#ui-more'):
                    region = app._ui(identity).region
                    self.assertGreater(region.height,0,identity)
                    self.assertGreaterEqual(region.y,0,identity)
                    self.assertLessEqual(region.bottom,height,identity)
                    self.assertLessEqual(region.right,width,identity)
                self.assertGreaterEqual(app._ui('#feed').region.height,3)
                if width < 100:
                    await pilot.click('#ui-activity')
                    await pilot.pause(.1)
                    self.assertFalse(app._ui('#chat').display)
                for identity in ('#inspector', '#overview'):
                    region = app._ui(identity).region
                    self.assertGreater(region.height, 0, identity)
                    self.assertLessEqual(region.bottom, height, identity)
                    self.assertLessEqual(region.right, width, identity)
                self.assertGreaterEqual(app._ui('#inspector').region.height,3)
            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-zoom')
            await pilot.pause()
            self.assertFalse(app._ui('#overview').display)
            self.assertTrue(app._ui('#feed').display)
            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-zoom')
            await pilot.pause()
            self.assertTrue(app._ui('#overview').display)
            self.assertEqual(app._ui(HistoryInput).value,'draft after resize')
            await pilot.click('#ui-activity')
            self.assertFalse(app._ui('#workbench').display)
            await pilot.click('#ui-send')
            self.assertEqual(backend.inputs, ['draft after resize'])
            await pilot.press('up')
            self.assertEqual(app._ui(HistoryInput).value, 'draft after resize')

    async def test_resize_reflows_existing_chat_and_worker_output(self):
        from codex_flow.tui import FlowApp
        from textual.widgets import RichLog
        backend = StubBackend(); app = FlowApp(backend)
        async with app.run_test(size=(150,45)) as pilot:
            text = 'Long output should remain readable as the terminal becomes narrower. ' * 4
            backend.events.extend([
                {'type':'stage','stage':'review','task_id':'code','state':'running'},
                {'type':'output','stage':'review','task_id':'code','text':text},
                {'type':'answer','message':text}])
            await pilot.pause(.2)
            app.select_card('review:code')
            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-raw')
            await pilot.resize_terminal(80,30)
            await pilot.pause(.3)
            for identity in ('#inspector','#feed'):
                if identity == '#feed':
                    await pilot.click('#ui-conversation')
                else:
                    app._open_activity()
                await pilot.pause(.3)
                log = app._ui(identity,RichLog)
                self.assertLessEqual(log.virtual_size.width,log.scrollable_content_region.width)
                self.assertIn('narrower.',' '.join(line.text.strip() for line in log.lines))
                self.assertTrue(log.is_vertical_scroll_end,identity)

    async def test_attention_details_can_be_reopened_after_inspecting_worker(self):
        from codex_flow.tui import FlowApp
        backend = StubBackend(); app = FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            backend.events.append({'type':'error','attention':True,'message':'Actual worker failure'})
            await pilot.pause(.2)
            app.select_card('planning:overview')
            self.assertIsNone(app.document)
            await pilot.click('#ui-details')
            self.assertEqual(app.document['title'],'Execution requires attention')
            self.assertIn('Actual worker failure',app.document['text'])
            self.assertEqual(backend.inputs,[])

    async def test_run_and_review_buttons_target_the_attached_run(self):
        from codex_flow.tui import FlowApp
        backend = StubBackend(); app = FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='attached',version=1,
                                                                     events=({'type':'running'},))})
            await pilot.pause(.2)
            for action in ('resume','pause','cancel','diff','report','decisions'):
                self.assertTrue(await pilot.click('#ui-more'))
                await pilot.pause()
                self.assertTrue(await pilot.click('#menu-'+action), action)
                await pilot.pause()
                self.assertEqual(backend.inputs[-1],{'action':action,'run_id':'attached'})
            count = len(backend.inputs)
            await pilot.press('f10')
            await pilot.pause()
            self.assertTrue(await pilot.click('#menu-agents'))
            await pilot.pause()
            self.assertIn('Gemini via agy',app.document['text'])
            self.assertIn('execution, repair and review advice',app.document['text'])
            self.assertEqual(len(backend.inputs),count)

    async def test_output_and_chat_do_not_jump_when_scrolled_back(self):
        from codex_flow.tui import FlowApp
        from textual.widgets import RichLog
        backend = StubBackend(); app = FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            tags = dict(stage='implementation',task_id='stream')
            backend.events.extend([dict(tags,type='stage',state='running'),
                                   dict(tags,type='output',text='\n'.join(f'line {n}' for n in range(100))+'\n')])
            await pilot.pause(.2)
            app.select_card('implementation:stream')
            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-raw')
            await pilot.pause(.2)
            log = app._ui('#inspector',RichLog)
            for n in range(50): app._notice(f'chat {n}')
            await pilot.pause(.2)
            feed = app._ui('#feed',RichLog)
            log.scroll_to(y=5,animate=False); feed.scroll_to(y=3,animate=False)
            await pilot.pause(.2)
            backend.events.extend([dict(tags,type='output',text='new output\n'),
                                   {'type':'answer','message':'new answer'}])
            await pilot.pause(.2)
            self.assertEqual(log.scroll_y,5)
            self.assertEqual(feed.scroll_y,3)
            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-follow')
            await pilot.pause(.2)
            self.assertTrue(log.is_vertical_scroll_end)

    async def test_run_switch_clears_old_document_and_raw_output(self):
        from codex_flow.tui import FlowApp, HistoryInput
        from textual.widgets import RichLog
        backend = StubBackend(); app = FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            backend.events.extend([
                {'type':'run','run':SimpleNamespace(run_id='old',version=1,events=())},
                {'type':'stage','stage':'planning','task_id':'old','state':'running'},
                {'type':'output','stage':'planning','task_id':'old','text':'old output'},
                {'type':'document','title':'Old report','text':'old candidate'}])
            await pilot.pause(.2)
            app._ui(HistoryInput).value='draft'
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='new',version=1,events=())})
            await pilot.pause(.2)
            self.assertIsNone(app.document)
            self.assertFalse(app.zoomed)
            self.assertFalse(app._ui('#overview').display)
            self.assertNotIn('old candidate','\n'.join(line.text for line in app._ui('#inspector',RichLog).lines))
            self.assertNotIn('planning:old',app.live.cards)
            self.assertEqual(app._ui(HistoryInput).value,'draft')

    async def test_run_switch_under_plan_dialog_keeps_the_original_decision_identity(self):
        from codex_flow.tui import FlowApp
        from codex_flow.ui_dialogs import PlanDialog
        backend=StubBackend(); app=FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='old',version=1,events=(
                {'type':'plan_ready','approval_hash':'old-hash','plan':{'tasks':[]}},))})
            await pilot.pause(.2)
            await pilot.click('#ui-approve')
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='new',version=1,events=())})
            await pilot.pause(.2)
            self.assertIsInstance(app.screen,PlanDialog)
            self.assertEqual(app.screen.run_id,'old')
            self.assertEqual(app.screen.plan_hash,'old-hash')
            self.assertIsNone(app.document)
            self.assertEqual(app.live.run_id,'new')
            self.assertTrue(app._ui('#workbench').display)
            self.assertEqual(backend.inputs,[])

    async def test_default_stages_and_click_approval_preserve_draft(self):
        from codex_flow.tui import FlowApp,HistoryInput
        from codex_flow.ui_dialogs import PlanDialog
        backend=StubBackend(); app=FlowApp(backend)
        async with app.run_test(size=(150,50)) as pilot:
            await pilot.pause(.2)
            self.assertTrue({'planning','implementation','checks','repair','review','integration'} <= {c.stage for c in app.live.cards.values()})
            app._ui(HistoryInput).value='unfinished draft'
            backend.events.append({'type':'run','run':SimpleNamespace(run_id='selected-run',version=2,events=(
                {'type':'plan_ready','approval_hash':'displayed-hash','plan':{'tasks':[{'id':'edit','description':'Edit one file','write_scopes':['file.txt']}]}},))})
            await pilot.pause(.2)
            self.assertFalse(app.zoomed)
            self.assertTrue(app._ui('#ui-approve').display)
            await pilot.click('#ui-approve')
            await pilot.pause(.2)
            self.assertIsInstance(app.screen,PlanDialog)
            self.assertEqual(backend.inputs,[])
            self.assertTrue(await pilot.click('#confirm-plan'))
            await pilot.pause(.2)
            self.assertEqual(backend.inputs,[{'action':'approve','run_id':'selected-run','plan_hash':'displayed-hash'}])
            self.assertEqual(app._ui(HistoryInput).value,'unfinished draft')

    async def test_project_form_and_escape_do_not_submit_composer(self):
        from codex_flow.tui import FlowApp,HistoryInput
        from codex_flow.ui_dialogs import ProjectDialog
        from textual.widgets import Input
        backend=StubBackend(); app=FlowApp(backend)
        async with app.run_test(size=(120,45)) as pilot:
            app._ui(HistoryInput).value='keep my draft'
            await pilot.click('#ui-project')
            self.assertIsInstance(app.screen,ProjectDialog)
            app.screen.query_one('#project-path',Input).value=str(Path.cwd())
            await pilot.press('enter')
            await pilot.pause(.2)
            self.assertEqual(backend.inputs,[])
            await pilot.press('escape')
            self.assertEqual(app._ui(HistoryInput).value,'keep my draft')
            await pilot.pause(.3)
            await pilot.click('#ui-project')
            await pilot.pause(.2)
            await pilot.click('#use-folder')
            await pilot.pause(.2)
            self.assertEqual(backend.inputs,[{'action':'project','path':str(Path.cwd())}])

    async def test_reported_child_agents_have_separate_cards(self):
        state=LiveState()
        for identity in ('child-one','child-two'):
            state.consume({'type':'stage','stage':'implementation','task_id':'same-task','provider':'antigravity',
                           'agent_id':identity,'parent_agent_id':'parent-agent','state':'running'})
        self.assertIn('implementation:same-task:child-one',state.cards)
        self.assertIn('implementation:same-task:child-two',state.cards)

    async def test_manual_decision_form_requires_evidence(self):
        from codex_flow.tui import FlowApp
        from codex_flow.ui_dialogs import ChoiceDialog
        from textual.widgets import TextArea
        backend=StubBackend();app=FlowApp(backend)
        async with app.run_test(size=(120,45)) as pilot:
            backend.events.append({'type':'ui_options','action':'decision','run_id':'run',
                                   'items':[{'id':'criterion','kind':'accept','candidate':'exact-candidate','label':'Check the animation by hand'}]})
            await pilot.pause(.3)
            self.assertIsInstance(app.screen,ChoiceDialog)
            await pilot.click('#confirm-choice')
            self.assertEqual(backend.inputs,[])
            await pilot.pause(.3)
            app.screen.query_one(TextArea).text='Verified the animation and pause control'
            await pilot.click('#confirm-choice')
            await pilot.pause(.2)
            self.assertEqual(backend.inputs,[{'action':'decision','run_id':'run','kind':'accept','identity':'criterion',
                                             'candidate':'exact-candidate','evidence':'Verified the animation and pause control'}])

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
            self.assertTrue(app.query_one(HistoryInput).display)

    async def test_execution_failure_foregrounds_details_without_losing_draft(self):
        from codex_flow.tui import FlowApp
        from textual.widgets import Input
        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(100,36)) as pilot:
            await pilot.press('d','r','a','f','t')
            backend.events.append({'type':'error','attention':True,'message':'repair-budget-exhausted'})
            await pilot.pause(.2)
            self.assertFalse(app.zoomed)
            self.assertEqual(app.document['title'],'Execution requires attention')
            self.assertEqual(app.query_one(HistoryInput).value,'draft')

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
            app.select_card('implementation:alpha')
            await pilot.press('h','i')
            await pilot.press('f6','f2','f3')
            await pilot.pause(.2)
            self.assertTrue(app.zoomed)
            self.assertEqual(app.selected,'implementation:beta')
            self.assertTrue(app.live.cards[app.selected].raw_mode)
            self.assertTrue(app.query_one(HistoryInput).display)
            self.assertEqual(app.query_one(HistoryInput).value,'hi')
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
            self.assertFalse(app.zoomed)
            self.assertEqual(app.document['title'],'Plan approval')
            self.assertEqual(app.query_one(HistoryInput).value,'draft')
            self.assertEqual(backend.inputs,[])
            await pilot.press('escape','ctrl+c')
            self.assertEqual(app.query_one(HistoryInput).value,'draft')
            self.assertEqual(backend.inputs,[])


if __name__ == '__main__': unittest.main()
