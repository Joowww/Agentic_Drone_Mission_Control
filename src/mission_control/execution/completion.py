"""Copter completion contract checks. Validation and authorization never constitute flight evidence.

The real adapter must nominate a trusted evidence root. A JSON report/hash proves content integrity and
binding, not independent authenticity; accrediting the adapter/observer remains a protected-entry duty.
"""
from __future__ import annotations
import hashlib
import json
import math
import os
from pathlib import Path
import stat


def _read_report(root, reference):
    parts=Path(reference['path']).parts
    if not parts or Path(reference['path']).is_absolute() or any(p in ('.','..') for p in parts):
        raise ValueError('relative report required')
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=nxt
        report_fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            before=os.fstat(report_fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size>4*1024*1024:raise ValueError('bounded regular report required')
            with os.fdopen(os.dup(report_fd),'rb')as stream:raw=stream.read(4*1024*1024+1)
            after=os.fstat(report_fd)
            if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns)or len(raw)>4*1024*1024:raise ValueError('report changed')
        finally:os.close(report_fd)
    finally:os.close(fd)
    if hashlib.sha256(raw).hexdigest()!=reference['sha256']:raise ValueError('report hash mismatch')
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError('duplicate report key')
            out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=pairs)


def assess_observations(contract,report):
    """Assess only the closed observation interval, without changing any historical state."""
    errors=[]
    if not isinstance(report,dict):return dict(status='NOT_CONFIRMED',errors=['EVIDENCE_SCHEMA'],execution_authorized=False)
    if report.get('schema')!='tfg.copter-completion-evidence/1':errors.append('EVIDENCE_SCHEMA')
    for key in ('mission_id','vehicle_id','execution_id','plan_sha256'):
        if report.get(key)!=contract[key]:errors.append('EVIDENCE_BINDING_'+key.upper())
    if report.get('data_kind')!='REAL_SITL':errors.append('EVIDENCE_NOT_OBSERVED_SITL')
    events=report.get('events',[])
    if not isinstance(events,list)or not events:events=[];errors.append('OBSERVATIONS_MISSING')
    times=[e.get('t_s')for e in events if isinstance(e,dict)]
    def finite(x):
        try:return type(x)in(int,float)and math.isfinite(x)and x>=0
        except OverflowError:return False
    if len(times)!=len(events)or not all(finite(t)for t in times)or times!=sorted(times):
        errors.append('OBSERVATION_ORDER');events=[]
    # the flight starts at its first ARM: a terminal mode before it (a vehicle left in LAND by an earlier flight in a
    # simulator that keeps running) is not the end of this route
    armed_at=next((i for i,e in enumerate(events)if e.get('kind')=='ARMED'and e.get('armed')is True),None)
    terminal=next((i for i,e in enumerate(events)if armed_at is not None and i>armed_at and e.get('kind')=='MODE'
                   and e.get('mode')in contract['terminal_modes']),None)
    reached=next((i for i,e in enumerate(events)if e.get('kind')=='WAYPOINTS_REACHED'and e.get('all_reached')is True
                  and type(e.get('count'))is int and e['count']==contract['waypoint_count']),None)
    landed=[i for i,e in enumerate(events)if e.get('kind')=='LANDED'and e.get('on_ground')is True]
    disarms=[i for i,e in enumerate(events)if e.get('kind')=='ARMED'and e.get('armed')is False]
    arms=[e for e in events if e.get('kind')=='ARMED']
    modes=[e for e in events if e.get('kind')=='MODE']
    final=report.get('final_state')or{}
    if not isinstance(final,dict):final={}
    if reached is None:errors.append('WAYPOINT_EVIDENCE_MISSING')
    if terminal is None:errors.append('TERMINAL_MODE_NOT_OBSERVED')
    if terminal is not None and reached is not None and reached>terminal:errors.append('TERMINAL_BEFORE_ROUTE_END')
    if terminal is None or not any(terminal<=g<=d for g in landed for d in disarms):errors.append('LANDING_AND_DISARM_SEQUENCE_NOT_OBSERVED')
    if final.get('on_ground')is not True:errors.append('FINAL_LANDED_NOT_CONFIRMED')
    if (final.get('armed')is not False or not arms or arms[-1].get('armed')is not False):errors.append('FINAL_DISARM_NOT_CONFIRMED')
    if final.get('mode')not in contract['terminal_modes']or not modes or modes[-1].get('mode')!=final.get('mode'):
        errors.append('FINAL_TERMINAL_MODE_NOT_CONFIRMED')
    if not finite(final.get('t_s'))or (times and all(finite(t)for t in times)and final['t_s']<times[-1]):errors.append('FINAL_OBSERVATION_STALE')
    return dict(status='CONFIRMED_OBSERVATIONS'if not errors else'NOT_CONFIRMED',errors=errors,
                execution_authorized=False,confirmed_as_of_t_s=final.get('t_s')if not errors else None)


def assess_copter_execution(plan_bytes,result,*,mission_id,vehicle_id,execution_id,data_kind,evidence_root=None):
    """Full-flight contract: terminal LAND/RTL specified by plan, route reached and disarm observed.

    Kinematic evidence can satisfy only a simulated contract. A REAL_SITL label alone is insufficient.
    """
    items=json.loads(plan_bytes)['mission']['items']
    nav=[i['command']for i in items if i['command']in(16,20,21,22)]
    last=nav[-1]if nav else None
    if last not in(20,21):return dict(status='NOT_CONFIRMED',errors=['PLAN_TERMINAL_NOT_SPECIFIED'],execution_authorized=False)
    mode={20:'RTL',21:'LAND'}[last]
    if data_kind=='SIMULATED_ADAPTER':
        steps=[e for e in result.get('events',[])if e.get('type')=='STEP']
        ok=(result.get('final_armed')is False and len(steps)==len(nav)
            and steps[-1].get('label','').startswith(mode+' '))
        return dict(status='CONFIRMED_SIMULATED'if ok else'NOT_CONFIRMED',
                    errors=[]if ok else['SIMULATED_END_CONTRACT_MISSING'],execution_authorized=False)
    if data_kind!='REAL_SITL' or evidence_root is None:
        return dict(status='NOT_CONFIRMED',errors=['TRUSTED_OBSERVATION_ROOT_REQUIRED'],execution_authorized=False)
    contract=dict(mission_id=mission_id,vehicle_id=vehicle_id,execution_id=execution_id,
                  plan_sha256=hashlib.sha256(plan_bytes).hexdigest(),terminal_modes=[mode],waypoint_count=nav.count(16))
    try:report=_read_report(evidence_root,result['completion_report'])
    except (OSError,ValueError,KeyError,TypeError,RecursionError):
        return dict(status='NOT_CONFIRMED',errors=['COMPLETION_REPORT_UNAVAILABLE_OR_MODIFIED'],execution_authorized=False)
    return assess_observations(contract,report)
