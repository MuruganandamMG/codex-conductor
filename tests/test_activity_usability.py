from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import _support  # noqa: F401
from test_live_ui import StubBackend


class ActivityUsabilityTest(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _log_text(app, selector='#inspector'):
        from textual.widgets import RichLog
        return '\n'.join(line.text for line in app._ui(selector, RichLog).lines)

    def _assert_visible_in_bounds(self, app, selector, width, height):
        widget = app._ui(selector)
        self.assertTrue(widget.display, f'{selector} should be displayed')
        region = widget.region
        self.assertGreater(region.width, 0, f'{selector} width clipped')
        self.assertGreater(region.height, 0, f'{selector} height clipped')
        self.assertGreaterEqual(region.x, 0, f'{selector} x < 0')
        self.assertGreaterEqual(region.y, 0, f'{selector} y < 0')
        self.assertLessEqual(region.right, width, f'{selector} right > {width}')
        self.assertLessEqual(region.bottom, height, f'{selector} bottom > {height}')
        return widget

    async def test_desktop_layout_places_activity_left_conversation_right_and_composer_inside_chat(self):
        from codex_flow.tui import FlowApp, HistoryInput

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            workbench = app._ui('#workbench')
            chat = app._ui('#chat')
            composer = app._ui('#composer', HistoryInput)
            compose_row = app._ui('#compose-row')

            self.assertTrue(workbench.display)
            self.assertTrue(chat.display)
            self.assertLessEqual(workbench.region.right, chat.region.x)
            self.assertIn(compose_row, chat.walk_children())
            self.assertGreaterEqual(composer.region.x, chat.region.x)
            self.assertLessEqual(composer.region.right, chat.region.right)
            self.assertGreaterEqual(composer.region.y, chat.region.y)
            self.assertLessEqual(composer.region.bottom, chat.region.bottom)

    async def test_compact_tabs_and_alerts_at_60x24_no_clipping_and_draft_preserved(self):
        from codex_flow.tui import FlowApp, HistoryInput

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(60, 24)) as pilot:
            await pilot.pause()
            self.assertTrue(app._ui('#chat').display)
            self.assertFalse(app._ui('#workbench').display)

            composer = app._ui('#composer', HistoryInput)
            composer.value = 'keep my compact draft'

            await pilot.click('#ui-activity')
            await pilot.pause()
            self.assertTrue(app._ui('#workbench').display)
            self.assertFalse(app._ui('#chat').display)
            self._assert_visible_in_bounds(app, '#workbench', 60, 24)
            self._assert_visible_in_bounds(app, '#ui-conversation', 60, 24)

            await pilot.click('#ui-conversation')
            await pilot.pause()
            self.assertTrue(app._ui('#chat').display)
            self.assertFalse(app._ui('#workbench').display)
            self.assertEqual(app._ui('#composer', HistoryInput).value, 'keep my compact draft')
            for selector in ('#ui-activity', '#feed', '#composer', '#ui-send'):
                self._assert_visible_in_bounds(app, selector, 60, 24)

            backend.events.append({
                'type': 'run',
                'run': SimpleNamespace(
                    run_id='compact-approval',
                    version=1,
                    events=({
                        'type': 'plan_ready',
                        'approval_hash': 'hash-compact-1',
                        'plan': {
                            'requirements': [{'id': 'r1', 'description': 'Fix bug'}],
                            'tasks': [{'id': 't1', 'description': 'Patch module'}],
                            'checks': [{'id': 'unit', 'argv': ['pytest']}],
                        },
                    },),
                ),
            })
            await pilot.pause(0.2)
            # An approval alert badges Activity without stealing the user's
            # conversation tab or discarding the message being composed.
            self.assertTrue(app._ui('#chat').display)
            self.assertIn('!', str(app._ui('#ui-activity').label))
            await pilot.click('#ui-activity')
            await pilot.pause()
            self._assert_visible_in_bounds(app, '#attention', 60, 24)
            self._assert_visible_in_bounds(app, '#ui-approve', 60, 24)
            self.assertEqual(app._ui('#composer', HistoryInput).value, 'keep my compact draft')

            backend.events.append({
                'type': 'run',
                'run': SimpleNamespace(
                    run_id='compact-approval',
                    version=2,
                    events=({'type': 'needs_attention', 'reason': 'worker-failed'},),
                ),
            })
            await pilot.pause(0.2)
            self._assert_visible_in_bounds(app, '#attention', 60, 24)
            self._assert_visible_in_bounds(app, '#ui-details', 60, 24)
            self._assert_visible_in_bounds(app, '#ui-resume', 60, 24)
            self.assertEqual(app._ui('#composer', HistoryInput).value, 'keep my compact draft')

    async def test_follow_active_vs_manual_selected_and_follow_latest_on_resize(self):
        from textual.widgets import RichLog
        from codex_flow.tui import FlowApp

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            view_active = app._ui('#view-active')
            view_follow = app._ui('#view-follow')
            self.assertIsNot(view_active, view_follow)

            backend.events.extend([
                {'type': 'stage', 'stage': 'planning', 'task_id': 'overview', 'state': 'completed', 'message': 'Plan done'},
                {'type': 'stage', 'stage': 'implementation', 'task_id': 'task-1', 'state': 'running', 'message': 'Working on task-1'},
                {'type': 'output', 'stage': 'implementation', 'task_id': 'task-1',
                 'text': '\n'.join(f'log line {i}' for i in range(120)) + '\n'},
            ])
            await pilot.pause(0.2)

            app.select_card('planning:overview')
            await pilot.pause()
            self.assertEqual(app.selected, 'planning:overview')
            self.assertTrue(app._selection_pinned)

            backend.events.append({
                'type': 'stage', 'stage': 'checks', 'task_id': 'task-1',
                'state': 'running', 'message': 'Running checks',
            })
            await pilot.pause(0.2)
            self.assertEqual(app.selected, 'planning:overview')

            await pilot.click('#view-active')
            await pilot.pause()
            self.assertFalse(app._selection_pinned)
            self.assertEqual(app.live.cards[app.selected].state, 'running')

            app.select_card('implementation:task-1')
            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-raw')
            await pilot.pause(0.1)
            log = app._ui('#inspector', RichLog)
            log.scroll_to(y=0, animate=False)
            await pilot.pause(0.1)
            self.assertFalse(log.is_vertical_scroll_end)

            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-follow')
            await pilot.pause(0.1)
            self.assertTrue(app._inspector_follow)
            self.assertTrue(log.is_vertical_scroll_end)

            await pilot.resize_terminal(100, 30)
            await pilot.pause(0.2)
            self.assertTrue(app._inspector_follow)
            self.assertTrue(log.is_vertical_scroll_end)

    async def test_activity_summary_hides_internal_metadata_and_toggles_details_raw_stages(self):
        from codex_flow.tui import FlowApp

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            backend.events.extend([
                {
                    'type': 'stage', 'stage': 'implementation', 'task_id': 'task-1',
                    'state': 'running', 'provider': 'codex',
                    'agent_id': 'worker-1', 'parent_agent_id': 'controller',
                    'attempt_id': 'att-42', 'cwd': '/tmp/wt-42', 'file': 'src/app.py',
                    'command': ['powershell.exe', '-NoProfile', '-Command', 'Get-Content fixture.txt'],
                    'message': 'Implementing feature',
                },
                {
                    'type': 'stage', 'stage': 'implementation', 'task_id': 'task-1',
                    'state': 'queued', 'provider': 'codex',
                    'agent_id': 'child-1', 'parent_agent_id': 'worker-1',
                    'message': 'Queued child subtask',
                },
                {
                    'type': 'output', 'stage': 'implementation', 'task_id': 'task-1',
                    'agent_id': 'worker-1', 'parent_agent_id': 'controller',
                    'text': 'RAW_TECHNICAL_OUTPUT_LINE\n',
                },
            ])
            await pilot.pause(0.2)
            app.select_card('implementation:task-1')
            await pilot.pause()

            summary_text = self._log_text(app)
            self.assertNotIn('att-42', summary_text)
            self.assertNotIn('/tmp/wt-42', summary_text)
            self.assertNotIn('worker-1', summary_text)
            self.assertNotIn('RAW_TECHNICAL_OUTPUT_LINE', summary_text)
            self.assertNotIn('-NoProfile', summary_text)

            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-details')
            await pilot.pause()
            details_text = self._log_text(app)
            self.assertTrue(
                'att-42' in details_text or 'worker-1' in details_text or '/tmp/wt-42' in details_text,
                f'Expected technical context in #view-details output: {details_text!r}',
            )

            if not app._activity_tools:
                await pilot.click('#view-tools')
                await pilot.pause()
            await pilot.click('#view-raw')
            await pilot.pause(0.1)
            raw_text = self._log_text(app)
            self.assertIn('RAW_TECHNICAL_OUTPUT_LINE', raw_text)

            child_widget = app._cards.get('implementation:task-1:child-1')
            self.assertIsNotNone(child_widget)
            initial_child_display = child_widget.display
            await pilot.click('#view-stages')
            await pilot.pause()
            self.assertNotEqual(child_widget.display, initial_child_display)

    async def test_idle_summary_and_hidden_placeholder_cards(self):
        from codex_flow.tui import FlowApp

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            inspector_text = self._log_text(app)
            self.assertIn('no work running', inspector_text.casefold())
            self.assertNotIn('not reported', inspector_text.casefold())
            self.assertNotIn('Attempt: —', inspector_text)
            self.assertNotIn('Worktree: —', inspector_text)
            self.assertNotIn('File: —', inspector_text)

            placeholders = (
                'planning:overview', 'implementation:overview', 'checks:overview',
                'repair:overview', 'review:overview', 'integration:overview',
            )
            for key in placeholders:
                self.assertIn(key, app.live.cards)
                if key in app._cards:
                    self.assertFalse(app._cards[key].display, f'{key} should be hidden when idle')

    async def test_plain_approval_plan_summary_and_exact_run_hash_preserved(self):
        from codex_flow.tui import FlowApp
        from codex_flow.ui_dialogs import PlanDialog

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            backend.events.append({
                'type': 'run',
                'run': SimpleNamespace(
                    run_id='run-abc-123',
                    version=1,
                    events=({
                        'type': 'plan_ready',
                        'approval_hash': 'hash-xyz-987',
                        'plan': {
                            'requirements': [{'id': 'r1', 'description': 'Add login validation'}],
                            'tasks': [{
                                'id': 't1',
                                'description': 'Implement validator',
                                'write_scopes': ['src/auth.py'],
                                'dependencies': [],
                                'risk': 'low',
                            }],
                            'checks': [{'id': 'unit', 'argv': ['pytest']}],
                        },
                    },),
                ),
            })
            for _ in range(30):
                await pilot.pause(.05)
                if app.live.state == 'awaiting_approval' and self._log_text(app):
                    break

            inspector_text = self._log_text(app)
            self.assertNotIn('"write_scopes"', inspector_text)
            self.assertNotIn('"requirements":', inspector_text)
            self.assertEqual(app._ui('#inspector').scroll_y, 0)
            self.assertTrue(
                'Add login validation' in inspector_text or 'Implement validator' in inspector_text,
                f'Expected plain approval plan summary, got: {inspector_text!r}',
            )

            await pilot.click('#ui-approve')
            await pilot.pause()
            self.assertIsInstance(app.screen, PlanDialog)
            self.assertEqual(app.screen.run_id, 'run-abc-123')
            self.assertEqual(app.screen.plan_hash, 'hash-xyz-987')

            await pilot.click('#confirm-plan')
            await pilot.pause()
            self.assertEqual(
                backend.inputs[-1],
                {'action': 'approve', 'run_id': 'run-abc-123', 'plan_hash': 'hash-xyz-987'},
            )

    async def test_stop_pause_controls_visible_while_running_and_cancel_requested_not_confirmed(self):
        from codex_flow.tui import FlowApp

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertFalse(app._ui('#ui-cancel').display)
            self.assertFalse(app._ui('#ui-pause').display)

            backend.events.append({
                'type': 'run',
                'run': SimpleNamespace(run_id='run-live-1', version=1, events=({'type': 'running'},)),
            })
            for _ in range(20):
                await pilot.pause(.05)
                if app.live.state == 'running' and app._ui('#ui-cancel').display:
                    break
            self.assertTrue(app._ui('#ui-cancel').display)
            self.assertTrue(app._ui('#ui-pause').display)

            await pilot.click('#ui-pause')
            await pilot.pause()
            self.assertNotEqual(app.live.state, 'paused')
            self.assertTrue(
                any(item in ({'action': 'pause', 'run_id': 'run-live-1'}, '/pause') for item in backend.inputs),
                f'Expected pause request in {backend.inputs!r}',
            )

            await pilot.click('#ui-cancel')
            await pilot.pause()
            self.assertNotEqual(app.live.state, 'cancelled')
            self.assertTrue(
                any(item in ({'action': 'cancel', 'run_id': 'run-live-1'}, '/cancel') for item in backend.inputs),
                f'Expected cancel request in {backend.inputs!r}',
            )

            backend.events.append({
                'type': 'run',
                'run': SimpleNamespace(run_id='run-live-1', version=2, events=({'type': 'cancelled'},)),
            })
            for _ in range(30):
                await pilot.pause(.05)
                if app.live.state == 'cancelled' and not app._ui('#ui-cancel').display:
                    break
            self.assertEqual(app.live.state, 'cancelled')
            self.assertFalse(app._ui('#ui-cancel').display)
            self.assertFalse(app._ui('#ui-pause').display)

    async def test_keyboard_focus_does_not_pin_until_explicit_selection(self):
        from codex_flow.tui import FlowApp, HistoryInput

        backend = StubBackend()
        app = FlowApp(backend)
        async with app.run_test(size=(120, 40)) as pilot:
            backend.events.extend([
                dict(type='stage', stage='planning', task_id='old', state='completed'),
                dict(type='stage', stage='implementation', task_id='current', state='running'),
            ])
            await pilot.pause(.2)
            app._ui(HistoryInput).value = 'keep this draft'
            app._cards['planning:old'].focus()
            await pilot.pause()
            self.assertFalse(app._selection_pinned)
            self.assertEqual(app.selected, 'implementation:current')
            await pilot.press('enter')
            self.assertTrue(app._selection_pinned)
            self.assertEqual(app.selected, 'planning:old')
            self.assertEqual(app._ui(HistoryInput).value, 'keep this draft')
            self.assertEqual(backend.inputs, [])

    async def test_paused_stopping_stopped_and_ready_for_review_are_distinct(self):
        from codex_flow.tui import FlowApp

        for width, height in ((120, 40), (60, 24)):
            with self.subTest(size=(width, height)):
                backend = StubBackend()
                app = FlowApp(backend)
                async with app.run_test(size=(width, height)) as pilot:
                    if width < 100:
                        await pilot.click('#ui-activity')
                    for version, kind, expected in (
                        (1, 'paused', 'Work is paused'),
                        (2, 'cancel_requested', 'stop request is being processed'),
                        (3, 'cancelled', 'confirmed that the run stopped'),
                        (4, 'completed', 'not been applied to your source checkout'),
                    ):
                        backend.events.append(dict(type='run', run=SimpleNamespace(
                            run_id='state-preview', version=version,
                            events=({'type': kind, 'candidate_fingerprint': 'internal-candidate-id'},))))
                        for _ in range(30):
                            await pilot.pause(.05)
                            if expected in ' '.join(self._log_text(app).split()):
                                break
                        self.assertIn(expected, ' '.join(self._log_text(app).split()))
                        self.assertNotIn('internal-candidate-id', self._log_text(app))
                        for identity in ('#attention', '#inspector'):
                            self._assert_visible_in_bounds(app, identity, width, height)
                    self._assert_visible_in_bounds(app, '#ui-diff', width, height)
                    self._assert_visible_in_bounds(app, '#ui-report', width, height)
                    self.assertEqual(backend.inputs, [])
