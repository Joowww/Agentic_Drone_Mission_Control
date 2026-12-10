"""Focused demo admission tests. All Docker and protected state are isolated/mocked."""
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest
from ros2_gazebo import rover_demo_target as d,simulation_lifecycle as life,recovery_environment as prep
from ros2_gazebo import rover_sitl_trial_policy as trial


@pytest.fixture
def case(tmp_path,monkeypatch):
    # Demo admission mechanics are tested with the passive policy explicitly promoted (a reviewed True); the
    # shipped closed state is tested on its own (test_rover_policy_closed_blocks_routes).
    monkeypatch.setattr(life,'PASSIVE_SCOPE_POLICY_ENABLED',True)
    locks=tmp_path/'generated/vehicle_locks';locks.mkdir(parents=True)
    (tmp_path/'generated/simulation_lifecycle').mkdir()
    monkeypatch.setattr(life.locks,'LOCK_ROOT',locks)
    monkeypatch.setattr(d,'EVIDENCE',tmp_path/'evidence')
    monkeypatch.setattr(prep,'_admission',lambda:'protected-state')
    monkeypatch.setattr(d,'files',lambda:{'proposal_sha256':'fixed','sources':{}})
    monkeypatch.setattr(d,'configuration',lambda:{'reviewed':'fixed'})
    calls=[]
    def cli(args,timeout=10):
        calls.append(args)
        if args[:2] in (['ps','-a'],['network','ls']):return ''
        if args[:2]==['image','inspect']:return '[{"Id":"'+d.IMAGE+'"}]'
        if args[:2]==['inspect','--type']:return '[{"HostConfig":{"Tmpfs":{"/tmp/tfg_diagnostic_agents":"rw,exec,nosuid,nodev,size=64m,mode=0700"}}}]'
        if args[0]=='compose':return ''
        pytest.fail('Unexpected Docker call: '+str(args))
    monkeypatch.setattr(d,'cli',cli)
    identity={'container_id':'exact-id','name':'/'+d.NAME,'image_id':d.IMAGE,
              'created_at':'generation-1','state':{'Status':'created','Running':False,'Pid':0}}
    monkeypatch.setattr(d,'metadata',lambda:copy.deepcopy(identity))
    return calls,identity


def execute(request):
    return life.run_lifecycle(request['scope']['action'],gui=False,profile='rover_only',
                             target_container=d.NAME,demo_scope=request['scope'],
                             demo_authorization=request['required_authorization'])


def test_exact_demo_creation_is_admitted_by_existing_consumer(case):
    calls,_=case;r=d.prepare('create')
    before=list(calls)
    assert r['scope']['movement_authorized'] is False
    assert not any(x[0]=='compose' for x in before)
    result=execute(r)
    assert result['status']=='CREATED'
    assert sum(x[0]=='compose' for x in calls)==1
    assert life.locks.restriction() is None


@pytest.mark.parametrize('destination',['unknown','tfg-rover-demo-20261125','tcp://remote',''])
def test_other_destinations_rejected_without_transport(case,destination):
    calls,_=case
    result=life.run_lifecycle('start',gui=False,profile='rover_only',target_container=destination)
    assert result['status']=='BLOCKED' and calls==[]


def test_original_explicit_destination_retains_default_behavior(case):
    a=life.run_lifecycle('invalid-action')
    b=life.run_lifecycle('invalid-action',target_container='tfg-ardupilot-gazebo')
    assert a==b and a['status']=='ERROR'


def test_demo_authorization_cannot_target_original(case):
    calls,_=case
    r=life.run_lifecycle('start',target_container='tfg-ardupilot-gazebo',demo_scope={})
    assert r['status']=='BLOCKED' and calls==[]


@pytest.mark.parametrize('bad',['missing','wrong','expired','scope_changed','global_reservation','policy','generation'])
def test_permission_scope_generation_and_global_policy_are_required(case,monkeypatch,bad):
    calls,identity=case;r=d.prepare('start' if bad=='generation' else 'create')
    calls.clear()
    if bad=='missing':r['required_authorization']=None
    elif bad=='wrong':r['required_authorization']='approved'
    elif bad=='expired':
        r['scope']['issued_monotonic']-=d.TTL+1;r['required_authorization']=d.authorization(r['scope'])
    elif bad=='scope_changed':r['scope']['max_duration_s']=301
    elif bad=='generation':identity['created_at']='different-generation'
    elif bad=='policy':monkeypatch.setattr(trial,'SITL_TRIAL_POLICY_ENABLED',True)
    else:monkeypatch.setattr(prep,'_admission',lambda:'different-reservation')
    result=execute(r)
    assert result['status']=='BLOCKED'
    assert not any(x[0] in ('compose','start','stop') for x in calls)
    assert not (life.locks.LOCK_ROOT/'lifecycle.json').exists()


def test_passive_start_does_not_accept_movement_or_mixed_scope(case):
    calls,_=case
    r=life.run_lifecycle('start',gui=False,profile='rover_only',target_container=d.NAME,
                         passive_scope={'move':True})
    assert r['status']=='BLOCKED' and calls==[]


def test_production_policies_remain_closed():
    from ros2_gazebo import rover_ground_executor as ground
    assert (life.PASSIVE_SCOPE_POLICY_ENABLED,trial.SITL_TRIAL_POLICY_ENABLED,
            ground.OPERATIONAL_ROVER_ENABLED)==(False,False,False)


def test_demo_operations_refuse_while_the_passive_policy_is_closed():
    with pytest.raises(life.locks.VehicleBusy, match='True/False/False'):
        d.policies()


@pytest.mark.parametrize('change',[None,'image','devices','domain','foreign_network','generation'])
def test_live_metadata_rejects_isolation_and_identity_drift(monkeypatch,change):
    import json
    value={'Id':'a'*64,'Name':'/'+d.NAME,'Image':d.IMAGE,'Created':'same-generation',
           'Path':'/bin/sleep','Args':['infinity'],'State':{'Status':'created','Running':False,'Pid':0},
           'Config':{'Labels':{'com.docker.compose.project':d.NAME,'com.docker.compose.service':'rover'},
                     'Env':['ROS_DOMAIN_ID=87','ROS_LOCALHOST_ONLY=1','GZ_PARTITION='+d.NAME,'GZ_IP=127.0.0.1']},
           'HostConfig':{'ReadonlyRootfs':True,'Privileged':False,'NetworkMode':d.NAME,
                         'RestartPolicy':{'Name':'no'},'CapDrop':['ALL'],'SecurityOpt':['no-new-privileges:true']},
           'NetworkSettings':{'Networks':{d.NAME:{}}},
           'Mounts':[{'Type':'bind','Destination':dst,'Source':str(src),'RW':rw}
                     for dst,src,rw in [('/root/ardu_ws',d.WORKSPACE,False),('/demo/config',d.FOLDER,False),('/evidence',d.EVIDENCE,True)]]}
    if change=='image':value['Image']='sha256:'+'b'*64
    elif change=='devices':value['HostConfig']['Devices']=[{'PathOnHost':'/dev/ttyUSB0'}]
    elif change=='domain':value['Config']['Env'][0]='ROS_DOMAIN_ID=0'
    elif change=='foreign_network':value['NetworkSettings']['Networks']['another']={}
    calls=[]
    def cli(args,timeout=10):
        calls.append(args)
        if args[0]=='inspect':
            v=copy.deepcopy(value)
            if change=='generation' and sum(a[0]=='inspect' for a in calls)>1:v['Created']='changed'
            return json.dumps([v])
        if args[:2]==['network','inspect']:
            return json.dumps([{'Id':'network-id','Name':d.NAME,'Internal':True,'Driver':'bridge','Containers':{}}])
        if args[0]=='info':return '"engine-id"'
        pytest.fail('Unexpected Docker operation')
    monkeypatch.setattr(d,'cli',cli)
    if change is None:assert d.metadata()['container_id']=='a'*64
    else:
        with pytest.raises(life.locks.VehicleBusy):d.metadata()



def test_partial_creation_retains_global_uncertainty(case,monkeypatch):
    calls,_=case;r=d.prepare('create')
    before=d.cli
    def fail(args,timeout=10):
        if args[0]=='compose':raise life.locks.VehicleBusy('creation response lost')
        return before(args,timeout)
    monkeypatch.setattr(d,'cli',fail)
    result=execute(r)
    assert result['status']=='UNCONFIRMED'
    assert life.locks.restriction()['target']==d.NAME
    assert life.locks.restriction()['state']=='UNCONFIRMED'
