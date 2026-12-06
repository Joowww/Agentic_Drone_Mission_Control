"""CLI for the experimental tool. All writes stay beneath this module's results/runs."""
import argparse
import asyncio
import json
from pathlib import Path
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.local import LocalExecutor, read_copy
from experiments.agent_sandbox.pilot.opensandbox_executor import Deployment, OpenSandboxExecutor
from experiments.agent_sandbox.pilot.validator import canonical

BASE=Path(__file__).resolve().parents[1]


def output_path(name):
    p=(BASE/'results'/name).resolve()
    if not p.is_relative_to(BASE/'results'): raise ValueError('output must stay in experimental results')
    p.parent.mkdir(parents=True,exist_ok=True)
    return p


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='cmd',required=True)
    p=sub.add_parser('validate');p.add_argument('--input-root',type=Path,default=BASE/'fixtures');p.add_argument('--plan',default='recorded_rover.plan');p.add_argument('--mission-id',default='static-demo');p.add_argument('--output',default='validation.json')
    p=sub.add_parser('benchmark');p.add_argument('--repetitions',type=int,choices=range(1,21),default=5)
    p=sub.add_parser('mcp')
    p=sub.add_parser('smoke-opensandbox');p.add_argument('--deployment',type=Path,required=True)
    p=sub.add_parser('reap')
    args=parser.parse_args()
    if args.cmd=='validate':
        from experiments.agent_sandbox.pilot.decision_trace import invoke
        response=invoke(LocalExecutor(BASE/'runs'),request_for(read_copy(args.input_root,args.plan),mission_id=args.mission_id),output_path('local-decisions.jsonl'))
        output_path(args.output).write_bytes(canonical(response));print(json.dumps(response,indent=2))
    elif args.cmd=='benchmark':
        from experiments.agent_sandbox.pilot.benchmark import run
        result=run((BASE/'fixtures/recorded_rover.plan').read_bytes(),BASE,args.repetitions)
        output_path('benchmark.json').write_bytes(canonical(result));print(json.dumps(result['summary'],indent=2))
    elif args.cmd=='mcp':
        from experiments.agent_sandbox.pilot.mcp_demo import serve
        serve(BASE/'runs')
    elif args.cmd=='reap':
        from experiments.agent_sandbox.pilot.janitor import reap
        print(json.dumps(reap(BASE/'runs')))
    else:
        # An operator must explicitly provision and audit a dedicated runtime first.
        d=Deployment(**json.loads(args.deployment.read_text()))
        r=asyncio.run(OpenSandboxExecutor(d).run(request_for((BASE/'fixtures/recorded_rover.plan').read_bytes())))
        output_path('opensandbox-smoke.json').write_bytes(canonical(r));print(json.dumps(r,indent=2))


if __name__=='__main__': main()
