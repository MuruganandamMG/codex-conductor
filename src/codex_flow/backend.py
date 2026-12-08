"""Background orchestration service shared by every view of the live terminal."""
import asyncio
from concurrent.futures import Future
from contextlib import contextmanager
import json
import os
from pathlib import Path
from queue import Queue, SimpleQueue, Empty, Full
import threading
import codecs
from uuid import UUID, uuid4
from types import SimpleNamespace

from . import telemetry
from .recovery import latest_event, run_state
from .session_context import SessionContext


_UNRESOLVED_RUN_STATES = ('created', 'approved', 'running', 'paused', 'cancelling', 'awaiting_approval')
_BARE_ACKNOWLEDGEMENTS = frozenset({
    'y', 'yes', 'yea', 'yeah', 'yep', 'yup',
    'ok', 'okay', 'k', 'kk',
    'sure', 'alright', 'all right', 'cool', 'fine',
    'sounds good', 'looks good', 'got it', 'go ahead', 'proceed',
    'lgtm', 'thanks', 'thank you', 'ty', 'np', 'no problem',
    'roger', 'affirmative', 'aye',
})


def _is_bare_acknowledgement(line):
    """Return True when input is a standalone acknowledgement rather than a question or request."""
    normalized = ' '.join(line.strip().casefold().split()).rstrip('.!,…')
    return normalized in _BARE_ACKNOWLEDGEMENTS


class FlowBackend:
    """UI callbacks never perform filesystem, Git, or model work on the UI loop."""
    def __init__(self, repo, *, runtime_root=None, store=None, workspace_manager=None,
                 runtime=None, planner=None, dispatch=None, attempt_factory=None, ask=None):
        if os.environ.get('CODEX_FLOW_WORKER') or os.environ.get('CODEX_FLOW_WORKER_RUN_ID'):
            raise PermissionError('Workers cannot open or administer the orchestration terminal')
        self.repo = Path(repo).resolve()
        if not self.repo.is_dir(): raise ValueError(f'Project folder does not exist: {self.repo}')
        self.root = Path(runtime_root) if runtime_root else None
        self.store, self.manager, self.runtime = store, workspace_manager, runtime
        self.planner, self.dispatch, self.attempt_factory = planner, dispatch, attempt_factory
        self.ask = ask
        self._auto_approve_repo = None
        self._model_overrides = {}
        self._hybrid_overrides = {}
        self._chat_models = {}
        self.run_id = None
        self._context = SessionContext()
        self._critical, self._stream = SimpleQueue(), Queue(maxsize=512)
        self._loop, self._thread = None, None
        self._ready = threading.Event()
        self._busy = False
        self._closing = False
        self._jobs = set()
        self._chat_cancellations = set()
        self._seen_version = None
        self._pending = 0
        self._pending_lock = threading.Lock()
        self._attempt_status, self._log_offsets = {}, {}
        self._state_lock = threading.Lock()
        self._shutdown_future = None

    @property
    def history(self):
        return self._context.history

    @history.setter
    def history(self, value):
        self._context.history = value

    @property
    def _clarifying(self):
        return self._context.clarifying

    @_clarifying.setter
    def _clarifying(self, value):
        self._context.clarifying = list(value)

    def _publish_context(self):
        self.publish({
            'type': 'context',
            'status': self._context.status_line(),
            'usage_percent': self._context.usage_percent(),
            'messages': len(self._context.history),
            'pins': len(self._context.pins),
        })

    def publish(self, event):
        if event.get('type') == 'run':
            with self._state_lock:
                run = event['run']
                if run.run_id == self.run_id and self._seen_version is not None and run.version <= self._seen_version:
                    return
                if run.run_id != self.run_id:
                    self._attempt_status.clear()
                    self._log_offsets.clear()
                self.run_id, self._seen_version = run.run_id, run.version
                self._critical.put(event)
            return
        if event.get('run_id') and event['run_id'] != self.run_id: return
        if event.get('type') in ('output', 'activity'):
            try: self._stream.put_nowait(event)
            except Full: pass  # Only the bounded preview may be dropped; capture remains authoritative.
        else:
            self._critical.put(event)

    def drain(self, limit=256):
        result = []
        for source in (self._critical, self._stream):
            while len(result) < limit:
                try: result.append(source.get_nowait())
                except Empty: break
        return result

    def start(self):
        if self._thread is not None: return
        self._thread = threading.Thread(target=self._run_loop, name='codex-flow-controller', daemon=False)
        self._thread.start()
        self._ready.wait(5)
        if self._loop is None: raise RuntimeError('Controller loop did not start')

    def _run_loop(self):
        with asyncio.Runner() as runner:
            self._loop = runner.get_loop()
            self._ready.set()
            runner.run(self._serve())

    async def _serve(self):
        self._stopped = asyncio.Event()
        watcher = asyncio.create_task(self._watch())
        try: await self._stopped.wait()
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)

    async def _watch(self):
        while True:
            await asyncio.sleep(.5)
            if self.store is None or self.run_id is None: continue
            try:
                selected = self.run_id
                run = await asyncio.to_thread(self.store.read_run, selected)
                if selected != self.run_id: continue
                if run.version != self._seen_version:
                    self.publish({'type':'run','run':run})
                if not self._busy:
                    await asyncio.to_thread(self._observe_attempts,run)
            except Exception as error:
                self.publish({'type':'notice','message':f'Cannot refresh run: {type(error).__name__}'})
                await asyncio.sleep(2)

    def _attempt_directory(self, spec):
        from .workspace import _safe_path
        identity = spec['attempt_id']
        if str(UUID(identity)) != identity: raise ValueError('Invalid attempt UUID')
        directory = _safe_path(Path(spec['artifact_dir']))
        if directory.parent != self.root.resolve() or directory.name != 'attempt-' + identity:
            raise ValueError('Attempt logs are outside the private runtime root')
        return directory

    def _observe_attempts(self,run):
        terminal = {e['attempt_id']:e for e in run.events if e.get('type') == 'attempt_finished'}
        for item in self.store.list_attempts(run.run_id):
            spec = item['spec']
            identity = spec['attempt_id']
            tags = dict(run_id=run.run_id,task_id=item['task_id'],attempt_id=identity,stage=spec['selection']['role'],
                        provider='antigravity' if spec['selection'].get('provider')=='antigravity' else 'codex',agent_id=identity,parent_agent_id='controller')
            state = terminal.get(identity,{}).get('outcome','running')
            if self._attempt_status.get(identity) != state:
                self._attempt_status[identity] = state
                self.publish({**tags,'type':'stage','state':state,'cwd':spec['cwd'],
                              'message':terminal.get(identity,{}).get('error') or 'Recovered attempt status'})
            directory = self._attempt_directory(spec)
            from .privacy import private_root, managed_file
            if not directory.is_dir(): continue
            with private_root(directory,create=False) as user:
                for stream in ('stdout','stderr'):
                    path = directory / (stream + '.log')
                    if not path.is_file(): continue
                    key = (identity,stream)
                    position,decoder = self._log_offsets.get(key,(max(0,path.stat().st_size-131072),codecs.getincrementaldecoder('utf-8')('replace')))
                    with managed_file(path,user),path.open('rb') as file:
                        file.seek(position)
                        data = file.read(65536)
                    self._log_offsets[key] = (position+len(data),decoder)
                    if data: self.publish({**tags,'type':'output','stream':stream,'text':decoder.decode(data)})

    async def _log_page(self,identity,page=-1):
        await asyncio.to_thread(self._log_page_sync,identity,page)

    def _log_page_sync(self,identity,page=-1):
        if str(UUID(identity)) != identity: raise ValueError('Invalid attempt UUID')
        run = self._run()
        item = next((item for item in self.store.list_attempts(run.run_id) if item['spec']['attempt_id'] == identity),None)
        if item is None: raise ValueError('Attempt does not belong to the attached run')
        directory = self._attempt_directory(item['spec'])
        from .privacy import private_root, managed_file
        texts, size, pages = [], 0, 1
        with private_root(directory,create=False) as user:
            paths = [directory / (stream+'.log') for stream in ('stdout','stderr')]
            for path in paths:
                if path.is_file(): size = max(size,path.stat().st_size)
            page_bytes = 16384
            pages = max(1,(size+page_bytes-1)//page_bytes)
            page = pages-1 if page < 0 else min(page,pages-1)
            for path in paths:
                if not path.is_file(): continue
                with managed_file(path,user),path.open('rb') as stream:
                    # Each stream has independent pages. Repeat its final page
                    # rather than hiding a shorter stderr behind stdout's offset.
                    stream_pages = max(1,(path.stat().st_size+page_bytes-1)//page_bytes)
                    stream_page = min(page,stream_pages-1)
                    offset = stream_page*page_bytes
                    stream.seek(max(0,offset-3))
                    data = stream.read(page_bytes+6)
                start = min(offset,3)
                while start > 0 and start < len(data) and data[start] & 0xc0 == 0x80: start -= 1
                text = codecs.getincrementaldecoder('utf-8')('replace').decode(data[start:min(len(data),min(offset,3)+page_bytes)],final=False)
                texts.append(f'--- {path.name} · page {stream_page+1}/{stream_pages} ---\n'+text)
        self.publish({'type':'document','title':f'Raw log · page {page+1}/{pages}',
                      'run_id':run.run_id,'attempt_id':identity,'page':page,'pages':pages,'follow_tail':page == pages-1,
                      'path':str(directory),'text':'\n'.join(texts)})

    def submit(self, line):
        self.start()
        with self._pending_lock:
            if self._closing: raise ValueError('Terminal is closing')
            control = (line.get('action') in ('pause','cancel') if isinstance(line,dict) else line.strip() in ('/pause','/cancel'))
            if self._pending >= 4 and not control:
                raise ValueError('Four requests are pending. Wait or use cancel.')
            self._pending += 1
        return asyncio.run_coroutine_threadsafe(self._guarded(line), self._loop)

    async def _guarded(self, line):
        task = asyncio.current_task()
        self._jobs.add(task)
        try:
            with telemetry.bind_sink(self.publish):
                if isinstance(line,dict): await self.handle_action(**line)
                else: await self.handle(line)
        except Exception as error:
            from .capabilities import Unavailable
            from .errors import exception_details
            details=exception_details(error)
            self.publish({'type':'error','message':'\n'.join(f"{item['category']}: {item['detail']}" for item in details),
                          'attention':isinstance(error,Unavailable) or not isinstance(error,(ValueError,KeyError))})
        except SystemExit:
            self.publish({'type':'document','title':'Help','text':HELP})
        finally:
            self._jobs.discard(task)
            with self._pending_lock: self._pending -= 1

    def submit_action(self,action,**values):
        return self.submit(dict(action=action,**values))

    @property
    def auto_approve(self):
        return self._auto_approve_repo == self.repo

    def _set_permissions(self, mode):
        if mode not in ('manual', 'auto-approve'):
            raise ValueError('Usage: /permissions manual or /permissions auto-approve')
        self._auto_approve_repo = self.repo if mode == 'auto-approve' else None
        message = ('Auto-approve is on for new plans in this project for this session.'
                   if self.auto_approve else 'Manual plan approval is on.')
        self.publish({'type': 'notice', 'message': message})

    def model_settings(self):
        from .config import codex_model_settings, load_config

        repo = self.repo
        config = load_config(repo, {'roles': self._model_overrides.get(repo, {})})
        roles = config.roles
        chat = self._chat_models.get(repo)
        if chat is None and config.conversation is not None:
            chat = config.conversation.model, config.conversation.effort
        if chat is None:
            model, effort, _ = codex_model_settings(Path.home())
            chat = model, effort
        return repo, roles, chat

    def hybrid_settings(self):
        from .config import load_config
        policy = load_config(self.repo, {'policy': self._hybrid_overrides.get(self.repo, {})}).policy
        return {'gemini_assistance': policy.gemini_assistance, 'gemini_model': policy.gemini_model}

    def model_catalog(self, repo):
        from .capabilities import probe_environment
        from .config import load_config

        report = probe_environment(repo, load_config(repo, {}), live=True, include_hidden=False)
        return report.catalog_pairs, report.failure

    async def handle_action(self,action,run_id=None,**values):
        """Typed UI requests bind human decisions to their displayed run/candidate."""
        from . import controller
        if action == 'permissions':
            if values['repo'] != self.repo:
                raise ValueError('Project changed. Reopen /permissions for the current project.')
            self._set_permissions(values['mode'])
            return
        if action == 'model':
            from .contracts import ModelCandidate

            repo = values['repo']
            if repo != self.repo:
                raise ValueError('Project changed. Reopen model settings for the current project.')
            changes = values.get('changes')
            if changes is None:
                changes = [values]  # Keep existing single-entry callers working.
            hybrid = values.get('hybrid')
            if hybrid is not None:
                from .contracts import ExecutionPolicy
                if set(hybrid) != {'gemini_assistance', 'gemini_model'}:
                    raise ValueError('Invalid Gemini settings.')
                ExecutionPolicy(**hybrid)
                hybrid = dict(hybrid)
            validated = []
            for change in changes:
                role, tier = change['role'], change['tier']
                if role not in ('conversation', 'exploration', 'planning', 'implementation', 'repair', 'review'):
                    raise ValueError('Choose a supported model stage.')
                if tier not in ('normal', 'strong') or (role == 'conversation' and tier != 'normal'):
                    raise ValueError('Choose a supported routing tier.')
                candidate = ModelCandidate(change['model'], change['effort'])
                if candidate.model.startswith('-'):
                    raise ValueError('Enter an exact model ID.')
                from .config import _pool
                pool = change.get('pool', [{'model': candidate.model, 'effort': candidate.effort}])
                candidates = _pool(pool, 'model pool')
                if not candidates or candidates[0] != candidate or any(item.model.startswith('-') for item in candidates):
                    raise ValueError('Invalid model pool.')
                validated.append((role, tier, candidate, pool))
            # Validate the complete batch before committing any session overrides.
            saved = None
            if values.get('save_default', False):
                from .config import save_model_defaults
                saved = save_model_defaults(changes, hybrid)
            if hybrid is not None:
                self._hybrid_overrides[repo] = hybrid
            roles = self._model_overrides.get(repo, {}).copy()
            for role, tier, candidate, pool in validated:
                if role == 'conversation':
                    self._chat_models[repo] = candidate.model, candidate.effort
                else:
                    roles[role] = {**roles.get(role, {}), tier: pool}
            if validated or hybrid is not None:
                self._model_overrides[repo] = roles
                message = (f'Saved model defaults for future sessions and projects in {saved}.' if saved else
                           f'Applied {len(validated) + int(hybrid is not None)} model setting(s) for this project session.')
                self.publish({'type': 'answer', 'message': message})
            return
        if action == 'project':
            if self._busy or self._chat_cancellations: raise ValueError('Finish or cancel current work before changing projects.')
            if self.run_id and (run_state(self._run()) not in ('completed','cancelled','failed','needs_attention') or self.store.list_workers(self.run_id)):
                raise ValueError('The current run still needs to be resolved before switching projects.')
            path=Path(values['path']).expanduser()
            path=(self.repo/path).resolve()
            if not path.is_dir(): raise ValueError('Choose an existing project folder.')
            with self._state_lock:
                self.repo,self.run_id,self._seen_version=path,None,None
                self._attempt_status.clear(); self._log_offsets.clear()
            self._context.clear(include_pins=True)
            self._publish_context()
            self.publish({'type':'project','path':str(path)})
            return
        if action == 'runs':
            self._storage()
            items=[]
            with self.store._connection() as conn:
                for row in conn.execute('SELECT run_id,config FROM runs JOIN config_revisions USING(revision) ORDER BY updated_at DESC'):
                    if Path(json.loads(row['config'])['repo']).resolve()!=self.repo: continue
                    run=self.store._read(conn,row['run_id'])
                    items.append({'id':run.run_id,'label':f'{run_state(run)} · {run.run_id}'})
                    if len(items)==50:break
            self.publish({'type':'ui_options','action':'attach','items':items})
            return
        if action == 'attach':
            # UUID parser is the same canonical guard used by the CLI.
            return await self.handle('/attach '+str(UUID(run_id)))
        run=self._run()
        if run_id != run.run_id: raise ValueError('The selected run changed. Review the current run before continuing.')
        if action in ('pause','cancel','resume','diff','report','plan'):
            return await self.handle('/'+action)
        if action == 'approve':
            if self._busy: raise ValueError('Wait for planning to finish.')
            controller.approve_run(run.run_id,values['plan_hash'],store=self.store)
            return await self._advance()
        if action == 'revise':
            if self._busy: raise ValueError('Pause before changing the run configuration.')
            revised=controller.revise_run(run.run_id,self.repo/Path(values['path']),store=self.store)
            self.publish({'type':'run','run':revised})
            return
        if action == 'decisions':
            if self._busy: raise ValueError('Wait for a stopped decision boundary.')
            from .cli import _decision_workspace
            plan=latest_event(run,'plan_ready') or {}
            if not plan: raise ValueError('No validated plan exists. Use Retry planning for a planning failure.')
            items=[]
            for criterion in plan['plan']['criteria']:
                if not criterion.get('manual'): continue
                task=next((t for t in plan['plan']['tasks'] if criterion['id'] in t['criterion_ids']),None)
                workspace=_decision_workspace(run,self.manager,task_id=task['id'] if task else None)
                candidate=self.manager.fingerprint(workspace)
                if any(e.get('type')=='manual_acceptance' and e.get('criterion_id')==criterion['id'] and e.get('candidate_fingerprint')==candidate for e in run.events): continue
                items.append({'id':criterion['id'],'kind':'accept','candidate':candidate,
                              'label':criterion['description']})
            review=latest_event(run,'review_recorded') or {}
            for finding in review.get('findings',[]):
                if any(e.get('type')=='finding_waived' and e.get('finding_id')==finding['id'] and e.get('candidate_fingerprint')==review['candidate_fingerprint'] for e in run.events): continue
                items.append({'id':finding['id'],'kind':'waive','candidate':review['candidate_fingerprint'],
                              'label':f"{finding['severity']} · {finding['reason']}"})
            self.publish({'type':'ui_options','action':'decision','run_id':run.run_id,'items':items})
            return
        if action == 'decision':
            if self._busy: raise ValueError('Human evidence requires a stopped decision boundary.')
            evidence=values['evidence'].strip()
            if not evidence or len(evidence.encode('utf-8'))>1024*1024: raise ValueError('Enter nonempty evidence or a reason, up to 1 MiB.')
            from .cli import _human_accept,_decision_workspace
            if values['kind']=='accept':
                _human_accept(run.run_id,values['identity'],values['candidate'],evidence,store=self.store,manager=self.manager)
            elif values['kind']=='waive':
                from .review import waive_finding
                review=latest_event(run,'review_recorded') or {}
                workspace=_decision_workspace(run,self.manager,task_id=review.get('task_id'))
                waive_finding(run.run_id,values['identity'],values['candidate'],evidence,store=self.store,
                              current_fingerprint=self.manager.fingerprint(workspace))
            else: raise ValueError('Unknown decision type.')
            self.publish({'type':'run','run':self._run()})
            self.publish({'type':'notice','message':'Decision recorded. Choose Resume to revalidate the candidate.'})
            return
        raise ValueError('Unknown UI action.')

    def _storage(self):
        from .controller import _store
        from .workspace import WorkspaceManager
        if self.store is None: self.store = _store(None, self.root)
        if self.root is None: self.root = self.store.path.parent
        if self.manager is None:
            self.manager = WorkspaceManager(self.root, checkout_root=self.root.parent / 'worktrees')

    def _runtime(self):
        self._storage()
        if self.runtime is None:
            from .runtime import create_runtime
            self.runtime = create_runtime(self.store, self.root, workspace_manager=self.manager)
        return self.runtime

    def _run(self):
        self._storage()
        if self.run_id is None: raise ValueError('No active run. Use /attach RUN_UUID to inspect an existing run.')
        return self.store.read_run(self.run_id)

    def _has_unresolved_run(self):
        """Return True when the attached run has not reached a terminal state or still has workers."""
        if not self.run_id:
            return False
        run = self._run()
        return run_state(run) in _UNRESOLVED_RUN_STATES or bool(self.store.list_workers(self.run_id))

    def _busy_notice(self):
        """Return a clear user-facing notice when a pipeline operation or unresolved run is active."""
        if self._busy:
            return 'Pipeline work is in progress; progress continues. Use Review plan when ready, or ask a specific question.'
        if self.run_id and run_state(self._run()) == 'awaiting_approval':
            return 'A plan is awaiting approval. Use Review plan when ready, or ask a specific question.'
        return 'An active run is not yet resolved. Review, resume, or cancel the current run before starting another change.'

    @contextmanager
    def _execution(self):
        if self._busy: raise ValueError('A pipeline operation is already active. You can ask questions, inspect, pause, or cancel.')
        self._busy = True
        try: yield
        finally: self._busy = False

    async def _plan(self, request):
        from .config import load_config
        from .controller import approve_run, start_run
        if not request.strip() or len(request.encode('utf-8')) > 1024 * 1024:
            raise ValueError('Request must be nonempty and no larger than 1 MiB')
        if self._context.pins:
            pinned = '\n'.join(f'- {item}' for item in self._context.pins)
            request = f'{request.rstrip()}\n\nPinned session context:\n{pinned}'
        with self._execution():
            from .cli import _prepare_repository
            self.repo = _prepare_repository(self.repo,announce=False)
            self._storage()
            if self._has_unresolved_run():
                raise ValueError('Resolve or cancel the current run before starting another change.')
            runtime = self._runtime() if self.planner is None else self.runtime
            config = load_config(self.repo, {'roles': self._model_overrides.get(self.repo, {}),
                'policy': self._hybrid_overrides.get(self.repo, {})})
            auto_approve = self.auto_approve
            run = await start_run(self.repo, request, config, store=self.store, runtime_root=self.root,
                                  workspace_manager=self.manager, runtime=runtime, planner=self.planner)
            approved = auto_approve and self.auto_approve and run_state(run) == 'awaiting_approval'
            if approved:
                plan = latest_event(run, 'plan_ready')
                try:
                    run = approve_run(run.run_id, plan['approval_hash'], store=self.store)
                except Exception:
                    self.publish({'type': 'run', 'run': self.store.read_run(run.run_id)})
                    raise
                self.publish({'type': 'notice', 'message': 'Auto-approved the validated plan. Starting work.'})
            self.publish({'type':'run','run':run})
        if approved:
            await self._advance()

    async def _advance(self):
        from .controller import advance_run
        with self._execution():
            run = self._run()
            if run_state(run) in ('awaiting_approval','completed','cancelled','failed'):
                self.publish({'type':'run','run':run})
                return
            run = await advance_run(run.run_id, store=self.store, runtime_root=self.root,
                                    runtime=self._runtime(), dispatch=self.dispatch,
                                    attempt_factory=self.attempt_factory, resume=True)
            self.publish({'type':'run','run':run})

    async def _question(self, line):
        if (self._busy or self._has_unresolved_run()) and _is_bare_acknowledgement(line):
            self.publish({'type': 'notice', 'message': self._busy_notice()})
            return
        if self.ask is None:
            from .chat import ask as default_ask
        else: default_ask = self.ask
        cancellation = asyncio.Event()
        self._chat_cancellations.add(cancellation)
        identity = str(uuid4())
        with telemetry.scope(stage='conversation',task_id='request',attempt_id=identity,
                             provider='codex',agent_id=identity,parent_agent_id='controller'):
            telemetry.emit({'type':'stage','state':'running','message':'Read-only project inspection'})
            try:
                options = {}
                if self.ask is None:
                    _, _, chat = self.model_settings()
                    if all(chat):
                        options['model_override'] = chat
                if self._context.summary:
                    options['context_summary'] = self._context.summary
                if self._context.pins:
                    options['pinned_context'] = tuple(self._context.pins)
                answer = await default_ask(self.repo, line, history=tuple(self.history),
                                           cancel_event=cancellation, **options)
                if not isinstance(answer, dict) or answer.get('intent') not in ('answer','change','clarify'):
                    raise ValueError('Invalid conversation response')
                blocked_change = answer['intent'] == 'change' and (self._busy or self._has_unresolved_run())
                reply = self._busy_notice() if blocked_change else answer['message']
                self._context.record_turn(line, reply)
                self._publish_context()
                if not blocked_change:
                    self.publish({'type':'answer','message':reply})
                telemetry.emit({'type':'stage','state':'completed','message':'Read-only response verified'})
            except BaseException:
                telemetry.emit({'type':'stage','state':'failed','message':'Read-only request interrupted'})
                raise
            finally:
                self._chat_cancellations.discard(cancellation)
        if answer['intent'] == 'change':
            if self._busy or self._has_unresolved_run():
                self._clarifying = []
                self.publish({'type': 'notice', 'message': self._busy_notice()})
                return
            # Preserve the user's clarification chain, never a model-rewritten scope.
            request = '\n\n'.join([*self._clarifying,line])
            self._clarifying = []
            await self._plan(request)
        elif answer['intent'] == 'clarify':
            self._clarifying = [*self._clarifying,line][-12:]
        else: self._clarifying = []

    async def _artifact(self, kind):
        with self._execution():
            await asyncio.to_thread(self._artifact_sync,kind)

    def _artifact_sync(self, kind):
        from .report import render_report
        run = self._run()
        directory = self.manager._run(run.run_id)
        workspace = self.manager._load(directory / 'integration.json')
        self.manager._owned(workspace)
        candidate = self.manager.fingerprint(workspace)
        if kind == 'diff':
            path = directory / 'candidate.patch'
            self.manager.export_patch(workspace, path)
        else:
            path = directory / ('report-' + uuid4().hex + '.json')
            render_report(run.run_id, path, store=self.store, workspace_manager=self.manager)
        # Display is bounded; the complete artifact is retained at the named path.
        with path.open('rb') as stream: data = stream.read(512 * 1024 + 1)
        truncated = len(data) > 512 * 1024
        text = data[:512 * 1024].decode('utf-8', 'replace')
        self.publish({'type':'document','title':kind,'run_id':run.run_id,'path':str(path),'candidate':candidate,
                      'text':text + ('\n[Preview truncated; complete artifact at path above.]' if truncated else '')})

    async def handle(self, line):
        from .shell import _arguments
        from . import controller
        line = line.strip()
        if not line: return
        if len(line.encode('utf-8')) > 1024 * 1024: raise ValueError('Input exceeds 1 MiB')
        if not line.startswith('/'): return await self._question(line)
        command, _, tail = line[1:].partition(' ')
        if command == 'hybrid':
            mode=tail.strip().lower()
            if mode not in ('on','off'): raise ValueError('Use /hybrid on or /hybrid off.')
            self._hybrid_overrides[self.repo]={'gemini_assistance':mode=='on', 'gemini_model':'gemini-4-hydrogen-medium'}
            self.publish({'type':'notice','message':'Gemini planning, execution, repair and review advice '+('enabled' if mode=='on' else 'disabled')+' for new runs in this project session. Codex implements and verifies the work.'})
            return
        if command == 'permissions':
            return self._set_permissions(tail.strip())
        if command == 'run': return await self._plan(tail)
        if command == 'chat':
            if not tail.strip():
                self.publish({'type':'notice','message':'Type your question directly in the persistent input bar.'})
                return
            return await self._question(tail)
        if command == 'context':
            sub_raw = tail.strip()
            sub, _, rest = sub_raw.partition(' ')
            sub_lower = sub.lower()
            if not sub_raw or sub_lower == 'show':
                run = self._run() if self.run_id and self.store else None
                self.publish({
                    'type': 'document',
                    'title': 'Context',
                    'text': self._context.format_report(self.repo, runtime_root=self.root, run=run),
                })
                return
            if sub_lower == 'pin':
                index = self._context.pin(rest)
                self._publish_context()
                self.publish({'type': 'notice', 'message': f'Pinned context note #{index}.'})
                return
            if sub_lower == 'unpin':
                removed = self._context.unpin(rest)
                self._publish_context()
                self.publish({'type': 'notice', 'message': f'Removed {removed} pinned context note(s).'})
                return
            if sub_lower == 'clear':
                arg = rest.strip().lower()
                if arg not in ('', 'all'):
                    raise ValueError('Usage: /context clear [all]')
                include_pins = arg == 'all'
                self._context.clear(include_pins=include_pins)
                self._publish_context()
                self.publish({
                    'type': 'notice',
                    'message': ('Cleared all session context including pinned notes.'
                                if include_pins else 'Cleared conversation history and summary.'),
                })
                return
            if sub_lower == 'compact':
                command, tail = 'compact', rest
            else:
                raise ValueError('Usage: /context [show | pin NOTE | unpin N|all | clear [all] | compact [focus]]')
        if command == 'compact':
            res = self._context.compact(tail.strip())
            self._publish_context()
            if res.compacted_messages == 0:
                self.publish({'type': 'notice', 'message': 'No conversation history to compact.'})
            else:
                self.publish({
                    'type': 'notice',
                    'message': (
                        f'Compacted {res.compacted_messages} message(s), kept {res.kept_messages}: '
                        f'{res.before_chars:,} -> {res.after_chars:,} chars '
                        f'(~{res.before_tokens:,} -> ~{res.after_tokens:,} tokens).'
                    ),
                })
            return
        if command == 'clear':
            if tail.strip():
                raise ValueError('Usage: /clear')
            self._context.clear(include_pins=False)
            self._publish_context()
            pins_note = (
                f' ({len(self._context.pins)} pinned note(s) kept; use /context clear all to remove)'
                if self._context.pins else ''
            )
            self.publish({'type': 'notice', 'message': 'Cleared conversation history and summary.' + pins_note})
            return
        if command == 'help':
            self.publish({'type':'document','title':'Help','text':HELP})
            return
        if command == 'project':
            if self._busy or self.run_id: raise ValueError('Open another terminal to switch projects while a run is attached.')
            args = _arguments(tail)
            if len(args) != 1: raise ValueError('Usage: /project "PATH"')
            repo = (self.repo / Path(args[0]).expanduser()).resolve()
            if not repo.is_dir(): raise ValueError('Project folder does not exist')
            self.repo = repo
            self._context.clear(include_pins=True)
            self._publish_context()
            self.publish({'type':'notice','message':f'Project · {repo}'})
            return
        args = _arguments(tail)
        if command in ('attach','status'):
            if args:
                if len(args) != 1 or str(UUID(args[0])) != args[0]: raise ValueError('Use an explicit canonical run UUID')
                if self._busy: raise ValueError('Cannot switch runs during execution')
                self._storage()
                run = self.store.read_run(args[0])
                if run.config.repo.resolve() != self.repo: raise ValueError('Run belongs to another project')
                self.publish({'type':'run','run':run})
            self.publish({'type':'run','run':self._run()})
            await asyncio.to_thread(self._observe_attempts,self._run())
            return
        if command == 'log':
            if len(args) not in (1,2): raise ValueError('Usage: /log ATTEMPT_UUID [PAGE_NUMBER]')
            return await self._log_page(args[0],int(args[1]) if len(args)>1 else -1)
        if command == 'plan':
            run = self._run()
            plan = latest_event(run,'plan_ready') or {}
            self.publish({'type':'document','title':'Plan','text':json.dumps(plan,indent=2,ensure_ascii=False)})
            return
        if command in ('pause','cancel'):
            if args: raise ValueError(f'Usage: /{command} (applies to the whole active run)')
            if command == 'cancel':
                for cancellation in self._chat_cancellations: cancellation.set()
            if self.run_id is None:
                if command == 'cancel': return
                raise ValueError('No active run')
            self._run()
            controller.submit_control(self.run_id, command, store=self.store)
            self.publish({'type':'notice','message':f'{command.capitalize()} requested for the whole run; stop is not yet confirmed.'})
            if not self._busy:
                from .locks import LockBusy
                try:
                    with self.store.claim_run(self.run_id):
                        if not self.store.list_workers(self.run_id):
                            await controller.apply_control_requests(self.run_id,store=self.store,
                                cancel_owned=lambda: asyncio.sleep(0,result=True))
                except LockBusy: pass
                self.publish({'type':'run','run':self._run()})
            return
        if command == 'approve':
            if len(args) != 1: raise ValueError('Usage: /approve EXACT_PLAN_HASH (view /plan first)')
            if self._busy: raise ValueError('Wait for the current stage to reach its decision boundary')
            controller.approve_run(self._run().run_id,args[0],store=self.store)
            return await self._advance()
        if command == 'resume':
            if args: raise ValueError('Usage: /resume')
            run = self._run()
            attention = latest_event(run,'needs_attention') or {}
            finished = latest_event(run,'attempt_finished') or {}
            if (run_state(run) == 'needs_attention' and not latest_event(run,'plan_ready')
                    and ((attention.get('reason') == 'planning-failed' and attention.get('category') == 'LockBusy')
                         or (finished.get('task_id') == 'planning' and finished.get('error') == 'invalid-output'
                             and (attention.get('reason') == 'invalid-output' or
                                  (attention.get('reason') == 'planning-failed' and attention.get('category') == 'RuntimeUnavailable'
                                   and str(attention.get('detail','')).startswith('invalid-output')))))):
                self.publish({'type':'notice','message':'Retrying planning in a new run; the previous run record is retained.'})
                return await self._plan(run.request_ref)
            return await self._advance()
        if command == 'revise':
            if self._busy: raise ValueError('Pause before revising the approved configuration')
            from .cli import _parser
            if '--help' in args or '-h' in args:
                self.publish({'type':'document','title':'Help','text':HELP})
                return
            parsed = _parser().parse_args(['revise',self._run().run_id,*args])
            run = controller.revise_run(parsed.run_id,self.repo / parsed.config,store=self.store)
            self.publish({'type':'run','run':run})
            return
        if command in ('diff','report'):
            if self._busy: raise ValueError('Pause the run before exporting a stable candidate')
            return await self._artifact(command)
        if command in ('accept','waive'):
            if self._busy: raise ValueError('Human evidence requires a stopped decision boundary')
            if not latest_event(self._run(),'plan_ready'):
                raise ValueError('There is no validated plan to accept or waive. Inspect the planning error; /resume can retry a rejected planning response.')
            from .cli import _parser, _read, _human_accept, _decision_workspace
            if '--help' in args or '-h' in args:
                self.publish({'type':'document','title':'Help','text':HELP})
                return
            inline = bool(args and not args[0].startswith('-'))
            if inline:
                parts = tail.split(maxsplit=2)
                if len(parts) != 3 or not parts[2].strip():
                    raise ValueError(f'Usage: /{command} CRITERION_OR_FINDING_ID CANDIDATE_HASH evidence or reason')
                identity,candidate,evidence = parts
                parsed = SimpleNamespace(run_id=self._run().run_id,criterion=identity,finding=identity,candidate=candidate)
            else:
                parsed = _parser().parse_args([command,self._run().run_id,*args])
            if command == 'accept':
                if not parsed.candidate: raise ValueError('Supply --candidate with the exact fingerprint shown in attention details')
                text = evidence if inline else _read(self.repo / parsed.evidence_file,'Acceptance evidence')
                _human_accept(parsed.run_id,parsed.criterion,parsed.candidate,text,
                              store=self.store,manager=self.manager)
            else:
                from .review import waive_finding
                review = latest_event(self._run(),'review_recorded') or {}
                workspace = _decision_workspace(self._run(),self.manager,task_id=review.get('task_id'))
                text = evidence if inline else _read(self.repo / parsed.reason_file,'Waiver reason')
                waive_finding(parsed.run_id,parsed.finding,parsed.candidate,text,
                              store=self.store,current_fingerprint=self.manager.fingerprint(workspace))
            self.publish({'type':'run','run':self._run()})
            self.publish({'type':'notice','message':'Human evidence recorded. Use /resume to revalidate the candidate.'})
            return
        raise ValueError(f'Unknown command /{command}. Use /help.')

    def close(self):
        """Keep the UI alive while owned children acknowledge cancellation."""
        if self._loop is None: return None
        if self._shutdown_future is not None:
            if not self._shutdown_future.done() or self._shutdown_future.exception() is None:
                return self._shutdown_future
        if self._loop.is_closed():
            result = Future()
            result.set_result(None)
            return result
        self._closing = True
        self._shutdown_future = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
        return self._shutdown_future

    async def _shutdown(self):
        try: await self._shutdown_owned()
        except BaseException:
            self._closing = False
            raise

    async def _shutdown_owned(self):
        requested = set()
        # Do not abandon owned workers by cancelling controller coroutines.
        while self._pending:
            for event in self._chat_cancellations: event.set()
            if self._busy and self.run_id and self.run_id not in requested:
                from .controller import submit_control
                submit_control(self.run_id,'cancel',store=self.store)
                requested.add(self.run_id)
            await asyncio.sleep(.1)
        self._stopped.set()

    def join(self):
        if self._thread is not None: self._thread.join(timeout=5)


HELP = '''Type a question or describe a change. Questions stay read-only; changes open planning.
No text is sent to an active worker terminal.

/model                        Set the model and reasoning effort by stage
/permissions                  Choose how new plans are approved
/hybrid on|off               Gemini via agy planning, execution, repair and review for new runs (medium effort)
/permissions auto-approve     Auto-approve new validated plans for this project and session
/permissions manual            Require approval for new plans
/chat                         Ask a read-only question
/context [show|pin|unpin|clear] Inspect or manage session context and pinned notes
/compact [focus]              Compact older conversation turns into a bounded summary
/clear                        Clear conversation history and compacted summary
/plan                         Inspect the complete current plan and exact hash
/approve EXACT_PLAN_HASH      Approve the displayed plan, then execute
/pause                        Request a pause for the whole run at a safe boundary
/cancel                       Cancel the whole run / current read-only request
/resume                       Reconcile and continue within the approved budget
/revise --config "PATH"        Revise limits/policy; requires renewed exact-plan approval
/attach RUN_UUID              Inspect or resume an existing run in this project
/status                       Refresh the attached run
/diff                         Inspect and export the candidate patch
/report                       Inspect and export the JSON report
/log ATTEMPT_UUID [PAGE]       Inspect retained raw logs (Ctrl+PgUp/PgDn changes page)
/accept --criterion ID --candidate HASH --evidence-file "PATH"
/waive --finding ID --candidate HASH --reason-file "PATH"
/accept CRITERION_ID HASH evidence text (inline alternative)
/waive FINDING_ID HASH reason text (inline alternative)
/project "PATH"               Change project before attaching a run
/exit                         Cancel owned active work, then close safely

F6 / Shift+F6 select stage or agent · F2 activity/raw · F3 expand · Esc split view
F4 chat input · F7 latest output · PgUp/PgDn scroll focused pane
Ctrl+P pause run · Ctrl+X cancel run
Existing noninteractive codex-flow subcommands retain their normal contracts.
'''
