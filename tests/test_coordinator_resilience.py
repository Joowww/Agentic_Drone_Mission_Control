"""Persistent claims, existing security approvals, per-state budgets and independent communication faults."""
import copy
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import pytest
from mission_control.execution import coordinator as mv
from mission_control.authorization import approval

ROOT=Path(__file__).resolve().parents[1]
MISSION=ROOT/'multiagent/fixtures/fleet/three_vehicle_pipeline/mission'


def approvals(ex):
    m=json.loads((MISSION/'manifest.json').read_bytes())
    return {v['vehicle_id']:mv.approve(m['mission_id'],v['vehicle_id'],v['plan']['sha256'],ex,'offline-fixture')for v in m['vehicles']}


def run(tmp_path,adapter=None,**kwargs):
    ex=mv.new_execution_id()
    return mv.run_mission(MISSION,adapter or mv.DeterministicSimAdapter(),approvals(ex),execution_id=ex,out_root=tmp_path,**kwargs)


@pytest.mark.parametrize('vehicle',['drone_01','drone_02','rover_01'])
def test_independent_link_losses_keep_identity_and_name_root_cause(tmp_path,vehicle):
    r=run(tmp_path,mv.DeterministicSimAdapter(link_loss={vehicle:1}))
    assert r['global']=='FAILED'and r['vehicles'][vehicle]['status']=='COMMUNICATION_LOST'
    assert vehicle in r['root_failure_vehicles']
    if vehicle.startswith('drone'):assert r['vehicles']['rover_01']['status']=='BLOCKED_DEPENDENCY'
    for v in r['vehicles'].values():assert v.get('released',True)


@pytest.mark.parametrize('phase',['open','execute','close'])
def test_state_timeouts_and_release_confirmation(tmp_path,phase):
    r=run(tmp_path,mv.DeterministicSimAdapter(delays={('drone_01',phase):.02}),timeouts={phase+'_s':.001})
    if phase=='close':
        assert r['global']=='CLOSE_UNVERIFIED'and r['root_failure_vehicles']==['drone_01']
        assert r['vehicles']['rover_01']['status']=='BLOCKED_DEPENDENCY'
    else:assert r['vehicles']['drone_01']['status']=='TIMEOUT'and r['global']=='FAILED'


def test_persistent_execution_claim_survives_process_registry_reset(tmp_path):
    ex=mv.new_execution_id();a=approvals(ex)
    mv.run_mission(MISSION,mv.DeterministicSimAdapter(),a,execution_id=ex,out_root=tmp_path)
    mv._USED_EXECUTIONS.discard(ex)
    with pytest.raises(mv.RunRefused,match='ALREADY_USED'):
        mv.run_mission(MISSION,mv.DeterministicSimAdapter(),a,execution_id=ex,out_root=tmp_path)


def test_existing_security_record_is_checked_and_bound_to_execution_session(tmp_path):
    m=json.loads((MISSION/'manifest.json').read_bytes());ex=mv.new_execution_id();now=datetime.now(timezone.utc)
    records={v['vehicle_id']:approval.record(m,v['vehicle_id'],operator_id='offline-fixture',session_id=ex,
        session_expires_at=now+timedelta(minutes=5),at=now,valid_for_s=300,statement='Offline deterministic demonstration',source='TEST_FIXTURE')for v in m['vehicles']}
    r=mv.run_mission(MISSION,mv.DeterministicSimAdapter(),records,execution_id=ex,out_root=tmp_path)
    assert r['global']=='COMPLETED_SIMULATED_ADAPTERS'
    ex2=mv.new_execution_id()
    r=mv.run_mission(MISSION,mv.DeterministicSimAdapter(),records,execution_id=ex2,out_root=tmp_path)
    assert all(v['status']in('REFUSED','BLOCKED_DEPENDENCY')for v in r['vehicles'].values())


def test_expired_approval_is_not_replaced_by_validation(tmp_path):
    ex=mv.new_execution_id();m=json.loads((MISSION/'manifest.json').read_bytes());a=approvals(ex)
    a['drone_01']=mv.approve(m['mission_id'],'drone_01',m['vehicles'][0]['plan']['sha256'],ex,'fixture',
                            now=datetime.now(timezone.utc)-timedelta(minutes=10),valid_for_s=1)
    r=mv.run_mission(MISSION,mv.DeterministicSimAdapter(),a,execution_id=ex,out_root=tmp_path)
    assert r['vehicles']['drone_01']['status']=='REFUSED'and r['vehicles']['rover_01']['status']=='BLOCKED_DEPENDENCY'


def test_wrong_link_or_class_cannot_reassign_a_vehicle(tmp_path):
    fleet=copy.deepcopy(mv.BASELINE_FLEET);fleet['drone_01']['endpoint']='tcp:5770'
    with pytest.raises(mv.RunRefused,match='IDENTITY_NOT_REGISTERED'):run(tmp_path,fleet=fleet)


def test_partial_cancellation_and_new_approval_recovery(tmp_path):
    r=run(tmp_path,cancel_vehicles={'drone_01'})
    assert r['vehicles']['drone_01']['status']=='CANCELLED'and r['vehicles']['drone_02']['status']=='COMPLETED'
    assert r['vehicles']['rover_01']['status']=='BLOCKED_DEPENDENCY'
    assert run(tmp_path)['global']=='COMPLETED_SIMULATED_ADAPTERS'
