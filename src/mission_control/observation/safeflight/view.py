"""Versioned projection from the validated fleet v2 mirror to SafeFlight's actual snapshot API.

No event bus or MAVLink control is introduced. Missing measurement semantics stay unknown.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import tempfile
from mission_control.observation.safeflight.fleet_exchange import seconds

MODES={'GUIDED','LAND','RTL','AUTO','LOITER','STABILIZE','UNKNOWN'}


def project(reader, *, aliases=None, completed_progress=None):
    if reader.version!=2:raise ValueError('fleet exchange v2 required')
    aliases={'rover_01':'rover'} if aliases is None else dict(aliases)
    completed_progress=completed_progress or {}
    if set(completed_progress)-set(reader.bindings):raise ValueError('unbound progress identity')
    snapshot=reader.snapshot();times=[s['last_sent_at']for s in snapshot.values()if'last_sent_at'in s]
    if not times:raise ValueError('no source state to publish')
    # Never refresh an unchanged mirror by substituting the current wall clock.
    emitted=max(times,key=seconds);vehicles=[];seen=set()
    for vid,state in sorted(snapshot.items()):
        external=aliases.get(vid,vid)
        if external in seen:raise ValueError('identity alias collision')
        seen.add(external);binding=reader.bindings[vid];p=state.get('telemetry')or{}
        plan_hash=binding.get('plan_hash');plan_id=binding.get('plan_id')
        progress=completed_progress.get(vid)
        if progress is not None:
            if progress.get('plan_sha256')!=plan_hash or plan_hash is None:raise ValueError('progress plan binding')
            count,total,finished=progress.get('completed'),progress.get('total'),progress.get('finished')
            if (type(count)is not int or type(total)is not int or not 0<=count<=total<=10000
                or type(finished)is not bool or finished and count!=total):raise ValueError('completed waypoint progress')
            progress=dict(waypoint_index=count,waypoint_count=total,finished=finished)
        position=None
        if p.get('latitude_deg')is not None and p.get('longitude_deg')is not None:
            position=dict(lat=p['latitude_deg'],lon=p['longitude_deg'],alt=p.get('relative_height_m'))
        raw_mode=p.get('mode');mode=raw_mode if raw_mode in MODES else None
        errors=[str((state.get('last_error')or{}).get('reason'))] if state.get('last_error') else []
        gaps=[]
        if p.get('waypoint_index')is not None and progress is None:gaps.append('MAVLINK_CURRENT_INDEX_IS_NOT_COMPLETED_WAYPOINT_COUNT')
        if p.get('speed_mps')is not None:gaps.append('SPEED_AXIS_UNSPECIFIED_NOT_MAPPED_TO_HORIZONTAL_SPEED')
        if raw_mode is not None and mode is None:gaps.append('SOURCE_MODE_NOT_SUPPORTED_BY_CURRENT_CONSUMER')
        if not plan_hash or not plan_id:gaps.append('PLAN_NOT_RECORDED')
        vehicle=dict(vehicle_id=external,state=state.get('announced_state','UNKNOWN'),plan=dict(id=plan_id,sha256=plan_hash)if plan_id and plan_hash else None,
            progress=progress,position=position,relative_altitude_m=p.get('relative_height_m'),horizontal_speed_mps=None,
            vertical_up_mps=None,mode=mode,armed=state.get('observed_armed'),errors=errors,trajectory=[],
            provenance=dict(schema='tfg.safeflight-projection/1',mission_id=reader.mission_id,source_vehicle_id=vid,
                sysid=binding['sysid'],link_id=binding['link_id'],data_kind=state.get('data_kind'),
                source_data_kind=state.get('source_data_kind'),source_sha256=state.get('source_sha256'),
                sample_clock=state.get('sample_clock'),sample_t_s=p.get('sample_t_s'),
                source_timestamp_utc=p.get('source_timestamp_utc'),raw_mode=raw_mode,
                source_speed_mps=p.get('speed_mps'),source_current_waypoint_index=p.get('waypoint_index'),
                connected=state.get('connected',False),read_only=True,data_gaps=gaps))
        # A source UTC measurement has useful age; a monotonic/model clock cannot be fabricated into UTC.
        vehicle['timestamp']=p.get('source_timestamp_utc')or state.get('last_sent_at',emitted)
        vehicles.append(vehicle)
    return dict(schema='safeflight.supervisor-view/2',run_id=reader.run_id,timestamp=emitted,vehicles=vehicles,
                provenance=dict(schema='tfg.safeflight-projection/1',mission_id=reader.mission_id,
                                execution_authorized=False,commands_sent=0,
                                note='Current consumer labels external state read-only but does not retain these provenance extensions'))


def write_atomic(path,snapshot):
    """Publish one complete JSON document. The consumer controls freshness and its local MAVLink identities."""
    raw=json.dumps(snapshot,sort_keys=True,allow_nan=False).encode();path=Path(path)
    if snapshot.get('schema')!='safeflight.supervisor-view/2':raise ValueError('snapshot schema')
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
    try:
        with os.fdopen(fd,'wb')as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)
    return path
