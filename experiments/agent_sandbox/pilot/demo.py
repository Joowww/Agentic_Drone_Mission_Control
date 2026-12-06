"""Reproduce local experiments and exports without Docker, vehicles or remote trace submission."""
import argparse
import json
from pathlib import Path
from experiments.agent_sandbox.pilot.benchmark import run
from experiments.agent_sandbox.pilot.observability import export_graph, recorded_mission_summary
from experiments.agent_sandbox.pilot.telemetry_csv import export_jsonl, export_versioned_ros
from experiments.agent_sandbox.pilot.contract import request_for
from experiments.agent_sandbox.pilot.decision_trace import invoke
from experiments.agent_sandbox.pilot.local import LocalExecutor

BASE=Path(__file__).resolve().parents[1]
REPO=BASE.parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rover-trace',type=Path)
    parser.add_argument('--repetitions',type=int,choices=range(1,21),default=5)
    args=parser.parse_args();out=BASE/'results';out.mkdir(exist_ok=True)
    def save(name,value): (out/name).write_text(json.dumps(value,sort_keys=True,indent=2)+'\n')
    raw=(BASE/'fixtures/recorded_rover.plan').read_bytes()
    save('benchmark.json',run(raw,BASE,args.repetitions))
    src=REPO/'evaluation/rover_ai_plan_hermes_eetac_20261125'
    save('opik-recorded-payload.json',export_graph(src/'mission/langgraph-trace.jsonl'))
    summary=recorded_mission_summary(src/'execution/report.json',REPO/'evaluation/rover_plan_route_start_20261126T065054Z/route-record.json')
    save('recorded-mission-summary.json',summary)
    trace=out/'local-decisions.jsonl'
    if trace.exists(): trace.unlink()
    response=invoke(LocalExecutor(BASE/'runs'),request_for(raw,mission_id=summary['mission_id']),trace)
    save('validation.json',response);save('opik-local-decision-payload.json',export_graph(trace))
    observer=REPO/'simulation/ros2_gazebo/results/sequential_preflight_diagnostic_2026_10_18/c6eeb645-17d2-4081-9afb-cecfd23af393/read_only_observations/telemetry_final.json'
    export_versioned_ros(observer,out/'plotjuggler-versioned')
    if args.rover_trace:
        export_jsonl(args.rover_trace,out/'plotjuggler-recorded',mission_id=summary['mission_id'],vehicle_id='rover_01',
                     expected_sha='f15f63311360c92163f1daaedfa52f3d309c277bb3a091de97723e39fe4abe7d')
    print(json.dumps({'local':response['status'],'opensandbox_runtime':'NOT_EXECUTED',
                      'opik_remote_sent':False,'rover_external_trace_exported':bool(args.rover_trace)}))


if __name__=='__main__': main()
