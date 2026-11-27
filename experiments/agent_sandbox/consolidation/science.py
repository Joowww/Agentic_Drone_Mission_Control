"""Reproduce publication figures and tables from immutable measured evidence; no new flight or model run."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
from pathlib import Path
import statistics

REPO=Path(__file__).resolve().parents[3]
OLD=REPO/'evaluation/functional_integration_20261127'


def load(path):return json.loads(path.read_bytes())


def table(path,rows):
    with path.open('w',newline='')as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def build(out,reference,lineage):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    matplotlib.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'svg.hashsalt':'tfg-science-v1'})
    if out.exists():raise FileExistsError('new figure directory required')
    out.mkdir(parents=True);sources=[OLD/'benchmark/results.json',reference/'results.json',lineage/'index.json']
    input_hashes={str(p.relative_to(REPO))if p.is_relative_to(REPO)else str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in sources}
    b,ref,lin=map(load,sources);figures=[];tables=[]
    def save(fig,name):
        fig.tight_layout()
        fig.savefig(out/(name+'.svg'),metadata={'Date':None})
        fig.savefig(out/(name+'.pdf'),metadata={'CreationDate':None,'ModDate':None})
        fig.savefig(out/(name+'.png'),dpi=180)
        plt.close(fig);figures.append(name)
    latencies={}
    fingerprints={}
    for group in ('A','B'):
        rr=[r for r in b['rows']if r['group']==group and r['case']=='joint_valid']
        latencies[group]=[r['duration_s']for r in rr]
        for r in rr:
            manifest=load(OLD/'benchmark/missions'/r['mission_id']/'manifest.json')
            fingerprints[r['mission_id']]=sorted((v['vehicle_id'],v['plan']['sha256'])for v in manifest['vehicles'])
    if not all(fp==next(iter(fingerprints.values()))for fp in fingerprints.values()):
        raise ValueError('A/B plans differ; overhead comparison refused')
    latency_rows=[dict(group=g,n=len(v),median_s=statistics.median(v),min_s=min(v),max_s=max(v),
                      stdev_s=statistics.stdev(v),scope='joint_valid identical per-vehicle plan hashes')for g,v in latencies.items()]
    table(out/'planning.csv',latency_rows);tables.append('planning.csv')
    delta=statistics.median(latencies['B'])-statistics.median(latencies['A'])
    fig,ax=plt.subplots(figsize=(6.5,4));ax.boxplot(list(latencies.values()),tick_labels=['A: local planning','B: + isolated analysis'],showmeans=True)
    ax.set_ylabel('Measured duration (s)');ax.set_title('Same three plans, five trials per condition')
    fig.text(.5,.01,f'Median workload difference {delta:.3f} s; fixed A→B order, not causal overhead.',ha='center',fontsize=8)
    save(fig,'planning_latency')
    stages={'Worker startup':[],'Validation in worker':[]}
    for row in ref['rows']:
        if row['status']not in('VALIDATED','REJECTED'):continue
        response=load(reference/'trials'/row['case']/str(row['repeat'])/'response.json')
        for label,key in [('Worker startup','initialization_s'),('Validation in worker','validation_s')]:
            value=response.get('metrics',{}).get(key)
            if value is not None and value>0:stages[label].append(value)
    stage_rows=[dict(stage=k,n=len(v),median_s=statistics.median(v),min_s=min(v),max_s=max(v))for k,v in stages.items()]
    table(out/'validation_stages.csv',stage_rows);tables.append('validation_stages.csv')
    fig,ax=plt.subplots(figsize=(6.5,4));ax.boxplot(list(stages.values()),tick_labels=list(stages));ax.set_yscale('log')
    ax.set_ylabel('Measured duration (s, log scale)');ax.set_title('Reference trials: startup and semantic analysis')
    save(fig,'validation_stages')
    first={r['case']:r for r in ref['rows']};counts={}
    for row in first.values():counts[row['status']]=counts.get(row['status'],0)+1
    table(out/'reference_states.csv',[dict(status=k,unique_cases=v)for k,v in sorted(counts.items())]);tables.append('reference_states.csv')
    cause_counts={}
    for row in first.values():cause_counts[row['cause']]=cause_counts.get(row['cause'],0)+1
    table(out/'reference_causes.csv',[dict(cause=k,unique_cases=v)for k,v in sorted(cause_counts.items())]);tables.append('reference_causes.csv')
    fig,(ax,bx)=plt.subplots(1,2,figsize=(9,4));ax.bar(counts.keys(),counts.values(),color='#346888');ax.tick_params(axis='x',rotation=35)
    ax.set_ylabel('Unique specimens (not repeated trials)');ax.set_title('Observed statuses, n=24')
    s=ref['summary'];bx.bar(['TP','TN','FP','FN'],[s[k]for k in ('tp','tn','fp','fn')],color=['#397a54','#397a54','#b54f40','#c18a34'])
    bx.set_title('Mission reference policy, n=20');bx.set_ylabel('Unique classifiable specimens');save(fig,'reference_outcomes')
    statuses=['OBSERVED','PARTIAL','POSTHOC','SUMMARY_ONLY','NOT_RECORDED'];colors=['#397a54','#e7bd62','#6f6f9f','#7fa4b0','#c8c8c8']
    labels=['Rover f47a','Copter P1–P4','Copter harness F','Simulated adapters'];coverage=[]
    fig,ax=plt.subplots(figsize=(8,4));left=[0]*4
    for status,color in zip(statuses,colors):
        values=[r['coverage'][status]for r in lin['runs']];ax.barh(labels,values,left=left,label=status,color=color)
        left=[a+b for a,b in zip(left,values)]
    ax.set_xlabel('Documented stages out of nine; categories are not equivalent');ax.set_xlim(0,9)
    ax.legend(loc='upper center',bbox_to_anchor=(.5,-.2),ncol=3,fontsize=8);save(fig,'trace_coverage')
    for label,run in zip(labels,lin['runs']):
        for status in statuses:coverage.append(dict(execution=label,status=status,stages=run['coverage'][status]))
    table(out/'trace_coverage.csv',coverage);tables.append('trace_coverage.csv')
    rover=load(OLD/'telemetry/rover/metrics.json');copter=load(OLD/'telemetry/copter/metrics.json')
    auto_path=REPO/'evaluation/safeflight_sitl_20261126T194805Z_full/results.json';auto=load(auto_path)
    controller_path=REPO/'evaluation/rover_ai_plan_hermes_eetac_20261125/execution/report.json';controller=load(controller_path)['vehicles'][0]['execution']['metrics']
    input_hashes[str(auto_path.relative_to(REPO))]=hashlib.sha256(auto_path.read_bytes()).hexdigest()
    input_hashes[str(controller_path.relative_to(REPO))]=hashlib.sha256(controller_path.read_bytes()).hexdigest()
    errors=[('Rover controller arrival',controller['arrival_errors_m'],'arrival tolerance endpoint'),
            ('Rover GPS nearest sample',rover['waypoint_min_observed_horizontal_error_m'],'nearest recorded sample'),
            ('Copter P1–P4 GPS nearest sample',copter['waypoint_min_observed_horizontal_error_m'],'nearest recorded sample'),
            ('Copter harness F closest',auto['flight_metrics']['waypoint_closest_m'],'harness reported closest approach')]
    fig,axes=plt.subplots(2,2,figsize=(9,6));error_rows=[]
    for ax,(name,values,definition)in zip(axes.flat,errors):
        ax.bar(range(1,len(values)+1),values,color='#346888');ax.set_title(name);ax.set_ylabel('Error (m)');ax.set_xlabel('Waypoint')
        ax.set_xticks(range(1,len(values)+1))
        for i,value in enumerate(values,1):error_rows.append(dict(execution=name,waypoint=i,error_m=value,definition=definition))
    fig.suptitle('Separate definitions and runs; no cross-panel performance ranking',fontsize=11)
    save(fig,'waypoint_errors');table(out/'waypoint_errors.csv',error_rows);tables.append('waypoint_errors.csv')
    mission_rows=[dict(execution='Rover f47a controller',data_kind='RECORDED_GAZEBO_ROVER',duration_s=controller['motion_duration_s'],
                      duration_definition='controller motion_duration_s',distance_m=controller['distance_m'],distance_definition='controller measured path',
                      final_state='PLAN_MISSION_COMPLETED',comparable_group='rover-controller'),
      dict(execution='Rover GPS export',data_kind='RECORDED_GAZEBO_ROVER',duration_s=rover['duration_s'],duration_definition='entire observation window',
           distance_m=rover['path_horizontal_m'],distance_definition='sample-derived GPS horizontal path',final_state='observed disarmed',comparable_group='recorded-window'),
      dict(execution='Copter P1–P4 window',data_kind='RECORDED_ARDUCOPTER_SITL',duration_s=copter['duration_s'],duration_definition='selected 1360–1420 s observation window',
           distance_m=copter['path_horizontal_m'],distance_definition='sample-derived GPS horizontal path',final_state='armed; no LAND/DISARM',comparable_group='recorded-window'),
      dict(execution='Copter harness F',data_kind='RECORDED_ARDUCOPTER_SITL_HARNESS',duration_s=auto['flight_metrics']['total_s'],duration_definition='harness F total_s',
           distance_m=auto['flight_metrics']['path_m'],distance_definition='harness reported path',final_state='LAND/DISARM',comparable_group='harness-summary')]
    multi=next(r for r in lin['runs']if r['kind']=='SIMULATED_ADAPTER');run=load(REPO/multi['state_authority']['path'])
    for vid,v in run['vehicles'].items():
        m=v['result'];mission_rows.append(dict(execution=vid+' deterministic',data_kind='SIMULATED_ADAPTER',duration_s=m['duration_s'],
          duration_definition='kinematic model seconds at 1 Hz',distance_m=m['path_m'],distance_definition='generated route horizontal length',
          final_state=run['global'],comparable_group='kinematic-only'))
    table(out/'mission_metrics.csv',mission_rows);tables.append('mission_metrics.csv')
    # No duration/distance ranking across incompatible windows, controllers or kinematic clocks.
    fig,ax=plt.subplots(figsize=(8,3.8))
    events=[s for s in auto['steps']if s['step'].startswith(('F0 ','F1 ','F2 ','F3 ','F4 ','F5 '))]
    ax.scatter([s['t']for s in events],range(len(events)),color='#346888')
    ax.set_yticks(range(len(events)),[s['step'].split(' ',1)[0]+': '+s['step'].split(' ',1)[1][:42]for s in events],fontsize=8)
    ax.set_xlabel('Recorded harness elapsed seconds');ax.set_title('Copter harness F: recorded checkpoints, not inferred continuous events')
    save(fig,'harness_timeline')
    table(out/'harness_timeline.csv',[dict(event=s['step'],recorded_t_s=s['t'],ok=s['ok'])for s in events]);tables.append('harness_timeline.csv')
    report=dict(schema='tfg.scientific.consolidation/1',sources=input_hashes,figures=figures,tables=tables,
        matched_plans=fingerprints,median_workload_delta_s=delta,
        limits=['Fixed A→B order and shared host load; no causal overhead claim','Five repeats do not create five independently labelled specimens',
                'Reference expectations are independently specified, not externally peer-reviewed',
                'Separate GPS nearest-sample, controller arrival and harness closest metrics',
                'SITL telemetry is measured simulation; deterministic adapters have no physics or measured sensors',
                'No cross-run duration ranking: observation windows, flight phases and kinematic times differ'])
    (out/'manifest.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
    lines=['# Tablas y figuras científicas','',f'Diferencia de medianas B−A: {delta:.4f} s para los mismos tres hashes de plan. No es una estimación causal del coste.',
           '', 'Formatos: SVG, PDF y PNG. Datos base: CSV sin redondear. Scripts y versiones de dependencias fijadas permiten regenerar los gráficos.',
           '',*['- '+limit for limit in report['limits']]]
    (out/'METHOD.md').write_text('\n'.join(lines)+'\n');return report


def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--reference',type=Path,required=True);p.add_argument('--lineage',type=Path,required=True);a=p.parse_args()
    r=build(a.out,a.reference,a.lineage);print(json.dumps(dict(figures=len(r['figures']),tables=len(r['tables']))))


if __name__=='__main__':main()
