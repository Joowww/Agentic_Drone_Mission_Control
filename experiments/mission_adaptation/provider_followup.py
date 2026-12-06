"""One separated, bounded infrastructure follow-up; original timeout results stay intact."""
import argparse
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import subprocess
import time

from mission_control.domain import plans
from multiagent.supervisor.mission_adaptation import MissionAdaptation
from mission_control.planning.inference.planning_inference import InferenceConfig
from experiments.mission_adaptation.demo import (
    ExperimentInference,
    prove_old_approval_rejected,
    ROOT,
)
from multiagent.supervisor.executor_preparation_demo import fixture_records
from datetime import timezone


def run(source,out):
    source,out=Path(source),Path(out);out.mkdir(parents=True,exist_ok=False)
    event_file=source/'events/drone_unavailable_before_next_task.json'
    event=json.loads(event_file.read_bytes());mission=source/'source-missions'/event['mission_id']
    previous_attempts=json.loads((source/'live-budget.json').read_bytes())['attempts']
    config=InferenceConfig(provider='ollama',model='qwen3-4b-instruct-64k:latest',timeout_s=30,budget_s=50,max_calls=6,retries=0)
    plans.write_json(out/'contract.json',dict(expected='NEW_VERSION_PENDING_REVIEW',purpose='Separate cold-provider follow-up after three 8s timeouts',
        input_sha256=plans.sha256_file(event_file),configuration=asdict(config),previous_reserved_attempts=previous_attempts,
        combined_attempt_cap=24,not_pooled_with_main_comparison=True,synthetic_observation_clock=event['observations'][0]['observed_at'],
        code_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        files_sha256={str(p.relative_to(ROOT)):plans.sha256_file(p)for p in [Path(__file__),ROOT/'multiagent/supervisor/mission_adaptation.py',ROOT/'src/mission_control/planning/inference/planning_inference.py']}))
    plans.write_json(out/'live-budget.json',dict(attempts=previous_attempts,cap=24))
    cycle=MissionAdaptation.create(out/'session',mission,source/'source-scenario.json',execution_id=event['execution_id'],strategy='LLM_REPAIR')
    def factory():return ExperimentInference(config,out/'live-budget.json')
    start=time.perf_counter()
    result=cycle.process(event_file,now=datetime.fromisoformat(event['observations'][0]['observed_at']),inference_factory=factory)
    proof=None
    if result['action']=='NEW_VERSION_PENDING_REVIEW':
        manifest=json.loads((mission/'manifest.json').read_bytes())
        records=fixture_records(manifest,event['execution_id'],datetime.now(timezone.utc))
        proof=prove_old_approval_rejected(out/'session',manifest,records)
        plans.write_json(out/'fixture-approvals.json',records)
    report=dict(result=result,driver_total_s=time.perf_counter()-start,correct=result['action']=='NEW_VERSION_PENDING_REVIEW',
        revocation=proof,combined_reserved_attempts=json.loads((out/'live-budget.json').read_bytes())['attempts'])
    plans.write_json(out/'result.json',report);cycle.close();return report


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    print(json.dumps(run(a.source,a.out),indent=2))


if __name__=='__main__':main()
