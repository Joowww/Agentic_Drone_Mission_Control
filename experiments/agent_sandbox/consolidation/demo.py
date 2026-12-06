"""One offline command: independent reference -> coordination -> evidence lineage -> scientific outputs.

No daemon, flight transport, model or remote telemetry source is contacted. Runtime preparation remains blocked.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import importlib.metadata

from experiments.agent_sandbox.consolidation import reference_eval, lineage, runtime_prepare


def sha(raw):return hashlib.sha256(raw).hexdigest()


def verify(root):
    errors=[]
    reference=json.loads((root/'reference/results.json').read_bytes())
    for row in reference['rows']:
        d=root/'reference/trials'/row['case']/str(row['repeat'])
        for name in ('request','response'):
            p=d/(name+'.json')
            if sha(p.read_bytes())!=row[name+'_sha256']:errors.append(str(p))
        response=json.loads((d/'response.json').read_bytes());body={k:v for k,v in response.items()if k!='output_hash'}
        canonical=json.dumps(body,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        if sha(canonical)!=response['output_hash']:errors.append('response canonical integrity')
        if response.get('authorized_for_execution')is not False:errors.append('analysis authorization')
    index=json.loads((root/'lineage/index.json').read_bytes());errors.extend(lineage.verify(index))
    if (root/'SHA256SUMS').exists():
        for line in (root/'SHA256SUMS').read_text().splitlines():
            expected,name=line.split('  ',1);p=(root/name).resolve()
            if not p.is_relative_to(root.resolve())or sha(p.read_bytes())!=expected:errors.append(name)
    return errors


def run(out,repetitions=5,figures=False):
    if out.exists():raise FileExistsError('use a new output directory')
    out.mkdir(parents=True)
    code_files=list(Path(__file__).parent.glob('*.py'))+[lineage.REPO/p for p in ('experiments/agent_sandbox/pilot/local.py','experiments/agent_sandbox/pilot/validator.py','experiments/agent_sandbox/pilot/worker.py','experiments/agent_sandbox/pilot/opensandbox_executor.py','src/mission_control/execution/coordinator.py')]
    modules={str(p.relative_to(lineage.REPO)):sha(p.read_bytes())for p in code_files}
    head=subprocess.run(['git','rev-parse','HEAD'],cwd=lineage.REPO,check=True,capture_output=True,text=True).stdout.strip()
    code_dirty=subprocess.run(['git','diff','--quiet','HEAD','--',*modules],cwd=lineage.REPO).returncode!=0
    versions={}
    for name in ('mcp','opensandbox','pytest'):
        try:versions[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:versions[name]=None
    if figures:versions['matplotlib']=importlib.metadata.version('matplotlib')
    (out/'execution-source.json').write_text(json.dumps(dict(python=platform.python_version(),files=modules,git_head=head,code_dirty=code_dirty,versions=versions,
        scope='Source snapshot captured at demo invocation; historical evidence referenced without modification.'),indent=2)+'\n')
    r=reference_eval.evaluate(out/'reference',repetitions)
    c=reference_eval.coordination(out/'reference/coordination')
    lineage.build(out/'lineage',out/'reference/coordination')
    runtime_prepare.prepare(out/'runtime')
    if figures:
        from experiments.agent_sandbox.consolidation.science import build
        build(out/'science',out/'reference',out/'lineage')
    errors=verify(out)
    result=dict(schema='tfg.experimental-consolidation/1',unique_reference_cases=r['summary']['unique_cases'],
        trials=len(r['rows']),summary=r['summary'],known_findings=r['findings'],
        coordination_correct=sum(x['correct']for x in c),coordination_cases=len(c),
        historical_execution_dossiers=4,integrity_errors=errors,runtime_executed=False,physical_commands_sent=0,
        scientific_figures=6 if figures else 0)
    (out/'demo.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    files=sorted(p for p in out.rglob('*')if p.is_file()and p.name!='SHA256SUMS')
    (out/'SHA256SUMS').write_text(''.join(sha(p.read_bytes())+'  '+str(p.relative_to(out))+'\n'for p in files))
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--repetitions',type=int,default=5,choices=range(1,21));p.add_argument('--with-figures',action='store_true')
    p.add_argument('--verify-only',action='store_true');a=p.parse_args()
    if a.verify_only:
        errors=verify(a.out);print(json.dumps(dict(integrity_errors=errors)));raise SystemExit(bool(errors))
    r=run(a.out,a.repetitions,a.with_figures)
    print(json.dumps({k:r[k]for k in ('unique_reference_cases','trials','known_findings','coordination_correct','integrity_errors','runtime_executed')},indent=2))


if __name__=='__main__':main()
