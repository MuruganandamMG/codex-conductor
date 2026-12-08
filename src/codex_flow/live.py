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


TITLES = {'planning': 'Planning', 'implementation': 'Make changes', 'checks': 'Check work',
          'repair': 'Fix issues', 'review': 'Review changes', 'integration': 'Prepare changes',
          'conversation': 'Conversation', 'deployment': 'Deployment', 'deploy': 'Deployment'}

CHECK_STATES = ('passed', 'failed', 'running', 'interrupted', 'unavailable')
STATE_LABELS = {'queued': 'Not started', 'running': 'In progress', 'completed': 'Completed', 'failed': 'Failed'}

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

    def summary_lines(self):
        state_key = safe_text(self.state).strip()
        status = STATE_LABELS.get(state_key, state_key.replace('_', ' ').capitalize() if state_key else 'Unknown')
        message = safe_text(self.message).strip()
        lines = [f'{status}: {message}' if message and message.casefold() != status.casefold() else status]
        file_path = safe_text(self.file).strip()
        if file_path and file_path != '—':
            lines.append(f'File: {file_path}')
        if self.checks:
            parts = [f'{count} {kind}' for kind in CHECK_STATES
                     if (count := sum(value == kind for value in self.checks.values()))]
            lines.append('Checks: ' + (' · '.join(parts) if parts else f'{len(self.checks)} reported'))
        elif self.stage == 'checks' and state_key == 'queued':
            lines.append('Checks: Not started')
        return lines

    def technical_lines(self):
        counts = {kind: sum(v == kind for v in self.checks.values()) for kind in CHECK_STATES}
        checks_summary = ' · '.join(f'{counts[kind]} {kind}' for kind in CHECK_STATES)
        state_text = safe_text(self.state).upper()
        message_text = safe_text(self.message)
        command_text = safe_text(self.command)
        cwd_text = safe_text(self.cwd)
        file_text = safe_text(self.file)
        attempt_text = safe_text(self.attempt_id)
        agent_text = safe_text(self.agent_id)
        parent_text = safe_text(self.parent_agent_id)
        return [f'{state_text}  {message_text}',
                f'Command: {command_text}' if command_text else f'Worktree: {cwd_text or "—"}',
                f'File: {file_text or "—"}',
                f'Checks: {checks_summary}',
                f'Repair iteration: {len(self.attempts)}' if self.stage == 'repair' else f'Attempt: {attempt_text or "—"}',
                f'Agent: {agent_text or "not reported"} · Parent: {parent_text or "not reported"}']

    def lines(self):
        return self.technical_lines()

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

    def plan_summary(self):
        if not self.plan:
            return 'No plan yet.'
        lines = [
            'Approval allows work to start only within the listed write scopes.',
            '',
            'Requirements',
        ]
        requirements = self.plan.get('requirements') or []
        criteria = [c for c in (self.plan.get('criteria') or []) if isinstance(c, dict)]
        if requirements:
            for item in requirements:
                req_id = item.get('id') if isinstance(item, dict) else None
                desc = safe_text(item.get('description', '') if isinstance(item, dict) else item).strip()
                if desc:
                    lines.append(f'• {desc}')
                if req_id is not None and criteria:
                    for criterion in criteria:
                        if criterion.get('requirement_id') != req_id:
                            continue
                        cdesc = safe_text(criterion.get('description', '')).strip()
                        if cdesc:
                            kind = 'manual' if criterion.get('manual') else 'auto'
                            lines.append(f'  - [{kind}] {cdesc}')
        else:
            lines.append('• None listed.')

        lines.extend(('', 'Planned work'))
        tasks = self.plan.get('tasks') or []
        if tasks:
            for task in tasks:
                if not isinstance(task, dict):
                    lines.append(f'• {safe_text(task)}')
                    continue
                task_id = safe_text(task.get('id', '')).strip()
                desc = safe_text(task.get('description', '')).strip()
                heading = f'{task_id}: {desc}' if task_id and desc else (desc or task_id or 'Task')
                risk = safe_text(task.get('risk', '')).strip().lower()
                if risk in ('medium', 'high'):
                    heading = f'{heading} [{risk} risk]'
                lines.append(f'• {heading}')
                scopes = [item for item in (safe_text(scope).strip() for scope in (task.get('write_scopes') or ())) if item]
                lines.append('  Allowed write scopes: ' + (', '.join(scopes) if scopes else 'none'))
                deps = [item for item in (safe_text(dep).strip() for dep in (task.get('dependencies') or ())) if item]
                if deps:
                    lines.append('  Depends on: ' + ', '.join(deps))
                check_ids = [item for item in (safe_text(cid).strip() for cid in (task.get('check_ids') or ())) if item]
                if check_ids:
                    lines.append('  Checks: ' + ', '.join(check_ids))
        else:
            lines.append('• None listed.')

        lines.extend(('', 'Checks'))
        checks = self.plan.get('checks') or []
        if checks:
            for check in checks:
                if not isinstance(check, dict):
                    lines.append(f'• {safe_text(check)}')
                    continue
                check_id = safe_text(check.get('id', '')).strip()
                argv = ' '.join(safe_text(part) for part in (check.get('argv') or ())).strip()
                entry = f'{check_id}: {argv}' if check_id and argv else (check_id or argv or 'Check')
                lines.append(f'• {entry}')
        else:
            lines.append('• None listed.')

        return safe_text('\n'.join(lines))

    def plan_text(self):
        return safe_text(json.dumps(self.plan, indent=2, ensure_ascii=False)) if self.plan else 'No plan yet.'


def format_completed_summary(run, candidate: str | None) -> str:
    """Summarize completed tasks, check outcomes, model usage, and next steps."""
    from .report import redact
    lines = ['The proposed changes are ready.']
    summary_parts = []
    if run is not None:
        events = getattr(run, 'events', ()) or ()
        plan_event = next((e for e in reversed(events) if e.get('type') == 'plan_ready'), None)
        planned_tasks = len((plan_event.get('plan') or {}).get('tasks') or ()) if plan_event else 0
        integrated_ids = {e.get('task_id') for e in events if e.get('type') == 'task_integrated' and e.get('task_id')}
        integrated_count = len(integrated_ids) or sum(1 for e in events if e.get('type') == 'task_integrated')
        if planned_tasks:
            summary_parts.append(f'Tasks integrated: {integrated_count}/{planned_tasks}')
        elif integrated_count:
            summary_parts.append(f'Tasks integrated: {integrated_count}')

        latest_checks = {}
        extra_checks = []
        for event in events:
            if event.get('type') == 'checks_recorded':
                evidence = event.get('evidence') or ()
                if not isinstance(evidence, (list, tuple)):
                    evidence = (evidence,)
                for item in evidence:
                    if not isinstance(item, dict):
                        continue
                    cid = item.get('check_id') or item.get('id')
                    if cid:
                        latest_checks[cid] = item
                    else:
                        extra_checks.append(item)
        all_checks = [*latest_checks.values(), *extra_checks]
        if all_checks:
            passed = sum(1 for item in all_checks if item.get('status') == 'passed')
            summary_parts.append(f'Checks passed: {passed}/{len(all_checks)}')

        model_calls = getattr(run, 'model_calls', None)
        repair_calls = getattr(run, 'repair_calls', None)
        if model_calls is not None or repair_calls is not None:
            summary_parts.append(f'Model calls: {model_calls or 0} (repairs: {repair_calls or 0})')

    if candidate:
        short_candidate = safe_text(redact(str(candidate))).strip()[:12]
        if short_candidate:
            summary_parts.append(f'Candidate: {short_candidate}')

    if summary_parts:
        lines.append('')
        lines.extend(summary_parts)
    lines.extend([
        '',
        'Choose View changes to inspect the patch, or View report for the verification evidence.',
        '',
        'These changes have not been applied to your source checkout.',
    ])
    return safe_text(redact('\n'.join(lines)))


def format_attention_summary(run, base_message: str) -> str:
    """Summarize attention reason, failed checks, and non-low review findings."""
    from .report import redact
    base = safe_text(redact(base_message or 'Work stopped and needs your attention.')).strip()
    lines = [base] if base else ['Work stopped and needs your attention.']
    if run is None:
        return '\n'.join(lines)

    events = getattr(run, 'events', ()) or ()
    failure = next((e for e in reversed(events) if e.get('type') in ('needs_attention', 'failed')), None)
    if failure:
        details = []
        for key, label in (('reason', 'Reason'), ('category', 'Category'), ('detail', 'Detail')):
            val = failure.get(key)
            if val is not None and str(val).strip():
                details.append(f'{label}: {safe_text(redact(str(val))).strip()}')
        if details:
            lines.append('')
            lines.extend(details)

    latest_checks = next((e for e in reversed(events) if e.get('type') == 'checks_recorded'), None)
    if latest_checks:
        evidence = latest_checks.get('evidence') or ()
        if not isinstance(evidence, (list, tuple)):
            evidence = (evidence,)
        failed_checks = [item for item in evidence if isinstance(item, dict) and item.get('status') != 'passed']
        if failed_checks:
            lines.extend(['', 'Failed checks:'])
            for item in failed_checks:
                cid = safe_text(redact(str(item.get('check_id') or item.get('id') or 'check'))).strip()
                status = safe_text(redact(str(item.get('status') or 'unknown'))).strip()
                lines.append(f'• {cid}: {status}')

    latest_review = next((e for e in reversed(events) if e.get('type') == 'review_recorded'), None)
    if latest_review:
        findings = latest_review.get('findings') or ()
        non_low = [f for f in findings if isinstance(f, dict) and str(f.get('severity', '')).strip().lower() != 'low']
        if non_low:
            lines.extend(['', 'Review findings:'])
            for finding in non_low:
                sev = safe_text(redact(str(finding.get('severity') or 'unknown'))).strip()
                fid = safe_text(redact(str(finding.get('id') or 'finding'))).strip()
                freason = safe_text(redact(str(finding.get('reason') or finding.get('summary') or finding.get('description') or ''))).strip()
                lines.append(f'• [{sev}] {fid}: {freason}' if freason else f'• [{sev}] {fid}')

    return safe_text(redact('\n'.join(lines)))
