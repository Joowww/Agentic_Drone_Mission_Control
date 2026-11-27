"""Dataset integrity, typed metrics and genuine bounded tool failures; no flight is executed."""
import hashlib
import json
from pathlib import Path
from experiments.fleet_evaluation.evaluate import FIXTURES,evaluate


def test_frozen_extended_dataset_has_independent_rationale_and_hashes():
    m=json.loads((FIXTURES/'manifest.json').read_bytes())
    assert len(m['cases'])>=30 and 'external'in m['authority']
    for case in m['cases']:
        assert case['rationale']and hashlib.sha256((FIXTURES/case['input']).read_bytes()).hexdigest()==case['sha256']


def test_metrics_keep_layers_and_unclassified_tool_failures_separate(tmp_path):
    r=evaluate(tmp_path/'evaluation',repetitions=1,plots=False)
    assert r['total_unique_cases']>=50
    assert {'plan_constraints','mission_contract','execution_evidence','read_only_transport','tool_failures'}==set(r['summary'])
    for category,s in r['summary'].items():
        assert s['correct_status']==s['trials'] and s['correct_reason']==s['trials'],(category,s)
    assert r['summary']['tool_failures']['classifiable']==0
    assert r['summary']['tool_failures']['precision']is None
    assert r['summary']['read_only_transport']['not_classifiable']==1
