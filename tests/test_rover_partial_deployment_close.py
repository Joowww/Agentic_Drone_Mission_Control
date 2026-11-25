"""Exact partial-deployment closure; temporary records, no real Docker."""
import copy
import hashlib
import json
import sys

import pytest
from tools import simulation_lifecycle as l,recovery_environment as prep
from tests import test_rover_prelaunch_close as base
from tests.test_rover_prelaunch_close import case

OWNER='f58126f9-779f-45ff-bed1-542a8b59dcd6'
PARTIAL_FILES=l._partial_deployment_files


@pytest.fixture
def partial_case(monkeypatch,request):
    monkeypatch.setattr(base,'OWNER',OWNER)
    world=request.getfixturevalue('case')
    retained={'stage':'DEPLOYMENT_FAILED_BEFORE_PROCESS_START','retained':{'files':{'launch':'verified'}},'baseline_sha256':'old'}
    monkeypatch.setattr(l,'_partial_deployment_files',lambda original,reference:copy.deepcopy(retained))
    return world,retained


def test_exact_partial_failure_closes_without_deleting_retained_files(partial_case):
    (root,paths,_,_),retained=partial_case
    old={str(p):p.read_bytes() for p in paths}
    r=l.inspect_prelaunch_close(OWNER,'operator')
    assert r['scope']['snapshot']['kind']==l.PARTIAL_DEPLOYMENT_CLOSE_KIND
    assert r['scope']['snapshot']['partial_deployment']==retained
    done=l.close_prelaunch(r['scope'],r['required_authorization'])
    assert done['status']=='CLOSED_PARTIAL_DEPLOYMENT' and done['signals_sent']==0
    assert l._read_passive_session(OWNER)['prelaunch_outcome']==l.PARTIAL_DEPLOYMENT_CLOSE_KIND
    assert not (l.locks.LOCK_ROOT/'lifecycle.json').exists()
    assert (root/'operation.json').read_bytes()==old[str(root/'operation.json')]


def test_partial_integrity_change_blocks_without_releasing(partial_case):
    (root,_,_,_),retained=partial_case;r=l.inspect_prelaunch_close(OWNER,'operator')
    before=(l.locks.LOCK_ROOT/'lifecycle.json').read_bytes();retained['baseline_sha256']='changed'
    assert l.close_prelaunch(r['scope'],r['required_authorization'])['status']=='BLOCKED'
    assert (l.locks.LOCK_ROOT/'lifecycle.json').read_bytes()==before
    assert not (root/'prelaunch-close-claim').exists()


def test_import_failure_declaration_cannot_authorize_partial_deployment(partial_case):
    r=l.inspect_prelaunch_close(OWNER,'operator')
    wrong='AUTHORIZE_PRELAUNCH_START_CLOSE operator old-owner old-import-hash'
    assert l.close_prelaunch(r['scope'],wrong)['status']=='BLOCKED'


@pytest.mark.parametrize('change',['valid','project_owner','foreign_owner','launch_hash','old_helper','protection','execution'])
def test_actual_partial_file_gate_validates_both_launches_and_old_helpers(partial_case,monkeypatch,change):
    world,_=partial_case;root,_,_,lease=world
    reference=json.loads((root/'rover_environment_reference.json').read_text())
    baseline=json.loads((l.locks.PROJECT_ROOT/'evaluation/rover_passive_start_permission_2026_11_22/diagnosis.json').read_text())
    class Docker:
        def __init__(self):self.reads=0
        def metadata(self,cid):
            self.reads+=1;return {'cid':cid,'execution':'changed' if change=='execution' and self.reads>1 else 'same'}
        def _json(self,argv):
            if argv[0]=='inspect':return None
            names=json.loads(argv[-1]);files={}
            for name in names:
                if name in baseline['permissions']['paths']:
                    files[name]={**baseline['permissions']['paths'][name],'sha256':hashlib.sha256(b'old').hexdigest(),'bytes_hex':b'old'.hex()}
                else:
                    launch=(l.locks.PROJECT_ROOT/'simulation/ros2_gazebo/launch/tfg_rover_only.launch.py').read_bytes()
                    files[name]={'sha256':reference['launch_sha256'],'uid':0,'mtime_ns':int(l._wall(lease['started_at'])*1e9),'bytes_hex':launch.hex()}
            if change=='launch_hash':files[names[0]]['sha256']='changed'
            if change=='project_owner':files[names[0]]['uid']=baseline['permissions']['paths']['/tmp/tfg_sim_processes.py']['uid']
            if change=='foreign_owner':files[names[0]]['uid']=123456
            if change=='old_helper':files['/tmp/tfg_sim_processes.py']['inode']+=1
            return {'euid':0,'protected_regular':'0' if change=='protection' else '2','files':files}
    monkeypatch.setattr(prep,'Docker',Docker);monkeypatch.setattr(l,'assert_environment_execution',lambda _:None)
    if change in ('valid','project_owner'):assert PARTIAL_FILES(lease,reference)['stage']=='DEPLOYMENT_FAILED_BEFORE_PROCESS_START'
    else:
        with pytest.raises(l.locks.VehicleBusy):PARTIAL_FILES(lease,reference)
