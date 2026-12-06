"""Matched A/B/C/D planning ablations. Real responses remain separate from synthetic fault controls."""
from __future__ import annotations
from dataclasses import asdict
import csv
import json
import math
from pathlib import Path
import random
import statistics
import subprocess
from collections import defaultdict

from multiagent.supervisor.generative_demo import run_case,parser
from mission_control.planning.inference.planning_inference import InferenceConfig
from mission_control.supervisor.executor_preparation import save
from mission_control.domain import plans

DATA=Path(__file__).with_name('cases.json')
ROOT=Path(__file__).resolve().parents[2]


def wilson(k,n):
    if not n:return None
    z=1.95996398454;p=k/n;d=1+z*z/n
    mid=(p+z*z/(2*n))/d;half=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/d
    return [max(0,mid-half),min(1,mid+half)]


def summarize(rows,cases):
    result={}
    for variant in 'ABCD':
        subset=[r for r in rows if r['variant']==variant and r.get('not_run')is not True]
        if not subset:result[variant]=dict(status='NOT_RUN',reason='No explicitly selected model provider');continue
        tp=sum(r['planned']and r['feasible']for r in subset);tn=sum(not r['planned']and not r['feasible']for r in subset)
        fp=sum(r['planned']and not r['feasible']for r in subset);fn=sum(not r['planned']and r['feasible']for r in subset)
        bycase=defaultdict(list)
        for r in subset:bycase[r['case']].append(r)
        # Intervals use unique scenarios in the FIRST repetition only, never treat repeated calls as independent cases.
        first=[next(r for r in group if r['repetition']==0)for group in bycase.values()]
        unique_correct=sum(r['planned']==r['feasible']for r in first)
        received=sum(r['metrics']['model_calls']for r in subset)
        invalid=sum(r['metrics']['invalid_responses']for r in subset)
        recovery=[r for r in subset if r['recovery']]
        result[variant]=dict(status='OBSERVED',trials=len(subset),unique_cases=len(bycase),tp=tp,tn=tn,fp=fp,fn=fn,
            precision=tp/(tp+fp)if tp+fp else None,recall=tp/(tp+fn)if tp+fn else None,accuracy=(tp+tn)/len(subset),
            planned_rate=sum(r['planned']for r in subset)/len(subset),
            correct_rejections=tn/(tn+fp)if tn+fp else None,
            recovery_rate=sum(r['planned']for r in recovery)/len(recovery)if recovery else None,
            first_repetition_accuracy_wilson95=wilson(unique_correct,len(first)),
            unstable_cases=[case for case,group in bycase.items()if len({r['planned']for r in group})>1],
            median_total_s=statistics.median(r['metrics']['total_s']for r in subset),
            median_non_model_s=statistics.median(r['metrics']['total_s']-r['metrics']['model_duration_s']for r in subset),
            actual_model_responses=received,response_contract_violations=invalid,
            response_contract_violation_rate=invalid/received if received else None,
            provider_errors=sum(r['metrics']['provider_errors']for r in subset),
            retry_attempts=sum(r['metrics']['retries']for r in subset),
            client_cpu_s=sum(r['metrics']['client_cpu_s']for r in subset),
            tokens={name:sum(r['metrics']['usage'][name]for r in subset)if all(r['metrics']['usage'][name]is not None for r in subset)else None
                for name in ('prompt_tokens','completion_tokens')})
    return result


def evaluate(out,config=InferenceConfig(),*,repetitions=3,seed=1729):
    if type(repetitions)is not int or not 1<=repetitions<=5:raise ValueError('repetitions must be 1..5')
    out=Path(out);out.mkdir(parents=True,exist_ok=False);reference=json.loads(DATA.read_bytes());cases=reference['cases']
    schedule=[dict(case=c['id'],variant=v,repetition=i)for i in range(repetitions)for c in cases for v in 'ABCD']
    random.Random(seed).shuffle(schedule)
    save(out/'reference.json',reference);save(out/'schedule.json',schedule)
    source=dict(git_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip(),
        reference_sha256=plans.sha256_file(DATA),configuration=asdict(config),seed=seed,
        code_dirty=bool(subprocess.check_output(['git','status','--porcelain','--','multiagent/supervisor','experiments/generative_planning'],cwd=ROOT).strip()))
    save(out/'source.json',source);rows=[]
    for i,item in enumerate(schedule,1):
        case=next(c for c in cases if c['id']==item['case']);name=f"{item['case']}-{item['variant']}-{item['repetition']}"
        row=dict(item,feasible=case['feasible'],recovery=case['recovery'])
        if config.provider=='none'and item['variant']in 'CD':row.update(not_run=True,reason='No explicit model provider')
        else:
            report=run_case(out/'trials'/name,item['case'],item['variant'],config)
            row.update(planned=report['status']=='PLANNED_PENDING_AUTHORIZATION',status=report['status'],
                data_kind=report['data_kind'],metrics=report['metrics'],trial=name)
        rows.append(row);save(out/'measurements.partial.json',rows)
        print(json.dumps(dict(progress=i,total=len(schedule),case=item['case'],variant=item['variant'],status=row.get('status','NOT_RUN'))),flush=True)
    save(out/'measurements.json',rows);summary=summarize(rows,cases);save(out/'summary.json',summary)
    columns=['case','variant','repetition','feasible','recovery','status','planned','data_kind','total_s','model_calls','invalid_responses','provider_errors','retries','client_cpu_s','model_duration_s','validation_duration_s','messages','generative_revisions','prompt_tokens','completion_tokens']
    with (out/'measurements.csv').open('w',newline='')as f:
        writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader()
        for r in rows:
            metrics=r.get('metrics',{});flat={**r,**metrics,**metrics.get('usage',{})};writer.writerow({c:flat.get(c)for c in columns})
    pairs=[]
    indexed={(r['case'],r['repetition'],r['variant']):r for r in rows if not r.get('not_run')}
    for case in cases:
        for i in range(repetitions):
            for left,right in [('A','B'),('B','C'),('B','D'),('C','D')]:
                a=indexed.get((case['id'],i,left));b=indexed.get((case['id'],i,right))
                if a and b:pairs.append(dict(case=case['id'],repetition=i,left=left,right=right,delta_total_s=b['metrics']['total_s']-a['metrics']['total_s'],
                    same_planning_outcome=a['planned']==b['planned'],interpretation='Workflow difference including calls, validation, logging and different stopping stages; not isolated coordination cost'))
    save(out/'paired-differences.json',pairs)
    return summary


def main():
    p=parser();p.add_argument('--repetitions',type=int,default=3);p.add_argument('--seed',type=int,default=1729);a=p.parse_args()
    c=InferenceConfig(provider=a.provider,model=a.model,endpoint=a.endpoint,timeout_s=a.timeout,retries=a.retries,seed=a.seed)
    print(json.dumps(evaluate(a.out,c,repetitions=a.repetitions,seed=a.seed),indent=2))


if __name__=='__main__':main()
