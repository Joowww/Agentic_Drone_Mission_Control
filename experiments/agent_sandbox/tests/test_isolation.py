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
 ('memory',2,'TOOL_ERROR','WORKER_FAILED'),('disk',2,'TOOL_ERROR','WORKER_FAILED'),('partial',2,'TOOL_ERROR','PARTIAL_OR_INVALID_OUTPUT'),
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


def test_input_hash_mismatch_is_rejection_not_tool_failure(tmp_path):
    r=request_for(RAW);r['plan_hash']='f'*64
    result=LocalExecutor(tmp_path/'runs').run(r)
    assert result['status']=='REJECTED' and result['errors']==['INPUT_HASH_MISMATCH']


def test_scrubbed_host_secret(tmp_path,monkeypatch):
    monkeypatch.setenv('FAKE_EETAC_TOKEN','never-forward-this-synthetic-secret')
    result=LocalExecutor(tmp_path/'runs').run(request_for(RAW),_test_mode='probe')
    assert result['probe']['probe']['environment_scrubbed']


def test_crashed_parent_child_dies_and_janitor_reaps(tmp_path):
    import os,signal,subprocess,sys,time
    from experiments.agent_sandbox.pilot.janitor import reap
    runs=tmp_path/'runs'
    code="from experiments.agent_sandbox.pilot.local import LocalExecutor; from experiments.agent_sandbox.pilot.contract import request_for; from pathlib import Path; LocalExecutor("+repr(str(runs))+").run(request_for(Path("+repr(str(Path(__file__).parents[1]/'fixtures/recorded_rover.plan'))+").read_bytes(),timeout_s=10),_test_mode='sleep')"
    parent=subprocess.Popen([sys.executable,'-c',code])
    child=None
    try:
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            children=Path(f'/proc/{parent.pid}/task/{parent.pid}/children').read_text().split()
            if children:
                child=int(children[0]);time.sleep(.15);break
            time.sleep(.01)
        assert child is not None
        parent.kill();parent.wait()
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            stat=Path(f'/proc/{child}/stat')
            if not stat.exists() or stat.read_text().rsplit(')',1)[1].split()[0]=='Z': break
            time.sleep(.02)
        else: pytest.fail('worker survived parent death')
        assert len(reap(runs,min_age_s=0))==1
        assert not list(runs.iterdir())
    finally:
        if parent.poll() is None: parent.kill();parent.wait()
