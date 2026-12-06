"""Offline authentic/simulated telemetry -> original-rate CSV + web-readable metrics.

Tlog support is optional, file-only and lazy-imports pymavlink. No MAVLink or ROS socket is opened.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import tempfile

from experiments.agent_sandbox.pilot.telemetry_csv import export_jsonl
from experiments.agent_sandbox.pilot.validator import canonical, digest

SELECTED = {'HEARTBEAT','GLOBAL_POSITION_INT','LOCAL_POSITION_NED','SYS_STATUS','BATTERY_STATUS','STATUSTEXT'}


def normalize_tlog(path: Path, out: Path, *, expected_sha: str, sysid=1, component=1,
                   start_offset_s=None, end_offset_s=None):
    path=Path(path)
    if not path.is_file() or path.suffix != '.tlog' or path.stat().st_size > 128*1024*1024:
        raise ValueError('bounded local .tlog file required')
    source_hash=digest(path.read_bytes())
    if source_hash != expected_sha: raise ValueError('tlog hash mismatch')
    from pymavlink import mavutil
    link=mavutil.mavlink_connection(str(path.resolve()), robust_parsing=True)
    first=None;count=0;bad=0
    try:
        with Path(out).open('w') as f:
            while True:
                msg=link.recv_match(blocking=False)
                if msg is None:break
                if msg.get_type()=='BAD_DATA':bad+=1;continue
                t=getattr(msg,'_timestamp',None)
                if not isinstance(t,(int,float)) or not math.isfinite(t):continue
                if first is None:first=t
                offset=t-first
                if start_offset_s is not None and offset<start_offset_s:continue
                if end_offset_s is not None and offset>end_offset_s:continue
                if msg.get_type()=='SET_POSITION_TARGET_GLOBAL_INT' and msg.target_system==sysid:
                    row=dict(kind='planned_target',monotonic=t,message=msg.to_dict(),
                             sysid=msg.get_srcSystem(),component=msg.get_srcComponent())
                else:
                    if msg.get_srcSystem()!=sysid or msg.get_srcComponent()!=component or msg.get_type()not in SELECTED:continue
                    row=dict(kind='mavlink',monotonic=t,message=msg.to_dict(),sysid=sysid,component=component)
                f.write(json.dumps(row,allow_nan=False)+'\n');count+=1
    finally:link.close()
    return dict(source_sha256=source_hash,normalized_sha256=digest(Path(out).read_bytes()),records=count,
                bad_data_packets=bad,clock='MAVPROXY_TLOG_RECORDED_EPOCH_SECONDS',
                source_first_timestamp_s=first,sysid=sysid,component=component,
                window_offsets_s=[start_offset_s,end_offset_s],
                identity_limit='SYSID/component filtering cannot distinguish forged senders with the same identity')


def metrics(rows, *, plan=None, kind='RECORDED_SITL'):
    actual=[];armed=[];modes=[];clock=[];odom=[];targets=[]
    for r in rows:
        t=r.get('monotonic')
        if not isinstance(t,(int,float)):continue
        clock.append(t)
        if r.get('kind')=='odometry' and all(isinstance(r.get(k),(int,float))for k in ('x','y')):
            odom.append([t,r['x'],r['y'],r.get('z')])
        m=r.get('message',{})
        if r.get('kind')=='planned_target' and m.get('mavpackettype')=='SET_POSITION_TARGET_GLOBAL_INT':
            if m.get('coordinate_frame')in(5,6,10) and not (m.get('type_mask',7)&3):
                if type(m.get('lat_int'))is int and type(m.get('lon_int'))is int:
                    target=(m['lat_int']/1e7,m['lon_int']/1e7,m.get('alt'))
                    if not targets or targets[-1]!=target:targets.append(target)
        if m.get('mavpackettype')=='GLOBAL_POSITION_INT':
            lat,lon=m.get('lat'),m.get('lon')
            if isinstance(lat,int) and isinstance(lon,int):actual.append([t,lat/1e7,lon/1e7,m['relative_alt']/1000 if type(m.get('relative_alt'))in(int,float)else None])
        if m.get('mavpackettype')=='HEARTBEAT':
            if isinstance(m.get('base_mode'),int):armed.append((t,bool(m['base_mode']&128)))
            if isinstance(m.get('custom_mode'),int):modes.append((t,m['custom_mode']))
    points=actual or odom
    planned=list(targets)
    if plan:
        m=json.loads(Path(plan).read_bytes())['mission']
        planned=[(i['params'][4],i['params'][5],i['params'][6])for i in m['items']if i['command']==16]
    def distance(a,b):
        if actual:
            return math.hypot((a[1]-b[1])*111319.5,(a[2]-b[2])*111319.5*math.cos(math.radians(a[1])))
        return math.hypot(a[1]-b[1],a[2]-b[2])
    path=sum(distance(a,b)for a,b in zip(points,points[1:])) if len(points)>1 else None
    # Nearest sample distance does not assert arrival, waypoint order or mission completion.
    errors=[min(distance(p,[0,*w])for p in actual)for w in planned] if actual and planned else None
    speeds=[distance(a,b)/(b[0]-a[0])for a,b in zip(points,points[1:])if b[0]>a[0]]
    return dict(schema='tfg.flight.metrics/1',data_kind=kind,
        coordinate_frame='WGS84_APPROX_LOCAL_HORIZONTAL' if actual else 'SOURCE_ODOMETRY_FRAME_UNVERIFIED' if odom else None,
        duration_s=max(clock)-min(clock)if clock else None,path_horizontal_m=path,
        max_sample_derived_speed_mps=max(speeds)if speeds else None,
        planned_waypoints_wgs84=planned,actual_trajectory=points,
        planned_source='QGC_PLAN'if plan else 'OBSERVED_GUIDED_SETPOINTS'if targets else None,
        waypoint_min_observed_horizontal_error_m=errors,
        waypoint_error_definition='nearest recorded sample; NOT arrival error or a mission completion criterion',
        final_armed=armed[-1][1]if armed else None,final_mode=modes[-1][1]if modes else None,
        mission_completion='NOT_INFERRED_FROM_TELEMETRY',mode_mapping='raw ArduPilot custom_mode enum',
        trajectory_comparison='same WGS84 coordinates only; no global transform inferred for local odometry',
        observations=len(rows),position_observations=len(points))


def export(path: Path, out: Path, *, mission_id, vehicle_id, expected_sha, kind, plan=None, tlog=False,
           sysid=1, start_offset_s=None, end_offset_s=None):
    if out.exists():raise FileExistsError('new export directory required')
    out.mkdir(parents=True)
    if tlog:
        normalized=out/'normalized.jsonl'
        source=normalize_tlog(path,normalized,expected_sha=expected_sha,sysid=sysid,
                              start_offset_s=start_offset_s,end_offset_s=end_offset_s)
        clock=source['clock'];sha=source['normalized_sha256']
    else:
        normalized=path;clock='RECORDED_HOST_MONOTONIC_SECONDS';sha=expected_sha
        source=dict(source_sha256=expected_sha,clock=clock)
    meta=export_jsonl(normalized,out/'plotjuggler',mission_id=mission_id,vehicle_id=vehicle_id,
                       expected_sha=sha,include_positions=True,clock_name=clock)
    rows=[json.loads(l)for l in normalized.read_bytes().splitlines()if l.strip()]
    report=metrics(rows,plan=plan,kind=kind)
    report.update(mission_id=mission_id,vehicle_id=vehicle_id,source=source,csv_metadata=meta,
                  battery_available=any('battery_percent' in s['file']for s in meta['signals']))
    (out/'metrics.json').write_bytes(canonical(report))
    with (out/'trajectory.csv').open('w',newline='')as f:
        w=csv.writer(f);w.writerow(['source_time_s','latitude_deg'if report['coordinate_frame']=='WGS84_APPROX_LOCAL_HORIZONTAL'else 'x_m',
                                  'longitude_deg'if report['coordinate_frame']=='WGS84_APPROX_LOCAL_HORIZONTAL'else 'y_m','relative_height_m'if report['coordinate_frame']=='WGS84_APPROX_LOCAL_HORIZONTAL'else'z_source_frame_m'])
        w.writerows(report['actual_trajectory'])
    return report


def export_simulated_run(run_dir: Path, out: Path):
    """Preserve adapter sample times (1 Hz), never pass off generated tracks as recorded flight."""
    run=json.loads((run_dir/'run.json').read_bytes());out.mkdir(parents=True,exist_ok=False);reports=[]
    for vid,v in run['vehicles'].items():
        trace=run_dir/f'{vid}.trace.jsonl'
        if not trace.exists():continue
        if digest(trace.read_bytes())!=run['files_sha256'][trace.name]:raise ValueError('adapter trace modified')
        rows=[json.loads(l)for l in trace.read_bytes().splitlines()]
        d=out/vid;d.mkdir()
        with (d/'trajectory.csv').open('w',newline='')as f:
            w=csv.writer(f);w.writerow(['time_s','latitude_deg','longitude_deg','altitude_m','gazebo_x_m','gazebo_y_m'])
            w.writerows((r['t'],r['lat'],r['lon'],r['alt'],r['x'],r['y'])for r in rows)
        report=dict(schema='tfg.flight.metrics/1',data_kind='SIMULATED_ADAPTER',vehicle_id=vid,
            mission_id=run['mission_id'],run_id=run['execution_id'],source_sha256=digest(trace.read_bytes()),
            original_frequency_hz=1,observations=len(rows),state=v['status'],metrics=v.get('result'),
            battery_available=False,battery_note='absent; not fabricated',
            wall_duration_s=v.get('wall_duration_s'),comparison='kinematic generated route, not comparable to recorded physical control tracking error')
        (d/'metrics.json').write_bytes(canonical(report));reports.append(report)
    (out/'index.json').write_bytes(canonical(reports));return reports


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('source','out'):p.add_argument('--'+name,type=Path,required=True)
    for name in ('mission-id','vehicle-id','expected-sha','kind'):p.add_argument('--'+name,required=True)
    p.add_argument('--plan',type=Path);p.add_argument('--tlog',action='store_true');p.add_argument('--sysid',type=int,default=1)
    p.add_argument('--start-offset-s',type=float);p.add_argument('--end-offset-s',type=float);a=p.parse_args()
    r=export(a.source,a.out,mission_id=a.mission_id,vehicle_id=a.vehicle_id,expected_sha=a.expected_sha,kind=a.kind,
             plan=a.plan,tlog=a.tlog,sysid=a.sysid,start_offset_s=a.start_offset_s,end_offset_s=a.end_offset_s)
    print(json.dumps({k:r[k]for k in ('observations','position_observations','duration_s','final_armed','battery_available')}))


if __name__=='__main__':main()
