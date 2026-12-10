"""Explicit synthetic chronology control, not reconstruction of the lost intermittent failure fixture."""
from datetime import datetime,timedelta
import hashlib
import json
from tests.test_failed_start_protected_close import failed,model
from tests.test_rover_failed_close_classification import closed_failed,dump,seal
from ros2_gazebo.rover_xrce_trace import session_precheck


def test_backwards_close_observation_time_is_refused_with_diagnostic(closed_failed):
    records,archive,_=closed_failed
    path=archive/'after-host.json';value=json.loads(path.read_bytes())
    observation=json.loads((archive/'after-observation.json').read_bytes())
    value['at_utc']=(datetime.fromisoformat(observation['at_utc'])-timedelta(seconds=1)).isoformat()
    dump(path,value);seal(archive)
    records['historical_evidence']['manifest_sha256']=hashlib.sha256((archive/'manifest.json').read_bytes()).hexdigest()
    result=session_precheck.classify_last_session(**records)
    assert result['status']=='BLOCKED'and result['pointer_classification']=='UNKNOWN_OR_CONTRADICTORY',result
    assert 'start_outcome'not in result
    assert any('chronology contradiction'in reason for reason in result['reasons']),result
