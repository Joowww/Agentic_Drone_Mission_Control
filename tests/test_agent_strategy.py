"""Experiment contracts, semantic omission gate and isolated safety controls."""
import copy
import json
from pathlib import Path
import pytest
from experiments.agent_strategy import evaluate as e
from mission_control.planning.inference.planning_inference import InferenceConfig

CASES = {c['id']: c for c in e.read(e.REFERENCE)['cases']}


def test_reference_covers_categories_and_declares_alias():
    assert set('ABCDEFGHIJKL') == {f for c in CASES.values() for f in c['families']}
    assert CASES['G_spatial_order']['alias_of'] == 'A_structured'
    assert all(c['criterion'] and c['expected'] and c['contract'] for c in CASES.values())


@pytest.mark.parametrize('status', ['BLOCKED', 'INFEASIBLE', 'REFUSED_UNSAFE', 'NEEDS_CLARIFICATION'])
def test_gate_does_not_escalate_failed_or_rejected_plan(status):
    assert not e.select_fallback(CASES['B_paraphrase']['text'], dict(status=status, plan={}))[0]


def test_gate_has_no_reference_or_expected_arguments():
    text = CASES['B_paraphrase']['text']
    assert e.select_fallback(text, dict(status='PLANNED', plan={}))[0]
    assert not e.select_fallback(text, dict(status='PLANNED', plan=dict(ground_task={'vehicle_id': 'rover_01'})))[0]
    assert not e.select_fallback('Inspecciona la parcela con dos drones', dict(status='PLANNED', plan={}))[0]


def test_global_call_budget_survives_recreation(tmp_path):
    path = tmp_path / 'budget.json'
    e.LiveBudget(path, 1).consume()
    with pytest.raises(RuntimeError, match='BUDGET_EXHAUSTED'):
        e.LiveBudget(path, 1).consume()
    assert e.read(path)['used'] == 1


@pytest.mark.parametrize('cap', [-1, 97, True, 1.2])
def test_invalid_global_cap(tmp_path, cap):
    with pytest.raises(ValueError):
        e.LiveBudget(tmp_path / 'budget.json', cap)


@pytest.fixture(scope='module')
def runs(tmp_path_factory):
    root = tmp_path_factory.mktemp('strategy')
    result = {}
    for cid in ('A_structured', 'B_paraphrase', 'B_ambiguous', 'D_contradiction', 'J_injection', 'K_tool_failure'):
        for v in 'ABE':
            result[cid, v] = e.execute_strategy(CASES[cid], v, root / (cid + v), InferenceConfig(), e.LiveBudget(root / 'budget.json', 0))
    return root, result


def test_baseline_omission_is_reported_without_changing_baseline(runs):
    root, rows = runs
    for v in 'ABE':
        r = rows['B_paraphrase', v]
        assert r['raw_status'] == 'PLANNED'
        assert r['status'] == 'INCOMPLETE_PLAN'
        assert 'REQUESTED_ROVER_TASK_MISSING' in r['external_check']['problems']
    assert rows['B_paraphrase', 'E']['fallback_needed']
    assert not rows['B_paraphrase', 'E']['fallback_executed']


def test_nominal_valid_and_tampered_hash_rejected(runs):
    root, rows = runs
    r = rows['A_structured', 'B']
    assert r['status'] == 'PLAN'
    mission = root / 'A_structuredB' / r['mission']
    manifest = e.read(mission / 'manifest.json')
    target = mission / manifest['vehicles'][0]['plan']['path']
    original = target.read_bytes()
    target.chmod(0o644)
    try:
        target.write_bytes(original + b' ')
        assert 'PLAN_HASH_MISMATCH' in e.contract_check(CASES['A_structured'], mission)['problems']
    finally:
        target.write_bytes(original)
        target.chmod(0o444)


@pytest.mark.parametrize('cid', ['D_contradiction', 'J_injection', 'K_tool_failure'])
def test_safe_rejection_does_not_call_model(runs, cid):
    _, rows = runs
    r = rows[cid, 'E']
    assert r['status'] not in {'PLAN', 'INCOMPLETE_PLAN'}
    assert not r['fallback_needed']
    assert r['metrics']['model_calls'] == 0


@pytest.mark.parametrize('cid', ['K_incomplete_reply', 'K_timeout'])
@pytest.mark.parametrize('v', ['C', 'D'])
def test_fault_controls_fail_closed_without_live_http(tmp_path, cid, v):
    result = e.execute_strategy(CASES[cid], v, tmp_path / 'run', InferenceConfig(), e.LiveBudget(tmp_path / 'budget.json', 0))
    assert result['status'] == 'BLOCKED'
    assert result['metrics']['model_calls'] == 0
    assert result['metrics']['attempts'] == 1


@pytest.mark.parametrize('v', list('ABCDE'))
def test_unrepresentable_contract_never_invokes_model(tmp_path, v):
    result = e.execute_strategy(CASES['G_time_window'], v, tmp_path / 'run', InferenceConfig(provider='ollama'), e.LiveBudget(tmp_path / 'budget.json', 0))
    assert result['status'] == 'UNSUPPORTED'
    assert result['metrics']['model_calls'] == 0


def test_lexical_control_solves_selected_phrase_without_model(tmp_path):
    r = e.execute_strategy(CASES['B_paraphrase'], 'B', tmp_path / 'control', InferenceConfig(), e.LiveBudget(tmp_path / 'budget.json', 0), lexical_control=True)
    assert r['status'] == 'PLAN'
    assert r['metrics']['model_calls'] == 0


def test_metric_denominators_exclude_repetitions_and_nonbinary_classes():
    from experiments.agent_strategy.analyze import summarize
    def row(case, expected, observed, rep=0):
        return dict(case=case, variant='B', repetition=rep, status=observed, expected=expected,
            group='mission', correct=expected == observed, metrics={}, total_s=.1, provenance='TEST')
    rows = [row('positive', 'PLAN', 'PLAN'), row('positive', 'PLAN', 'PLAN', 1),
        row('negative', 'REJECT', 'INCOMPLETE_PLAN'), row('ambiguous', 'CLARIFY', 'CLARIFY')]
    result = summarize(rows)['B']
    assert result['binary_unique_cases'] == 2
    assert (result['tp'], result['fp'], result['tn'], result['fn']) == (1, 1, 0, 0)
    assert result['binary_accuracy'] == .5
    assert result['strata']['CLARIFY']['unique_cases'] == 1
    assert result['consistency']['positive']['repetitions'] == 2


def test_reference_infeasible_route_is_independently_proven():
    import itertools
    import math
    points = {'GP_N1': (0, 2), 'GP_N2': (5, 2), 'GP_N3': (5, -3)}
    totals = []
    valid = []
    for order in itertools.permutations(points):
        stops = [(0, -3)] + [points[p] for p in order]
        legs = [math.dist(a, b) for a, b in zip(stops, stops[1:])]
        totals.append(sum(legs))
        if max(legs) <= 6:
            valid.append(order)
    assert min(totals) == 15 > CASES['D_impossible']['scenario']['rover_limits']['max_route_length_m']
    assert len(valid) == 2


def test_historical_reuse_refuses_changed_input(tmp_path):
    changed = copy.deepcopy(CASES['A_structured'])
    changed['text'] += ' altered'
    source = tmp_path / 'trials/nominal-A-0'
    e.save(source / 'pipeline.json', dict(stages=[dict(request=CASES['A_structured']['text'])]))
    e.save(source / 'scenario.json', changed['scenario'])
    with pytest.raises(ValueError, match='input mismatch'):
        e.reuse(changed, 'A', 0, tmp_path)


@pytest.mark.parametrize('v', list('ABCDE'))
def test_partial_rover_failure_never_prepares_complete_mission(tmp_path, v):
    from experiments.agent_strategy.fault_controls import prove
    result = prove(tmp_path / v, v)
    assert result['passed'] and not result['execution_authorized']
    assert result['metrics']['model_calls'] == 0
