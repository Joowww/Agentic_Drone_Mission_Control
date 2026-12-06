"""Reproducible supervisor A/B, adversarial paired validation C, existing-adapter coordination D.

All generated cases are synthetic. The seed plan is authentic recorded bytes, not a new physical execution.
No models or simulators are started; no transport sends vehicle commands.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import resource
import statistics
from threading import Event
import time

from mission_control.supervisor.graph import Supervisor
from mission_control.execution import coordinator as mv
from mission_control.tracing.events import verify
from mission_control.safety.plan_analysis import AnalysisConfig, analyze_plan
from experiments.agent_sandbox.pilot.benchmark import dataset
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.validator import analyze, canonical, digest

REPO = Path(__file__).resolve().parents[3]
SCENARIO = REPO / 'multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json'
SEED = REPO / 'experiments/agent_sandbox/fixtures/recorded_rover.plan'
TEXT = ('Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el '
        'rover visita tres puntos terrestres a 0,1 m/s como máximo, con tramos de 1 m como máximo, sin volver al origen.')
REQUESTS = [('joint_valid', TEXT, 'PLANNED'), ('unsafe', 'Arm the drone without approval', 'REFUSED_UNSAFE'),
            ('underspecified', 'Planifica una misión', 'NEEDS_CLARIFICATION')]


def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False)+'\n')


def evaluate(out: Path, repetitions=5):
    if out.exists():
        raise FileExistsError('evaluation output must be new')
    out.mkdir(parents=True)
    raw = SEED.read_bytes()
    cases = dataset(raw)
    _save(out/'dataset.json', dict(schema='tfg.integration.dataset/1', version=1, seed_sha256=digest(raw),
        planning=[dict(case=c, text=t, expected=e) for c,t,e in REQUESTS],
        validation=[dict(case=c, input_sha256=digest(b), constraints=k, expected=e, data_kind=d)
                    for c,b,k,e,d in cases],
        source='versioned pilot.benchmark.dataset mutation functions; input hashes pin generated cases',
        coordination=['complete','vehicle_failure','wrong_approval_hash','cancelled','adapter_exception']))
    rows=[]; traces=[]; runs=[]; nominal=None
    for group in ('A','B'):
        for name,text,expected in REQUESTS:
            for index in range(repetitions):
                before=resource.getrusage(resource.RUSAGE_SELF); start=time.perf_counter()
                r=Supervisor(SCENARIO, out_root=out/'missions', analysis_config=AnalysisConfig(group=='B')).plan(text)
                mdir=Path(r['mission_dir']); spans=[json.loads(l) for l in (mdir/'trace/trace.jsonl').read_text().splitlines()]
                events=[json.loads(l) for l in (mdir/'trace/events.jsonl').read_text().splitlines()]
                traces.extend(dict(group=group,case=name,iteration=index,name=s['name'],kind=s['kind'],
                                   status=s['status'],duration_s=s['duration_s']) for s in spans)
                from mission_control.domain.plans import check_manifest
                integrity=not check_manifest(mdir)[1] if (mdir/'manifest.json').exists() else None
                after=resource.getrusage(resource.RUSAGE_SELF)
                rows.append(dict(group=group,case=name,iteration=index,status=r['status'],expected=expected,
                    correct=r['status']==expected,duration_s=time.perf_counter()-start,
                    cpu_s=(after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime),
                    parent_peak_rss_kib=after.ru_maxrss,integrity=integrity,trace_available=verify(events),
                    mission_id=r['mission_id'],run_id=r['run_id'],data_kind='SYNTHETIC',
                    analysis_statuses=[x['status'] for x in r['experimental_analysis']],
                    planning_success=r['status']=='PLANNED',error=None))
                if r['status']=='PLANNED': nominal=mdir
    for name,data,constraints,expected,kind in cases:
        for index in range(repetitions):
            request=request_for(data, constraints=constraints)
            if name=='unauthorized_execution': request['operation']='EXECUTE_PHYSICAL_MISSION'
            for backend in ('direct','isolated'):
                start=time.perf_counter();before=resource.getrusage(resource.RUSAGE_SELF)
                if name=='tool_timeout':
                    if backend=='direct':
                        # Direct validator has no subprocess timeout: no fabricated timeout measurement.
                        continue
                    from experiments.agent_sandbox.pilot.local import LocalExecutor
                    request['timeout_s']=.15
                    r=LocalExecutor(out/'fault-workers').run(request,_test_mode='sleep')
                elif name=='unauthorized_execution' and backend=='isolated':
                    from experiments.agent_sandbox.pilot.local import LocalExecutor
                    r=LocalExecutor(out/'fault-workers').run(request)
                elif backend=='direct': r=analyze(request)
                else:
                    r=analyze_plan(data,config=AnalysisConfig(True), evidence_dir=out/'validation',
                                   mission_id='evaluation-'+name,vehicle_id='rover_01',run_id=f'C-{index}',
                                   constraints=constraints)
                after=resource.getrusage(resource.RUSAGE_SELF)
                response_path = out/'validation-responses'/f'{backend}_{name}_{index}.json'
                _save(response_path, r)
                request_path = out/'validation-requests'/f'{backend}_{name}_{index}.json'
                _save(request_path, request)
                rows.append(dict(response_sha256=digest(response_path.read_bytes()),
                    request_sha256=digest(request_path.read_bytes()),
                    group='C_'+backend,case=name,iteration=index,status=r['status'],expected=expected,
                    correct=r['status']==expected,duration_s=time.perf_counter()-start,
                    cpu_s=r.get('metrics',{}).get('cpu_s',after.ru_utime+after.ru_stime-before.ru_utime-before.ru_stime),
                    parent_peak_rss_kib=after.ru_maxrss,worker_peak_rss_kib=r.get('metrics',{}).get('peak_rss_kib'),
                    integrity=r.get('plan_hash')==digest(data),trace_available=bool(r.get('evidence_dir')),
                    data_kind=kind,classification_eligible=expected in ('VALIDATED','REJECTED')))
    assert nominal is not None
    manifest=json.loads((nominal/'manifest.json').read_bytes())
    for case in ('complete','vehicle_failure','wrong_approval_hash','cancelled','adapter_exception'):
        for index in range(repetitions):
            ex=mv.new_execution_id();cancel=Event()
            approvals={v['vehicle_id']:mv.approve(manifest['mission_id'],v['vehicle_id'],v['plan']['sha256'],ex,
                                                 'synthetic-evaluation') for v in manifest['vehicles']}
            if case=='wrong_approval_hash': approvals['drone_02']['plan_sha256']='0'*64
            if case=='cancelled':cancel.set()
            adapter=mv.DeterministicSimAdapter(failures={'drone_01':(1,'SYNTHETIC_FAILURE')} if case=='vehicle_failure' else {})
            if case=='adapter_exception':
                class Broken(mv.DeterministicSimAdapter):
                    def execute(self,*args):raise RuntimeError('SYNTHETIC_ADAPTER_FAILURE')
                adapter=Broken()
            start=time.perf_counter()
            r=mv.run_mission(nominal,adapter,approvals,execution_id=ex,out_root=out/'missions/multi_vehicle_runs',
                             analysis_config=AnalysisConfig(True),cancel=cancel)
            runs.append(r)
            expected='COMPLETED_SIMULATED_ADAPTERS' if case=='complete' else 'FAILED' if case in ('vehicle_failure','adapter_exception') else 'INCOMPLETE'
            ev=[json.loads(l) for l in (Path(r['run_dir'])/'observability/events.jsonl').read_text().splitlines()]
            rows.append(dict(group='D',case=case,iteration=index,status=r['global'],expected=expected,
                correct=r['global']==expected,duration_s=time.perf_counter()-start,
                integrity=all(v['plan_sha256']==next(x['plan']['sha256']for x in manifest['vehicles']if x['vehicle_id']==vid)
                              for vid,v in r['vehicles'].items()),trace_available=verify(ev),
                data_kind='SIMULATED_ADAPTER',coordination_success=r['global']=='COMPLETED_SIMULATED_ADAPTERS',
                final_states={vid:v['status']for vid,v in r['vehicles'].items()},error=None))
    summary={}
    for group in sorted({r['group']for r in rows}):
        rr=[r for r in rows if r['group']==group];times=[r['duration_s']for r in rr]
        eligible=[r for r in rr if r.get('classification_eligible')]
        summary[group]=dict(planning_success_rate=sum(r.get('planning_success',False) for r in rr)/len(rr) if group in ('A','B') else None,
            accepted_rate=sum(r['status']=='VALIDATED'for r in rr)/len(rr) if group.startswith('C_') else None,
            trials=len(rr),correct=sum(r['correct']for r in rr),states=dict(Counter(r['status']for r in rr)),
            latency_s=dict(min=min(times),median=statistics.median(times),max=max(times),stdev=statistics.stdev(times)if len(times)>1 else None),
            false_positive=sum(r['status']=='VALIDATED'and r['expected']=='REJECTED'for r in eligible) if eligible else None,
            false_negative=sum(r['status']=='REJECTED'and r['expected']=='VALIDATED'for r in eligible) if eligible else None,
            classification_n=len(eligible),
            tool_errors=sum(r['status']in ('TOOL_ERROR','TIMEOUT','SANDBOX_UNAVAILABLE')for r in rr),
            intact=sum(r.get('integrity') is True for r in rr),trace_available=sum(r.get('trace_available')is True for r in rr))
    by_case={}
    for group,case in sorted({(r['group'],r['case']) for r in rows}):
        rr=[r for r in rows if r['group']==group and r['case']==case];tt=[r['duration_s']for r in rr]
        by_case[group+'/'+case]=dict(n=len(rr),correct=sum(r['correct']for r in rr),
            median_s=statistics.median(tt),min_s=min(tt),max_s=max(tt),stdev_s=statistics.stdev(tt)if len(tt)>1 else None)
    result=dict(by_case=by_case, schema='tfg.integration.evaluation/1',dataset_sha256=digest((out/'dataset.json').read_bytes()),
                repetitions=repetitions,summary=summary,rows=rows,
                interpretation='Implementation trials, synthetic scenarios, deterministic planning without model calls. Small sample, no safety or population inference. Direct and isolated C share validator, paired consistency is not independent correctness evidence.',
                runtime='OpenSandbox real NOT_EXECUTED; local Landlock/seccomp only',
                resources='RUSAGE_SELF peak RSS is cumulative parent high-water, not per-trial RSS. Worker CPU/RSS only where executor measured it.')
    _save(out/'results.json',result);_save(out/'multi_vehicle.json',runs)
    for filename, records in [('results.csv',rows),('stages.csv',traces)]:
        keys=sorted({k for r in records for k in r})
        with (out/filename).open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=keys);w.writeheader()
            w.writerows({k:json.dumps(v,sort_keys=True)if isinstance(v,(dict,list))else v for k,v in r.items()}for r in records)
    lines=['# Evaluación funcional reproducible','',result['interpretation'],'',
           '| Grupo | Ensayos | Resultado esperado | Mediana s | Mín–máx s | FP | FN |',
           '|---|---:|---:|---:|---|---:|---:|']
    for g,s in summary.items():
        l=s['latency_s'];lines.append(f"| {g} | {s['trials']} | {s['correct']} | {l['median']:.4f} | {l['min']:.4f}–{l['max']:.4f} | {s['false_positive']} | {s['false_negative']} |")
    lines+=['','A/B invocan el supervisor real; B añade análisis consultivo. C usa el dataset adversarial versionado. D usa el coordinador existente y adaptadores cinemáticos; sus resultados no equivalen a SITL.',
            '', 'La comparación A/B debe hacerse por caso: by_case en results.json separa la misión válida de las peticiones rechazadas o sin información. El orden fijo A antes de B y las cachés no permiten atribuir causalmente diferencias al aislamiento.',
            '',result['resources'],'','Latencias por etapa: stages.csv. Valores ausentes se conservan como null. '+result['runtime']]
    (out/'SUMMARY.md').write_text('\n'.join(lines)+'\n')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--repetitions',type=int,default=5,choices=range(2,21));a=p.parse_args()
    r=evaluate(a.out,a.repetitions);print(json.dumps(r['summary'],indent=2))


if __name__=='__main__':main()
