"""Reproducible evidence coverage and replay measurements; no new flight or model call."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import time
from mission_control.observation.evidence_bundle import VerifiedBundle,sha
from mission_control.observation.fleet_replay import from_pipeline,from_telemetry,reconstruct

ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'multiagent/fixtures/fleet'


def save(path,value):path.write_text(json.dumps(value,sort_keys=True,indent=2)+'\n')


def table(path,rows):
    with path.open('w',newline='')as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def study(bundle,out,repetitions=3,plots=True):
    bundle=Path(bundle);out=Path(out)
    if out.exists():raise FileExistsError('new study output required')
    out.mkdir(parents=True);index=VerifiedBundle(bundle);index.verify();coverage=[];times=[];checks=[]
    workloads={'three_vehicle_model':lambda d:from_pipeline(bundle,d),
        'recorded_copter_export':lambda d:from_telemetry(BASE/'recorded_copter_export',d,sysid=1,link_id='recorded-sysid-1',vehicle_class='ArduCopter'),
        'recorded_rover_export':lambda d:from_telemetry(BASE/'recorded_rover_export',d,sysid=3,link_id='declared-recording-3',vehicle_class='ArduRover')}
    for workload,convert in workloads.items():
        for repeat in range(repetitions):
            directory=out/(workload+'-'+str(repeat));started=time.perf_counter();session=convert(directory);converted=time.perf_counter()
            state=reconstruct(directory);finished=time.perf_counter()
            assert state==json.loads((directory/'snapshot.json').read_bytes())
            count=sum(1 for _ in(directory/'messages.jsonl').open())
            times.append(dict(workload=workload,repeat=repeat,conversion_verified_s=converted-started,reconstruction_s=finished-converted,
                messages=count,bytes=(directory/'messages.jsonl').stat().st_size,source_data_kind=next(iter(session['bindings'].values()))['source_data_kind']))
            if repeat==0:
                messages=[json.loads(line)for line in(directory/'messages.jsonl').read_text().splitlines()]
                for vid,snapshot in state.items():
                    samples=[m['payload']for m in messages if m['vehicle_id']==vid and m['type']=='TELEMETRY']
                    fields=set().union(*(set(sample)for sample in samples))if samples else set()
                    events=snapshot['events'];end=snapshot.get('recorded_end',{})
                    coverage.append(dict(workload=workload,vehicle_id=vid,source_data_kind=snapshot['source_data_kind'],sample_clock=snapshot['sample_clock'],
                        plan_hash_known=session['bindings'][vid]['plan_hash']is not None,position_samples='latitude_deg'in fields,
                        per_sample_speed='speed_mps'in fields,per_sample_mode='mode'in fields,per_sample_waypoint='waypoint_index'in fields,
                        terminal_event=bool({'LAND_OBSERVED','RTL_OBSERVED','STOP_OBSERVED'}&set(events)),disarm_transition='DISARM_OBSERVED'in events,
                        final_armed_summary=end.get('observed_final_armed'),new_execution_confirmed=snapshot['completion_confirmed'],
                        live_connection_claimed=snapshot['connected'],source_sha256=snapshot['source_sha256']))
    # Negative controls are labelled mutations, kept separate from the frozen 56-case reference.
    for fault in('plan_bytes','missing_disarm'):
        copy=out/('negative-'+fault);shutil.copytree(bundle,copy)
        ledger=json.loads((copy/'artifacts.json').read_bytes())
        if fault=='plan_bytes':
            p=copy/'mission/plans/drone_1.plan';p.chmod(0o644);p.write_bytes(p.read_bytes()+b' ')
            expected='checksum'
        else:
            path=copy/'fleet/messages.jsonl';rows=[json.loads(line)for line in path.read_text().splitlines()];seq={};modified=[]
            for row in rows:
                if row['vehicle_id']=='drone_01'and row['type']=='EXECUTION_EVENT'and row['payload']['event']=='DISARM_OBSERVED':continue
                vid=row['vehicle_id'];seq[vid]=seq.get(vid,0)+1;row['sequence']=seq[vid];row['message_id']=f"{row['run_id']}.{vid}.{seq[vid]}";modified.append(row)
            path.write_text(''.join(json.dumps(row)+'\n'for row in modified))
            ledger['files']['fleet/messages.jsonl']=sha(path.read_bytes());save(copy/'artifacts.json',ledger)
            expected='END_SEQUENCE_UNCONFIRMED'
        try:from_pipeline(copy,out/('refused-'+fault))
        except(KeyError,ValueError)as error:
            checks.append(dict(fault=fault,expected=expected,observed_type=type(error).__name__,correct=expected in str(error),
                               provenance='EXPLICIT_SYNTHETIC_MUTATION_OF_A_COPY_NOT_HISTORICAL_EVIDENCE'))
        else:checks.append(dict(fault=fault,expected=expected,observed_type='ACCEPTED',correct=False,provenance='NEGATIVE_CONTROL'))
    summary=[]
    for workload in workloads:
        rows=[r for r in times if r['workload']==workload]
        for field in('conversion_verified_s','reconstruction_s'):
            values=[r[field]for r in rows];summary.append(dict(workload=workload,phase=field,n=len(values),median_s=statistics.median(values),min_s=min(values),max_s=max(values)))
    result=dict(schema='tfg.replay-study/1',source_index_sha256=sha(index.index_raw),repetitions=repetitions,coverage=coverage,times=times,
        summary=summary,negative_controls=checks,frozen_reference_modified=False,
        limits=['No new SITL flight, LLM inference or operational authorization',
                'Recorded link identifiers are configured; rover SYSID is declared because the export lacks it',
                'Missing transitions mean absent in the selected export, not proof that they never occurred',
                'Three workloads have different numbers of vehicles and samples; no speed ratio or ranking',
                'Repeated timing of fixed evidence is not additional independent validation cases',
                'Warm caches and fixed order; descriptive ranges, no inferential latency CI',
                'Original 56-case labels and intervals remain the separate immutable baseline'])
    table(out/'coverage.csv',coverage);table(out/'timings.csv',times);table(out/'summary.csv',summary);table(out/'negative-controls.csv',checks);save(out/'results.json',result)
    if plots:
        import matplotlib;matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        matplotlib.rcParams['svg.hashsalt']='replay-study-v1'
        columns=['plan_hash_known','position_samples','per_sample_speed','per_sample_mode','per_sample_waypoint','terminal_event','disarm_transition']
        fig,ax=plt.subplots(figsize=(10,4));data=[[int(row[c])for c in columns]for row in coverage]
        ax.imshow(data,cmap='Blues',vmin=0,vmax=1,aspect='auto');ax.set_xticks(range(len(columns)),columns,rotation=25,ha='right')
        ax.set_yticks(range(len(coverage)),[r['vehicle_id']+' / '+r['source_data_kind']for r in coverage]);ax.set_title('Available in the selected export; missing does not prove absence in flight')
        fig.tight_layout();fig.savefig(out/'coverage.png',dpi=180);fig.savefig(out/'coverage.svg',metadata={'Date':None});plt.close(fig)
        fig,axes=plt.subplots(1,3,figsize=(12,4))
        for ax,workload in zip(axes,workloads):
            rows=[r for r in times if r['workload']==workload]
            ax.boxplot([[r[k]for r in rows]for k in('conversion_verified_s','reconstruction_s')],tick_labels=['Verify + convert','Reconstruct'])
            ax.set_title(workload);ax.set_ylabel('Measured seconds, fixed workload');ax.tick_params(axis='x',rotation=15)
        fig.suptitle('Separate workloads, descriptive timing only; no causal or cross-workload comparison');fig.tight_layout()
        fig.savefig(out/'latency.png',dpi=180);fig.savefig(out/'latency.svg',metadata={'Date':None});plt.close(fig)
    (out/'METHOD.md').write_text('# Replay and evidence coverage\n\n'+ '\n'.join('- '+v for v in result['limits'])+'\n')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--repetitions',type=int,choices=range(1,11),default=3);p.add_argument('--without-plots',action='store_true');a=p.parse_args()
    r=study(a.bundle,a.out,a.repetitions,not a.without_plots);print(json.dumps(dict(workloads=3,negative_controls=r['negative_controls']),indent=2))
    raise SystemExit(0 if all(c['correct']for c in r['negative_controls'])else 2)


if __name__=='__main__':main()
