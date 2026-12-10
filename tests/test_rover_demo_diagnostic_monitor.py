"""Offline synthetic process/maps tests; no live provenance or simulation claims."""
import copy,importlib.util,json
from pathlib import Path
from types import SimpleNamespace
import pytest
from ros2_gazebo import rover_demo_target as target


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


@pytest.fixture
def monitor_case(tmp_path,monkeypatch):
    module=load('ros2_gazebo.rover_xrce_trace.demo_monitor_test',target.FOLDER/'diagnostic_helpers/monitor.py')
    prefix=tmp_path/'overlay';binary=prefix/'lib/micro_ros_agent/micro_ros_agent';binary.parent.mkdir(parents=True);binary.write_bytes(b'\x7fELF\x02\x01')
    root={'pid':10,'ppid':1,'start_ticks':10,'boot_id':'synthetic-boot'}
    agent={'pid':20,'ppid':10,'start_ticks':20,'boot_id':'synthetic-boot','executable':str(binary),
        'argv':[str(binary),'udp4','--middleware','dds','--verbose','4','--port','2019','--ros-args','-r','__node:=micro_ros_agent','-r','__ns:=/rover1']}
    value={'prefix':str(prefix),'manifest':{'library_sha256':'a'*64}}
    checked=[];monkeypatch.setattr(module,'verify_overlay',lambda v:checked.append(v))
    reader=lambda pid:copy.deepcopy(agent if pid==20 else root)
    maps=lambda pid:'0-1 r-xp 00000000 00:00 0 '+str(prefix/'lib/libmicroxrcedds_agent.so.2.4')
    return module,value,root,agent,reader,maps,checked


def test_demo_accepts_exact_rover_namespace_and_rechecks_incarnation(monitor_case):
    module,value,root,agent,reader,maps,checked=monitor_case
    result=module.verify_agent(value,root,[agent],process_reader=reader,maps_reader=maps)
    assert result['pid']==20 and result['start_ticks']==20 and checked==[value]
    assert result['mapped_native_library']==str(Path(value['prefix'])/'lib/libmicroxrcedds_agent.so.2.4')


@pytest.mark.parametrize('bad',['drone','other','duplicate_namespace','port','library','generation'])
def test_demo_stays_strict_for_other_namespace_or_identity(monitor_case,bad):
    module,value,root,agent,reader,maps,checked=monitor_case
    if bad=='drone':agent['argv'][-1]='__ns:=/drone1'
    elif bad=='other':agent['argv'][-1]='__ns:=/other'
    elif bad=='duplicate_namespace':agent['argv']+=['-r','__ns:=/rover1']
    elif bad=='port':agent['argv'][agent['argv'].index('--port')+1]='2029'
    elif bad=='library':maps=lambda pid:'0-1 r-xp 00000000 00:00 0 /wrong/libmicroxrcedds_agent.so.2.4'
    else:
        original=reader
        reader=lambda pid:{**original(pid),'start_ticks':999} if pid==20 else original(pid)
    with pytest.raises(ValueError):module.verify_agent(value,root,[agent],process_reader=reader,maps_reader=maps)


def test_original_monitor_contract_is_unchanged(monitor_case,monkeypatch):
    from ros2_gazebo.rover_xrce_trace import monitor as original
    _,value,root,agent,reader,maps,checked=monitor_case
    with pytest.raises(ValueError,match='namespace'):original.verify_agent(value,root,[agent],process_reader=reader,maps_reader=maps)


@pytest.mark.parametrize('state',['no_ready','wrong_owner','partial','ready'])
def test_readiness_requires_real_ready_marker_and_same_session_model(tmp_path,state):
    module=load('demo_capture_readiness_test',target.FOLDER/'diagnostic_capture.py');owner='11111111-1111-4111-8111-111111111111'
    text='' if state=='no_ready' else 'AP: ArduPilot Ready\n'
    if state=='partial':text+='TFG_MODEL_TRACE {"event":"configured"'
    else:text+='TFG_MODEL_TRACE '+json.dumps({'event':'configured','lifecycle_id':'other' if state=='wrong_owner' else owner})
    (tmp_path/'launch.log').write_text(text)
    assert module.launch_ready(tmp_path,owner)==(state=='ready')


def test_monitor_opens_only_after_ready_without_promoting_values(tmp_path,monkeypatch):
    module=load('demo_capture_order_test',target.FOLDER/'diagnostic_capture.py')
    prefix=tmp_path/'prefix';(prefix/'capture').mkdir(parents=True)
    (prefix/'capture/monitor.json').write_text(json.dumps({'phase':'OBSERVING','errors':[],
        'identity_bridge':{'verified_overlay_library':True},'model_source':{'verified_overlay_library':True}}))
    runtime=tmp_path/'runtime';runtime.mkdir()
    monkeypatch.setenv('TFG_DEMO_RUNTIME',str(runtime));monkeypatch.setenv('TFG_DEMO_DIAGNOSTIC_PREFIX',str(prefix));monkeypatch.setenv('TFG_DEMO_SESSION','fixture')
    events=[];answers=iter([False,True])
    def ready(*args):
        result=next(answers);events.append(('ready',result));return result
    monkeypatch.setattr(module,'launch_ready',ready);monkeypatch.setattr(module.time,'sleep',lambda n:None)
    def popen(args,**kwargs):
        events.append(('process',Path(args[1]).name if args[0]==module.sys.executable else Path(args[0]).name))
        if args[0]!=module.sys.executable:assert args[-1]=='--rpc-metadata'
        return SimpleNamespace(wait=lambda **kw:0,stdin=SimpleNamespace(close=lambda:None))
    monkeypatch.setattr(module.subprocess,'Popen',popen)
    module.capture()
    assert events[:3]==[('ready',False),('ready',True),('process','monitor.py')]
    report=json.loads((runtime/'diagnostic-result.json').read_text())
    assert report['status']=='INCOMPLETE' and report['eligible_for_motion_admission'] is False


def test_diagnostic_completion_closes_only_its_owner_without_promoting_authority(tmp_path,monkeypatch):
    monkeypatch.setattr(target,'EVIDENCE',tmp_path)
    owner='fixture-owner';folder=tmp_path/'runtime'/owner;folder.mkdir(parents=True)
    (folder/'diagnostic-result.json').write_text(json.dumps({'status':'INCOMPLETE','eligible_for_motion_admission':False}))
    waits=[]
    process=SimpleNamespace(poll=lambda:None,wait=lambda **kwargs:waits.append(kwargs))
    target.wait_passive_capture(process,{'owner_id':owner,'diagnostic_sha256':'bound'},1.)
    assert waits==[]


def test_process_evidence_marks_changed_generation_without_accrediting(tmp_path,monkeypatch):
    module=load('demo_capture_process_state_test',target.FOLDER/'diagnostic_capture.py')
    module.process_snapshot(tmp_path,{'agent':{'pid':module.os.getpid(),'start_ticks':-1}},'fixture')
    row=json.loads((tmp_path/'diagnostic-processes-fixture.json').read_text())
    assert row['processes'][0]['generation_matches'] is False
    assert row['eligible_for_motion_admission'] is False


@pytest.mark.parametrize('case',['foreign_owner','partial_json','eligible_true','non_diagnostic'])
def test_early_close_never_uses_other_or_nonterminal_diagnostic(tmp_path,monkeypatch,case):
    monkeypatch.setattr(target,'EVIDENCE',tmp_path)
    owner='current';folder=tmp_path/'runtime'/('foreign' if case=='foreign_owner' else owner);folder.mkdir(parents=True)
    report={'status':'INCOMPLETE','eligible_for_motion_admission':case=='eligible_true'}
    (folder/'diagnostic-result.json').write_text('{' if case=='partial_json' else json.dumps(report))
    polls=iter([None,0]);waits=[]
    process=SimpleNamespace(poll=lambda:next(polls),wait=lambda **kwargs:waits.append(kwargs))
    scope={'owner_id':owner}
    if case!='non_diagnostic':scope['diagnostic_sha256']='bound'
    target.wait_passive_capture(process,scope,1.)
    assert len(waits)==1
