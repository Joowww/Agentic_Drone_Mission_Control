"""Diagnostic admission only; transport and reservations are mocked."""
import hashlib,json,subprocess
import pytest
from tests.test_rover_demo_target import case
from ros2_gazebo import rover_demo_target as d


def config(case,tmp_path,monkeypatch):
    calls,identity=case;identity['engine_id']='test-engine'
    folder=tmp_path/'config';folder.mkdir();(folder/'receiver').write_bytes(b'offline-fixture')
    value={'domain':87,'manifest':{k:identity[k] for k in ('engine_id','container_id','image_id')},
           'artifacts_sha256':{'receiver':hashlib.sha256(b'offline-fixture').hexdigest()}}
    (folder/'diagnostic-selection.json').write_text(json.dumps(value));monkeypatch.setattr(d,'FOLDER',folder)
    return calls,identity,folder,value


def test_diagnostic_scope_is_new_passive_scope_only(case,tmp_path,monkeypatch):
    calls,identity,folder,value=config(case,tmp_path,monkeypatch)
    request=d.prepare('start',diagnostic=True)
    assert request['scope']['movement_authorized'] is False
    assert 'diagnostic_sha256' in request['scope'] and 'control_contract' not in request['scope']
    assert not any(x[0] in ('start','stop','compose') for x in calls)
    controlled=d.prepare('start',diagnostic=True,control_trial=True)
    assert 'control_contract' in controlled['scope']
    with pytest.raises(d.life.locks.VehicleBusy):d.execute('start',controlled['scope'],controlled['required_authorization'])
    assert not any(x[0] in ('start','stop','compose') for x in calls)


@pytest.mark.parametrize('changed',['image','container','bytes'])
def test_foreign_or_tampered_diagnostic_selection_cannot_be_prepared(case,tmp_path,monkeypatch,changed):
    calls,identity,folder,value=config(case,tmp_path,monkeypatch)
    if changed=='bytes':(folder/'receiver').write_bytes(b'changed')
    else:value['manifest']['image_id' if changed=='image' else 'container_id']='another';(folder/'diagnostic-selection.json').write_text(json.dumps(value))
    with pytest.raises(d.life.locks.VehicleBusy):d.prepare('start',diagnostic=True)
    assert not any(x[0] in ('start','stop','compose') for x in calls)


def test_changed_diagnostic_after_authorization_rejected_before_start(case,tmp_path,monkeypatch):
    calls,identity,folder,value=config(case,tmp_path,monkeypatch)
    request=d.prepare('start',diagnostic=True)
    (folder/'receiver').write_bytes(b'changed')
    with pytest.raises(d.life.locks.VehicleBusy):d.execute('start',request['scope'],request['required_authorization'])
    assert not any(x[0] in ('start','stop','compose') for x in calls)


def test_diagnostic_payload_parses_without_executing_anything():
    payload=d.passive_payload('11111111-1111-4111-8111-111111111111',diagnostic=True)
    assert subprocess.run(['bash','-n'],input=payload,text=True,capture_output=True).returncode==0
    assert 'diagnostic_runtime.py' in payload and 'rover_demo_control' not in payload


@pytest.mark.parametrize('case_name',['noexec','access-denied','valid'])
def test_effective_uid_exec_precheck_blocks_bad_mount_before_launch(tmp_path,monkeypatch,case_name):
    import importlib.util
    from types import SimpleNamespace
    source=d.FOLDER/'diagnostic_runtime.py'
    spec=importlib.util.spec_from_file_location('diagnostic_runtime_offline_check',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(module.os,'statvfs',lambda path:SimpleNamespace(f_flag=module.os.ST_NOEXEC if case_name=='noexec' else 0))
    monkeypatch.setattr(module.os,'access',lambda *a,**kw:case_name!='access-denied')
    monkeypatch.setattr(module.subprocess,'Popen',lambda *a,**kw:pytest.fail('no process is allowed in precheck'))
    if case_name=='valid':assert module.executable_precheck(tmp_path/'overlay',tmp_path)['mount_noexec'] is False
    else:
        with pytest.raises(RuntimeError,match='no launch attempted'):
            module.executable_precheck(tmp_path/'overlay',tmp_path)
    result=json.loads((tmp_path/'diagnostic-exec-check.json').read_text())
    assert result['mount_noexec']==(case_name=='noexec')
