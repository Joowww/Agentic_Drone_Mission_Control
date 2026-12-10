"""Focused context propagation and recovery tests; Docker and signals are doubled."""
import ast
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from ros2_gazebo.sim.scripts import sim_processes as reader
from ros2_gazebo import simulation_lifecycle as life
from ros2_gazebo import rover_passive_stop_recovery as recovery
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








