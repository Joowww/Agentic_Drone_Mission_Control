"""The single entrypoint composes actual existing components and preserves historical identities."""
from pathlib import Path
import json
from multiagent.supervisor.academic_demo import run
from mission_control.observation.evidence_bundle import VerifiedBundle


def test_single_command_demo_keeps_planning_and_native_replay_separate(tmp_path,monkeypatch):
    r=run(tmp_path/'academic',with_mcp=False)
    assert r['status']=='EXPECTED_RESULTS_OBSERVED',r
    assert r['commands_sent']==0 and not r['opik_remote_sent']
    native=r['results']['native-replay']
    assert native['source_execution_id']=='EXE-0c16b23d00c1'and native['new_execution']is False
    assert native['source_execution_id']not in {r['results'][k]['run_id']for k in ('nominal','reorder','invalid')}
    assert native['original_global']=='COMPLETED'and native['status']=='REPLAY_FINISHED'
    for case in ('nominal','reorder','invalid','native-replay'):assert VerifiedBundle(tmp_path/'academic'/case).verify()>0
    assert json.loads((tmp_path/'academic/reorder/pipeline.json').read_bytes())['agent_metrics']['replan_proposals']==1
    from mission_control.interfaces.web import data
    monkeypatch.setattr(data,'PIPELINES',tmp_path/'academic')
    view=data.pipeline_view('native-replay')
    original=json.loads((tmp_path/'academic/native-replay/source/mission/request.json').read_bytes())
    assert view['recorded_request']['text']==original['text']
    assert view['recorded_request']['source']=='CONSERVED_REQUEST_FILE'
    report=json.loads((tmp_path/'academic/native-replay/pipeline.json').read_bytes())
    assert not any(s['stage']=='request_received'for s in report['recorded_stages'])
    planning=data.pipeline_view('reorder')
    assert planning['planning_decisions']and planning['validations']
    assert all(v['sample_clock']is None for v in planning['vehicles'])
