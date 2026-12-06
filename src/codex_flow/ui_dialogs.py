"""Human decisions and folder browsing without shell syntax or worker stdin."""
from pathlib import Path
import json

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal,Vertical,VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button,DirectoryTree,Input,RichLog,Select,Static,TextArea

from .live import safe_text


class Dialog(ModalScreen):
    DEFAULT_CSS = '''
    Dialog { align: center middle; background: #00000077; }
    Dialog .dialog { width: 90%; height: 90%; max-width: 96; border: solid #607477; background: #1d2428; padding: 0 2; }
    Dialog .dialog-title { height: auto; margin-bottom: 1; text-style: bold; color: #a8e4cc; }
    Dialog .dialog-note { height: auto; margin: 1 0; color: #a8b9bb; }
    Dialog .dialog-buttons { height: 3; margin-top: 1; }
    Dialog Button { margin-right: 1; width: auto; min-width: 12; }
    Dialog Button.-success { background: #a8e4cc; color: #142820; }
    Dialog Button.-success:focus { background: #d4f5e8; color: #142820; }
    Dialog RichLog, Dialog DirectoryTree, Dialog TextArea { height: 1fr; }
    Dialog Input, Dialog Select { height: 3; }
    '''
    BINDINGS=[('escape','dismiss_dialog','Back')]
    def action_dismiss_dialog(self): self.dismiss(None)


class ActionsDialog(Dialog):
    DEFAULT_CSS = '''
    ActionsDialog .dialog { width: 90%; max-width: 46; height: 20; max-height: 90%; padding: 0 2; }
    ActionsDialog .dialog.no-run { height: 9; }
    ActionsDialog .dialog-note { margin: 1 0 0 0; }
    ActionsDialog Button { width: 1fr; height: 1; border: none; margin: 0; }
    ActionsDialog Button:hover, ActionsDialog Button:focus { background: #485b60; color: #ffffff; }
    ActionsDialog VerticalScroll { height: 1fr; }
    '''

    def __init__(self, has_run, has_details):
        super().__init__()
        self.has_run = has_run
        self.has_details = has_details

    def compose(self) -> ComposeResult:
        with Vertical(classes='dialog' if self.has_run else 'dialog no-run'):
            yield Static('More actions', classes='dialog-title')
            with VerticalScroll():
                if self.has_run:
                    yield Static('Manage run', classes='dialog-note')
                    for action, label in (
                        ('resume', 'Retry / Resume'), ('pause', 'Pause run'),
                        ('cancel', 'Cancel run'), ('revise', 'Choose configuration'),
                    ):
                        yield Button(label, id='menu-'+action, compact=True)
                    yield Static('Review run', classes='dialog-note')
                    for action, label in (
                        ('diff', 'View patch'), ('report', 'View report'),
                        ('decisions', 'Record manual decision'),
                    ):
                        yield Button(label, id='menu-'+action, compact=True)
                if self.has_details:
                    yield Button('View details', id='menu-details', compact=True)
                yield Button('View agents', id='menu-agents', compact=True)
                yield Button('Plan permissions', id='menu-permissions', compact=True)
            yield Button('Back', id='back', compact=True)

    def on_mount(self):
        self.query_one('#back', Button).focus()

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(None if event.button.id == 'back' else event.button.id.removeprefix('menu-'))


class PermissionsDialog(Dialog):
    DEFAULT_CSS = '''
    PermissionsDialog .dialog { width: 90%; height: auto; max-width: 66; }
    '''

    def __init__(self, repo, auto_approve):
        super().__init__()
        self.repo, self.auto_approve = repo, auto_approve

    def compose(self):
        with Vertical(classes='dialog'):
            yield Static('Plan permissions', classes='dialog-title')
            yield Static('Current · ' + ('Auto-approve' if self.auto_approve else 'Manual approval'))
            yield Static('Auto-approve starts work on new validated plans in this project for this session. Already pending plans still require review.', classes='dialog-note')
            with Horizontal(classes='dialog-buttons'):
                yield Button('Manual', id='manual')
                yield Button('Auto-approve', id='auto-approve')
                yield Button('Back', id='back')

    def on_mount(self):
        self.query_one('#back', Button).focus()

    def on_button_pressed(self, event):
        event.stop()
        mode = event.button.id
        self.dismiss(None if mode == 'back' else
                     dict(action='permissions', repo=self.repo, mode=mode))


class ModelDialog(Dialog):
    DEFAULT_CSS = '''
    ModelDialog .dialog { width: 90%; height: 90%; max-width: 76; }
    ModelDialog VerticalScroll { height: 1fr; }
    ModelDialog #model-error { height: auto; color: #f0c879; }
    '''
    ROLES = (
        ('Inline Q&A', 'conversation'), ('Exploration', 'exploration'),
        ('Planning', 'planning'), ('Workers', 'implementation'),
        ('Debug / repair', 'repair'), ('Review', 'review'),
    )
    EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra')

    def __init__(self, repo, roles, chat):
        super().__init__()
        self.repo, self.roles, self.chat = repo, roles, chat

    def compose(self) -> ComposeResult:
        with Vertical(classes='dialog'):
            yield Static('Model settings', classes='dialog-title')
            with VerticalScroll():
                yield Static('Use model for')
                yield Select(self.ROLES, value='conversation', allow_blank=False, id='model-role')
                yield Static('Routing tier', classes='tier-field')
                yield Select([('Normal · low or medium risk', 'normal'), ('Strong · high risk', 'strong')],
                             value='normal', allow_blank=False, id='model-tier', classes='tier-field')
                yield Static('Model ID')
                yield Input(placeholder='Exact Codex model ID', id='model-id')
                yield Static('Reasoning effort')
                yield Select([(effort, effort) for effort in self.EFFORTS], id='model-effort', prompt='Choose effort')
                yield Static('', id='model-current', markup=False)
                yield Static('Applies to new work in this project until you close the terminal.', classes='dialog-note')
                yield Static('', id='model-error', markup=False)
            with Horizontal(classes='dialog-buttons'):
                yield Button('Apply', id='apply-model', variant='success')
                yield Button('Back', id='back')

    def on_mount(self):
        self._show_current()
        self.query_one('#model-role', Select).focus()

    def on_select_changed(self, event: Select.Changed):
        if event.select.id in ('model-role', 'model-tier'):
            self._show_current()

    def _show_current(self):
        role = self.query_one('#model-role', Select).value
        tier = self.query_one('#model-tier', Select).value
        is_chat = role == 'conversation'
        for widget in self.query('.tier-field'):
            widget.display = not is_chat
        if is_chat:
            model, effort = self.chat
            current = f'{model} ({effort})' if model and effort else 'Codex CLI defaults'
        else:
            pool = getattr(self.roles[role], tier)
            model, effort = (pool[0].model, pool[0].effort) if pool else ('', '')
            current = ', '.join(f'{item.model} ({item.effort})' for item in pool) or 'No models configured'
        self.query_one('#model-id', Input).value = model
        self.query_one('#model-effort', Select).value = effort if effort in self.EFFORTS else Select.BLANK
        self.query_one('#model-current', Static).update('Current · ' + current)
        self.query_one('#model-error', Static).update('')

    def on_button_pressed(self, event):
        from .contracts import ModelCandidate

        event.stop()
        if event.button.id == 'back':
            self.dismiss(None)
            return
        model = self.query_one('#model-id', Input).value.strip()
        effort = self.query_one('#model-effort', Select).value
        try:
            ModelCandidate(model, effort)
            if model.startswith('-'):
                raise ValueError('Enter an exact model ID.')
        except ValueError as error:
            self.query_one('#model-error', Static).update(str(error))
            return
        self.dismiss(dict(action='model', repo=self.repo,
                          role=self.query_one('#model-role', Select).value,
                          tier=self.query_one('#model-tier', Select).value,
                          model=model, effort=effort))


class PlanDialog(Dialog):
    def __init__(self,run_id,plan_hash,plan):
        super().__init__()
        self.run_id,self.plan_hash,self.plan=run_id,plan_hash,plan

    def compose(self) -> ComposeResult:
        with Vertical(classes='dialog'):
            yield Static('Review plan',classes='dialog-title')
            yield Static(Text(f'Run {self.run_id}'),classes='dialog-note')
            yield RichLog(id='plan-preview',wrap=True,markup=False,highlight=False)
            yield Static('Approval starts work within the listed file scopes.',classes='dialog-note')
            with Horizontal(classes='dialog-buttons'):
                yield Button('Approve plan',id='confirm-plan',variant='success')
                yield Button('Back',id='back')

    def on_mount(self):
        lines=['Requirements']
        lines.extend('• '+item['description'] for item in self.plan.get('requirements',[]))
        lines.append('\nPlanned work')
        for task in self.plan.get('tasks',[]):
            lines.extend([f"\n{task['id']} · {task.get('risk','low')} risk",task.get('description',''),
                          'Allowed writes: '+(', '.join(task.get('write_scopes',[])) or 'none'),
                          'Depends on: '+(', '.join(task.get('dependencies',[])) or 'none')])
        lines.append('\nApproved checks')
        for check in self.plan.get('checks',[]):
            lines.append(f"{check['id']} · "+' '.join(check['argv']))
        lines.extend(('', 'Plan hash', str(self.plan_hash)))
        self.query_one(RichLog).write(Text(safe_text('\n'.join(lines))))
        self.query_one('#back',Button).focus()

    def on_button_pressed(self,event):
        event.stop()
        if event.button.id=='confirm-plan': self.dismiss(dict(action='approve',run_id=self.run_id,plan_hash=self.plan_hash))
        else: self.dismiss(None)


class FolderTree(DirectoryTree):
    def filter_paths(self,paths):
        for path in paths:
            try:
                if path.is_dir(): yield path
            except OSError: continue


class ProjectDialog(Dialog):
    def __init__(self,path,*,action='project',run_id=None):
        super().__init__()
        self.path=Path(path)
        self.action,self.run_id=action,run_id

    def compose(self):
        with Vertical(classes='dialog'):
            yield Static('Choose a project folder' if self.action=='project' else 'Choose a configuration file',classes='dialog-title')
            choosing_project = self.action == 'project'
            yield Static(
                'Select a folder below, or enter its path.' if choosing_project
                else 'Select a file below, or enter its path. Changes may require plan approval.',
                classes='dialog-note',
            )
            yield Input(str(self.path), id='project-path',
                        placeholder='Project folder' if choosing_project else 'Configuration file')
            yield (FolderTree(self.path,id='folder-tree') if self.action=='project' else DirectoryTree(self.path,id='folder-tree'))
            with Horizontal(classes='dialog-buttons'):
                yield Button('Parent folder',id='parent-folder')
                yield Button('Browse path',id='browse-path')
            with Horizontal(classes='dialog-buttons'):
                yield Button('Use folder' if choosing_project else 'Use configuration',id='use-folder',variant='success')
                yield Button('Back',id='back')

    def on_directory_tree_directory_selected(self,event):
        self.query_one('#project-path',Input).value=str(event.path)

    def on_directory_tree_file_selected(self,event):
        self.query_one('#project-path',Input).value=str(event.path)

    def on_input_submitted(self,event):
        event.stop()
        path=Path(event.value).expanduser()
        self.query_one(DirectoryTree).path=path.parent if path.is_file() else path

    def on_button_pressed(self,event):
        event.stop()
        path=Path(self.query_one('#project-path',Input).value).expanduser()
        if event.button.id=='back': self.dismiss(None)
        elif event.button.id=='use-folder':
            values={} if self.action=='project' else {'run_id':self.run_id}
            self.dismiss(dict(action=self.action,path=str(path),**values))
        else:
            path=path.parent if event.button.id=='parent-folder' else path
            self.query_one('#project-path',Input).value=str(path)
            self.query_one(DirectoryTree).path=path


class ChoiceDialog(Dialog):
    def __init__(self,action,items,run_id=None):
        super().__init__()
        self.action,self.items,self.run_id=action,items,run_id

    def compose(self):
        with Vertical(classes='dialog'):
            yield Static('Open a saved run' if self.action=='attach' else 'Record a manual decision',classes='dialog-title')
            if self.items:
                yield Select([(Text(safe_text(item['label'])),str(index)) for index,item in enumerate(self.items)],
                             value='0',allow_blank=False,id='choice')
                if self.action=='decision':
                    yield Static('Evidence or waiver reason',classes='dialog-note')
                    yield TextArea(id='evidence')
                    yield Static('',id='candidate-info',classes='dialog-note')
                with Horizontal(classes='dialog-buttons'):
                    yield Button('Open run' if self.action=='attach' else 'Record decision',id='confirm-choice',variant='success')
                    yield Button('Back',id='back')
            else:
                yield Static('No saved runs in this project.' if self.action=='attach' else 'No manual criteria or review findings require a decision.',classes='dialog-note')
                yield Button('Back',id='back')

    def on_select_changed(self,event):
        if self.action=='decision' and event.value!=Select.BLANK:
            item=self.items[int(event.value)]
            self.query_one('#candidate-info',Static).update(Text(f"{item['kind'].capitalize()} · Candidate: {item['candidate']}"))

    def on_button_pressed(self,event):
        event.stop()
        if event.button.id!='confirm-choice': self.dismiss(None); return
        item=self.items[int(self.query_one(Select).value)]
        if self.action=='attach': self.dismiss(dict(action='attach',run_id=item['id']))
        else:
            evidence=self.query_one(TextArea).text.strip()
            if not evidence:
                self.query_one('#candidate-info',Static).update('Enter evidence or a reason before recording the decision.')
                return
            self.dismiss(dict(action='decision',run_id=self.run_id,kind=item['kind'],identity=item['id'],
                              candidate=item['candidate'],evidence=evidence))
