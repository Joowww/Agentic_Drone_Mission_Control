"""Prelaunch close tests use temporary records and Docker/process doubles only."""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from tools import simulation_lifecycle as life, recovery_environment as prep

OWNER='c9cfaef4-ed04-4b20-abda-6d218e5598b4'
ENVIRONMENT=life._prelaunch_environment
HOST_WORKERS=life._prelaunch_host_workers


# Pre-close bytes of each session, preserved in VERSIONED evidence (scope snapshots taken by the protected close).
# The live records under missions/generated are gitignored and change after the close, so tests never read them.
PRECLOSE_ARCHIVES={'c9cfaef4-ed04-4b20-abda-6d218e5598b4':'evaluation/rover_prelaunch_close_2026_11_21/scope.json',
                   'f58126f9-779f-45ff-bed1-542a8b59dcd6':'evaluation/rover_private_deployment_2026_11_22/close-scope.json'}


def preclose_originals(owner):
    """{repo-relative path: original bytes} from the versioned close scope of ``owner`` (checkout independent)."""
    archive=json.loads((life.locks.PROJECT_ROOT/PRECLOSE_ARCHIVES[owner]).read_text())
    out={}
    for key,raw in archive['snapshot']['originals'].items():
        rel=key[key.index('missions/generated/'):]
        out[rel]=bytes.fromhex(raw)
        out['__origin_root__']=key[:key.index('missions/generated/')].rstrip('/')
    return out


@pytest.fixture
def case(tmp_path,monkeypatch):
    original=preclose_originals(OWNER)
    # The archived backend.log quotes the helper path of the checkout that produced it; the import-failure proof is
    # an exact byte comparison against SCRIPTS, so it is evaluated against THAT checkout's path (not this one's).
    monkeypatch.setattr(life,'SCRIPTS',Path(original.pop('__origin_root__'))/'simulation/ros2_gazebo/scripts')
    def record(rel):return json.loads(original['missions/generated/'+rel])
    lease=record(f'simulation_lifecycle/{OWNER}/operation.json')
    session=record(f'passive_rover_sessions/{OWNER}.json')
    assert session['state']=='UNCONFIRMED'   # the archived state is the pre-close one the tests reason about
    reference=record(f'simulation_lifecycle/{OWNER}/rover_environment_reference.json')
    claim=record(f"vehicle_locks/passive_scope_claims/{lease['passive_scope_sha256']}.json")
    monkeypatch.setattr(life,'PASSIVE_SESSION_ROOT',tmp_path/'sessions')
    monkeypatch.setattr(life,'PASSIVE_SCOPE_CLAIM_ROOT',life.locks.LOCK_ROOT/'passive_scope_claims')
    root=life.locks.LOCK_ROOT.parent/'simulation_lifecycle'/OWNER;root.mkdir(parents=True)
    lease['log_path']=str(root/'backend.log');session['start_operation']=str(root/'operation.json')
    paths={life.locks.LOCK_ROOT/'lifecycle.json':lease,root/'operation.json':lease,
           root/'rover_environment_reference.json':reference,life.PASSIVE_SESSION_ROOT/(OWNER+'.json'):session,
           life.PASSIVE_SCOPE_CLAIM_ROOT/(lease['passive_scope_sha256']+'.json'):claim,
           life.locks.LOCK_ROOT.parent/'diagnostic_agent_session.json':record('diagnostic_agent_session.json')}
    for path,value in paths.items():path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))
    (root/'backend.log').write_bytes(original[f'missions/generated/simulation_lifecycle/{OWNER}/backend.log'])
    boot=lease['process']['boot_id']
    monkeypatch.setattr(life.locks,'process_identity',lambda pid=None:None if pid is not None else {'pid':123,'start_ticks':44,'boot_id':boot})
    monkeypatch.setattr(life,'_prelaunch_host_workers',lambda owner:[])
    environment={'metadata_sha256':'stable-config','boot_id':boot,'init_ticks':55,'pid_namespace':'pid:[42]',
                 'idle_processes':[{'pid':1,'start_ticks':55,'uid':0,'argv':['bash']}],'state_files_sha256':'retained-pointer'}
    monkeypatch.setattr(life,'_prelaunch_environment',lambda execution:copy.deepcopy(environment))
    return root,paths,environment,lease


def prepared():
    r=life.inspect_prelaunch_close(OWNER,'operator')
    return r['scope'],r['required_authorization']


def test_prelaunch_close_preserves_all_originals_and_consumed_scope(case):
    root,paths,_,_=case;originals={str(p):p.read_bytes() for p in paths};scope,auth=prepared()
    result=life.close_prelaunch(scope,auth)
    assert result['status']=='CLOSED_PRE_LAUNCH' and result['signals_sent']==0
    assert not (life.locks.LOCK_ROOT/'lifecycle.json').exists()
    session=life._read_passive_session(OWNER)
    assert session['state']=='CLOSED_INCOMPLETE' and session['prelaunch_outcome']=='START_UNCONFIRMED_PRE_LAUNCH'
    record=json.loads(Path(result['operation_path']).read_text())
    assert all(bytes.fromhex(record['scope']['snapshot']['originals'][p])==raw for p,raw in originals.items())
    for p,raw in originals.items():
        if p not in (str(life.locks.LOCK_ROOT/'lifecycle.json'),str(life._passive_session_path(OWNER))):assert Path(p).read_bytes()==raw
    assert life.protected_session_state()['passive_open']==[]
    assert life.close_prelaunch(scope,auth)['status']=='BLOCKED'


@pytest.mark.parametrize('authorization',['missing','incorrect','expired'])
def test_authorization_failure_preserves_reservation(case,authorization):
    root,_,_,_=case;scope,auth=prepared();lease=life.locks.LOCK_ROOT/'lifecycle.json';before=lease.read_bytes()
    if authorization=='missing':auth=None
    elif authorization=='incorrect':auth='AUTHORIZE_PASSIVE_ROVER_SESSION operator old-start'
    else:
        scope['created_monotonic']-=life.PRELAUNCH_CLOSE_TTL_S+1;auth=life.prelaunch_close_authorization(scope)
    assert life.close_prelaunch(scope,auth)['status']=='BLOCKED'
    assert lease.read_bytes()==before and not (root/'prelaunch-close-claim').exists()


@pytest.mark.parametrize('change',['process','generation','record','uncertain','pending_host','original_pid_reused'])
def test_changed_or_live_evidence_cannot_close(case,monkeypatch,change):
    root,_,environment,lease=case;scope,auth=prepared()
    before=(life.locks.LOCK_ROOT/'lifecycle.json').read_bytes()
    if change=='process':
        def active(_):raise life.locks.VehicleBusy('Active ArduRover process')
        monkeypatch.setattr(life,'_prelaunch_environment',active)
    elif change=='generation':environment['init_ticks']+=1
    elif change=='record':(root/'backend.log').write_bytes(b'Changed failure log')
    elif change=='uncertain':
        def unknown(_):raise PermissionError('UNKNOWN process inventory')
        monkeypatch.setattr(life,'_prelaunch_environment',unknown)
    elif change=='pending_host':monkeypatch.setattr(life,'_prelaunch_host_workers',lambda owner:[{'pid':888,'start_ticks':999}])
    else:
        boot=lease['process']['boot_id']
        monkeypatch.setattr(life.locks,'process_identity',lambda pid=None:{'pid':pid or 123,'start_ticks':999,'boot_id':boot})
    assert life.close_prelaunch(scope,auth)['status']=='BLOCKED'
    assert (life.locks.LOCK_ROOT/'lifecycle.json').read_bytes()==before and not (root/'prelaunch-close-claim').exists()


def test_partial_launch_receipt_is_not_a_prelaunch_failure(case):
    session=life._read_passive_session(OWNER);session['phase_journal']['receipts']=[{'phase':'START'}]
    life._passive_session_path(OWNER).write_text(json.dumps(session))
    with pytest.raises(life.locks.VehicleBusy):prepared()


def test_failure_during_commit_keeps_restriction_and_blocks_replay(case,monkeypatch):
    _,_,environment,_=case;scope,auth=prepared();count=0
    def observe(_):
        nonlocal count
        count+=1
        if count==3:raise ValueError('Environment changed after closure write')
        return copy.deepcopy(environment)
    monkeypatch.setattr(life,'_prelaunch_environment',observe)
    assert life.close_prelaunch(scope,auth)['status']=='UNCONFIRMED'
    assert life.locks.restriction()['state']=='UNCONFIRMED'
    assert life.close_prelaunch(scope,auth)['status']=='BLOCKED'


@pytest.mark.parametrize('scenario',['predates_start','new_unknown','generation_changed'])
def test_host_identity_age_does_not_hide_unknown_new_or_reused_process(case,monkeypatch,scenario):
    from types import SimpleNamespace
    _,_,_,lease=case;original_path=life.Path
    class Entry:
        name='350'
        def stat(self):return SimpleNamespace(st_uid=life.os.getuid())
        def __truediv__(self,name):
            class File:
                def read_bytes(self):
                    if name=='cmdline':return b'/usr/lib/systemd/systemd\0--user\0'
                    raise PermissionError('Unknown environment')
            return File()
    monkeypatch.setattr(life,'Path',lambda p:SimpleNamespace(iterdir=lambda:[Entry()]) if p=='/proc' else original_path(p))
    monkeypatch.setattr(life,'host_role_processes',lambda:[])
    calls=0
    def identity(pid=None):
        nonlocal calls
        calls+=1
        ticks=lease['process']['start_ticks']+(10 if scenario=='new_unknown' else -10)
        if scenario=='generation_changed' and calls>1:ticks+=100
        return {'pid':350,'start_ticks':ticks,'boot_id':lease['process']['boot_id']}
    monkeypatch.setattr(life.locks,'process_identity',identity)
    if scenario=='predates_start':assert HOST_WORKERS(OWNER)==[]
    else:
        with pytest.raises((PermissionError,life.locks.VehicleBusy)):HOST_WORKERS(OWNER)


@pytest.mark.parametrize('failure',['active','pending_exec','unknown','restart','partial_state'])
def test_actual_environment_gate_rejects_execution_effects(case,monkeypatch,failure):
    _,_,_,lease=case;execution=lease['environment_execution'];boot=execution['container_boot_id']
    diagnostic=next(v for p,v in case[1].items() if p.name=='diagnostic_agent_session.json')['descriptor']
    class Docker:
        def __init__(self):self.reads=0
        def metadata(self,cid):
            self.reads+=1
            return {'id':cid,'StartedAt':'changed' if failure=='restart' and self.reads==2 else 'same'}
        def _json(self,argv):
            if argv[0]=='inspect':return ['pending-exec'] if failure=='pending_exec' else None
            data={'/tmp/tfg_demo.diagnostic.json':json.dumps(diagnostic)}
            if failure=='partial_state':data['/tmp/tfg_demo.pid']='99'
            return data
        def inventory(self,cid):
            if failure=='unknown':raise PermissionError('UNKNOWN namespace')
            rows=[{'pid':1,'ppid':0,'start_ticks':55,'uid':0,'argv':['bash']},
                  {'pid':2,'ppid':0,'start_ticks':56,'uid':0,'argv':['python3','-I','-S','-B','-c',prep.PROCESS_PROBE]}]
            if failure=='active':rows.append({'pid':3,'ppid':1,'start_ticks':57,'uid':0,'argv':['sleep','100']})
            return {'complete':True,'boot_id':boot,'init_ticks':55,'observer_pid':2,'pid_namespace':'pid:[42]','processes':rows}
    monkeypatch.setattr(prep,'Docker',Docker);monkeypatch.setattr(life,'assert_environment_execution',lambda _:None)
    with pytest.raises((life.locks.VehicleBusy,ValueError,PermissionError)):ENVIRONMENT(execution)
