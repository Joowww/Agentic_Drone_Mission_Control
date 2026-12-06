"""Cross-component demonstration and scientific controls, using the real planning graph and read-only MCP."""
import asyncio
import json
from pathlib import Path
import pytest
from multiagent.supervisor.agent_demo import demo
from multiagent.supervisor.agent_analysis import analyze,check_result
from mission_control.observation.evidence_bundle import VerifiedBundle
from multiagent.supervisor.pipeline_demo import SCENARIO
from experiments.agent_architecture.evaluate import trial,DATA
from mission_control.interfaces.web import data


def test_problem_demo_has_real_proposals_revalidation_and_viewer_conversation(tmp_path,monkeypatch):
    out=tmp_path/'problem';r=demo(out,case='reorder')
    assert r['status']=='PLANNED_PENDING_AUTHORIZATION'and r['agent_metrics']['revision_requests']==1
    assert not(out/'mission/approvals').exists()
    assert VerifiedBundle(out).verify()>0
    monkeypatch.setattr(data,'PIPELINES',tmp_path)
    view=data.pipeline_view('problem');messages=view['agent_messages']
    assert messages and any(m['type']=='REPLAN_PROPOSAL'for m in messages)
    assert any(m['type']=='VALIDATION_RESPONSE'for m in messages)
    assert {m['sender']for m in messages}>={'SupervisorAgent','DroneAgent_drone_01','DroneAgent_drone_02','RoverAgent_rover_01'}
    assert not any(v['executed']for v in view['vehicles'])
    assert data.pipeline_detail('problem')['report']['execution_authorized']is False


def test_still_invalid_revision_stays_rejected_and_does_not_create_approval(tmp_path):
    r=demo(tmp_path/'invalid',case='invalid')
    assert r['status']=='INFEASIBLE',r
    assert r['agent_metrics']['replan_proposals']>=1 and r['agent_metrics']['revision_requests']==0
    assert not(tmp_path/'invalid/mission/approvals').exists()


def test_actual_mcp_deadline_is_not_reported_as_success_and_cleanup_is_recorded(tmp_path):
    out=tmp_path/'deadline';r=demo(out,with_mcp=True,tool_fault='tool-timeout')
    assert r['status']=='BLOCKED_TOOL_ANALYSIS' and r['agent_metrics']['mcp_calls']==3
    assert all(c['status']=='TIMEOUT'and c['transport']=='ACTUAL_MCP_STDIO'and c['cleanup_confirmed']for c in r['mcp_calls'])
    assert all(c['eventual_response']['authorized_for_execution']is False for c in r['mcp_calls'])


def test_tool_error_retry_limit_is_real_and_finite(tmp_path):
    out=tmp_path/'retry';demo(out)
    rows=asyncio.run(analyze(out/'mission',tmp_path/'analysis',scenario=SCENARIO,retries=1,fault='tool-error'))
    assert len(rows)==6 and all(r['status']=='TOOL_ERROR'for r in rows)
    assert all(r['attempt']in {1,2}for r in rows)


def test_missing_analysis_results_do_not_silently_accept_a_mission(tmp_path,monkeypatch):
    import multiagent.supervisor.agent_analysis as module
    async def empty(*a,**kw):return[]
    monkeypatch.setattr(module,'analyze',empty)
    r=demo(tmp_path/'empty',with_mcp=True)
    assert r['status']=='BLOCKED_TOOL_ANALYSIS'and not r['execution_authorized']


def test_modified_analysis_identity_or_authority_is_refused():
    for value in ({'authorized_for_execution':True},dict(authorized_for_execution=False,mission_id='M',vehicle_id='wrong',plan_hash='a'*64,status='VALIDATED')):
        with pytest.raises(ValueError):check_result(value,mission_id='M',vehicle_id='drone_01',plan_hash='a'*64)


@pytest.mark.parametrize('case_id',['nominal','ground_order','ground_impossible'])
def test_procedural_control_and_existing_graph_have_same_policy_outcome(tmp_path,case_id):
    cases=json.loads(DATA.read_bytes())['cases'];case=next(c for c in cases if c['id']==case_id)
    a=trial(case,'A',tmp_path/'A');b=trial(case,'B',tmp_path/'B')
    assert a['accepted']==b['accepted']==case['feasible']
    assert a['messages']==b['messages']==0
    assert a['trace_integrity']and b['trace_integrity']


def test_reference_geometry_uses_explicit_coordinates_not_production_validator():
    import math
    root=Path(__file__).resolve().parents[1]
    site=json.loads((root/'multiagent/fixtures/gazebo_joint_demo_v1.site.json').read_bytes())
    # Independent arithmetic over declared coordinates; expected repair labels were fixed before running variants.
    points={p['point_id']:(p['x_m'],p['y_m'])for p in site['points']}
    context=json.loads((root/'multiagent/fixtures/gazebo_joint_demo_v1.context.json').read_bytes());start=context['rovers'][0]['start_point']
    assert math.dist(points[start],points['GP_C'])>1
    ordered=[start,'GP_A','GP_B','GP_C']
    assert all(.1<math.dist(points[a],points[b])<=1 for a,b in zip(ordered,ordered[1:]))
