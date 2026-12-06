"""Structured proposals use the existing roles and deterministic validators, without operational authority."""
import copy
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import socket

import pytest

from mission_control.planning.inference.model_adapters import ModelResponse
from mission_control.supervisor.agent_exchange import CoordinationConfig, verify_messages
from mission_control.supervisor.graph import Supervisor
from mission_control.planning.inference.planning_inference import PlanningInference, InferenceConfig, InferenceRejected
from mission_control.interfaces.cli.preparation_demo import SCENARIO, TEXT
from mission_control.authorization import approval
from mission_control.domain import plans
from mission_control.tracing.trace import Tracer


class FixtureModel:
    """Explicit synthetic test double, never a real-model measurement."""
    def __init__(self, fault=None): self.fault=fault; self.calls=[]
    def complete(self, messages, **kwargs):
        task=json.loads(messages[1]['content']); self.calls.append(task)
        role=task['role']; payload=task['input']; phase=payload.get('phase')
        if self.fault=='unavailable': raise TimeoutError('injected provider outage')
        if self.fault=='invalid': value={'execution_authorized':True,'command':'ARM'}
        elif self.fault=='malformed': return ModelResponse('{bad',0,'fixture','test','SYNTHETIC')
        elif role=='SupervisorAgent':
            intent=dict(drones_requested=2,rovers_requested=1,aerial_sectors=2,ground_point_count=3,return_to_start=False)
            if self.fault=='contradiction': intent['drones_requested']=5
            assignment = {payload['available_vehicles'][0]:payload['aerial_points']} if phase=='REASSIGN_AFTER_VALIDATION_FAILURE' else {}
            if self.fault=='unknown-vehicle': assignment={'drone_99':payload['aerial_points']}
            value=dict(intent=intent,assignment=assignment)
        elif phase=='GROUND_REPLAN_AFTER_VALIDATION_FAILURE':
            sequence=['GP_N1','GP_N2','GP_N3']
            if self.fault=='point-invention':sequence=['MISSING_POINT']
            if self.fault=='still-invalid':sequence=payload['points']
            value=dict(action='REORDER',point_sequence=sequence)
        elif self.fault=='reverse-air' and role.startswith('DroneAgent'):
            value=dict(action='REORDER',point_sequence=list(reversed(payload['points'])))
        else:value=dict(action='KEEP',point_sequence=payload['points'])
        return ModelResponse(json.dumps(value),0,'fixture','test','SYNTHETIC',usage={'prompt_tokens':3,'completion_tokens':2})


def run(tmp_path, *, fault=None, reorder=False, replan=True, unavailable=False, limits=None):
    tmp_path.mkdir(parents=True,exist_ok=True)
    sc=json.loads(SCENARIO.read_bytes())
    if reorder:sc['parcel']['ground_visit_points']=['GP_N3','GP_N1','GP_N2']
    if unavailable:sc['availability_overrides']={'drone_02':dict(available=False,reason='explicit synthetic unavailability')}
    if limits:sc['rover_limits'].update(limits)
    path=tmp_path/'scenario.json';path.write_text(json.dumps(sc))
    adapter=FixtureModel(fault);inference=PlanningInference(InferenceConfig(provider='ollama',generative_replanning=replan),adapter=adapter)
    supervisor=Supervisor(path,out_root=tmp_path/'missions',coordination_config=CoordinationConfig(enabled=True,replan=replan,budget_s=60,max_replans=1),inference=inference)
    result=supervisor.plan(TEXT)
    return supervisor,result,inference,adapter


def test_optional_disabled_provider_has_no_network_and_no_inference_records(tmp_path,monkeypatch):
    def forbidden(*a,**kw):pytest.fail('network used in deterministic mode')
    monkeypatch.setattr(socket.socket,'connect',forbidden)
    inference=PlanningInference()
    supervisor=Supervisor(SCENARIO,out_root=tmp_path,coordination_config=CoordinationConfig(enabled=True),inference=inference)
    result=supervisor.plan(TEXT)
    assert result['status']=='PLANNED' and not inference.records


def test_actual_existing_roles_consume_correlated_structured_test_proposals(tmp_path):
    s,r,e,a=run(tmp_path)
    assert r['status']=='PLANNED',r
    assert {x['role']for x in e.records}=={'SupervisorAgent','DroneAgent_drone_01','DroneAgent_drone_02','RoverAgent_rover_01'}
    assert all(x['data_kind']=='SYNTHETIC' and x['status']=='VALID_SCHEMA'for x in e.records)
    assert all(x['execution_authorized']is False and x['commands_sent']==0 for x in e.records)
    assert not(Path(r['mission_dir'])/'approvals').exists()
    messages=s.agent_exchange.messages
    assert any(m['type']=='MODEL_PROPOSAL' and m['decision_kind']=='SYNTHETIC_MODEL_FIXTURE'for m in messages)
    assert verify_messages(messages,mission_id=r['mission_id'])
    assert json.loads((Path(r['mission_dir'])/'inference/summary.json').read_bytes())['actual_model_calls']==0


def test_rover_applies_generated_point_order_only_after_revalidation(tmp_path):
    s,r,e,a=run(tmp_path,reorder=True)
    assert r['status']=='PLANNED',r
    proposal=json.loads((Path(r['mission_dir'])/'proposal.json').read_bytes())
    assert proposal['plan']['ground_task']['point_sequence']==['GP_N1','GP_N2','GP_N3']
    replan=next(m for m in s.agent_exchange.messages if m['type']=='REPLAN_PROPOSAL')
    assert replan['payload']['proposal_source']=='SYNTHETIC_MODEL_FIXTURE_REVALIDATED'
    assert not replan['payload']['limits_changed']
    assert any(m['type']=='REVISION_REQUEST'and m['revision']==1 for m in s.agent_exchange.messages)
    assert any(x['input'].get('phase')=='GROUND_REPLAN_AFTER_VALIDATION_FAILURE'for x in a.calls)


def test_no_replanning_does_not_recover_failed_route(tmp_path):
    _,r,e,a=run(tmp_path,reorder=True,replan=False)
    assert r['status']=='INFEASIBLE'
    assert not any(x['input'].get('phase')=='GROUND_REPLAN_AFTER_VALIDATION_FAILURE'for x in a.calls)


def test_generated_reassignment_preserves_points_and_rechecks_available_vehicle(tmp_path):
    s,r,e,a=run(tmp_path,unavailable=True)
    assert r['status']=='PLANNED',r
    man=json.loads((Path(r['mission_dir'])/'manifest.json').read_bytes())
    assert {v['vehicle_id']for v in man['vehicles']}=={'drone_01','rover_01'}
    assert any(x['input'].get('phase')=='REASSIGN_AFTER_VALIDATION_FAILURE'for x in a.calls)
    assert any(x['decision']=='MODEL_REASSIGNMENT_REQUIRES_VALIDATION'for x in json.loads((Path(r['mission_dir'])/'decisions.json').read_bytes()))


@pytest.mark.parametrize('fault',['invalid','malformed','unavailable','contradiction','unknown-vehicle'])
def test_bad_model_or_provider_cannot_get_a_validated_mission(tmp_path,fault):
    s,r,e,a=run(tmp_path,fault=fault)
    assert r['status']!='PLANNED',r
    assert not(Path(r['mission_dir'])/'manifest.json').exists()
    assert not(Path(r['mission_dir'])/'approvals').exists()
    assert all(m['execution_authorized']is False for m in s.agent_exchange.messages)


@pytest.mark.parametrize('fault',['point-invention','still-invalid'])
def test_replanning_never_repairs_by_changing_objectives_or_ignoring_limits(tmp_path,fault):
    s,r,e,a=run(tmp_path,fault=fault,reorder=True)
    assert r['status']!='PLANNED'
    assert len(e.records)<=e.config.max_calls


def test_new_restriction_has_to_pass_same_deterministic_validators(tmp_path):
    s,r,e,a=run(tmp_path,reorder=True,limits={'max_leg_length_m':4})
    assert r['status']!='PLANNED'
    assert any('STATED_GROUND_LIMIT_ABOVE_DECLARED'in reason for reason in r['reasons'])


def test_model_alternative_cannot_exceed_the_new_route_limit(tmp_path):
    s,r,e,a=run(tmp_path,reorder=True,limits={'max_route_length_m':10})
    assert r['status']=='INFEASIBLE'
    assert any(m['payload'].get('decision')=='REJECT_INFEASIBLE_ALTERNATIVE'for m in s.agent_exchange.messages)


def test_actual_validator_tool_exception_remains_a_tool_failure(tmp_path,monkeypatch):
    from mission_control.supervisor.agents import DroneAgent
    def unavailable(*args,**kwargs):raise OSError('explicit offline validator tool failure')
    monkeypatch.setattr(DroneAgent,'propose',unavailable)
    s,r,e,a=run(tmp_path)
    assert r['status']=='BLOCKED'
    assert any(m['type']=='ERROR_REPORT'for m in s.agent_exchange.messages)
    assert all(x['status']=='VALID_SCHEMA'for x in e.records)


def test_drone_generated_permutation_changes_bytes_and_is_validated(tmp_path):
    _,baseline,_,_=run(tmp_path/'base')
    _,changed,_,_=run(tmp_path/'changed',fault='reverse-air')
    assert changed['status']=='PLANNED',changed
    before=json.loads((Path(baseline['mission_dir'])/'manifest.json').read_bytes())
    after=json.loads((Path(changed['mission_dir'])/'manifest.json').read_bytes())
    assert approval.entry(before,'drone_01')['plan']['sha256']!=approval.entry(after,'drone_01')['plan']['sha256']
    record=approval.record(before,'drone_01',operator_id='synthetic-test',session_id='offline',
        session_expires_at=datetime.now(timezone.utc)+timedelta(minutes=5),at=datetime.now(timezone.utc),
        valid_for_s=120,statement='OFFLINE TEST ONLY')
    v=approval.entry(after,'drone_01')
    errors=approval.check(record,after,'drone_01',now=datetime.now(timezone.utc),mode='OFFLINE_TEST',session_id='offline',
        plan_sha256_on_disk=v['plan']['sha256'],mission_json_sha256_on_disk=v['mission_json']['sha256'])
    assert 'PLAN_SHA256_MISMATCH'in errors


def test_retry_budget_records_invalid_attempts_instead_of_disguising_them():
    adapter=FixtureModel('malformed');engine=PlanningInference(InferenceConfig(provider='ollama',retries=1),adapter=adapter)
    engine.start_session(Tracer(mission_id='SYNTHETIC-TEST'))
    with pytest.raises(InferenceRejected):engine.propose('SupervisorAgent','INTAKE',{'text':'test','aerial_points':[]})
    assert len(engine.records)==2 and all(r['status']=='INVALID_RESPONSE'for r in engine.records)


def test_model_call_budget_fails_closed(tmp_path):
    adapter=FixtureModel();e=PlanningInference(InferenceConfig(provider='ollama',max_calls=1),adapter=adapter)
    s=Supervisor(SCENARIO,out_root=tmp_path,coordination_config=CoordinationConfig(enabled=True),inference=e)
    r=s.plan(TEXT)
    assert r['status']=='BLOCKED'and len(e.records)==1


@pytest.mark.parametrize('value',[dict(timeout_s=float('inf')),dict(retries=4),dict(max_calls=100),dict(max_tokens=10000),dict(provider='missing')])
def test_config_rejects_unbounded_or_unknown_settings(value):
    with pytest.raises(ValueError):InferenceConfig(**value)
