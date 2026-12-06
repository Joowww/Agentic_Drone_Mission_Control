"""Read-only, cohort-separated analysis of new adaptation trials and provider controls."""
from collections import Counter
import argparse
import csv
import json
from pathlib import Path
import statistics

from mission_control.domain import plans
from experiments.mission_adaptation.demo import STRATEGIES


def read(path):return json.loads(path.read_bytes())


def table(path,rows):
    keys=list(dict.fromkeys(k for row in rows for k in row))
    with path.open('w',newline='')as f:
        w=csv.DictWriter(f,fieldnames=keys,lineterminator='\n');w.writeheader()
        for row in rows:w.writerow({k:json.dumps(v,sort_keys=True)if isinstance(v,(dict,list))else v for k,v in row.items()})


def analyze(root,out):
    root,out=Path(root),Path(out);out.mkdir(parents=True,exist_ok=False)
    summaries={};measurements=[];calls=[]
    for cohort in ('controls','real-inference','warm-provider','final-offline-controls'):
        data=read(root/cohort/'measurements.json');summary={}
        for strategy in STRATEGIES:
            group=[r for r in data if r['strategy']==strategy]
            byaction=Counter(r['result']['action']for r in group)
            summary[strategy]=dict(fixed_fixtures=len(group),correct=sum(r['correct']for r in group),
                actions=dict(byaction),new_versions=sum(r['result']['version']>1 for r in group),
                model_calls=sum(r['result']['metrics']['model_calls']for r in group),
                provider_errors=sum(r['result']['metrics']['provider_errors']for r in group),
                synthetic_calls=sum(r['result']['metrics']['synthetic_calls']for r in group),
                replan_attempts=sum(r['result']['metrics']['replan_attempts']for r in group),
                decisions=sum(r['result']['metrics']['decisions']for r in group),
                correct_by_expected={expected:dict(n=sum(r['expected']==expected for r in group),
                    correct=sum(r['correct']for r in group if r['expected']==expected))for expected in sorted({r['expected']for r in group})},
                note='Fixed heterogeneous fixtures: per-expected-action counts are descriptive, not a population success estimate')
        summaries[cohort]=summary
        for r in data:
            measurements.append(dict(cohort=cohort,case=r['case'],strategy=r['strategy'],expected=r['expected'],correct=r['correct'],
                action=r['result']['action'],reason=r['result']['reason'],driver_s=r['observed_driver_s'],
                recovery_s=(r.get('recovery')or{}).get('recovery_s'),**r['result']['metrics']))
    for cohort in ('controls','real-inference','provider-followup','warm-provider','final-offline-controls'):
        for path in sorted((root/cohort).rglob('calls.jsonl')):
            for line in path.read_text().splitlines():
                r=json.loads(line)
                assert plans.digest(r['prompt'])==r['prompt_sha256'],str(path)
                if r.get('raw_text')is not None:assert plans.sha256_bytes(r['raw_text'].encode())==r['response_sha256']
                calls.append(dict(cohort=cohort,record=str(path.relative_to(root)),call_id=r['call_id'],role=r['role'],status=r['status'],
                    data_kind=r.get('data_kind','INFERENCE_UNAVAILABLE'),duration_s=r['duration_s'],client_cpu_s=r['client_cpu_s'],
                    usage=r.get('usage'),prompt_sha256=r['prompt_sha256'],response_sha256=r.get('response_sha256'),
                    transport=r['transport'],error_class=r.get('error_class'),prompt_hash_matches=True))
    assert len({c['call_id']for c in calls})==len(calls),'duplicate calls should not be pooled'
    for c in summaries:
        summaries[c]['calls_by_provenance']=dict(Counter(x['data_kind']for x in calls if x['cohort']==c))
    plans.write_json(out/'summary.json',summaries);plans.write_json(out/'measurements.json',measurements)
    plans.write_json(out/'call-audit.json',calls);table(out/'measurements.csv',measurements);table(out/'call-audit.csv',calls)
    plans.write_json(out/'provider-followup.json',read(root/'provider-followup/result.json'))
    # Plot only the final, separately configured cohort; do not hide the initial failures.
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    selected=[r for r in measurements if r['cohort']=='warm-provider'];cases=sorted({r['case']for r in selected})
    by={(r['case'],r['strategy']):r for r in selected}
    fig,ax=plt.subplots(figsize=(12,6))
    ax.imshow([[int(by[c,s]['correct'])for s in STRATEGIES]for c in cases],vmin=0,vmax=1,cmap='RdYlGn',aspect='auto')
    for i,c in enumerate(cases):
        for j,s in enumerate(STRATEGIES):ax.text(j,i,by[c,s]['action'].replace('_','\n'),ha='center',va='center',fontsize=7)
    ax.set(xticks=range(3),xticklabels=STRATEGIES,yticks=range(len(cases)),yticklabels=cases,
        title='Bloque con límite de 30 s: coincidencia con el contrato esperado\nDatos de ejecución sintéticos; respuestas LLM reales y fallos controlados separados')
    fig.tight_layout();fig.savefig(out/'decisions.png',dpi=160);fig.savefig(out/'decisions.pdf',metadata={'CreationDate':None});plt.close(fig)
    fig,ax=plt.subplots(figsize=(11,5))
    for strategy in STRATEGIES:
        group=[r for r in selected if r['strategy']==strategy]
        ax.scatter([r['case']for r in group],[r['driver_s']for r in group],label=strategy)
    ax.set(yscale='log',ylabel='Latencia observada del ciclo (s, log)',title='Latencia por caso y estrategia; recuperación incluye el proceso nuevo')
    ax.tick_params(axis='x',rotation=45);ax.legend();fig.tight_layout();fig.savefig(out/'latency.png',dpi=160)
    fig.savefig(out/'latency.pdf',metadata={'CreationDate':None});plt.close(fig)
    return summaries


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    analyze(a.root,a.out)


if __name__=='__main__':main()
