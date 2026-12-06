"""Optional authentic inference -> existing hierarchical planner -> validated offline plans; no execution."""
from __future__ import annotations
import argparse
from dataclasses import replace
import json
from pathlib import Path
import shutil
import socket
import subprocess
import time
from unittest.mock import patch
from mission_control.planning.inference.model_adapters import ModelResponse
from mission_control.supervisor.graph import Supervisor
from mission_control.planning.inference.planning_inference import PlanningInference, InferenceConfig
from mission_control.supervisor.agent_exchange import CoordinationConfig
from mission_control.interfaces.cli.preparation_demo import SCENARIO, TEXT
from mission_control.supervisor.executor_preparation import refresh_artifacts, save
from mission_control.domain import plans
ROOT=Path(__file__).resolve().parents[2]


def scenario_for(case):
    scenario=json.loads(SCENARIO.read_bytes());scenario['scenario_id']='generative_'+case+'_v1'
    if case in {'reorder','new_constraint','infeasible'}:scenario['parcel']['ground_visit_points']=['GP_N3','GP_N1','GP_N2']
    if case=='unavailable':scenario['availability_overrides']=dict(drone_02=dict(available=False,reason='Synthetic planning availability change; no live vehicle state'))
    if case=='new_constraint':scenario['rover_limits']['max_route_length_m']=12.0
    if case=='infeasible':scenario['rover_limits']['max_leg_length_m']=4.0
    return scenario


class InvalidReplyFixture:
    """Fault control only: never counted as a real model response."""
    def complete(self,*args,**kwargs):
        return ModelResponse('{"intent":{"drones_requested":2},"execution_authorized":true}',0,
            'controlled-invalid-reply','synthetic-fixture','SYNTHETIC')


def run_case(out,case='nominal',variant='D',config=InferenceConfig(),*,adapter=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=False);save(out/'scenario.json',scenario_for(case))
    text=TEXT.replace('tramos de 6 m','tramos de 4 m')if case=='infeasible'else TEXT
    if case=='wind':text+=' Viento de 100 km/h.'
    if variant not in {'A','B','C','D'}:raise ValueError('unknown comparison variant')
    inference=PlanningInference(replace(config,generative_replanning=variant=='D'),adapter=adapter)if variant in {'C','D'}else None
    if case=='invalid_reply':inference=PlanningInference(replace(config,provider='ollama'),adapter=InvalidReplyFixture())
    if case=='provider_failure':
        with socket.socket()as reservation:
            reservation.bind(('127.0.0.1',0));port=reservation.getsockname()[1]
        inference=PlanningInference(replace(config,provider='ollama',endpoint=f'http://127.0.0.1:{port}',timeout_s=1,retries=0))
    supervisor=Supervisor(out/'scenario.json',out_root=out/'generated',coordination_config=CoordinationConfig(
        enabled=variant!='A',replan=variant!='C',max_replans=1,budget_s=60),inference=inference)
    start=time.perf_counter()
    if case=='tool_failure':
        from mission_control.supervisor.agents import DroneAgent
        def unavailable(*args,**kwargs):raise OSError('CONTROLLED_OFFLINE_VALIDATOR_FAILURE')
        with patch.object(DroneAgent,'propose',unavailable):result=supervisor.plan(text)
    else:result=supervisor.plan(text)
    elapsed=time.perf_counter()-start;shutil.move(result['mission_dir'],out/'mission');(out/'generated').rmdir()
    inputs=out/'inputs';inputs.mkdir()
    from mission_control.domain import scenario as sc
    for name,path in dict(scenario=out/'scenario.json',context=sc.resolve(supervisor.scenario.context_path),
        site=supervisor.context.resolve(supervisor.context.site_path),fleet=supervisor.context.resolve(supervisor.context.fleet_path),
        capabilities=sc.resolve(supervisor.scenario.evidence_path)).items():shutil.copyfile(path,inputs/(name+'.json'))
    records=inference.records if inference else[];actual=sum(r.get('data_kind')=='MODEL_OUTPUT'for r in records)
    simulated=sum(r.get('data_kind')=='SYNTHETIC'for r in records);usage=[r['usage']for r in records if isinstance(r.get('usage'),dict)]
    tokens={name:sum(u.get(name,0)or 0 for u in usage)if len(usage)==len(records)and records else None for name in ('prompt_tokens','completion_tokens')}
    from mission_control.paths import source_path
    code=[str(source_path('multiagent/supervisor/'+n).relative_to(ROOT))for n in ('planning_inference.py','generative_demo.py','graph.py','agents.py','agent_exchange.py','executor_preparation.py')]
    source=dict(git_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip(),
        code_dirty=bool(subprocess.check_output(['git','status','--porcelain','--',*code],cwd=ROOT).strip()),
        files_sha256={n:plans.sha256_file(ROOT/n)for n in code})
    status='PLANNED_PENDING_AUTHORIZATION'if result['status']=='PLANNED'else result['status']
    metrics=dict(total_s=elapsed,model_calls=actual,synthetic_response_calls=simulated,attempts=len(records),
        retries=sum(r['attempt']>1 for r in records),invalid_responses=sum(r['status']=='INVALID_RESPONSE'for r in records),
        provider_errors=sum(r['status']=='PROVIDER_ERROR'for r in records),model_duration_s=sum(r['duration_s']for r in records),
        client_cpu_s=sum(r['client_cpu_s']for r in records),usage=tokens,
        validation_duration_s=sum(t['duration_s']for t in supervisor.stage_timings if t['stage']=='validate'),
        messages=len(supervisor.agent_exchange.messages)if supervisor.agent_exchange else 0,
        generative_revisions=sum(m['type']=='REPLAN_PROPOSAL'and'model_points'in m['payload']for m in supervisor.agent_exchange.messages)if supervisor.agent_exchange else 0)
    report=dict(schema='tfg.pipeline-demo/1',mission_id=result['mission_id'],planning_run_id=result['run_id'],run_id='PLAN-'+result['run_id'],
        status=status,data_kind='MODEL_ASSISTED_SYNTHETIC_PLANNING'if actual else'SYNTHETIC_FAULT_CONTROL'if simulated else'SYNTHETIC_PLANNING',
        interpretation='AUTHENTIC_LLM_PROPOSALS_DETERMINISTIC_VALIDATION'if actual else'CONTROLLED_SYNTHETIC_RESPONSE'if simulated else'NO_MODEL_RESPONSE_OR_DETERMINISTIC_BASELINE',
        physical_commands_sent=0,execution_authorized=False,opik_remote_sent=False,case=case,variant=variant,source=source,metrics=metrics,
        stages=[dict(stage='request_received',status='PASS',request=text),dict(stage='model_proposals',status='REAL_MODEL_OUTPUT'if actual else'SYNTHETIC_CONTROL'if simulated else'NO_MODEL_RESPONSE'),
            dict(stage='hierarchical_planning',status=result['status']),dict(stage='execution',status='NOT_REQUESTED_NO_AUTHORIZATION')],
        errors=[dict(stage='planning',reason=r)for r in result['reasons']],limitations=[
            'All environment, battery and availability inputs are synthetic declarations; no new SITL execution',
            'A and B retain existing domain validators and repair heuristics; A is not a baseline without specialist knowledge',
            'Only MODEL_OUTPUT records are actual inference responses; fault controls are separate',
            'Supervisor proposes interpretation and sector ownership; specialists propose bounded named-point decisions',
            'Arbitrary coordinates, new objectives, free-form DAGs and changes of safety limits are not applied',
            'CPU is client-process time only; service timings and tokens are separate when available'])
    save(out/'pipeline.json',report);refresh_artifacts(out);return report


def run(out,config=InferenceConfig()):
    out=Path(out);out.mkdir(parents=True,exist_ok=False);results={}
    for case in ('nominal','infeasible','reorder','unavailable','new_constraint','invalid_reply','provider_failure','tool_failure'):
        results[case]=run_case(out/case,case,config=config)
    summary=dict(schema='tfg.generative-demo/1',results={k:dict(status=v['status'],metrics=v['metrics'],data_kind=v['data_kind'])for k,v in results.items()},
        new_execution=False,execution_authorized=False,commands_sent=0,configured_provider=config.provider,
        actual_model_calls=sum(v['metrics']['model_calls']for v in results.values()))
    save(out/'demo-result.json',summary);return summary


def parser():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--provider',choices=['none','ollama','eetac','aida-qwen'],default='none');p.add_argument('--model');p.add_argument('--endpoint')
    p.add_argument('--timeout',type=float,default=8);p.add_argument('--retries',type=int,choices=(0,1),default=0);return p


def main():
    args=parser().parse_args();config=InferenceConfig(provider=args.provider,model=args.model,endpoint=args.endpoint,timeout_s=args.timeout,retries=args.retries)
    print(json.dumps(run(args.out,config),indent=2))


if __name__=='__main__':main()
