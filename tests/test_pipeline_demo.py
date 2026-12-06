"""Actual stdio MCP pipeline, fixture authorization, model telemetry and navigable read-only evidence."""
import asyncio
import hashlib
import json
from pathlib import Path
import threading
from http.server import ThreadingHTTPServer
import urllib.request
import urllib.error
import pytest
from multiagent.supervisor.pipeline_demo import run


@pytest.fixture(scope='module')
def nominal(tmp_path_factory):
    out=tmp_path_factory.mktemp('pipeline')/'nominal'
    r=asyncio.run(run(out));return out,r


def test_actual_pipeline_correlates_real_calls_and_simulated_execution(nominal):
    out,r=nominal
    assert r['status']=='COMPLETED_SIMULATED_ADAPTERS'and not r['errors']
    assert r['physical_commands_sent']==0 and r['opik_remote_sent']is False
    assert len(r['vehicles'])==3 and len(r['correlation']['analysis_run_ids'])==3
    calls=[json.loads(l)for l in (out/'mcp-calls.jsonl').read_text().splitlines()]
    assert len(calls)==5 and sum(c['tool']=='supervisor_analyze_plan'for c in calls)==3
    assert all(v['source']=='TEST_FIXTURE'for v in json.loads((out/'authorization-fixtures.json').read_bytes()).values())
    assert len(list((out/'telemetry').glob('*/trajectory.csv')))==3
    assert json.loads((out/'fleet/snapshot.json').read_bytes())['rover_01']['completion_confirmed']is True


@pytest.mark.parametrize('fault,stage', [('tool-error','analysis_mcp'),('tampered-plan','integrity_before_authorization'),('expired-approval','authorization')])
def test_failures_report_exact_stage_and_do_not_execute(tmp_path,fault,stage):
    r=asyncio.run(run(tmp_path/'failed',fault=fault))
    assert r['status']=='BLOCKED'and r['errors'][0]['stage']==stage
    assert 'execution'not in r and r['physical_commands_sent']==0


def test_no_real_backend_is_admitted_without_session(tmp_path):
    r=asyncio.run(run(tmp_path/'unavailable',backend='real-sitl'))
    assert r['status']=='BLOCKED'and r['errors'][0]['stage']=='backend_admission'


def test_viewer_uses_manifest_and_rejects_mutated_evidence(nominal,monkeypatch):
    from mission_control.interfaces.web import data
    from mission_control.interfaces.web import server
    out,r=nominal;monkeypatch.setattr(data,'PIPELINES',out.parent)
    srv=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);thread=threading.Thread(target=srv.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{srv.server_address[1]}'
    try:
        with urllib.request.urlopen(base+'/api/experiments/nominal')as response:detail=json.load(response)
        assert detail['report']['status']=='COMPLETED_SIMULATED_ADAPTERS'
        with urllib.request.urlopen(base+'/api/experiments/nominal/view')as response:view=json.load(response)
        assert len(view['vehicles'])==3 and view['commands_sent']==0
        with urllib.request.urlopen(base+'/experiments.html')as response:assert b'Pipeline experimental'in response.read()
        with urllib.request.urlopen(base+'/api/experiments/nominal/artifact/pipeline.json')as response:assert json.load(response)['run_id']==r['run_id']
        with pytest.raises(urllib.error.HTTPError):urllib.request.urlopen(base+'/api/experiments/nominal/artifact/..%2F..%2Fetc%2Fpasswd')
        with pytest.raises(urllib.error.HTTPError)as error:urllib.request.urlopen(urllib.request.Request(base+'/api/experiments',data=b'{}'))
        assert error.value.code==405
        report=out/'pipeline.json';original=report.read_bytes()
        try:
            report.write_bytes(original+b' ')
            with pytest.raises(urllib.error.HTTPError)as changed:urllib.request.urlopen(base+'/api/experiments/nominal')
            assert changed.value.code==404 and data.pipelines()==[]
        finally:report.write_bytes(original)
        artifact=out/'fleet/bindings.json';original=artifact.read_bytes()
        try:
            artifact.write_bytes(original+b' ')
            with pytest.raises(urllib.error.HTTPError):urllib.request.urlopen(base+'/api/experiments/nominal/artifact/fleet/bindings.json')
        finally:artifact.write_bytes(original)
    finally:srv.shutdown();srv.server_close()


def test_view_read_model_has_individual_plans_trajectories_and_actual_events(nominal,monkeypatch):
    from mission_control.interfaces.web import data
    out,r=nominal;monkeypatch.setattr(data,'PIPELINES',out.parent)
    view=data.pipeline_view('nominal')
    assert len(view['vehicles'])==3 and view['authority_granted']is False
    assert all(v['planned']and v['executed']and v['plan_hash']for v in view['vehicles'])
    assert all(v['current_waypoint']is None for v in view['vehicles'])  # missing channel is not fabricated
    assert any(e['payload']['event']=='DISARM_OBSERVED'for e in view['events'])
    assert view['decisions']and len(view['validations'])>=3


def test_replay_mode_never_calls_planner_or_executor(nominal,tmp_path,monkeypatch):
    from multiagent.supervisor.pipeline_demo import replay_bundle
    from mission_control.execution import coordinator as multi_vehicle
    from mission_control.interfaces.web import data
    def forbidden(*args,**kwargs):raise AssertionError('replay reached an execution path')
    monkeypatch.setattr(multi_vehicle,'run_mission',forbidden)
    source,_=nominal;out=tmp_path/'replay';r=replay_bundle(source,out)
    assert r['status']=='REPLAY_FINISHED'and r['data_kind']=='OFFLINE_REPLAY'
    assert r['run_id']!=r['correlation']['source_execution_id']and 'execution'not in r
    assert r['recorded_result']=='COMPLETED_SIMULATED_ADAPTERS'
    monkeypatch.setattr(data,'PIPELINES',tmp_path)
    view=data.pipeline_view('replay')
    assert view['recorded']and all(v['executed']for v in view['vehicles'])
    assert (out/'source/pipeline.json').read_bytes()==(source/'pipeline.json').read_bytes()


def test_real_telemetry_replay_is_visible_without_a_fabricated_plan(tmp_path,monkeypatch):
    from multiagent.supervisor.pipeline_demo import replay_telemetry
    from mission_control.execution import coordinator as multi_vehicle
    from mission_control.interfaces.web import data
    def forbidden(*args,**kwargs):raise AssertionError('telemetry replay reached executor')
    monkeypatch.setattr(multi_vehicle,'run_mission',forbidden)
    source=Path(__file__).resolve().parents[1]/'multiagent/fixtures/fleet/recorded_copter_export'
    r=replay_telemetry(source,tmp_path/'recording',sysid=1,link_id='recorded-sysid-1',vehicle_class='ArduCopter')
    assert r['status']=='REPLAY_FINISHED'and r['source_data_kind']=='RECORDED_SITL'and 'execution'not in r
    monkeypatch.setattr(data,'PIPELINES',tmp_path)
    view=data.pipeline_view('recording');vehicle=view['vehicles'][0]
    assert vehicle['plan_hash']is None and vehicle['planned']==[]and vehicle['executed']
    assert vehicle['final_armed_summary']is True and vehicle['latest'].get('mode')is None
    assert view['events']==[]and view['authority_granted']is False
