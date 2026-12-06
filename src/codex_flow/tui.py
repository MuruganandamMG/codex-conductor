"""Textual owns terminal input and rendering; it never owns worker stdin."""
import asyncio
import json
from collections import deque

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, Horizontal, VerticalScroll, HorizontalScroll
from textual.widgets import Input, RichLog, Static, Button

from .live import LiveState, safe_text, TITLES


class HistoryInput(Input):
    """Session-local recall, scoped to composer focus so inspectors still scroll."""
    BINDINGS = [Binding('up','history_previous',show=False),
                Binding('down','history_next',show=False)]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._history = deque(maxlen=100)
        self.reset_history_navigation()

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
        self.cursor_position = len(self.value)

    def action_history_next(self):
        if self._history_index is None: return
        self._history_index += 1
        if self._history_index == len(self._history):
            self.value = self._history_draft
            self.reset_history_navigation()
        else:
            self.value = self._history[self._history_index]
        self.cursor_position = len(self.value)


class StageCard(Static, can_focus=True):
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
        label = {'implementation':'Execution','checks':'Checks','repair':'Debug / repair'}.get(card.stage,TITLES.get(card.stage,card.stage))
        task = '' if card.task_id == 'overview' else ' · ' + card.task_id
        text = f'{"  " if child else ""}{label}{task}\n{card.state.replace("_", " ").capitalize()}'
        if card.task_id != 'overview': text += f' · {card.provider}'
        if child: text += f'\n{card.agent_id} ← {card.parent_agent_id}'
        self.styles.height = 4 if child else 3
        self.tooltip = safe_text(card.title + '\n' + '\n'.join(card.lines()))
        if text != self.last_text:
            self.last_text = text
            self.update(Text(text,no_wrap=True,overflow='ellipsis'))

    def on_focus(self): self.app.select_card(self.card_key)

    def on_click(self):
        self.focus()
        self.app.select_card(self.card_key)


class FlowApp(App):
    TITLE = 'Codex Flow'
    ENABLE_COMMAND_PALETTE = False
    CSS = '''
    Screen {
        background: #14181b;
        color: #e1e8e8;
        scrollbar-size: 1 1;
        scrollbar-color: #607477;
        scrollbar-background: #1d2428;
    }
    #heading {
        height: 1; padding: 0 2; background: #222b30; color: #e1e8e8;
        text-style: bold; text-wrap: nowrap; text-overflow: ellipsis;
    }
    #toolbar { height: 3; padding: 1 1 0 1; background: #222b30; }
    #pipeline {
        height: 1; padding: 0 2; color: #a8b9bb;
        text-wrap: nowrap; text-overflow: ellipsis;
    }
    #attention { height: auto; max-height: 2; padding: 0 2; color: #f0c879; }
    #next-actions { height: 1; padding: 0 1; }
    #workbench { height: 2fr; min-height: 5; padding: 0 1; }
    #overview { width: 28; height: 1fr; border: solid #47595e; border-title-color: #a8b9bb; margin-right: 1; }
    #cards { height: auto; }
    .stage-card {
        height: 3; border-left: solid #47595e; padding: 0 1; overflow: hidden;
        text-wrap: nowrap; text-overflow: ellipsis;
    }
    .stage-card.running { color: #a8e4cc; }
    .stage-card.failed { color: #f0c879; }
    .stage-card.selected { border-left: solid #8cdbb7; background: #20332f; }
    .stage-card:focus { background: #29423b; }
    #terminal { width: 1fr; height: 1fr; }
    #terminal-actions { height: 1; }
    #inspector { height: 1fr; border: solid #47595e; border-title-color: #a8b9bb; padding: 0 1; }
    #chat { height: 2fr; min-height: 6; padding: 0 1; }
    #feed { height: 1fr; min-height: 3; border: solid #47595e; border-title-color: #e1e8e8; padding: 0 1; }
    #shortcuts { height: 1; padding: 0 2; color: #a8b9bb; }
    #compose-row { height: 3; }
    #composer { width: 1fr; height: 3; border: solid #607477; background: #1d2428; }
    #composer:focus { border: solid #a8e4cc; }
    #composer > .input--placeholder { color: #a8b9bb; }
    .toolbar-button {
        height: 1; border: none; width: auto; min-width: 0; margin-right: 1;
        padding: 0 1; background: #303b40; color: #e1e8e8;
    }
    .toolbar-button:hover, .toolbar-button:focus { background: #485b60; color: #ffffff; }
    .is-active { background: #364d46; color: #c2efdd; }
    .primary-action, #ui-send {
        background: #a8e4cc; color: #142820; text-style: bold;
    }
    .primary-action:hover, .primary-action:focus, #ui-send:hover, #ui-send:focus {
        background: #d4f5e8; color: #142820;
    }
    #ui-send { width: 8; min-width: 8; height: 3; border: none; margin-left: 1; }
    Screen.compact #overview { width: 19; }
    '''
    BINDINGS = [Binding(key,action,label,priority=True) for key,action,label in (
        ('f6','next_card','Next card'),('shift+f6','previous_card','Previous card'),
        ('f2','toggle_raw','Structured / raw'),('f3','zoom','Zoom'),('f4','composer','Input'),
        ('f5','review_plan','Review plan'),
        ('escape','overview','Overview'),('ctrl+p','pause_run','Pause run'),
        ('ctrl+x','cancel_run','Cancel run'),('ctrl+c','interrupt','Clear input / cancel'),
        ('ctrl+pageup','older_log','Older log page'),('ctrl+pagedown','newer_log','Newer log page'),
        ('f7','follow_output','Follow output'),
        ('f8','models','Model settings'),
        ('f9','toggle_activity','Activity'),('f10','more_actions','More actions'),
        ('ctrl+q','close_terminal','Close safely'))]

    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.live = LiveState()
        self.selected = None
        self.zoomed = False
        self.activity_open = False
        self.document = None
        self._details_document = None
        self._run_notice_document = None
        self._cards = {}
        self._attention_key = None
        self._inspector_revision = None
        self._close_future = None
        self._status_text = {}
        self._selection_pinned = False
        self._card_order = ()
        self._chat_messages = deque(maxlen=1000)
        self._chat_width = None
        self._chat_follow = True
        self._inspector_follow = True

    def compose(self) -> ComposeResult:
        yield Static('', id='heading', markup=False)
        with HorizontalScroll(id='toolbar'):
            for identity, label in (
                ('project', 'Project'), ('runs', 'Open run'), ('activity', 'Activity'),
                ('models', 'Models'), ('more', 'More'),
            ):
                yield Button(label, id='ui-'+identity, classes='toolbar-button')
        yield Static('', id='pipeline', markup=False)
        yield Static('', id='attention', markup=False)
        with Horizontal(id='next-actions'):
            for identity, label in (
                ('approve', 'Review plan'), ('details', 'View details'), ('resume', 'Retry / Resume'),
                ('diff', 'View patch'), ('report', 'View report'),
            ):
                yield Button(label, id='ui-'+identity, classes='toolbar-button')
        with Horizontal(id='workbench'):
            with VerticalScroll(id='overview'):
                yield Vertical(id='cards')
            with Vertical(id='terminal'):
                with HorizontalScroll(id='terminal-actions'):
                    yield Button('Raw output', id='view-raw', classes='toolbar-button')
                    yield Button('Expand', id='view-zoom', classes='toolbar-button')
                    yield Button('Latest', id='view-follow', classes='toolbar-button')
                yield RichLog(id='inspector',min_width=1,wrap=True,highlight=False,markup=False,max_lines=40000)
        with Vertical(id='chat'):
            yield RichLog(id='feed',min_width=1,wrap=True,highlight=False,markup=False,max_lines=1000)
            with Horizontal(id='compose-row'):
                yield HistoryInput(placeholder='Ask a question or describe a change…', id='composer')
                yield Button('Send', id='ui-send')
        yield Static('Enter to send  ·  /model  ·  /permissions  ·  /help', id='shortcuts', markup=False)

    def _ui(self,*args):
        return getattr(self,'_main_screen',self.screen).query_one(*args)

    def on_mount(self):
        self._main_screen=self.screen
        self._ui('#overview').border_title = 'Stages'
        self._ui('#feed').border_title = 'Conversation'
        self._ui('#composer').border_title = 'Message'
        self._notice('Questions get an answer here. Change requests start with a plan.')
        self._update_activity_view()
        self._refresh_status()
        self._resize_layout(self.size.width)
        self.backend.start()
        self._ui(Input).focus()
        self._refresh_timer = self.set_interval(.1,self.refresh_events)

    def on_unmount(self):
        if hasattr(self,'_refresh_timer'): self._refresh_timer.stop()

    def on_resize(self, event):
        if hasattr(self, '_main_screen'):
            self._resize_layout(event.size.width)

    def _resize_layout(self, width):
        self._main_screen.set_class(width < 80, 'compact')

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id!='composer': return
        self._send_message(event.input)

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
        if self.live.state == 'awaiting_approval' and line.casefold() in ('go', 'go ahead', 'review plan'):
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
        log.write(Text(text),scroll_end=log.is_vertical_scroll_end)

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
        for text in self._chat_messages: log.write(Text(text),scroll_end=False)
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
        except (OSError, ValueError) as error:
            self._notice(str(error))
            return
        if self.screen is self._main_screen:
            self.push_screen(ModelDialog(*settings), self._ui_result)

    def action_review_plan(self):
        from .ui_dialogs import PlanDialog

        if (self.screen is self._main_screen and self._close_future is None
                and self.live.state == 'awaiting_approval' and self.live.plan_hash):
            self.push_screen(PlanDialog(self.live.run_id, self.live.plan_hash, self.live.plan),
                             self._ui_result)

    def on_button_pressed(self,event):
        views = {'view-raw':self.action_toggle_raw,'view-zoom':self.action_zoom,'view-follow':self.action_follow_output}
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
                   'Antigravity · planned adapter, execution unavailable',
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
            elif action in ('details', 'agents', 'permissions') or run_id == self.live.run_id:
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
        if not self._main_screen.query('#cards'): return
        for event in self.backend.drain():
            kind = event.get('type')
            if kind in ('answer','notice','error'):
                self._notice(('Assistant · ' if kind == 'answer' else '') + event.get('message',''))
                if event.get('attention'):
                    self.document = {'title':'Execution requires attention','text':event.get('message','')+
                                     '\n\nUse Retry / Resume to recover eligible work, or Cancel run to request a safe stop.'}
                    self._details_document = self.document
                    self._inspector_revision = None
                    self._open_activity()
            elif kind == 'document':
                self.document, self.zoomed = event, True
                self._inspector_revision = None
                self._show_inspector()
            elif kind == 'ui_options':
                from .ui_dialogs import ChoiceDialog
                self.push_screen(ChoiceDialog(event['action'],event['items'],event.get('run_id')),self._ui_result)
            elif kind == 'project':
                self.live=LiveState()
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
        if not self._main_screen.query('#heading'): return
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
        repo = self.backend.repo
        self._status('#heading', f'Codex Flow  /  {repo.name or repo}')
        self._ui('#heading').tooltip = safe_text(str(repo))
        active = [TITLES.get(c.stage,c.stage) for c in self.live.cards.values() if c.state == 'running']
        status = state.replace('_', ' ').capitalize()
        if active and state in ('idle', 'running'):
            status = 'Active · ' + ', '.join(dict.fromkeys(active))
        elif state == 'idle' and self.live.run_id is None:
            status = 'Ready'
        if getattr(self.backend, 'auto_approve', False):
            status += '  ·  Auto-approve on'
        self._status('#pipeline', status + (f'  ·  Run {self.live.run_id}' if self.live.run_id else ''))
        actions = []
        if state == 'awaiting_approval':
            message = 'Review the plan’s scope and checks before approval.'
            if self.live.plan_hash: actions.append('approve')
        elif state in ('needs_attention','failed'):
            message = self.live.attention or 'The run needs your attention.'
            actions.extend(('details', 'resume'))
            attention = next((e for e in reversed(self.live.run.events) if e.get('type') == 'needs_attention'),{})
            if attention.get('reason') == 'planning-failed' and attention.get('category') == 'LockBusy':
                message = 'Planning is waiting for a model slot. Retry when capacity is available.'
            elif not self.live.plan and (attention.get('reason') == 'invalid-output' or
                    (attention.get('reason') == 'planning-failed' and str(attention.get('detail','')).startswith('invalid-output'))):
                message = 'The planning output failed validation. View the details before retrying.'
            elif not self.live.plan:
                message = self.live.attention or 'Planning stopped. View the details before retrying.'
            spawned={e.get('attempt_id') for e in self.live.run.events if e.get('type')=='worker_spawned'}
            finished={e.get('attempt_id') for e in self.live.run.events if e.get('type')=='attempt_finished'}
            for card in self.live.cards.values():
                if card.state == 'running' and card.attempt_id not in spawned-finished:
                    card.state, card.message = 'blocked', 'Stopped at a run attention boundary'
                    card.revision += 1
        elif state == 'completed':
            message = 'Changes are ready to review in the managed worktree.'
            actions.extend(('diff', 'report'))
        elif state == 'paused':
            message = 'Resume when you’re ready to continue the approved run.'
            actions.append('resume')
        elif state == 'cancelling': message = 'Waiting for the run’s processes to stop.'
        elif state == 'cancelled': message = 'The controller confirmed that the run stopped.'
        if not actions and self._details_document and state in ('idle', 'running'):
            actions.append('details')
        key = (self.live.run_id,state,self.live.plan_hash,self.live.attention)
        self._status('#attention', message or '')
        self._ui('#attention').display = bool(message)
        self._ui('#next-actions').display = bool(actions)
        for action in ('approve', 'details', 'resume', 'diff', 'report'):
            button = self._ui('#ui-'+action, Button)
            button.display = action in actions
            button.set_class(bool(actions) and action == actions[0], 'primary-action')
        if key != self._attention_key:
            self._attention_key = key
            if self._run_notice_document is not None and self.document is self._run_notice_document:
                self.document = self._inspector_revision = None
            self._run_notice_document = None
            if state in ('awaiting_approval','needs_attention','failed','completed'):
                self._notice(message or state)
                if state == 'awaiting_approval':
                    self.document = {'title':'Plan approval','text':self.live.plan_text()}
                elif state in ('needs_attention','failed'):
                    events = [e for e in self.live.run.events if e.get('type') in ('needs_attention','review_recorded','checks_recorded','attempt_finished')][-6:]
                    self.document = {'title':'Decision details','text':json.dumps(events,indent=2,ensure_ascii=False)}
                    self._details_document = self.document
                else:
                    self.document = {'title':'Candidate review','text':f'Candidate fingerprint: {self.live.candidate}\nChoose Patch and Report to inspect the final artifacts.'}
                self._run_notice_document = self.document
                self._inspector_revision = None
                if state in ('needs_attention', 'failed'):
                    self._open_activity()

    def select_card(self, key):
        if key not in self.live.cards: return
        self._selection_pinned = True
        self.selected, self.document = key, None
        self._inspector_revision = None
        for identity,widget in self._cards.items(): widget.set_class(identity == key,'selected')
        if key in self._cards and not self.zoomed: self._cards[key].scroll_visible()
        self._refresh_inspector()

    def _select_offset(self, offset):
        if len(self.screen_stack)>1: return
        keys = [card.key for card in self.live.ordered_cards()]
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
        if self.zoomed and card.raw_mode: self._load_raw(card)
        self._refresh_inspector()

    def action_zoom(self):
        if len(self.screen_stack)>1: return
        if self.selected is None: return
        if self.zoomed:
            self.action_overview()
            return
        self.document, self.zoomed, self._inspector_revision = None, True, None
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

    def _open_activity(self):
        self.activity_open = True
        self._update_activity_view()

    def _update_activity_view(self):
        self._ui('#workbench').display = self.activity_open
        self._ui('#overview').display = self.activity_open and not self.zoomed
        button = self._ui('#ui-activity', Button)
        button.tooltip = 'Hide worker activity (F9)' if self.activity_open else 'Show worker activity (F9)'
        button.set_class(self.activity_open, 'is-active')
        self._ui('#view-zoom', Button).label = 'Stages' if self.zoomed else 'Expand'

    def action_toggle_activity(self):
        if self.screen is not self._main_screen: return
        self.activity_open = not self.activity_open
        self._update_activity_view()
        if not self.activity_open: self.action_composer()

    def action_follow_output(self):
        if len(self.screen_stack)>1: return
        self._open_activity()
        self._ui('#inspector',RichLog).scroll_end(animate=False)

    def _refresh_inspector(self):
        log = self._ui('#inspector',RichLog)
        if self.document is not None:
            revision, title = ('document',id(self.document),self.document.get('revision',0),log.scrollable_content_region.width), self.document.get('title','Document')
            text = ('Path: ' + self.document['path'] + '\n' if self.document.get('path') else '')
            text += ('Candidate: ' + self.document['candidate'] + '\n' if self.document.get('candidate') else '')
            text += self.document.get('text','')
        else:
            card = self.live.cards.get(self.selected)
            if card is None: return
            revision = (card.key,card.revision,card.raw_mode,log.scrollable_content_region.width)
            title = card.title + (' · RAW' if card.raw_mode else ' · LIVE')
            text = (''.join(card.raw) or 'Waiting for process output…') if card.raw_mode else (
                '\n'.join(card.lines()) + '\n\nActivity\n' +
                ('\n'.join(card.milestones) or 'No activity reported yet.'))
        card = self.live.cards.get(self.selected)
        toggle = self._ui('#view-raw',Button)
        label = 'Summary' if card and card.raw_mode else 'Raw output'
        if str(toggle.label) != label: toggle.label = label
        toggle.disabled = card is None
        subtitle = 'Read-only' if log.is_vertical_scroll_end else 'Scrollback · F7 latest'
        if str(log.border_subtitle) != subtitle: log.border_subtitle = subtitle
        if revision == self._inspector_revision:
            self._inspector_follow = log.is_vertical_scroll_end
            return
        same_source = self._inspector_revision is not None and self._inspector_revision[0] == revision[0]
        resized = self._inspector_revision is not None and self._inspector_revision[-1] != revision[-1]
        follow = (self._inspector_follow if resized else log.is_vertical_scroll_end) if same_source else True
        scroll = log.scroll_y
        self._inspector_follow = follow
        self._inspector_revision = revision
        log.clear()
        log.border_title = safe_text(title)
        log.write(Text(safe_text(text)),scroll_end=follow)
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
        self._update_activity_view()
        self._inspector_revision = None
        log = self._ui('#inspector', RichLog)
        log.clear()
        log.border_title = 'Activity'
        log.border_subtitle = ''
        self._refresh_inspector()

    def action_composer(self):
        if len(self.screen_stack)==1: self._ui(Input).focus()
    def action_pause_run(self): self._submit('/pause')
    def action_cancel_run(self): self._submit('/cancel')

    def action_interrupt(self):
        if len(self.screen_stack)>1:
            self.screen.dismiss(None)
            return
        composer = self._ui(Input)
        if composer.value:
            composer.value = ''
            composer.reset_history_navigation()
            composer.focus()
        else: self.action_cancel_run()

    def action_close_terminal(self):
        if self._close_future is not None: return
        self._notice('Closing: cancelling owned work and waiting for confirmed shutdown…')
        self._close_future = self.backend.close()
        if self._close_future is None: self.exit(0)
