"""Run our projection against the exact read-only consumer copied from the candidate repository."""
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from mission_control.observation.safeflight.fleet_exchange import FleetReader,envelope,seconds
from mission_control.observation.safeflight.view import project,write_atomic

FIX=Path(__file__).parent/'contract_fixtures'
PIN=json.loads((FIX/'safeflight_view_v2_pin.json').read_bytes())
spec=importlib.util.spec_from_file_location('pinned_safeflight_adapter',FIX/PIN['fixture'])
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def reader():
    binding=dict(sysid=3,link_id='recorded-3',plan_hash='a'*64,vehicle_class='ArduRover',plan_id='P',
                 source_data_kind='DECLARED',source_sha256='b'*64,sample_clock='SOURCE_SECONDS')
    r=FleetReader('M','RUN-1',{'rover_01':binding},version=2)
    t='2026-11-28T12:00:00Z'
    m=envelope(mission_id='M',run_id='RUN-1',vehicle_id='rover_01',binding=binding,plan_hash='a'*64,
        sequence=1,typ='TELEMETRY',data_kind='DECLARED',payload=dict(sample_t_s=10,latitude_deg=41,longitude_deg=2,relative_height_m=.1,
        speed_mps=2,mode='HOLD',waypoint_index=4,armed=False),sent_at=t,version=2)
    assert r.consume(m,now=seconds(t))['status']=='ACCEPTED'
    return r,seconds(t)


def test_exact_consumer_bytes_are_pinned():
    assert hashlib.sha256((FIX/PIN['fixture']).read_bytes()).hexdigest()==PIN['source_sha256']


def test_snapshot_is_accepted_by_actual_consumer_and_remains_read_only(tmp_path):
    r,t=reader();s=project(r);adapter=module.SupervisorFleetAdapter(SimpleNamespace(vehicles={}),clock=lambda:t+1)
    adapter.ingest(s);view=adapter.external_view('rover')
    assert view['source']=='EXTERNAL_READ_ONLY' and view['authenticated_live_telemetry']is False
    assert view['position']==dict(lat=41,lon=2,alt=.1)
    assert view['plan']==dict(id='P',sha256='a'*64)
    path=write_atomic(tmp_path/'snapshot.json',s);assert json.loads(path.read_bytes())==s
    assert not list(tmp_path.glob('.snapshot.json.*'))


def test_current_item_index_and_unspecified_speed_are_not_silently_converted():
    r,_=reader();s=project(r);v=s['vehicles'][0]
    assert v['progress']is None and v['horizontal_speed_mps']is None and v['vertical_up_mps']is None
    assert v['mode']is None and v['provenance']['raw_mode']=='HOLD'
    assert len(v['provenance']['data_gaps'])==3
    assert v['provenance']['source_current_waypoint_index']==4


def test_observed_progress_requires_exact_plan_and_completed_count_semantics():
    r,t=reader()
    with pytest.raises(ValueError,match='progress plan'):project(r,completed_progress={'rover_01':dict(plan_sha256='0'*64,completed=1,total=2,finished=False)})
    s=project(r,completed_progress={'rover_01':dict(plan_sha256='a'*64,completed=1,total=2,finished=False)})
    adapter=module.SupervisorFleetAdapter(SimpleNamespace(vehicles={}),clock=lambda:t)
    adapter.ingest(s);assert adapter.external_view('rover')['progress']['waypoint_index']==1


def test_unchanged_snapshot_does_not_refresh_age_and_consumer_rejects_duplicates():
    r,t=reader();s=project(r);assert project(r)['timestamp']==s['timestamp']
    adapter=module.SupervisorFleetAdapter(SimpleNamespace(vehicles={}),clock=lambda:t+10)
    adapter.ingest(s);assert adapter.external_view('rover')['stale']
    with pytest.raises(ValueError,match='repetido'):adapter.ingest(s)


def test_local_identity_and_invalid_plan_still_rejected_by_consumer():
    r,t=reader();s=project(r);s['vehicles'][0]['vehicle_id']='foreign'
    adapter=module.SupervisorFleetAdapter(SimpleNamespace(vehicles={}),clock=lambda:t)
    with pytest.raises(ValueError,match='no registrada'):adapter.ingest(s)
    s=project(r);s['vehicles'][0]['plan']['sha256']='invalid'
    with pytest.raises(ValueError,match='Hash'):adapter.ingest(s)
    assert adapter.external=={}
