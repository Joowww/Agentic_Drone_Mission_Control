"""Focused context propagation and recovery tests; Docker and signals are doubled."""
import ast
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from simulation.ros2_gazebo.scripts import sim_processes as reader
from tools import simulation_lifecycle as life
from tools import rover_passive_stop_recovery as recovery
from tests.test_rover_session_process_revision import shell

ROOT = Path(__file__).resolve().parents[1]
OWNER = '786d7885-ed10-48f7-945e-c84ccd8deea4'
STOP = '76166a6f-f7a9-4da1-a58a-d2afbb5d0d90'
EVIDENCE = ROOT/'evaluation/rover_passive_ready_2026_11_22T164546Z'


def test_shell_forwards_the_identical_context_to_probe_and_stop(shell):
    result,calls = shell(action='stop')
    assert result.returncode == 0, result.stderr
    relevant = [c for c in calls if c[0]=='exec' and '-c' in c and 'tfg_readonly_processes' in c[-1]]
    relevant += [c for c in calls if c[0]=='exec' and c[-1]=='stop']
    assert len(relevant)==2
    contexts=[]
    for call in relevant:
        env = dict(item.split('=',1) for item in call if item.startswith('TFG_') and '=' in item)
        context=json.loads(env['TFG_SIM_START_CONTEXT'])
        assert context['lifecycle_id']==env['TFG_PASSIVE_SESSION_ID']
        assert context['environment']==json.loads(env['TFG_PASSIVE_SESSION_EXECUTION'])['persistent_identity']
        contexts.append(context)
    assert contexts[0]==contexts[1]


@pytest.fixture
def case(tmp_path,monkeypatch):
    # Every write and every lifecycle mutex is below this explicit sandbox root.
    generated=tmp_path/'sandbox'/'generated';lockroot=generated/'vehicle_locks';lockroot.mkdir(parents=True)
    real=ROOT/'evaluation/rover_stop_context_recovery_2026_11_22/originals'
    active_root=ROOT/'missions/generated'
    monkeypatch.setattr(life.locks,'LOCK_ROOT',lockroot)
    monkeypatch.setattr(life,'PASSIVE_SESSION_ROOT',generated/'passive_sessions')
    monkeypatch.setattr(life,'PASSIVE_SCOPE_CLAIM_ROOT',lockroot/'passive_scope_claims')
    original=json.loads((EVIDENCE/'start-result.json').read_text())['operation']
    # Discover the persisted session root via the module's original path convention.
    source_session=real/'passive_rover_sessions'/f'{OWNER}.json'
    if not source_session.exists():
        source_session=next(real.glob(f'*/{OWNER}.json'))
    paths=[real/'vehicle_locks/lifecycle.json',source_session,
           real/'simulation_lifecycle'/OWNER/'operation.json',
           real/'simulation_lifecycle'/OWNER/'rover_environment_reference.json',
           real/'simulation_lifecycle'/STOP/'operation.json',
           real/'simulation_lifecycle'/STOP/'backend.log',
           real/'vehicle_locks/passive_scope_claims'/(original['passive_scope_sha256']+'.json')]
    for src in paths:
        dest=(life._passive_session_path(OWNER) if src==source_session else generated/src.relative_to(real))
        assert dest.is_relative_to(tmp_path)
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(src.read_text().replace(str(active_root),str(generated)))
    session_path=life._passive_session_path(OWNER)
    inventory=json.loads((ROOT/'evaluation/rover_stop_context_recovery_2026_11_22/current-inventory.json').read_text())
    ref=json.loads((real/'simulation_lifecycle'/OWNER/'rover_environment_reference.json').read_text())
    monkeypatch.setattr(life,'protected_session_state',lambda:{'passive_open':[json.loads(session_path.read_text())],'diagnostic':{'state':'CLOSED'}})
    monkeypatch.setattr(life.locks,'identity_alive',lambda _:False)
    monkeypatch.setattr(life.locks,'process_identity',lambda pid=None:{'pid':os.getpid(),'start_ticks':1,'boot_id':inventory['boot_id']})
    monkeypatch.setattr(life,'host_role_processes',lambda:[])
    monkeypatch.setattr(life,'assert_environment_execution',lambda e: None if e==original['environment_execution'] else pytest.fail('wrong execution'))
    monkeypatch.setattr(life,'read_container_inventory',lambda _:copy.deepcopy(inventory))
    probes=[]
    def fake_run(cmd,**kwargs):
        assert cmd[:2]==['docker','exec'] and cmd[-3:-1]==['-B','-c']
        env=dict(v.split('=',1) for v in cmd if v.startswith('TFG_'))
        assert json.loads(env['TFG_SIM_START_CONTEXT'])==ref
        assert env['TFG_PASSIVE_SESSION_ID']==OWNER
        tree=ast.parse(cmd[-1])
        assert ast.dump(tree.body[-1])==ast.dump(ast.parse('print(json.dumps(m.verify_passive_stop()))').body[0])
        assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='shutdown' for n in ast.walk(tree))
        probes.append(cmd)
        return SimpleNamespace(returncode=0,stderr='',stdout=json.dumps({'success':True,'session_id':OWNER,
            'container_init_ticks':inventory['container_init_ticks'],'processes':[[p['pid'],p['start_ticks']] for p in inventory['owned']]}))
    monkeypatch.setattr(recovery.subprocess,'run',fake_run)
    return generated,inventory,probes


def request():
    r=recovery.prepare(OWNER,'joelm')
    return {'scope':r['scope'],'authorization':r['required_authorization']}


def test_fresh_recovery_revalidates_actual_start_context_and_preserves_records(case):
    generated,_,probes=case
    before={str(p):p.read_bytes() for p in generated.rglob('*.json')}
    r=request();session=life._read_passive_session(OWNER);barrier=life.locks.restriction()
    recovery.validate_locked(r,OWNER,session,barrier)
    assert len(probes)==2
    assert all(Path(p).read_bytes()==b for p,b in before.items())
    assert r['scope']['snapshot']['container_init_ticks']==1085920


@pytest.mark.parametrize('change',['absent','incorrect','expired','other_session','identity','generation','record','process','unknown','source'])
def test_recovery_rejects_changed_or_unauthorized_input_without_backend(case,monkeypatch,change):
    generated,inventory,_=case;r=request()
    before=(life.locks.LOCK_ROOT/'lifecycle.json').read_bytes()
    if change=='absent':r['authorization']=None
    elif change=='incorrect':r['authorization']='old authorization'
    elif change=='expired':
        r['scope']['issued_host_monotonic_s']-=recovery.TTL_S+1
        r['scope']['expires_at_utc']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        r['authorization']=recovery.authorization(r['scope'])
    elif change=='other_session':r['scope']['session_id']='00000000-0000-4000-8000-000000000000'
    elif change=='identity':
        monkeypatch.setattr(life,'assert_environment_execution',lambda _:(_ for _ in ()).throw(life.locks.VehicleBusy('changed execution')))
    elif change=='generation':inventory['container_init_ticks']+=1
    elif change=='process':inventory['owned'][0]['passive_session_id']='foreign'
    elif change=='unknown':
        monkeypatch.setattr(life,'read_container_inventory',lambda _:(_ for _ in ()).throw(ValueError('UNKNOWN')))
    elif change=='source':
        old=recovery._read
        monkeypatch.setattr(recovery,'_read',lambda p:b'changed' if str(p).endswith('start_sim_backend.sh') else old(p))
    else:
        path=generated/'simulation_lifecycle'/OWNER/'rover_environment_reference.json'
        value=json.loads(path.read_text());value['lifecycle_id']='foreign';path.write_text(json.dumps(value))
    monkeypatch.setattr(life,'_backend',lambda *a:pytest.fail('Rejected recovery must not execute backend'))
    result=life.run_lifecycle('stop',gui=False,profile='rover_only',passive_session_owner=OWNER,passive_stop_recovery=r)
    assert result['status']=='BLOCKED',result
    assert (life.locks.LOCK_ROOT/'lifecycle.json').read_bytes()==before
    assert not [p for p in (generated/'simulation_lifecycle').iterdir() if p.name not in (OWNER,STOP)]


def test_missing_context_is_not_silently_replaced_for_private_reader(tmp_path,monkeypatch):
    reference=json.loads((ROOT/'evaluation/rover_stop_context_recovery_2026_11_22/originals/simulation_lifecycle'/OWNER/'rover_environment_reference.json').read_text())
    inv=json.loads((ROOT/'evaluation/rover_stop_context_recovery_2026_11_22/current-inventory.json').read_text())
    execution=json.loads(inv['state_files']['/tmp/tfg_demo.processes.json'])['passive_session']['environment_execution']
    # Isolated session identity: passive_context() fences the archived container boot against THIS host's boot id,
    # which changes on every reboot. The subject here is the start-context check, so the archived execution is
    # rebound (in memory only; the evidence files are not touched) to the current boot.
    boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    execution={**execution,'container_boot_id':boot}
    for name,value in {'TFG_SIM_PROFILE':'rover_only','TFG_PASSIVE_SESSION_ID':OWNER,
          'TFG_PASSIVE_SESSION_BOOT_ID':boot,'TFG_PASSIVE_SESSION_EXECUTION':json.dumps(execution),
          'TFG_PASSIVE_SESSION_INIT_TICKS':str(inv['container_init_ticks']),'TFG_SIM_START_CONTEXT':json.dumps(reference)}.items():
        monkeypatch.setenv(name,value)
    monkeypatch.setattr(reader,'container_init_ticks',lambda:inv['container_init_ticks'])
    monkeypatch.setattr(reader,'PASSIVE_DEPLOYMENT_BASE',tmp_path)
    inputs=[(ROOT/n).read_bytes() for n in (reader.PASSIVE_START_SOURCES[0],'tools/simulation_profiles.py',reader.PASSIVE_START_SOURCES[-1])]
    directory=reader.deploy_private_passive(*inputs)
    assert reader.verify_private_deployment(reader.passive_context())==directory
    monkeypatch.delenv('TFG_SIM_START_CONTEXT')
    with pytest.raises(KeyError):reader.verify_private_deployment(reader.passive_context())
    reference['passive_source_hashes'][reader.PASSIVE_START_SOURCES[0]]='0'*64
    monkeypatch.setenv('TFG_SIM_START_CONTEXT',json.dumps(reference))
    with pytest.raises(ValueError):reader.verify_private_deployment(reader.passive_context())


def test_authorized_recovery_closes_only_after_confirmed_final_inventory(case,monkeypatch):
    generated,inventory,_=case;r=request();backend=[]
    original_stop=(generated/'simulation_lifecycle'/STOP/'operation.json').read_bytes()
    original_claim=(life.PASSIVE_SCOPE_CLAIM_ROOT/(life._read_passive_session(OWNER)['scope_sha256']+'.json')).read_bytes()
    def stopped(*args):
        backend.append(args)
        inventory.update(owned=[],ambiguous=[],agents=[])
        inventory['state_files'].pop('/tmp/tfg_demo.processes.json')
        inventory['state_files'].pop('/tmp/tfg_demo.pid')
        return 0
    monkeypatch.setattr(life,'_backend',stopped)
    execution=life._read_passive_session(OWNER)['environment_execution']
    monkeypatch.setattr(life,'_fresh_passive_precheck',lambda _:{'status':'SATISFIED','precheck_satisfied':True,'current_environment_execution':execution})
    result=life.run_lifecycle('stop',gui=False,profile='rover_only',passive_session_owner=OWNER,passive_stop_recovery=r)
    assert result['status']=='SUCCESS',result
    assert len(backend)==1 and backend[0][0]=='stop'
    assert life._read_passive_session(OWNER)['state']=='CLOSED_INCOMPLETE'
    assert not (life.locks.LOCK_ROOT/'lifecycle.json').exists()
    assert (generated/'simulation_lifecycle'/STOP/'operation.json').read_bytes()==original_stop
    assert (life.PASSIVE_SCOPE_CLAIM_ROOT/(json.loads(original_claim)['scope_sha256']+'.json')).read_bytes()==original_claim
    replay=life.run_lifecycle('stop',gui=False,profile='rover_only',passive_session_owner=OWNER,passive_stop_recovery=r)
    assert replay['status']=='BLOCKED' and len(backend)==1
