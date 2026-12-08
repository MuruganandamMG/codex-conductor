"""Textual owns terminal input and rendering; it never owns worker stdin."""
import asyncio
import json
from time import monotonic
from collections import deque

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, Horizontal, VerticalScroll, HorizontalScroll
from textual.widgets import Input, TextArea, RichLog, Static, Button

from .backend import HELP
from .live import LiveState, format_attention_summary, format_completed_summary, safe_text, TITLES
from .ui_theme import PAPER_THEME


SLASH_COMMANDS = tuple(dict.fromkeys(
    [line.split()[0] for line in HELP.splitlines() if line.startswith('/')]
    + ['/help', '/run', '/chat']
))
COMPOSER_HINT = 'Enter send · Shift+Enter new line · Alt+↑/↓ history'


class HistoryInput(TextArea):
    """Wrapping message editor with explicit send and session-local recall."""
    BINDINGS = [Binding('enter', 'send_message', show=False, priority=True),
                Binding('shift+enter', 'new_line', show=False, priority=True),
                Binding('ctrl+a', 'select_all', show=False),
                Binding('alt+up','history_previous',show=False),
                Binding('alt+down','history_next',show=False),
                Binding('up','draft_up',show=False), Binding('down','draft_down',show=False)]

    def __init__(self, **kwargs):
        super().__init__(soft_wrap=True, tab_behavior='focus', show_line_numbers=False,
                         highlight_cursor_line=False, **kwargs)
        self._history = deque(maxlen=100)
        self.reset_history_navigation()

    @property
    def value(self):
        return self.text

    @value.setter
    def value(self, value):
        self.load_text(value)
        self.move_cursor(self.document.end)

    def action_send_message(self):
        self.app._send_message(self)

    def action_new_line(self):
        self.insert('\n')

    def on_paste(self, event):
        # TextArea inserts the complete payload; don't bubble it to the app,
        # which may forward an unmarked paste back to the focused editor.
        event.stop()

    def action_draft_up(self):
        if self.document.line_count == 1 and self.wrapped_document.height <= 1:
            self.action_history_previous()
        else:
            self.action_cursor_up()

    def action_draft_down(self):
        if self.document.line_count == 1 and self.wrapped_document.height <= 1:
            self.action_history_next()
        else:
            self.action_cursor_down()

    def reset_history_navigation(self):
        self._history_index = None
        self._history_draft = ''

    def remember(self, line):
        self.reset_history_navigation()
        if line.strip() and (not self._history or self._history[-1] != line):
            self._history.append(line)
            while sum(map(len,self._history)) > 65536:
                self._history.popleft()

    def action_history_previous(self):
        if not self._history: return
        if self._history_index is None:
            self._history_draft = self.value
            self._history_index = len(self._history)-1
        else:
            self._history_index = max(0,self._history_index-1)
        self.value = self._history[self._history_index]
        self.move_cursor(self.document.end)

    def action_history_next(self):
        if self._history_index is None: return
        self._history_index += 1
        if self._history_index == len(self._history):
            self.value = self._history_draft
            self.reset_history_navigation()
        else:
            self.value = self._history[self._history_index]
        self.move_cursor(self.document.end)


class StageCard(Static, can_focus=True):
    BINDINGS = [Binding('enter', 'select', show=False), Binding('space', 'select', show=False)]
    def __init__(self, card):
        super().__init__(Text(''), classes='stage-card', markup=False)
        self.card_key = card.key
        self.last_revision = -1
        self.last_text = None

    def refresh_card(self, card, selected):
        self.set_class(selected, 'selected')
        self.set_class(card.state == 'running', 'running')
        self.set_class(card.state in ('failed','blocked'), 'failed')
        if self.last_revision == card.revision: return
        self.last_revision = card.revision
        child = card.parent_agent_id not in ('', 'controller')
        label = TITLES.get(card.stage, card.stage)
        marker = '●' if card.state == 'running' else '✓' if card.state in ('completed', 'passed') else '!' if card.state in ('failed', 'blocked') else '·'
        state = {'queued': 'Not started', 'running': 'Working', 'completed': 'Done',
                 'blocked': 'Needs attention'}.get(card.state, card.state.replace('_', ' ').capitalize())
        text = f'{"  ↳ " if child else ""}{marker} {label}\n{state}'
        if card.message and card.task_id != 'overview': text += ' · ' + card.message.splitlines()[0]
        self.styles.height = 2
        self.tooltip = safe_text(card.title + '\n' + '\n'.join(card.lines()))
        if text != self.last_text:
            self.last_text = text
            self.update(Text(text,no_wrap=True,overflow='ellipsis'))

    def action_select(self): self.app.select_card(self.card_key)

    def on_click(self):
        self.focus()
        self.app.select_card(self.card_key)


class PaneDivider(Static, can_focus=True):
    """Mouse and keyboard resizing without moving focus into either pane."""
    BINDINGS = [Binding('left', 'adjust(-2)', show=False),
                Binding('right', 'adjust(2)', show=False),
                Binding('home', 'reset', show=False)]

    def __init__(self):
        super().__init__('', id='pane-divider')
        self.dragging = False
        self.tooltip = 'Drag to resize · Left/Right to adjust · Home to reset'

    def on_mouse_down(self, event):
        if event.button == 1:
            self.dragging = True
            self.capture_mouse()
            self.focus()
            self.set_class(True, 'dragging')
            event.stop()

    def on_mouse_move(self, event):
        if self.dragging:
            region = self.app._ui('#workspace').content_region
            self.app.resize_panes((event.screen_x - region.x) / max(1, region.width - 3))
            event.stop()

    def on_mouse_up(self, event):
        if self.dragging:
            self.dragging = False
            self.capture_mouse(False)
            self.set_class(False, 'dragging')
            event.stop()

    def action_adjust(self, amount):
        self.app.resize_panes(self.app._pane_ratio + amount / 100)

    def action_reset(self):
        self.app.resize_panes(.4)


class FlowApp(App):
    TITLE = 'Codex Conductor'
    ENABLE_COMMAND_PALETTE = False
    CSS = '''
    Screen {
        background: #f5f2eb; color: #272b35;
        scrollbar-size: 1 1; scrollbar-color: #bbb7ad; scrollbar-background: #eeeae1;
    }
    #topbar {
        height: 3; padding: 0 2; align-vertical: middle;
        background: #fffdf8; border-bottom: solid #d8d4c9;
    }
    #brand { width: 18; height: 1; color: #c35435; text-style: bold; }
    #heading { width: 1fr; height: 1; text-wrap: nowrap; text-overflow: ellipsis; text-style: bold; }
    #pipeline {
        width: auto; max-width: 45%; height: 1; padding: 0 1;
        background: #e5ebf3; color: #335f93; text-wrap: nowrap; text-overflow: ellipsis;
    }
    #approval-mode { width: auto; height: 1; margin-left: 1; color: #697181; }
    #toolbar { height: 2; padding: 0 2; align-vertical: middle; scrollbar-size: 0 0; }
    #activity-heading { height: 1; color: #272b35; text-style: bold; }
    #activity-status { height: auto; max-height: 2; color: #335f93; margin-bottom: 1; }
    #attention { height: auto; max-height: 4; padding: 0 1; background: #f5dfcf; color: #803b24; }
    #next-actions { height: 2; align-vertical: middle; scrollbar-size: 1 0; }
    #activity-navigation { height: 2; margin: 1 0 0 0; layout: grid; grid-size: 2; grid-columns: 1fr 1fr; }
    #activity-navigation Button { width: 1fr; margin: 0; text-align: left; }
    #workspace { height: 1fr; padding: 0 2; }
    #chat { width: 1fr; height: 1fr; min-height: 6; background: #fffdf8; border: round #d8d4c9; }
    #conversation-heading { height: 2; padding: 0 2; color: #272b35; text-style: bold; }
    #feed { height: 1fr; min-height: 3; border: none; padding: 0 2; background: #fffdf8; scrollbar-gutter: stable; overflow-x: hidden; }
    #workbench { width: 40%; height: 1fr; layout: vertical; }
    #pane-divider { width: 3; height: 1fr; border-left: solid #d8d4c9; margin-left: 1; }
    #pane-divider:hover, #pane-divider:focus, #pane-divider.dragging { border-left: solid #335f93; background: #e5ebf3; }
    Screen.compact #pane-divider { display: none; }
    #overview {
        width: 1fr; height: auto; max-height: 10; border: none; background: #eeeae1;
        border-title-color: #697181; padding: 0 1; margin-bottom: 1;
    }
    #cards { height: auto; }
    .stage-card {
        height: 2; border-left: solid #d8d4c9; padding: 0 1; overflow: hidden;
        color: #697181; text-wrap: nowrap; text-overflow: ellipsis;
    }
    .stage-card.running { color: #335f93; }
    .stage-card.failed { color: #b33e39; }
    .stage-card.selected { border-left: solid #c35435; background: #f5dfcf; color: #803b24; }
    .stage-card:focus { border-left: solid #335f93; background: #e5ebf3; color: #335f93; }
    #terminal { width: 1fr; height: 1fr; min-height: 5; }
    #terminal-actions { height: 2; layout: grid; grid-size: 2; grid-columns: 1fr 1fr; background: #eeeae1; }
    #terminal-actions Button { width: 1fr; margin: 0; padding: 0 1; text-align: left; }
    #inspector {
        height: 1fr; min-height: 3; border: round #d8d4c9; background: #fffdf8;
        border-title-color: #335f93; border-subtitle-color: #697181; padding: 0 1; scrollbar-gutter: stable; overflow-x: hidden;
    }
    #shortcuts { height: 1; padding: 0 1; color: #697181; text-wrap: nowrap; text-overflow: ellipsis; }
    #compose-row { height: 6; margin: 1 1 0 1; }
    #composer { width: 1fr; height: 6; border: round #d8d4c9; background: #fffdf8; padding: 0 1; }
    #composer:focus { border: round #335f93; }
    #composer > .input--placeholder { color: #697181; }
    .toolbar-button {
        height: 1; border: none; width: auto; min-width: 0; margin-right: 1;
        padding: 0 1; background: transparent; color: #555d6a;
    }
    .toolbar-button:hover, .toolbar-button:focus { background: #e5ebf3; color: #335f93; }
    .is-active { background: #f5dfcf; color: #803b24; text-style: bold; }
    .primary-action, #ui-send { background: #c35435; color: #fffdf8; text-style: bold; }
    .primary-action:hover, .primary-action:focus, #ui-send:hover, #ui-send:focus { background: #a94329; color: #ffffff; }
    #ui-send { width: 10; min-width: 10; height: 3; border: none; margin-left: 1; }
    #ui-conversation { display: none; }
    Screen.compact #brand { display: none; }
    Screen.compact #workspace { padding: 0 1; }
    Screen.compact #chat { width: 1fr; height: 1fr; }
    Screen.compact #conversation-heading { height: 1; padding: 0 1; }
    Screen.compact #feed { padding: 0 1; }
    Screen.compact #workbench { width: 1fr; height: 1fr; margin: 0; }
    Screen.compact #overview { max-height: 6; }
    Screen.compact #activity-status { margin-bottom: 0; max-height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    Screen.compact #activity-navigation { margin-top: 0; }
    Screen.compact #terminal { min-height: 4; }
    Screen.compact.needs-decision #overview { max-height: 3; margin-bottom: 0; }
    Screen.compact #ui-conversation { display: block; }
    Screen.compact #ui-models, Screen.compact #ui-runs { display: none; }
    Screen.compact #compose-row { margin: 0 1; }
    Screen.compact #toolbar { padding: 0 1; }
    Screen.compact #shortcuts { padding: 0 2; }
    '''
    BINDINGS = [Binding(key,action,label,priority=True) for key,action,label in (
        ('f6','next_card','Next card'),('shift+f6','previous_card','Previous card'),
        ('f2','toggle_raw','Structured / raw'),('f3','zoom','Zoom'),('f4','composer','Input'),
        ('f5','review_plan','Review plan'),
        ('escape','overview','Overview'),('ctrl+p','pause_run','Pause run'),
        ('ctrl+x','cancel_run','Cancel run'),('ctrl+c','interrupt','Copy / stop / close'),
        ('ctrl+pageup','older_log','Older log page'),('ctrl+pagedown','newer_log','Newer log page'),
        ('f7','follow_output','Follow output'),
        ('f8','models','Model settings'),
        ('f9','toggle_activity','Activity'),('f10','more_actions','More actions'),
        ('ctrl+q','close_terminal','Close safely'))]

    def __init__(self, backend):
        super().__init__()
        self.register_theme(PAPER_THEME)
        self.theme = PAPER_THEME.name
        self.backend = backend
        self.live = LiveState()
        self.selected = None
        self.zoomed = False
        self.activity_open = True
        self._compact = False
        self._pane_ratio = .4
        self._compact_activity = False
        self._show_all_stages = False
        self._show_technical = False
        self._activity_tools = False
        self.document = None
        self._details_document = None
        self._run_notice_document = None
        self._cards = {}
        self._attention_key = None
        self._inspector_revision = None
        self._close_future = None
        self._ctrl_c_count = 0
        self._ctrl_c_at = float('-inf')
        self._status_text = {}
        self._selection_pinned = False
        self._card_order = ()
        self._chat_messages = deque(maxlen=1000)
        self._chat_width = None
        self._chat_follow = True
        self._inspector_follow = True

    def compose(self) -> ComposeResult:
        with Horizontal(id='topbar'):
            yield Static('C / CONDUCTOR', id='brand')
            yield Static('', id='heading', markup=False)
            yield Static('', id='pipeline', markup=False)
            yield Static('', id='approval-mode', markup=False)
        with HorizontalScroll(id='toolbar'):
            for identity, label in (
                ('project', 'Project'), ('runs', 'Saved runs'), ('models', 'Models'),
                ('more', 'Run actions'), ('activity', 'Activity'), ('conversation', 'Conversation'),
            ):
                yield Button(label, id='ui-'+identity, classes='toolbar-button')
        with Horizontal(id='workspace'):
            with Vertical(id='workbench'):
                yield Static('Activity', id='activity-heading')
                yield Static('', id='activity-status', markup=False)
                yield Static('', id='attention', markup=False)
                with HorizontalScroll(id='next-actions'):
                    for identity, label in (
                        ('approve', 'Review plan'), ('details', 'View details'), ('resume', 'Resume'),
                        ('diff', 'View changes'), ('report', 'View report'),
                        ('pause', 'Pause'), ('cancel', 'Stop work'),
                    ):
                        yield Button(label, id='ui-'+identity, classes='toolbar-button')
                with Vertical(id='activity-navigation'):
                    yield Button('All steps', id='view-stages', classes='toolbar-button')
                    yield Button('Tools', id='view-tools', classes='toolbar-button')
                    yield Button('Follow current', id='view-active', classes='toolbar-button')
                with VerticalScroll(id='overview'):
                    yield Vertical(id='cards')
                with Vertical(id='terminal'):
                    with Vertical(id='terminal-actions'):
                        yield Button('Technical log', id='view-raw', classes='toolbar-button')
                        yield Button('Details', id='view-details', classes='toolbar-button')
                        yield Button('Hide steps', id='view-zoom', classes='toolbar-button')
                        yield Button('Latest output', id='view-follow', classes='toolbar-button')
                    yield RichLog(id='inspector',min_width=1,wrap=True,highlight=False,markup=False,max_lines=40000)
            yield PaneDivider()
            with Vertical(id='chat'):
                yield Static('Conversation', id='conversation-heading')
                yield RichLog(id='feed',min_width=1,wrap=True,highlight=False,markup=False,max_lines=1000)
                with Horizontal(id='compose-row'):
                    yield HistoryInput(placeholder='Ask about your project or describe a change…', id='composer')
                    yield Button('Send →', id='ui-send')
                yield Static(COMPOSER_HINT, id='shortcuts', markup=False)

    def _ui(self,*args):
        return getattr(self,'_main_screen',self.screen).query_one(*args)

    def on_mount(self):
        self._main_screen=self.screen
        self._ui('#overview').border_title = 'Activity / stages'
        self._ui('#composer').border_title = ''
        self._notice('Ask about your project, or describe a change to prepare a plan. Progress appears in Activity.')
        self._update_activity_view()
        self._refresh_status()
        self._status('#conversation-heading', 'Conversation · Context 0%')
        self._resize_layout(self.size.width)
        self.backend.start()
        self._ui(HistoryInput).focus()
        self._refresh_timer = self.set_interval(.1,self.refresh_events)

    def on_unmount(self):
        if hasattr(self,'_refresh_timer'): self._refresh_timer.stop()

    def on_resize(self, event):
        if hasattr(self, '_main_screen'):
            self._resize_layout(event.size.width)

    def _resize_layout(self, width):
        self._layout_width = width
        self._compact = width < 100
        self._main_screen.set_class(self._compact, 'compact')
        self.resize_panes(self._pane_ratio)
        self._update_activity_view()

    def resize_panes(self, ratio):
        if self._compact:
            self._ui('#workbench').styles.width = '1fr'
            return
        available = max(1, getattr(self, '_layout_width', self.size.width) - 4)
        minimum = min(.4, 30 / available)
        self._pane_ratio = max(minimum, min(1 - minimum - 4 / available, ratio))
        self._ui('#workbench').styles.width = f'{self._pane_ratio * 100:.2f}%'

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id!='composer': return
        self._send_message(event.input)

    def on_input_changed(self, event: Input.Changed):
        if event.input.id != 'composer':
            return
        prefix = event.value.casefold()
        matches = [command for command in SLASH_COMMANDS if prefix.startswith('/') and command.startswith(prefix)]
        hint = '  ·  '.join(matches[:3]) + '  ·  → to complete' if matches else COMPOSER_HINT
        self._ui('#shortcuts', Static).update(hint)

    def on_text_area_changed(self, event: TextArea.Changed):
        if event.text_area.id != 'composer': return
        prefix = event.text_area.text.casefold()
        matches = [command for command in SLASH_COMMANDS if prefix.startswith('/') and command.startswith(prefix)]
        self._ui('#shortcuts', Static).update('  ·  '.join(matches[:3]) if matches else COMPOSER_HINT)

    def _send_message(self, composer):
        line = composer.value.strip()
        if not line or self._close_future is not None: return
        composer.remember(line)
        composer.clear()
        if line in ('/exit','/quit'):
            self.action_close_terminal()
            return
        if line in ('/model', '/models'):
            self.run_worker(self.action_models(), group='model-settings', exclusive=True)
            return
        if line == '/permissions':
            self._run_ui_action('permissions')
            return
        self._notice('You · ' + line)
        if self.live.state == 'awaiting_approval' and line.casefold().strip(' .!') in ('go', 'go ahead', 'review plan', 'yup', 'yes', 'ok', 'okay'):
            self.action_review_plan()
            return
        self._submit(line)

    def _submit(self,line):
        if self._close_future is not None: return
        try: self.backend.submit(line)
        except Exception as error: self._notice(str(error))

    def _notice(self, text):
        log = self._ui('#feed',RichLog)
        text = safe_text(text)[:65536]
        self._chat_messages.append(text)
        while sum(map(len,self._chat_messages)) > 262144: self._chat_messages.popleft()
        log.write(self._message_text(text), width=log.scrollable_content_region.width or None,
                  scroll_end=log.is_vertical_scroll_end)

    @staticmethod
    def _message_text(text):
        for prefix, label, color in (('You · ', 'YOU', '#c35435'),
                                     ('Assistant · ', 'CONDUCTOR', '#335f93')):
            if text.startswith(prefix):
                message = Text(label + '\n', style='bold ' + color, no_wrap=False, overflow='fold')
                message.append(text[len(prefix):] + '\n', style='not bold #272b35')
                return message
        return Text(text + '\n', style='#697181', no_wrap=False, overflow='fold')

    def _reflow_chat(self):
        log = self._ui('#feed',RichLog)
        width = log.scrollable_content_region.width
        if width <= 0: return
        if width == self._chat_width:
            self._chat_follow = log.is_vertical_scroll_end
            return
        self._chat_width = width
        follow, scroll = self._chat_follow, log.scroll_y
        log.clear()
        for text in self._chat_messages:
            log.write(self._message_text(text), width=width, scroll_end=False)
        if follow: log.scroll_end(animate=False)
        else: log.scroll_to(y=scroll,animate=False)

    def _ui_result(self,result):
        self.call_after_refresh(self.action_composer)
        if result:
            try: self.backend.submit_action(**result)
            except Exception as error: self._notice(str(error))

    async def action_models(self):
        from .ui_dialogs import ModelDialog

        if self.screen is not self._main_screen or self._close_future is not None:
            return
        try:
            settings = await asyncio.to_thread(self.backend.model_settings)
            hybrid = await asyncio.to_thread(self.backend.hybrid_settings) if hasattr(self.backend, "hybrid_settings") else None
        except (OSError, ValueError) as error:
            self._notice(str(error))
            return
        if self.screen is self._main_screen:
            self.push_screen(ModelDialog(*settings, load_catalog=self.backend.model_catalog, hybrid=hybrid), self._ui_result)

    def action_review_plan(self):
        from .ui_dialogs import PlanDialog

        if (self.screen is self._main_screen and self._close_future is None
                and self.live.state == 'awaiting_approval' and self.live.plan_hash):
            self.push_screen(PlanDialog(self.live.run_id, self.live.plan_hash, self.live.plan),
                             self._ui_result)

    def on_button_pressed(self,event):
        views = {'view-raw':self.action_toggle_raw,'view-zoom':self.action_zoom,
                 'view-follow':self.action_follow_output, 'view-active':self.action_follow_active,
                 'view-stages':self.action_toggle_stages, 'view-details':self.action_toggle_details,
                 'view-tools':self.action_activity_tools}
        if event.button.id in views:
            views[event.button.id]()
            return
        self._run_ui_action((event.button.id or '').removeprefix('ui-'))

    def _run_ui_action(self, action):
        from .ui_dialogs import PermissionsDialog, ProjectDialog

        if self._close_future is not None:
            return
        if action=='send':
            composer = self._ui('#composer', HistoryInput)
            composer.focus()
            self._send_message(composer)
        elif action=='activity': self.action_toggle_activity()
        elif action=='conversation': self.action_show_conversation()
        elif action=='more': self.action_more_actions()
        elif action=='models': self.run_worker(self.action_models(), group='model-settings', exclusive=True)
        elif action=='permissions':
            self.push_screen(PermissionsDialog(self.backend.repo, getattr(self.backend, 'auto_approve', False)),
                             self._ui_result)
        elif action=='project': self.push_screen(ProjectDialog(self.backend.repo),self._ui_result)
        elif action=='revise': self.push_screen(ProjectDialog(self.backend.repo,action='revise',run_id=self.live.run_id),self._ui_result)
        elif action=='approve': self.action_review_plan()
        elif action=='details':
            if self._details_document:
                self.document = self._details_document
                self.zoomed=True
                self._inspector_revision=None
                self._show_inspector()
            else: self.action_zoom()
        elif action=='agents':
            lines=['Execution providers','Codex · enabled, capability-checked CLI execution',
                   'Gemini via agy · planning, execution, repair and review advice · /hybrid on or off',
                   '\nFlow controller → stage agents / isolated workers']
            for card in self.live.cards.values():
                if card.agent_id:
                    lines.append(f'{TITLES.get(card.stage,card.stage)} · {card.provider} · {card.task_id} · {card.state}\n  Agent: {card.agent_id}\n  Parent: {card.parent_agent_id or "not reported"}')
            lines.append('\nNested Codex agents are currently disabled by verified worker controls. Future adapters must report parent/child identities; planned agents are not running processes.')
            self.document={'title':'Agents and provider support','text':'\n'.join(lines)}
            self.zoomed=True; self._inspector_revision=None; self._show_inspector()
        elif action in ('runs', 'resume', 'pause', 'cancel', 'diff', 'report', 'decisions'):
            values={} if action=='runs' else {'run_id':self.live.run_id}
            self._ui_result(dict(action=action,**values))

    def action_more_actions(self):
        from .ui_dialogs import ActionsDialog

        if self.screen is not self._main_screen or self._close_future is not None:
            return
        run_id = self.live.run_id

        def choose(action):
            if action is None:
                self.action_composer()
            elif action in ('details', 'agents', 'permissions', 'models', 'runs') or run_id == self.live.run_id:
                self._run_ui_action(action)
            else:
                self._notice('The selected run changed. Open More again to choose an action.')
                self.action_composer()

        self.push_screen(ActionsDialog(run_id is not None, self._details_document is not None), choose)

    def _status(self,identity,text):
        text = safe_text(text)
        if self._status_text.get(identity) != text:
            self._status_text[identity] = text
            self._ui(identity,Static).update(Text(text))

    async def refresh_events(self):
        if not self.is_running or not self._main_screen.query('#cards'): return
        for event in self.backend.drain():
            kind = event.get('type')
            if kind in ('answer','notice','error'):
                self._notice(('Assistant · ' if kind == 'answer' else '') + event.get('message',''))
                if event.get('attention'):
                    self.document = {'title':'Execution requires attention','text':event.get('message','')+
                                     '\n\nUse Retry / Resume to recover eligible work, or Cancel run to request a safe stop.'}
                    self._details_document = self.document
                    self._inspector_revision = None
                    self._open_activity(reveal=False)
            elif kind == 'document':
                self.document, self.zoomed = event, True
                self._inspector_revision = None
                self._show_inspector()
            elif kind == 'ui_options':
                from .ui_dialogs import ChoiceDialog
                self.push_screen(ChoiceDialog(event['action'],event['items'],event.get('run_id')),self._ui_result)
            elif kind == 'context':
                self._status('#conversation-heading', f"Conversation · {event.get('status', 'Context 0%')}")
            elif kind == 'project':
                self.live=LiveState()
                self._status('#conversation-heading', 'Conversation · Context 0%')
                self._details_document = None
                self._run_notice_document = None
                self.selected = None
                self._selection_pinned = False
                self._restore_split_view()
                for widget in self._cards.values(): await widget.remove()
                self._cards.clear()
            else:
                previous = self.live.run_id
                self.live.consume(event)
                if kind == 'output' and self.document and self.document.get('follow_tail') and self.document.get('attempt_id') == event.get('attempt_id'):
                    self.document['text'] = (self.document['text'] + f'\n--- live {event.get("stream","output")} ---\n' + safe_text(event.get('text','')))[-32768:]
                    self.document['revision'] = self.document.get('revision',0)+1
                if kind == 'run' and previous and previous != self.live.run_id:
                    self.selected = None
                    self._selection_pinned = False
                    self._details_document = None
                    self._run_notice_document = None
                    self._restore_split_view()
                    for widget in self._cards.values(): await widget.remove()
                    self._cards.clear()
        if not self._main_screen.query('#cards'): return
        grid = self._ui('#cards',Vertical)
        for card in self.live.ordered_cards():
            key = card.key
            if key not in self._cards:
                widget = StageCard(card)
                await grid.mount(widget)
                self._cards[key] = widget
                if self.selected is None: self.selected = key
            self._cards[key].refresh_card(card,key == self.selected)
        for key in set(self._cards) - set(self.live.cards): await self._cards.pop(key).remove()
        ordered = self.live.ordered_cards()
        if self.selected not in self.live.cards or not self._selection_pinned:
            selection = next((card.key for card in ordered if card.state == 'running'), ordered[0].key if ordered else None)
            if self.selected != selection:
                self.selected = selection
                self._inspector_revision = None
        order = tuple(card.key for card in ordered)
        if order != self._card_order:
            grid.sort_children(key=lambda widget: order.index(widget.card_key))
            self._card_order = order
        for key,widget in self._cards.items(): widget.set_class(key == self.selected,'selected')
        if not self.is_running or not self._main_screen.query('#heading'): return
        self._refresh_status()
        self._refresh_inspector()
        self._reflow_chat()
        if self._close_future is not None and self._close_future.done():
            try: self._close_future.result()
            except Exception as error:
                self._notice(f'Close requires attention: {error}')
                self._close_future = None
                return
            self.exit(0)

    def _refresh_status(self):
        state, message = self.live.state, None
        self._main_screen.set_class(state in ('awaiting_approval', 'needs_attention', 'failed'), 'needs-decision')
        repo = self.backend.repo
        self._status('#heading', str(repo.name or repo))
        self._ui('#heading').tooltip = safe_text(str(repo))
        active = [TITLES.get(c.stage,c.stage) for c in self.live.cards.values() if c.state == 'running']
        status = {'idle': 'Ready', 'running': 'Working', 'awaiting_approval': 'Needs your review',
                  'needs_attention': 'Needs attention', 'failed': 'Work stopped',
                  'completed': 'Ready for review', 'paused': 'Paused',
                  'cancelling': 'Stopping…', 'cancelled': 'Stopped'}.get(state, state.replace('_', ' ').capitalize())
        if active and state in ('idle', 'running'):
            status = 'Working · ' + ', '.join(dict.fromkeys(active))
        elif state == 'idle' and self.live.run_id is None:
            status = 'Ready'
        self._status('#pipeline', status)
        self._ui('#pipeline').tooltip = f'Run {self.live.run_id}' if self.live.run_id else 'No work running'
        self._status('#approval-mode', 'Automatic approval' if getattr(self.backend, 'auto_approve', False) else 'Manual approval')
        actions = []
        if state == 'awaiting_approval':
            message = 'Review the plan’s scope and checks before approval.'
            if self.live.plan_hash: actions.append('approve')
        elif state in ('needs_attention','failed'):
            message = 'Work stopped and needs your attention. View the details before continuing.'
            actions.extend(('details', 'resume'))
            events = self.live.run.events if self.live.run is not None else ()
            attention = next((e for e in reversed(events) if e.get('type') == 'needs_attention'),{})
            if attention.get('reason') == 'planning-failed' and attention.get('category') == 'LockBusy':
                message = 'Planning is waiting for a model slot. Retry when capacity is available.'
            elif not self.live.plan and (attention.get('reason') == 'invalid-output' or
                    (attention.get('reason') == 'planning-failed' and str(attention.get('detail','')).startswith('invalid-output'))):
                message = 'The planning output failed validation. View the details before retrying.'
            elif not self.live.plan:
                message = 'Planning stopped. View the details before retrying.'
            if self.live.attention == 'repair-budget-exhausted':
                message = 'Automatic fixes reached their limit. Review the problem before continuing.'
            spawned={e.get('attempt_id') for e in events if e.get('type')=='worker_spawned'}
            finished={e.get('attempt_id') for e in events if e.get('type')=='attempt_finished'}
            for card in self.live.cards.values():
                if card.state == 'running' and card.attempt_id not in spawned-finished:
                    card.state, card.message = 'blocked', 'Stopped at a run attention boundary'
                    card.revision += 1
        elif state == 'completed':
            message = 'Changes are ready for review. Your source checkout has not been updated.'
            actions.extend(('diff', 'report'))
        elif state == 'paused':
            message = 'Resume when you’re ready to continue the approved run.'
            actions.extend(('resume', 'cancel'))
        elif state == 'cancelling': message = 'Waiting for the run’s processes to stop.'
        elif state == 'cancelled': message = 'The controller confirmed that the run stopped.'
        if self.live.run_id and (state == 'running' or (active and state == 'idle')):
            actions.extend(('pause', 'cancel'))
        if not actions and self._details_document and state in ('idle', 'running'):
            actions.append('details')
        key = (self.live.run_id,state,self.live.plan_hash,self.live.attention)
        self._status('#attention', message or '')
        for identity, show in (('#attention', bool(message)), ('#next-actions', bool(actions))):
            widget = self._ui(identity)
            if widget.display != show: widget.display = show
        for action in ('approve', 'details', 'resume', 'diff', 'report', 'pause', 'cancel'):
            button = self._ui('#ui-'+action, Button)
            show = action in actions
            if button.display != show: button.display = show
            button.set_class(bool(actions) and action == actions[0], 'primary-action')
        resume = self._ui('#ui-resume', Button)
        resume_label = 'Resume' if state == 'paused' else 'Retry planning' if not self.live.plan else 'Continue'
        if str(resume.label) != resume_label: resume.label = resume_label
        if key != self._attention_key:
            self._attention_key = key
            if self._run_notice_document is not None and self.document is self._run_notice_document:
                self.document = self._inspector_revision = None
            self._run_notice_document = None
            if state in ('awaiting_approval','needs_attention','failed','completed'):
                self._notice(message or state)
                if state == 'awaiting_approval':
                    self.document = {'title':'Plan approval','text':self.live.plan_summary(),
                                     'technical_text': self.live.plan_text()}
                elif state in ('needs_attention','failed'):
                    events = [e for e in (self.live.run.events if self.live.run is not None else ()) if e.get('type') in ('needs_attention','review_recorded','checks_recorded','attempt_finished')][-6:]
                    self.document = {'title':'What needs attention',
                                     'text':format_attention_summary(self.live.run, message),
                                     'technical_text':json.dumps(events,indent=2,ensure_ascii=False)}
                    self._details_document = self.document
                else:
                    text = (format_completed_summary(self.live.run, self.live.candidate)
                            if self.live.run is not None
                            else 'The proposed changes are ready.\n\nChoose View changes to inspect the patch, or View report for the verification evidence.\n\nThese changes have not been applied to your source checkout.')
                    self.document = {'title':'Ready for review',
                                     'text':text,
                                     'technical_text':f'Candidate fingerprint: {self.live.candidate}'}
                self._run_notice_document = self.document
                self._inspector_revision = None
                if state in ('needs_attention', 'failed'):
                    self._open_activity(reveal=False)
        self._update_activity_view()

    def select_card(self, key):
        if key not in self.live.cards: return
        self._open_activity()
        self._selection_pinned = True
        self.selected, self.document = key, None
        self._show_technical = False
        self._inspector_revision = None
        for identity,widget in self._cards.items(): widget.set_class(identity == key,'selected')
        if key in self._cards and not self.zoomed: self._cards[key].scroll_visible()
        self._refresh_inspector()
        self._refresh_stage_visibility()

    def _select_offset(self, offset):
        if len(self.screen_stack)>1: return
        keys = [card.key for card in self.live.ordered_cards() if self._card_visible(card)]
        if keys:
            self._open_activity()
            index = keys.index(self.selected) if self.selected in keys else 0
            self.select_card(keys[(index + offset) % len(keys)])

    def action_next_card(self): self._select_offset(1)
    def action_previous_card(self): self._select_offset(-1)

    def action_toggle_raw(self):
        if len(self.screen_stack)>1: return
        if self.selected not in self.live.cards: return
        self._open_activity()
        card = self.live.cards[self.selected]
        card.raw_mode = not card.raw_mode
        card.revision += 1
        self.document = self._inspector_revision = None
        self._show_technical = False
        if self.zoomed and card.raw_mode: self._load_raw(card)
        self._refresh_inspector()

    def action_zoom(self):
        if len(self.screen_stack)>1: return
        if self.selected is None: return
        if self.zoomed:
            self.action_overview()
            return
        self.zoomed, self._inspector_revision = True, None
        self._show_inspector()
        self._ui('#inspector',RichLog).focus()
        card = self.live.cards.get(self.selected)
        if card and card.raw_mode: self._load_raw(card)

    def _load_raw(self,card):
        # Standalone questions intentionally have no retained on-disk transcript.
        if card.stage != 'conversation' and card.attempt_id:
            self._submit('/log ' + card.attempt_id)

    def _page_log(self,offset):
        if self.document and 'page' in self.document:
            page = max(0,min(self.document['pages']-1,self.document['page']+offset))
            self._submit(f'/log {self.document["attempt_id"]} {page}')

    def action_older_log(self): self._page_log(-1)
    def action_newer_log(self): self._page_log(1)

    def _show_inspector(self):
        self._open_activity()
        self._refresh_inspector()

    def _open_activity(self, *, reveal=True):
        self.activity_open = True
        if self._compact and reveal: self._compact_activity = True
        self._update_activity_view()

    def _update_activity_view(self):
        activity_visible = self._compact_activity if self._compact else self.activity_open
        divider = self._ui('#pane-divider')
        show_divider = not self._compact and activity_visible
        if divider.display != show_divider: divider.display = show_divider
        for identity, show in (('#workbench', activity_visible), ('#chat', not self._compact or not self._compact_activity)):
            widget = self._ui(identity)
            if widget.display != show: widget.display = show
        self._refresh_stage_visibility()
        button = self._ui('#ui-activity', Button)
        needs_action = self.live.state in ('awaiting_approval', 'needs_attention', 'failed')
        activity_label = 'Activity !' if needs_action and not activity_visible else 'Activity'
        if str(button.label) != activity_label: button.label = activity_label
        button.tooltip = 'Show or hide Activity (F9)'
        button.set_class(activity_visible, 'is-active')
        self._ui('#ui-conversation', Button).set_class(self._compact and not self._compact_activity, 'is-active')
        zoom = self._ui('#view-zoom', Button)
        zoom_label = 'Show steps' if self.zoomed else 'Hide steps'
        if str(zoom.label) != zoom_label: zoom.label = zoom_label

    def _card_visible(self, card):
        if self._show_all_stages: return True
        if card.task_id == 'overview': return False
        return card.parent_agent_id in ('', 'controller') or card.key == self.selected

    def _refresh_stage_visibility(self):
        visible = False
        for key, widget in self._cards.items():
            card = self.live.cards.get(key)
            show = card is not None and self._card_visible(card)
            if widget.display != show: widget.display = show
            visible |= show
        deciding = self.live.state in ('awaiting_approval', 'needs_attention', 'failed')
        overview = self._ui('#overview')
        show = visible and not self.zoomed and (not deciding or self._show_all_stages)
        if overview.display != show: overview.display = show
        stages = self._ui('#view-stages', Button)
        label = 'Relevant steps' if self._show_all_stages else 'All steps'
        if str(stages.label) != label: stages.label = label

    def action_toggle_stages(self):
        self._show_all_stages = not self._show_all_stages
        self._refresh_stage_visibility()

    def action_activity_tools(self):
        self._activity_tools = not self._activity_tools
        if not self._activity_tools:
            self._show_technical = False
            card = self.live.cards.get(self.selected)
            if card and card.raw_mode:
                card.raw_mode = False
                card.revision += 1
        self._inspector_revision = None
        self._refresh_inspector()

    def action_toggle_details(self):
        card = self.live.cards.get(self.selected)
        if card and card.raw_mode:
            card.raw_mode = False
            card.revision += 1
        self._show_technical = not self._show_technical
        self._inspector_revision = None
        self._refresh_inspector()

    def action_follow_active(self):
        if len(self.screen_stack)>1: return
        self._selection_pinned = False
        self._show_technical = False
        self.document = self._run_notice_document
        active = next((card for card in self.live.ordered_cards() if card.state == 'running'), None)
        if active is not None: self.selected = active.key
        self._inspector_revision = None
        self._inspector_follow = True
        self._open_activity()
        self._refresh_inspector()

    def action_show_conversation(self):
        if self.screen is not self._main_screen: return
        self._compact_activity = False
        self._update_activity_view()
        self._ui('#composer', HistoryInput).focus()

    def action_toggle_activity(self):
        if self.screen is not self._main_screen: return
        if self._compact:
            self._compact_activity = not self._compact_activity
        else:
            self.activity_open = not self.activity_open
        self._update_activity_view()
        if (self._compact and not self._compact_activity) or not self.activity_open: self.action_composer()

    def action_follow_output(self):
        if len(self.screen_stack)>1: return
        self._open_activity()
        self._inspector_follow = True
        self._ui('#inspector',RichLog).scroll_end(animate=False, immediate=True)

    def _refresh_inspector(self):
        log = self._ui('#inspector',RichLog)
        card = self.live.cards.get(self.selected)
        reported = [item for item in self.live.ordered_cards() if item.task_id != 'overview']
        active = next((item for item in reported if item.state == 'running'), None)
        if self._selection_pinned and card is not None:
            context = ('Viewing earlier step · ' if active and active.key != card.key else 'Viewing selected step · ') + TITLES.get(card.stage, card.stage)
        elif self.live.run_id and self.live.state not in ('idle', 'running'):
            context = {'awaiting_approval': 'Waiting for your review', 'completed': 'Ready for your review',
                       'paused': 'Work is paused', 'cancelling': 'Stopping work…', 'cancelled': 'Work stopped',
                       'failed': 'Work needs attention', 'needs_attention': 'Work needs attention'}.get(self.live.state, 'Waiting for the next step')
        elif active:
            context = 'Current work · ' + TITLES.get(active.stage, active.stage)
        else:
            context = 'No work running'
        self._status('#activity-status', context)
        follow_button = self._ui('#view-active', Button)
        follow_button.disabled = not self._selection_pinned
        if follow_button.display != self._selection_pinned: follow_button.display = self._selection_pinned
        idle = not reported and self.live.run_id is None
        tools = self._ui('#terminal-actions')
        show_tools = self._activity_tools and (not idle or self.document is not None)
        if tools.display != show_tools: tools.display = show_tools
        tools_button = self._ui('#view-tools', Button)
        tools_label = 'Hide tools' if self._activity_tools else 'Tools'
        if str(tools_button.label) != tools_label: tools_button.label = tools_label
        if self.document is not None:
            revision, title = ('document',id(self.document),self.document.get('revision',0),self._show_technical,log.scrollable_content_region.width), self.document.get('title','Document')
            text = ('Path: ' + self.document['path'] + '\n' if self.document.get('path') else '')
            text += self.document.get('text','')
            if self._show_technical:
                text += '\n\nTechnical details\n' + self.document.get('technical_text', 'No additional technical details reported.')
        elif self.live.state in ('paused', 'cancelling', 'cancelled') and not self._selection_pinned and not self._show_technical:
            title, text = {
                'paused': ('Work paused', 'Work is paused.\n\nChoose Resume to continue the approved plan, or Stop work to end the run.'),
                'cancelling': ('Stopping work', 'The stop request is being processed.\n\nWaiting for the controller to confirm that the run has stopped.'),
                'cancelled': ('Work stopped', 'The controller confirmed that the run stopped.\n\nYou can ask another question or describe a new change in Conversation.'),
            }[self.live.state]
            revision = ('run-state', self.live.run_id, self.live.state, log.scrollable_content_region.width)
        elif idle:
            revision, title = ('idle', self._show_all_stages, log.scrollable_content_region.width), 'Getting started'
            text = 'No work running.\n\nAsk a question about your project on the right, or describe a change to prepare a plan.\n\nFor changes: plan → make changes → check work → review.\n\nYour approval settings are shown in the top bar.'
        else:
            if card is None: return
            revision = (card.key,card.revision,card.raw_mode,self._show_technical,log.scrollable_content_region.width)
            title = TITLES.get(card.stage, card.stage)
            if card.raw_mode:
                title += ' · Technical log'
                text = 'Recent output (buffered)\n\n' + (''.join(card.raw) or 'Waiting for process output…')
            elif self._show_technical:
                text = '\n'.join(card.technical_lines())
            else:
                lines = list(card.summary_lines())
                if card.command and card.command in card.message:
                    lines[0] = 'Working on ' + TITLES.get(card.stage, card.stage).lower() + '.'
                text = '\n'.join(lines)
        toggle = self._ui('#view-raw',Button)
        label = 'Summary' if card and card.raw_mode else 'Technical log'
        if str(toggle.label) != label: toggle.label = label
        toggle.disabled = idle or card is None or card.task_id == 'overview'
        self._ui('#view-details', Button).disabled = idle and self.document is None
        details = self._ui('#view-details', Button)
        details_label = 'Summary' if self._show_technical else 'Details'
        if str(details.label) != details_label: details.label = details_label
        subtitle = '' if log.is_vertical_scroll_end else 'Scrolled up · Latest output'
        if str(log.border_subtitle) != subtitle: log.border_subtitle = subtitle
        if revision == self._inspector_revision:
            self._inspector_follow = log.is_vertical_scroll_end
            return
        same_source = self._inspector_revision is not None and self._inspector_revision[0] == revision[0]
        resized = self._inspector_revision is not None and self._inspector_revision[-1] != revision[-1]
        follow = (self._inspector_follow if resized else log.is_vertical_scroll_end) if same_source else True
        scroll = log.scroll_y
        if not same_source and self.document is not None and not self.document.get('follow_tail'):
            follow, scroll = False, 0
        self._inspector_follow = follow
        self._inspector_revision = revision
        log.clear()
        log.border_title = safe_text(title)
        log.write(Text(safe_text(text), no_wrap=False, overflow='fold'),
                  width=log.scrollable_content_region.width or None, scroll_end=follow)
        if not follow: log.scroll_to(y=scroll,animate=False)

    def action_overview(self):
        if len(self.screen_stack)>1:
            self.screen.dismiss(None)
            return
        self._restore_split_view()
        self.action_composer()

    def _restore_split_view(self):
        """Reset the background view without dismissing a run-bound decision form."""
        self.zoomed, self.document = False, None
        self._show_technical = False
        self._update_activity_view()
        self._inspector_revision = None
        log = self._ui('#inspector', RichLog)
        log.clear()
        log.border_title = 'Activity'
        log.border_subtitle = ''
        self._refresh_inspector()

    def action_composer(self):
        if len(self.screen_stack)==1:
            if self._compact and self._compact_activity:
                self.action_show_conversation()
            else:
                self._ui(HistoryInput).focus()
    def action_pause_run(self): self._submit('/pause')
    def action_cancel_run(self): self._submit('/cancel')

    def action_interrupt(self):
        focused = self.focused
        chat = self._ui('#chat')
        if isinstance(focused, (Input, HistoryInput)) or focused is chat or focused in chat.walk_children():
            self._ctrl_c_count = 0
            selected = focused.selected_text if isinstance(focused, (Input, HistoryInput)) else self.screen.get_selected_text()
            if selected: self.copy_to_clipboard(selected)
            return
        now = monotonic()
        self._ctrl_c_count = self._ctrl_c_count + 1 if now - self._ctrl_c_at <= 2 else 1
        self._ctrl_c_at = now
        if self._ctrl_c_count >= 3:
            self.action_close_terminal()
        elif self._ctrl_c_count == 2:
            self._notice('Press Ctrl+C once more within 2 seconds to close safely.')
        elif self.live.run_id or any(card.state == 'running' for card in self.live.cards.values()):
            self.action_cancel_run()
            self._notice('Stop requested. Press Ctrl+C two more times quickly to close safely.')
        else:
            self._notice('No work running. Press Ctrl+C two more times quickly to close safely.')

    def action_close_terminal(self):
        if self._close_future is not None: return
        self._notice('Closing: cancelling owned work and waiting for confirmed shutdown…')
        self._close_future = self.backend.close()
        if self._close_future is None: self.exit(0)
