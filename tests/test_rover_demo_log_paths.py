"""One focused regression: output paths, real UID write probes and closed-demo retry."""
import hashlib
import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.test_rover_demo_target import case
from ros2_gazebo import rover_demo_target as d,simulation_lifecycle as life


def test_runtime_paths_and_exact_closed_retry(case,tmp_path):
    _,identity=case
    owner='11111111-1111-4111-8111-111111111111'
    payload=d.passive_payload(owner)
    assert '/evidence/runtime/'+owner in payload
    assert payload.index('check_runtime.py')<payload.index('source /opt/ros')<payload.index('ros2 launch')
    assert 'ROS_LOG_DIR="$TFG_DEMO_RUNTIME/ros"' in payload
    assert '> "$TFG_DEMO_RUNTIME/observer.log"' in payload
    assert '> "$TFG_DEMO_RUNTIME/launch.log"' in payload
    for wrong in ('/evidence/launch.log','/evidence/observer.log','/evidence/trace.jsonl','/evidence/ros'):
        assert wrong not in payload
    assert subprocess.run(['bash','-n'],input=payload,text=True,capture_output=True).returncode==0
    script=d.FOLDER/'check_runtime.py'
    spec=importlib.util.spec_from_file_location('runtime_probe',script)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    base=tmp_path/'runtime';base.mkdir();runtime=base/owner
    check=module.prepare_runtime(runtime,base)
    assert check['effective_uid']==os.geteuid() and check['write_check']=='passed'
    assert (runtime/'runtime-check.json').exists() and not list(runtime.rglob('.write-probe'))
    observer=(d.FOLDER/'observe.py').read_text()
    assert "output=runtime/'trace.jsonl'" in observer
    assert "Path('/evidence/trace.jsonl')" not in observer
    identity['state'].update(Status='exited',Running=False,Pid=0)
    d.EVIDENCE.mkdir()
    with pytest.raises(FileNotFoundError):d.snapshot('start')
    close=life.locks.LOCK_ROOT.parent/'simulation_lifecycle'/owner/'operation.json'
    close.parent.mkdir();closed={'target':d.NAME,'action':'start','state':'FINISHED',
                               'outcome':'CLOSED_INCOMPLETE','identity':identity}
    close.write_text(json.dumps(closed))
    (d.EVIDENCE/'functional-result.json').write_text(json.dumps({'operation_path':str(close)}))
    snap=d.snapshot('start')
    assert snap['previous_close']['sha256']==hashlib.sha256(close.read_bytes()).hexdigest()
    identity['created_at']='another-generation'
    with pytest.raises(life.locks.VehicleBusy):d.snapshot('start')
