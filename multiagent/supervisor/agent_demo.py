"""Academic three-role planning demo. Uses the existing supervisor; never approves or executes vehicles."""
from __future__ import annotations
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from mission_control.supervisor.graph import Supervisor
from mission_control.supervisor.agent_exchange import CoordinationConfig
from multiagent.supervisor.pipeline_demo import TEXT, SCENARIO, ROOT, save, refresh_artifacts
from mission_control.paths import source_path

REORDER='multiagent/fixtures/supervisor/agent_reorder.scenario.json'


def demo(out,*,case='nominal',mode='replanning',with_mcp=False,tool_fault=None,tool_retries=0):
    out=Path(out)
    if out.exists():raise FileExistsError('demo output must be new')
    if case not in {'nominal','reorder','battery','invalid'}or mode not in {'legacy','specialists','replanning'}:raise ValueError('demo mode/case')
    scenario='multiagent/fixtures/supervisor/agent_invalid.scenario.json'if case=='invalid'else REORDER if case=='reorder'else SCENARIO
    text=TEXT+(' La batería del drone_02 está al 20 %.'if case=='battery'else'')
    if case=='invalid':text=text.replace('con tramos de 1 m como máximo, ','')
    out.mkdir(parents=True);start=time.perf_counter()
    config=CoordinationConfig(enabled=mode!='legacy',replan=mode=='replanning')
    with tempfile.TemporaryDirectory(prefix='tfg-agent-demo-')as private:
        supervisor=Supervisor(scenario,out_root=private,coordination_config=config)
        planned=supervisor.plan(text);planning_elapsed=time.perf_counter()-start
        shutil.copytree(planned['mission_dir'],out/'mission')
        calls=[]
        analysis_error=None
        if with_mcp and planned['status']=='PLANNED':
            from multiagent.supervisor.agent_analysis import analyze
            try:calls=asyncio.run(analyze(out/'mission',out/'mcp',scenario=scenario,retries=tool_retries,fault=tool_fault))
            except Exception as error:analysis_error=dict(type=type(error).__name__,reason='MCP_SESSION_UNAVAILABLE')
        source_paths=[str(source_path('multiagent/supervisor/'+n).relative_to(ROOT))for n in ('agent_exchange.py','agents.py','graph.py','agent_demo.py','agent_analysis.py')]
        source=dict(files_sha256={n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest()for n in source_paths},
                    git_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip(),
                    code_dirty=bool(subprocess.check_output(['git','status','--porcelain','--',*source_paths],cwd=ROOT).strip()))
        messages=supervisor.agent_exchange.messages if supervisor.agent_exchange else[]
        tools=[r for r in supervisor.tracer.records if r['kind']=='tool']
        accepted=planned['status']=='PLANNED' and (not with_mcp or bool(calls) and analysis_error is None and all(r['status']=='VALIDATED'for r in calls))
        status='PLANNED_PENDING_AUTHORIZATION'if accepted else planned['status']if planned['status']!='PLANNED'else'BLOCKED_TOOL_ANALYSIS'
        report=dict(schema='tfg.pipeline-demo/1',mission_id=planned['mission_id'],run_id='PLAN-'+planned['run_id'],planning_run_id=planned['run_id'],
            status=status,data_kind='SYNTHETIC_PLANNING',interpretation='DETERMINISTIC_RULES_NO_LLM_INFERENCE',
            physical_commands_sent=0,opik_remote_sent=False,execution_authorized=False,source=source,
            stages=[dict(stage='request_received',status='PASS',request=text),dict(stage='hierarchical_planning',status=planned['status'],duration_s=planning_elapsed),
                    dict(stage='independent_tool_analysis',status='NOT_REQUESTED'if not with_mcp else'VALIDATED'if accepted else'NOT_ACCEPTED'),
                    dict(stage='execution',status='NOT_REQUESTED_NO_AUTHORIZATION')],
            errors=[]if accepted else[dict(stage='planning_or_analysis',reason=r)for r in planned['reasons']]or[dict(stage='planning_or_analysis',reason='TOOL_ANALYSIS_NOT_ACCEPTED')],
            correlation=dict(mission_id=planned['mission_id'],planning_run_id=planned['run_id'],execution_id=None),
            agent_metrics=dict(message_count=len(messages),replan_proposals=sum(m['type']=='REPLAN_PROPOSAL'for m in messages),
                revision_requests=sum(m['type']=='REVISION_REQUEST'for m in messages),specialist_tool_calls=len(tools),
                specialist_tool_duration_s=sum(t['duration_s']for t in tools),mcp_calls=len(calls),mcp_duration_s=sum(c['duration_s']for c in calls),
                validation_duration_s=sum(r['duration_s']for r in supervisor.stage_timings if r['stage']=='validate')if any(r['stage']=='validate'for r in supervisor.stage_timings)else None,
                total_s=time.perf_counter()-start),
            node_timings=supervisor.stage_timings,mcp_calls=calls,analysis_error=analysis_error,
            limitations=['Three planning roles with bounded deterministic policies, not three generative model calls',
                         'No approval, flight execution or completion is requested',
                         'Context battery and energy models are declared synthetic inputs, not live telemetry',
                         'Tool deadlines include separately reported bounded completion/cleanup grace',
                         'The legacy baseline already contains domain validators and central repair heuristics'])
        save(out/'pipeline.json',report);refresh_artifacts(out)
        return report


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--case',choices=['nominal','reorder','battery','invalid'],default='nominal')
    p.add_argument('--mode',choices=['legacy','specialists','replanning'],default='replanning')
    p.add_argument('--with-mcp',action='store_true');p.add_argument('--tool-fault',choices=['tool-error','tool-timeout'])
    p.add_argument('--tool-retries',type=int,choices=(0,1),default=0);a=p.parse_args()
    if a.tool_fault and not a.with_mcp:p.error('tool fault requires actual MCP analysis')
    r=demo(a.out,case=a.case,mode=a.mode,with_mcp=a.with_mcp,tool_fault=a.tool_fault,tool_retries=a.tool_retries)
    print(json.dumps(dict(status=r['status'],mission_id=r['mission_id'],metrics=r['agent_metrics'],execution_authorized=False),indent=2))
    raise SystemExit(0 if r['status']=='PLANNED_PENDING_AUTHORIZATION'else 2)

if __name__=='__main__':main()
