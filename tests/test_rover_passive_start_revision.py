"""Restart/source races at the shell boundary; only fake Docker and sandbox writes."""
import hashlib
import json
from pathlib import Path
import sys

import pytest
from ros2_gazebo.sim.scripts import sim_processes as processes
from tests import test_rover_session_process_revision as base
from tests.test_rover_session_process_revision import shell, world, EXECUTION, OWNER, BOOT, INIT_TICKS


RACE_DOCKER = r'''#!PYTHON
import json,os,sys
from pathlib import Path
args=sys.argv[1:]
calls=Path(os.environ['CALLS'])
with calls.open('a') as f:f.write(json.dumps(args)+'\n')
store=calls.with_suffix('.state')
state=json.loads(store.read_text()) if store.exists() else {'full':0,'changed':False}
mode=os.environ.get('RACE','none')
def save():store.write_text(json.dumps(state))
def mutate():
    path=Path(os.environ['TEST_PROJECT'])/os.environ['MUTATE_SOURCE']
    path.write_bytes(path.read_bytes()+b'\n# concurrent source edit\n')
if args[0]=='info':
    print(json.dumps('other-engine' if mode=='engine' and state['full']>=1 else 'engine'))
elif args[0]=='inspect' and '--type' in args:
    state['full']+=1;n=state['full'];save()
    if n==2 and mode=='inspect_error':sys.exit(42)
    if n==2 and mode=='inspect_malformed':print('not-json');sys.exit(0)
    item={'container_id':'a'*64,'name':'/tfg-ardupilot-gazebo','created_at':'created','image_id':'image',
      'state':{'Status':'running','Running':True,'Pid':100,'Paused':False,'Restarting':False,'Dead':False,'StartedAt':os.environ['STARTED_AT']}}
    if state['changed'] or n>=2 and mode=='started_after_inspect':item['state']['StartedAt']='new-execution'
    if n==2 and mode=='unknown':item['state']['Running']='UNKNOWN'
    if n==2 and mode in ('image_id','container_id','name','created_at'):item[mode]='changed'
    print(json.dumps(item))
    if mode=='restart_before_probe' and n==1:state['changed']=True;save()
elif args[0]=='inspect':
    print('true' if 'Running' in ' '.join(args) else os.environ['STARTED_AT'] if 'StartedAt' in ' '.join(args) else '{}')
elif args[0]=='exec':
    if '-c' in args and 'tfg_readonly_processes' in args[-1]:
        if mode=='source_at_probe':mutate()
        if mode=='restart_during_probe':state['changed']=True;save()
        print(json.dumps({'success':True,'container_init_ticks':999 if state['changed'] else 123}))
    elif any(a.startswith('TFG_SIM_PORTS=') for a in args):
        if mode=='source_before_launch':mutate()
    elif 'ros2 topic list' in args[-1]:print('/ap/v3/status')
sys.exit(0)
'''


@pytest.fixture
def race_shell(monkeypatch, request):
    monkeypatch.setattr(base, 'DOCKER', RACE_DOCKER)
    return request.getfixturevalue('shell')


def assert_no_effects(calls):
    assert not [c for c in calls if c[0] in ('cp','start','stop','restart')]
    assert not [c for c in calls if c[-1]=='stop' or c[0]=='exec' and 'mkdir' in c]
    assert not [c for c in calls if c[0]=='exec' and ('TFG_PASSIVE_VERIFIED_RUNNER=' in ' '.join(c) or c[-1].startswith('\nsource /opt/ros'))]
    # Every executed payload is either the read-only probe or the port inventory.
    assert all(c[-1]=='python3' or '-c' in c and 'tfg_readonly_processes' in c[-1]
               or any(a.startswith('TFG_SIM_PORTS=') for a in c) for c in calls if c[0]=='exec')


@pytest.mark.parametrize('mode', ['restart_before_probe','restart_during_probe','started_after_inspect',
    'inspect_error','inspect_malformed','unknown','image_id','container_id','name','created_at','engine'])
def test_restart_or_second_identity_read_failure_has_zero_effects(race_shell, mode):
    result,calls=race_shell(RACE=mode)
    assert result.returncode!=0, result.stdout
    assert_no_effects(calls)
    if mode in ('restart_before_probe','restart_during_probe'):
        assert any(c[0]=='exec' and 'tfg_readonly_processes' in c[-1] for c in calls)


@pytest.mark.parametrize('moment',['source_at_probe','source_before_launch'])
@pytest.mark.parametrize('name',processes.PASSIVE_START_SOURCES)
def test_source_change_before_launch_is_rejected_without_effects(race_shell, moment, name):
    result,calls=race_shell(RACE=moment,MUTATE_SOURCE=name)
    assert result.returncode!=0 and 'source changed' in result.stderr
    assert_no_effects(calls)


@pytest.fixture
def staged(tmp_path, monkeypatch, world):
    project=tmp_path/'project'
    root=Path(processes.__file__).resolve().parents[4]
    for name in processes.PASSIVE_START_SOURCES:
        target=project/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((root/name).read_bytes())
    monkeypatch.setattr(processes,'__file__',str(project/processes.PASSIVE_START_SOURCES[0]))
    context={'lifecycle_id':OWNER,'profile':'rover_only','environment':EXECUTION['persistent_identity'],
             'passive_source_hashes':{name:hashlib.sha256((project/name).read_bytes()).hexdigest() for name in processes.PASSIVE_START_SOURCES}}
    monkeypatch.setenv('TFG_SIM_START_CONTEXT',json.dumps(context))
    directory=tmp_path/'capture';directory.mkdir()
    processes.stage_passive_start(directory)
    return project,directory


@pytest.mark.parametrize('side',['host','snapshot'])
def test_modified_source_rejected_before_any_docker_read(staged, monkeypatch, side):
    project,directory=staged
    name=processes.PASSIVE_START_SOURCES[0]
    path=(project if side=='host' else directory)/name
    path.chmod(0o600);path.write_bytes(path.read_bytes()+b'\n')
    monkeypatch.setattr(processes.subprocess,'run',lambda *a,**k:pytest.fail('No Docker calls with mismatched bytes'))
    with pytest.raises(ValueError,match='source changed'):
        processes.guard_passive_start(directory)


def test_payload_uses_captured_bytes_and_restart_blocks_all_writes_and_launch(staged, monkeypatch, tmp_path):
    project,directory=staged
    payload=processes.passive_start_payload(directory,'launch')
    prefix,body=payload.rsplit('\nm.check_passive_start()\n',1)
    previous={key:sys.modules.get(key) for key in ('tfg_simulation_profiles','tfg_readonly_processes')}
    namespace={}
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules,'ros2_gazebo.simulation_profiles',SimpleNamespace(get_profile=lambda *_:pytest.fail('Ambient profiles must not be used')))
    try:
        exec(compile(prefix,'<frozen-modules>','exec'),namespace)
        module=namespace['m']
        assert module.get_profile is namespace['p'].get_profile
        assert namespace['source_code'].encode()==(directory/processes.PASSIVE_START_SOURCES[0]).read_bytes()
        assert namespace['profile_code'].encode()==(directory/'gazebo/ros2_gazebo/simulation_profiles.py').read_bytes()
        destination=tmp_path/'container';destination.mkdir()
        module.STATE=destination/'state';module.PID_FILE=destination/'pid'
        module.snapshot=lambda:{}
        def mapped(name):
            path=Path(name)
            return path if str(path).startswith('/proc/') else destination/str(path).lstrip('/')
        module.Path=mapped
        module.PASSIVE_DEPLOYMENT_BASE=destination/'tmp'
        monkeypatch.setenv('TFG_PASSIVE_SESSION_INIT_TICKS',str(INIT_TICKS))
        module.container_init_ticks=lambda:INIT_TICKS+1
        module.subprocess=type('NoSpawn',(),{'Popen':staticmethod(lambda *a,**k:pytest.fail('No launch after generation change'))})
        with pytest.raises(ValueError,match='generation changed'):
            exec(compile('m.check_passive_start()\n'+body,'<guarded-deploy>','exec'),namespace)
        assert not list(destination.iterdir())
        # With the authorized generation, verify exact deployed bytes before a fake launch.
        module.container_init_ticks=lambda:INIT_TICKS
        module.PASSIVE_DEPLOYMENT_BASE.mkdir()
        launched=[]
        module.start=lambda profile:launched.append(profile) or {'success':True}
        with pytest.raises(SystemExit) as exit_status:
            exec(compile('m.check_passive_start()\n'+body,'<guarded-deploy>','exec'),namespace)
        assert exit_status.value.code==0 and launched==['rover_only']
        private=destination/'tmp'/('tfg-passive-'+OWNER)
        assert (private/'tfg_sim_processes.py').read_bytes()==namespace['source_code'].encode()
        assert (private/'tfg_simulation_profiles.py').read_bytes()==namespace['profile_code'].encode()
        assert not (destination/'tmp/tfg_sim_processes.py').exists()
    finally:
        for key,value in previous.items():
            if value is None:sys.modules.pop(key,None)
            else:sys.modules[key]=value
