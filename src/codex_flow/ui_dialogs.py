"""Human decisions and folder browsing without shell syntax or worker stdin."""
import asyncio
from pathlib import Path

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DirectoryTree, Input, OptionList, RichLog, Select, Static, TextArea
from textual.widgets.option_list import Option

from .live import safe_text


class Dialog(ModalScreen):
    DEFAULT_CSS = '''
    Dialog {
        align: center middle;
        background: rgba(39, 43, 53, 0.45);
        scrollbar-size: 1 1;
        scrollbar-color: #bbb7ad;
        scrollbar-background: #eeeae1;
    }
    Dialog * {
        scrollbar-size: 1 1;
        scrollbar-color: #bbb7ad;
        scrollbar-background: #eeeae1;
    }
    Dialog .dialog {
        width: 90%;
        height: 90%;
        max-width: 96;
        border: round #d8d4c9;
        background: #f5f2eb;
        color: #272b35;
        padding: 1 2;
    }
    Dialog .dialog-title {
        height: auto;
        margin-bottom: 1;
        text-style: bold;
        color: #272b35;
    }
    Dialog .dialog-note {
        height: auto;
        margin: 0 0 1 0;
        color: #697181;
    }
    Dialog .dialog-buttons {
        height: 3;
        margin-top: 1;
        align-horizontal: right;
    }
    Dialog Button {
        margin-left: 1;
        width: auto;
        min-width: 10;
        background: #fffdf8;
        color: #272b35;
        border: tall #d8d4c9;
    }
    Dialog Button:hover, Dialog Button:focus {
        background: #e5ebf3;
        color: #335f93;
        border: tall #335f93;
    }
    Dialog Button.-success {
        background: #c35435;
        color: #fffdf8;
        border: tall #c35435;
        text-style: bold;
    }
    Dialog Button.-success:hover, Dialog Button.-success:focus {
        background: #a94329;
        color: #ffffff;
        border: tall #335f93;
    }
    Dialog RichLog, Dialog DirectoryTree, Dialog TextArea {
        height: 1fr;
        background: #fffdf8;
        color: #272b35;
        border: round #d8d4c9;
    }
    Dialog RichLog { padding: 0 1; }
    Dialog TextArea:focus, Dialog DirectoryTree:focus { border: round #335f93; }
    Dialog DirectoryTree > .tree--cursor {
        background: #f5dfcf;
        color: #803b24;
        text-style: bold;
    }
    Dialog DirectoryTree > .tree--highlight-line { background: #eeeae1; }
    Dialog DirectoryTree > .tree--guides { color: #d8d4c9; }
    Dialog Input {
        height: 3;
        background: #fffdf8;
        color: #272b35;
        border: round #d8d4c9;
        padding: 0 1;
    }
    Dialog Input:focus { border: round #335f93; background: #fffdf8; }
    Dialog Input > .input--placeholder { color: #697181; }
    Dialog Input > .input--cursor { background: #335f93; color: #fffdf8; }
    Dialog Select { height: 3; }
    Dialog SelectCurrent {
        background: #fffdf8;
        color: #272b35;
        border: round #d8d4c9;
    }
    Dialog Select:focus SelectCurrent {
        border: round #335f93;
        background: #fffdf8;
    }
    Dialog SelectOverlay {
        background: #fffdf8;
        color: #272b35;
        border: round #335f93;
    }
    Dialog SelectOverlay > .option-list--option {
        background: #fffdf8;
        color: #272b35;
    }
    Dialog SelectOverlay > .option-list--option-highlighted {
        background: #f5dfcf;
        color: #803b24;
        text-style: bold;
    }
    Dialog SelectOverlay > .option-list--option-hover {
        background: #e5ebf3;
        color: #335f93;
    }
    Dialog OptionList {
        background: #fffdf8;
        color: #272b35;
        border: round #d8d4c9;
    }
    Dialog OptionList:focus { border: round #335f93; }
    Dialog OptionList > .option-list--option { color: #272b35; }
    Dialog OptionList > .option-list--option-highlighted {
        background: #f5dfcf;
        color: #803b24;
    }
    Dialog OptionList:focus > .option-list--option-highlighted {
        background: #f5dfcf;
        color: #803b24;
        text-style: bold;
    }
    '''
    BINDINGS = [('escape', 'dismiss_dialog', 'Back')]

    def action_dismiss_dialog(self):
        self.dismiss(None)


class ActionsDialog(Dialog):
    DEFAULT_CSS = '''
    ActionsDialog .dialog {
        width: 90%;
        max-width: 48;
        height: auto;
        max-height: 90%;
        background: #fffdf8;
        padding: 1 2;
    }
    ActionsDialog .dialog.no-run { height: auto; max-height: 14; }
    ActionsDialog .dialog-title {
        border-bottom: solid #d8d4c9;
        margin-bottom: 0;
        padding-bottom: 0;
    }
    ActionsDialog .dialog-note {
        margin: 1 0 0 0;
        color: #697181;
        text-style: bold;
    }
    ActionsDialog Button {
        width: 1fr;
        height: 1;
        border: none;
        margin: 0;
        padding: 0 1;
        background: transparent;
        color: #272b35;
        text-align: left;
    }
    ActionsDialog Button:hover, ActionsDialog Button:focus {
        background: #f5dfcf;
        color: #803b24;
        border: none;
        text-style: bold;
    }
    ActionsDialog #back {
        margin-top: 1;
        background: #eeeae1;
        color: #272b35;
        text-align: center;
    }
    ActionsDialog #back:hover, ActionsDialog #back:focus {
        background: #e5ebf3;
        color: #335f93;
    }
    ActionsDialog VerticalScroll { height: auto; max-height: 18; }
    '''

    def __init__(self, has_run, has_details):
        super().__init__()
        self.has_run = has_run
        self.has_details = has_details

    def compose(self) -> ComposeResult:
        with Vertical(classes='dialog' if self.has_run else 'dialog no-run'):
            yield Static('Project and run controls', classes='dialog-title')
            with VerticalScroll():
                if self.has_run:
                    yield Static('Manage run', classes='dialog-note')
                    for action, label in (
                        ('resume', 'Retry / Resume'), ('pause', 'Pause run'),
                        ('cancel', 'Cancel run'), ('revise', 'Choose configuration'),
                    ):
                        yield Button(label, id='menu-' + action, compact=True)
                    yield Static('Review run', classes='dialog-note')
                    for action, label in (
                        ('diff', 'View patch'), ('report', 'View report'),
                        ('decisions', 'Record manual decision'),
                    ):
                        yield Button(label, id='menu-' + action, compact=True)
                if self.has_details:
                    yield Button('View details', id='menu-details', compact=True)
                yield Button('Saved runs', id='menu-runs', compact=True)
                yield Button('Model settings', id='menu-models', compact=True)
                yield Button('View agents', id='menu-agents', compact=True)
                yield Button('Plan permissions', id='menu-permissions', compact=True)
            yield Button('Back', id='back', compact=True)

    def on_mount(self):
        self.query_one('#back', Button).focus()

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(None if event.button.id == 'back' else event.button.id.removeprefix('menu-'))


class PermissionsDialog(Dialog):
    BINDINGS = [*Dialog.BINDINGS,
                Binding('left', 'move_permission(-1)', show=False, priority=True),
                Binding('right', 'move_permission(1)', show=False, priority=True)]
    DEFAULT_CSS = '''
    PermissionsDialog .dialog {
        width: 90%;
        height: auto;
        max-height: 90%;
        max-width: 66;
    }
    PermissionsDialog #permissions-current {
        height: auto;
        padding: 0 1;
        margin-bottom: 1;
        background: #fffdf8;
        color: #272b35;
        border: round #d8d4c9;
    }
    PermissionsDialog #permissions-current.is-auto {
        background: #f5dfcf;
        color: #803b24;
        border: round #c35435;
    }
    '''

    def __init__(self, repo, auto_approve):
        super().__init__()
        self.repo, self.auto_approve = repo, auto_approve

    def compose(self):
        with Vertical(classes='dialog'):
            yield Static('Plan permissions', classes='dialog-title')
            yield Static(
                'Current · ' + ('Auto-approve' if self.auto_approve else 'Manual approval'),
                id='permissions-current',
                classes='is-auto' if self.auto_approve else '',
            )
            yield Static(
                'Auto-approve starts work on new validated plans in this project for this session. '
                'Already pending plans still require review.',
                classes='dialog-note',
            )
            yield Static('← / → Move · Enter Select · Esc Back', classes='dialog-note')
            with Horizontal(classes='dialog-buttons'):
                yield Button('Manual', id='manual')
                yield Button('Auto-approve', id='auto-approve')
                yield Button('Back', id='back')

    def on_mount(self):
        self.query_one('#back', Button).focus()

    def action_move_permission(self, direction):
        buttons = [button for button in self.query(Button) if button.display and not button.disabled]
        if not buttons:
            return
        focused = self.app.focused
        index = buttons.index(focused) if focused in buttons else (-1 if direction > 0 else 0)
        buttons[(index + direction) % len(buttons)].focus()

    def on_button_pressed(self, event):
        event.stop()
        mode = event.button.id
        self.dismiss(None if mode == 'back' else
                     dict(action='permissions', repo=self.repo, mode=mode))


class ModelDialog(Dialog):
    DEFAULT_CSS = '''
    ModelDialog .dialog {
        width: 94%;
        height: 94%;
        max-width: 104;
        max-height: 32;
        padding: 1 2;
        background: #f5f2eb;
    }
    ModelDialog #model-header {
        height: auto;
        border-bottom: solid #d8d4c9;
        padding-bottom: 0;
        margin-bottom: 1;
    }
    ModelDialog #model-header-row {
        height: auto;
        align-vertical: middle;
    }
    ModelDialog .dialog-title {
        width: 1fr;
        margin-bottom: 0;
        color: #272b35;
    }
    ModelDialog #model-scope {
        width: auto;
        height: 1;
        padding: 0 1;
        background: #e5ebf3;
        color: #335f93;
    }
    ModelDialog #model-intro {
        height: auto;
        color: #697181;
        margin-top: 0;
    }
    ModelDialog #model-layout {
        height: 1fr;
    }
    ModelDialog #model-stages {
        width: 24;
        height: 1fr;
        background: #eeeae1;
        border-right: solid #d8d4c9;
        padding: 0 1 0 0;
    }
    ModelDialog .model-rail-title {
        height: 1;
        padding: 0 1;
        color: #697181;
        text-style: bold;
    }
    ModelDialog #model-role {
        height: 1fr;
        background: transparent;
        padding: 0;
        border: none;
    }
    ModelDialog #model-role:focus { border: none; }
    ModelDialog #model-role > .option-list--option {
        color: #272b35;
        padding: 0 1;
    }
    ModelDialog #model-role > .option-list--option-highlighted {
        background: #f5dfcf;
        color: #803b24;
    }
    ModelDialog #model-role:focus > .option-list--option-highlighted {
        background: #f5dfcf;
        color: #803b24;
        text-style: bold;
    }
    ModelDialog #model-editor {
        width: 1fr;
        height: 1fr;
        padding: 0 0 0 2;
    }
    ModelDialog #model-stage-banner {
        height: auto;
        background: #fffdf8;
        border: round #d8d4c9;
        padding: 0 1;
        margin-bottom: 1;
    }
    ModelDialog #gemini-settings {
        height: auto;
        border: round #335f93;
        background: #e5ebf3;
        padding: 0 1;
        margin-bottom: 1;
    }
    ModelDialog #gemini-status { height: auto; color: #335f93; }
    ModelDialog.compact-model #gemini-settings { margin-bottom: 0; }
    ModelDialog #model-stage-title {
        height: 1;
        color: #272b35;
        text-style: bold;
    }
    ModelDialog #model-current {
        height: auto;
        color: #697181;
    }
    ModelDialog .form-group {
        height: auto;
        background: #fffdf8;
        border: round #d8d4c9;
        padding: 0 1;
        margin-bottom: 0;
    }
    ModelDialog .group-label {
        height: 1;
        color: #697181;
        text-style: bold;
    }
    ModelDialog Select {
        height: 1;
        margin: 0 0 0 0;
    }
    ModelDialog SelectCurrent {
        background: #f5f2eb;
        color: #272b35;
        border: none;
        padding: 0 1;
    }
    ModelDialog Select:focus SelectCurrent {
        background: #e5ebf3;
        color: #335f93;
        border: none;
    }
    ModelDialog #model-id {
        margin-top: 1;
        background: #fffdf8;
        border: round #d8d4c9;
    }
    ModelDialog #model-id:focus {
        border: round #335f93;
    }
    ModelDialog #model-catalog-status {
        height: auto;
        color: #697181;
        margin-top: 0;
    }
    ModelDialog #model-error {
        height: auto;
        color: #b33e39;
        text-style: bold;
        margin-bottom: 1;
    }
    ModelDialog #model-footer {
        height: auto;
        border-top: solid #d8d4c9;
        padding-top: 1;
        margin-top: 0;
        align-vertical: middle;
    }
    ModelDialog #model-summary {
        width: 1fr;
        height: auto;
    }
    ModelDialog #model-pending {
        width: auto;
        height: auto;
        color: #697181;
    }
    ModelDialog #model-pending.has-changes {
        background: #f5dfcf;
        color: #803b24;
        padding: 0 1;
        text-style: bold;
    }
    ModelDialog .dialog-note {
        margin: 0;
        color: #697181;
    }
    ModelDialog .dialog-buttons {
        width: auto;
        height: 3;
        margin-top: 0;
        align-horizontal: right;
    }
    ModelDialog.compact-model .dialog {
        width: 98%;
        height: 96%;
        padding: 0 1;
    }
    ModelDialog.compact-model #model-header {
        margin-bottom: 0;
    }
    ModelDialog.compact-model #model-intro,
    ModelDialog.compact-model #model-scope,
    ModelDialog.compact-model #model-footer .dialog-note {
        display: none;
    }
    ModelDialog.compact-model #model-stages {
        width: 20;
        padding-right: 0;
    }
    ModelDialog.compact-model #model-editor {
        padding: 0 0 0 1;
    }
    ModelDialog.compact-model #model-stage-banner,
    ModelDialog.compact-model .form-group {
        border: none;
        background: transparent;
        padding: 0;
        margin-bottom: 0;
    }
    ModelDialog.compact-model #model-id {
        margin-top: 0;
    }
    ModelDialog.compact-model #model-footer {
        padding-top: 0;
        height: 4;
    }
    '''
    ROLES = {
        'conversation': 'Inline Q&A', 'exploration': 'Exploration',
        'planning': 'Planning', 'implementation': 'Execution',
        'repair': 'Debug / repair', 'review': 'Review',
    }
    EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra')

    def __init__(self, repo, roles, chat, *, load_catalog, hybrid=None):
        super().__init__()
        self.repo, self.roles, self.chat = repo, roles, chat
        self.hybrid = dict(hybrid) if hybrid is not None else None
        self.load_catalog = load_catalog
        self.catalog = {}
        self.effort_options = self.EFFORTS
        self.role = 'conversation'
        self.editing_key = None
        self.rendered_pair = None
        self.original = {('conversation', 'normal'): chat}
        for role, config in roles.items():
            for tier in ('normal', 'strong'):
                pool = getattr(config, tier)
                self.original[role, tier] = (pool[0].model, pool[0].effort) if pool else ('', '')
        self.drafts = self.original.copy()

    @staticmethod
    def _role_prompt(index, label, changed=False):
        return f'{index}. {label}' + (' *' if changed else '')

    def compose(self) -> ComposeResult:
        with Vertical(classes='dialog'):
            with Vertical(id='model-header'):
                with Horizontal(id='model-header-row'):
                    yield Static('Model settings', classes='dialog-title')
                    yield Static('New work', id='model-scope')
                yield Static('Select a workflow stage on the left. Drafts persist as you switch.', id='model-intro')
            if self.hybrid is not None:
                with Vertical(id='gemini-settings'):
                    enabled = self.hybrid['gemini_assistance']
                    yield Static('Gemini via agy · ' + ('On' if enabled else 'Off') +
                                 ' · Planning + execution + repair + review advice · Medium effort', id='gemini-status', markup=False)
                    from .gemini_advisor import VERIFIED_GEMINI_MODELS
                    saved = self.hybrid['gemini_model'] or 'gemini-4-hydrogen-medium'
                    models = list(VERIFIED_GEMINI_MODELS)
                    if saved not in models: models.append(saved)
                    yield Select([(name, name) for name in models], value=saved,
                                 allow_blank=False, id='gemini-model', compact=True)
            with Horizontal(id='model-layout'):

                with Vertical(id='model-stages'):
                    yield Static('WORKFLOW STAGES', classes='model-rail-title')
                    yield OptionList(
                        *(Option(self._role_prompt(index, label), id=role)
                          for index, (role, label) in enumerate(self.ROLES.items(), 1)),
                        id='model-role',
                    )
                with VerticalScroll(id='model-editor'):
                    with Vertical(id='model-stage-banner'):
                        yield Static('', id='model-stage-title')
                        yield Static('', id='model-current', markup=False)
                    with Vertical(classes='form-group tier-field'):
                        yield Static('ROUTING TIER', classes='group-label tier-field')
                        yield Select(
                            [('Normal · low/medium risk', 'normal'), ('Strong · high risk', 'strong')],
                            value='normal', allow_blank=False, id='model-tier', classes='tier-field', compact=True,
                        )
                    with Vertical(classes='form-group'):
                        yield Static('MODEL', classes='group-label')
                        yield Select([('Enter model ID…', '')], value='', allow_blank=False, id='model-picker', compact=True)
                        yield Input(placeholder='Exact Codex model ID', id='model-id')
                        yield Static('Loading models from Codex…', id='model-catalog-status', markup=False)
                    with Vertical(classes='form-group'):
                        yield Static('REASONING EFFORT', classes='group-label')
                        yield Select([(effort, effort) for effort in self.EFFORTS], id='model-effort', prompt='Choose effort', compact=True)
                    yield Static('', id='model-error', markup=False)
            with Horizontal(id='model-footer'):
                with Vertical(id='model-summary'):
                    yield Static('No pending changes', id='model-pending', markup=False)
                    yield Static('Apply temporarily, or save defaults for future sessions and projects.', classes='dialog-note')
                with Horizontal(classes='dialog-buttons'):
                    yield Button('Cancel', id='back')
                    yield Button('Apply for session', id='apply-model')
                    yield Button('Save as default', id='save-model-default', variant='success')

    def on_mount(self):
        self.set_class(self.size.height < 30 or self.size.width < 80, 'compact-model')
        stages = self.query_one('#model-role', OptionList)
        stages.highlighted = 0
        self._show_current()
        stages.focus()
        def watch_picker(picker):
            def changed(expanded):
                self._fit_dropdown(picker, expanded)
            self.watch(picker, 'expanded', changed)
        for picker in self.query(Select):
            watch_picker(picker)
        self.run_worker(self._load_catalog(), group='model-catalog')

    def _fit_dropdown(self, picker, expanded):
        if not expanded: return
        from textual.widgets._select import SelectOverlay
        overlay = picker.query_one(SelectOverlay)
        footer = self.query_one('#model-footer').region.y
        below = footer - picker.region.bottom
        above = picker.region.y - self.query_one('#model-header').region.bottom
        upward = below < 4 and above > below
        height = max(3, min(8, above if upward else below))
        overlay.styles.max_height = height
        overlay.styles.offset = (0, -(height + 1) if upward else 0)

    def on_resize(self, event):
        self.set_class(event.size.height < 30 or event.size.width < 80, 'compact-model')

    async def _load_catalog(self):
        status = self.query_one('#model-catalog-status', Static)
        try:
            pairs, failure = await asyncio.to_thread(self.load_catalog, self.repo)
        except (OSError, ValueError):
            pairs, failure = (), 'configuration unavailable'
        if not pairs:
            status.update('Codex model list unavailable. Enter a model ID.' if failure
                          else 'Codex returned no models. Enter a model ID.')
            return

        for model, effort in pairs:
            self.catalog.setdefault(model, set()).add(effort)
        picker = self.query_one('#model-picker', Select)
        model = self.query_one('#model-id', Input).value
        # Catalog refreshes must not be mistaken for a user changing the model.
        with self.prevent(Select.Changed, Input.Changed):
            picker.set_options([*((name, name) for name in sorted(self.catalog, reverse=True)),
                                ('Enter model ID…', '')])
            picker.value = model if model in self.catalog else ''
            picker.display = True
            self._show_efforts(model, self.query_one('#model-effort', Select).value)
        self.rendered_pair = self._editor_values()
        status.update(f'{len(self.catalog)} models reported by Codex')

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted):
        if event.option.id != self.role:
            self._stash_current()
            self.role = event.option.id
            self._show_current()

    def on_select_changed(self, event: Select.Changed):
        if event.value != event.select.value:
            return
        if event.select.id == 'gemini-model':
            self._stash_current()
        elif event.select.id == 'model-tier':
            self._stash_current()
            self._show_current()
        elif event.select.id == 'model-picker':
            model = event.value
            entry = self.query_one('#model-id', Input)
            with self.prevent(Select.Changed, Input.Changed):
                if model:
                    entry.value = model
                self._show_efforts(entry.value, self.query_one('#model-effort', Select).value)
            self._stash_current()
        elif event.select.id == 'model-effort':
            self._stash_current()

    def on_input_changed(self, event: Input.Changed):
        if event.input.id == 'model-id' and not self.query_one('#model-picker', Select).value:
            with self.prevent(Select.Changed):
                self._show_efforts(event.input.value.strip(), self.query_one('#model-effort', Select).value)
        if event.input.id == 'model-id':
            self._stash_current()

    def _editor_values(self):
        effort = self.query_one('#model-effort', Select).value
        return (
            self.query_one('#model-id', Input).value.strip(),
            effort if isinstance(effort, str) else '',
        )

    def _stash_current(self):
        if self.editing_key is None:
            return
        pair = self._editor_values()
        # A catalog may hide an unsupported saved effort. Merely visiting that
        # entry must not turn it into an edit or replace its fallback pool.
        if pair != self.rendered_pair:
            self.drafts[self.editing_key] = pair
        self.rendered_pair = pair
        changes = self._changes()
        count = len(changes) + int(self._hybrid_change() is not None)
        pending = self.query_one('#model-pending', Static)
        pending.update(f'{count} pending change' + ('s' if count != 1 else '') if count else 'No pending changes')
        pending.set_class(bool(count), 'has-changes')
        stages = self.query_one('#model-role', OptionList)
        changed_roles = {change['role'] for change in changes}
        for index, (role, label) in enumerate(self.ROLES.items(), 1):
            stages.replace_option_prompt(role, self._role_prompt(index, label, role in changed_roles))
        self.query_one('#model-error', Static).update('')

    def _changes(self):
        return [dict(role=role, tier=tier, model=model, effort=effort)
                for (role, tier), (model, effort) in self.drafts.items()
                if (model, effort) != self.original[role, tier]]

    def _hybrid_change(self):
        if self.hybrid is None: return None
        model = self.query_one('#gemini-model', Select).value
        if model == (self.hybrid['gemini_model'] or 'gemini-4-hydrogen-medium'): return None
        return {**self.hybrid, 'gemini_model': model}

    def _show_efforts(self, model, selected):
        entry = self.query_one('#model-id', Input)
        entry.display = not self.query_one('#model-picker', Select).value
        effort_picker = self.query_one('#model-effort', Select)
        allowed = self.catalog.get(model)
        efforts = self.EFFORTS if allowed is None else (
            *(effort for effort in self.EFFORTS if effort in allowed),
            *sorted(allowed.difference(self.EFFORTS)),
        )
        if efforts != self.effort_options:
            effort_picker.set_options([(effort, effort) for effort in efforts])
            self.effort_options = efforts
        effort_picker.value = selected if selected in efforts else Select.NULL

    def _show_current(self):
        role = self.role
        tier = self.query_one('#model-tier', Select).value
        self.query_one('#model-stage-title', Static).update(self.ROLES[role])
        is_chat = role == 'conversation'
        for widget in self.query('.tier-field'):
            widget.display = not is_chat
        self.editing_key = role, 'normal' if is_chat else tier
        model, effort = self.drafts[self.editing_key]
        if is_chat:
            saved_model, saved_effort = self.chat
            current = f'{saved_model} ({saved_effort})' if saved_model and saved_effort else 'Codex CLI defaults'
        else:
            pool = getattr(self.roles[role], tier)
            current = ', '.join(f'{item.model} ({item.effort})' for item in pool) or 'No models configured'
        with self.prevent(Select.Changed, Input.Changed):
            self.query_one('#model-id', Input).value = model
            picker = self.query_one('#model-picker', Select)
            picker.display = bool(self.catalog)
            picker.value = model if model in self.catalog else ''
            self._show_efforts(model, effort)
        self.rendered_pair = self._editor_values()
        self.query_one('#model-current', Static).update('Saved · ' + current)
        self.query_one('#model-error', Static).update('')
        self.query_one('#model-editor', VerticalScroll).scroll_home(animate=False)

    def on_button_pressed(self, event):
        from .contracts import ModelCandidate

        event.stop()
        if event.button.id == 'back':
            self.dismiss(None)
            return
        self._stash_current()
        changes = self._changes()
        save_default = event.button.id == 'save-model-default'
        if save_default:
            changes = [dict(role=role, tier=tier, model=model, effort=effort)
                       for (role, tier), (model, effort) in self.drafts.items() if model or effort]
            for change in changes:
                key = change['role'], change['tier']
                if change['role'] != 'conversation' and self.drafts[key] == self.original[key]:
                    change['pool'] = [dict(model=item.model, effort=item.effort)
                                      for item in getattr(self.roles[change['role']], change['tier'])]
        for change in changes:
            model, effort = change['model'], change['effort']
            try:
                ModelCandidate(model, effort)
                if model.startswith('-'):
                    raise ValueError('Enter an exact model ID.')
                if model in self.catalog and effort not in self.catalog[model]:
                    raise ValueError('Choose a reasoning effort supported by this model.')
            except ValueError as error:
                self.role = change['role']
                with self.prevent(OptionList.OptionHighlighted, Select.Changed):
                    self.query_one('#model-role', OptionList).highlighted = list(self.ROLES).index(self.role)
                    self.query_one('#model-tier', Select).value = change['tier']
                self._show_current()
                label = self.ROLES[change['role']]
                self.query_one('#model-error', Static).update(f"{label} / {change['tier']}: {error}")
                self.query_one('#model-error', Static).scroll_visible()
                return
        hybrid = self._hybrid_change()
        if save_default and self.hybrid is not None:
            hybrid = {**self.hybrid, **(hybrid or {})}
        result = dict(action='model', repo=self.repo, changes=changes)
        if save_default: result['save_default'] = True
        if hybrid is not None: result['hybrid'] = hybrid
        self.dismiss(result if changes or hybrid is not None else None)


class PlanDialog(Dialog):
    DEFAULT_CSS = '''
    PlanDialog .dialog-title { margin-bottom: 0; }
    PlanDialog .dialog-note { margin: 0 0 1 0; }
    PlanDialog #plan-footer-note { margin: 1 0 0 0; }
    '''

    def __init__(self, run_id, plan_hash, plan):
        super().__init__()
        self.run_id, self.plan_hash, self.plan = run_id, plan_hash, plan

    def compose(self) -> ComposeResult:
        with Vertical(classes='dialog'):
            yield Static('Review plan', classes='dialog-title')
            yield Static(Text(f'Run {self.run_id}'), classes='dialog-note')
            yield RichLog(id='plan-preview', wrap=True, markup=False, highlight=False)
            yield Static('Approval starts work within the listed file scopes.', id='plan-footer-note', classes='dialog-note')
            with Horizontal(classes='dialog-buttons'):
                yield Button('Back', id='back')
                yield Button('Approve plan', id='confirm-plan', variant='success')

    def on_mount(self):
        lines = ['Requirements']
        lines.extend('• ' + item['description'] for item in self.plan.get('requirements', []))
        lines.append('\nPlanned work')
        for task in self.plan.get('tasks', []):
            lines.extend([
                f"\n{task['id']} · {task.get('risk', 'low')} risk",
                task.get('description', ''),
                'Allowed writes: ' + (', '.join(task.get('write_scopes', [])) or 'none'),
                'Depends on: ' + (', '.join(task.get('dependencies', [])) or 'none'),
            ])
        lines.append('\nApproved checks')
        for check in self.plan.get('checks', []):
            lines.append(f"{check['id']} · " + ' '.join(check['argv']))
        lines.extend(('', 'Plan hash', str(self.plan_hash)))
        self.query_one(RichLog).write(Text(safe_text('\n'.join(lines))))
        self.query_one('#back', Button).focus()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == 'confirm-plan':
            self.dismiss(dict(action='approve', run_id=self.run_id, plan_hash=self.plan_hash))
        else:
            self.dismiss(None)


class FolderTree(DirectoryTree):
    def filter_paths(self, paths):
        for path in paths:
            try:
                if path.is_dir():
                    yield path
            except OSError:
                continue


class ProjectDialog(Dialog):
    DEFAULT_CSS = '''
    ProjectDialog .dialog { padding: 1 2; }
    ProjectDialog .dialog-title { margin-bottom: 0; }
    ProjectDialog .dialog-note { margin: 0 0 1 0; }
    ProjectDialog #project-path { margin-bottom: 1; }
    ProjectDialog #project-nav-buttons {
        height: 3;
        margin-top: 1;
        align-horizontal: left;
    }
    ProjectDialog #project-nav-buttons Button {
        margin-left: 0;
        margin-right: 1;
    }
    '''

    def __init__(self, path, *, action='project', run_id=None):
        super().__init__()
        self.path = Path(path)
        self.action, self.run_id = action, run_id

    def compose(self):
        with Vertical(classes='dialog'):
            choosing_project = self.action == 'project'
            yield Static('Choose a project folder' if choosing_project else 'Choose a configuration file', classes='dialog-title')
            yield Static(
                'Select a folder below, or enter its path.' if choosing_project
                else 'Select a file below, or enter its path. Changes may require plan approval.',
                classes='dialog-note',
            )
            yield Input(str(self.path), id='project-path',
                        placeholder='Project folder' if choosing_project else 'Configuration file')
            yield (FolderTree(self.path, id='folder-tree') if choosing_project else DirectoryTree(self.path, id='folder-tree'))
            with Horizontal(id='project-nav-buttons', classes='dialog-buttons'):
                yield Button('Parent folder', id='parent-folder')
                yield Button('Browse path', id='browse-path')
            with Horizontal(classes='dialog-buttons'):
                yield Button('Back', id='back')
                yield Button('Use folder' if choosing_project else 'Use configuration', id='use-folder', variant='success')

    def on_directory_tree_directory_selected(self, event):
        self.query_one('#project-path', Input).value = str(event.path)

    def on_directory_tree_file_selected(self, event):
        self.query_one('#project-path', Input).value = str(event.path)

    def on_input_submitted(self, event):
        event.stop()
        path = Path(event.value).expanduser()
        self.query_one(DirectoryTree).path = path.parent if path.is_file() else path

    def on_button_pressed(self, event):
        event.stop()
        path = Path(self.query_one('#project-path', Input).value).expanduser()
        if event.button.id == 'back':
            self.dismiss(None)
        elif event.button.id == 'use-folder':
            values = {} if self.action == 'project' else {'run_id': self.run_id}
            self.dismiss(dict(action=self.action, path=str(path), **values))
        else:
            path = path.parent if event.button.id == 'parent-folder' else path
            self.query_one('#project-path', Input).value = str(path)
            self.query_one(DirectoryTree).path = path


class ChoiceDialog(Dialog):
    DEFAULT_CSS = '''
    ChoiceDialog .dialog { height: auto; max-height: 90%; }
    ChoiceDialog .dialog.has-decision { height: 90%; }
    ChoiceDialog #choice { margin-bottom: 1; }
    ChoiceDialog #candidate-info { margin: 1 0 0 0; color: #b33e39; }
    '''

    def __init__(self, action, items, run_id=None):
        super().__init__()
        self.action, self.items, self.run_id = action, items, run_id

    def compose(self):
        has_decision = bool(self.items) and self.action == 'decision'
        with Vertical(classes='dialog has-decision' if has_decision else 'dialog'):
            yield Static('Open a saved run' if self.action == 'attach' else 'Record a manual decision', classes='dialog-title')
            if self.items:
                yield Select(
                    [(Text(safe_text(item['label'])), str(index)) for index, item in enumerate(self.items)],
                    value='0', allow_blank=False, id='choice',
                )
                if self.action == 'decision':
                    yield Static('Evidence or waiver reason', classes='dialog-note')
                    yield TextArea(id='evidence')
                    yield Static('', id='candidate-info', classes='dialog-note')
                with Horizontal(classes='dialog-buttons'):
                    yield Button('Back', id='back')
                    yield Button('Open run' if self.action == 'attach' else 'Record decision', id='confirm-choice', variant='success')
            else:
                yield Static(
                    'No saved runs in this project.' if self.action == 'attach'
                    else 'No manual criteria or review findings require a decision.',
                    classes='dialog-note',
                )
                with Horizontal(classes='dialog-buttons'):
                    yield Button('Back', id='back')

    def on_select_changed(self, event):
        if self.action == 'decision' and event.value != Select.BLANK:
            item = self.items[int(event.value)]
            self.query_one('#candidate-info', Static).update(
                Text(f"{item['kind'].capitalize()} · Candidate: {item['candidate']}")
            )

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id != 'confirm-choice':
            self.dismiss(None)
            return
        item = self.items[int(self.query_one(Select).value)]
        if self.action == 'attach':
            self.dismiss(dict(action='attach', run_id=item['id']))
        else:
            evidence = self.query_one(TextArea).text.strip()
            if not evidence:
                self.query_one('#candidate-info', Static).update('Enter evidence or a reason before recording the decision.')
                return
            self.dismiss(dict(
                action='decision', run_id=self.run_id, kind=item['kind'],
                identity=item['id'], candidate=item['candidate'], evidence=evidence,
            ))
