"""Human decisions and folder browsing without shell syntax or worker stdin."""
from pathlib import Path
import json

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal,Vertical
from textual.screen import ModalScreen
from textual.widgets import Button,DirectoryTree,Input,RichLog,Select,Static,TextArea

from .live import safe_text


class Dialog(ModalScreen):
    DEFAULT_CSS = '''
    Dialog { align: center middle; background: #00000077; }
    Dialog .dialog { width: 86%; height: 85%; max-width: 130; border: solid #91ddbc; background: #10191c; padding: 1 2; }
    Dialog .dialog-title { height: auto; margin-bottom: 1; text-style: bold; color: #91ddbc; }
    Dialog .dialog-note { height: auto; margin: 1 0; }
    Dialog .dialog-buttons { height: 3; margin-top: 1; }
    Dialog Button { margin-right: 1; width: auto; min-width: 12; }
    Dialog RichLog, Dialog DirectoryTree, Dialog TextArea { height: 1fr; }
    Dialog Input, Dialog Select { height: 3; }
    '''
    BINDINGS=[('escape','dismiss_dialog','Back')]
    def action_dismiss_dialog(self): self.dismiss(None)


class PlanDialog(Dialog):
    def __init__(self,run_id,plan_hash,plan):
        super().__init__()
        self.run_id,self.plan_hash,self.plan=run_id,plan_hash,plan

    def compose(self) -> ComposeResult:
        with Vertical(classes='dialog'):
            yield Static('Review the proposed plan',classes='dialog-title')
            yield Static(Text(f'Project run: {self.run_id}\nExact plan hash: {self.plan_hash}'),classes='dialog-note')
            yield RichLog(id='plan-preview',wrap=True,markup=False,highlight=False)
            yield Static('Approval starts writable workers within this plan. A changed plan requires a new review.',classes='dialog-note')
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
            yield Static('Browse below or enter a path. Configuration changes can require renewed plan approval.',classes='dialog-note')
            yield Input(str(self.path),id='project-path',placeholder='Project folder')
            yield (FolderTree(self.path,id='folder-tree') if self.action=='project' else DirectoryTree(self.path,id='folder-tree'))
            with Horizontal(classes='dialog-buttons'):
                yield Button('Parent folder',id='parent-folder')
                yield Button('Browse path',id='browse-path')
                yield Button('Use this folder' if self.action=='project' else 'Use configuration',id='use-folder',variant='success')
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
