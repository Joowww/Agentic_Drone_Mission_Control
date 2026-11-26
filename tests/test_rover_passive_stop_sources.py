"""Separate STOP proposal: fake Docker, fake processes, no active backend execution."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from simulation.ros2_gazebo.scripts import sim_processes as processes
from tests import test_rover_session_process_revision as base
from tests.test_rover_session_process_revision import shell, world
from tests.test_rover_passive_start_revision import RACE_DOCKER, staged


STOP_DOCKER=RACE_DOCKER.replace(
    "if mode=='restart_before_probe' and n==1:state['changed']=True;save()",
    "if mode=='restart_before_probe' and n==1:state['changed']=True;save()\n    if mode=='source_after_probe' and n==2:mutate()")
STOP_DOCKER=STOP_DOCKER.replace(
    "print(json.dumps({'success':True,'container_init_ticks':999 if state['changed'] else 123}))",
    "print(json.dumps({'success':True,'container_init_ticks':999 if state['changed'] else 123,'session_id':os.environ['TFG_PASSIVE_SESSION_ID'],'processes':[]}));sys.exit(int(os.environ.get('PROBE_RC','0')))")


@pytest.fixture
def stop_shell(monkeypatch,request):
    monkeypatch.setattr(base,'DOCKER',STOP_DOCKER)
    return request.getfixturevalue('shell')


def no_effects(calls):
    assert not [c for c in calls if c[0] in ('cp','start','stop','restart')]
    assert not [c for c in calls if c[0]=='exec' and (c[-1]=='stop' or 'mkdir' in c or c[-1].startswith('\nsource /opt/ros'))]
    assert all('-c' in c and 'tfg_readonly_processes' in c[-1] for c in calls if c[0]=='exec')


@pytest.mark.parametrize('mode',['restart_before_probe','restart_during_probe','started_after_inspect',
    'inspect_error','inspect_malformed','unknown','image_id','container_id','name','created_at','engine'])
def test_stop_execution_change_or_unknown_has_no_signal_or_copy(stop_shell,mode):
    result,calls=stop_shell(action='stop',RACE=mode)
    assert result.returncode!=0
    no_effects(calls)


@pytest.mark.parametrize('moment',['source_at_probe','source_after_probe'])
@pytest.mark.parametrize('name',(*processes.PASSIVE_START_SOURCES,'simulation/ros2_gazebo/scripts/stop_sim_backend.sh'))
def test_stop_host_source_drift_is_rejected_before_effects(stop_shell,moment,name):
    result,calls=stop_shell(action='stop',RACE=moment,MUTATE_SOURCE=name)
    assert result.returncode!=0 and 'source changed' in result.stderr.lower()
    no_effects(calls)


def test_unknown_stop_inventory_does_not_deploy_or_signal(stop_shell):
    result,calls=stop_shell(action='stop',probe=1)
    assert result.returncode!=0
    no_effects(calls)


def test_known_stop_runs_one_captured_reader_without_copy_or_cleanup(stop_shell):
    result,calls=stop_shell(action='stop')
    assert result.returncode==0,result.stderr
    assert not [c for c in calls if c[0] in ('cp','start','stop','restart')]
    stops=[c for c in calls if c[-1]=='stop']
    assert len(stops)==1 and '-c' in stops[0]
    call = ast.parse(stops[0][-2]).body[-3]
    assert isinstance(call, ast.Assign) and ast.dump(call.value) == ast.dump(ast.parse('m.shutdown()', mode='eval').body)
    assert len([c for c in calls if c[0]=='inspect' and '--type' in c])==3


def test_start_cli_uses_paths_from_captured_catalog(staged,monkeypatch):
    project,capture=staged
    monkeypatch.setattr(processes,'get_profile',lambda *_:pytest.fail('Ambient host profile function must not be used'))
    script=capture/processes.PASSIVE_START_SOURCES[0]
    run=subprocess.run([sys.executable,'-B',str(script),'passive-start-payload','--kind','launch','--directory',str(capture)],
        cwd=capture,env={**os.environ,'PYTHONPATH':str(capture)},capture_output=True,text=True,timeout=10)
    assert run.returncode==0,run.stderr
    prefix=run.stdout.rsplit('\nm.check_passive_start()\n',1)[0]
    previous={key:sys.modules.get(key) for key in ('tfg_simulation_profiles','tfg_readonly_processes')}
    try:
        namespace={};exec(compile(prefix,'<captured-profile-check>','exec'),namespace)
        profile=namespace['p'].get_profile('rover_only')
        assert namespace['m'].get_profile is namespace['p'].get_profile
        # Contract since 25/11 (private passive deployment): the payload carries the CAPTURED launch bytes and deploys
        # them with deploy_private_passive (hash-checked, private directory); it no longer writes the shared
        # /root/ardu_ws launch paths. The guarantee is unchanged: the launch comes from the captured catalog only.
        body=ast.parse(run.stdout).body
        node=next(n for n in body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='launch' for t in n.targets))
        assert ast.literal_eval(node.value)==(capture/'simulation/ros2_gazebo/launch/tfg_rover_only.launch.py').read_bytes()
        assert 'm.deploy_private_passive(source_code.encode(), profile_code.encode(), launch)' in ast.unparse(ast.Module(body=body,type_ignores=[]))
        assert profile.launch_file=='tfg_rover_only.launch.py'
        # no top-level write catalog to the shared launch paths any more (the embedded source text may name them)
        assert not any(isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='files' for t in n.targets) for n in body)
    finally:
        for key,value in previous.items():
            if value is None:sys.modules.pop(key,None)
            else:sys.modules[key]=value


def test_stop_proposal_preserves_all_reviewed_fixed_reader_bytes():
    import hashlib
    from tools.rover_xrce_trace import historical_disposition as disposition, present_recovery
    root=Path(processes.__file__).resolve().parents[3]
    manifest=json.loads((root/'evaluation/rover_r1_followup_2026_11_19/manifest.json').read_text())
    from tests import reviewed_revisions
    for name,digest in manifest['passive_source_revision'].items():
        if name!='simulation/ros2_gazebo/scripts/sim_processes.py':
            if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:
                # Changed after the 19/11 review: only through a RECORDED revision (versioned anchor + patch,
                # reproduced here, and pinned by a later review). Anything else still fails.
                assert reviewed_revisions.recorded(name)['anchor_sha256']==digest
                reviewed_revisions.verify(name)
    proof=disposition._verified_process_reader_transition()
    assert proof['protocol']=='ROVER_PROCESS_READERS_SUCCESSOR_V2'
    assert proof['reader_revisions']['simulation/ros2_gazebo/scripts/sim_processes.py']['from_sha256']==manifest['process_reader_transition']['simulation/ros2_gazebo/scripts/sim_processes.py']['from_sha256']
    assert 'simulation/ros2_gazebo/scripts/stop_sim_backend.sh' not in present_recovery.reader_hashes()
    assert not set(proof['reader_revisions']) & set(disposition.REVISABLE_PINS)
