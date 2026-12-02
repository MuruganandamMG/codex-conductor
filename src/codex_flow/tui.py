"""Textual owns terminal input and rendering; it never owns worker stdin."""
import json
from collections import deque

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, VerticalScroll, HorizontalScroll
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
        if self.last_revision == card.revision: return
        self.last_revision = card.revision
        self.border_title = safe_text(card.title)
        text = '\n'.join(card.preview())
        if text != self.last_text:
            self.last_text = text
            self.update(Text(text))

    def on_focus(self): self.app.select_card(self.card_key)


class FlowApp(App):
    TITLE = 'Codex Flow'
    ENABLE_COMMAND_PALETTE = False
    CSS = '''
    Screen { background: #101719; color: #d6e2df; }
    #heading { height: 2; padding: 0 1; color: #9dd1c0; text-style: bold; }
    #pipeline { height: 2; padding: 0 1; background: #1c292c; }
    #agent-strip { height: 1; padding: 0 1; color: #91aaa9; }
    #attention { height: auto; max-height: 7; padding: 0 1; color: #f0c879; }
    #overview { height: 1fr; }
    #cards { grid-size: 2; grid-gutter: 1; height: auto; padding: 0 1; }
    .stage-card { height: 8; border: solid #344c50; padding: 0 1; overflow: hidden; }
    .stage-card.selected { border: solid #8cdbb7; }
    #feed { height: 6; min-height: 3; border-top: solid #344c50; padding: 0 1; }
    #inspector { height: 1fr; border: solid #8cdbb7; padding: 0 1; }
    #shortcuts { height: 1; padding: 0 1; color: #91aaa9; }
    #composer { dock: bottom; height: 3; border: solid #54776d; }
    #actions { height: 3; }
    #actions Button { width: auto; min-width: 9; margin-right: 1; }
    '''
    BINDINGS = [Binding(key,action,label,priority=True) for key,action,label in (
        ('f6','next_card','Next card'),('shift+f6','previous_card','Previous card'),
        ('f2','toggle_raw','Structured / raw'),('f3','zoom','Zoom'),('f4','composer','Input'),
        ('escape','overview','Overview'),('ctrl+p','pause_run','Pause run'),
        ('ctrl+x','cancel_run','Cancel run'),('ctrl+c','interrupt','Clear input / cancel'),
        ('ctrl+pageup','older_log','Older log page'),('ctrl+pagedown','newer_log','Newer log page'),
        ('ctrl+q','close_terminal','Close safely'))]

    def __init__(self, backend):
        super().__init__()
        self.backend = backend
        self.live = LiveState()
        self.selected = None
        self.zoomed = False
        self.document = None
        self._cards = {}
        self._attention_key = None
        self._inspector_revision = None
        self._close_future = None
        self._status_text = {}

    def compose(self) -> ComposeResult:
        yield Static(Text(f'CODEX FLOW   {self.backend.repo}'),id='heading')
        yield Static('Planning → Workers → Debugging / Repair → Review → Integration',id='pipeline',markup=False)
        yield Static('Agents: Flow controller → Codex stages / workers · Antigravity: planned',id='agent-strip',markup=False)
        yield Static('Ask a question or describe a change. Use the buttons below to choose a project or review work.',id='attention',markup=False)
        with VerticalScroll(id='overview'):
            yield Grid(id='cards')
        yield RichLog(id='inspector',wrap=True,highlight=False,markup=False,max_lines=40000)
        yield RichLog(id='feed',wrap=True,highlight=False,markup=False,max_lines=1000)
        with HorizontalScroll(id='actions'):
            for identity,label in [('project','Project'),('runs','Open run'),('approve','Review plan'),('resume','Retry / Resume'),
                                   ('pause','Pause'),('cancel','Cancel'),('diff','Patch'),('report','Report'),
                                   ('decisions','Manual decision'),('revise','Configuration'),('details','Details'),('agents','Agents')]:
                yield Button(label,id='ui-'+identity)
        yield Static('F6 select · F2 raw · F3 zoom · F4 input · Esc overview · Ctrl+P pause · Ctrl+X cancel · /help',id='shortcuts',markup=False)
        yield HistoryInput(placeholder='Ask anything, or describe the change to make…',id='composer')

    def _ui(self,*args):
        return getattr(self,'_main_screen',self.screen).query_one(*args)

    def on_mount(self):
        self._main_screen=self.screen
        self._ui('#inspector').display = False
        self.backend.start()
        self._ui(Input).focus()
        self._refresh_timer = self.set_interval(.1,self.refresh_events)

    def on_unmount(self):
        if hasattr(self,'_refresh_timer'): self._refresh_timer.stop()

    def on_resize(self, event):
        if self.is_mounted:
            self._ui('#cards',Grid).styles.grid_size_columns = 1 if event.size.width < 90 else (3 if event.size.width>=120 else 2)

    def on_input_submitted(self, event: Input.Submitted):
        if event.input.id!='composer': return
        line = event.value.strip()
        if not line or self._close_future is not None: return
        event.input.remember(line)
        event.input.value = ''
        if line in ('/exit','/quit'):
            self.action_close_terminal()
            return
        self._notice('You · ' + line)
        self._submit(line)

    def _submit(self,line):
        if self._close_future is not None: return
        try: self.backend.submit(line)
        except Exception as error: self._notice(str(error))

    def _notice(self, text): self._ui('#feed',RichLog).write(Text(safe_text(text)))

    def _ui_result(self,result):
        self.call_after_refresh(self.action_composer)
        if result:
            try: self.backend.submit_action(**result)
            except Exception as error: self._notice(str(error))

    def on_button_pressed(self,event):
        from .ui_dialogs import PlanDialog,ProjectDialog
        action=(event.button.id or '').removeprefix('ui-')
        if action=='project': self.push_screen(ProjectDialog(self.backend.repo),self._ui_result)
        elif action=='revise': self.push_screen(ProjectDialog(self.backend.repo,action='revise',run_id=self.live.run_id),self._ui_result)
        elif action=='approve':
            if self.live.plan_hash:
                self.push_screen(PlanDialog(self.live.run_id,self.live.plan_hash,self.live.plan),self._ui_result)
        elif action=='details':
            if self.document:
                self.zoomed=True
                self._inspector_revision=None
                self._show_inspector()
        elif action=='agents':
            lines=['Execution providers','Codex · enabled, capability-checked CLI execution',
                   'Antigravity · planned adapter, execution unavailable',
                   '\nFlow controller → stage agents / isolated workers']
            for card in self.live.cards.values():
                if card.agent_id:
                    lines.append(f'{card.provider} · {card.task_id} · {card.state}\n  Agent: {card.agent_id}\n  Parent: {card.parent_agent_id or "not reported"}')
            lines.append('\nNested Codex agents are currently disabled by verified worker controls. Future adapters must report parent/child identities; planned agents are not running processes.')
            self.document={'title':'Agents and provider support','text':'\n'.join(lines)}
            self.zoomed=True; self._inspector_revision=None; self._show_inspector()
        else:
            values={} if action=='runs' else {'run_id':self.live.run_id}
            self._ui_result(dict(action=action,**values))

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
                self._notice(event.get('message',''))
                if event.get('attention'):
                    self.document = {'title':'Execution requires attention','text':event.get('message','')+
                                     '\n\nInspect the current run. Retry / Resume reconciles ownership and limits; Cancel requests a safe stop.'}
                    self._inspector_revision = None
            elif kind == 'document':
                self.document, self.zoomed = event, True
                self._inspector_revision = None
                self._show_inspector()
            elif kind == 'ui_options':
                from .ui_dialogs import ChoiceDialog
                self.push_screen(ChoiceDialog(event['action'],event['items'],event.get('run_id')),self._ui_result)
            elif kind == 'project':
                self.live=LiveState()
                self.document=None
                self.action_overview()
                for widget in self._cards.values(): await widget.remove()
                self._cards.clear(); self.selected=None
            else:
                previous = self.live.run_id
                self.live.consume(event)
                if kind == 'output' and self.document and self.document.get('follow_tail') and self.document.get('attempt_id') == event.get('attempt_id'):
                    self.document['text'] = (self.document['text'] + f'\n--- live {event.get("stream","output")} ---\n' + safe_text(event.get('text','')))[-32768:]
                    self.document['revision'] = self.document.get('revision',0)+1
                if kind == 'run' and previous and previous != self.live.run_id:
                    for widget in self._cards.values(): await widget.remove()
                    self._cards.clear()
                    self.selected = None
        if not self._main_screen.query('#cards'): return
        grid = self._ui('#cards',Grid)
        for key,card in self.live.cards.items():
            if key not in self._cards:
                widget = StageCard(card)
                await grid.mount(widget)
                self._cards[key] = widget
                if self.selected is None: self.selected = key
            self._cards[key].refresh_card(card,key == self.selected)
        for key in set(self._cards) - set(self.live.cards): await self._cards.pop(key).remove()
        if not self._main_screen.query('#heading'): return
        self._refresh_status()
        for action in ('approve','resume','pause','cancel','diff','report','decisions','revise'):
            button=self._ui('#ui-'+action,Button)
            button.disabled=(not self.live.plan_hash or self.live.state!='awaiting_approval') if action=='approve' else self.live.run_id is None
        if self.zoomed: self._refresh_inspector()
        if self._close_future is not None and self._close_future.done():
            try: self._close_future.result()
            except Exception as error:
                self._notice(f'Close requires attention: {error}')
                self._close_future = None
                return
            self.exit(0)

    def _refresh_status(self):
        self._status('#heading',f'CODEX FLOW   {self.backend.repo}   {self.live.state.upper()}' +
                     (f'\nRun: {self.live.run_id}' if self.live.run_id else ''))
        active = [TITLES.get(c.stage,c.stage) + ' · ' + c.task_id for c in self.live.cards.values() if c.state == 'running']
        self._status('#pipeline','Planning → Workers → Debug / Repair → Review → Integration\nActive: ' +
                     (' | '.join(active) or 'Ready'))
        state, message = self.live.state, None
        if state == 'awaiting_approval':
            message = 'PLAN READY · Review the proposed tasks, file scopes, and checks.\nChoose Review plan below. Approval starts work only for that exact plan.'
        elif state in ('needs_attention','failed'):
            message = f'ATTENTION · {self.live.attention}\nChoose Details to inspect the cause. Manual decision records evidence; Retry / Resume revalidates within approved limits.'
            attention = next((e for e in reversed(self.live.run.events) if e.get('type') == 'needs_attention'),{})
            if attention.get('reason') == 'planning-failed' and attention.get('category') == 'LockBusy':
                message = 'WAITING FOR MODEL CAPACITY · Planning has not produced a plan.\nChoose Retry / Resume. Active or unverified workers keep their slots; confirmed stopped jobs are recovered safely.'
            elif not self.live.plan and (attention.get('reason') == 'invalid-output' or
                    (attention.get('reason') == 'planning-failed' and str(attention.get('detail','')).startswith('invalid-output'))):
                message = 'PLAN FORMAT REJECTED · No validated plan is ready for approval.\nChoose Details or inspect the Planning card, then Retry / Resume. Manual decisions cannot approve invalid output.'
            elif not self.live.plan:
                message = f'PLANNING NEEDS ATTENTION · {self.live.attention}\nChoose Details and resolve the reported cause. No plan is ready for approval; manual decisions do not apply.'
            spawned={e.get('attempt_id') for e in self.live.run.events if e.get('type')=='worker_spawned'}
            finished={e.get('attempt_id') for e in self.live.run.events if e.get('type')=='attempt_finished'}
            for card in self.live.cards.values():
                if card.state == 'running' and card.attempt_id not in spawned-finished:
                    card.state, card.message = 'blocked', 'Stopped at a run attention boundary'
                    card.revision += 1
        elif state == 'completed':
            message = 'CANDIDATE READY · Choose Patch and Report to review the result.\nThe candidate remains in its managed worktree.'
        elif state == 'paused': message = 'PAUSED · Choose Retry / Resume to continue the approved run.'
        elif state == 'cancelling': message = 'CANCEL REQUESTED · Waiting for owned processes to stop.'
        elif state == 'cancelled': message = 'CANCELLED · Owned process stop confirmed by the controller.'
        key = (self.live.run_id,state,self.live.plan_hash,self.live.attention)
        if message: self._status('#attention',message)
        elif self.live.run_id:
            self._status('#attention','Workers are read-only here. Pause and cancel apply to the whole run.')
        if key != self._attention_key:
            self._attention_key = key
            if state in ('awaiting_approval','needs_attention','failed','completed'):
                self._notice(message or state)
                if state == 'awaiting_approval':
                    self.document = {'title':'Plan approval','text':self.live.plan_text()}
                elif state in ('needs_attention','failed'):
                    events = [e for e in self.live.run.events if e.get('type') in ('needs_attention','review_recorded','checks_recorded','attempt_finished')][-6:]
                    self.document = {'title':'Decision details','text':json.dumps(events,indent=2,ensure_ascii=False)}
                else:
                    self.document = {'title':'Candidate review','text':f'Candidate fingerprint: {self.live.candidate}\nChoose Patch and Report to inspect the final artifacts.'}
                self._inspector_revision = None

    def select_card(self, key):
        if key not in self.live.cards: return
        self.selected, self.document = key, None
        self._inspector_revision = None
        for identity,widget in self._cards.items(): widget.set_class(identity == key,'selected')
        if key in self._cards and not self.zoomed: self._cards[key].scroll_visible()

    def _select_offset(self, offset):
        keys = list(self.live.cards)
        if keys:
            index = keys.index(self.selected) if self.selected in keys else 0
            self.select_card(keys[(index + offset) % len(keys)])

    def action_next_card(self): self._select_offset(1)
    def action_previous_card(self): self._select_offset(-1)

    def action_toggle_raw(self):
        if self.selected not in self.live.cards: return
        card = self.live.cards[self.selected]
        card.raw_mode = not card.raw_mode
        card.revision += 1
        self.document = self._inspector_revision = None
        if self.zoomed and card.raw_mode: self._load_raw(card)

    def action_zoom(self):
        if len(self.screen_stack)>1: return
        if self.selected is None: return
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
        self._ui('#overview').display = False
        self._ui('#inspector').display = True
        self._refresh_inspector()

    def _refresh_inspector(self):
        log = self._ui('#inspector',RichLog)
        if self.document is not None:
            revision, title = ('document',id(self.document),self.document.get('revision',0)), self.document.get('title','Document')
            text = ('Path: ' + self.document['path'] + '\n' if self.document.get('path') else '')
            text += ('Candidate: ' + self.document['candidate'] + '\n' if self.document.get('candidate') else '')
            text += self.document.get('text','')
        else:
            card = self.live.cards.get(self.selected)
            if card is None: return
            revision = (card.key,card.revision,card.raw_mode)
            title = card.title + (' · RAW (read-only)' if card.raw_mode else ' · STATUS (read-only)')
            text = ''.join(card.raw) if card.raw_mode else '\n'.join(card.lines()) + '\n\nMilestones\n' + '\n'.join(card.milestones)
        if revision == self._inspector_revision: return
        self._inspector_revision = revision
        follow, scroll = log.is_vertical_scroll_end, log.scroll_y
        log.clear()
        log.border_title = safe_text(title)
        log.write(Text(safe_text(text)),scroll_end=follow)
        if not follow: log.scroll_to(y=scroll,animate=False)

    def action_overview(self):
        if len(self.screen_stack)>1:
            self.screen.dismiss(None)
            return
        self.zoomed, self.document = False, None
        self._ui('#overview').display = True
        self._ui('#inspector').display = False
        self.action_composer()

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
