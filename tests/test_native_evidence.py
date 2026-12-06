"""Content-identical native SITL excerpt: integrity, bindings, provenance and posthoc interpretation."""
import hashlib
import json
from pathlib import Path
import shutil
import pytest
from multiagent.supervisor.native_evidence import import_recorded,read_bounded,RUN,EXECUTION
from mission_control.observation.evidence_bundle import VerifiedBundle
from mission_control.observation.fleet_replay import reconstruct

SOURCE=Path(__file__).resolve().parents[1]/'multiagent/fixtures/native_sitl_excerpt'


def test_original_native_run_imports_without_new_execution_or_historical_state_change(tmp_path):
    before=VerifiedBundle(SOURCE);before.verify();original=before.read(RUN)
    result=import_recorded(SOURCE,tmp_path/'imported')
    assert result['execution_id']==EXECUTION and result['simulator']=='ARDUPILOT_NATIVE_SITL_NOT_GAZEBO'
    assert result['planning']=='DETERMINISTIC_NO_NEW_HERMES_INFERENCE'
    assert result['original_global']=='COMPLETED'and result['replay_status']=='REPLAY_FINISHED'
    assert result['rover_after_both_drone_results']
    assert len(result['vehicles'])==3 and all(v['terminal_crosscheck']and v['released']for v in result['vehicles'])
    assert(SOURCE/RUN).read_bytes()==original
    assert(tmp_path/'imported/recorded-source/raw'/RUN).read_bytes()==original
    replay=tmp_path/'imported/replay';mirror=reconstruct(replay/'fleet-v2')
    assert all(v['completion_confirmed']is False and v['connected']is False for v in mirror.values())
    assert all(v['recorded_end']['recorded_state']=='COMPLETED'for v in mirror.values())
    assert result['commands_sent_by_importer']==0 and result['new_execution']is False
    # A small peak above nominal is not silently relabelled as strict speed compliance.
    assert any(v['peak_above_nominal_plan_speed']for v in result['vehicles'])


def test_tampered_native_plan_or_trace_is_rejected_before_output(tmp_path):
    for name in ('mission/plans/rover.plan',str(Path(RUN).parent/'drone_01.trace.jsonl')):
        source=tmp_path/('source-'+str(len(list(tmp_path.iterdir()))));shutil.copytree(SOURCE,source)
        p=source/name;p.write_bytes(p.read_bytes()+b' ')
        target=source.parent/(source.name+'-out')
        with pytest.raises(KeyError,match='checksum'):import_recorded(source,target)
        assert not target.exists()


def test_unsealed_identity_change_is_not_hidden_by_reindexing(tmp_path):
    source=tmp_path/'source';shutil.copytree(SOURCE,source)
    p=source/RUN;r=json.loads(p.read_bytes());r['vehicles']['drone_02']['binding']['sysid']=1;p.write_text(json.dumps(r))
    # Replacing the outer index cannot change the fixed selection digest silently.
    index=json.loads((source/'artifacts.json').read_bytes());index['files'][RUN]=hashlib.sha256(p.read_bytes()).hexdigest()
    (source/'artifacts.json').write_text(json.dumps(index))
    with pytest.raises(ValueError,match='selection'):import_recorded(source,tmp_path/'out')


def test_evidence_reader_refuses_traversal_and_symlinks(tmp_path):
    (tmp_path/'data').write_text('actual')
    (tmp_path/'link').symlink_to(tmp_path/'data')
    with pytest.raises(ValueError):read_bounded(tmp_path,'../data')
    with pytest.raises(OSError):read_bounded(tmp_path,'link')
