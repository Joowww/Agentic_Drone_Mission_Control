"""Focused residual recovery tests: temporary files and fake Docker only."""
import copy
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import rover_residual_reconciliation as r


def program():
    namespace={'__name__':'residual_test'}
    exec(compile(r.CONTAINER_CODE,'<captured residual program>','exec'),namespace)
    return namespace


def idle():
    return {'context':{'boot_id':'current-boot','init_ticks':55,'pid_namespace':'pid:[42]',
                       'net_namespace':'net:[43]','time_namespace':'time:[44]'},
            'processes':[{'pid':1,'start_ticks':55,'ppid':0,'uids':[0]*4,'argv':['bash'],
                          'pid_namespace':'pid:[42]','net_namespace':'net:[43]','time_namespace':'time:[44]'}]}


@pytest.fixture
def records(tmp_path):
    ns=program();ns['ROOT']=str(tmp_path);ns['OWNER_UID']=os.getuid();ns['processes']=idle
    evidence=r.prep.locks.PROJECT_ROOT/'evaluation/rover_recovery_inventory_2026_11_21T090648Z'
    for name in (*ns['NAMES'],ns['DIAGNOSTIC']):
        (tmp_path/name).write_bytes((evidence/name).read_bytes())
        os.utime(tmp_path/name,(1794610907,1794610907))
    return ns,tmp_path


def test_archival_preserves_exact_original_bytes_and_pointer(records):
    ns,root=records;before=ns['capture']();owner='057737c7-cd82-4d9e-82f9-8c6b628fab38'
    result=ns['archive'](before,owner)
    assert result['status']=='RECONCILED'
    for name in ns['NAMES']:
        assert not (root/name).exists()
        assert (Path(result['archive'])/name).read_bytes()==bytes.fromhex(before['files'][name]['bytes_hex'])
    assert ns['read_record'](ns['DIAGNOSTIC'])==before['files'][ns['DIAGNOSTIC']]
    with pytest.raises(FileNotFoundError):ns['archive'](before,owner)


def test_file_changed_before_archival_has_no_effect(records):
    ns,root=records;before=ns['capture']();(root/'tfg_demo.pid').write_text('895')
    with pytest.raises(ValueError):ns['archive'](before,'owner')
    assert not (root/'tfg_residual_archive').exists()
    assert (root/'tfg_demo.processes.json').exists() and (root/'tfg_demo.pid').read_text()=='895'


def test_file_changed_at_last_check_is_preserved(records):
    ns,root=records;before=ns['capture']();original=ns['capture']
    def changed():
        result=original();(root/'tfg_demo.pid').write_text('895');return result
    ns['capture']=changed
    with pytest.raises(ValueError):ns['archive'](before,'owner')
    assert all((root/n).exists() for n in ns['NAMES'])


def test_symlink_or_unknown_bytes_rejected(records):
    ns,root=records;p=root/'tfg_demo.pid';p.unlink();p.symlink_to(root/'tfg_demo.processes.json')
    with pytest.raises(OSError):ns['capture']()


def test_change_after_first_move_preserves_both_versions_and_stops(records):
    ns,root=records;before=ns['capture']();real_os=ns['os']
    def move(*args,**kwargs):
        real_os.rename(*args,**kwargs)
        (root/'tfg_demo.pid').write_text('895')
    ns['os']=SimpleNamespace(**{n:getattr(real_os,n) for n in dir(real_os) if not n.startswith('__')})
    ns['os'].rename=move
    with pytest.raises(ValueError):ns['archive'](before,'owner')
    archived=root/'tfg_residual_archive/owner/tfg_demo.processes.json'
    assert archived.read_bytes()==bytes.fromhex(before['files']['tfg_demo.processes.json']['bytes_hex'])
    assert (root/'tfg_demo.pid').read_text()=='895'
    assert not (root/'tfg_residual_archive/owner/tfg_demo.pid').exists()


def proc_program(extra=None,unknown=False):
    ns=program();rows={1:(55,['bash']),2:(56,['python3','-I','-S','-B','-c','captured'])}
    if extra:rows[894]=extra
    def opened(path,mode='r',*args,**kwargs):
        if path=='/proc/sys/kernel/random/boot_id':return io.StringIO('current-boot')
        pid=int(path.split('/')[2]);kind=path.split('/')[-1]
        if unknown and pid==894:raise PermissionError('UNKNOWN /proc identity')
        ticks,argv=rows[pid]
        if kind=='stat':return io.StringIO(f'{pid} (process) '+' '.join(['S','0']+['0']*17+[str(ticks)]))
        if kind=='status':return io.StringIO('Uid:\t0\t0\t0\t0\n')
        if kind=='cmdline':return io.BytesIO(('\0'.join(argv)+'\0').encode())
        raise AssertionError(path)
    ns['open']=opened
    ns['os']=SimpleNamespace(listdir=lambda _:list(map(str,rows)),getpid=lambda:2,
        readlink=lambda p:{'pid':'pid:[42]','net':'net:[43]','time':'time:[44]'}[p.rsplit('/',1)[1]],path=os.path)
    return ns


def test_complete_idle_inventory_proves_absence():
    assert proc_program()['processes']()==idle()


@pytest.mark.parametrize('ticks,reason',[(2606243,'still live'),(999,'reused')])
def test_live_and_reused_pid_rejected_by_actual_proc_parser(ticks,reason):
    ns=proc_program((ticks,['ardurover']))
    with pytest.raises(ValueError,match=reason):ns['processes']()


def test_unknown_process_read_is_never_absence():
    with pytest.raises(PermissionError):proc_program((2606243,['ardurover']),unknown=True)['processes']()


def test_other_process_and_foreign_owner_rejected():
    ns=proc_program();opened=ns['open']
    def foreign(path,*a,**kw):
        if path=='/proc/1/status':return io.StringIO('Uid:\t1000\t1000\t1000\t1000\n')
        return opened(path,*a,**kw)
    ns['open']=foreign
    with pytest.raises(ValueError,match='identity'):ns['processes']()
    ns=proc_program();opened=ns['open']
    def vehicle(path,*a,**kw):
        if path=='/proc/1/cmdline':return io.BytesIO(b'ardurover\0')
        return opened(path,*a,**kw)
    ns['open']=vehicle
    with pytest.raises(ValueError,match='session process'):ns['processes']()


class FakeDocker:
    def __init__(self,ns):
        self.ns=ns;self.calls=[];self.failure=False
        self.value={'engine_id':'engine','container':{'Id':'a'*64,'Created':'created',
            'Image':'sha256:image','Name':'/tfg-ardupilot-gazebo','State':{'Status':'running','Running':True,
            'Pid':200,'StartedAt':'2026-11-21T08:51:13Z','Paused':False,'Restarting':False,'Dead':False}},
            'image':{'Id':'sha256:image'}}
    def metadata(self,cid):return copy.deepcopy(self.value)
    def query(self,cid,request):
        self.calls.append(request['action'])
        if request['action']=='inspect':return {'status':'OBSERVED','snapshot':self.ns['capture']()}
        if self.failure:raise TimeoutError('uncertain archive delivery')
        result=self.ns['archive'](request['expected'],request['owner_id'])
        result['archive']='/tmp/tfg_residual_archive/'+request['owner_id'];return result


@pytest.fixture
def system(records,monkeypatch):
    ns,root=records;docker=FakeDocker(ns)
    identity={'engine_id':'engine','container_id':'a'*64,'created_at':'created','image_id':'sha256:image','name':'/tfg-ardupilot-gazebo'}
    ref=root/'reference.json';ref.write_text(json.dumps({'environment':identity,'pre_start_state':{'StartedAt':'2026-10-31T13:13:00Z'}}))
    monkeypatch.setattr(r.prep,'IDENTITY_REFERENCE',ref)
    target=json.loads((r.prep.locks.PROJECT_ROOT/'missions/generated/diagnostic_agent_session.json').read_text())
    monkeypatch.setattr(r.prep.lifecycle,'protected_session_state',lambda:{'diagnostic':copy.deepcopy(target),'passive_open':[]})
    monkeypatch.setattr(r.prep.lifecycle,'PASSIVE_SESSION_ROOT',root/'passives')
    monkeypatch.setattr(r.prep.lifecycle,'host_role_processes',lambda:[])
    code={'code':'verified'};monkeypatch.setattr(r,'sources',lambda:copy.deepcopy(code))
    scope=r.inspect_plan('operator',docker=docker,clock=lambda:10);docker.calls=[]
    return docker,scope,code,root


def run(system,declaration=None):
    docker,scope,_,_=system
    return r.apply(scope,declaration or r.authorization(scope),docker=docker,clock=lambda:10)


def test_protected_apply_and_replay_exclusion(system):
    docker,scope,_,root=system
    result=run(system)
    assert result['status']=='RECONCILED' and docker.calls==['inspect','archive']
    assert not (r.prep.locks.LOCK_ROOT/'lifecycle.json').exists()
    assert json.loads(Path(result['operation_path']).read_text())['state']=='RECONCILED'
    assert run(system)['status']=='BLOCKED' and docker.calls.count('archive')==1
    assert all((root/'tfg_residual_archive'/scope['owner_id']/n).exists() for n in docker.ns['NAMES'])


@pytest.mark.parametrize('change',['authorization','expired','source','file','restart','reservation'])
def test_invalid_scope_has_zero_archival_effects(system,change):
    docker,scope,code,root=system;auth=r.authorization(scope)
    if change=='authorization':auth='invalid'
    elif change=='expired':scope['created_monotonic']=-9999;auth=r.authorization(scope)
    elif change=='source':code['code']='changed'
    elif change=='file':(root/'tfg_demo.pid').write_text('895')
    elif change=='restart':docker.value['container']['State']['StartedAt']='2026-11-21T09:00:00Z'
    else:r.prep.locks.atomic_json(r.prep.locks.LOCK_ROOT/'lifecycle.json',{'owner_id':'foreign','state':'UNCONFIRMED'})
    before={n:(root/n).read_bytes() for n in docker.ns['NAMES']}
    assert run(system,auth)['status']=='BLOCKED' and 'archive' not in docker.calls
    assert {n:(root/n).read_bytes() for n in docker.ns['NAMES']}==before


def test_unknown_delivery_keeps_barrier_and_never_retries(system):
    docker,scope,_,_=system;docker.failure=True
    result=run(system)
    assert result['status']=='UNCONFIRMED'
    assert r.prep.locks.restriction()['owner_id']==scope['owner_id']
    assert run(system)['status']=='BLOCKED' and docker.calls.count('archive')==1


def test_invalid_probe_contract_cannot_archive(system,monkeypatch):
    docker,_,_,root=system
    monkeypatch.setattr(docker,'query',lambda *args:{'status':'UNKNOWN','snapshot':{}})
    assert run(system)['status']=='BLOCKED'
    assert all((root/n).exists() for n in docker.ns['NAMES'])
    assert not (root/'tfg_residual_archive').exists()


def test_transport_is_only_isolated_python_and_never_start_stop(monkeypatch):
    calls=[]
    def command(argv,**kwargs):
        calls.append((argv,kwargs));return SimpleNamespace(returncode=0,stdout='{"status":"OBSERVED"}',stderr='')
    monkeypatch.setattr(r.subprocess,'run',command)
    assert r.Docker().query('exact-id',{'action':'inspect'})['status']=='OBSERVED'
    assert calls[0][0]==['docker','exec','-i','exact-id','python3','-I','-S','-B','-c',r.CONTAINER_CODE]
    assert json.loads(calls[0][1]['input'])=={'action':'inspect'}
