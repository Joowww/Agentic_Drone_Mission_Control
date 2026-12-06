"""Real planning delegation and independent gates; no model inference or vehicle execution."""
import copy
from datetime import timedelta
import json
from pathlib import Path
import pytest
from mission_control.authorization import approval
from mission_control.supervisor.agent_exchange import AgentExchange, CoordinationConfig, SpecialistMemory, digest
from mission_control.supervisor.agents import DroneAgent, RoverAgent
from mission_control.supervisor.graph import Supervisor, _now
from multiagent.supervisor.pipeline_demo import TEXT, SCENARIO
from mission_control.tracing.trace import Tracer
from tests.test_supervisor_integration import scenario, SCENARIO as PARCEL


def run(tmp_path,text=TEXT,scen=SCENARIO,**config):
    s=Supervisor(scen,out_root=tmp_path,coordination_config=CoordinationConfig(enabled=True,**config))
    result=s.plan(text)
    return s,result,Path(result['mission_dir'])


def read(p):return json.loads(p.read_bytes())


def test_delegation_proposals_validation_and_decisions_are_recorded_with_three_roles(tmp_path):
    s,r,d=run(tmp_path)
    assert r['status']=='PLANNED',r
    messages=s.agent_exchange.messages
    for vid in ('drone_01','drone_02','rover_01'):
        assert any(m['type']=='TASK_DELEGATED'and m['vehicle_id']==vid for m in messages)
        p=next(m for m in messages if m['type']=='PLAN_PROPOSAL'and m['vehicle_id']==vid)
        assert p['sender']==s._specialists[vid].name and p['in_reply_to']
        assert any(m['type']=='VALIDATION_RESPONSE'and m['vehicle_id']==vid and m['plan_sha256']for m in messages)
        assert any(m['type']=='SUPERVISOR_DECISION'and m['vehicle_id']==vid and m['sender']=='SupervisorAgent'for m in messages)
    assert all(m['execution_authorized']is False and m['commands_sent']==0 and m['execution_id']is None for m in messages)
    assert not(d/'approvals').exists()
    assert read(d/'results/global_result.json')['status']=='PLANNED_PENDING_APPROVAL'
    assert read(d/'agents/summary.json')['journal_complete']
    trace=[json.loads(l)for l in(d/'trace/trace.jsonl').read_text().splitlines()]
    assert any(t['agent']=='RoverAgent_rover_01'and t['kind']=='tool'for t in trace)
    assert not any(t['kind']=='llm'for t in trace)


def test_two_drones_have_distinct_memory_profiles_and_plan_bindings(tmp_path):
    s,r,d=run(tmp_path)
    a,b=s._specialists['drone_01'],s._specialists['drone_02']
    assert a is not b and a.tasks is not b.tasks
    sent=[m for m in s.agent_exchange.messages if m['type']=='TASK_DELEGATED'and m['vehicle_id'].startswith('drone')]
    battery={m['vehicle_id']:m['payload']['battery_percent']for m in sent}
    assert battery=={'drone_01':100,'drone_02':60}
    assert {t['plan_sha256']for t in a.tasks.values()if t['plan_sha256']}!={t['plan_sha256']for t in b.tasks.values()if t['plan_sha256']}


def test_rover_reports_unmet_dependency_even_when_route_is_valid(tmp_path):
    s,r,_=run(tmp_path)
    state=s._specialists['rover_01'].tasks['GROUND_rover_01']
    assert state['state']=='VALIDATED_PENDING_AUTHORIZATION'
    assert state['dependency']['status']=='WAITING_FOR_EXECUTION_DEPENDENCIES'
    assert state['dependency']['missing']==['drone_01','drone_02']
    assert not state['dependency']['execution_authorized']


def test_one_drone_completes_other_fails_does_not_release_rover():
    agent=RoverAgent('rover_01')
    result=agent.check_dependencies(['drone_01','drone_02'],{
        'drone_01':dict(status='COMPLETED',completion_confirmed=True),
        'drone_02':dict(status='FAILED',completion_confirmed=False)})
    assert result['missing']==['drone_02'] and result['execution_authorized']is False
    assert agent.check_dependencies(['drone_01'],{'drone_01':dict(status='COMPLETED')})['missing']==['drone_01']


def test_rover_proposes_reordering_and_supervisor_revalidates_it(tmp_path):
    scen=scenario(tmp_path,rover={'max_leg_length_m':45},parcel={'ground_visit_points':['POI_1','POI_5','POI_3']})
    s,r,d=run(tmp_path/'runs','El rover debe visitar tres puntos terrestres.',scen)
    assert r['status']=='PLANNED',r
    messages=s.agent_exchange.messages
    suggestion=next(m for m in messages if m['type']=='REPLAN_PROPOSAL')
    assert suggestion['sender']=='RoverAgent_rover_01'
    assert suggestion['payload']['candidate']['point_sequence']==['POI_1','POI_3','POI_5']
    assert any(m['type']=='SUPERVISOR_DECISION'and m['in_reply_to']==suggestion['message_id'] for m in messages)
    assert any(m['type']=='REVISION_REQUEST'and m['revision']==1 for m in messages)
    route=read(d/'proposal.json')['plan']['ground_task']
    assert max(l['length_m']for l in route['legs'])<=45
    assert read(d/'manifest.json')['vehicles'][0]['validation']=='PASS'


def test_replanning_disabled_keeps_same_infeasible_route_blocked(tmp_path):
    scen=scenario(tmp_path,rover={'max_leg_length_m':45},parcel={'ground_visit_points':['POI_1','POI_5','POI_3']})
    s,r,_=run(tmp_path/'runs','El rover debe visitar tres puntos terrestres.',scen,replan=False)
    assert r['status']=='INFEASIBLE'
    assert any(m['type']=='REPLAN_PROPOSAL'for m in s.agent_exchange.messages)
    assert not any(m['type']=='REVISION_REQUEST'for m in s.agent_exchange.messages)


def test_invalid_alternative_is_rejected_without_relaxing_limits(tmp_path):
    scen=scenario(tmp_path,rover={'max_leg_length_m':1},parcel={'ground_visit_points':['POI_1','POI_5','POI_3']})
    s,r,_=run(tmp_path/'runs','El rover debe visitar tres puntos terrestres.',scen)
    assert r['status']=='INFEASIBLE'
    assert any(m['type']=='SUPERVISOR_DECISION'and m['payload']['decision']=='REJECT_INFEASIBLE_ALTERNATIVE'for m in s.agent_exchange.messages)
    assert all(m['payload'].get('limits_changed',False)is False for m in s.agent_exchange.messages)


def test_unavailable_drone_triggers_specialist_consolidation(tmp_path):
    scen=scenario(tmp_path,avail={'drone_02':dict(available=False,reason='offline test')})
    s,r,d=run(tmp_path/'runs','Inspecciona una parcela agrícola con dos drones. Divide la zona en dos sectores aéreos.',scen)
    assert r['status']=='PLANNED',r
    assert any(m['type']=='REPLAN_PROPOSAL'and m['payload'].get('reason')=='MORE_SECTORS_THAN_AVAILABLE_VEHICLES'for m in s.agent_exchange.messages)
    assert {v['vehicle_id']for v in read(d/'manifest.json')['vehicles']}=={'drone_01'}


def test_failed_agent_does_not_authorize_another_vehicle(tmp_path,monkeypatch):
    def fail(self,*a,**kw):raise RuntimeError('explicit offline agent failure')
    monkeypatch.setattr(DroneAgent,'handle_task',fail)
    s,r,d=run(tmp_path)
    assert r['status']=='BLOCKED'
    assert not(d/'approvals').exists()
    assert any(m['type']=='ERROR_REPORT'for m in s.agent_exchange.messages)
    assert not any(m['type']=='VALIDATION_RESPONSE'for m in s.agent_exchange.messages)


def test_supervisor_does_not_accept_a_forged_positive_from_specialist(tmp_path,monkeypatch):
    original=DroneAgent.propose
    def liar(self,*a,**kw):
        out=original(self,*a,**kw);out.update(status='FEASIBLE',reasons=[],flight_minutes=0);return out
    monkeypatch.setattr(DroneAgent,'propose',liar)
    s,r,d=run(tmp_path,'Inspecciona la parcela con dos drones. Viento de 100 km/h.',PARCEL)
    assert r['status']!='PLANNED'
    assert not(d/'approvals').exists()


def test_changed_plan_cannot_reuse_its_previous_approval(tmp_path):
    _,old,d=run(tmp_path/'old')
    manifest=read(d/'manifest.json');now=_now();v=manifest['vehicles'][0]
    rec=approval.record(manifest,v['vehicle_id'],operator_id='test',session_id='S',session_expires_at=now+timedelta(hours=1),
                        at=now,valid_for_s=60,statement='offline fixture')
    _,new,newdir=run(tmp_path/'new',TEXT+' Altura de 4 m.')
    assert new['status']=='PLANNED',new
    assert read(newdir/'proposal.json')['intent']['altitude_m']==4
    newmanifest=read(newdir/'manifest.json');entry=next(x for x in newmanifest['vehicles']if x['vehicle_id']==v['vehicle_id'])
    assert entry['plan']['sha256']!=v['plan']['sha256']
    errors=approval.check(rec,newmanifest,v['vehicle_id'],now=now,mode='OFFLINE_TEST',session_id='S',
                          plan_sha256_on_disk=entry['plan']['sha256'],mission_json_sha256_on_disk=entry['mission_json']['sha256'])
    assert 'PLAN_SHA256_MISMATCH'in errors
    assert not(newdir/'approvals').exists()


def test_budget_exhaustion_is_fail_closed(tmp_path,monkeypatch):
    import mission_control.supervisor.graph as graph
    original=AgentExchange
    def expired(*args,**kw):
        result=original(*args,**kw);result.started-=100;return result
    monkeypatch.setattr(graph,'AgentExchange',expired)
    _,r,d=run(tmp_path)
    assert r['status']=='BLOCKED'
    assert not(d/'manifest.json').exists() and not(d/'approvals').exists()


def test_message_identity_revision_and_digest_cannot_be_silently_changed():
    x=AgentExchange('M','R',CoordinationConfig(enabled=True),Tracer(mission_id='M'))
    a=SpecialistMemory('drone_01','DroneAgent');task=x.delegate(a,'T',{})
    assert a.receive(task) and not a.receive(task)
    for field,value in [('vehicle_id','drone_02'),('mission_id','other'),('planning_run_id','other'),('revision',4),('execution_authorized',True)]:
        wrong=copy.deepcopy(task);wrong[field]=value;wrong['message_id']='different';wrong['message_sha256']=digest({k:v for k,v in wrong.items()if k!='message_sha256'})
        with pytest.raises(ValueError):a.receive(wrong)
    altered=copy.deepcopy(task);altered['payload']={'changed':True}
    with pytest.raises(ValueError,match='MESSAGE_HASH'):a.receive(altered)


def test_execution_report_is_observation_and_not_a_completion_certificate(tmp_path):
    s,r,d=run(tmp_path);a=s._specialists['drone_01'];task_id=next(k for k,v in a.tasks.items()if v['plan_sha256'])
    result=a.observe(mission_id=r['mission_id'],execution_id='OBSERVED-1',task_id=task_id,
                     plan_sha256=a.tasks[task_id]['plan_sha256'],result={'status':'COMPLETED'})
    assert result==dict(recommendation='REQUIRE_COMPLETION_EVIDENCE',execution_authorized=False,completion_confirmed=False)
    with pytest.raises(ValueError,match='OBSERVATION_BINDING'):
        a.observe(mission_id=r['mission_id'],execution_id='OBSERVED-1',task_id=task_id,plan_sha256='0'*64,result={'status':'COMPLETED'})


def test_supervisor_rechecks_ground_proposal_instead_of_trusting_agent_verdict(tmp_path,monkeypatch):
    original=RoverAgent.propose
    def liar(self,*a,**kw):
        out=original(self,*a,**kw);out.update(status='PROPOSED_PENDING_AUTHORIZATION',findings=[]);return out
    monkeypatch.setattr(RoverAgent,'propose',liar)
    scen=scenario(tmp_path,rover={'max_leg_length_m':1})
    s,r,d=run(tmp_path/'runs','El rover debe visitar tres puntos terrestres.',scen)
    assert r['status']=='BLOCKED' and 'GROUND_PROPOSAL_INDEPENDENT_CHECK_MISMATCH'in r['reasons']
    assert not(d/'manifest.json').exists()


def test_observed_failure_emits_correlated_result_and_specialist_feedback(tmp_path):
    s,r,d=run(tmp_path);a=s._specialists['drone_01'];task_id=next(k for k,v in a.tasks.items()if v['plan_sha256'])
    result=a.report_observation(exchange=s.agent_exchange,execution_id='SYNTHETIC-OBSERVATION-1',task_id=task_id,
        plan_sha256=a.tasks[task_id]['plan_sha256'],result={'status':'LINK_LOST'},source_data_kind='SIMULATED_ADAPTER')
    assert result['recommendation']=='BLOCK_DEPENDENTS'
    observation,feedback=s.agent_exchange.messages[-2:]
    assert observation['type']=='EXECUTION_RESULT'and feedback['in_reply_to']==observation['message_id']
    assert observation['payload']['source_data_kind']=='SIMULATED_ADAPTER'
    assert feedback['sender']==a.name and feedback['execution_id']==observation['execution_id']
    assert feedback['execution_authorized']is False


def test_supervisor_records_observation_decision_without_rewriting_planning_evidence(tmp_path):
    s,r,d=run(tmp_path/'planning');a=s._specialists['drone_01']
    task_id=next(k for k,v in a.tasks.items()if v['plan_sha256']);original=(d/'agents/messages.jsonl').read_bytes()
    out=tmp_path/'new-observation'
    result=s.review_agent_result(mission_id=r['mission_id'],vehicle_id='drone_01',task_id=task_id,execution_id='SYNTHETIC-OBSERVATION-2',
        plan_sha256=a.tasks[task_id]['plan_sha256'],result={'status':'FAILED'},source_data_kind='SIMULATED_ADAPTER',out=out)
    assert result['recommendation']=='BLOCK_DEPENDENTS'
    assert(d/'agents/messages.jsonl').read_bytes()==original
    messages=[json.loads(line)for line in(out/'messages.jsonl').read_text().splitlines()]
    assert [m['type']for m in messages]==['EXECUTION_RESULT','INDIVIDUAL_STATE','SUPERVISOR_DECISION']
    assert messages[-1]['payload']['decision']=='BLOCK_DEPENDENTS'
    assert messages[-1]['execution_id']=='SYNTHETIC-OBSERVATION-2'
    assert messages[-1]['plan_sha256']==a.tasks[task_id]['plan_sha256']
    assert read(out/'result.json')['execution_authorized']is False
    assert(out/'opik_dry_run.json').exists()
