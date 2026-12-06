"""One-command academic demonstration: actual planning conversations, bounded MCP and separate native replay."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from multiagent.supervisor.agent_demo import demo
from multiagent.supervisor.native_evidence import import_recorded
from multiagent.supervisor.pipeline_demo import ROOT, save


def run(out,*,with_mcp=True):
    out=Path(out)
    if out.exists():raise FileExistsError('academic demo output must be new')
    out.mkdir(parents=True);results={};errors=[]
    for case in ('nominal','reorder','invalid'):
        try:
            r=demo(out/case,case=case,with_mcp=with_mcp)
            results[case]=dict(status=r['status'],mission_id=r['mission_id'],run_id=r['run_id'],
                               metrics=r['agent_metrics'],execution_authorized=False)
        except Exception as error:errors.append(dict(stage=case,error_type=type(error).__name__))
    try:
        native=import_recorded(ROOT/'multiagent/fixtures/native_sitl_excerpt',out/'native-history')
        shutil.copytree(out/'native-history/replay',out/'native-replay')
        results['native-replay']=dict(status=native['replay_status'],source_execution_id=native['execution_id'],
            original_global=native['original_global'],new_execution=False,planning=native['planning'],simulator=native['simulator'])
    except Exception as error:errors.append(dict(stage='native-replay',error_type=type(error).__name__))
    expected={'nominal':'PLANNED_PENDING_AUTHORIZATION','reorder':'PLANNED_PENDING_AUTHORIZATION','invalid':'INFEASIBLE','native-replay':'REPLAY_FINISHED'}
    passed=not errors and all(results.get(k,{}).get('status')==s for k,s in expected.items())
    report=dict(schema='tfg.academic-agent-demo/1',status='EXPECTED_RESULTS_OBSERVED'if passed else'DEMO_INCOMPLETE',
        results=results,expected=expected,errors=errors,source_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT).decode().strip(),
        source_file_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),commands_sent=0,opik_remote_sent=False,
        autonomy='Three planning roles with deterministic policies; two separate DroneAgent instances, one RoverAgent and one Supervisor',
        limits=['Planning and native replay retain distinct mission/run identities',
                'The historical native flight used deterministic interpretation and is not Gazebo',
                'No new flight, physical authorization or LLM inference is requested'])
    save(out/'academic-demo.json',report);return report


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--out',type=Path,required=True);p.add_argument('--without-mcp',action='store_true');a=p.parse_args()
    r=run(a.out,with_mcp=not a.without_mcp);print(json.dumps(r,indent=2))
    raise SystemExit(0 if r['status']=='EXPECTED_RESULTS_OBSERVED'else 2)

if __name__=='__main__':main()
