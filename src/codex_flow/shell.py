"""Live terminal entry point and literal Windows argument parsing."""
from pathlib import Path
import os
import shlex


def _arguments(line):
    if os.name != 'nt': return shlex.split(line)
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    lexer.quotes = '"'
    lexer.escape = ''
    return list(lexer)


def run_shell(repo, *, runtime_root=None, store=None, workspace_manager=None,
              runtime=None, planner=None, dispatch=None, attempt_factory=None, resume=None):
    if os.environ.get('CODEX_FLOW_WORKER') or os.environ.get('CODEX_FLOW_WORKER_RUN_ID'):
        raise ValueError('Workers cannot open the orchestration terminal')
    if resume is not None:
        raise ValueError('Native Codex sessions cannot be attached here. Use /attach with a Flow run UUID.')
    try:
        from .tui import FlowApp
    except ModuleNotFoundError as error:
        if error.name not in ('textual','rich'): raise
        raise ValueError('The live terminal requires Textual. Reinstall codex-flow with its pinned UI dependencies.') from None
    from .backend import FlowBackend
    backend = FlowBackend(Path(repo), runtime_root=runtime_root, store=store, workspace_manager=workspace_manager,
                          runtime=runtime, planner=planner, dispatch=dispatch, attempt_factory=attempt_factory)
    try:
        return FlowApp(backend).run() or 0
    finally:
        if backend._thread is not None and backend._thread.is_alive():
            pending = backend.close()
            if pending is not None: pending.result()
            backend.join()
