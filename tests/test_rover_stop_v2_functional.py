"""Functional STOP V2 checks; only fake Docker and temporary process inventories."""
import ast
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from types import ModuleType, SimpleNamespace

import pytest
from ros2_gazebo.sim.scripts import sim_processes as processes
from tests import test_rover_session_process_revision as base
from tests.test_rover_session_process_revision import shell, world, INIT_TICKS, OWNER, OTHER, row
from tests.test_rover_passive_start_revision import staged
from tests.test_rover_passive_stop_sources import STOP_DOCKER, no_effects
from tests.test_rover_consumer_successor import setup, apply, report, snapshot
from ros2_gazebo.rover_xrce_trace import historical_disposition as d


@pytest.mark.parametrize('descriptor',['','invalid',json.dumps({'nested':['á',1]})])
def test_diagnostic_classification_is_pure_and_compatible(descriptor,tmp_path,monkeypatch):
    p=tmp_path/'123';p.mkdir();(p/'stat').write_text('123 (owned) '+' '.join(['S','10']+['0']*17+['12345']))
    (p/'cmdline').write_bytes(b'ros2\0launch\0');(p/'environ').write_bytes(('TFG_DIAGNOSTIC_AGENT='+descriptor+'\0').encode())
    monkeypatch.setattr(processes,'diagnostic_api',lambda:pytest.fail('No project import from inventory'))
    value=processes.read_process(123,tmp_path)
    try:expected=hashlib.sha256(json.dumps(json.loads(descriptor),sort_keys=True,separators=(',',':')).encode()).hexdigest()
    except ValueError:expected=None
    assert value.diagnostic_selection_sha256==expected and value.identity==(123,12345)


@pytest.mark.parametrize('change',['false','missing','wrong_session','ticks_bool','bad_process','duplicate'])
def test_probe_contract_rejects_invalid_values(change):
    value={'success':True,'session_id':OWNER,'container_init_ticks':INIT_TICKS,'processes':[[10,100]]}
    if change=='false':value['success']=False
    elif change=='missing':del value['processes']
    elif change=='wrong_session':value['session_id']=OTHER
    elif change=='ticks_bool':value['container_init_ticks']=True
    elif change=='bad_process':value['processes']=[[True,100]]
    else:value['processes']=[[10,100],[10,101]]
    with pytest.raises(ValueError):processes.validate_stop_probe_result(value,OWNER)


@pytest.fixture
def response_shell(monkeypatch,request):
    lines=[]
    for line in STOP_DOCKER.splitlines():
        if 'print(json.dumps' in line and "'container_init_ticks'" in line:
            line=' '*8+"print(os.environ['STOP_RESPONSE']);sys.exit(int(os.environ.get('PROBE_RC','0')))"
        lines.append(line)
    monkeypatch.setattr(base,'DOCKER','\n'.join(lines)+'\n')
    return request.getfixturevalue('shell')


@pytest.mark.parametrize('value',[{'success':False,'container_init_ticks':123}, {'container_init_ticks':123}, '{'])
def test_invalid_probe_never_delivers_stop(response_shell,value):
    result,calls=response_shell(action='stop',STOP_RESPONSE=value if isinstance(value,str) else json.dumps(value))
    assert result.returncode!=0
    no_effects(calls)


@pytest.mark.parametrize('change',['extra','tail','source'])
def test_runner_validates_the_complete_captured_ast(staged,change):
    _,directory=staged;data=processes.verify_passive_sources(directory)
    probe=processes.readonly_probe_source('verify_passive_stop',source=data[processes.PASSIVE_START_SOURCES[0]].decode(),profiles=data['gazebo/ros2_gazebo/simulation_profiles.py'].decode())
    if change=='extra':probe+='\nprint("unexpected")\n'
    elif change=='tail':probe=probe.replace('print(json.dumps(m.verify_passive_stop()))','print(json.dumps(m.shutdown()))')
    else:
        tree=ast.parse(probe);node=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='source_code' for t in n.targets));node.value.value+='\n';probe=ast.unparse(tree)
    with pytest.raises(ValueError):processes.passive_stop_runner(directory,probe)


@pytest.mark.parametrize('foreign',[False,True])
def test_real_captured_runner_closes_only_its_session(staged,world,monkeypatch,foreign):
    _,directory=staged;table,sent,_=world;state=processes.STATE
    if foreign:table[20]=row(20,owner=OTHER)
    monkeypatch.setenv('TFG_PASSIVE_SESSION_INIT_TICKS',str(INIT_TICKS))
    tree=ast.parse(processes.passive_stop_runner(directory));namespace={}
    previous={k:sys.modules.get(k) for k in ('tfg_simulation_profiles','tfg_readonly_processes')}
    try:
        exec(compile(ast.Module(body=tree.body[:-5],type_ignores=[]),'<captured-stop>','exec'),namespace)
        m=namespace['m'];m.STATE=state;m.PID_FILE=processes.PID_FILE;m.DIAGNOSTIC_STATE=processes.DIAGNOSTIC_STATE
        inventory=m.passive_stop_inventory
        m.passive_stop_inventory=lambda context,scan=None:inventory(context,scan=scan or (lambda:dict(table)))
        shutdown=m.shutdown;clock=[0.0]
        def send(pid,sig):sent.append((pid,sig));table.pop(10,None);table.pop(11,None)
        m.shutdown=lambda:shutdown(scan=lambda:dict(table),read=table.get,send=send,monotonic=lambda:clock[0],sleep=lambda delay:clock.__setitem__(0,clock[0]+delay))
        with pytest.raises(ImportError):m.__dict__['__builtins__']['__import__']('ros2_gazebo.rover_xrce_trace',fromlist=['selection'])
        body=ast.Module(body=tree.body[-5:],type_ignores=[])
        if foreign:
            with pytest.raises(ValueError):exec(compile(body,'<captured-close>','exec'),namespace)
            assert not sent and state.exists()
        else:
            with pytest.raises(SystemExit) as done:exec(compile(body,'<captured-close>','exec'),namespace)
            assert done.value.code==0 and len(sent)==1 and not state.exists()
    finally:
        for key,value in previous.items():
            if value is None:sys.modules.pop(key,None)
            else:sys.modules[key]=value


def test_preserved_v1_chain_remains_readable_and_upgrades_to_v2(setup,tmp_path,monkeypatch):
    engine,records,current,now=setup;original=snapshot(engine);parent=engine.predecessor_binding()
    template=copy.deepcopy(apply(setup))
    old=copy.deepcopy(template);old['scope'].pop('consumer_revision')
    for name,pair in d.PROCESS_READER_V1_REVISIONS.items():old['scope']['reader_hashes'][name]=pair['to_sha256']
    old['scope']['reader_hashes'][d.SUCCESSOR_PIN]='703343f336d523d5d82f7eab195716abdf2330793d3dd683ec1677d776919505'
    old['scope']['consumer_revision']=d._successor_link(parent,old['scope'])
    assert old['scope']['consumer_revision']['process_reader_transition']['protocol']=='ROVER_PROCESS_READERS_SUCCESSOR_V1'
    old['scope_sha256']=d.digest(old['scope']);old['authorization']=f"AUTHORIZE_DIAGNOSTIC_DISPOSITION {engine.owner} {old['scope_sha256']}"
    for observation in old['application_observations']:observation['resources']['reader_hashes']=copy.deepcopy(old['scope']['reader_hashes'])
    folder=tmp_path/'preserved-v1';folder.mkdir()
    for name,raw in original.items():(folder/name).write_bytes(raw)
    historical=folder/'revisions'/old['scope_sha256'];historical.mkdir(parents=True)
    (historical/'intent.json').write_text(json.dumps(old));(historical/'originals.json').write_text(json.dumps(old['scope']))
    before={p.name:p.read_bytes() for p in historical.iterdir()}
    new=d.OfflineDisposition(folder,owner=engine.owner,clock=lambda:now);new.offline_only=False
    assert new.query()['consumer_successor']==old
    # Replay the original V1 -> V2 source revision exactly. Today's private
    # deployment revision is tested independently; no historical assertion changes.
    from ros2_gazebo.rover_xrce_trace import present_recovery as recovery
    legacy=copy.deepcopy(recovery.reader_hashes())
    for name,pair in d.PROCESS_READER_V2_REVISIONS.items():legacy[name]=pair['to_sha256']
    current['resources']['reader_hashes']=copy.deepcopy(legacy)
    monkeypatch.setattr(recovery,'reader_hashes',lambda:copy.deepcopy(legacy))
    tip,_=new.chain_bindings()
    review=d.dry_run(records,{**current,'consumer_predecessor':tip},now=now)
    assert review['status']=='DRY_RUN_ELIGIBLE',review
    proof=review['scope']['consumer_revision']['process_reader_transition']
    assert proof['protocol']=='ROVER_PROCESS_READERS_SUCCESSOR_V2'
    assert set(proof['reader_revisions'])=={'simulation/ros2_gazebo/scripts/sim_processes.py'}
    assert proof['unchanged_readers']=={'simulation/ros2_gazebo/scripts/start_sim_backend.sh':d.PROCESS_READER_V1_REVISIONS['simulation/ros2_gazebo/scripts/start_sim_backend.sh']['to_sha256']}
    with pytest.raises(ValueError):new.apply_successor(records,lambda:pytest.fail('No old authorization reuse'),scope_sha256=review['scope_sha256'],authorization=old['authorization'])
    result=new.apply_successor(records,lambda:copy.deepcopy(current),scope_sha256=review['scope_sha256'],authorization=f"AUTHORIZE_DIAGNOSTIC_DISPOSITION {engine.owner} {review['scope_sha256']}")
    assert len(new.query()['consumer_chain'])==2 and not result['opening_authorized']
    assert {p.name:p.read_bytes() for p in historical.iterdir()}==before and snapshot(new)==original
