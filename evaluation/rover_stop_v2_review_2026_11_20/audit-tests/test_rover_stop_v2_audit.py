"""Forensic counterexamples for the unadopted V1; not STOP V2 acceptance tests."""
import ast
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest
from simulation.ros2_gazebo.scripts import sim_processes as processes
from tests import test_rover_session_process_revision as base
from tests.test_rover_session_process_revision import shell, world, INIT_TICKS, OWNER, BOOT, row
from tests.test_rover_passive_stop_sources import STOP_DOCKER, no_effects


@pytest.fixture
def response_shell(monkeypatch, request):
    old="print(json.dumps({'success':True,'container_init_ticks':999 if state['changed'] else 123}))"
    new="print(os.environ.get('AUDIT_RESPONSE',json.dumps({'success':True,'container_init_ticks':123})))"
    assert old in STOP_DOCKER
    monkeypatch.setattr(base,'DOCKER',STOP_DOCKER.replace(old,new))
    return request.getfixturevalue('shell')


@pytest.mark.parametrize('response',[
    {'success':False,'container_init_ticks':123},
    {'container_init_ticks':123},
    {'success':None,'container_init_ticks':123},
    {'success':'UNKNOWN','container_init_ticks':123},
    {'success':1,'container_init_ticks':123},
    {'success':True,'container_init_ticks':123,'session_id':'wrong','processes':[]},
])
def test_counterexample_v1_accepts_invalid_positive_contract(response_shell,response):
    result,calls=response_shell(action='stop',AUDIT_RESPONSE=json.dumps(response))
    # Reproduce the defect, not the desired acceptance criterion: fake STOP was delivered.
    assert result.returncode==0,result.stderr
    assert len([c for c in calls if c[-1]=='stop'])==1


@pytest.mark.parametrize('raw',['{', 'null', '[]', '{}', '{"success":true}',
    '{"success":true,"container_init_ticks":true}', '{"success":true,"container_init_ticks":"123"}'])
def test_existing_v1_rejects_unreadable_or_invalid_ticks(response_shell,raw):
    result,calls=response_shell(action='stop',AUDIT_RESPONSE=raw)
    assert result.returncode!=0
    no_effects(calls)


def test_existing_v1_probe_process_error_has_no_effect(response_shell):
    result,calls=response_shell(action='stop',probe=1)
    assert result.returncode!=0
    no_effects(calls)


def test_real_producer_has_exact_terminal_validation_and_v1_drops_only_that_call():
    probe=processes.readonly_probe_source('verify_passive_stop')
    tree=ast.parse(probe)
    expected=ast.parse('print(json.dumps(m.verify_passive_stop()))').body[0]
    assert ast.dump(tree.body[-1],include_attributes=False)==ast.dump(expected,include_attributes=False)
    prefix=probe.rsplit('print(json.dumps(',1)[0]
    assert [ast.dump(n,include_attributes=False) for n in ast.parse(prefix).body]==[
        ast.dump(n,include_attributes=False) for n in tree.body[:-1]]
    # This proves the present producer shape; V1 never asserts this invariant itself.


def fake_proc(tmp_path,descriptor):
    p=tmp_path/'123';p.mkdir()
    fields=['S','10']+['0']*17+['12345']
    (p/'stat').write_text('123 (owned) '+' '.join(fields))
    (p/'cmdline').write_bytes(b'/usr/bin/ros2\0launch\0')
    (p/'environ').write_bytes((f'{processes.MARKER}={processes.PROJECT}\0TFG_DIAGNOSTIC_AGENT={descriptor}\0').encode())
    return tmp_path


def test_counterexample_empty_diagnostic_mark_requires_diagnostic_api(tmp_path,monkeypatch):
    root=fake_proc(tmp_path,'');called=[]
    def unavailable():
        called.append(True)
        raise ModuleNotFoundError('Uncaptured diagnostic module unavailable')
    monkeypatch.setattr(processes,'diagnostic_api',unavailable)
    with pytest.raises(ModuleNotFoundError):processes.read_process(123,root)
    assert called==[True]


def test_counterexample_frozen_probe_reader_can_import_ambient_project_module(tmp_path,monkeypatch):
    root=fake_proc(tmp_path,'{}');probe=processes.readonly_probe_source('verify_passive_stop');tree=ast.parse(probe)
    namespace={};previous={key:sys.modules.get(key) for key in ('tfg_simulation_profiles','tfg_readonly_processes')}
    try:
        exec(compile(ast.Module(body=tree.body[:-1],type_ignores=[]),'<actual-frozen-prefix>','exec'),namespace)
        imported=[];ambient=ModuleType('tools.rover_xrce_trace')
        ambient.selection=SimpleNamespace(digest=lambda value:imported.append(value) or 'ambient-digest')
        monkeypatch.setitem(sys.modules,'tools.rover_xrce_trace',ambient)
        parsed=namespace['m'].read_process(123,root)
        assert imported==[{}] and parsed.diagnostic_selection_sha256=='ambient-digest'
    finally:
        for key,value in previous.items():
            if value is None:sys.modules.pop(key,None)
            else:sys.modules[key]=value


def test_shutdown_does_not_query_docker_metadata_itself(world,monkeypatch):
    _,sent,stop=world
    monkeypatch.setattr(processes.subprocess,'run',lambda *a,**k:pytest.fail('No Docker metadata query expected inside fixed shutdown'))
    result=stop()
    assert result['success'] and sent


def test_generation_change_just_before_signal_blocks_and_retains_state(world,monkeypatch):
    table,sent,stop=world
    def changed(pid):
        monkeypatch.setenv('TFG_PASSIVE_SESSION_INIT_TICKS',str(INIT_TICKS+1))
        return table.get(pid)
    with pytest.raises(ValueError,match='generation changed'):stop(read=changed)
    assert not sent and processes.STATE.exists()


def test_r1_passive_launch_inherits_empty_diagnostic_marker(world,monkeypatch):
    processes.STATE.unlink();monkeypatch.setenv('TFG_DIAGNOSTIC_AGENT','')
    monkeypatch.setenv('TFG_PASSIVE_SESSION_INIT_TICKS',str(INIT_TICKS))
    monkeypatch.setattr(processes,'snapshot',lambda:{})
    monkeypatch.setattr(processes.signal,'signal',lambda *a:None)
    root=replace(row(10),argv=('python3','/opt/ros/humble/bin/ros2','launch','ardupilot_gz_bringup','tfg_rover_only.launch.py'))
    monkeypatch.setattr(processes,'read_process',lambda pid:root);captured=[]
    def spawn(args,**kwargs):captured.append(kwargs['env']);return SimpleNamespace(pid=10)
    monkeypatch.setattr(processes.subprocess,'Popen',spawn)
    assert processes.start('rover_only')['success']
    assert captured[0]['TFG_DIAGNOSTIC_AGENT']==''
