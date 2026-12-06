"""Local-only recorded decision export. No SDK import, credentials or network access."""
from datetime import datetime,timedelta
import hashlib
import json
import math
from pathlib import Path
import re
import uuid
from experiments.agent_sandbox.pilot.validator import canonical, digest

SENSITIVE=re.compile(r'(?i)(token|api.?key|secret|password|authorization|cookie|credential|latitude|longitude|coordinates|plannedhomeposition|geopoint|waypoints|bbox|(?:^|_)(?:lat|lon)(?:$|_))')
TEXT_PRIVATE={'text','prompt','request_text','raw_text','reasoning_text','quote','input_b64'}


def redact(value,key='',include_content=False):
    if SENSITIVE.search(key): return '[REDACTED]'
    if key.lower() in TEXT_PRIVATE and not include_content:
        return {'redacted':True,'sha256':digest(canonical(value))}
    if isinstance(value,dict): return {k:redact(v,k,include_content) for k,v in value.items()}
    if isinstance(value,list): return [redact(v,key,include_content) for v in value]
    if isinstance(value,str):
        value=re.sub(r'(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+',r'\1[REDACTED]',value)
        value=re.sub(r'(?i)((?:api[_-]?key|token|password|secret)\s*[=:]\s*)[^\s,;]+',r'\1[REDACTED]',value)
        value=re.sub(r'\b(?:sk|hf|ghp|gho|glpat)[-_][A-Za-z0-9_-]{8,}\b','[REDACTED]',value)
        # Conservative decimal-coordinate pair suppression, including inline prompt text.
        value=re.sub(r'(?<!\w)-?\d{1,3}\.\d{4,}\s*[,; ]\s*-?\d{1,3}\.\d{4,}(?!\w)','[REDACTED_COORDINATES]',value)
        value=re.sub(r'https?://[^\s/]+:[^\s@]+@','[REDACTED_URL_CREDENTIALS]@',value)
    return value


def uuid7_for(key,started):
    ms=int(datetime.fromisoformat(started.replace('Z','+00:00')).timestamp()*1000)
    bits=int.from_bytes(hashlib.sha256(key.encode()).digest()[:10],'big')
    return str(uuid.UUID(int=((ms&((1<<48)-1))<<80)|(7<<76)|((bits>>64&0xfff)<<64)|(2<<62)|(bits&((1<<62)-1))))


def export_graph(path):
    path=Path(path)
    with path.open('rb') as stream: raw=stream.read(8*1024*1024+1)
    if len(raw)>8*1024*1024: raise ValueError('trace size limit')
    rows=[json.loads(line) for line in raw.splitlines() if line.strip()]
    if len(rows)>10000: raise ValueError('event limit')
    for r in rows:
        if r.get('schema')!='tfg.multiagent.trace/1': raise ValueError('unsupported recorded trace schema')
    keys={(r['mission_id'],r['run_id'],r['span_id']) for r in rows}
    if len(keys)!=len(rows): raise ValueError('duplicate event identity')
    traces={};spans=[];events=[]
    for r in rows:
        start=r['started_utc'];mid=r['mission_id'];run=r['run_id'];scope=mid+'|'+run
        trace_id=uuid7_for(scope,min(x['started_utc'] for x in rows if (x['mission_id'],x['run_id'])==(mid,run)))
        sid=uuid7_for(scope+'|'+r['span_id'],start)
        parent=r.get('parent_span_id')
        if parent is not None and (mid,run,parent) not in keys: raise ValueError('unresolved parent correlation')
        parent_row=next((x for x in rows if (x['mission_id'],x['run_id'],x['span_id'])==(mid,run,parent)),None)
        event=dict(schema='tfg.experimental.decision-event/1',mission_id=mid,run_id=run,trace_id=trace_id,
                   span_id=sid,parent_span_id=uuid7_for(scope+'|'+parent,parent_row['started_utc']) if parent_row else None,
                   observed_start=start,kind=r.get('kind'),name=r.get('name'),status=r.get('status'),
                   declared_data_kind=r.get('data_kind'),source_sha256=digest(raw),source_event_sha256=digest(canonical(r)),
                   input=redact(r.get('input')),output=redact(r.get('output')),model=redact(r.get('model')),
                   model_call=redact(r.get('model_call')),duration_s=None,measured_tokens=None,measured_cost=None)
        usage=(r.get('model_call') or {}).get('usage')
        if isinstance(usage,dict):
            measured={k:v for k,v in usage.items() if type(v) is int and v>=0}
            if measured: event['measured_tokens']=measured
        cost=r.get('measured_cost_usd')
        if type(cost) in (int,float) and math.isfinite(cost) and cost>=0: event['measured_cost']=cost
        duration=r.get('duration_s')
        if type(duration) in (int,float) and math.isfinite(duration) and duration>=0:
            event['duration_s']=duration
            end=(datetime.fromisoformat(start.replace('Z','+00:00'))+timedelta(seconds=duration)).isoformat()
            span=dict(id=sid,trace_id=trace_id,parent_span_id=event['parent_span_id'],name=r['name'],
                      type='llm' if r.get('kind')=='llm' else 'tool' if r.get('kind')=='tool' else 'general',
                      start_time=start,end_time=end,input=event['input'],output=event['output'],
                      metadata={'mission_id':mid,'run_id':run,'source_event_sha256':event['source_event_sha256'],
                                'clock':r.get('duration_clock'),'end_time_kind':'DERIVED_FROM_RECORDED_DURATION',
                                'recorded_status':r.get('status'),'model_reported':event['model'],
                                'model_call_reported':event['model_call']})
            spans.append(span)
        # An untimed event is retained locally as a point, never given invented duration.
        events.append(event)
        traces.setdefault(trace_id,dict(id=trace_id,name='recorded-mission-'+mid,
                          project_name='tfg-isolated-evaluation',metadata={'mission_id':mid,'run_id':run,
                          'source_sha256':digest(raw),'origin':'VERSIONED_RECORDED_EVIDENCE'}))
    for trace in traces.values():
        members=[s for s in spans if s['trace_id']==trace['id']]
        if members:
            trace['start_time']=min(s['start_time'] for s in members)
            trace['end_time']=max(s['end_time'] for s in members)
    return dict(schema='tfg.experimental.opik-export/1',remote_sent=False,service_validation='NOT_EXECUTED',
                source_sha256=digest(raw),events=events,
                trace_batch={'traces':list(traces.values())},
                span_batches=[{'spans':spans[i:i+1000]} for i in range(0,len(spans),1000)])


def recorded_mission_summary(report_path,route_path):
    report=json.loads(Path(report_path).read_bytes());route=json.loads(Path(route_path).read_bytes())
    if report.get('mission_id')!=route.get('mission_id'): raise ValueError('mission correlation mismatch')
    vehicles=report.get('vehicles',[])
    if route.get('plan_sha256') not in [v.get('plan_sha256') for v in vehicles]: raise ValueError('plan correlation mismatch')
    # Preserve the recorded disagreement lifecycle_outcome vs execution verdict; do not collapse it.
    return redact(dict(mission_id=report['mission_id'],lifecycle_id=route['lifecycle_id'],
        plan_sha256=route['plan_sha256'],origin='RECORDED_SITL_EXECUTION_SYNTHETIC_SCENARIO',
        declared_data_kind=report.get('data_kind'),request_text=report.get('request_text'),
        ai_reported=report.get('ai'),langgraph_steps_reported=report.get('langgraph_steps'),
        planning_status_reported=report.get('planning_status'),global_reported=report.get('global'),
        vehicles=vehicles,route_verdict_reported=route.get('verdict'),
        report_sha256=digest(Path(report_path).read_bytes()),route_sha256=digest(Path(route_path).read_bytes())))
