"""Synthetic state-machine fixtures only. No Docker, ROS or parameter operations."""
import copy,time,json
from pathlib import Path
import pytest
from ros2_gazebo import rover_guid_timeout as g

@pytest.fixture
def transaction(tmp_path,monkeypatch):
    sid='11111111-1111-4111-8111-111111111111'
    scope={'parameter_contract':copy.deepcopy(g.CONTRACT),'target':g.target.NAME,'action':'start','operator_id':'joelm','owner_id':sid,'host_boot_id':'fixture'}
    runtime=tmp_path/'host-transcripts'/sid
    monkeypatch.setattr(g.target,'EVIDENCE',tmp_path)
    monkeypatch.setattr(g,'fence',lambda *args:None)
    monkeypatch.setattr(g,'require_current',lambda *args,**kwargs:None)
    monkeypatch.setattr(g,'active_execution_identity',lambda *args:{})
    state={'value':3.,'calls':[],'failure':None}
    class Native:
        def __init__(self,*args):pass
        def read(self):
            state['calls'].append('read')
            if state['failure']=='wrong_readback' and state['calls'].count('read')==2:return 4.
            return state['value']
        def set2(self):
            state['calls'].append('set2');state['value']=2.
            if state['failure']=='lost_ack':raise g.RoverControlError('synthetic ACK lost')
        def restore3(self):
            state['calls'].append('restore3')
            if state['failure']=='restore_failed':raise g.RoverControlError('synthetic restoration failure')
            state['value']=3.
    monkeypatch.setattr(g,'_NativeTransport',Native)
    kwargs={'binding':{},'environment':{},'writer':{},'live_facts':lambda:{'session_id':sid,'armed':False,'speed_mps':0.,'observed_monotonic':time.monotonic()},'verify_limits':lambda:True}
    return scope,state,kwargs,runtime

def run(case):
    scope,state,kwargs,runtime=case
    return g.run(scope,{'container_boot_id':'fixture'},g.declarations(scope),**kwargs)

def test_exact_sequence_restores_before_return_and_never_authorizes_motion(transaction):
    result=run(transaction);_,state,_,_=transaction
    assert result['status']=='VERIFIED_TEMPORARY_CHANGE' and result['restored'] is True
    assert state['calls']==['read','set2','read','read','restore3','read']
    assert state['value']==3. and result['movement_authorized'] is False

@pytest.mark.parametrize('failure',['lost_ack','wrong_readback'])
def test_failed_or_uncertain_write_still_restores(transaction,failure):
    transaction[1]['failure']=failure
    result=run(transaction)
    assert result['status']=='FAILED' and result['restored'] is True and transaction[1]['value']==3.

def test_limits_failure_restores_without_allowing_arm(transaction):
    transaction[2]['verify_limits']=lambda:False
    result=run(transaction)
    assert result['status']=='FAILED' and result['restored'] is True

def test_wrong_initial_value_makes_no_write(transaction):
    transaction[1]['value']=4.
    result=run(transaction)
    assert result['status']=='FAILED' and transaction[1]['calls']==['read']

@pytest.mark.parametrize('role',['change','restore'])
def test_each_separate_permission_is_mandatory(transaction,role):
    scope,state,kwargs,_=transaction;approved=g.declarations(scope);approved.pop(role)
    with pytest.raises(g.RoverControlError):g.run(scope,{'container_boot_id':'fixture'},approved,**kwargs)
    assert state['calls']==[]

def test_restoration_failure_is_incident_and_blocks_execution(transaction):
    transaction[1]['failure']='restore_failed'
    with pytest.raises(g.RestorationUnverified):run(transaction)
    report=json.loads((transaction[3]/'guid-timeout-result.json').read_text())
    assert report['status']=='RESTORATION_UNVERIFIED' and report['movement_authorized'] is False

@pytest.mark.parametrize('change',[{'armed':True},{'speed_mps':.03},{'session_id':'foreign'},{'observed_monotonic':0.}])
def test_stale_foreign_or_not_stationary_never_writes(transaction,change):
    sid=transaction[0]['owner_id'];transaction[2]['live_facts']=lambda:{'session_id':sid,'armed':False,'speed_mps':0.,'observed_monotonic':time.monotonic(),**change}
    with pytest.raises(g.RoverControlError):run(transaction)
    assert transaction[1]['calls']==[]

def test_wrong_binding_is_rejected_before_any_transport(transaction,monkeypatch):
    def reject(*args,**kwargs):raise g.RoverControlError('foreign binding')
    monkeypatch.setattr(g,'require_current',reject)
    with pytest.raises(g.RoverControlError):run(transaction)
    assert transaction[1]['calls']==[]

@pytest.mark.parametrize('field,value',[('target','other'),('action','create'),('parameter_contract',{})])
def test_permission_cannot_be_reused_for_other_target_or_operation(transaction,field,value):
    scope=copy.deepcopy(transaction[0]);scope[field]=value
    with pytest.raises(g.RoverControlError):g.declarations(scope)


@pytest.mark.parametrize('bad',[None,'closed','generation','target','policy','expired','code','boot'])
def test_real_fence_rejects_wrong_lifecycle_target_or_generation(monkeypatch,bad):
    from datetime import datetime,timedelta,timezone
    identity={'container_id':'demo','image_id':g.target.IMAGE,'name':'/'+g.target.NAME,'state':{'Running':True,'Pid':42},'generation':'one'}
    scope={'owner_id':'fixture','host_boot_id':'boot','expires_at_utc':(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),'snapshot':{'binding':{'code':'same'},'identity':{'container_id':'demo'}}}
    guard={'kind':'SIMULATION_LIFECYCLE','state':'EXECUTING','target':g.target.NAME,'scope':scope,'owner_id':'fixture','process':{'boot_id':'boot'},'runtime_identity':identity,'started_monotonic':time.monotonic()}
    monkeypatch.setattr(g.target,'policies',lambda:None)
    monkeypatch.setattr(g.target,'files',lambda:{'code':'same'})
    monkeypatch.setattr(g.target.life.locks,'process_identity',lambda:{'boot_id':'boot'})
    monkeypatch.setattr(g.target.life.locks,'infrastructure_restriction',lambda:guard)
    actual=copy.deepcopy(identity);monkeypatch.setattr(g.target,'metadata',lambda:actual)
    if bad=='closed':guard['state']='FINISHED'
    elif bad=='generation':actual['generation']='two'
    elif bad=='target':identity['name']='/tfg-ardupilot-gazebo'
    elif bad=='expired':scope['expires_at_utc']='2020-01-01T00:00:00+00:00'
    elif bad=='code':monkeypatch.setattr(g.target,'files',lambda:{'code':'changed'})
    elif bad=='boot':scope['host_boot_id']='other'
    elif bad=='policy':
        def reject():raise g.RoverControlError('policy mismatch')
        monkeypatch.setattr(g.target,'policies',reject)
    if bad:
        with pytest.raises(g.RoverControlError):g.fence(scope,identity)
    else:g.fence(scope,identity)


def test_environment_cannot_substitute_another_runtime(transaction):
    transaction[2]['environment']={'foreign':'runtime'}
    with pytest.raises(g.RoverControlError,match='environment differs'):run(transaction)
    assert transaction[1]['calls']==[]


@pytest.fixture
def evidence_case(tmp_path,monkeypatch):
    monkeypatch.setattr(g.target,'EVIDENCE',tmp_path)
    scope={'owner_id':'22222222-2222-4222-8222-222222222222','purpose':'synthetic offline path test'}
    return tmp_path,scope

def test_private_evidence_roundtrip_hash_and_runtime_untouched(evidence_case):
    import os,hashlib,stat
    root,scope=evidence_case;runtime=root/'runtime';runtime.mkdir(mode=0o755)
    before=runtime.stat();store=g.EvidenceStore(scope)
    payload={'session_id':scope['owner_id'],'synthetic':True,'records':[]}
    digest=store.write('guid-timeout-transcript.json',payload)
    path=store.path/'guid-timeout-transcript.json'
    assert json.loads(path.read_text())==payload and hashlib.sha256(path.read_bytes()).hexdigest()==digest
    assert stat.S_IMODE(store.path.stat().st_mode)==0o700
    assert stat.S_IMODE(path.stat().st_mode)==0o600 and path.stat().st_uid==os.geteuid()
    assert runtime.stat()==before and not list(runtime.iterdir())
    assert json.loads((store.path/'session.json').read_text())['runtime_path']==str(runtime/scope['owner_id'])
    assert g.EvidenceStore(scope).path==store.path # remains discoverable after close/reopen

@pytest.mark.parametrize('location',['root','session','file'])
def test_symlink_evidence_is_rejected(evidence_case,location):
    root,scope=evidence_case;outside=root/'outside';outside.mkdir()
    if location=='root':(root/'host-transcripts').symlink_to(outside,target_is_directory=True)
    elif location=='session':
        parent=root/'host-transcripts';parent.mkdir(mode=0o700)
        (parent/scope['owner_id']).symlink_to(outside,target_is_directory=True)
    else:
        store=g.EvidenceStore(scope);(store.path/'guid-timeout-result.json').symlink_to(outside/'target')
    with pytest.raises((OSError,g.RoverControlError)):
        store=g.EvidenceStore(scope);store.write('guid-timeout-result.json',{})
    assert not list(outside.iterdir())

def test_rejects_nonprivate_directory(evidence_case):
    root,scope=evidence_case;(root/'host-transcripts').mkdir(mode=0o755)
    with pytest.raises(g.RoverControlError):g.EvidenceStore(scope)

def test_rejects_other_session_scope(evidence_case):
    root,scope=evidence_case;g.EvidenceStore(scope)
    with pytest.raises(g.RoverControlError,match='another scope'):g.EvidenceStore({**scope,'purpose':'different'})

def test_rejects_insufficient_disk_space(evidence_case,monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(g.os,'fstatvfs',lambda fd:SimpleNamespace(f_bavail=1,f_frsize=4096))
    with pytest.raises(g.RoverControlError,match='space'):g.EvidenceStore(evidence_case[1])

def test_rejects_hardlinked_evidence(evidence_case):
    import os
    _,scope=evidence_case;store=g.EvidenceStore(scope);store.write('guid-timeout-result.json',{})
    os.link(store.path/'guid-timeout-result.json',store.path/'alias')
    with pytest.raises(g.RoverControlError):store.write('guid-timeout-result.json',{})
