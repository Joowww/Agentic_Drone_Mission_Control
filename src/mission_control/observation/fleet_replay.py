"""Version 2 read-only fleet replay from existing evidence. Never connects to a vehicle."""
from __future__ import annotations
import argparse
import csv
import io
import json
import math
from pathlib import Path
import uuid
from mission_control.observation.evidence_bundle import VerifiedBundle, sha
from mission_control.observation.safeflight.fleet_exchange import FleetReader, envelope, seconds, CLOCKS


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,sort_keys=True,indent=2,allow_nan=False)+'\n')


def reconstruct(directory):
    """Rebuild the mirror from NDJSON, without changing source identities or granting authorization."""
    root=Path(directory);meta=json.loads((root/'session.json').read_bytes())
    reader=FleetReader(meta['mission_id'],meta['source_run_id'],meta['bindings'],version=2)
    # Fixed replay time: source envelopes can be verified later without claiming live freshness.
    from mission_control.observation.safeflight.fleet_exchange import seconds
    now=seconds(meta['emitted_at'])
    with(root/'messages.jsonl').open('rb')as f:
        for line in f:
            receipt=reader.consume_json(line,now=now)
            if receipt['status']not in {'ACCEPTED','DUPLICATE'}:raise ValueError('reconstruction refused: '+receipt['reason'])
    return reader.snapshot(now=now)


def _kind(value):
    if value=='SIMULATED_ADAPTER':return value
    if value in {'REAL_SITL','RECORDED_ARDUCOPTER_SITL','RECORDED_GAZEBO_ROVER','RECORDED_SITL'}:return 'RECORDED_SITL'
    raise ValueError('unsupported source provenance')


def read_samples(raw):
    rows=[]
    columns={'latitude_deg':'latitude_deg','longitude_deg':'longitude_deg','relative_height_m':'relative_height_m',
             'altitude_m':'relative_height_m','speed_mps':'speed_mps','voltage_v':'voltage_v','current_a':'current_a','battery_percent':'battery_percent'}
    for row in csv.DictReader(io.StringIO(raw.decode())):
        time=row.get('time_s',row.get('source_time_s'))
        if time is None:raise ValueError('source sample clock absent')
        p={'sample_t_s':float(time)}
        for source,target in columns.items():
            if row.get(source)not in(None,''):p[target]=float(row[source])
        for key in('waypoint_index','mode'):
            if row.get(key)not in(None,''):p[key]=int(row[key])if key=='waypoint_index'else row[key]
        for key in('armed','connected'):
            if row.get(key)not in(None,''):
                if row[key].lower()not in {'true','false','0','1'}:raise ValueError('boolean source field')
                p[key]=row[key].lower()in {'true','1'}
        if any(isinstance(v,float)and not math.isfinite(v)for v in p.values()):raise ValueError('nonfinite source sample')
        rows.append(p)
    if any(a['sample_t_s']>b['sample_t_s']for a,b in zip(rows,rows[1:])):raise ValueError('source samples out of order')
    return rows


def _write(out,mission_id,source_run_id,bindings,vehicles,*,source_index,identity_origin):
    from mission_control.observation.safeflight.fleet_exchange import stamp
    out=Path(out)
    if out.exists():raise FileExistsError('replay output must be new')
    # Validate fully in memory before publishing a mirror or claiming replay success.
    emitted=stamp();reader=FleetReader(mission_id,source_run_id,bindings,version=2);messages=[]
    for vid,source in vehicles.items():
        seq=0;b=bindings[vid]
        def emit(typ,payload):
            nonlocal seq
            seq+=1;m=envelope(mission_id=mission_id,run_id=source_run_id,vehicle_id=vid,binding=b,plan_hash=b['plan_hash'],
                sequence=seq,typ=typ,payload=payload,data_kind='OFFLINE_REPLAY',sent_at=emitted,version=2)
            receipt=reader.consume(m,now=seconds(emitted))
            if receipt['status']!='ACCEPTED':raise ValueError(vid+': '+receipt['reason'])
            messages.append(m)
        if b['plan_hash']is not None:emit('PLAN_ASSIGNED',dict(artifact_sha256=b['plan_hash'],format='QGC_PLAN'))
        # Replay never announces an old approval as a new valid permission.
        emit('AUTHORIZATION_STATUS',dict(state='NOT_APPROVED',approval_id='none',source='TEST_FIXTURE'))
        stream=[(p['sample_t_s'],0,'TELEMETRY',p)for p in source['samples']]
        stream +=[(e['sample_t_s'],1,'EXECUTION_EVENT',e)for e in source.get('events',[])]
        for _,_,typ,payload in sorted(stream,key=lambda r:(r[0],r[1])):emit(typ,payload)
        end=dict(state='REPLAY_FINISHED',completion_confirmed=False,recorded_state=source['recorded_state'])
        if source.get('observed_final_armed')is not None:end['observed_final_armed']=source['observed_final_armed']
        if source.get('recorded_completion_confirmed')is not None:end['recorded_completion_confirmed']=source['recorded_completion_confirmed']
        emit('END_STATE',end)
    out.mkdir(parents=True)
    session=dict(schema='tfg.fleet-replay/1',protocol_version=2,replay_id='REPLAY-'+uuid.uuid4().hex[:12],mission_id=mission_id,
        source_run_id=source_run_id,identity_origin=identity_origin,bindings=bindings,emitted_at=emitted,
        status='REPLAY_FINISHED',authority_granted=False,physical_commands_sent=0,
        limits=['Read-only evidence replay, not a new execution','Connection values are historical, never a live link claim',
                'Missing measurements and events remain absent','Source checksum binding is not cryptographic authentication'])
    save(out/'session.json',session);save(out/'source-index.json',source_index)
    (out/'messages.jsonl').write_text(''.join(json.dumps(m,sort_keys=True,allow_nan=False)+'\n'for m in messages))
    save(out/'snapshot.json',reader.snapshot(now=seconds(emitted)));save(out/'audit.json',reader.audit)
    assert reconstruct(out)==reader.snapshot(now=seconds(emitted))
    return session


def from_pipeline(bundle,out):
    source=VerifiedBundle(bundle);source.verify();report=source.json('pipeline.json')
    if 'execution'not in report:raise ValueError('no recorded execution to replay')
    run=report['execution'];manifest=source.json('mission/manifest.json');bindings={};vehicles={}
    if not report['mission_id']==manifest['mission_id']==run['mission_id']or report['run_id']!=run['execution_id']:raise ValueError('mission/run binding differs')
    native_events={vid:[]for vid in run['vehicles']}
    if 'fleet/messages.jsonl'in source.files:
        original=FleetReader(report['mission_id'],run['execution_id'],source.json('fleet/bindings.json'))
        for raw in source.read('fleet/messages.jsonl').decode().splitlines():
            message=json.loads(raw)
            receipt=original.consume_json(raw,now=seconds(message['sent_at']))
            if receipt['status']not in{'ACCEPTED','DUPLICATE'}:raise ValueError('source event contract: '+receipt['reason'])
            if receipt['status']=='ACCEPTED'and message['type']=='EXECUTION_EVENT':native_events[message['vehicle_id']].append(message['payload'])
    indexed={v['vehicle_id']:v for v in manifest['vehicles']}
    for vid,v in run['vehicles'].items():
        assigned=indexed[vid]['plan'];plan=source.read('mission/'+assigned['path'])
        if sha(plan)!=assigned['sha256']or v['plan_sha256']!=assigned['sha256']:raise ValueError('assigned plan hash differs')
        kind=_kind(v.get('data_kind',report['data_kind']));binding=v['binding']
        bindings[vid]=dict(sysid=binding['sysid'],link_id='evidence-'+sha(source.index_raw)[:16]+'-'+vid,
            vehicle_class=binding['vehicle_class'],plan_hash=assigned['sha256'],plan_id='sha256:'+assigned['sha256'],
            source_data_kind=kind,source_sha256=sha(source.index_raw),sample_clock='MODEL_SECONDS'if kind=='SIMULATED_ADAPTER'else'SOURCE_SECONDS')
        csvname='telemetry/'+vid+'/trajectory.csv';samples=read_samples(source.read(csvname))if csvname in source.files else[]
        events=native_events[vid]  # Existing events only; no transitions inferred from an endpoint.
        result=v.get('result')or{};confirmation=(result.get('completion')or{}).get('status')
        vehicles[vid]=dict(samples=samples,events=events,recorded_state=v['status'],observed_final_armed=result.get('final_armed'),
            recorded_completion_confirmed=True if confirmation in{'CONFIRMED_SIMULATED','CONFIRMED_OBSERVATIONS'}else None)
    session=_write(out,report['mission_id'],run['execution_id'],bindings,vehicles,source_index=source.index,
        identity_origin='NATIVE_EXECUTION_IDS; PLAN_ID_DERIVED_FROM_ASSIGNED_CONTENT_HASH')
    (Path(out)/'source-report.json').write_bytes(source.read('pipeline.json'))
    return session


def from_telemetry(exports,out,*,sysid,link_id,vehicle_class):
    root=Path(exports);raw=(root/'metrics.json').read_bytes();csvraw=(root/'trajectory.csv').read_bytes();metrics=json.loads(raw)
    kind=_kind(metrics['data_kind']);vid=metrics['vehicle_id'];native_sysid=(metrics.get('source')or{}).get('sysid')
    if native_sysid is not None and native_sysid!=sysid:raise ValueError('recorded SYSID differs from binding')
    source_index=dict(metrics_sha256=sha(raw),trajectory_sha256=sha(csvraw))
    fingerprint=sha(json.dumps(source_index,sort_keys=True).encode())
    bindings={vid:dict(sysid=sysid,link_id=link_id,vehicle_class=vehicle_class,plan_hash=None,plan_id=None,
        source_data_kind=kind,source_sha256=fingerprint,sample_clock=(metrics.get('source')or{}).get('clock')if (metrics.get('source')or{}).get('clock')in CLOCKS else'SOURCE_SECONDS')}
    source_state=metrics.get('state',metrics.get('mission_completion','NOT_RECORDED'))
    vehicles={vid:dict(samples=read_samples(csvraw),events=[],recorded_state=source_state,observed_final_armed=metrics.get('final_armed'))}
    session=_write(out,metrics['mission_id'],'evidence-'+fingerprint[:20],bindings,vehicles,source_index=source_index,
        identity_origin='MISSION_ID_FROM_EXPORT; RUN_ID_DERIVED_FROM_EVIDENCE_HASH; LINK_ID_CONFIGURED; PLAN_NOT_RECORDED')
    (Path(out)/'source').mkdir();(Path(out)/'source/metrics.json').write_bytes(raw);(Path(out)/'source/trajectory.csv').write_bytes(csvraw)
    return session


def main():
    p=argparse.ArgumentParser(description=__doc__);source=p.add_mutually_exclusive_group(required=True)
    source.add_argument('--pipeline',type=Path);source.add_argument('--telemetry',type=Path)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--sysid',type=int);p.add_argument('--link-id')
    p.add_argument('--vehicle-class',choices=['ArduCopter','ArduRover']);a=p.parse_args()
    if a.telemetry and(not a.sysid or not a.link_id or not a.vehicle_class):p.error('telemetry requires explicit identity and class')
    r=from_pipeline(a.pipeline,a.out)if a.pipeline else from_telemetry(a.telemetry,a.out,sysid=a.sysid,link_id=a.link_id,vehicle_class=a.vehicle_class)
    print(json.dumps(r,indent=2))


if __name__=='__main__':main()
