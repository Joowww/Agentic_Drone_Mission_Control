"""Render reviewed figures from preserved measurements; never rerun or relabel an experiment."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess


def render(source,out):
    source,out=Path(source),Path(out)
    if out.exists():raise FileExistsError('new figure directory required')
    result=json.loads((source/'results.json').read_bytes());rows=json.loads((source/'measurements.json').read_bytes())
    if hashlib.sha256((source/'cases.json').read_bytes()).hexdigest()!=result['reference_sha256']:raise ValueError('reference integrity')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    planning=[s for s in result['summaries']if s['family']=='planning']
    out.mkdir(parents=True)
    fig,axes=plt.subplots(1,2,figsize=(11,4.8))
    values=np.array([s['accuracy']for s in planning]);lower=np.array([s['accuracy_wilson95'][0]for s in planning]);upper=np.array([s['accuracy_wilson95'][1]for s in planning])
    axes[0].bar([s['variant']for s in planning],values,yerr=np.vstack([values-lower,upper-values]),capsize=5,color='#397fa6')
    axes[0].set_ylim(0,1.08);axes[0].set_ylabel('Exactitud');axes[0].set_title('14 casos únicos; Wilson 95% descriptivo',fontsize=10)
    axes[1].boxplot([[r['total_s']for r in rows if r['variant']==v and r['family']=='planning']for v in 'ABCDE'],tick_labels=list('ABCDE'))
    axes[1].set_ylabel('Tiempo total por ensayo (s)');axes[1].set_title('Mismos casos; E incluye MCP y workers',fontsize=10)
    fig.suptitle('Ablaciones offline: planificación determinista, sin nuevos vuelos',fontsize=12)
    fig.text(.04,.07,'A: procedural · B: LangGraph previo · C: especialistas sin reparación · D: + replanificación · E: + MCP/local',fontsize=8)
    fig.text(.04,.025,'Muestra sintética intencional, etiquetas sin revisión externa. Las repeticiones no aumentan n independiente.',fontsize=8)
    fig.tight_layout(rect=(0,.12,1,.92));fig.savefig(out/'comparison.png',dpi=180);fig.savefig(out/'comparison.svg',metadata={'Date':None});plt.close(fig)
    with(source/'paired-overhead.csv').open()as f:pairs=list(csv.DictReader(f))
    fig,ax=plt.subplots(figsize=(9,4.5));ax.axhline(0,color='gray');ax.scatter(range(len(pairs)),[float(p['D_minus_B_total_s'])*1000 for p in pairs])
    ax.set_xlabel('Par caso/repetición; orden fijado por el experimento');ax.set_ylabel('D − B, tiempo total (ms)')
    ax.set_title('Diferencia del flujo completo: política, registro y E/S; no coste aislado',fontsize=10)
    fig.tight_layout();fig.savefig(out/'paired-overhead.png',dpi=180);fig.savefig(out/'paired-overhead.svg',metadata={'Date':None});plt.close(fig)
    meta=dict(schema='tfg.reviewed-figures/1',source_files_sha256={n:hashlib.sha256((source/n).read_bytes()).hexdigest()for n in ('results.json','measurements.json','cases.json','paired-overhead.csv')},
        source_experiment_head=result['source']['git_head'],renderer_head=subprocess.check_output(['git','rev-parse','HEAD']).decode().strip(),
        renderer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),labels_or_measurements_modified=False,
        note='New presentation only; original experiment figures and measurements remain unchanged')
    (out/'provenance.json').write_text(json.dumps(meta,indent=2)+'\n');return meta


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    print(json.dumps(render(a.source,a.out)))

if __name__=='__main__':main()
