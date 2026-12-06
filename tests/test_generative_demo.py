"""Portable offline packages, previous adapter reuse, viewer and independent reference arithmetic."""
import itertools
import json
import math
from pathlib import Path
import pytest
from multiagent.supervisor.generative_demo import run_case
from mission_control.planning.inference.planning_inference import InferenceConfig
from mission_control.supervisor.executor_preparation import prepare,refresh_artifacts
from mission_control.observation.evidence_bundle import VerifiedBundle
from mission_control.domain import plans
from tests.test_planning_inference import FixtureModel


@pytest.mark.parametrize('case,fault',[('nominal',None),('reorder',None),('nominal','reverse-air')])
def test_generated_package_is_revalidated_by_existing_offline_adapter(tmp_path,case,fault):
    report=run_case(tmp_path/'source',case,config=InferenceConfig(provider='ollama'),adapter=FixtureModel(fault))
    assert report['status']=='PLANNED_PENDING_AUTHORIZATION',report
    assert report['metrics']['model_calls']==0 and report['metrics']['synthetic_response_calls']>0
    checked=prepare(tmp_path/'source',tmp_path/'prepared',execution_id='EXE-generative-offline')
    assert checked['status']=='REVALIDATED_PENDING_TEST_APPROVAL',checked
    assert not checked['execution_authorized'] and not checked['executable_now']
    assert VerifiedBundle(tmp_path/'source').verify()>0


def test_viewer_exposes_real_provenance_fields_and_does_not_infer_flight(tmp_path,monkeypatch):
    from mission_control.interfaces.web import data
    run_case(tmp_path/'llm',config=InferenceConfig(provider='ollama'),adapter=FixtureModel())
    monkeypatch.setattr(data,'PIPELINES',tmp_path)
    view=data.pipeline_view('llm')
    assert len(view['model_calls'])==6
    assert all(c['data_kind']=='SYNTHETIC'for c in view['model_calls'])
    assert not any(v['executed']for v in view['vehicles'])
    assert not view['authority_granted']


def test_actual_provider_connection_failure_and_invalid_fixture_are_distinct(tmp_path):
    failure=run_case(tmp_path/'provider','provider_failure')
    invalid=run_case(tmp_path/'invalid','invalid_reply')
    assert failure['status']==invalid['status']=='BLOCKED'
    assert failure['metrics']['provider_errors']==1 and failure['metrics']['synthetic_response_calls']==0
    assert invalid['metrics']['invalid_responses']==1 and invalid['metrics']['synthetic_response_calls']==1
    assert not invalid['execution_authorized']


def test_reference_impossibility_labels_follow_arithmetic_not_production_validator():
    from experiments.generative_planning.evaluate import DATA
    reference=json.loads(DATA.read_bytes());assert len(reference['cases'])==6
    start=(0,-3);points={'GP_N1':(0,2),'GP_N2':(5,2),'GP_N3':(5,-3)}
    lengths=[]
    for sequence in itertools.permutations(points):
        stops=[start,*[points[q]for q in sequence]]
        lengths.append(sum(math.dist(a,b)for a,b in zip(stops,stops[1:])))
    assert min(lengths)==15 and min(lengths)>12
    assert all(math.dist(start,p)>4 for p in points.values())
    assert math.dist(points['GP_N3'],points['GP_N1'])>6
    assert all(math.dist(a,b)==5 for a,b in zip([start,points['GP_N1'],points['GP_N2']],points.values()))


def test_selected_model_intent_tampering_is_rejected_even_after_resealing(tmp_path):
    run_case(tmp_path/'source',config=InferenceConfig(provider='ollama'),adapter=FixtureModel())
    path=tmp_path/'source/mission/inference/selected-intent.json';path.chmod(0o644)
    original=json.loads(path.read_bytes());original['model_intent']['drones_requested']=5
    plans.write_json(path,original);refresh_artifacts(tmp_path/'source')
    result=prepare(tmp_path/'source',tmp_path/'output',execution_id='EXE-corrupt')
    assert result['status']=='REJECTED_OFFLINE_PREPARATION'
    assert 'MODEL_INTENT_EVIDENCE_BINDING'in result['reasons'][0]


def test_no_provider_benchmark_does_not_misrepresent_c_or_d_as_llm(tmp_path):
    from experiments.generative_planning.evaluate import evaluate
    summary=evaluate(tmp_path/'comparison',repetitions=1)
    assert summary['A']['status']==summary['B']['status']=='OBSERVED'
    assert summary['C']['status']==summary['D']['status']=='NOT_RUN'


def test_default_demo_composes_all_cases_without_a_mandatory_model_service(tmp_path):
    from multiagent.supervisor.generative_demo import run
    result=run(tmp_path/'demo')
    assert result['actual_model_calls']==0 and not result['new_execution']
    assert result['results']['nominal']['status']=='PLANNED_PENDING_AUTHORIZATION'
    assert result['results']['invalid_reply']['data_kind']=='SYNTHETIC_FAULT_CONTROL'
    assert result['results']['provider_failure']['metrics']['provider_errors']==1


def test_generated_changed_plans_use_existing_persistent_supersession_after_restart(tmp_path):
    from experiments.generative_planning.revocation_demo import prove
    config=InferenceConfig(provider='ollama')
    run_case(tmp_path/'old',config=config,adapter=FixtureModel())
    run_case(tmp_path/'new',config=config,adapter=FixtureModel('reverse-air'))
    proof=prove(tmp_path/'old',tmp_path/'new',tmp_path/'proof')
    assert set(proof['changed_plan_vehicles'])=={'drone_01','drone_02'}
    assert all(any('MANIFEST_SUPERSEDED'in e for e in errors)for errors in proof['after_fresh_process'].values())
    assert not proof['real_authorizations_modified']and not proof['execution_authorized']
