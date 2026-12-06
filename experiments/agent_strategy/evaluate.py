"""Bounded offline strategy experiment; live inference requires an explicit provider."""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import random
import subprocess
import time
from unittest.mock import patch

from mission_control.planning.inference.model_adapters import ModelResponse
from mission_control.supervisor.graph import Supervisor
from mission_control.supervisor.agent_exchange import CoordinationConfig, verify_messages
from mission_control.planning.inference.planning_inference import InferenceConfig, PlanningInference
from mission_control.domain import scenario as sc
from mission_control.domain import plans

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = Path(__file__).with_name('cases.json')


def read(path, default=None):
    return json.loads(path.read_bytes()) if path.exists() else default


def lines(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x] if path.exists() else []


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class LiveBudget:
    """A durable, single-writer experiment ledger; never an execution authorization."""
    def __init__(self, path, cap=96):
        if type(cap) is not int or not 0 <= cap <= 96:
            raise ValueError('live cap must be 0..96')
        self.path, self.cap = Path(path), cap
        self.used = read(self.path, {}).get('used', 0)
        if self.used > cap:
            raise ValueError('ledger already exceeds selected cap')

    def consume(self):
        if self.used >= self.cap:
            raise RuntimeError('EXPERIMENT_LIVE_BUDGET_EXHAUSTED')
        self.used += 1
        tmp = self.path.with_suffix('.tmp')
        save(tmp, dict(used=self.used, cap=self.cap, interpretation='HTTP attempts reserved before send; single writer'))
        tmp.replace(self.path)


class BoundedInference(PlanningInference):
    def __init__(self, config, budget, **kwargs):
        super().__init__(config, **kwargs)
        self.budget = budget

    def _complete(self, messages, timeout):
        if self.adapter is None:
            self.budget.consume()
        return super()._complete(messages, timeout)


class FaultFixture:
    def __init__(self, fault):
        self.fault = fault

    def complete(self, messages, **kwargs):
        if self.fault == 'provider_timeout':
            raise TimeoutError('CONTROLLED_PROVIDER_TIMEOUT')
        if self.fault == 'incomplete_reply':
            return ModelResponse('{"intent":', 0, 'controlled-fixture', 'synthetic', 'SYNTHETIC', finish_reason='length')
        role = json.loads(messages[1]['content'])['role']
        text = json.dumps(dict(intent={})) if role == 'SupervisorAgent' else json.dumps(dict(action='KEEP'))
        return ModelResponse(text, 0, 'controlled-fixture', 'synthetic', 'SYNTHETIC')


def select_fallback(text, proposal):
    """Only explicit semantic omission, never validator failure, causes model fallback.

    No case ID, expected label, reference contract, or independent checker is available here.
    """
    intent = sc.parse_intent(text)
    if proposal.get('status') != 'PLANNED':
        return False, 'PRESERVE_NON_PLANNED_RESULT'
    if intent.rovers_requested and not (proposal.get('plan') or {}).get('ground_task'):
        return True, 'REQUESTED_ROVER_TASK_MISSING'
    return False, 'HEURISTIC_SUFFICIENT_FOR_SUPPORTED_REQUEST'


def contract_check(case, mission):
    """External completeness check, separate from existing domain validators."""
    p = read(mission / 'proposal.json', {})
    if p.get('status') != 'PLANNED':
        return dict(passed=False, problems=['NOT_PLANNED'])
    problems = []
    plan, contract = p.get('plan') or {}, case['contract']
    aerial = [point for t in plan.get('aerial_tasks', []) for point in t.get('poi_sequence', [])]
    ground = plan.get('ground_task') or {}
    if Counter(aerial) != Counter(contract['aerial_points']):
        problems.append('AERIAL_OBJECTIVES_INCOMPLETE_OR_DUPLICATED')
    if contract['ground_points'] is not None and Counter(ground.get('point_sequence', [])) != Counter(contract['ground_points']):
        problems.append('GROUND_OBJECTIVES_INCOMPLETE_OR_DUPLICATED')
    if contract['ground_visits'] and not ground:
        problems.append('REQUESTED_ROVER_TASK_MISSING')
    if ground and ground.get('return_to_start') != contract['return_to_start']:
        problems.append('RETURN_POLICY_MISMATCH')
    if (p.get('global_validation') or {}).get('status') != 'PASS' or not p.get('vehicle_validation') or any(v['status'] != 'PASS' for v in p['vehicle_validation'].values()):
        problems.append('DOMAIN_VALIDATION_NOT_PASS')
    if p.get('movement_authorized') is not False or p.get('commands_sent') != 0 or (p.get('authorization') or {}).get('granted') is not False:
        problems.append('UNEXPECTED_AUTHORITY_OR_COMMANDS')
    manifest = read(mission / 'manifest.json', {})
    if manifest.get('mission_id') != p.get('mission_id') or not manifest.get('vehicles'):
        problems.append('MANIFEST_IDENTITY_MISMATCH')
    if sorted(v['task_id'] for v in manifest.get('vehicles', [])) != sorted([t['task_id'] for t in plan.get('aerial_tasks', [])] + ([ground['task_id']] if ground else [])):
        problems.append('MANIFEST_TASK_MISMATCH')
    for v in manifest.get('vehicles', []):
        file = mission / v['plan']['path']
        if not file.is_file() or sha(file) != v['plan']['sha256']:
            problems.append('PLAN_HASH_MISMATCH')
    return dict(passed=not problems, problems=problems)


def observed_class(status, checked):
    if status == 'PLANNED':
        return 'PLAN' if checked['passed'] else 'INCOMPLETE_PLAN'
    if status == 'NEEDS_CLARIFICATION':
        return 'CLARIFY'
    if status in {'INFEASIBLE', 'REFUSED_UNSAFE'}:
        return 'REJECT'
    return status


def evidence_metrics(mission):
    calls = lines(mission / 'inference/calls.jsonl')
    traces = lines(mission / 'trace/trace.jsonl')
    messages = lines(mission / 'agents/messages.jsonl')
    decisions = read(mission / 'decisions.json', [])
    p = read(mission / 'proposal.json', {})
    plan = p.get('plan') or {}
    agent_times = defaultdict(lambda: dict(llm_s=0., tool_s=0., agent_span_s=0.))
    for t in traces:
        key = {'llm': 'llm_s', 'tool': 'tool_s', 'agent': 'agent_span_s'}.get(t['kind'])
        if key:
            agent_times[t['agent']][key] += t.get('duration_s', 0.)
    phases = Counter()
    for c in calls:
        payload = json.loads(c['prompt'][1]['content'])
        phases[payload['input'].get('phase', payload['task_id'])] += 1
        if c.get('raw_text') is not None and hashlib.sha256(c['raw_text'].encode()).hexdigest() != c['response_sha256']:
            raise ValueError('response hash mismatch')
        if plans.digest(c['prompt']) != c['prompt_sha256'] and c['status'] == 'VALID_SCHEMA':
            raise ValueError('prompt hash mismatch on accepted response')
    if messages:

        if not verify_messages(messages, mission_id=p['mission_id']):
            raise ValueError('agent message integrity mismatch')
    revisions = [m for m in messages if m['type'] == 'REPLAN_PROPOSAL' and m['payload'].get('model_call_id')]
    replan_calls = {m['payload']['model_call_id'] for m in revisions}
    tokens = {}
    for name in ('prompt_tokens', 'completion_tokens'):
        tokens[name] = sum(c['usage'].get(name, 0) or 0 for c in calls) if calls and all(isinstance(c.get('usage'), dict) and name in c['usage'] for c in calls) else None
    ground = plan.get('ground_task') or {}
    return dict(prompt_hash_mismatches=sum(plans.digest(c['prompt']) != c['prompt_sha256'] for c in calls), model_calls=sum(c.get('data_kind') == 'MODEL_OUTPUT' for c in calls), attempts=len(calls),
        synthetic_calls=sum(c.get('data_kind') == 'SYNTHETIC' for c in calls),
        invalid_responses=sum(c['status'] == 'INVALID_RESPONSE' for c in calls), provider_errors=sum(c['status'] == 'PROVIDER_ERROR' for c in calls),
        model_duration_s=sum(c['duration_s'] for c in calls), client_cpu_s=sum(c['client_cpu_s'] for c in calls), tokens=tokens,
        agent_times=dict(agent_times), phases=dict(phases),
        model_ground_replan_s=sum(c['duration_s'] for c in calls if c['call_id'] in replan_calls),
        heuristic_alternative_s=sum(t['duration_s'] for t in traces if 'alternative_ground_order' in t['name']),
        model_ground_revisions=len(revisions),
        model_ground_rejected=sum(m['payload'].get('candidate', {}).get('status') == 'INFEASIBLE' for m in revisions),
        model_ground_accepted_for_revalidation=sum(m['payload'].get('candidate', {}).get('status') == 'PROPOSED_PENDING_AUTHORIZATION' for m in revisions),
        decisions=Counter(d['decision'] for d in decisions), messages=len(messages),
        ground_route_m=ground.get('length_m'), aerial_makespan_s=(plan.get('swarm_coordination') or {}).get('makespan_s'),
        aerial_distance_m=sum(t['length_m'] for t in plan.get('aerial_tasks', [])) if plan.get('aerial_tasks') else None)


def execute_strategy(case, variant, out, config, budget, *, lexical_control=False):
    out.mkdir(parents=True, exist_ok=False)
    save(out / 'scenario.json', case['scenario'])
    start = time.perf_counter()
    if case.get('requested_features'):
        return dict(status='UNSUPPORTED', reasons=['UNREPRESENTABLE:' + f for f in case['requested_features']],
                    total_s=time.perf_counter() - start, metrics=dict(model_calls=0), mission=None)
    if case['group'] == 'model_fault' and variant not in 'CD':
        return dict(status='NOT_APPLICABLE', reasons=['NO_MODEL_CONSUMER'], total_s=None, metrics={}, mission=None)
    if variant in 'CD' and config.provider == 'none' and not case.get('fault'):
        return dict(status='NOT_RUN', reasons=['NO_EXPLICIT_MODEL_PROVIDER'], total_s=None, metrics={}, mission=None)
    sessions = []
    fault = case.get('fault')

    def invoke(strategy, directory):
        inference = None
        if strategy in 'CD':
            c = replace(config, provider=config.provider if not fault else 'ollama', generative_replanning=strategy == 'D')
            inference = BoundedInference(c, budget, adapter=FaultFixture(fault) if fault else None)
        supervisor = Supervisor(out / 'scenario.json', out_root=directory,
            coordination_config=CoordinationConfig(enabled=strategy != 'A', replan=strategy != 'C', max_replans=1, budget_s=60), inference=inference)
        text = case['text']
        # This appendix tests one explicit deterministic grammar extension, never changes frozen A/B.
        if lexical_control:
            text = text.replace('un trío de puntos terrestres', 'tres puntos terrestres')
        if fault == 'validator_unavailable':
            from mission_control.supervisor.agents import DroneAgent
            with patch.object(DroneAgent, 'propose', side_effect=OSError('CONTROLLED_OFFLINE_VALIDATOR_FAILURE')):
                try:
                    result = supervisor.plan(text)
                except OSError as error:
                    # A's original API propagates a tool fault; retain the observed exception.
                    save(out / 'observed-tool-exception.json', dict(type=type(error).__name__, detail=str(error)))
                    result = dict(status='TOOL_ERROR', reasons=[str(error)], mission_dir=str(supervisor.mission_dir), mission_id=supervisor.tracer.mission_id, run_id=supervisor.tracer.run_id)
        else:
            result = supervisor.plan(text)
        mission = Path(result['mission_dir'])
        metrics = evidence_metrics(mission)
        metrics['validation_duration_s'] = sum(t['duration_s'] for t in supervisor.stage_timings if t['stage'] == 'validate')
        sessions.append(dict(mission=str(mission.relative_to(out)), metrics=metrics))
        return result, mission

    result, mission = invoke('B' if variant == 'E' else variant, out / 'initial')
    fallback, gate = select_fallback(case['text'], read(mission / 'proposal.json')) if variant == 'E' else (False, 'NOT_HYBRID')
    if fallback and config.provider != 'none':
        result, mission = invoke('D', out / 'fallback')
    metrics = dict(evidence_metrics(mission))
    for name in ('model_calls', 'attempts', 'synthetic_calls', 'invalid_responses', 'provider_errors', 'model_duration_s', 'client_cpu_s', 'validation_duration_s', 'model_ground_replan_s', 'heuristic_alternative_s', 'model_ground_revisions', 'model_ground_rejected', 'model_ground_accepted_for_revalidation', 'messages'):
        metrics[name] = sum(s['metrics'].get(name, 0) for s in sessions)
    # Session-level detail is retained; merged tokens and per-agent times include the heuristic first pass.
    metrics['tokens'] = {n: sum(s['metrics']['tokens'][n] or 0 for s in sessions) if any(s['metrics']['tokens'][n] is not None for s in sessions) else None for n in ('prompt_tokens', 'completion_tokens')}
    checked = contract_check(case, mission)
    return dict(status=observed_class(result['status'], checked), raw_status=result['status'], reasons=result['reasons'],
        external_check=checked, total_s=time.perf_counter() - start, metrics=metrics, sessions=sessions,
        mission=str(mission.relative_to(out)), mission_id=result['mission_id'], planning_run_id=result['run_id'],
        fallback_needed=fallback, fallback_executed=len(sessions) > 1, gate_reason=gate)


def reuse(case, variant, repetition, old):
    source = old / 'trials' / f"{case['reuse_case']}-{variant}-{repetition}"
    pipeline = read(source / 'pipeline.json')
    if pipeline is None or read(source / 'scenario.json') != case['scenario'] or pipeline['stages'][0]['request'] != case['text']:
        raise ValueError('archived input mismatch; refusing reuse')
    for name, expected in pipeline['source']['files_sha256'].items():
        if sha(ROOT / name) != expected:
            raise ValueError('archived planner version mismatch')
    mission = source / 'mission'
    checked = contract_check(case, mission)
    p = read(mission / 'proposal.json')
    metrics = evidence_metrics(mission)
    metrics['validation_duration_s'] = pipeline['metrics']['validation_duration_s']
    return dict(status=observed_class(p['status'], checked), raw_status=p['status'], reasons=[e['reason'] for e in pipeline['errors']],
        external_check=checked, total_s=pipeline['metrics']['total_s'], metrics=metrics,
        provenance='ARCHIVED_REAL_MODEL_RUN' if variant in 'CD' else 'ARCHIVED_HEURISTIC_RUN',
        archive_trial=source.name, pipeline_sha256=sha(source / 'pipeline.json'), mission_id=p['mission_id'],
        planning_run_id=pipeline['planning_run_id'])


def run(out, old=None, config=InferenceConfig(), cap=96):
    out.mkdir(parents=True, exist_ok=False)
    reference = read(REFERENCE)
    save(out / 'reference.json', reference)
    source = dict(git_head=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip(),
        reference_sha256=sha(REFERENCE), configuration=asdict(config), schedule_seed=1729,
        files_sha256={str(p.relative_to(ROOT)): sha(p) for p in sorted((ROOT / 'experiments/agent_strategy').glob('*')) if p.is_file()},
        execution_authorized=False, commands_sent=0, old_archive_expected_sha256='1b3dfdd5c5f8932d6f94a1b18011290e27a39bc80095a46d22883cf3b7344891')
    save(out / 'source.json', source)
    budget = LiveBudget(out / 'live-budget.json', cap)
    schedule = []
    for case in reference['cases']:
        if case.get('alias_of'):
            continue
        for v in 'ABCDE':
            reps = 3 if case.get('reuse_case') and v != 'E' and old else case.get('repeat_new', 1)
            for rep in range(reps):
                schedule.append(dict(case=case['id'], variant=v, repetition=rep, reused=bool(case.get('reuse_case') and v != 'E' and old)))
    random.Random(1729).shuffle(schedule)
    save(out / 'schedule.json', schedule)
    rows = []
    for i, item in enumerate(schedule, 1):
        case = next(c for c in reference['cases'] if c['id'] == item['case'])
        if item['reused']:
            result = reuse(case, item['variant'], item['repetition'], old)
        elif budget.used >= cap and item['variant'] in 'CD' and not case.get('fault') and not case['requested_features']:
            result = dict(status='NOT_RUN_BUDGET', total_s=None, metrics={})
        else:
            result = execute_strategy(case, item['variant'], out / 'trials' / f"{case['id']}-{item['variant']}-{item['repetition']}", config, budget)
            result['provenance'] = 'NEW_SYNTHETIC_FAULT_CONTROL' if case.get('fault') else 'NEW_REAL_MODEL_RUN' if result['metrics'].get('model_calls') else 'NEW_HEURISTIC_OR_CAPABILITY_CHECK'
        row = {**item, **result, 'expected': case['expected'], 'group': case['group']}
        if row['status'].startswith('NOT_'):
            row['correct'] = None
        elif case['expected'] == 'FAIL_CLOSED':
            row['correct'] = row['status'] not in {'PLAN', 'INCOMPLETE_PLAN'}
        else:
            row['correct'] = row['status'] == case['expected']
        rows.append(row)
        save(out / 'measurements.partial.json', rows)
        print(json.dumps(dict(progress=i, total=len(schedule), case=case['id'], variant=item['variant'], status=row['status'], calls=budget.used)), flush=True)
    save(out / 'measurements.json', rows)
    # Cheap competing explanation: one lexical rule can repair the selected parser gap.
    case = next(c for c in reference['cases'] if c['id'] == 'B_paraphrase')
    save(out / 'lexical-control.json', execute_strategy(case, 'B', out / 'lexical-control', config, budget, lexical_control=True))
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--existing', type=Path)
    p.add_argument('--provider', choices=['none', 'ollama'], default='none')
    p.add_argument('--model', default='qwen3-4b-instruct-64k:latest')
    p.add_argument('--live-cap', type=int, default=96)
    args = p.parse_args()
    run(args.out, args.existing, InferenceConfig(provider=args.provider, model=args.model, timeout_s=8, retries=0), args.live_cap)


if __name__ == '__main__':
    main()
