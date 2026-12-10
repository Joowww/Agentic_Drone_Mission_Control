"""Host helper import regression; backend and Docker effects are never executed."""
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from ros2_gazebo import simulation_lifecycle as life
from tests.test_rover_session_process_revision import OWNER, EXECUTION


@pytest.mark.parametrize('action',['start','stop'])
def test_actual_backend_context_imports_host_helper(tmp_path,monkeypatch,action):
    from ros2_gazebo import reconciliation_environment
    life.locks.LOCK_ROOT.mkdir(parents=True)
    lease={'profile':'rover_only','owner_id':OWNER,'passive_session_id':OWNER,
           'environment_execution':EXECUTION}
    if action=='stop':lease['closing_passive_session']={'session_id':OWNER}
    (life.locks.LOCK_ROOT/'lifecycle.json').write_text(json.dumps(lease))
    monkeypatch.setattr(reconciliation_environment,'inspect_environment',lambda:{
        **EXECUTION['persistent_identity'],'status':'ACTIVE','state':'running'})
    monkeypatch.setenv('PYTHONPATH','/untrusted/inherited/path')
    actual_run=subprocess.run;calls=[]
    def backend(argv,**kwargs):
        calls.append(argv)
        assert argv==['bash',str(life.SCRIPTS/f'{action}_sim_backend.sh')]
        assert kwargs['cwd']==life.locks.PROJECT_ROOT
        assert kwargs['env']['PYTHONPATH']==':'.join(str(life.locks.PROJECT_ROOT/p) for p in ('.','src','gazebo'))
        # Execute the same file/interpreter/cwd/env as the first host staging
        # command, with --help so no staging, Docker, START or STOP can occur.
        result=actual_run([str(life.locks.PROJECT_ROOT/'.venv/bin/python'),
            str(life.SCRIPTS/'sim_processes.py'),'--help'],cwd=kwargs['cwd'],
            env=kwargs['env'],capture_output=True,text=True,timeout=10)
        assert result.returncode==0,result.stderr
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(life.subprocess,'run',backend)
    assert life._backend(action,False,123,{'pid':456},tmp_path/'backend.log')==0
    assert len(calls)==1


def test_nonpassive_backend_preserves_import_environment(tmp_path,monkeypatch):
    life.locks.LOCK_ROOT.mkdir(parents=True)
    (life.locks.LOCK_ROOT/'lifecycle.json').write_text(json.dumps({'profile':'two_drones'}))
    monkeypatch.setenv('PYTHONPATH','original-nonpassive-value')
    captured=[]
    def backend(argv,**kwargs):
        captured.append(kwargs['env']['PYTHONPATH']);return SimpleNamespace(returncode=0)
    monkeypatch.setattr(life.subprocess,'run',backend)
    assert life._backend('stop',False,123,{'pid':456},tmp_path/'backend.log')==0
    assert captured==['original-nonpassive-value']


def test_installed_package_imports_without_project_path():
    # ros2_gazebo is an installed package now; the old missing-module failure no longer applies.
    env={k:v for k,v in os.environ.items() if k!='PYTHONPATH'}
    result=subprocess.run([str(life.locks.PROJECT_ROOT/'.venv/bin/python'),
        str(life.SCRIPTS/'sim_processes.py'),'--help'],cwd=life.locks.PROJECT_ROOT,
        env=env,capture_output=True,text=True,timeout=10)
    assert result.returncode==0 and 'usage' in result.stdout
