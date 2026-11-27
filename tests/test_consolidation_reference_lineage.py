"""Focused consolidation checks; optional runtime and plotting dependencies stay isolated."""
import asyncio
import builtins
import copy
import json
from pathlib import Path
import shutil
import tomllib
import pytest

from experiments.agent_sandbox.consolidation import reference_eval as ref
from experiments.agent_sandbox.consolidation import lineage


def test_reference_loading_does_not_import_production_oracle(monkeypatch):
    original=builtins.__import__
    def guarded(name,*args,**kwargs):
        if name.endswith(('validator','benchmark','contract')):pytest.fail('oracle dependency')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',guarded)
    m=ref.load_reference()
    assert len(m['cases'])==24 and 'extern' in m['authority'].lower()



def test_fixed_input_hash_changes_are_refused(tmp_path):
    shutil.copytree(ref.REFERENCE,tmp_path/'reference')
    (tmp_path/'reference/valid_rover.plan').write_bytes(b'{}')
    with pytest.raises(ValueError,match='integrity'):ref.load_reference(tmp_path/'reference')



def fake_rows(status,cause='WRONG_CAUSE'):
    return [dict(case=c['id'],status=status,cause=cause,cause_match=c['cause']==cause)for c in ref.load_reference()['cases']]



def test_always_accepting_oracle_exposes_false_positives():
    s=ref.score(fake_rows('VALIDATED'),ref.load_reference()['cases'])
    assert s['fp']==15 and s['tp']==5 and s['precision']==.25
    assert s['unique_correct_status']<24



def test_always_rejecting_wrong_cause_is_not_a_success():
    s=ref.score(fake_rows('REJECTED'),ref.load_reference()['cases'])
    assert s['fn']==5 and s['cause_matches']==0



def test_interval_uses_unique_cases_not_repeated_trials():
    rows=fake_rows('VALIDATED');cases=ref.load_reference()['cases']
    once=ref.score(rows,cases);repeated=ref.score(rows*10,cases)
    assert once==repeated and once['classification_n']==20
    assert ref.wilson(0,0)is None
    low,high=ref.wilson(18,20);assert low<.9<high



def test_independent_geometric_counterexample():
    c=next(c for c in ref.load_reference()['cases']if c['id']=='diagonal_clear_of_forbidden_box')
    w=ref.witness(c,(ref.REFERENCE/c['input']).read_bytes())
    assert w['exact_intersection_possible']is False and c['expected']=='VALIDATED'



def test_real_reference_worker_results_and_causes(tmp_path):
    r=ref.evaluate(tmp_path/'evaluation',repetitions=1)
    assert r['summary']['classification_n']==20
    assert r['summary']['fp']==1 and r['summary']['fn']==0
    assert r['restricted_pilot_contract']['fp']==r['restricted_pilot_contract']['fn']==0
    assert r['summary']['cause_matches']==23
    assert all(not row['authorized_for_execution']and row['cleanup_confirmed']for row in r['rows'])
    statuses={r['case']:r['status']for r in r['rows']}
    assert statuses['tool_wall_timeout']=='TIMEOUT'
    assert statuses['cancelled_worker']=='TOOL_ERROR'



def test_actual_coordinator_matches_separately_declared_states(tmp_path):
    rows=ref.coordination(tmp_path/'coordination')
    assert len(rows)==6 and all(r['correct']for r in rows)
    assert len({r['execution_id']for r in rows})==6



def test_lineage_native_states_gaps_and_posthoc_distinction(tmp_path):
    ref.coordination(tmp_path/'coordination')
    index=lineage.build(tmp_path/'lineage',tmp_path/'coordination')
    assert not lineage.verify(index)
    assert len({r['execution_id']for r in index['runs']})==4
    rover,p1p4,auto,multi=index['runs']
    assert rover['state']=='PLAN_MISSION_COMPLETED'
    assert rover['stages']['mcp_analysis']['status']=='POSTHOC'
    assert p1p4['final_armed']is True and p1p4['stages']['mcp_analysis']['status']=='NOT_RECORDED'
    assert auto['final_armed']is False and auto['stages']['telemetry']['status']=='SUMMARY_ONLY'
    assert multi['state']=='COMPLETED_SIMULATED_ADAPTERS'
    assert all(s['status']=='OBSERVED'for s in multi['stages'].values())



def test_lineage_rejects_changed_pointer_values(tmp_path):
    e=lineage.Evidence(tmp_path);p=tmp_path/'source.json';p.write_text('{"state":"INCOMPLETE"}')
    record=e.ref(p,pointer='/state');record['value']='COMPLETED'
    index={'runs':[dict(state_authority=record,stages={s:lineage.stage('OBSERVED',[record])for s in lineage.STAGES})]}
    assert 'pointer value mismatch'in lineage.verify(index,tmp_path)

