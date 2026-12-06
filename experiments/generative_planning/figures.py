"""Publication figures derived exclusively from preserved measurements and summaries."""
from pathlib import Path
import argparse
import json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from mission_control.domain import plans


def render(source,out):
    source,out=Path(source),Path(out);out.mkdir(parents=True,exist_ok=False)
    rows=json.loads((source/'measurements.json').read_bytes());summary=json.loads((source/'summary.json').read_bytes())
    variants=[v for v in 'ABCD'if summary[v]['status']=='OBSERVED']
    fig,axes=plt.subplots(1,2,figsize=(10,4),layout='constrained')
    axes[0].bar(variants,[summary[v]['recall']for v in variants],color='#327e83');axes[0].set_ylim(0,1.08)
    axes[0].set_ylabel('Feasible-case planning recall');axes[0].set_title('Six fixed scenarios; repeated trials descriptive')
    values=[[r['metrics']['total_s']for r in rows if r['variant']==v and not r.get('not_run')]for v in variants]
    axes[1].boxplot(values,tick_labels=variants);axes[1].set_ylabel('Planning wall time (s)');axes[1].set_title('Full workflows; warm shared host')
    fig.savefig(out/'planning-comparison.svg');fig.savefig(out/'planning-comparison.png',dpi=180);plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(10,4),layout='constrained')
    axes[0].bar(variants,[summary[v]['actual_model_responses']for v in variants],color='#4c7897');axes[0].set_ylabel('Authentic model responses')
    axes[1].bar(variants,[summary[v]['fp']for v in variants],label='False acceptance');axes[1].bar(variants,[summary[v]['fn']for v in variants],bottom=[summary[v]['fp']for v in variants],label='Missed feasible plan');axes[1].legend();axes[1].set_ylabel('Repeated trial counts (not independent samples)')
    fig.savefig(out/'calls-and-errors.svg');fig.savefig(out/'calls-and-errors.png',dpi=180);plt.close(fig)
    plans.write_json(out/'provenance.json',dict(inputs={n:plans.sha256_file(source/n)for n in ['measurements.json','summary.json']},note='No timing imputation; no new execution metrics; latency excludes no failed trials'))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();render(a.source,a.out)


if __name__=='__main__':main()
