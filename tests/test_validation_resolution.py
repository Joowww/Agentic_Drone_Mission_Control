"""Regressions: exact closed geometry, explicit mission policy and observed safe completion."""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from experiments.agent_sandbox.pilot.validator import analyze,segment_intersects_box
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.consolidation.reference_eval import REFERENCE,load_reference
from mission_control.execution.completion import assess_copter_execution,assess_observations
from mission_control.execution import results


def specimen(name):
    case=next(c for c in load_reference()['cases']if c['id']==name)
    return (REFERENCE/case['input']).read_bytes(),copy.deepcopy(case['constraints'])


def test_missing_land_is_structural_valid_but_rejected_by_declared_mission_contract():
    raw,c=specimen('copter_missing_land')
    file=analyze(request_for(raw,constraints=c))
    assert file['status']=='VALIDATED'
    assert file['assessments']==dict(structure='PASS',constraints='PASS',mission_contract='NOT_REQUESTED',
                                    authorization='NOT_GRANTED',execution='NOT_OBSERVED',safe_completion='NOT_CONFIRMED')
    c['completion_policy']=dict(terminal_commands=[21],require_disarm=True)
    mission=analyze(request_for(raw,constraints=c))
    assert mission['status']=='REJECTED' and mission['errors']==['MISSING_LAND']
    assert mission['assessments']['structure']==mission['assessments']['constraints']=='PASS'
    assert mission['assessments']['mission_contract']=='FAIL'


def test_land_in_file_cannot_confirm_disarm_or_execution():
    raw,c=specimen('valid_copter_land');c['completion_policy']=dict(terminal_commands=[21],require_disarm=True)
    r=analyze(request_for(raw,constraints=c))
    assert r['status']=='VALIDATED' and r['assessments']['mission_contract']=='PASS'
    assert r['assessments']['safe_completion']=='NOT_CONFIRMED' and not r['authorized_for_execution']


def test_reviewed_diagonal_is_clear_without_changing_input_or_exclusion():
    raw,c=specimen('diagonal_clear_of_forbidden_box')
    before=hashlib.sha256(raw).hexdigest();r=analyze(request_for(raw,constraints=c))
    assert r['status']=='VALIDATED' and before==r['plan_hash']
    c['forbidden_boxes']=[[.0004,.0004,.0006,.0006]]
    blocked=analyze(request_for(raw,constraints=c))
    assert blocked['status']=='REJECTED'and blocked['errors']==['FORBIDDEN_SEGMENT_INTERSECTION']


@pytest.mark.parametrize('a,b,box,expected',[
 ([0,0],[1,1],[.75,.1,.9,.2],False),
 ([0,0],[1,1],[.4,.4,.6,.6],True),
 ([0,0],[1,1],[1,1,2,2],True),
 ([0,0],[1,0],[.2,0,.8,1],True),
 ([0,0],[1,0],[.2,.000000000000001,.8,1],False),
 ([.5,.5],[.5,.5],[0,0,1,1],True),
 ([2,2],[2,2],[0,0,1,1],False),
 ([-1,-1],[1,1],[-.1,-.1,.1,.1],True),
 ([0,0],[1,1],[.5,.5,.5,.5],True),
])
def test_closed_intersection_controls_and_reversal(a,b,box,expected):
    assert segment_intersects_box(a,b,box)is expected
    assert segment_intersects_box(b,a,box)is expected


def report_fixture():
    contract=dict(mission_id='m',vehicle_id='v',execution_id='run',plan_sha256='a'*64,terminal_modes=['LAND'],waypoint_count=1)
    report=dict(schema='tfg.copter-completion-evidence/1',data_kind='REAL_SITL',**{k:contract[k]for k in ('mission_id','vehicle_id','execution_id','plan_sha256')},
        events=[dict(kind='WAYPOINTS_REACHED',all_reached=True,count=1,t_s=1),dict(kind='MODE',mode='LAND',t_s=2),
                dict(kind='LANDED',on_ground=True,t_s=2.5),dict(kind='ARMED',armed=False,t_s=3)],final_state=dict(armed=False,mode='LAND',on_ground=True,t_s=3))
    return contract,report


def test_observation_contract_land_and_rtl_positive_fixtures_not_flight_validation():
    c,r=report_fixture();assert assess_observations(c,r)['status']=='CONFIRMED_OBSERVATIONS'
    c['terminal_modes']=['RTL'];r['events'][1]['mode']=r['final_state']['mode']='RTL'
    assert assess_observations(c,r)['status']=='CONFIRMED_OBSERVATIONS'


@pytest.mark.parametrize('mutation', ['no_land','no_disarm','last_waypoint_only','still_armed','wrong_plan','wrong_vehicle',
    'replayed_execution','reorder','stale_final','rearm','simulation_label','string_disarm','missing_route','no_landing','airborne_disarm'])
def test_completion_negative_controls(mutation):
    c,r=report_fixture()
    if mutation=='no_land':r['events'].pop(1)
    if mutation=='no_disarm':r['events'].pop()
    if mutation=='last_waypoint_only':r['events']=r['events'][:1]
    if mutation=='still_armed':r['final_state']['armed']=True
    if mutation=='wrong_plan':r['plan_sha256']='b'*64
    if mutation=='wrong_vehicle':r['vehicle_id']='other'
    if mutation=='replayed_execution':r['execution_id']='old'
    if mutation=='reorder':r['events']=r['events'][::-1]
    if mutation=='stale_final':r['final_state']['t_s']=1
    if mutation=='rearm':r['events'].append(dict(kind='ARMED',armed=True,t_s=4));r['final_state']['t_s']=4
    if mutation=='simulation_label':r['data_kind']='SIMULATED_ADAPTER'
    if mutation=='string_disarm':r['events'][-1]['armed']='false'
    if mutation=='missing_route':r['events'].pop(0)
    if mutation=='no_landing':r['events'].pop(2)
    if mutation=='airborne_disarm':r['final_state']['on_ground']=False
    verdict=assess_observations(c,r)
    assert verdict['status']=='NOT_CONFIRMED' and verdict['execution_authorized']is False


def test_file_result_cannot_be_used_as_completion_report():
    raw,c=specimen('valid_copter_land');r=analyze(request_for(raw,constraints=c))
    contract,_=report_fixture()
    assert assess_observations(contract,r)['status']=='NOT_CONFIRMED'


def test_verified_report_is_bound_to_bytes_and_execution(tmp_path):
    raw,_=specimen('valid_copter_land');plan=json.loads(raw)
    c,r=report_fixture();r['plan_sha256']=hashlib.sha256(raw).hexdigest()
    report=tmp_path/'observed.json';report.write_text(json.dumps(r))
    result=dict(completion_report=dict(path=report.name,sha256=hashlib.sha256(report.read_bytes()).hexdigest()))
    kwargs=dict(mission_id='m',vehicle_id='v',execution_id='run',data_kind='REAL_SITL',evidence_root=tmp_path)
    assert assess_copter_execution(raw,result,**kwargs)['status']=='CONFIRMED_OBSERVATIONS'
    report.write_text('{}')
    assert assess_copter_execution(raw,result,**kwargs)['status']=='NOT_CONFIRMED'


def test_global_completion_requires_end_evidence_even_when_execution_claims_complete():
    v=dict(mandatory=True,vehicle_class='ArduCopter',approval=dict(status='APPROVED'),
           execution=dict(state='COMPLETED',confirmed=True,data_kind='REAL_SITL'),
           criteria=[dict(id='all_waypoints_reached',result='pass')])
    assert results.global_status([v],planning_status='PLANNED')!='COMPLETED'
    v['criteria'].append(dict(id='mission_end_reached',result='pass'))
    assert results.global_status([v],planning_status='PLANNED')=='COMPLETED'
    v['criteria'].append(dict(id='mission_end_reached',result='not_evaluated'))
    assert results.global_status([v],planning_status='PLANNED')!='COMPLETED'
    assert results.global_status([],planning_status='PLANNED')!='COMPLETED'


def test_last_waypoint_adapter_claim_does_not_release_rover(tmp_path):
    from mission_control.execution import coordinator as mv
    from experiments.agent_sandbox.consolidation.lineage import REPO,OLD
    mission=REPO/OLD/'mcp/mission';manifest=json.loads((mission/'manifest.json').read_bytes())
    ex=mv.new_execution_id()
    approvals={v['vehicle_id']:mv.approve(manifest['mission_id'],v['vehicle_id'],v['plan']['sha256'],ex,'regression')for v in manifest['vehicles']}
    class OnlyWaypoints(mv.DeterministicSimAdapter):
        def execute(self,*args):
            r=super().execute(*args)
            r['events']=[e for e in r['events']if not e.get('label','').startswith(('LAND ','RTL '))]
            return r
    run=mv.run_mission(mission,OnlyWaypoints(),approvals,execution_id=ex,out_root=tmp_path/'runs')
    assert run['global']=='INCOMPLETE'
    assert run['vehicles']['drone_01']['status']=='INCOMPLETE'
    assert run['vehicles']['rover_01']['status']=='BLOCKED_DEPENDENCY'


def test_claimed_preflight_success_without_landing_is_reported_as_unconfirmed(tmp_path):
    from mission_control.execution import requests as executors
    source=dict(mission_sha256='m'*64,vehicle_selection=dict(vehicle_id='v'),status='PASSED',
        executor_result=dict(status='COMPLETED'),analysis=dict(checks=dict(all_waypoints_reached=True,
        return_home_reached=True,landed_and_disarmed=False,no_failure_or_recovery=True)))
    path=tmp_path/'report.json';path.write_text(json.dumps(source));before=path.read_bytes()
    obs=executors.observe_preflight_report(path,vehicle_id='v',task_id='t',approved_mission_sha256='m'*64,plan_sha256='a'*64)
    assert obs['execution_status']=='FAILED' and path.read_bytes()==before
    assert next(c for c in obs['criteria']if c['id']=='mission_end_reached')['result']=='fail'


def test_completion_policy_is_strict_and_land_must_be_terminal():
    raw,c=specimen('valid_copter_land');p=json.loads(raw)
    c['completion_policy']=dict(terminal_commands=[21],require_disarm=True)
    p['mission']['items'].append(dict(type='SimpleItem',command=16,frame=3,autoContinue=True,doJumpId=4,
                                    params=[0,0,0,None,.00002,.00002,5]))
    r=analyze(request_for(json.dumps(p).encode(),constraints=c))
    assert r['errors']==['MISSING_LAND']
    c['completion_policy']['require_disarm']='false'
    assert analyze(request_for(raw,constraints=c))['errors']==['CONSTRAINT_SCHEMA']


def test_antimeridian_with_exclusion_is_not_silently_linearized():
    raw,c=specimen('valid_rover');p=json.loads(raw)
    p['mission']['plannedHomePosition']=[0,179.999,0]
    p['mission']['items'][0]['params'][4:6]=[0,-179.999]
    c['bbox']=[-1,-180,1,180];c['forbidden_boxes']=[[.1,.1,.2,.2]]
    assert analyze(request_for(json.dumps(p).encode(),constraints=c))['errors']==['GEOMETRY_AMBIGUOUS_ANTIMERIDIAN']


def test_no_land_plan_is_not_completed_even_if_adapter_claims_disarmed():
    raw,_=specimen('copter_missing_land')
    r=assess_copter_execution(raw,dict(status='COMPLETED',final_armed=False,events=[]),mission_id='m',
        vehicle_id='v',execution_id='run',data_kind='SIMULATED_ADAPTER')
    assert r['status']=='NOT_CONFIRMED' and r['errors']==['PLAN_TERMINAL_NOT_SPECIFIED']


def test_frozen_labels_remain_unchanged_when_policy_is_transmitted(tmp_path):
    from experiments.agent_sandbox.consolidation import reference_eval
    before=(REFERENCE/'manifest.json').read_bytes()
    r=reference_eval.evaluate(tmp_path/'reference',repetitions=1,mission_policy=True)
    assert (REFERENCE/'manifest.json').read_bytes()==before
    assert r['summary']['fp']==r['summary']['fn']==0 and r['summary']['cause_matches']==24
    case=next(x for x in r['rows']if x['case']=='copter_missing_land')
    assert case['structural_status']=='PASS'and case['mission_contract_status']=='FAIL'


def test_resolution_demo_keeps_scopes_and_frozen_labels_separate(tmp_path):
    from experiments.agent_sandbox.consolidation.resolution import run
    r=run(tmp_path/'resolution',repetitions=1,figures=False)
    assert r['labels_changed']is False and not r['integrity_errors']
    assert r['corrected_file_scope']['fp']==1 and r['corrected_file_scope']['fn']==0
    assert r['declared_mission_contract']['fp']==r['declared_mission_contract']['fn']==0
    review=json.loads((tmp_path/'resolution/case-review.json').read_bytes())
    assert len(review['cases'])==24 and review['external_review_performed']is False


def test_vehicle_result_distinguishes_execution_attempt_from_confirmed_completion():
    vehicle=dict(vehicle_id='v',vehicle_class='ArduCopter',task_id='t',mandatory=True,plan={})
    observation=dict(execution_status='COMPLETED',data_kind='REAL_SITL',executor='fixture',criteria=[],physical_effect=False)
    v=results.vehicle_result(vehicle,validation='PASS',approval=None,gate=None,obs=observation,errors=[],safeflight=None)
    assert v['execution']['observed_state']=='COMPLETED'
    assert v['execution']['state']=='COMPLETION_UNCONFIRMED'
    assert v['execution']['confirmed']is True and v['execution']['completion_confirmed']is False
