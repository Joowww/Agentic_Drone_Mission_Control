"""Versioned, read-only fleet interchange. No transport or flight command encoder exists here."""
from __future__ import annotations
from datetime import datetime,timezone
import copy
import hashlib
import json
import math
import re

SCHEMA='tfg.fleet.exchange/1'
TYPES={'STATE':'MONITORING','TELEMETRY':'MONITORING','PLAN_ASSIGNED':'PROPOSAL',
       'VALIDATION_RESULT':'VALIDATION','AUTHORIZATION_STATUS':'AUTHORIZATION','REVOCATION':'AUTHORIZATION',
       'EXECUTION_EVENT':'EXECUTION','END_STATE':'EXECUTION','ERROR':'MONITORING'}
FIELDS={'schema','version','message_id','mission_id','run_id','vehicle_id','sysid','link_id','plan_hash',
        'sequence','sent_at','data_kind','category','type','payload'}
KINDS={'SIMULATED_ADAPTER','RECORDED_SITL','OFFLINE_REPLAY','DECLARED'}
PAYLOADS={
 'STATE':({'state'}, {'state','connected'}),
 'TELEMETRY':({'sample_t_s'},{'sample_t_s','latitude_deg','longitude_deg','relative_height_m','speed_mps',
               'battery_percent','battery_monitor_id','voltage_v','current_a','mode','armed'}),
 'PLAN_ASSIGNED':({'artifact_sha256','format'},{'artifact_sha256','format'}),
 'VALIDATION_RESULT':({'status','authorized_for_execution'},{'status','authorized_for_execution','errors'}),
 'AUTHORIZATION_STATUS':({'state','approval_id','source'},{'state','approval_id','source','expires_at'}),
 'REVOCATION':({'approval_id','reason'},{'approval_id','reason'}),
 'EXECUTION_EVENT':({'event','sample_t_s'},{'event','sample_t_s','detail'}),
 'END_STATE':({'state','completion_confirmed'},{'state','completion_confirmed','report_sha256'}),
 'ERROR':({'stage','reason'},{'stage','reason'})}
EVENTS={'ARM_OBSERVED','GUIDED_OBSERVED','TAKEOFF_OBSERVED','WAYPOINT_REACHED','LAND_OBSERVED','RTL_OBSERVED',
        'LANDED_OBSERVED','STOP_OBSERVED','DISARM_OBSERVED','CONNECTION_LOST','TIMEOUT','CANCELLED','COMPLETION_UNCONFIRMED'}


def stamp():return datetime.now(timezone.utc).isoformat()

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def seconds(value):
    t=datetime.fromisoformat(value.replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('timezone required')
    return t.timestamp()


def envelope(*,mission_id,run_id,vehicle_id,binding,plan_hash,sequence,typ,payload,data_kind='SIMULATED_ADAPTER',sent_at=None):
    value=dict(schema=SCHEMA,version=1,message_id=f'{run_id}.{vehicle_id}.{sequence}',mission_id=mission_id,run_id=run_id,
        vehicle_id=vehicle_id,sysid=binding['sysid'],link_id=binding['link_id'],plan_hash=plan_hash,sequence=sequence,
        sent_at=sent_at or stamp(),data_kind=data_kind,category=TYPES[typ],type=typ,payload=payload)
    return value


class FleetReader:
    """One mission/run, fixed identities and assigned hashes; messages can update display state only."""
    def __init__(self,mission_id,run_id,bindings,*,max_age_s=5):
        if type(max_age_s)not in(int,float)or not 0<max_age_s<=60:raise ValueError('bounded freshness window')
        if len({b['sysid']for b in bindings.values()})!=len(bindings)or len({b['link_id']for b in bindings.values()})!=len(bindings):
            raise ValueError('ambiguous fleet identities')
        self.mission_id,self.run_id,self.bindings,self.max_age_s=mission_id,run_id,copy.deepcopy(bindings),max_age_s
        self.seen={};self.state={v:dict(sequence=0,events=[],authorization='NOT_APPROVED',revoked=[],last_sample_t=None,
                                      connected=False,completion_confirmed=False)for v in bindings};self.audit=[]

    def consume(self,message,*,now=None):
        errors=[];now=datetime.now(timezone.utc).timestamp()if now is None else now
        def reject(reason):
            r=dict(status='REFUSED',reason=reason,vehicle_id=message.get('vehicle_id')if isinstance(message,dict)else None,
                   authority_granted=False,commands_sent=0)
            self.audit.append(r);return r
        try:
            if not isinstance(message,dict)or set(message)!=FIELDS:return reject('ENVELOPE_SCHEMA')
            m=message;p=m['payload'];typ=m['type'];vid=m['vehicle_id']
            if m['schema']!=SCHEMA or type(m['version'])is not int or m['version']!=1:return reject('INCOMPATIBLE_VERSION')
            if typ not in TYPES or m['category']!=TYPES[typ]:return reject('COMMAND_OR_TYPE_NOT_ALLOWED')
            if m['data_kind']not in KINDS:return reject('DATA_KIND')
            if m['mission_id']!=self.mission_id or m['run_id']!=self.run_id:return reject('RUN_BINDING')
            if vid not in self.bindings:return reject('UNKNOWN_VEHICLE')
            b=self.bindings[vid]
            if type(m['sysid'])is not int or m['sysid']!=b['sysid']or m['link_id']!=b['link_id']:return reject('VEHICLE_LINK_MISMATCH')
            if m['plan_hash']!=b['plan_hash']:return reject('PLAN_HASH_MISMATCH')
            if self.state[vid].get('data_kind')not in(None,m['data_kind']):return reject('PROVENANCE_CHANGED')
            if not isinstance(m['message_id'],str)or not re.fullmatch('[A-Za-z0-9_.:-]{1,200}',m['message_id']):return reject('MESSAGE_ID')
            if type(m['sequence'])is not int or m['sequence']<1:return reject('SEQUENCE')
            age=now-seconds(m['sent_at'])
            if age>self.max_age_s or age<-.5:return reject('STALE_OR_FUTURE_MESSAGE')
            if not isinstance(p,dict)or not PAYLOADS[typ][0]<=set(p)<=PAYLOADS[typ][1]:return reject('PAYLOAD_SCHEMA')
            if typ=='STATE'and(not isinstance(p['state'],str)or len(p['state'])>80 or ('connected'in p and type(p['connected'])is not bool)):return reject('STATE_TYPE')
            raw=json.dumps(m,allow_nan=False)
            if len(raw)>16384:return reject('MESSAGE_SIZE')
            fingerprint=digest(m)
            if m['message_id']in self.seen:
                if self.seen[m['message_id']]!=fingerprint:return reject('MESSAGE_ID_COLLISION')
                return dict(status='DUPLICATE',authority_granted=False,commands_sent=0)
            state=self.state[vid]
            if m['sequence']!=state['sequence']+1:return reject('SEQUENCE_GAP_OR_REORDER')
            if typ=='TELEMETRY':
                for key,value in p.items():
                    if value is None:continue
                    if key=='armed':
                        if type(value)is not bool:return reject('TELEMETRY_TYPE')
                    elif key=='mode':
                        if not isinstance(value,str)or len(value)>32:return reject('TELEMETRY_TYPE')
                    else:
                        if type(value)not in(int,float)or not math.isfinite(value):return reject('TELEMETRY_TYPE')
                        bounds={'battery_percent':(0,100),'latitude_deg':(-90,90),'longitude_deg':(-180,180),
                                'voltage_v':(0,1000),'battery_monitor_id':(0,255),'sample_t_s':(0,1e12)}
                        if key in bounds and not bounds[key][0]<=value<=bounds[key][1]:return reject('TELEMETRY_RANGE')
                if p['sample_t_s']is None:return reject('SAMPLE_TIME_MISSING')
                if state['last_sample_t']is not None and p['sample_t_s']<state['last_sample_t']:return reject('SAMPLE_TIME_REORDER')
            if typ=='PLAN_ASSIGNED'and(p['format']!='QGC_PLAN'or p['artifact_sha256']!=m['plan_hash']):return reject('PLAN_ASSIGNMENT')
            if typ=='VALIDATION_RESULT'and(p['authorized_for_execution']is not False or p['status']not in
                {'VALIDATED','REJECTED','TOOL_ERROR','TIMEOUT','SANDBOX_UNAVAILABLE'}):return reject('VALIDATION_IS_NOT_AUTHORITY')
            if typ=='AUTHORIZATION_STATUS':
                if p['state']not in {'NOT_APPROVED','APPROVED','EXPIRED','REVOKED'}:return reject('AUTHORIZATION_STATE')
                if p['source']not in {'TEST_FIXTURE','OPERATOR_CLI','SAFEFLIGHT'}:return reject('AUTHORIZATION_SOURCE')
                if p['state']=='APPROVED'and(p['approval_id']in state['revoked']or seconds(p.get('expires_at',''))<now):
                    return reject('EXPIRED_OR_REVOKED_APPROVAL')
            if typ=='EXECUTION_EVENT':
                if p['event']not in EVENTS:return reject('EXECUTION_EVENT')
                if type(p['sample_t_s'])not in(int,float)or not math.isfinite(p['sample_t_s'])or p['sample_t_s']<0:return reject('EVENT_TIME')
                if state.get('event_t')is not None and p['sample_t_s']<state['event_t']:return reject('EVENT_TIME_REORDER')
            if typ=='END_STATE':
                allowed={'COMPLETED','COMPLETED_SIMULATED_ADAPTERS','INCOMPLETE','FAILED','CANCELLED','TIMEOUT','NOT_EXECUTED','COMPLETION_UNCONFIRMED','BLOCKED_DEPENDENCY','COMMUNICATION_LOST'}
                if p['state']not in allowed:return reject('END_STATE')
                if p['state'].startswith('COMPLETED')and p['completion_confirmed']is not True:return reject('UNCONFIRMED_END')
                if type(p['completion_confirmed'])is not bool:return reject('COMPLETION_TYPE')
                if p['completion_confirmed']:
                    if m['data_kind']=='DECLARED':return reject('DECLARATION_CANNOT_CONFIRM_END')
                    events=state['events']
                    ground=b.get('vehicle_class')=='ArduRover'
                    terminal=[i for i,e in enumerate(events)if e in(('STOP_OBSERVED',)if ground else('LAND_OBSERVED','RTL_OBSERVED'))]
                    landed=[i for i,e in enumerate(events)if e==('STOP_OBSERVED'if ground else'LANDED_OBSERVED')]
                    disarmed=[i for i,e in enumerate(events)if e=='DISARM_OBSERVED']
                    if not any((t<=g<d if ground else t<g<d)for t in terminal for g in landed for d in disarmed)or state.get('observed_armed')is not False:return reject('END_SEQUENCE_UNCONFIRMED')
                    required={'STOP_OBSERVED'if ground else'LANDED_OBSERVED','DISARM_OBSERVED'}
                    if not required<=set(state['events'])or not(({'STOP_OBSERVED'}if ground else{'LAND_OBSERVED','RTL_OBSERVED'})&set(state['events'])):
                        return reject('END_EVIDENCE_MISSING')
                    if m['data_kind']=='SIMULATED_ADAPTER'and p['state']!='COMPLETED_SIMULATED_ADAPTERS':return reject('SIMULATION_CANNOT_COMPLETE_REAL')
                    if m['data_kind']=='OFFLINE_REPLAY':return reject('REPLAY_CANNOT_CONFIRM_LIVE_END')
            # Mutation occurs only after the full message has passed validation.
            self.seen[m['message_id']]=fingerprint;state['sequence']=m['sequence'];state['last_sent_at']=m['sent_at'];state['data_kind']=m['data_kind']
            if typ=='TELEMETRY':
                state.update(telemetry=p,last_sample_t=p['sample_t_s'],connected=True)
                if p.get('armed')is not None:state['observed_armed']=p['armed']
            if typ=='STATE':state.update(announced_state=p['state'],connected=p.get('connected',False))
            if typ=='AUTHORIZATION_STATUS':state['authorization']=p['state']
            if typ=='REVOCATION':state['revoked'].append(p['approval_id']);state['authorization']='REVOKED'
            if typ=='EXECUTION_EVENT':
                state['events'].append(p['event']);state['event_t']=p['sample_t_s']
                if p['event']=='CONNECTION_LOST':state['connected']=False
                if p['event']=='DISARM_OBSERVED':state['observed_armed']=False
                if p['event']=='ARM_OBSERVED':state['observed_armed']=True
            if typ=='END_STATE':state.update(announced_state=p['state'],completion_confirmed=p['completion_confirmed'])
            result=dict(status='ACCEPTED',vehicle_id=vid,sequence=m['sequence'],authority_granted=False,commands_sent=0)
            self.audit.append(result);return result
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):return reject('MALFORMED_MESSAGE')

    def snapshot(self,*,now=None):
        now=datetime.now(timezone.utc).timestamp()if now is None else now
        result=json.loads(json.dumps(self.state))
        for value in result.values():
            stale='last_sent_at'not in value or now-seconds(value['last_sent_at'])>self.max_age_s
            value.update(stale=stale,read_only=True,authority_granted=False)
            if stale:value['connected']=False
        return result
