"""Administrative-only closure of a completed STOP; no Docker or signals."""
import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import time

import pytest
from tools import simulation_lifecycle as life
from tools import rover_passive_stop_recovery as recovery
from tools.rover_xrce_trace import historical_disposition as history,present_recovery

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE=ROOT/'evaluation/rover_stop_cooldown_2026_11_22T171615Z'
OWNER='786d7885-ed10-48f7-945e-c84ccd8deea4'


@pytest.fixture
def final_case(tmp_path,monkeypatch):
    generated=tmp_path/'sandbox/generated';locks=generated/'vehicle_locks'
    monkeypatch.setattr(life.locks,'LOCK_ROOT',locks)
    monkeypatch.setattr(life,'PASSIVE_SESSION_ROOT',generated/'passive_rover_sessions')
    monkeypatch.setattr(life,'PASSIVE_SCOPE_CLAIM_ROOT',locks/'passive_scope_claims')
    source=EVIDENCE/'originals'
    original_session=next(p for p in source.glob(f'*/{OWNER}.json') if p.parent.name!='simulation_lifecycle')
    for src in source.rglob('*'):
        if not src.is_file():continue
        dest=life._passive_session_path(OWNER) if src==original_session else generated/src.relative_to(source)
        assert dest.is_relative_to(tmp_path)
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(src.read_text().replace(str(ROOT/'missions/generated'),str(generated)))
    data=json.loads((EVIDENCE/'inspection.json').read_text())
    environment={'metadata_sha256':'same','boot_id':data['session']['host_boot_id'],'init_ticks':1085920,
                 'pid_namespace':'pid:[4026533401]','idle_processes':[{'pid':1,'start_ticks':1085920}], 'state_files_sha256':'same-pointer'}
    monkeypatch.setattr(life,'protected_session_state',lambda:{'diagnostic':{'state':'CLOSED'},
        'passive_open':[life._read_passive_session(OWNER)]})
    monkeypatch.setattr(life.locks,'process_identity',lambda pid=None:{'pid':1,'start_ticks':1,'boot_id':environment['boot_id']})
    monkeypatch.setattr(life.locks,'identity_alive',lambda _:False)
    monkeypatch.setattr(life,'_prelaunch_host_workers',lambda _:[])
    monkeypatch.setattr(life,'_prelaunch_environment',lambda _:copy.deepcopy(environment))
    def current_records(context):
        context['current_environment_execution']=data['session']['environment_execution']
        current=copy.deepcopy(data['current']);current['restriction']=life.locks.restriction()
        current['guards']={'lifecycle.json':history.digest(current['restriction'])}
        current['host_acquisition']['started_monotonic']=time.monotonic()
        return copy.deepcopy(data['records']),current
    monkeypatch.setattr(history,'current_records',current_records)
    monkeypatch.setattr(present_recovery,'review',lambda *a:copy.deepcopy(data['report']))
    monkeypatch.setattr(life,'_backend',lambda *a:pytest.fail('Administrative closure cannot invoke backend'))
    return generated,data,environment


def prepared():
    r=recovery.prepare_finalize(OWNER,'joelm')
    return r['scope'],r['required_authorization']


def test_completed_stop_can_be_finalized_without_signals_and_cannot_replay(final_case):
    generated,_,_=final_case
    originals={p:p.read_bytes() for p in generated.rglob('*') if p.is_file() and p.suffix=='.json'}
    scope,auth=prepared();result=recovery.finalize(scope,auth)
    assert result['status']=='CLOSED_INCOMPLETE' and result['signals_sent']==0 and result['reservation_closed']
    assert life._read_passive_session(OWNER)['state']=='CLOSED_INCOMPLETE'
    assert not (life.locks.LOCK_ROOT/'lifecycle.json').exists()
    for p,b in originals.items():
        if p not in (life._passive_session_path(OWNER),life.locks.LOCK_ROOT/'lifecycle.json'):assert p.read_bytes()==b
    assert recovery.finalize(scope,auth)['status']=='BLOCKED'


@pytest.mark.parametrize('change',['expired','wrong_auth','live_process','time_wait','unknown','init_generation','record','foreign_guard','source'])
def test_finalization_rejects_changes_and_preserves_reservation(final_case,monkeypatch,change):
    generated,data,env=final_case;scope,auth=prepared()
    before=(life.locks.LOCK_ROOT/'lifecycle.json').read_bytes()
    if change=='expired':
        scope['issued_host_monotonic_s']-=recovery.TTL_S+1;auth=recovery.finalize_authorization(scope)
    elif change=='wrong_auth':auth='old-start-authorization'
    elif change=='live_process':data['report']['conditions']['no_container_processes']=False
    elif change=='time_wait':
        data['report']['conditions']['resources_free']=False
        data['report']['reason']='RELEVANT_TCP_TIME_WAIT_COOLDOWN'
    elif change=='unknown':data['report']['conditions']['resource_complete']=False
    elif change=='init_generation':env['init_ticks']+=1
    elif change=='record':
        path=generated/'simulation_lifecycle'/OWNER/'rover_environment_reference.json'
        value=json.loads(path.read_text());value['lifecycle_id']='foreign';path.write_text(json.dumps(value))
    elif change=='foreign_guard':
        base=history.current_records
        def foreign(ctx):
            r,c=base(ctx);c['guards']['foreign.json']='present';return r,c
        monkeypatch.setattr(history,'current_records',foreign)
    else:
        base=recovery._read
        monkeypatch.setattr(recovery,'_read',lambda p:b'changed' if str(p).endswith('start_sim_backend.sh') else base(p))
    result=recovery.finalize(scope,auth)
    assert result['status']=='BLOCKED',result
    assert (life.locks.LOCK_ROOT/'lifecycle.json').read_bytes()==before


def test_failure_after_intent_keeps_reservation_and_blocks_replay(final_case,monkeypatch):
    _,_,_=final_case;scope,auth=prepared();base=recovery.finalize_snapshot_locked;calls=[]
    def changed(owner):
        calls.append(owner)
        if len(calls)==2:raise life.locks.VehicleBusy('concurrent change')
        return base(owner)
    monkeypatch.setattr(recovery,'finalize_snapshot_locked',changed)
    result=recovery.finalize(scope,auth)
    assert result['status']=='UNCONFIRMED'
    assert (life.locks.LOCK_ROOT/'lifecycle.json').exists()
    assert life._read_passive_session(OWNER)['state']=='UNCONFIRMED'
    assert recovery.finalize(scope,auth)['status']=='BLOCKED'


def test_stale_final_observation_cannot_release_guard(final_case,monkeypatch):
    scope,auth=prepared();base=recovery._final_resources
    def stale(*args):
        value=base(*args);value['started_monotonic']=time.monotonic()-4;return value
    monkeypatch.setattr(recovery,'_final_resources',stale)
    result=recovery.finalize(scope,auth)
    assert result['status']=='UNCONFIRMED'
    assert (life.locks.LOCK_ROOT/'lifecycle.json').exists()
    assert life._read_passive_session(OWNER)['state']=='UNCONFIRMED'


def test_failure_after_session_write_restores_uncertain_state_and_guard(final_case,monkeypatch):
    scope,auth=prepared();base=recovery._final_resources;calls=[]
    def fail_post(*args):
        calls.append(1)
        if len(calls)==3:raise life.locks.VehicleBusy('post-commit resource changed')
        return base(*args)
    monkeypatch.setattr(recovery,'_final_resources',fail_post)
    result=recovery.finalize(scope,auth)
    assert result['status']=='UNCONFIRMED'
    assert life.locks.restriction()['state']=='UNCONFIRMED'
    assert life._read_passive_session(OWNER)['state']=='UNCONFIRMED'
