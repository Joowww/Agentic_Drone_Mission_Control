"""Read-only, hash-pinned import of a recorded three-vehicle native SITL run. Never starts an executor."""
from __future__ import annotations
import argparse
import csv
from datetime import datetime,timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import stat
import uuid
from mission_control.domain import plans
from mission_control.observation.evidence_bundle import VerifiedBundle
from mission_control.adapters.safeflight.fleet_exchange import FleetReader, envelope
from multiagent.supervisor.pipeline_demo import save, refresh_artifacts, replay_bundle

EXECUTION='EXE-0c16b23d00c1'
MISSION='SUP-20261127T190007Z-6ce40de7ee'
RUN=f'runs/{MISSION}__{EXECUTION}/run.json'


def sha(raw):return hashlib.sha256(raw).hexdigest()


def read_bounded(root,name):
    parts=Path(name).parts
    if not parts or Path(name).is_absolute()or '..'in parts:raise ValueError('relative evidence path')
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            nxt=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=nxt
        source=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        try:
            before=os.fstat(source)
            if not stat.S_ISREG(before.st_mode)or before.st_size>2*1024*1024:raise ValueError('bounded regular evidence required')
            with os.fdopen(os.dup(source),'rb')as stream:raw=stream.read(2*1024*1024+1)
            after=os.fstat(source)
            if len(raw)>2*1024*1024 or(before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('evidence changed')
            return raw
        finally:os.close(source)
    finally:os.close(fd)


def capture(bundle,mission,out,*,expected_seal):
    """Copy a selected excerpt after checking it against the original supplied seal. Originals stay untouched."""
    bundle,mission,out=Path(bundle),Path(mission),Path(out)
    if out.exists():raise FileExistsError('new capture directory required')
    seal=read_bounded(bundle,'SHA256SUMS')
    if sha(seal)!=expected_seal:raise ValueError('source seal differs from pinned digest')
    entries={}
    for line in seal.decode().splitlines():
        digest,name=line.split('  ',1);name=name.removeprefix('./')
        if name in entries:raise ValueError('duplicate source seal path')
        entries[name]=digest
    runraw=read_bounded(bundle,RUN);run=json.loads(runraw)
    if sha(runraw)!=entries.get(RUN)or run.get('execution_id')!=EXECUTION or run.get('mission_id')!=MISSION:raise ValueError('recorded run identity or digest')
    selected={RUN:runraw,'ANNOTATIONS.json':read_bounded(bundle,'ANNOTATIONS.json')}
    for vid in run['vehicles']:
        for name in (str(Path(RUN).parent/(vid+'.trace.jsonl')),f'telemetry/{EXECUTION}/{vid}.events.jsonl',f'telemetry/{EXECUTION}/{vid}.tlog'):
            selected[name]=read_bounded(bundle,name)
    for name,raw in selected.items():
        if sha(raw)!=entries.get(name):raise ValueError('sealed input altered: '+name)
    manifest_raw=read_bounded(mission,'manifest.json');manifest=json.loads(manifest_raw)
    if manifest.get('mission_id')!=MISSION:raise ValueError('mission identity')
    selected['mission/manifest.json']=manifest_raw
    for v in manifest['vehicles']:
        for field in ('plan','mission_json'):
            if v.get(field):
                name=v[field]['path'];raw=read_bounded(mission,name)
                if sha(raw)!=v[field]['sha256']:raise ValueError('mission file altered')
                selected['mission/'+name]=raw
    for name in ('request.json','proposal.json','decisions.json'):
        selected['mission/'+name]=read_bounded(mission,name)
    selected['original-SHA256SUMS']=seal
    out.mkdir(parents=True)
    for name,raw in selected.items():
        p=out/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
    save(out/'selection.json',dict(schema='tfg.native-evidence-excerpt/1',execution_id=EXECUTION,mission_id=MISSION,
        original_seal_sha256=expected_seal,scope='Selected sealed run/telemetry; separate original mission files bound by plan hashes',
        authenticity='Source integrity and recorded provenance only; no independent observer authentication',
        files={name:sha(raw)for name,raw in selected.items()}))
    refresh_artifacts(out)
    return len(selected)


def import_recorded(source,out):
    source=VerifiedBundle(source);source.verify();selection=source.json('selection.json')
    if selection.get('schema')!='tfg.native-evidence-excerpt/1':raise ValueError('excerpt schema')
    for name,digest in selection['files'].items():
        if sha(source.read(name))!=digest:raise ValueError('excerpt file differs from selection')
    run=source.json(RUN);manifest=source.json('mission/manifest.json');out=Path(out)
    if out.exists():raise FileExistsError('new import directory required')
    if (run.get('schema')!='tfg.multiagent.multi-vehicle-run/1'or run.get('data_kind')!='REAL_SITL'or run.get('rover_profile')!='SITL_NATIVE'
        or run.get('execution_id')!=EXECUTION or run.get('mission_id')!=MISSION or manifest.get('mission_id')!=MISSION):raise ValueError('native source identity/provenance')
    if manifest.get('manifest_sha256')!=plans.digest({k:v for k,v in manifest.items()if k!='manifest_sha256'}):raise ValueError('manifest integrity')
    expected={'drone_01':(1,'ArduCopter'),'drone_02':(2,'ArduCopter'),'rover_01':(3,'ArduRover')}
    if set(run['vehicles'])!=set(expected):raise ValueError('three vehicle identities required')
    if len(manifest['vehicles'])!=3 or {v['vehicle_id']for v in manifest['vehicles']}!=set(expected):raise ValueError('mission vehicle identities')
    vehicles=[];rows_by_vehicle={};events_by_vehicle={};bindings={};emitted=datetime.now(timezone.utc).isoformat()
    for vid,record in run['vehicles'].items():
        binding=record['binding']
        if type(binding['sysid'])is not int or(binding['sysid'],binding['vehicle_class'])!=expected[vid]or record.get('data_kind')!='REAL_SITL':raise ValueError('SYSID/class binding')
        assigned=next(v for v in manifest['vehicles']if v['vehicle_id']==vid)
        raw=source.read('mission/'+assigned['plan']['path'])
        if sha(raw)!=record['plan_sha256']or sha(raw)!=assigned['plan']['sha256']:raise ValueError('recorded plan hash')
        trace_name=str(Path(RUN).parent/(vid+'.trace.jsonl'));trace=source.read(trace_name)
        if sha(trace)!=run['files_sha256'].get(vid+'.trace.jsonl'):raise ValueError('recorded trace hash')
        rows=[json.loads(line)for line in trace.decode().splitlines()];previous=-1
        for p in rows:
            if (not all(type(p[k])in(int,float)and math.isfinite(p[k])for k in ('t','lat','lon','alt','speed'))
                or p['t']<previous or not(-90<=p['lat']<=90 and -180<=p['lon']<=180)or p['speed']<0 or type(p['armed'])is not bool):raise ValueError('invalid or unordered recorded sample')
            previous=p['t']
        rows_by_vehicle[vid]=rows
        events_by_vehicle[vid]=[json.loads(line)for line in source.read(f'telemetry/{EXECUTION}/{vid}.events.jsonl').decode().splitlines()]
        result=record.get('result')or{};steps=result.get('steps')or[]
        peak=max((p['speed']for p in rows),default=None)
        plan_items=json.loads(raw)['mission']['items'];speeds=[i['params'][1]for i in plan_items if i['command']==178]
        limit=speeds[-1]if speeds else None
        terminal=steps[-1]if steps else{}
        vehicles.append(dict(vehicle_id=vid,sysid=binding['sysid'],vehicle_class=binding['vehicle_class'],
            original_status=record['status'],plan_sha256=sha(raw),samples=len(rows),sample_clock='PER_VEHICLE_AUTOPILOT_BOOT_SECONDS',
            recorded_duration_s=result.get('duration_s'),recorded_path_m=result.get('path_m'),
            peak_horizontal_speed_mps=peak,plan_speed_mps=limit,peak_above_nominal_plan_speed=None if limit is None or peak is None else peak>limit,
            adapter_speed_ceiling_mps=None if limit is None else round(limit*1.2+.2,2),
            recorded_waypoint_results=[s for s in steps if s.get('kind')=='WAYPOINT'],recorded_terminal=terminal,
            final_mode=result.get('final_mode'),final_armed=result.get('final_armed'),released=record.get('released'),
            terminal_crosscheck=(result.get('final_armed')is False and terminal.get('disarmed')is True
                                 and terminal.get('kind')in {'LAND','HOLD+DISARM'} and bool(rows)
                                 and rows[-1]['armed']is False and rows[-1]['mode']==(9 if binding['vehicle_class']=='ArduCopter'else 4)),
            transition_modes_observed=[e for e in events_by_vehicle[vid]if e.get('event')=='MODE'],
            source_trace_sha256=sha(trace)))
        bindings[vid]=dict(sysid=binding['sysid'],link_id='native-recorded-'+vid,plan_hash=sha(raw),vehicle_class=binding['vehicle_class'])
    # All source validation precedes publication of a derived bundle.
    out.mkdir(parents=True);archive=out/'recorded-source';archive.mkdir()
    for name in source.files:
        target=archive/'raw'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(source.read(name))
        if name.startswith('mission/'):
            target=archive/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(source.read(name))
    messages=[];reader=FleetReader(MISSION,EXECUTION,bindings)
    for vid,events in events_by_vehicle.items():
        seq=0
        for event in events:
            if event.get('event')!='MODE':continue
            mode=event.get('custom_mode');labels=[]
            if bindings[vid]['vehicle_class']=='ArduCopter'and mode in (9,6):labels.append('LAND_OBSERVED'if mode==9 else'RTL_OBSERVED')
            if type(event.get('armed'))is bool:labels.append('ARM_OBSERVED'if event['armed']else'DISARM_OBSERVED')
            for label in labels:
                seq+=1;m=envelope(mission_id=MISSION,run_id=EXECUTION,vehicle_id=vid,binding=bindings[vid],plan_hash=bindings[vid]['plan_hash'],
                    sequence=seq,typ='EXECUTION_EVENT',payload=dict(event=label,sample_t_s=event['t'],detail='POSTHOC projection of recorded MODE event; source event sha256='+plans.digest(event)),data_kind='RECORDED_SITL',sent_at=emitted)
                receipt=reader.consume(m,now=datetime.fromisoformat(emitted).timestamp())
                if receipt['status']!='ACCEPTED':raise ValueError('recorded event projection: '+receipt['reason'])
                messages.append(m)
        text=io.StringIO(newline='');writer=csv.DictWriter(text,fieldnames=['source_time_s','latitude_deg','longitude_deg','relative_height_m','speed_mps','mode','armed']);writer.writeheader()
        for p in rows_by_vehicle[vid]:
            # ArduPilot vehicle-specific enums. Unknown mode remains a raw number in source, not a guessed enum.
            modes={0:'STABILIZE',4:'GUIDED',6:'RTL',9:'LAND'}if bindings[vid]['vehicle_class']=='ArduCopter'else{0:'MANUAL',4:'HOLD',15:'GUIDED'}
            writer.writerow(dict(source_time_s=p['t'],latitude_deg=p['lat'],longitude_deg=p['lon'],relative_height_m=p['alt'],speed_mps=p['speed'],mode=modes.get(p['mode'],'UNKNOWN'),armed=str(p['armed']).lower()))
        target=archive/'telemetry'/vid;target.mkdir(parents=True);(target/'trajectory.csv').write_bytes(text.getvalue().encode())
    (archive/'fleet').mkdir();(archive/'fleet/messages.jsonl').write_text(''.join(json.dumps(m,sort_keys=True)+'\n'for m in messages));save(archive/'fleet/bindings.json',bindings)
    report=dict(schema='tfg.pipeline-demo/1',mission_id=MISSION,run_id=EXECUTION,data_kind='RECORDED_SITL',status='RECORDED_'+run['global'],
        interpretation='RECORDED_DETERMINISTIC_SUPERVISOR_NO_NEW_LLM_INFERENCE',execution=run,physical_commands_sent=0,opik_remote_sent=False,errors=[],
        stages=[dict(stage='posthoc_native_evidence_import',status='VERIFIED_SELECTED_BYTES')],
        source=dict(index_sha256=sha(source.index_raw),original_seal_sha256=selection['original_seal_sha256'],new_execution=False,simulator='ARDUPILOT_NATIVE_SITL_NOT_GAZEBO'),
        limitations=['Current checks are posthoc, not preflight validation','Independent source authentication is not established','Per-vehicle boot clocks are not a shared UTC timeline','Native source bytes and statuses are preserved'])
    save(archive/'pipeline.json',report);refresh_artifacts(archive)
    replay=replay_bundle(archive,out/'replay')
    decisions=run.get('decisions',[]);air_ends=[d['at']for d in decisions if d.get('decision')=='RESULT'and d.get('vehicle_id')in {'drone_01','drone_02'}]
    ground_starts=[d['at']for d in decisions if d.get('decision')=='EXECUTE'and d.get('vehicle_id')=='rover_01']
    dependency=bool(len(air_ends)==2 and ground_starts and max(datetime.fromisoformat(t)for t in air_ends)<min(datetime.fromisoformat(t)for t in ground_starts))
    starts=[datetime.fromisoformat(d['at'])for d in decisions if d.get('decision')=='EXECUTE']
    ends=[datetime.fromisoformat(d['at'])for d in decisions if d.get('decision')=='RESULT']
    dossier=dict(schema='tfg.native-sitl-dossier/1',mission_id=MISSION,execution_id=EXECUTION,original_global=run['global'],simulator='ARDUPILOT_NATIVE_SITL_NOT_GAZEBO',
        planning='DETERMINISTIC_NO_NEW_HERMES_INFERENCE',analysis='POSTHOC',vehicles=vehicles,decisions=decisions,rover_after_both_drone_results=dependency,
        source_index_sha256=sha(source.index_raw),source_seal_sha256=selection['original_seal_sha256'],annotations=source.json('ANNOTATIONS.json')['runs'].get(EXECUTION),
        replay_status=replay['status'],new_execution=False,commands_sent_by_importer=0,
        recorded_decision_span_utc_s=(max(ends)-min(starts)).total_seconds()if starts and ends else None,
        limitations=['Peak speeds must be compared separately with nominal plan speed and the recorded adapter tolerance',
                     'Decision span uses recorded supervisor UTC; per-vehicle duration/path use their recorded definitions and are not summed across parallel vehicles',
                     'Original COMPLETED is a recorded outcome, not a new operational authorization',
                     'No new simulator or vehicle was contacted; raw tlogs and event logs are unchanged copies'])
    save(out/'dossier.json',dossier)
    lines=['# Recorded native SITL mission dossier','',f'Mission `{MISSION}`, execution `{EXECUTION}`. POSTHOC analysis. Native ArduPilot SITL, not Gazebo. Deterministic planning, no new model inference.','',
           '| Vehicle | SYSID | Recorded status | Samples | Peak horizontal m/s | Plan m/s | Final armed | Released |','|---|---:|---|---:|---:|---:|---|---|']
    lines += [f"| {v['vehicle_id']} | {v['sysid']} | {v['original_status']} | {v['samples']} | {v['peak_horizontal_speed_mps']} | {v['plan_speed_mps']} | {v['final_armed']} | {v['released']} |"for v in vehicles]
    lines += ['',f'Rover dispatched after both drone results: {dependency}.',f'Replay status: {replay["status"]}.','']+['- '+x for x in dossier['limitations']]
    (out/'DOSSIER.md').write_text('\n'.join(lines)+'\n');return dossier


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--excerpt',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    a=p.parse_args();r=import_recorded(a.excerpt,a.out);print(json.dumps(dict(execution_id=r['execution_id'],status=r['replay_status'],new_execution=False)))
    raise SystemExit(0 if r['replay_status']=='REPLAY_FINISHED'else 2)

if __name__=='__main__':main()
