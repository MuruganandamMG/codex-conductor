"""Managed Gemini advisory attempts sharing Codex run admission and cancellation."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
from .contracts import AttemptResult, Launcher
from .gemini_advisor import _resolve_agy_executable, build_argv, _parse_output, GeminiAdvisorError
from .process import run_process

DENIED_TOOLS = ['command(*)','read_file(*)','write_file(*)','read_url(*)',
                'execute_url(*)','download_url(*)','mcp(*)','read(*)','edit(*)','write(*)']

def _instruction_sources(cwd, env):
    """Find rules agy can load without Flow putting them in the prompt."""
    for directory in (cwd, *cwd.parents):
        for name in ('AGENTS.md', 'GEMINI.md'):
            if (directory/name).is_file():
                yield directory/name
        yield from (directory/'.agents'/'rules').glob('*.md')
    homes={Path(value) for key,value in env.items() if key.upper() in ('USERPROFILE','HOME') and value}
    homes.add(Path.home())
    for home in homes:
        gemini=home/'.gemini'
        for directory in (gemini,gemini/'config'):
            for name in ('AGENTS.md','GEMINI.md'):
                if (directory/name).is_file():
                    yield directory/name
        yield from (gemini/'config'/'rules').glob('*.md')
        yield from (gemini/'config'/'plugins').glob('*/rules/*.md')

def resolve_launcher(env):
    path=Path(_resolve_agy_executable(env)).resolve()
    return Launcher(path,hashlib.sha256(path.read_bytes()).hexdigest(),'installed-agy')

async def managed_advice(spec,context):
    # Pass the prompt as a direct argv item: no shell expansion or reliance on
    # unverified stdin behavior. The controller bounds it to 12 KB UTF-8.
    argv=build_argv(str(spec.launcher.executable),model=spec.selection.candidate.model)
    argv[argv.index('--settings')+1]=json.dumps({'permissions':{'deny':DENIED_TOOLS}})
    argv.remove('--print')
    argv+=['--mode','plan','--sandbox','--print-timeout',str(spec.timeout_s)+'s','--print='+context.prompt]
    if hashlib.sha256(spec.launcher.executable.read_bytes()).hexdigest()!=spec.launcher.sha256:
        return AttemptResult(spec.attempt_id,None,'failed','agy-launcher-changed')
    env=dict(context.env)
    # agy expands project and personal instructions before its first turn.
    # Keep its workspace independent of the approved task and fail closed if
    # an inherited or personal rule could still enter the advisory context.
    with tempfile.TemporaryDirectory(prefix='codex-flow-advice-') as temporary:
        advisory_cwd=Path(temporary).resolve()
        if any(_instruction_sources(advisory_cwd,env)):
            return AttemptResult(spec.attempt_id,None,'failed','agy-instruction-source')
        result=await run_process(argv,advisory_cwd,None,spec.timeout_s,spec.artifact_dir,
            env=env,cancel_event=context.cancel_event,on_spawn=context.on_spawn)
    result=replace(result,attempt_id=spec.attempt_id)
    if result.outcome!='completed':return result
    try:
        with result.stdout_path.open('rb') as stream:data=stream.read(64001)
        output=_parse_output(data)
        # Keep downstream context compact without cutting JSON in the middle.
        output={'version':1,'summary':output['summary'][:1200],
                'suggestions':[item[:400] for item in output['suggestions'][:5]]}
        return replace(result,output=output)
    except (GeminiAdvisorError,OSError) as error:
        return replace(result,outcome='failed',error=getattr(error,'category','artifact-io'))
