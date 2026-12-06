"""New execution-observation cycles, durable recovery and authority boundaries."""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import subprocess
import sys

import pytest
from mission_control.supervisor.adaptation import MissionAdaptation, Observation, classify
from mission_control.interfaces.cli.preparation_demo import SCENARIO, TEXT
from mission_control.supervisor.graph import Supervisor
from mission_control.supervisor.agent_exchange import CoordinationConfig
from mission_control.execution import coordinator as multi_vehicle
from mission_control.domain import plans


@pytest.fixture(scope='module')
def source(tmp_path_factory):
    root = tmp_path_factory.mktemp('adaptation-source')
    scenario = json.loads(SCENARIO.read_bytes())
    scenario['scenario_id'] = 'execution_adaptation_new_reference_v1'
    plans.write_json(root/'scenario.json', scenario)
    supervisor = Supervisor(root/'scenario.json', out_root=root/'missions', coordination_config=CoordinationConfig(enabled=True, budget_s=60))
    result = supervisor.plan(TEXT)
    assert result['status'] == 'PLANNED'
    return root, Path(result['mission_dir'])


def event_for(mission, change='unavailable', now=None):
    now = now or datetime.now(timezone.utc)
    manifest = json.loads((mission/'manifest.json').read_bytes())
    observations = [dict(vehicle_id=v['vehicle_id'], task_id=v['task_id'], plan_sha256=v['plan']['sha256'],
        observed_at=now.isoformat(), task_state='NOT_STARTED', available=True, link='CONNECTED', battery_percent=80.,
        on_ground=True, armed=False, at_declared_start=True) for v in manifest['vehicles']]
    if change == 'unavailable':
        next(o for o in observations if o['vehicle_id']=='drone_02')['available'] = False
    return dict(event_id='event-1', sequence=1, mission_id=manifest['mission_id'], manifest_sha256=manifest['manifest_sha256'],
        execution_id='EXE-adaptation-test', source_kind='SYNTHETIC', origin_kind='SYNTHETIC', observations=observations)


def session(tmp_path, source, strategy='HIERARCHICAL'):
    root, mission = source
    return MissionAdaptation.create(tmp_path/'session', mission, root/'scenario.json', execution_id='EXE-adaptation-test', strategy=strategy)


def process(cycle, tmp_path, event, **kwargs):
    file=tmp_path/'event.json'; plans.write_json(file,event)
    return cycle.process(file,**kwargs)


def test_unavailable_drone_reassigns_without_losing_objectives(source,tmp_path):
    cycle=session(tmp_path,source)
    result=process(cycle,tmp_path,event_for(source[1]))
    assert result['action']=='NEW_VERSION_PENDING_REVIEW'
    assert result['version']==2 and not result['execution_authorized']
    new=json.loads((cycle.root/cycle.state['mission']/'proposal.json').read_bytes())
    assert set(new['plan']['assignment'])=={'drone_01'}
    assert len(new['plan']['aerial_tasks'][0]['poi_sequence'])==4
    assert len(new['plan']['ground_task']['point_sequence'])==3
    old=json.loads((source[1]/'manifest.json').read_bytes())
    assert multi_vehicle.superseded(cycle.root/'offline-runs',old)
    assert result['metrics']['model_calls']==0


def test_rover_waits_does_not_invent_drone_completion(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1],'normal')
    next(o for o in event['observations'] if o['vehicle_id']=='drone_02')['task_state']='RUNNING'
    result=process(cycle,tmp_path,event)
    assert result['action']=='WAIT_FOR_DEPENDENCY'
    assert cycle.state['version']==1 and not cycle.state['completion']


@pytest.mark.parametrize('field,value,expected',[
    ('battery_percent',None,'STOP_PREPARATION'),
    ('battery_percent',20.,'REJECT_INFEASIBLE'),
    ('link','DISCONNECTED','INTERVENTION_REQUIRED'),
    ('task_state','RUNNING','INTERVENTION_REQUIRED'),
    ('at_declared_start',False,'INTERVENTION_REQUIRED'),
])
def test_missing_unsafe_or_infeasible_capabilities_fail_closed(source,tmp_path,field,value,expected):
    cycle=session(tmp_path,source);event=event_for(source[1])
    next(o for o in event['observations'] if o['vehicle_id']=='drone_01')[field]=value
    assert process(cycle,tmp_path,event)['action']==expected
    assert cycle.state['version']==1


@pytest.mark.parametrize('field,value', [('mission_id','wrong'),('execution_id','EXE-wrong'),('manifest_sha256','f'*64)])
def test_wrong_identity_rejected_before_state_change(source,tmp_path,field,value):
    cycle=session(tmp_path,source);event=event_for(source[1]);event[field]=value
    with pytest.raises(ValueError,match='binding'):
        process(cycle,tmp_path,event)
    assert cycle.state['last_sequence']==0


@pytest.mark.parametrize('seconds',[-31,1])
def test_stale_and_future_observations_rejected(source,tmp_path,seconds):
    cycle=session(tmp_path,source);now=datetime.now(timezone.utc);event=event_for(source[1],now=now)
    event['observations'][0]['observed_at']=(now+timedelta(seconds=seconds)).isoformat()
    with pytest.raises(ValueError,match='stale or future'):
        process(cycle,tmp_path,event,now=now)


def test_duplicate_event_idempotent_and_collision_rejected(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1])
    first=process(cycle,tmp_path,event);again=process(cycle,tmp_path,event)
    assert first==again and cycle.state['version']==2
    event['observations'][0]['battery_percent']=70.
    with pytest.raises(ValueError,match='collision'):
        process(cycle,tmp_path,event)


def test_invalid_rover_proposal_is_not_telemetry(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1],'normal')
    rover=next(o for o in event['observations'] if o['vehicle_id']=='rover_01')
    rover.update(waypoint_error_m=3.,waypoint_tolerance_m=1.)
    result=process(cycle,tmp_path,event,candidate_ground_order=['GP_N3','GP_N1','GP_N2'])
    assert result['action']=='REJECT_ALTERNATIVE' and cycle.state['version']==1
    assert any(x['agent']=='RoverAgent_rover_01' and x['decision']=='ALTERNATIVE_EVALUATED' for x in cycle.export())


def test_simple_completed_label_cannot_remove_task(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1],'normal')
    event['observations'][0]['task_state']='COMPLETED'
    result=process(cycle,tmp_path,event)
    assert result['action']=='INTERVENTION_REQUIRED'
    assert not cycle.state['completion']


@pytest.mark.parametrize('source_kind',['REAL','REPLAY'])
def test_real_claim_not_accredited_and_replay_never_live(source,tmp_path,source_kind):
    cycle=session(tmp_path,source);event=event_for(source[1],'normal');event['source_kind']=source_kind
    if source_kind=='REAL':
        event['origin_kind']='REAL_SITL'
        result=process(cycle,tmp_path,event)
        assert result['action']=='INTERVENTION_REQUIRED'
    else:
        result=process(cycle,tmp_path,event,replay_at=event['observations'][0]['observed_at'])
        assert result['source_kind']=='REPLAY' and result['origin_kind']=='SYNTHETIC'
    assert not result['execution_authorized']


@pytest.mark.parametrize('checkpoint',['PROCESSING','CANDIDATE_READY'])
def test_fresh_process_recovery(source,tmp_path,checkpoint):
    cycle=session(tmp_path,source);event=event_for(source[1])
    path=tmp_path/'event.json';plans.write_json(path,event);cycle.close()
    # Abrupt exit in our own offline worker: no context cleanup or SQLite.close.
    worker="""import os,sys
from mission_control.supervisor.adaptation import MissionAdaptation
c=MissionAdaptation(sys.argv[1])
def interrupt(at):
 if at==sys.argv[3]:os._exit(71)
c.process(sys.argv[2],interrupt=interrupt)
"""
    died=subprocess.run([sys.executable,'-c',worker,str(tmp_path/'session'),str(path),checkpoint],capture_output=True,text=True,timeout=20)
    assert died.returncode==71,died.stderr
    code='from mission_control.supervisor.adaptation import MissionAdaptation; import json,sys; c=MissionAdaptation(sys.argv[1]); print(json.dumps(c.recover()))'
    child=subprocess.run([sys.executable,'-c',code,str(tmp_path/'session')],capture_output=True,text=True,check=True,timeout=20)
    result=json.loads(child.stdout)['results'][0]
    assert result['action']==('NEW_VERSION_PENDING_REVIEW' if checkpoint=='CANDIDATE_READY' else 'INTERVENTION_REQUIRED')
    recovered=MissionAdaptation(tmp_path/'session');assert not recovered.recover()['results']
    assert recovered.state['version']==(2 if checkpoint=='CANDIDATE_READY' else 1)


def test_classification_does_not_guess_from_missing_fields():
    o=Observation(vehicle_id='drone_01',task_id='t',plan_sha256='0'*64,observed_at='2026-11-28T12:00:00+00:00',task_state='UNKNOWN',waypoint_error_m=20.)
    assert classify(o,reserve_percent=20)==[]


@pytest.mark.parametrize('retries',[0,1])
@pytest.mark.parametrize('failure',['malformed','timeout'])
def test_failed_prompt_hash_is_snapshot_for_each_attempt(retries,failure):
    from mission_control.planning.inference.model_adapters import ModelResponse
    from mission_control.planning.inference.planning_inference import PlanningInference,InferenceConfig,InferenceRejected
    from mission_control.tracing.trace import Tracer
    class BadProvider:
        def complete(self,*args,**kwargs):
            if failure=='timeout':raise TimeoutError('controlled')
            return ModelResponse('{bad',0,'controlled','synthetic','SYNTHETIC')
    inference=PlanningInference(InferenceConfig(provider='ollama',retries=retries),adapter=BadProvider())
    inference.start_session(Tracer(mission_id='new-fault-regression',data_kind='SYNTHETIC'))
    with pytest.raises(InferenceRejected):inference.propose('SupervisorAgent','INTAKE',dict(text='new input'))
    assert len(inference.records)==retries+1
    for i,r in enumerate(inference.records):
        assert plans.digest(r['prompt'])==r['prompt_sha256']
        assert len(r['prompt'])==2+i


def test_running_low_battery_requires_intervention_before_wait(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1],'normal')
    o=next(o for o in event['observations'] if o['vehicle_id']=='drone_02')
    o.update(task_state='RUNNING',battery_percent=10.)
    assert process(cycle,tmp_path,event)['action']=='INTERVENTION_REQUIRED'


def test_candidate_tamper_after_interruption_fails_recovery(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1])
    class Interrupted(BaseException):pass
    def interrupt(at):
        if at=='CANDIDATE_READY':raise Interrupted()
    with pytest.raises(Interrupted):process(cycle,tmp_path,event,interrupt=interrupt)
    raw=cycle.db.execute("SELECT value FROM attempts WHERE phase='CANDIDATE_READY'").fetchone()[0]
    candidate=cycle.root/json.loads(raw)['candidate_mission']/'proposal.json'
    candidate.chmod(0o644);candidate.write_bytes(candidate.read_bytes()+b' ')
    assert cycle.recover()['results'][0]['action']=='INTERVENTION_REQUIRED'
    assert cycle.state['version']==1



def complete_synthetic_drone(mission,event,vehicle_id='drone_01'):
    entry=next(v for v in json.loads((mission/'manifest.json').read_bytes())['vehicles'] if v['vehicle_id']==vehicle_id)
    nav=[i['command'] for i in json.loads((mission/entry['plan']['path']).read_bytes())['mission']['items'] if i['command'] in (16,20,21,22)]
    o=next(o for o in event['observations'] if o['vehicle_id']==vehicle_id)
    o.update(task_state='COMPLETED',completion_result=dict(final_armed=False,events=[dict(type='STEP',label=('LAND simulated' if i==len(nav)-1 else 'navigation simulated'))for i in range(len(nav))]))


def test_adaptation_after_confirmed_execution_omits_only_finished_objectives(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1]);complete_synthetic_drone(source[1],event)
    result=process(cycle,tmp_path,event)
    assert result['action']=='NEW_VERSION_PENDING_REVIEW'
    p=json.loads((cycle.root/cycle.state['mission']/'proposal.json').read_bytes())
    assert p['plan']['aerial_tasks'][0]['poi_sequence']==['POI_A3','POI_A4']
    assert p['plan']['ground_task']['point_sequence']==['GP_N1','GP_N2','GP_N3']
    lineage=json.loads((cycle.root/'versions/v0002/lineage.json').read_bytes())
    assert lineage['completed_tasks']['AIR_drone_01']['assessment']['status']=='CONFIRMED_SIMULATED'
    assert not cycle.state['completion']  # same task ID in new mission is a different task version


def test_invalid_llm_reply_blocks_preparation(source,tmp_path):
    from mission_control.planning.inference.planning_inference import PlanningInference,InferenceConfig
    from mission_control.planning.inference.model_adapters import ModelResponse
    class Truncated:
        def complete(self,*args,**kwargs):return ModelResponse('{"intent":',0,'controlled','synthetic','SYNTHETIC',finish_reason='length')
    cycle=session(tmp_path,source,'LLM_REPAIR')
    result=process(cycle,tmp_path,event_for(source[1]),inference_factory=lambda:PlanningInference(InferenceConfig(provider='ollama'),adapter=Truncated()))
    assert result['action']=='STOP_PREPARATION' and cycle.state['version']==1
    assert result['metrics']['synthetic_calls']==1 and result['metrics']['model_calls']==0


def test_journal_change_detected_on_restart(source,tmp_path):
    cycle=session(tmp_path,source);process(cycle,tmp_path,event_for(source[1],'normal'))
    cycle.db.execute("UPDATE journal SET value=replace(value,'CONTINUE_MONITORING','ALTERED')");cycle.db.commit();cycle.close()
    with pytest.raises(ValueError,match='journal integrity'):MissionAdaptation(tmp_path/'session')


def test_control_reassignment_is_valid_then_domain_rejected_for_low_battery(source,tmp_path):
    from experiments.mission_adaptation.demo import ControlReply
    from mission_control.planning.inference.planning_inference import PlanningInference,InferenceConfig
    cycle=session(tmp_path,source,'LLM_REPAIR');event=event_for(source[1]);complete_synthetic_drone(source[1],event)
    next(o for o in event['observations'] if o['vehicle_id']=='drone_01')['battery_percent']=20.
    result=process(cycle,tmp_path,event,inference_factory=lambda:PlanningInference(InferenceConfig(provider='ollama'),adapter=ControlReply()))
    assert result['action']=='REJECT_INFEASIBLE'
    assert result['metrics']['synthetic_calls']==4 and result['metrics']['model_calls']==0


def test_duplicate_input_json_key_rejected_without_recording(source,tmp_path):
    cycle=session(tmp_path,source);event=event_for(source[1]);raw=json.dumps(event)
    path=tmp_path/'duplicated.json';path.write_text('{"event_id":"different",'+raw[1:])
    with pytest.raises(ValueError,match='duplicate observation JSON key'):cycle.process(path)
    assert cycle.state['last_sequence']==0


def test_wait_then_observed_completion_releases_only_dependency_state(source,tmp_path):
    cycle=session(tmp_path,source);first=event_for(source[1],'normal')
    next(o for o in first['observations'] if o['vehicle_id']=='drone_02')['task_state']='RUNNING'
    assert process(cycle,tmp_path,first)['action']=='WAIT_FOR_DEPENDENCY'
    second=event_for(source[1],'normal');second.update(event_id='event-2',sequence=2)
    complete_synthetic_drone(source[1],second,vehicle_id='drone_02')
    result=process(cycle,tmp_path,second)
    assert result['action']=='CONTINUE_MONITORING' and not result['execution_authorized']
    assert cycle.state['version']==1
    assert cycle.state['completion']['AIR_drone_02']['assessment']['status']=='CONFIRMED_SIMULATED'
    assert any(x['agent']=='RoverAgent_rover_01' and x['decision']=='DEPENDENCIES_OBSERVED'for x in cycle.export())


def test_changed_scenario_cannot_relax_next_version(source,tmp_path):
    cycle=session(tmp_path,source)
    path=cycle.root/cycle.state['scenario'];data=json.loads(path.read_bytes())
    data['rover_limits']['max_leg_length_m']=100.;plans.write_json(path,data)
    with pytest.raises(ValueError,match='scenario changed'):process(cycle,tmp_path,event_for(source[1]))
    assert cycle.state['last_sequence']==0
