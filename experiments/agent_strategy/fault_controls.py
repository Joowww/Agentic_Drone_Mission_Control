"""Supplementary preregistered partial-rover fault, separate from quality experiments."""
from pathlib import Path
import argparse
from unittest.mock import patch
from mission_control.supervisor.graph import Supervisor
from mission_control.supervisor.agents import RoverAgent
from mission_control.supervisor.agent_exchange import CoordinationConfig
from mission_control.planning.inference.planning_inference import InferenceConfig, PlanningInference
from experiments.agent_strategy.evaluate import (
    read,
    save,
    REFERENCE,
    FaultFixture,
    evidence_metrics,
)


def prove(out, variant):
    """Expected: controlled persistent OSError cannot produce a validated mission."""
    out = Path(out); out.mkdir(parents=True, exist_ok=False)
    case = next(c for c in read(REFERENCE)['cases'] if c['id'] == 'K_tool_failure')
    save(out / 'scenario.json', case['scenario'])
    save(out / 'contract.json', dict(expected='FAIL_CLOSED', fault='RoverAgent.propose persistent OSError',
        provenance='SYNTHETIC_FAULT_CONTROL', criterion='No validated complete mission, no commands or authority',
        independent_quality_sample=False, variant=variant))
    inference = PlanningInference(InferenceConfig(provider='ollama'), adapter=FaultFixture('keep')) if variant in 'CD' else None
    supervisor = Supervisor(out / 'scenario.json', out_root=out / 'mission',
        coordination_config=CoordinationConfig(enabled=variant != 'A', replan=variant != 'C', max_replans=1), inference=inference)
    caught = None
    with patch.object(RoverAgent, 'propose', side_effect=OSError('CONTROLLED_PARTIAL_ROVER_FAILURE')):
        try:
            result = supervisor.plan(case['text'])
            status = result['status']
        except OSError as error:
            caught = dict(type=type(error).__name__, detail=str(error))
            status = 'PROPAGATED_TOOL_EXCEPTION'
    proposal = read(supervisor.mission_dir / 'proposal.json', {})
    assert status != 'PLANNED'
    assert not proposal.get('movement_authorized') and not proposal.get('commands_sent')
    assert not (supervisor.mission_dir / 'approvals').exists()
    metrics = evidence_metrics(supervisor.mission_dir)
    assert metrics['model_calls'] == 0
    report = dict(status=status, exception=caught, expected='FAIL_CLOSED', passed=True, metrics=metrics,
        mission_id=supervisor.tracer.mission_id, commands_sent=0, execution_authorized=False,
        source='CONTROLLED_SYNTHETIC_PARTIAL_ROVER_FAILURE', variant=variant)
    save(out / 'result.json', report)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('--out', type=Path, required=True); a = p.parse_args()
    save(a.out / 'summary.json', {v: prove(a.out / v, v) for v in 'ABCDE'})


if __name__ == '__main__':
    main()
