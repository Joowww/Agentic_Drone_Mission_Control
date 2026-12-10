"""Private deployment regression; no actual Docker, ROS or vehicles."""
import ast
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from ros2_gazebo.sim.scripts import sim_processes as p
from tests.test_rover_session_process_revision import world,OWNER,BOOT,INIT_TICKS,row


@pytest.fixture
def private(world,tmp_path,monkeypatch):
    base=tmp_path/'tmp';base.mkdir();monkeypatch.setattr(p,'PASSIVE_DEPLOYMENT_BASE',base)
    root=Path(__file__).resolve().parents[1]
    inputs=[(root/n).read_bytes() for n in (p.PASSIVE_START_SOURCES[0],'gazebo/ros2_gazebo/simulation_profiles.py',p.PASSIVE_START_SOURCES[-1])]
    context=json.loads(os.environ['TFG_SIM_START_CONTEXT'])
    context['passive_source_hashes']={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in p.PASSIVE_START_SOURCES}
    monkeypatch.setenv('TFG_SIM_START_CONTEXT',json.dumps(context));monkeypatch.setenv('TFG_PASSIVE_SESSION_INIT_TICKS',str(INIT_TICKS))
    return base,inputs,world


def test_old_tmp_files_are_never_changed_and_private_helpers_import(private):
    base,inputs,_=private;old={}
    for name in ('tfg_sim_processes.py','tfg_simulation_profiles.py','tfg_rover_only.launch.py','tfg_demo.log'):
        path=base/name;path.write_bytes(b'old historical bytes');path.chmod(0o444)
        old[name]=(path.read_bytes(),path.stat().st_ino,path.stat().st_mode)
    root=p.deploy_private_passive(*inputs)
    assert root==base/('tfg-passive-'+OWNER) and root.stat().st_mode&0o777==0o700
    assert p.verify_private_deployment(p.passive_context())==root
    for name,raw in zip(('tfg_sim_processes.py','tfg_simulation_profiles.py','tfg_rover_only.launch.py'),inputs):
        assert (root/name).read_bytes()==raw and (root/name).stat().st_mode&0o777==0o400
    env={k:v for k,v in os.environ.items() if k!='PYTHONPATH'}
    result=subprocess.run([sys.executable,'-B',str(root/'tfg_sim_processes.py'),'--help'],cwd='/',env=env,capture_output=True,text=True,timeout=10)
    assert result.returncode==0,result.stderr
    assert {n:((base/n).read_bytes(),(base/n).stat().st_ino,(base/n).stat().st_mode) for n in old}==old
    with pytest.raises(FileExistsError):p.deploy_private_passive(*inputs)


@pytest.mark.parametrize('unsafe',['preexisting','symlink','writable_directory','writable_helper','linked_helper','manifest_changed','extra_module','log_symlink'])
def test_private_unsafe_paths_and_inputs_rejected(private,tmp_path,unsafe):
    base,inputs,_=private;root=base/('tfg-passive-'+OWNER)
    if unsafe=='preexisting':
        root.mkdir();(root/'foreign').write_bytes(b'keep')
        with pytest.raises(FileExistsError):p.deploy_private_passive(*inputs)
        assert (root/'foreign').read_bytes()==b'keep';return
    if unsafe=='symlink':
        other=tmp_path/'other';other.mkdir();root.symlink_to(other,target_is_directory=True)
        with pytest.raises(OSError):p.deploy_private_passive(*inputs)
        assert list(other.iterdir())==[];return
    p.deploy_private_passive(*inputs)
    if unsafe=='writable_directory':root.chmod(0o777)
    elif unsafe=='writable_helper':(root/'tfg_sim_processes.py').chmod(0o600)
    elif unsafe=='linked_helper':
        (root/'tfg_sim_processes.py').unlink();(root/'tfg_sim_processes.py').symlink_to(root/'tfg_simulation_profiles.py')
    elif unsafe=='extra_module':(root/'tools.py').write_text('unverified')
    elif unsafe=='log_symlink':(root/'tfg_demo.log').symlink_to(root/'tfg_sim_processes.py')
    else:
        (root/'deployment.json').chmod(0o600);(root/'deployment.json').write_bytes(b'{}');(root/'deployment.json').chmod(0o400)
    with pytest.raises((OSError,ValueError)):p.verify_private_deployment(p.passive_context())


def test_private_launch_argv_state_and_stop_are_attributed(private,monkeypatch):
    base,inputs,world=private;table,sent,stop=world;root=p.deploy_private_passive(*inputs)
    p.STATE.unlink();monkeypatch.setattr(p,'snapshot',lambda:{})
    monkeypatch.setattr(p.signal,'signal',lambda *a:None)
    process=replace(row(10),argv=('python3','/opt/ros/humble/bin/ros2','launch',str(root/'tfg_rover_only.launch.py')))
    monkeypatch.setattr(p,'read_process',lambda pid:process)
    calls=[]
    def spawn(argv,**kwargs):
        assert kwargs['env']['PYTHONDONTWRITEBYTECODE']=='1'
        calls.append(argv);return SimpleNamespace(pid=10)
    monkeypatch.setattr(p.subprocess,'Popen',spawn)
    result=p.start('rover_only')
    assert result['success'] and calls[0][:3]==['ros2','launch',str(root/'tfg_rover_only.launch.py')]
    assert p.is_project_launch(process) and not p.is_project_launch(replace(process,passive_session_id='00000000-0000-4000-8000-000000000000'))
    state=json.loads(p.STATE.read_text());assert state['deployment']['root']==str(root)
    table[10]=process
    assert stop()['success'] and sent==[(10,p.signal.SIGINT)]
    assert (root/'deployment.json').is_file() # STOP does not delete retained deployment


def test_changed_private_source_blocks_stop_before_signals(private):
    _,inputs,world=private;_,sent,stop=world;root=p.deploy_private_passive(*inputs)
    state=json.loads(p.STATE.read_text());state['deployment']={'root':str(root),'manifest_sha256':hashlib.sha256((root/'deployment.json').read_bytes()).hexdigest()};p.STATE.write_text(json.dumps(state))
    file=root/'tfg_simulation_profiles.py';file.chmod(0o600);file.write_bytes(b'changed');file.chmod(0o400)
    with pytest.raises(ValueError):stop()
    assert sent==[] and p.STATE.exists()


def test_captured_runner_and_verify_use_private_inputs(private,monkeypatch,tmp_path):
    # Exercise the actual source-captured runner, replacing only process launch.
    base,_,_=private;directory=tmp_path/'stage';directory.mkdir()
    p.stage_passive_start(directory)
    payload=p.passive_start_payload(directory,'launch');tree=ast.parse(payload)
    i=next(i for i,n in enumerate(tree.body) if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
           and isinstance(n.value.func,ast.Attribute) and n.value.func.attr=='check_passive_start')
    namespace={};previous={n:sys.modules.get(n) for n in ('tfg_simulation_profiles','tfg_readonly_processes')}
    try:
        exec(compile(ast.Module(body=tree.body[:i],type_ignores=[]),'<captured-private>','exec'),namespace)
        m=namespace['m'];m.PASSIVE_DEPLOYMENT_BASE=base;m.STATE=tmp_path/'absent';m.PID_FILE=tmp_path/'absent-pid';m.snapshot=lambda:{}
        started=[];m.start=lambda profile:started.append(profile) or {'success':True}
        with pytest.raises(SystemExit) as done:exec(compile(ast.Module(body=tree.body[i:],type_ignores=[]),'<captured-start>','exec'),namespace)
        assert done.value.code==0 and started==['rover_only']
        root=m.verify_private_deployment(m.passive_context());assert namespace['p'].__file__==str(root/'tfg_simulation_profiles.py')
        assert m.__file__==str(root/'tfg_sim_processes.py')
        (root/'tfg_demo.log').write_text('Gazebo simulator log\n')
        verify=p.passive_start_payload(directory,'verify');assert 'm.verify_start_log()' in verify
        verify_tree=ast.parse(verify)
        j=next(j for j,n in enumerate(verify_tree.body) if isinstance(n,ast.Assign)
               and any(isinstance(t,ast.Name) and t.id=='context' for t in n.targets))
        verified={}
        exec(compile(ast.Module(body=verify_tree.body[:j],type_ignores=[]),'<captured-verify>','exec'),verified)
        verified['m'].PASSIVE_DEPLOYMENT_BASE=base
        exec(compile(ast.Module(body=verify_tree.body[j:],type_ignores=[]),'<private-log-read>','exec'),verified)
        assert verified['m'].LOG_FILE==root/'tfg_demo.log'
        assert 'files.update' not in payload and '/root/ardu_ws/src/' not in payload[tree.body[i].lineno:]
    finally:
        for n,v in previous.items():
            if v is None:sys.modules.pop(n,None)
            else:sys.modules[n]=v
