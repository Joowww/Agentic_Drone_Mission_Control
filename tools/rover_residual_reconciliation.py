"""Archive exactly two obsolete rover records; never launch or signal processes.

inspect only reads. apply needs a fresh, exact operator declaration and preserves
both original files in a private container directory. Uncertain attempts retain
the existing lifecycle barrier and cannot be replayed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import UUID, uuid4

from tools import recovery_environment as prep

OPERATION = 'RECONCILE_ROVER_RESIDUALS_V1'
PREFIX = 'AUTHORIZE_RECONCILE_ROVER_RESIDUALS'
MAX_AGE = 3600

# One self-contained stdlib program for observation and archival. No project
# imports or installed /tmp helpers execute inside the container.
CONTAINER_CODE = r'''
import hashlib,json,os,stat,sys
ROOT='/tmp'
OWNER_UID=0
NAMES=('tfg_demo.processes.json','tfg_demo.pid')
DIAGNOSTIC='tfg_demo.diagnostic.json'
HASHES={
 'tfg_demo.processes.json':'0ee96170ece7e7327a99d6e2e8612bf821322f6736804fe3630fb3ac1a163fa7',
 'tfg_demo.pid':'eaa1938017b2d55e02387d0837e1b56bc124ae8a17624e10e366bae6c4b9c834',
 'tfg_demo.diagnostic.json':'8fb7dc12ef1574304f150fa8eba7f3fc6ccc6a80192703fc7eee97513677905a'}

def read_record(name):
    path=os.path.join(ROOT,name)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        a=os.fstat(fd)
        if not stat.S_ISREG(a.st_mode) or a.st_uid!=OWNER_UID or a.st_nlink!=1 or a.st_size>16384:
            raise ValueError('Unsafe residual record: '+name)
        data=os.read(fd,16385)
        b=os.fstat(fd);c=os.stat(path,follow_symlinks=False)
        fields=lambda s:[s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
        if fields(a)!=fields(b) or fields(b)!=fields(c) or len(data)!=a.st_size:
            raise ValueError('Record changed during read: '+name)
        return {'sha256':hashlib.sha256(data).hexdigest(),'bytes_hex':data.hex(),'stat':fields(a)}
    finally:os.close(fd)

def processes():
    def context():
        with open('/proc/1/stat') as f:fields=f.read().rpartition(')')[2].split()
        with open('/proc/sys/kernel/random/boot_id') as f:boot=f.read().strip()
        return {'boot_id':boot,'init_ticks':int(fields[19]),
                **{k+'_namespace':os.readlink('/proc/1/ns/'+k) for k in ('pid','net','time')}}
    before=context();rows=[];observer=os.getpid();seen=False
    for name in os.listdir('/proc'):
        if not name.isdigit():continue
        pid=int(name);base='/proc/'+name
        # Any unreadable or concurrently disappearing entry is UNKNOWN, never absence.
        with open(base+'/stat') as f:a=f.read().rpartition(')')[2].split()
        with open(base+'/cmdline','rb') as f:args=[v.decode() for v in f.read().split(b'\0') if v]
        with open(base+'/status') as f:
            status=dict(line.split(':',1) for line in f if ':' in line)
        uids=[int(x) for x in status['Uid'].split()]
        ns={k+'_namespace':os.readlink(base+'/ns/'+k) for k in ('pid','net','time')}
        with open(base+'/stat') as f:b=f.read().rpartition(')')[2].split()
        if a[19]!=b[19] or a[1]!=b[1] or uids!=[0,0,0,0] or ns!={k:before[k] for k in ns}:
            raise ValueError('Unknown or changing process identity: '+name)
        row={'pid':pid,'start_ticks':int(a[19]),'ppid':int(a[1]),'uids':uids,'argv':args,**ns}
        if pid==894:
            raise ValueError('Historical identity still live' if row['start_ticks']==2606243 else 'PID 894 reused; foreign identity')
        if pid==observer:
            if len(args)!=6 or os.path.basename(args[0])!='python3' or args[1:5]!=['-I','-S','-B','-c']:
                raise ValueError('Unexpected observation process')
            seen=True
        elif pid==1 and args in (['bash'],['/bin/bash']) and a[0]!='Z':rows.append(row)
        else:raise ValueError('Other active/unknown session process: '+name)
    if not seen or len(rows)!=1 or context()!=before or rows[0]['start_ticks']!=before['init_ticks']:
        raise ValueError('Incomplete or restarted process namespace')
    return {'context':before,'processes':rows}

def capture():
    before=processes()
    files={name:read_record(name) for name in (*NAMES,DIAGNOSTIC)}
    if any(files[n]['sha256']!=HASHES[n] for n in files):raise ValueError('Unreviewed residual bytes')
    if json.loads(bytes.fromhex(files[NAMES[0]]['bytes_hex']))!={'project':'Agentic_Drone_Mission_Control','identities':[[894,2606243]]}:
        raise ValueError('Unexpected historical identities')
    if json.loads(bytes.fromhex(files[NAMES[1]]['bytes_hex']))!=894:raise ValueError('Unexpected historical PID')
    if processes()!=before or any(read_record(n)!=v for n,v in files.items()):
        raise ValueError('Records/processes changed during observation')
    return {**before,'files':files}

def archive(expected,owner):
    # No directory or file is written until all identities and bytes match.
    if capture()!=expected:raise ValueError('Records or execution changed before archival')
    root=os.path.join(ROOT,'tfg_residual_archive')
    if not os.path.lexists(root):os.mkdir(root,0o700)
    a=os.lstat(root)
    if not stat.S_ISDIR(a.st_mode) or a.st_uid!=OWNER_UID or a.st_mode&0o077:
        raise ValueError('Unsafe archive directory')
    destination=os.path.join(root,owner)
    os.mkdir(destination,0o700) # exclusive one-shot destination; never overwrite/retry
    root_fd=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    dst_fd=os.open(destination,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for name in NAMES:
            remaining=NAMES[NAMES.index(name):]
            if (any(read_record(n)!=expected['files'][n] for n in remaining)
                    or read_record(DIAGNOSTIC)!=expected['files'][DIAGNOSTIC]
                    or processes()!={k:expected[k] for k in ('context','processes')}):
                raise ValueError('Record/process changed immediately before archival')
            # Only these two names move. All originals remain on the same filesystem.
            os.rename(name,name,src_dir_fd=root_fd,dst_dir_fd=dst_fd)
            moved=read_record('tfg_residual_archive/'+owner+'/'+name)
            old=expected['files'][name]
            # rename changes ctime, but must preserve inode, mode, owner, mtime and bytes.
            if moved['sha256']!=old['sha256'] or moved['bytes_hex']!=old['bytes_hex'] or moved['stat'][:-1]!=old['stat'][:-1]:
                raise ValueError('Archived identity/bytes uncertain; preserve archive and barrier')
        if any(os.path.lexists(os.path.join(ROOT,n)) for n in NAMES):raise ValueError('Residual path reappeared')
        if read_record(DIAGNOSTIC)!=expected['files'][DIAGNOSTIC] or processes()!={k:expected[k] for k in ('context','processes')}:
            raise ValueError('Diagnostic/execution changed after archival')
        if set(os.listdir(destination))!=set(NAMES):raise ValueError('Archive membership uncertain')
        os.fsync(dst_fd);os.fsync(root_fd)
        return {'status':'RECONCILED','archive':destination,'preserved_sha256':{n:expected['files'][n]['sha256'] for n in NAMES}}
    finally:os.close(dst_fd);os.close(root_fd)

def main():
    request=json.load(sys.stdin)
    if request['action']=='inspect':result={'status':'OBSERVED','snapshot':capture()}
    elif request['action']=='archive':
        from uuid import UUID
        owner=request['owner_id']
        if str(UUID(owner))!=owner:raise ValueError('Canonical owner required')
        result=archive(request['expected'],owner)
    else:raise ValueError('Unknown residual action')
    print(json.dumps(result))

if __name__=='__main__':main()
'''


class Docker(prep.Docker):
    def query(self, cid, request):
        result = subprocess.run(['docker', 'exec', '-i', cid, 'python3', '-I', '-S', '-B', '-c', CONTAINER_CODE],
                                input=json.dumps(request), capture_output=True, text=True, timeout=15)
        if result.returncode or len(result.stdout)>131072:
            raise ValueError('Residual operation failed/uncertain: '+result.stderr[-1200:])
        return json.loads(result.stdout)


def sources():
    return {**prep.source_hashes(), 'tools/rover_residual_reconciliation.py':
            hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def _metadata(docker, identity):
    value=docker.metadata(identity['container_id']);c=value['container'];s=c['State']
    actual={'engine_id':value['engine_id'],'container_id':c['Id'],'created_at':c['Created'],
            'image_id':c['Image'],'name':c['Name']}
    if (actual!=identity or value['image']['Id']!=identity['image_id'] or s.get('Status')!='running'
            or s.get('Running') is not True or type(s.get('Pid')) is not int or s['Pid']<=0
            or any(s.get(k) is not False for k in ('Paused','Restarting','Dead'))):
        raise ValueError('Exact running container identity required')
    return value


def _observe(docker, identity):
    before=_metadata(docker,identity)
    result=docker.query(identity['container_id'],{'action':'inspect'})
    if result.get('status')!='OBSERVED' or type(result.get('snapshot')) is not dict:
        raise ValueError('Positive complete residual observation required')
    if _metadata(docker,identity)!=before:raise ValueError('Container changed during observation')
    snapshot=result['snapshot']
    target=prep.lifecycle.protected_session_state()['diagnostic']
    if not target or target['state']!='CLOSED':raise ValueError('Historical session not closed')
    from tools.rover_xrce_trace.session_precheck import _recorded
    pointer=json.loads(bytes.fromhex(snapshot['files']['tfg_demo.diagnostic.json']['bytes_hex']))
    if _recorded(pointer)!=target['descriptor']:raise ValueError('Historical pointer differs')
    historical=json.loads(prep.IDENTITY_REFERENCE.read_text())['pre_start_state']['StartedAt']
    if historical==before['container']['State']['StartedAt']:raise ValueError('No independent later execution')
    from datetime import datetime
    started=datetime.fromisoformat(before['container']['State']['StartedAt'].replace('Z','+00:00')).timestamp()
    if any(row['stat'][-2]>=started*1e9 for row in snapshot['files'].values()):
        raise ValueError('Record is not older than current execution')
    return before,snapshot


def inspect_plan(operator, *, docker=None, clock=time.monotonic):
    if not isinstance(operator,str) or not operator or any(c.isspace() for c in operator):raise ValueError('Operator required')
    docker=docker or Docker();identity=json.loads(prep.IDENTITY_REFERENCE.read_text())['environment']
    with prep._mutexes():
        protected=prep._admission();code=sources()
        metadata,snapshot=_observe(docker,identity)
        if prep._admission()!=protected or sources()!=code:raise ValueError('Protected state/sources changed')
        return {'schema':'tfg.rover-residual-scope/1','operation':OPERATION,'owner_id':str(uuid4()),
                'operator_id':operator,'created_monotonic':clock(),'max_age_s':MAX_AGE,
                'host_boot_id':prep.locks.process_identity()['boot_id'],'identity':identity,
                'metadata':metadata,'snapshot':snapshot,'sources':code,'protected_sha256':protected,
                'effect':'ARCHIVE_EXACT_TWO_RECORDS_PRESERVE_BYTES','movement_authorized':False}


def authorization(scope):
    return f'{PREFIX} {scope["operator_id"]} {prep.digest(scope)}'


def apply(scope, declaration, *, docker=None, clock=time.monotonic):
    docker=docker or Docker();claimed=False;dispatched=False
    try:
        fields={'schema','operation','owner_id','operator_id','created_monotonic','max_age_s','host_boot_id',
                'identity','metadata','snapshot','sources','protected_sha256','effect','movement_authorized'}
        if (set(scope)!=fields or scope['schema']!='tfg.rover-residual-scope/1' or scope['operation']!=OPERATION
                or declaration!=authorization(scope) or scope['max_age_s']!=MAX_AGE
                or type(scope['created_monotonic']) not in (int,float)
                or not 0<=clock()-scope['created_monotonic']<=MAX_AGE or scope['sources']!=sources()
                or scope['host_boot_id']!=prep.locks.process_identity()['boot_id']
                or scope['movement_authorized'] is not False or scope['effect']!='ARCHIVE_EXACT_TWO_RECORDS_PRESERVE_BYTES'
                or str(UUID(scope['owner_id']))!=scope['owner_id']):raise ValueError('Exact fresh authorization/sources required')
        with prep._mutexes():
            if scope['identity']!=json.loads(prep.IDENTITY_REFERENCE.read_text())['environment']:raise ValueError('Identity changed')
            if prep._admission()!=scope['protected_sha256']:raise ValueError('Protected state changed')
            folder=prep.locks.LOCK_ROOT.parent/'residual_reconciliation'/scope['owner_id']
            if os.path.lexists(folder):raise ValueError('Already claimed; never retry')
            metadata,snapshot=_observe(docker,scope['identity'])
            if metadata!=scope['metadata'] or snapshot!=scope['snapshot'] or sources()!=scope['sources']:
                raise ValueError('Records/execution/sources changed')
            if os.path.lexists(folder.parent):prep.lifecycle._real_directory(folder.parent,'residual registry')
            folder.mkdir(parents=True,mode=0o700)
            record={'kind':OPERATION,'owner_id':scope['owner_id'],'state':'RECONCILING','scope':scope,
                    'scope_sha256':prep.digest(scope),'process':prep.locks.process_identity(),'movement_authorized':False}
            lease=prep.locks.LOCK_ROOT/'lifecycle.json';claimed=True
            try:
                prep.locks.atomic_json(lease,record);prep.locks.atomic_json(folder/'operation.json',record)
                dispatched=True
                result=docker.query(scope['identity']['container_id'],{'action':'archive','owner_id':scope['owner_id'],'expected':snapshot})
                expected_hashes={n:snapshot['files'][n]['sha256'] for n in ('tfg_demo.processes.json','tfg_demo.pid')}
                if (result.get('status')!='RECONCILED' or result.get('preserved_sha256')!=expected_hashes
                        or result.get('archive')!='/tmp/tfg_residual_archive/'+scope['owner_id']
                        or _metadata(docker,scope['identity'])!=metadata or sources()!=scope['sources']):
                    raise ValueError('Archival result/execution uncertain')
                if prep.lifecycle._read_protected_record(lease,'residual lease')!=record:raise ValueError('Lease changed')
                # Use the existing session view while our own barrier is present.
                protected=prep.lifecycle.protected_session_state()
                closed={n:prep.lifecycle._read_protected_record(prep.lifecycle.PASSIVE_SESSION_ROOT/n,n)
                        for n in prep.lifecycle._list_protected_dir(prep.lifecycle.PASSIVE_SESSION_ROOT,'passive registry') or ()}
                if prep.digest({'sessions':protected,'closed_passive_records':closed})!=scope['protected_sha256']:
                    raise ValueError('Historical session state changed')
                if any(os.path.lexists(prep.locks.LOCK_ROOT/n) for n in prep.lifecycle.LOCK_RECORDS if n!='lifecycle.json'):
                    raise ValueError('Reservation appeared during archival')
                prep.locks.atomic_json(folder/'operation.json',{**record,'state':'RECONCILED','result':result})
                lease.unlink() # only this operation's verified barrier
                return {**result,'operation_path':str(folder/'operation.json'),'movement_authorized':False}
            except BaseException as exc:
                uncertain={**record,'state':'UNCONFIRMED','reason':str(exc)}
                prep.locks.atomic_json(folder/'operation.json',uncertain)
                if prep.lifecycle._read_protected_record(lease,'residual lease')==record:prep.locks.atomic_json(lease,uncertain)
                if isinstance(exc,(KeyboardInterrupt,SystemExit)):raise
                return {'status':'UNCONFIRMED','reason':str(exc),'retry_allowed':False}
    except (OSError,ValueError,KeyError,TypeError,prep.locks.VehicleBusy,subprocess.SubprocessError) as exc:
        return {'status':'UNCONFIRMED' if dispatched else 'BLOCKED','reason':str(exc),'claim_created':claimed,'retry_allowed':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('inspect','apply'));parser.add_argument('--operator')
    parser.add_argument('--out',type=Path);parser.add_argument('--scope',type=Path);parser.add_argument('--authorization')
    args=parser.parse_args()
    if args.action=='inspect':
        if not args.out or args.out.exists():parser.error('New output file required')
        scope=inspect_plan(args.operator)
        with args.out.open('x') as f:json.dump(scope,f,indent=2)
        print(json.dumps({'status':'AWAITING_AUTHORIZATION','scope_sha256':prep.digest(scope),'authorization':authorization(scope)}))
        return 0
    if not args.scope:parser.error('Scope required')
    result=apply(json.loads(args.scope.read_text()),args.authorization);print(json.dumps(result))
    return 0 if result['status']=='RECONCILED' else 1


if __name__=='__main__':raise SystemExit(main())
