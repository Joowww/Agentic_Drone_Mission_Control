"""One numeric CSV per vehicle/signal, preserving each observation and clock; no interpolation."""
import csv
import hashlib
import json
import math
import statistics
from pathlib import Path
from experiments.agent_sandbox.pilot.observability import redact


def export_jsonl(path,out,*,mission_id,vehicle_id,expected_sha=None,include_positions=False,time_origin=None,clock_name="RECORDED_HOST_MONOTONIC_SECONDS"):
    path=Path(path);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    for identifier in (vehicle_id,mission_id):
        if not identifier or any(x not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-' for x in identifier):
            raise ValueError('identifier cannot become a path')
    if path.stat().st_size>16*1024*1024: raise ValueError('telemetry size limit')
    with path.open('rb') as stream: raw=stream.read(16*1024*1024+1)
    if len(raw)>16*1024*1024: raise ValueError('telemetry size limit')
    sha=hashlib.sha256(raw).hexdigest()
    if expected_sha is not None and sha!=expected_sha: raise ValueError('telemetry provenance hash mismatch')
    records=[json.loads(line) for line in raw.splitlines() if line.strip()]
    if len(records)>100000: raise ValueError('telemetry count limit')
    signals={};events=[];skipped=0;unsupported_mavlink={}
    def put(name,t,value,unit):
        if type(value) not in (int,float) or not math.isfinite(value): return
        signals.setdefault(name,dict(unit=unit,observations=[]))['observations'].append((t,value))
    clock=[]
    for row in records:
        t=row.get('monotonic')
        if type(t) not in (int,float) or not math.isfinite(t): skipped+=1;continue
        clock.append(t)
        if row.get('kind')=='signal':
            name=row['signal']
            if name not in ('armed','custom_mode','height_amsl_m','latitude','longitude'): raise ValueError('unknown normalized signal')
            put(name,t,row.get('value'),row['unit'])
        elif row.get('kind')=='odometry':
            for key,label,unit in [('speed','speed_mps','m/s'),('z','height_local_m','m')]:
                put(label,t,row.get(key),unit)
            if include_positions:
                for key in ['x','y']: put('position_'+key+'_m',t,row.get(key),'m')
        elif row.get('kind')=='mavlink':
            m=row.get('message',{});typ=m.get('mavpackettype')
            if typ not in ('HEARTBEAT','SYS_STATUS','BATTERY_STATUS','STATUSTEXT','GLOBAL_POSITION_INT','LOCAL_POSITION_NED'):
                unsupported_mavlink[typ]=unsupported_mavlink.get(typ,0)+1
            if typ=='HEARTBEAT':
                if type(m.get('base_mode')) is int: put('armed',t,int(bool(m['base_mode']&128)),'bool')
                put('custom_mode',t,m.get('custom_mode'),'enum_MAVLink')
            if typ=='GLOBAL_POSITION_INT':
                for field,name,scale,unit in [('alt','height_amsl_m',1000,'m_AMSL'),('relative_alt','relative_height_m',1000,'m'),
                                              ('vz','vertical_speed_up_mps',-100,'m/s')]:
                    v=m.get(field)
                    if type(v) in (int,float): put(name,t,v/scale,unit)
                vx,vy=m.get('vx'),m.get('vy')
                if type(vx) in (int,float) and type(vy) in (int,float): put('global_horizontal_speed_mps',t,math.hypot(vx,vy)/100,'m/s')
                hdg=m.get('hdg')
                if type(hdg) in (int,float) and 0<=hdg<36000: put('heading_deg',t,hdg/100,'deg')
                if include_positions:
                    for field,label in [('lat','latitude'),('lon','longitude')]:
                        v=m.get(field)
                        if type(v) in (int,float): put(label,t,v/1e7,'deg')
            if typ=='LOCAL_POSITION_NED':
                for field in ('vx','vy','vz'):
                    put('ned_'+field+'_mps',t,m.get(field),'m/s_NED')
                put('ned_z_down_m',t,m.get('z'),'m_NED')
                if include_positions:
                    for field in ('x','y'): put('ned_'+field+'_m',t,m.get(field),'m_NED')
            if typ in ('SYS_STATUS','BATTERY_STATUS'):
                # Keep individual battery monitors separate from the aggregate SYS_STATUS stream.
                prefix=('battery_'+str(m['id'])+'__') if typ=='BATTERY_STATUS' and type(m.get('id')) is int else ''
                pct=m.get('battery_remaining')
                if type(pct) in (int,float) and 0<=pct<=100: put(prefix+'battery_percent',t,pct,'%')
                current=m.get('current_battery')
                if type(current) in (int,float) and current>=0: put(prefix+'current_a',t,current/100,'A')
                voltage=m.get('voltage_battery')
                if type(voltage) in (int,float) and 0<voltage<65535: put(prefix+'voltage_v',t,voltage/1000,'V')
                if typ=='BATTERY_STATUS':
                    cells=m.get('voltages',[]);extra=m.get('voltages_ext',[])
                    if isinstance(cells,list) and cells and cells[0]!=65535:
                        valid=[v for v in cells+extra if type(v) is int and 0<v<65535]
                        if valid: put(prefix+'voltage_v',t,sum(valid)/1000,'V')
                    remaining=m.get('time_remaining')
                    if type(remaining) in (int,float) and remaining>0: put(prefix+'time_remaining_s',t,remaining,'s')
                    consumed=m.get('current_consumed')
                    if type(consumed) in (int,float) and consumed>=0: put(prefix+'consumed_mah',t,consumed,'mAh')
            if typ=='STATUSTEXT': events.append((t,'STATUSTEXT',redact(m.get('text',''),include_content=True)))
        else: skipped+=1
    origin=time_origin if time_origin is not None else min(clock) if clock else None
    files=[]
    for name,signal in signals.items():
        file=out/(vehicle_id+'__'+name+'.csv')
        with file.open('w',newline='') as stream:
            writer=csv.writer(stream);writer.writerow(['time_s',name]);writer.writerows((t-origin,v) for t,v in signal['observations'])
        intervals=[b[0]-a[0] for a,b in zip(signal['observations'],signal['observations'][1:]) if b[0]>a[0]]
        files.append(dict(file=file.name,unit=signal['unit'],rows=len(signal['observations']),
                          observed_median_interval_s=statistics.median(intervals) if intervals else None,
                          observed_median_frequency_hz=1/statistics.median(intervals) if intervals else None,
                          out_of_order=sum(a[0]>b[0] for a,b in zip(signal['observations'],signal['observations'][1:])),
                          sha256=hashlib.sha256(file.read_bytes()).hexdigest()))
    def safe(text): return "'"+text if text.startswith(('=','+','-','@')) else text
    with (out/'events.csv').open('w',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['time_s','event','text'])
        writer.writerows((t-origin,k,safe(str(v))) for t,k,v in events)
    metadata=dict(schema='tfg.plotjuggler.export/1',mission_id=mission_id,vehicle_id=vehicle_id,
        source_sha256=sha,clock=clock_name,origin_s=origin,
        interpolation=False,positions_included=include_positions,signals=files,event_rows=len(events),
        skipped_records=skipped,source_records=len(records),
        unsupported_mavlink_types=unsupported_mavlink,
        absent_signals_not_fabricated=['distance_to_target','waypoint_error']+[s for s in ['battery_percent','voltage_v','current_a'] if not any(name==s or name.endswith('__'+s) for name in signals)],
        coordinate_policy='EXPLICIT_LOCAL_OPT_IN' if include_positions else 'OMITTED_BY_DEFAULT',
        derived_signals={'global_horizontal_speed_mps':'hypot(observed vx, observed vy) / 100', 'vertical_speed_up_mps':'-observed GLOBAL_POSITION_INT.vz / 100'},
        cross_run_alignment='relative first observation only; NOT a shared absolute clock')
    (out/'metadata.json').write_text(json.dumps(metadata,sort_keys=True,indent=2)+'\n')
    return metadata


def export_versioned_ros(path,out,include_positions=False):
    """Read the committed observer wrapper. Preserve original sample times and source hash."""
    from experiments.agent_sandbox.pilot.validator import strict_json
    path=Path(path);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    with path.open('rb') as stream: raw=stream.read(1024*1024+1)
    if len(raw)>1024*1024: raise ValueError('observer size limit')
    wrapper=strict_json(raw);data=strict_json(wrapper['stdout'])
    grouped={}
    for topic,observations in data['observations'].items():
        parts=topic.split('/')
        if len(parts)<4 or parts[1]!='ap' or not parts[2].startswith('v') or not parts[2][1:].isdigit(): continue
        vehicle='ap_'+parts[2]
        rows=grouped.setdefault(vehicle,[])
        for sample in observations:
            t=sample['elapsed_seconds'];message=sample['message']
            values=[]
            if topic.endswith('/status'):
                if type(message.get('armed')) is bool: values.append(('armed',int(message['armed']),'bool'))
                if type(message.get('mode')) is int: values.append(('custom_mode',message['mode'],'ArduPilot_mode'))
            elif topic.endswith('/geopose/filtered'):
                position=message['pose']['position'];values.append(('height_amsl_m',position['altitude'],'m_AMSL'))
                if include_positions:
                    values.extend([(k,position[k],'deg') for k in ('latitude','longitude')])
            for name,value,unit in values:
                rows.append(dict(kind='signal',monotonic=t,signal=name,value=value,unit=unit,
                                 original_timestamp=sample['received_at_utc'],source_topic=topic))
    results=[]
    for vehicle,rows in grouped.items():
        directory=out/vehicle;directory.mkdir(exist_ok=True)
        staged=directory/'observed-signals.jsonl'
        staged.write_text(''.join(json.dumps(row,sort_keys=True)+'\n' for row in rows))
        result=export_jsonl(staged,directory,mission_id='historical-preflight-diagnostic',vehicle_id=vehicle,
                            include_positions=include_positions,time_origin=0,
                            clock_name='RECORDED_OBSERVER_ELAPSED_SECONDS')
        result['versioned_wrapper_sha256']=hashlib.sha256(raw).hexdigest()
        result['source_schema']='recorded subscriber observation wrapper; no vehicle identity inferred beyond namespace'
        (directory/'metadata.json').write_text(json.dumps(result,sort_keys=True,indent=2)+'\n')
        results.append(result)
    return results
