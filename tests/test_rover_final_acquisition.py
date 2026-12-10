"""Final 3 s window: fake Docker and explicitly isolated temporary records."""
import copy
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from ros2_gazebo import reconciliation_environment as environment,vehicle_execution_lock as locks
from ros2_gazebo.rover_xrce_trace import historical_disposition as h,present_recovery as recovery
from tests.test_rover_consumer_successor import setup


@pytest.fixture
def acquisition(setup,tmp_path,monkeypatch):
    engine,records,template,now=setup
    # Explicit isolation, independent of the global autouse fixture. Every write
    # in this fixture and in the consumer is constrained below this pytest path.
    monkeypatch.setattr(locks,'LOCK_ROOT',tmp_path/'sandbox'/'generated'/'vehicle_locks')
    root=locks.LOCK_ROOT.parent
    assert root.resolve().is_relative_to(tmp_path.resolve())
    assert engine.root.resolve().is_relative_to(tmp_path.resolve())
    saved_records=copy.deepcopy(records)
    locks.LOCK_ROOT.mkdir(parents=True,exist_ok=True)
    for name in ('v1.execution.lock','registry.lock'):(locks.LOCK_ROOT/name).touch()
    engine.lock_root=locks.LOCK_ROOT
    owner=records['target']['descriptor']['lifecycle_id'];closed=records['target']['closed_by']
    paths={root/'diagnostic_agent_session.json':records['target'],
        root/'simulation_lifecycle'/owner/'rover_environment_reference.json':records['environment_reference'],
        root/'simulation_lifecycle'/owner/'operation.json':records['start_operation'],
        root/'simulation_lifecycle'/closed/'operation.json':records['stop_operation']}
    for path,value in paths.items():
        assert path.resolve().is_relative_to(tmp_path.resolve())
        path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))
    clock=[template['observed_monotonic']];engine.clock=lambda:clock[0]
    monkeypatch.setattr(h.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(h,'ProjectDisposition',lambda *_:engine)
    query=engine.query
    config={'preparation_s':8.,'inventory_s':0.3,'mutation':None,'query_count':0,'inventories':0}
    def prepared_query():
        config['query_count']+=1;clock[0]+=config['preparation_s']
        if config['mutation']=='prepare_failure':raise ValueError('Invalid historical preparation')
        if config['mutation']=='prepare_interrupt':raise KeyboardInterrupt()
        return query()
    monkeypatch.setattr(engine,'query',prepared_query)
    boot=template['host_boot_id'];domain=copy.deepcopy(template['host_acquisition']['clock_context'])
    ctx=template['resources']['context'];real_path=h.Path;real_readlink=h.os.readlink
    class Boot:
        def read_text(self):return boot
    def path(value):
        if str(value)=='/proc':return SimpleNamespace(iterdir=lambda:[])
        if str(value)=='/proc/sys/kernel/random/boot_id':return Boot()
        return real_path(value)
    monkeypatch.setattr(h,'Path',path)
    monkeypatch.setattr(h.os,'readlink',lambda value,*a,**kw:domain['time_namespace'] if str(value)=='/proc/self/ns/time' else real_readlink(value,*a,**kw))
    initial=copy.deepcopy(records['environment'])
    def inspect(*,final=False):
        value=copy.deepcopy(initial);value['status']='ACTIVE';clock[0]+=0.1 if final else 4.
        if final and config['mutation']=='identity':value['state']['StartedAt']='2026-11-22T00:00:00Z'
        return value
    monkeypatch.setattr(environment,'inspect_review_environment',inspect)
    generation={'boot_id':boot,'init_ticks':55,'pid_namespace':ctx['pid_namespace']}
    def docker(argv,**kwargs):
        assert argv[:2]==['docker','exec']
        if '-i' not in argv:return SimpleNamespace(returncode=0,stdout=json.dumps(generation),stderr='')
        config['inventories']+=1
        payload=json.loads(kwargs['input']);assert payload['final_acquisition'] is True
        clock[0]+=config['inventory_s']
        inventory={'boot_id':boot,'owned':[],'ambiguous':[],'agents':[],
            'container_init_ticks':56 if config['mutation']=='generation' else 55,
            'state_files':{'/tmp/tfg_demo.diagnostic.json':json.dumps({**saved_records['target']['descriptor'],
                'status':'BLOCKED','source_association_verified':False,'movement_authorized':False})},
            'files':{},'resources':copy.deepcopy(template['resources'])}
        inventory['resources']['reader_hashes']=recovery.reader_hashes()
        inventory['query_context_before']={k:ctx[k] for k in ('boot_id','net_namespace','pid_namespace','time_namespace')}
        inventory['query_context_after']=copy.deepcopy(inventory['query_context_before'])
        prefix=saved_records['target']['descriptor']['prefix']
        for key,name in [('selection','selection.json'),('launch','launch.json'),('monitor','capture/monitor.json')]:
            inventory['files'][prefix+'/'+name]=json.dumps(saved_records[key])
        if config['mutation']=='record':
            target=root/'diagnostic_agent_session.json';target.write_bytes(target.read_bytes()+b' ')
        if config['mutation']=='audit':
            target=engine.root/'intent.json';target.write_bytes(target.read_bytes()+b' ')
        if config['mutation']=='source':
            changed=recovery.reader_hashes();changed['gazebo/ros2_gazebo/rover_xrce_trace/present_recovery.py']='f'*64
            monkeypatch.setattr(recovery,'reader_hashes',lambda:copy.deepcopy(changed))
        if config['mutation']=='process':inventory['owned']=[{'pid':123,'start_ticks':456}]
        return SimpleNamespace(returncode=0,stdout=json.dumps(inventory),stderr='')
    monkeypatch.setattr(subprocess,'run',docker)
    monkeypatch.setattr(h,'_final_environment_metadata',lambda boot:environment.inspect_review_environment(final=True))
    def read_current():
        fresh,current=h.current_records(present=True);records.clear();records.update(fresh);return current
    return engine,records,config,clock,read_current


def test_slow_preparation_cannot_supply_old_inventory_and_final_commit_is_fresh(acquisition):
    engine,records,config,_,reader=acquisition
    parent=engine.chain_bindings()[0];current=reader()
    report=h.dry_run(records,{**current,'consumer_predecessor':parent},clock=engine.clock)
    assert report['status']=='DRY_RUN_ELIGIBLE',report.get('reason')
    assert current['preparation']['finished_monotonic']<=current['host_acquisition']['started_monotonic']
    assert current['host_acquisition']['basis']==recovery.FINAL_HOST_WINDOW
    assert report['current_review']['host_window_s']<1 and config['inventories']==1
    result=engine.apply_successor(records,reader,scope_sha256=report['scope_sha256'],
        authorization=f'AUTHORIZE_DIAGNOSTIC_DISPOSITION {engine.owner} {report["scope_sha256"]}')
    assert result['status']=='DISPOSED_DIAGNOSTICALLY_INCOMPLETE'
    assert config['inventories']==3 # never reuse a preparation/previous sample
    assert len(result['application_observations'])==2
    assert result['application_observations'][-1]['commit_window_s']<1


@pytest.mark.parametrize('mutation',['identity','generation','record','audit','source','process','prepare_failure','prepare_interrupt'])
def test_no_persistence_on_lost_continuity_or_uncertainty(acquisition,mutation):
    engine,records,config,_,reader=acquisition
    parent=engine.chain_bindings()[0];current=reader()
    baseline=h.dry_run(records,{**current,'consumer_predecessor':parent},clock=engine.clock)
    assert baseline['status']=='DRY_RUN_ELIGIBLE'
    originals={p.name:p.read_bytes() for p in engine.root.iterdir() if p.is_file()}
    prior_inventories=config['inventories']
    config['mutation']=mutation
    with pytest.raises((ValueError,KeyboardInterrupt)):
        engine.apply_successor(records,reader,scope_sha256=baseline['scope_sha256'],
            authorization=f'AUTHORIZE_DIAGNOSTIC_DISPOSITION {engine.owner} '+baseline['scope_sha256'])
    assert not (engine.root/'revisions').exists()
    if mutation=='audit':originals['intent.json']+=b' '
    assert {p.name:p.read_bytes() for p in engine.root.iterdir() if p.is_file()}==originals
    if mutation.startswith('prepare_'):assert config['inventories']==prior_inventories


def test_final_inventory_over_three_seconds_is_not_retimed(acquisition):
    engine,records,config,_,reader=acquisition;config['inventory_s']=3.01
    parent=engine.chain_bindings()[0];current=reader()
    report=h.dry_run(records,{**current,'consumer_predecessor':parent},clock=engine.clock)
    assert report['status']=='BLOCKED' and report['conditions']['fresh_observation'] is False
    assert report['current_review']['host_window_s']>3 and config['inventories']==1
    assert not (engine.root/'revisions').exists()


def test_expiration_after_validation_but_before_write_is_rejected(acquisition):
    engine,records,_,_,reader=acquisition;parent=engine.chain_bindings()[0];current=reader()
    report=h.dry_run(records,{**current,'consumer_predecessor':parent},clock=engine.clock)
    assert report['status']=='DRY_RUN_ELIGIBLE'
    with pytest.raises(ValueError,match='expired'):
        h._guard_final_commit(current,report,lambda:current['observed_monotonic']+3.01)
    assert not (engine.root/'revisions').exists()


def test_previous_authorization_cannot_authorize_new_acquisition_basis(acquisition):
    engine,records,_,_,reader=acquisition;parent=engine.chain_bindings()[0];current=reader()
    report=h.dry_run(records,{**current,'consumer_predecessor':parent},clock=engine.clock)
    assert report['status']=='DRY_RUN_ELIGIBLE'
    old='AUTHORIZE_DIAGNOSTIC_DISPOSITION '+engine.owner+' '+'a'*64
    with pytest.raises(ValueError,match='Exact new successor'):
        engine.apply_successor(records,lambda:pytest.fail('old declaration must not collect or write'),
            scope_sha256=report['scope_sha256'],authorization=old)
    assert not (engine.root/'revisions').exists()


def test_old_scope_and_matching_old_declaration_cannot_be_applied(acquisition):
    engine,records,_,_,reader=acquisition
    old='beec9d5bee145b3f179478fbbb4ea73c163a495baaf3628ea3dc2337cd3e7b4b'
    with pytest.raises(ValueError,match='scope changed'):
        engine.apply_successor(records,reader,scope_sha256=old,
            authorization=f'AUTHORIZE_DIAGNOSTIC_DISPOSITION {engine.owner} {old}')
    assert not (engine.root/'revisions').exists()


def test_existing_mutex_blocks_before_preparation_or_inventory(acquisition):
    engine,records,config,_,reader=acquisition
    with locks.file_mutex(locks.LOCK_ROOT/'v1.execution.lock',blocking=False):
        with pytest.raises(locks.VehicleBusy):
            engine.apply_successor(records,reader,scope_sha256='a'*64,
                authorization=f'AUTHORIZE_DIAGNOSTIC_DISPOSITION {engine.owner} '+ 'a'*64)
    assert config['query_count']==config['inventories']==0
    assert not (engine.root/'revisions').exists()
