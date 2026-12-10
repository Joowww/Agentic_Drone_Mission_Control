
"""Demo-only parameter transaction. No effects on import; no ARM/control API."""
import json,time,subprocess,math,os,stat,hashlib
from pathlib import Path
from uuid import UUID,uuid4
from contextlib import contextmanager
from datetime import datetime,timezone
from mission_control.persistence.artifact_store import fingerprint
from ros2_gazebo import rover_demo_target as target
from ros2_gazebo.rover_control import RoverControlError
from ros2_gazebo.rover_motion_binding import require_current
from ros2_gazebo.reconciliation_environment import active_execution_identity
from ros2_gazebo.rover_passive_validation import correlate_rpc_v2
CONTRACT={'parameter':'GUID_TIMEOUT','initial':3.0,'temporary':2.0,'restore':3.0,'domain':87,'simulation_only':True,'movement_authorized':False}
class RestorationUnverified(RoverControlError):pass

def check(ok,message):
    if not ok:raise RoverControlError(message)


MIN_EVIDENCE_FREE_BYTES=16*1024*1024

class EvidenceStore:
    """Host-owned persistent evidence, separate from container-owned runtime."""
    def __init__(self,scope):
        self.scope=scope
        sid=scope['owner_id']
        check(str(UUID(sid))==sid,'Canonical evidence session UUID required')
        self.path=target.EVIDENCE/'host-transcripts'/sid
        self.manifest={'schema':'tfg.guid-timeout-evidence/1','session_id':sid,
                       'scope_sha256':fingerprint(scope),'runtime_path':str(target.EVIDENCE/'runtime'/sid)}
        with self.directory() as fd:
            try:existing=self.read(fd,'session.json')
            except FileNotFoundError:self.write_at(fd,'session.json',self.manifest)
            else:check(existing==self.manifest,'Evidence belongs to another scope/session')

    @contextmanager
    def directory(self):
        check(self.path.is_absolute(),'Absolute persistent evidence path required')
        fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
        try:
            parts=self.path.parts[1:]
            for i,part in enumerate(parts):
                private=i>=len(parts)-2
                if private:
                    try:os.mkdir(part,mode=0o700,dir_fd=fd)
                    except FileExistsError:pass
                child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                os.close(fd);fd=child;info=os.fstat(fd)
                check(info.st_uid in (0,os.geteuid()),'Unexpected evidence ancestor owner')
                check(not info.st_mode&0o022 or info.st_uid==0 and info.st_mode&stat.S_ISVTX,'Writable evidence ancestor')
                if private:check(info.st_uid==os.geteuid() and stat.S_IMODE(info.st_mode)==0o700,'Evidence directory must be private and host-owned')
            v=os.fstatvfs(fd)
            check(v.f_bavail*v.f_frsize>=MIN_EVIDENCE_FREE_BYTES,'Insufficient persistent evidence space')
            yield fd
        finally:os.close(fd)

    @staticmethod
    def read(fd,name):
        f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd)
        with os.fdopen(f,'rb') as stream:
            info=os.fstat(stream.fileno())
            check(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid() and stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1,'Unexpected evidence file properties')
            data=stream.read(4*1024*1024+1)
            check(len(data)<=4*1024*1024,'Evidence file exceeds limit')
            return json.loads(data)

    @staticmethod
    def write_at(fd,name,value):
        data=(json.dumps(value,indent=2,allow_nan=False)+'\n').encode()
        check(len(data)<=4*1024*1024,'Evidence file exceeds limit')
        try:EvidenceStore.read(fd,name)
        except FileNotFoundError:pass
        temporary='.'+name+'.'+uuid4().hex
        f=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        try:
            with os.fdopen(f,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            os.replace(temporary,name,src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd)
        finally:
            try:os.unlink(temporary,dir_fd=fd)
            except FileNotFoundError:pass
        return hashlib.sha256(data).hexdigest()

    def write(self,name,value):
        check(name in ('guid-timeout-transcript.json','guid-timeout-result.json','offline-write-check.json'),'Unexpected evidence filename')
        with self.directory() as fd:
            check(self.read(fd,'session.json')==self.manifest,'Evidence session binding changed')
            digest=self.write_at(fd,name,value)
            check(self.read(fd,name)==value,'Evidence readback failed')
            self.write_at(fd,name+'.sha256.json',{'file':name,'sha256':digest,'session_id':self.scope['owner_id']})
            return digest

RESTORE_CONTRACT={'parameter':'GUID_TIMEOUT','restore':3.0,'accepted_current':[2.0,3.0],'simulation_only':True,'movement_authorized':False}


def declarations(scope):
    if 'restore_contract' in scope:
        # Incident restore-only START (shared EEPROM left GUID_TIMEOUT possibly at 2): ONE grant, own role.
        check(scope.get('restore_contract')==RESTORE_CONTRACT and scope.get('target')==target.NAME and scope.get('action')=='start'
              and 'diagnostic_sha256' in scope and 'control_contract' not in scope and 'parameter_contract' not in scope,
              'Exact restore-only START scope required')
        return {'restore':'AUTHORIZE_ROVER_DEMO_GUID_TIMEOUT_RESTORE '+scope['operator_id']+' '+fingerprint({'role':'incident_restore','start_scope':scope})}
    return _declarations(scope)


def _declarations(scope):
    # Parameter-only START, or the combined motion START (control_contract + parameter_contract, diagnostic):
    # the scope is part of the fingerprint, so a grant of one kind never validates the other.
    combined='control_contract' in scope and 'diagnostic_sha256' in scope
    check(scope.get('parameter_contract')==CONTRACT and scope.get('target')==target.NAME and scope.get('action')=='start' and ('control_contract' not in scope or combined),'Exact parameter START scope required')
    # In the combined scope the control grants already use role 'restore' (policy): namespace the GUID roles
    # so every one of the seven declarations has its own fingerprint, not only its own prefix.
    tag='guid_' if combined else ''
    return {role:prefix+' '+scope['operator_id']+' '+fingerprint({'role':tag+role,'start_scope':scope}) for role,prefix in [('change','AUTHORIZE_ROVER_DEMO_GUID_TIMEOUT'),('restore','AUTHORIZE_ROVER_DEMO_GUID_TIMEOUT_RESTORE')]}

def fence(scope,identity):
    target.policies()
    check(datetime.now(timezone.utc)<datetime.fromisoformat(scope['expires_at_utc']),'Parameter grant expired')
    check(scope['host_boot_id']==target.life.locks.process_identity()['boot_id'],'Host boot changed')
    check(target.files()==scope['snapshot']['binding'],'Protected code/configuration changed')
    g=target.life.locks.infrastructure_restriction()
    check(isinstance(g,dict) and g.get('state')=='EXECUTING' and g.get('kind')=='SIMULATION_LIFECYCLE' and g.get('target')==target.NAME and g.get('scope')==scope and g.get('owner_id')==scope['owner_id'] and g.get('process')==target.life.locks.process_identity() and g.get('runtime_identity')==identity,'Missing exact parameter lifecycle lease')
    check(0<=time.monotonic()-g['started_monotonic']<260,'Insufficient restoration/close time')
    check(target.metadata()==identity and identity['state']['Running'] and identity['state']['Pid']>0,'Runtime generation changed')
    check(identity['container_id']==scope['snapshot']['identity']['container_id'] and identity['image_id']==target.IMAGE and identity['name']=='/'+target.NAME,'Wrong parameter target')

def number(v):
    check(not isinstance(v,bool) and isinstance(v,(int,float)) and math.isfinite(v),'Invalid parameter value')
    return float(v)

def verify_set(request,reply,events,writer):
    check(request.get('accepted') and reply.get('successful') is True,'Set not accepted')
    key=request['request_identity'];check(reply['related_identity']==key and reply['request_identity']==key,'Unrelated response')
    check(request['client_instance']==reply['client_instance'] and request['client_process']==reply['client_process'] and request['client_process']['boot_id']==writer['boot_id'],'Client generation/boot changed')
    check(request.get('metadata_source')=='FASTDDS_WRITE_PARAMS' and reply.get('metadata_source')=='FASTDDS_SAMPLE_INFO' and 0<request['sent_steady_ns']<=reply['received_steady_ns'],'Missing native metadata/time')
    check(reply.get('parameter')=='GUID_TIMEOUT' and reply.get('requested_value') in (2.,3.),'Unexpected parameter')
    ctx=('pid','process_start_ticks','boot_id','client_instance','client_key','session_id')
    scoped=[e for e in events if all(str(e.get(k))==str(writer[k]) for k in ctx)]
    req=[e for e in scoped if e.get('event')=='rpc_request' and e.get('request_identity')==key and e.get('accepted')]
    rep=[e for e in scoped if e.get('event')=='rpc_reply' and e.get('request_identity')==key and e.get('written_identity')==reply['sample_identity'] and e.get('accepted')]
    check(len(req)==len(rep)==1,'Missing/ambiguous native Set correlation')
    check(all(req[0][k]==rep[0][k] for k in ('attempt','object_id','entity_kind','replier_reader_guid','replier_writer_guid')),'Set replier incarnation differs')
    created=[e for e in scoped if e.get('event')=='replier_created' and e.get('attempt')==rep[0]['attempt'] and e.get('object_id')==rep[0]['object_id'] and e.get('request_topic')=='rq/ap/v3/set_parametersRequest' and e.get('reply_topic')=='rr/ap/v3/set_parametersReply' and e.get('domain')==87 and e.get('request_type')=='rcl_interfaces::srv::dds_::SetParameters_Request_' and e.get('reply_type')=='rcl_interfaces::srv::dds_::SetParameters_Response_']
    committed=[e for e in scoped if e.get('event')=='entity_commit' and e.get('attempt')==rep[0]['attempt'] and e.get('committed') is True]
    check(len(created)==len(committed)==1 and created[0]['sequence']<committed[0]['sequence']<req[0]['sequence']<rep[0]['sequence'],'Uncommitted parameter replier')
    check(created[0]['writer_guid']==reply['sample_identity']['writer_guid'] and req[0]['replier_reader_guid']==created[0]['reader_guid'] and rep[0]['replier_writer_guid']==created[0]['writer_guid'],'Server generation changed')

INSTALL_AUTHORITY="""import json,sys,os
from pathlib import Path
from uuid import UUID
v=json.load(sys.stdin);sid=v['session_id'];assert str(UUID(sid))==sid
p=Path('/tmp/tfg_diagnostic_agents')/sid/'guid-timeout-authority.json'
assert not p.is_symlink()
if not p.exists():
 fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400)
 with os.fdopen(fd,'w') as f:json.dump(v,f);f.flush();os.fsync(f.fileno())
else:
 old=json.loads(p.read_text());assert old['session_id']==sid and old['declarations']==v['declarations']
"""
class _NativeTransport:
    def __init__(self,scope,identity,writer,approved):
        self.scope,self.identity,self.writer,self.approved=scope,identity,writer,approved
        self.runtime=target.EVIDENCE/'runtime'/scope['owner_id'];self.records=[]
        self.evidence=EvidenceStore(scope)
    def call(self,action):
        check(self.approved==declarations(self.scope),'Parameter grants changed')
        check(action in ('read','set2','restore3'),'Forbidden parameter operation');fence(self.scope,self.identity)
        check('restore_contract' not in self.scope or action in ('read','restore3'),'Restore-only scope never writes 2')
        if action!='read':
            # The authority file is written ONCE (INSTALL_AUTHORITY never refreshes it). It must therefore cover the
            # restoration at the end of the lease, not 90 s after the change: a route held GUID_TIMEOUT=2 for ~150 s
            # and restore3 was refused as expired (25/11 fe03b239). fence() already bounds the lease at 260 s.
            g=target.life.locks.infrastructure_restriction()
            a={'session_id':self.scope['owner_id'],'target':target.NAME,'container_id':self.identity['container_id'],'image_id':self.identity['image_id'],'host_boot_id':self.scope['host_boot_id'],'expires_monotonic':float(g['started_monotonic'])+260.,'change_approved':True,'restore_approved':True,'declarations':self.approved}
            subprocess.run(['docker','exec','-i',self.identity['container_id'],'python3','-B','-c',INSTALL_AUTHORITY],input=json.dumps(a),capture_output=True,text=True,timeout=4,check=True)
        cmd='source /opt/ros/humble/setup.bash; source /root/ardu_ws/install/setup.bash; export FASTRTPS_DEFAULT_PROFILES_FILE=/demo/config/fastdds-loopback.xml; export FASTDDS_DEFAULT_PROFILES_FILE=$FASTRTPS_DEFAULT_PROFILES_FILE; exec /demo/config/native/rover_guid_timeout_worker --session-id "$1" --action "$2"'
        p=subprocess.run(['docker','exec',self.identity['container_id'],'bash','--noprofile','--norc','-c',cmd,'worker',self.scope['owner_id'],action],capture_output=True,text=True,timeout=8)
        self.records.append({'action':action,'returncode':p.returncode,'stdout':p.stdout,'stderr':p.stderr})
        self.evidence.write('guid-timeout-transcript.json',self.records)
        check(p.returncode==0,'Native operation failed')
        rows=[json.loads(l) for l in p.stdout.splitlines() if l.strip()];req=[e for e in rows if e.get('event')=='rpc_request'];rep=[e for e in rows if e.get('event')=='rpc_reply']
        check(len(req)==len(rep)==1,'Missing or ambiguous response')
        check(req[0]['session_id']==rep[0]['session_id']==self.scope['owner_id'] and req[0]['client_process']==rep[0]['client_process'],'Native client/session changed')
        events=[]
        for line in (self.runtime/'launch.log').read_text().splitlines():
            if 'TFG_IDENTITY_TRACE ' in line:events.append(json.loads(line.split('TFG_IDENTITY_TRACE ',1)[1]))
        if action=='read':
            c=correlate_rpc_v2(req[0],rep[0],events,self.writer)
            check(c['state']=='PER_RESPONSE_METADATA_TO_XRCE_OBSERVED','Unverified parameter read')
            check(rep[0]['values'].get('MAV_SYSID')==3 and rep[0]['values'].get('DDS_USE_NS')==1,'Wrong vehicle or namespace')
            answer=number(rep[0]['values']['GUID_TIMEOUT'])
        else:
            verify_set(req[0],rep[0],events,self.writer);answer=rep[0]['requested_value']
            check(answer==(2. if action=='set2' else 3.),'Wrong requested parameter value')
        fence(self.scope,self.identity);return answer
    def read(self):return self.call('read')
    def set2(self):return self.call('set2')
    def restore3(self):return self.call('restore3')

def run(scope,identity,approved,*,binding,environment,writer,live_facts,verify_limits):
    check(approved==declarations(scope),'Independent change AND restoration grants required')
    fence(scope,identity)
    check(environment==active_execution_identity({**identity,'status':'ACTIVE'},identity['container_boot_id']),'Binding environment differs from current runtime')
    require_current(binding,lifecycle_id=scope['owner_id'],environment_execution=environment,host_boot_id=scope['host_boot_id'])
    check(callable(live_facts) and callable(verify_limits),'Fresh stationary proof and limits assessment required')
    def safe():
        fence(scope,identity);f=live_facts()
        check(f.get('session_id')==scope['owner_id'] and f.get('armed') is False and 0<=number(f.get('speed_mps'))<=.02 and 0<=time.monotonic()-number(f.get('observed_monotonic'))<=1.5,'Not freshly disarmed/stationary')
    safe();t=_NativeTransport(scope,identity,writer,approved);changed=False
    result={'status':'FAILED','parameter':'GUID_TIMEOUT','restored':False,'movement_authorized':False}
    evidence=EvidenceStore(scope)
    result['evidence_path']=str(evidence.path)
    result['runtime_path']=str(target.EVIDENCE/'runtime'/scope['owner_id'])
    try:
        check(t.read()==3.,'Initial GUID_TIMEOUT must be 3; no write made')
        safe();changed=True # write may have happened even if its ACK is lost
        result.update(status='CHANGE_PENDING',original_readback=3.,temporary_requested=2.,restoration_owed=True)
        evidence.write('guid-timeout-result.json',result)
        t.set2();check(t.read()==2.,'Readback of 2 failed')
        safe();check(verify_limits() is True,'Cadence/runaway assessment failed')
        result.update(status='VERIFIED_TEMPORARY_CHANGE',temporary_readback=2.)
    except Exception as e:result.update(status='FAILED',reason=type(e).__name__+': '+str(e))
    finally:
        if changed:
            try:
                safe()
                if t.read()!=3.:t.restore3()
                check(t.read()==3.,'Restoration readback failed');result.update(restored=True,restoration_owed=False)
            except Exception as e:
                result.update(status='RESTORATION_UNVERIFIED',reason=type(e).__name__+': '+str(e));evidence.write('guid-timeout-result.json',result)
                raise RestorationUnverified('Keep reservation UNCONFIRMED; protected close must still stop demo') from e
        else:result['restoration_not_required']=True
    evidence.write('guid-timeout-result.json',result);return result


@contextmanager
def held(scope,identity,approved,*,environment,writer,live_facts,on_values=None):
    """GUID_TIMEOUT=2 for the body of a combined motion START, restored to 3 in finally (priority over the body).

    Same transport, fences, stationary proof and evidence as run(); yields the correlated readback values.
    A failed restoration raises RestorationUnverified so the lease stays UNCONFIRMED."""
    check(approved==declarations(scope) and 'control_contract' in scope,'Combined motion scope and both GUID grants required')
    fence(scope,identity)
    check(environment==active_execution_identity({**identity,'status':'ACTIVE'},identity['container_boot_id']),'Binding environment differs from current runtime')
    def safe():
        fence(scope,identity);f=live_facts()
        check(f.get('session_id')==scope['owner_id'] and f.get('armed') is False and 0<=number(f.get('speed_mps'))<=.02 and 0<=time.monotonic()-number(f.get('observed_monotonic'))<=1.5,'Not freshly disarmed/stationary')
    safe();t=_NativeTransport(scope,identity,writer,approved);changed=False
    result={'status':'FAILED','parameter':'GUID_TIMEOUT','restored':False,'movement_authorized':False,'mode':'HELD_FOR_MOTION'}
    evidence=EvidenceStore(scope);result['evidence_path']=str(evidence.path)
    body_error=None
    try:
        initial=t.read();owed='restoration_owed_sha256' in scope
        # A recorded debt (shared EEPROM left at 2 by an earlier incident) is accepted as the starting value;
        # it is restored to 3 in finally exactly like a fresh change. Anything else: no write.
        check(initial==3. or (owed and initial==2.),'Initial GUID_TIMEOUT must be 3 (or 2 with a recorded debt); no write made')
        safe();changed=True
        result.update(status='CHANGE_PENDING',original_readback=initial,temporary_requested=2.,restoration_owed=True)
        evidence.write('guid-timeout-result.json',result)
        if initial!=2.:t.set2()
        check(t.read()==2.,'Readback of 2 failed')
        result.update(status='HELD_AT_2',temporary_readback=2.)
        evidence.write('guid-timeout-result.json',result)
        values=on_values() if on_values else None
        yield values
        result.update(status='VERIFIED_HELD_CHANGE')
    except BaseException as e:
        body_error=e;result.update(status='FAILED',reason=type(e).__name__+': '+str(e)[:300])
    finally:
        if changed:
            try:
                safe()
                if t.read()!=3.:t.restore3()
                check(t.read()==3.,'Restoration readback failed');result.update(restored=True,restoration_owed=False)
            except Exception as e:
                result.update(status='RESTORATION_UNVERIFIED',reason=type(e).__name__+': '+str(e))
                evidence.write('guid-timeout-result.json',result)
                raise RestorationUnverified('Keep reservation UNCONFIRMED; protected close must still stop demo') from e
        else:result['restoration_not_required']=True
        evidence.write('guid-timeout-result.json',result)
    if body_error is not None:raise body_error


def run_restore(scope,identity,approved,*,environment,writer,live_facts):
    """Incident restore-only transaction: read; if 2 write 3; read 3. Never writes 2, never moves anything."""
    check('restore_contract' in scope and approved==declarations(scope),'Exact restore-only grant required')
    fence(scope,identity)
    check(environment==active_execution_identity({**identity,'status':'ACTIVE'},identity['container_boot_id']),'Binding environment differs from current runtime')
    def safe():
        fence(scope,identity);f=live_facts()
        check(f.get('session_id')==scope['owner_id'] and f.get('armed') is False and 0<=number(f.get('speed_mps'))<=.02 and 0<=time.monotonic()-number(f.get('observed_monotonic'))<=1.5,'Not freshly disarmed/stationary')
    evidence=EvidenceStore(scope)
    result={'status':'FAILED','parameter':'GUID_TIMEOUT','mode':'INCIDENT_RESTORE','restored':False,'movement_authorized':False,
            'evidence_path':str(evidence.path)}
    written=False
    try:
        safe();t=_NativeTransport(scope,identity,writer,approved)
        initial=t.read();result['initial_readback']=initial
        check(initial in (2.,3.),'Unexpected GUID_TIMEOUT; no write made')
        if initial!=3.:
            safe();written=True;result['restore_written']=True
            evidence.write('guid-timeout-result.json',{**result,'status':'RESTORE_PENDING'})
            t.restore3()
        check(t.read()==3.,'Restoration readback failed')
        result.update(status='RESTORED_VERIFIED',restored=True,final_readback=3.)
    except Exception as e:
        result['reason']=type(e).__name__+': '+str(e)[:300]
        if written:
            result['status']='RESTORATION_UNVERIFIED';evidence.write('guid-timeout-result.json',result)
            raise RestorationUnverified('Keep reservation UNCONFIRMED; restoration still owed') from e
    evidence.write('guid-timeout-result.json',result)
    return result
