"""New offline execution events -> existing agents -> validated residual mission versions."""
from __future__ import annotations
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import subprocess
import sys
import time

from mission_control.planning.inference.model_adapters import ModelResponse, urllib_get
from mission_control.execution import coordinator as multi_vehicle
from mission_control.domain import plans
from mission_control.supervisor.agent_exchange import CoordinationConfig
from mission_control.interfaces.cli.preparation_demo import SCENARIO, TEXT, fixture_records
from mission_control.supervisor.graph import Supervisor
from mission_control.supervisor.adaptation import MissionAdaptation, STRATEGIES
from mission_control.planning.inference.planning_inference import PlanningInference, InferenceConfig

ROOT=Path(__file__).resolve().parents[2]
REFERENCE=Path(__file__).with_name('cases.json')


class ControlReply:
    """Explicit synthetic fixture, used only for deterministic controls."""
    def __init__(self,invalid=False):self.invalid=invalid
    def complete(self,messages,**kwargs):
        if self.invalid:return ModelResponse('{"intent":',0,'control','synthetic','SYNTHETIC',finish_reason='length')
        value=json.loads(messages[1]['content'])
        answer=dict(intent={},assignment={}) if value['role']=='SupervisorAgent' else dict(action='KEEP',point_sequence=value['input']['points'])
        if value['input'].get('phase')=='REASSIGN_AFTER_VALIDATION_FAILURE':
            answer['assignment']={value['input']['available_vehicles'][0]:value['input']['aerial_points']}
        return ModelResponse(json.dumps(answer),0,'control','synthetic','SYNTHETIC',usage=dict(prompt_tokens=0,completion_tokens=0))


class ExperimentInference(PlanningInference):
    def __init__(self,config,ledger,**kwargs):super().__init__(config,**kwargs);self.ledger=ledger
    def _complete(self,messages,timeout):
        if self.adapter is None:
            old=json.loads(self.ledger.read_bytes())
            if old['attempts']>=24:raise RuntimeError('GLOBAL_ADAPTATION_EXPERIMENT_BUDGET')
            old['attempts']+=1;plans.write_json(self.ledger,old)
        return super()._complete(messages,timeout)


def complete_simulated_task(mission,observation):
    manifest=json.loads((mission/'manifest.json').read_bytes())
    entry=next(v for v in manifest['vehicles']if v['vehicle_id']==observation['vehicle_id'])
    items=json.loads((mission/entry['plan']['path']).read_bytes())['mission']['items']
    nav=[i['command']for i in items if i['command']in(16,20,21,22)]
    observation.update(task_state='COMPLETED',completion_result=dict(final_armed=False,
        events=[dict(type='STEP',label='LAND simulated'if i==len(nav)-1 else'navigation simulated')for i in range(len(nav))]))


def make_event(mission,case,clock):
    manifest=json.loads((mission/'manifest.json').read_bytes())
    observations=[dict(vehicle_id=v['vehicle_id'],task_id=v['task_id'],plan_sha256=v['plan']['sha256'],
        observed_at=clock.isoformat(),task_state='NOT_STARTED',available=True,link='CONNECTED',battery_percent=80.,
        on_ground=True,armed=False,at_declared_start=True)for v in manifest['vehicles']]
    by={o['vehicle_id']:o for o in observations}
    if case['event'].startswith('UNAVAILABLE'):
        by['drone_02']['available']=False
        complete_simulated_task(mission,by['drone_01'])
    if case['id']=='battery_prevents_reassignment':by['drone_01']['battery_percent']=20.
    if case['id']=='missing_battery_observation':by['drone_01']['battery_percent']=None
    if case['id']=='communication_lost':
        by['drone_02'].update(task_state='UNKNOWN',link='DISCONNECTED',on_ground=None,armed=None,at_declared_start=None)
    if case['id']=='rover_waits_for_unfinished_drone':by['drone_02'].update(task_state='RUNNING',on_ground=False,armed=True,at_declared_start=False)
    if case['id']=='invalid_ground_alternative':by['rover_01'].update(waypoint_error_m=3.,waypoint_tolerance_m=1.)
    return dict(event_id=case['id'],sequence=1,mission_id=manifest['mission_id'],manifest_sha256=manifest['manifest_sha256'],
        execution_id='EXE-new-adaptation-reference',source_kind='SYNTHETIC',origin_kind='SYNTHETIC',observations=observations)


def prove_old_approval_rejected(root,old,records):
    superseded=multi_vehicle.superseded(root/'offline-runs',old)
    result={}
    for entry in old['vehicles']:
        vid=entry['vehicle_id'];args=dict(mission_id=old['mission_id'],vehicle_id=vid,plan_sha256=entry['plan']['sha256'],
            execution_id='EXE-new-adaptation-reference',manifest=old)
        after=multi_vehicle.check_approval(records[vid],superseded=superseded,backend='SIMULATED_ADAPTER',**args)
        real=multi_vehicle.check_approval(records[vid],backend='REAL_SITL',**args)
        assert after and any('MANIFEST_SUPERSEDED'in x for x in after)
        assert real
        result[vid]=dict(after_supersession=after,real_backend=real)
    return result


def run(out,config=InferenceConfig(),*,already_reserved=0):
    if type(already_reserved) is not int or not 0 <= already_reserved <= 24:
        raise ValueError('combined budget offset must be 0..24')
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    reference=json.loads(REFERENCE.read_bytes());plans.write_json(out/'reference.json',reference)
    plans.write_json(out/'live-budget.json',dict(attempts=already_reserved,cap=24))
    source=dict(git_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        configuration=asdict(config),budget_initial_reserved=already_reserved,code_sha256={str(p.relative_to(ROOT)):plans.sha256_file(p)for p in [Path(__file__),REFERENCE,ROOT/'src/mission_control/supervisor/adaptation.py',ROOT/'src/mission_control/planning/inference/planning_inference.py']},
        observation_clock='Synthetic reference clock fixed per case and identical across strategies; not live telemetry',
        provider_mode='REAL_LOCAL_INFERENCE'if config.provider!='none'else'SYNTHETIC_MODEL_CONTROLS_ONLY',commands_sent=0,execution_authorized=False)
    if config.provider=='ollama':
        tags=urllib_get('http://127.0.0.1:11434/api/tags',timeout=3)
        source['model_inventory']=[dict(name=x['name'],digest=x['digest'])for x in tags['models']if x['name']==config.model]
        if not source['model_inventory']:raise ValueError('selected local model absent; no pull or server start attempted')
    plans.write_json(out/'source.json',source)
    scenario=json.loads(SCENARIO.read_bytes());scenario['scenario_id']='execution_adaptation_new_reference_v1'
    plans.write_json(out/'source-scenario.json',scenario)
    planner=Supervisor(out/'source-scenario.json',out_root=out/'source-missions',coordination_config=CoordinationConfig(enabled=True,budget_s=60))
    initial=planner.plan(TEXT);assert initial['status']=='PLANNED'
    mission=Path(initial['mission_dir']);manifest=json.loads((mission/'manifest.json').read_bytes())
    clock=datetime.now(timezone.utc)
    events={c['id']:make_event(mission,c,clock)for c in reference['cases']}
    for cid,event in events.items():plans.write_json(out/'events'/(cid+'.json'),event)
    schedule=[dict(case=c['id'],strategy=v)for c in reference['cases']for v in STRATEGIES]
    random.Random(20261128).shuffle(schedule);plans.write_json(out/'schedule.json',schedule)
    rows=[]
    for item in schedule:
        case=next(c for c in reference['cases']if c['id']==item['case']);strategy=item['strategy']
        trial=out/'trials'/(case['id']+'-'+strategy)
        cycle=MissionAdaptation.create(trial,mission,out/'source-scenario.json',execution_id='EXE-new-adaptation-reference',strategy=strategy)
        records=fixture_records(manifest,'EXE-new-adaptation-reference',datetime.now(timezone.utc))
        plans.write_json(trial/'test-fixture-approvals.json',records)
        for v in manifest['vehicles']:
            assert not multi_vehicle.check_approval(records[v['vehicle_id']],mission_id=manifest['mission_id'],vehicle_id=v['vehicle_id'],
                plan_sha256=v['plan']['sha256'],execution_id='EXE-new-adaptation-reference',manifest=manifest,backend='SIMULATED_ADAPTER')
        def factory():
            adapter=ControlReply(invalid=bool(case.get('fault')))if config.provider=='none'or case.get('fault')else None
            c=config if config.provider!='none' else InferenceConfig(provider='ollama')
            return ExperimentInference(c,out/'live-budget.json',adapter=adapter)
        class Interrupted(BaseException):pass
        def interrupt(at):
            if at==case.get('interrupt_after'):raise Interrupted()
        started=time.perf_counter();recovery=None
        try:
            result=cycle.process(out/'events'/(case['id']+'.json'),now=clock,inference_factory=factory,
                candidate_ground_order=case.get('candidate_ground_order'),interrupt=interrupt)
        except Interrupted:
            cycle.close()
            script='from mission_control.supervisor.adaptation import MissionAdaptation; import json,sys; c=MissionAdaptation(sys.argv[1]); print(json.dumps(c.recover()))'
            child=subprocess.run([sys.executable,'-c',script,str(trial)],capture_output=True,text=True,check=True,timeout=20)
            recovery=json.loads(child.stdout);result=recovery['results'][0]
            cycle=MissionAdaptation(trial)
        elapsed=time.perf_counter()-started
        checks=prove_old_approval_rejected(trial,manifest,records)if result['action']=='NEW_VERSION_PENDING_REVIEW'else None
        if checks:plans.write_json(trial/'revocation-checks.json',checks)
        expected=case.get('expected_by_strategy',{}).get(strategy,case.get('expected'))
        row=dict(**item,expected=expected,correct=result['action']==expected,result=result,observed_driver_s=elapsed,
            recovery=recovery,revocation_verified=bool(checks),
            provenance='SYNTHETIC_PROVIDER_FAULT_CONTROL'if case.get('fault')else'NEW_REAL_MODEL_RESPONSES'if result['metrics']['model_calls']else'PROVIDER_ERROR_NO_MODEL_RESPONSE'if result['metrics']['provider_errors']else'SYNTHETIC_MODEL_CONTROL'if result['metrics']['synthetic_calls']else'DETERMINISTIC_RESPONSE_TO_SYNTHETIC_OBSERVATIONS')
        rows.append(row);plans.write_json(out/'measurements.partial.json',rows);cycle.close()
        print(json.dumps(dict(case=case['id'],strategy=strategy,action=result['action'],correct=row['correct'])),flush=True)
    plans.write_json(out/'measurements.json',rows)
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--provider',choices=['none','ollama'],default='none');p.add_argument('--model',default='qwen3-4b-instruct-64k:latest');p.add_argument('--timeout',type=float,default=8);p.add_argument('--already-reserved',type=int,default=0)
    a=p.parse_args();run(a.out,InferenceConfig(provider=a.provider,model=a.model,retries=0,timeout_s=a.timeout,max_calls=8,budget_s=50 if a.timeout>8 else 40),already_reserved=a.already_reserved)


if __name__=='__main__':main()
