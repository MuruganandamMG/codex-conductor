"""Pure, bounded presentation state. Never used to authorize a controller action."""
from collections import deque
from dataclasses import dataclass, field
import json
import unicodedata


def safe_text(value):
    """Render logs literally, including hostile ANSI, OSC, C0 and bidi controls."""
    text = str(value)
    return ''.join(c if c in '\n\t' or unicodedata.category(c) not in ('Cc', 'Cf', 'Cs')
                   else ('\\x1b' if c == '\x1b' else '') for c in text).replace('\r', '')


TITLES = {'planning': 'Planning', 'implementation': 'Worker', 'repair': 'Debugging / Repair',
          'checks': 'Debugging / Checks', 'review': 'Review', 'integration': 'Integration',
          'conversation': 'Conversation', 'deployment': 'Deployment', 'deploy': 'Deployment'}

STAGE_ORDER = ('conversation', 'planning', 'implementation', 'checks', 'repair', 'review',
               'integration', 'deployment', 'deploy')


@dataclass
class Card:
    key: str
    stage: str
    task_id: str
    state: str = 'running'
    message: str = ''
    command: str = ''
    file: str = ''
    cwd: str = ''
    attempt_id: str = ''
    attempts: set = field(default_factory=set)
    checks: dict = field(default_factory=dict)
    raw: deque = field(default_factory=lambda: deque(maxlen=128))
    milestones: deque = field(default_factory=lambda: deque(maxlen=200))
    raw_mode: bool = False
    revision: int = 0
    provider: str = 'flow'
    agent_id: str = ''
    parent_agent_id: str = ''

    @property
    def title(self):
        owner={'codex':'Codex','antigravity':'Antigravity','flow':'Flow'}.get(self.provider,self.provider)
        return f'{TITLES.get(self.stage, self.stage)} · {owner} · {self.task_id}'

    def lines(self):
        counts = {kind: sum(v == kind for v in self.checks.values()) for kind in ('passed', 'failed', 'running')}
        return [f'{self.state.upper()}  {self.message}',
                f'Command: {self.command}' if self.command else f'Worktree: {self.cwd or "—"}',
                f'File: {self.file or "—"}',
                f'Checks: {counts["passed"]} passed · {counts["failed"]} failed · {counts["running"]} running',
                f'Repair iteration: {len(self.attempts)}' if self.stage == 'repair' else f'Attempt: {self.attempt_id or "—"}',
                f'Agent: {self.agent_id or "not reported"} · Parent: {self.parent_agent_id or "not reported"}']

    def preview(self):
        if self.raw_mode:
            return safe_text(''.join(self.raw)[-12000:]).splitlines()[-5:] or ['Waiting for output…']
        return self.lines()


class LiveState:
    def __init__(self):
        self.cards = {}
        self.run_id = None
        self.state = 'idle'
        self.plan_hash = None
        self.plan = None
        self.attention = ''
        self.candidate = None
        self.run = None
        self.revision = 0
        self.ensure_stages()

    def ordered_cards(self):
        """Keep stage order stable and place reported children under their parent."""
        ordered, seen = [], set()
        cards = sorted(self.cards.values(), key=lambda card: (
            STAGE_ORDER.index(card.stage) if card.stage in STAGE_ORDER else len(STAGE_ORDER)))

        def visit(card):
            if card.key in seen: return
            seen.add(card.key)
            ordered.append(card)
            if card.agent_id:
                for child in cards:
                    if child.stage == card.stage and child.parent_agent_id == card.agent_id:
                        visit(child)

        identities = {(card.stage,card.agent_id) for card in cards if card.agent_id}
        for card in cards:
            if (card.stage,card.parent_agent_id) not in identities: visit(card)
        for card in cards: visit(card)  # Orphans and malformed cycles remain inspectable.
        return ordered

    def ensure_stages(self):
        for stage in ('planning','implementation','checks','repair','review','integration'):
            if not any(card.stage==stage for card in self.cards.values()):
                key=stage+':overview'
                self.cards[key]=Card(key,stage,'overview',state='queued',message='Waiting for this stage')

    def consume(self, event):
        kind = event.get('type')
        self.revision += 1
        if kind == 'run':
            from .recovery import run_state, latest_event
            run = event['run']
            if self.run_id and run.run_id != self.run_id: self.cards.clear()
            if self.run_id == run.run_id and self.run is not None and run.version < self.run.version: return
            self.run = run
            self.run_id, self.state = run.run_id, run_state(run)
            plan = latest_event(run, 'plan_ready') or {}
            self.plan_hash, self.plan = plan.get('approval_hash'), plan.get('plan')
            self.ensure_stages()
            if self.plan:
                for task in self.plan.get('tasks',[]):
                    key='implementation:'+task['id']
                    if key not in self.cards:
                        self._update({'type':'stage','stage':'implementation','task_id':task['id'],'state':'queued',
                                      'message':'Waiting for approval' if self.state=='awaiting_approval' else 'Waiting for dispatch'})
            attention = latest_event(run, 'needs_attention') or latest_event(run, 'failed') or {}
            self.attention = str(attention.get('reason', '')) if self.state in ('needs_attention', 'failed') else ''
            final = latest_event(run, 'completed') or {}
            self.candidate = final.get('candidate_fingerprint')
            # Integration is controlled by durable events, never model text.
            for entry in run.events:
                if entry.get('type') in ('integration_intent', 'task_integrated', 'integration_needs_attention'):
                    self._update({**entry, 'type': 'stage', 'stage': 'integration',
                                  'state': {'integration_intent':'running','task_integrated':'completed',
                                            'integration_needs_attention':'failed'}[entry['type']],
                                  'message': entry.get('reason') or entry['type'].replace('_', ' ')})
            return
        if kind in ('stage', 'activity', 'output', 'check'):
            self._update(event)

    def _update(self, event):
        stage, task = str(event.get('stage', 'conversation')), str(event.get('task_id', 'request'))
        key = stage + ':' + task
        if event.get('agent_id') and event.get('parent_agent_id') not in (None,'','controller'):
            key += ':'+str(event['agent_id'])
        if task!='overview': self.cards.pop(stage+':overview',None)
        if key not in self.cards:
            # Bound retained completed cards; active cards are never discarded.
            if len(self.cards) >= 128:
                old = next((k for k,v in self.cards.items() if v.state != 'running'), None)
                if old is not None: del self.cards[old]
                else: return
            self.cards[key] = Card(key, stage, task)
        card = self.cards[key]
        card.revision += 1
        identity = event.get('attempt_id')
        if identity:
            card.attempt_id = identity
            card.attempts.add(identity)
        for name in ('state', 'message', 'file', 'cwd','provider','agent_id','parent_agent_id'):
            if name in event: setattr(card, name, safe_text(event[name])[:2000])
        if event['type'] == 'output':
            card.raw.append(safe_text(event.get('text', ''))[:8192])
            return
        if 'command' in event:
            command = event['command']
            card.command = safe_text(' '.join(str(part) for part in command) if isinstance(command, list) else command)[:2000]
        if event['type'] == 'check':
            card.checks[event['check_id']] = event['state']
            # A check result is not the terminal state of the complete batch.
            card.state = 'running'
        message = event.get('message') or event.get('command') or event.get('check_id')
        if message: card.milestones.append(safe_text(message))

    def plan_text(self):
        return safe_text(json.dumps(self.plan, indent=2, ensure_ascii=False)) if self.plan else 'No plan yet.'
