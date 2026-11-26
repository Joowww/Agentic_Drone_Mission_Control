from pathlib import Path
import threading
import pytest
from experiments.agent_sandbox.pilot.local import LocalExecutor, read_copy
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.validator import canonical,digest

RAW=(Path(__file__).parents[1]/'fixtures/recorded_rover.plan').read_bytes()


def test_kernel_restrictions(tmp_path):
    result=LocalExecutor(tmp_path/'runs').run(request_for(RAW),_test_mode='probe')
    assert 'probe' in result, result
    assert all(result['probe']['probe'].values())
    assert result['probe']['policy']['landlock_abi']>=3
    assert result['cleanup_confirmed']


def test_local_same_tool(tmp_path):
    r=LocalExecutor(tmp_path/'runs').run(request_for(RAW))
    assert r['status']=='VALIDATED',r
    assert r['analysis']['authorized_for_execution'] is False
    assert r['metrics']['cpu_s']>0 and r['metrics']['peak_rss_kib']>0
    h=r.pop('output_hash');assert h==digest(canonical(r))
    assert not list((tmp_path/'runs').iterdir())


@pytest.mark.parametrize('mode,timeout,status,error',[
 ('sleep',.15,'TIMEOUT','WALL_TIMEOUT'),('cpu',3,'TOOL_ERROR','WORKER_FAILED'),
 ('memory',2,'TOOL_ERROR','WORKER_FAILED'),('partial',2,'TOOL_ERROR','PARTIAL_OR_INVALID_OUTPUT'),
 ('exit',2,'TOOL_ERROR','WORKER_FAILED'),('hash_mismatch',2,'TOOL_ERROR','OUTPUT_INPUT_HASH_MISMATCH')])
def test_limits_and_failures(tmp_path,mode,timeout,status,error):
    r=LocalExecutor(tmp_path/'runs').run(request_for(RAW,timeout_s=timeout),_test_mode=mode)
    assert r['status']==status and error in r['errors'],r
    assert r['cleanup_confirmed']


def test_cancel(tmp_path):
    event=threading.Event();event.set()
    r=LocalExecutor(tmp_path/'runs').run(request_for(RAW),cancel=event)
    assert r['status']=='TOOL_ERROR' and r['errors']==['CANCELLED']
    assert r['cleanup_confirmed']


def test_immutable_input_paths(tmp_path):
    allowed=tmp_path/'inputs';allowed.mkdir();(allowed/'ok.plan').write_bytes(RAW)
    assert read_copy(allowed,'ok.plan')==RAW
    (allowed/'link.plan').symlink_to('/etc/passwd')
    (allowed/'linkdir').symlink_to('/etc',target_is_directory=True)
    for name in ['../outside','/etc/passwd','link.plan','linkdir/passwd']:
        with pytest.raises((OSError,ValueError)):read_copy(allowed,name)
    (allowed/'huge').write_bytes(b'x'*262145)
    with pytest.raises(ValueError):read_copy(allowed,'huge')
