"""Administrative preparation with fake Docker; no real container activation."""
import copy
import io
import json
from pathlib import Path
import subprocess
import tarfile
from uuid import uuid4

import pytest
from ros2_gazebo import recovery_environment as prep, simulation_lifecycle as life, vehicle_execution_lock as locks


class FakeDocker:
    def __init__(self, metadata):
        self.value=copy.deepcopy(metadata);self.starts=0;self.calls=[];self.failure=None;self.bad_inventory=False;self.initializing=False
    def metadata(self,cid):
        self.calls.append('metadata')
        return copy.deepcopy(self.value)
    def startup(self,cid,checks):
        self.calls.append('startup')
        if self.failure=='startup':raise ValueError('unreadable startup file')
        return prep.digest(checks)
    def start_once(self,cid):
        self.starts+=1;self.calls.append('start')
        if self.failure=='start':raise subprocess.TimeoutExpired('fake start',30)
        self.value['container']['State'].update(Status='running',Running=True,Pid=200,StartedAt='new-start')
    def inventory(self,cid):
        self.calls.append('inventory')
        if self.failure=='inventory':raise ValueError('incomplete inventory')
        rows=[{'pid':1,'ppid':0,'start_ticks':55,'uid':0,'argv':['bash']},
              {'pid':2,'ppid':0,'start_ticks':56,'uid':0,'argv':['python3','-I','-S','-B','-c',prep.PROCESS_PROBE]}]
        if self.bad_inventory:rows.append({'pid':3,'ppid':1,'start_ticks':57,'uid':0,'argv':['ardurover']})
        if self.initializing:
            rows[0]['argv']=['/bin/bash','/ros_entrypoint.sh','bash'];self.initializing=False
        return {'complete':True,'boot_id':'container-boot','init_ticks':55,'observer_pid':2,'pid_namespace':'pid:[42]','processes':rows}


@pytest.fixture
def system(tmp_path,monkeypatch):
    monkeypatch.setattr(life,'PASSIVE_SESSION_ROOT',tmp_path/'passives')
    monkeypatch.setattr(life,'host_role_processes',lambda:[])
    identity={'engine_id':'engine','container_id':'a'*64,'image_id':'sha256:'+'b'*64,'name':'/tfg-ardupilot-gazebo','created_at':'created'}
    cfg={'Entrypoint':['/ros_entrypoint.sh'],'Cmd':['bash'],'WorkingDir':'/','User':'','Healthcheck':None,'Tty':True,'OpenStdin':True,'StdinOnce':True,'Env':['ROS_DISTRO=humble','PATH=/usr/bin']}
    host={'RestartPolicy':{'Name':'no','MaximumRetryCount':0},'PidMode':''}
    state={'Status':'exited','Running':False,'Pid':0,'StartedAt':'old-start','FinishedAt':'old-finish','Paused':False,'Restarting':False,'Dead':False}
    metadata={'engine_id':'engine','container':{'Id':identity['container_id'],'Created':'created','Name':identity['name'],'Image':identity['image_id'],'Config':cfg,'HostConfig':host,'Mounts':[],'State':state,'Path':'/ros_entrypoint.sh','Args':['bash']},'image':{'Id':identity['image_id'],'Config':cfg}}
    review=tmp_path/'review';review.mkdir()
    (review/'container-config.json').write_text(json.dumps({'engine_id':'engine','container':{**cfg,**host,'Mounts':[],'Path':'/ros_entrypoint.sh','Args':['bash'],'Id':identity['container_id'],'Image':identity['image_id']}}))
    (review/'startup-environment-selected.json').write_text(json.dumps({'ROS_DISTRO':'humble','PATH':'/usr/bin'}))
    reference=tmp_path/'identity.json';reference.write_text(json.dumps({'environment':identity}))
    monkeypatch.setattr(prep,'REVIEW',review);monkeypatch.setattr(prep,'IDENTITY_REFERENCE',reference)
    monkeypatch.setattr(prep,'reviewed_startup',lambda *args:{'/init':{'.':'digest'}})
    source={'code':'reviewed'};monkeypatch.setattr(prep,'source_hashes',lambda:copy.deepcopy(source))
    docker=FakeDocker(metadata)
    scope=prep.inspect_plan('operator',docker=docker,clock=lambda:10)
    docker.calls=[]
    return docker,scope,source


def run(system,**kwargs):
    docker,scope,_=system
    return prep.execute(scope,prep.authorization(scope),docker=docker,clock=lambda:10,**kwargs)


def test_prepare_is_independent_one_shot_and_preserves_history(system,tmp_path):
    docker,scope,_=system;audit=tmp_path/'prior-audit.json';audit.write_bytes(b'unchanged')
    policy_source=Path(life.__file__).read_bytes();policy_before=life.PASSIVE_SCOPE_POLICY_ENABLED
    result=run(system)
    assert result['status']=='PREPARED' and docker.starts==1 and audit.read_bytes()==b'unchanged'
    assert not (locks.LOCK_ROOT/'lifecycle.json').exists()
    operation=json.loads(Path(result['operation_path']).read_text())
    assert operation['kind']==prep.OPERATION and operation['movement_authorized'] is False
    assert [p['role'] for p in operation['attributed_processes']]==['CONTAINER_INIT','READ_ONLY_OBSERVER']
    assert run(system)['status']=='BLOCKED' and docker.starts==1
    # Preparation is independent of the passive policy: it neither activates nor changes it, whatever its value
    # (21/11: written while False; the policy was later promoted by its own protected review).
    assert life.PASSIVE_SCOPE_POLICY_ENABLED is policy_before and Path(life.__file__).read_bytes()==policy_source


@pytest.mark.parametrize('change',['authorization','expired','boot','code','scope_extra','checks'])
def test_invalid_preparation_never_activates(system,change):
    docker,scope,source=system;declaration=prep.authorization(scope)
    if change=='authorization':declaration='wrong'
    elif change=='expired':scope['created_monotonic']=-10000;declaration=prep.authorization(scope)
    elif change=='boot':scope['host_boot_id']='different';declaration=prep.authorization(scope)
    elif change=='code':source['code']='changed'
    elif change=='scope_extra':scope['extra']=True;declaration=prep.authorization(scope)
    else:scope['startup_checks']={};declaration=prep.authorization(scope)
    result=prep.execute(scope,declaration,docker=docker,clock=lambda:10)
    assert result['status']=='BLOCKED' and docker.starts==0
    assert not (locks.LOCK_ROOT/'lifecycle.json').exists()


@pytest.mark.parametrize('change',['image','config','started','unknown','startup'])
def test_changed_environment_blocks_before_claim(system,change):
    docker,_,_=system
    if change=='image':docker.value['container']['Image']='other'
    elif change=='config':docker.value['container']['Config']['Cmd']=['gazebo']
    elif change=='started':docker.value['container']['State']['StartedAt']='changed'
    elif change=='unknown':docker.value['container']['State']['Running']='unknown'
    else:docker.failure='startup'
    assert run(system)['status']=='BLOCKED' and docker.starts==0
    assert not (locks.LOCK_ROOT/'lifecycle.json').exists()


@pytest.mark.parametrize('failure',['start','inventory','foreign'])
def test_uncertainty_retains_global_restriction_without_retry(system,failure):
    docker,scope,_=system
    if failure=='foreign':docker.bad_inventory=True
    else:docker.failure=failure
    result=run(system)
    assert result['status']=='UNCONFIRMED' and docker.starts==1
    assert locks.restriction()['owner_id']==scope['owner_id']
    assert run(system)['status']=='BLOCKED' and docker.starts==1


def test_known_initialization_is_observed_without_retrying_start(system,monkeypatch):
    docker,_,_=system;docker.initializing=True;monkeypatch.setattr(prep.time,'sleep',lambda *_:None)
    assert run(system)['status']=='PREPARED' and docker.starts==1 and docker.calls.count('inventory')==2


def test_existing_reservation_and_mutex_remain_owned(system):
    docker,_,_=system
    locks.reserve(str(uuid4()),'fixture','v3')
    before=(locks.LOCK_ROOT/'v3.json').read_bytes()
    assert run(system)['status']=='BLOCKED' and docker.starts==0
    assert (locks.LOCK_ROOT/'v3.json').read_bytes()==before


def test_other_execution_mutex_blocks_preparation(system):
    docker,_,_=system
    with locks.file_mutex(locks.LOCK_ROOT/'v3.execution.lock'):
        assert run(system)['status']=='BLOCKED' and docker.starts==0


def test_unknown_or_foreign_session_blocks(system,monkeypatch):
    docker,_,_=system
    monkeypatch.setattr(life,'protected_session_state',lambda:{'passive_open':[{'session_id':'foreign'}],'diagnostic':None})
    assert run(system)['status']=='BLOCKED' and docker.starts==0


def test_transport_start_has_exactly_one_bounded_command(monkeypatch):
    calls=[]
    def command(args,**kwargs):calls.append(args);raise subprocess.TimeoutExpired(args,30)
    monkeypatch.setattr(prep.subprocess,'run',command)
    with pytest.raises(subprocess.TimeoutExpired):prep.Docker().start_once('a'*64)
    assert calls==[['docker','start','a'*64]]


def test_read_only_tar_verification_rejects_extra_files_and_symlinks(monkeypatch):
    def archive(extra=False,link=False):
        stream=io.BytesIO()
        with tarfile.open(fileobj=stream,mode='w') as tar:
            entry=tarfile.TarInfo('init');entry.size=3
            if link:entry.type=tarfile.SYMTYPE;entry.linkname='/other';tar.addfile(entry)
            else:tar.addfile(entry,io.BytesIO(b'abc'))
            if extra:
                other=tarfile.TarInfo('extra');other.size=3;tar.addfile(other,io.BytesIO(b'abc'))
        return stream.getvalue()
    docker=prep.Docker();expected={'.':__import__('hashlib').sha256(b'abc').hexdigest()}
    for extra,link in ((False,False),(True,False),(False,True)):
        monkeypatch.setattr(docker,'_run',lambda *a,**k:subprocess.CompletedProcess([],0,archive(extra,link),b''))
        if extra or link:
            with pytest.raises(ValueError):docker.startup('id',{'/init':expected})
        else:assert docker.startup('id',{'/init':expected})==prep.digest({'/init':expected})


def test_activation_excludes_public_lifecycle_and_vehicle_admissions(system,monkeypatch):
    docker,_,_=system;start=docker.start_once
    def guarded(cid):
        assert life.run_lifecycle('start',profile='two_drones')['status']=='BLOCKED'
        with pytest.raises(locks.VehicleBusy):locks.reserve(str(uuid4()),'foreign','v1')
        start(cid)
    monkeypatch.setattr(docker,'start_once',guarded)
    assert run(system)['status']=='PREPARED' and docker.starts==1


def test_restart_during_inventory_is_uncertain_and_keeps_barrier(system,monkeypatch):
    docker,_,_=system;inventory=docker.inventory
    def reboot(cid):
        result=inventory(cid);docker.value['container']['State']['StartedAt']='another-boot';return result
    monkeypatch.setattr(docker,'inventory',reboot)
    assert run(system)['status']=='UNCONFIRMED' and docker.starts==1 and locks.restriction()


def test_inspection_rejects_environment_overrides_before_any_start(system):
    docker,_,_=system;docker.value['container']['Config']['Env'].append('BASH_ENV=/workspace/unreviewed.sh')
    with pytest.raises(ValueError,match='environment override'):
        prep.inspect_plan('operator',docker=docker,clock=lambda:10)
    assert docker.starts==0


def test_boot_or_process_owner_unknown_cannot_confirm_preparation(system,monkeypatch):
    docker,_,_=system;inventory=docker.inventory
    def unknown(cid):
        value=inventory(cid);value['processes'][0]['uid']=1000;return value
    monkeypatch.setattr(docker,'inventory',unknown)
    assert run(system)['status']=='UNCONFIRMED' and docker.starts==1 and locks.restriction()


def test_standard_python_io_and_packaging_metadata_do_not_block_idle_boot(system):
    docker,_,_=system
    docker.value['container']['Config']['Env'].extend(['PYTHONUNBUFFERED=1','PYTHONDONTWRITEBYTECODE=1',
        'PYTHON_PIP_VERSION=25.0.1','PYTHON_SETUPTOOLS_VERSION=65.5.1','PYTHON_GET_PIP_URL=https://bootstrap.pypa.io/get-pip.py'])
    scope=prep.inspect_plan('operator',docker=docker,clock=lambda:10)
    result=prep.execute(scope,prep.authorization(scope),docker=docker,clock=lambda:10)
    assert result['status']=='PREPARED' and docker.starts==1
