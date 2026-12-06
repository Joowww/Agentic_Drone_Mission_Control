"""Versioned portable replay: native correlations, explicit missing data and no operational authority."""
import copy
from datetime import datetime,timezone
import json
from pathlib import Path
import pytest
from mission_control.adapters.safeflight.fleet_exchange import FleetReader,envelope
from mission_control.observation.fleet_replay import from_pipeline,from_telemetry,reconstruct

ROOT=Path(__file__).resolve().parents[1]
PIPELINE=ROOT/'multiagent/fixtures/fleet/three_vehicle_pipeline'
B=dict(sysid=1,link_id='recording-1',plan_hash='a'*64,plan_id='assigned-plan-1',source_data_kind='RECORDED_SITL',
       source_sha256='b'*64,sample_clock='SOURCE_SECONDS')
NOW=datetime.now(timezone.utc)


def message(seq=1,typ='TELEMETRY',payload=None):
    return envelope(mission_id='m',run_id='r',vehicle_id='v',binding=B,plan_hash=B['plan_hash'],sequence=seq,typ=typ,
        payload=payload or dict(sample_t_s=1,latitude_deg=41,longitude_deg=2,relative_height_m=10,speed_mps=2,
            mode='GUIDED',waypoint_index=3,armed=True,connected=True),version=2,data_kind='OFFLINE_REPLAY',sent_at=NOW.isoformat())


def reader():return FleetReader('m','r',{'v':B},version=2)


def test_v2_preserves_channels_and_never_claims_a_live_connection():
    r=reader();m=message();assert r.consume(m,now=NOW.timestamp())['status']=='ACCEPTED'
    state=r.snapshot(now=NOW.timestamp())['v']
    assert state['telemetry']['waypoint_index']==3 and state['telemetry']['mode']=='GUIDED'
    assert state['telemetry']['speed_mps']==2 and state['recorded_connected']is True
    assert state['connected']is False and state['authority_granted']is False
    assert r.consume(m,now=NOW.timestamp())['status']=='DUPLICATE'


@pytest.mark.parametrize('field,value,reason', [('sysid',2,'VEHICLE_LINK_MISMATCH'),('plan_hash','c'*64,'PLAN_HASH_MISMATCH'),
    ('plan_id','wrong','SOURCE_OR_PLAN_ID_BINDING'),('source_sha256','c'*64,'SOURCE_OR_PLAN_ID_BINDING'),
    ('sequence',2,'SEQUENCE_GAP_OR_REORDER'),('version',3,'INCOMPATIBLE_VERSION')])
def test_source_and_identity_rejections_are_transactional(field,value,reason):
    r=reader();m=message();m[field]=value
    assert r.consume(m,now=NOW.timestamp())['reason']==reason and r.state['v']['sequence']==0


def test_wire_duplicate_keys_nan_and_commands_are_refused():
    r=reader();raw=json.dumps(message())
    for modified in [raw.replace('"version": 2','"version": 2, "version": 2'),raw.replace('"speed_mps": 2','"speed_mps": NaN'),'{"type":"ARM"}']:
        assert r.consume_json(modified,now=NOW.timestamp())['status']=='REFUSED'
    assert r.state['v']['sequence']==0


def test_replay_cannot_announce_new_completion_or_approval():
    r=reader();p=dict(state='REPLAY_FINISHED',completion_confirmed=True,recorded_state='COMPLETED')
    assert r.consume(message(typ='END_STATE',payload=p),now=NOW.timestamp())['reason']=='REPLAY_CANNOT_CONFIRM_LIVE_END'
    p['completion_confirmed']=False
    assert r.consume(message(typ='END_STATE',payload=p),now=NOW.timestamp())['status']=='ACCEPTED'
    assert r.snapshot(now=NOW.timestamp())['v']['completion_confirmed']is False


def test_v2_reordered_sample_and_stale_envelope_are_rejected():
    r=reader();assert r.consume(message(),now=NOW.timestamp())['status']=='ACCEPTED'
    p=dict(sample_t_s=.5)
    assert r.consume(message(2,payload=p),now=NOW.timestamp())['reason']=='SAMPLE_TIME_REORDER'
    assert r.consume(message(2),now=NOW.timestamp()+10)['reason']=='STALE_OR_FUTURE_MESSAGE'
    assert r.snapshot(now=NOW.timestamp()+10)['v']['stale']


def test_existing_pipeline_reconstructs_exact_source_execution_without_granting_authority(tmp_path):
    source=json.loads((PIPELINE/'pipeline.json').read_bytes())
    out=tmp_path/'replay';r=from_pipeline(PIPELINE,out);state=reconstruct(out)
    assert r['source_run_id']==source['run_id']and r['mission_id']==source['mission_id']
    assert set(state)=={'drone_01','drone_02','rover_01'}
    assert all(s['data_kind']=='OFFLINE_REPLAY'and s['source_data_kind']=='SIMULATED_ADAPTER'for s in state.values())
    assert all(s['completion_confirmed']is False and s['authorization']=='NOT_APPROVED'for s in state.values())
    assert 'DISARM_OBSERVED'in state['drone_01']['events']
    assert (out/'source-report.json').read_bytes()==(PIPELINE/'pipeline.json').read_bytes()


def test_authentic_recorded_export_keeps_missing_plan_and_missing_terminal_events_explicit(tmp_path):
    exports=ROOT/'multiagent/fixtures/fleet/recorded_copter_export'
    r=from_telemetry(exports,tmp_path/'replay',sysid=1,link_id='recorded-sysid-1',vehicle_class='ArduCopter')
    state=reconstruct(tmp_path/'replay')['copter_01']
    assert state['source_data_kind']=='RECORDED_SITL'and state['plan_id']is None
    assert state['recorded_end']['observed_final_armed']is True
    assert state['events']==[]and state['completion_confirmed']is False
    assert r['source_run_id'].startswith('evidence-')
    with pytest.raises(ValueError,match='SYSID'):
        from_telemetry(exports,tmp_path/'wrong',sysid=2,link_id='wrong',vehicle_class='ArduCopter')


def test_plan_tampering_is_detected_before_a_replay_exists(tmp_path):
    import shutil
    bundle=tmp_path/'source';shutil.copytree(PIPELINE,bundle)
    p=bundle/'mission/plans/drone_1.plan';p.chmod(0o644);p.write_bytes(p.read_bytes()+b' ')
    with pytest.raises(KeyError,match='checksum'):from_pipeline(bundle,tmp_path/'refused')
    assert not(tmp_path/'refused').exists()


@pytest.mark.parametrize('missing,reason',[('LAND_OBSERVED','END_SEQUENCE_UNCONFIRMED'),('DISARM_OBSERVED','END_SEQUENCE_UNCONFIRMED'),
    ('RESOURCES_CLOSED','RESOURCE_CLOSURE_UNCONFIRMED'),('START_OBSERVED','START_NOT_OBSERVED')])
def test_future_external_lifecycle_never_completes_without_contract_evidence(missing,reason):
    from datetime import timedelta
    r=reader();seq=0
    def send(typ,p):
        nonlocal seq
        seq+=1;m=message(seq,typ,p);m['data_kind']='RECORDED_SITL'
        return r.consume(m,now=NOW.timestamp())
    assert send('AUTHORIZATION_STATUS',dict(state='APPROVED',approval_id='external',source='SAFEFLIGHT',
        expires_at=(NOW+timedelta(seconds=60)).isoformat()))['status']=='ACCEPTED'
    for n,event in enumerate(['START_OBSERVED','LAND_OBSERVED','LANDED_OBSERVED','DISARM_OBSERVED','RESOURCES_CLOSED']):
        if event!=missing:assert send('EXECUTION_EVENT',dict(event=event,sample_t_s=n))['status']=='ACCEPTED'
    assert send('END_STATE',dict(state='COMPLETED',completion_confirmed=True))['reason']==reason


def test_monitoring_cannot_claim_completion_and_fixture_cannot_authorize_recorded_flight():
    r=reader()
    assert r.consume(message(typ='STATE',payload=dict(state='COMPLETED')),now=NOW.timestamp())['reason']=='MONITORING_CANNOT_CONFIRM_COMPLETION'
    from datetime import timedelta
    m=message(typ='AUTHORIZATION_STATUS',payload=dict(state='APPROVED',approval_id='fixture',source='TEST_FIXTURE',expires_at=(NOW+timedelta(seconds=60)).isoformat()))
    m['data_kind']='RECORDED_SITL'
    assert r.consume(m,now=NOW.timestamp())['reason']=='FIXTURE_IS_NOT_OPERATIONAL_AUTHORIZATION'


def test_complete_external_lifecycle_is_readable_but_never_grants_authority():
    from datetime import timedelta
    r=reader();seq=0
    def send(typ,p):
        nonlocal seq
        seq+=1;m=message(seq,typ,p);m['data_kind']='RECORDED_SITL'
        return r.consume(m,now=NOW.timestamp())
    assert send('AUTHORIZATION_STATUS',dict(state='APPROVED',approval_id='external',source='SAFEFLIGHT',
        expires_at=(NOW+timedelta(seconds=60)).isoformat()))['status']=='ACCEPTED'
    for n,event in enumerate(['START_OBSERVED','WAYPOINT_REACHED','RTL_OBSERVED','LANDED_OBSERVED','DISARM_OBSERVED','RESOURCES_CLOSED']):
        assert send('EXECUTION_EVENT',dict(event=event,sample_t_s=n))['status']=='ACCEPTED'
    end=send('END_STATE',dict(state='COMPLETED',completion_confirmed=True))
    assert end['status']=='ACCEPTED'and end['authority_granted']is False and end['commands_sent']==0
    assert r.snapshot(now=NOW.timestamp())['v']['resources_released']is True
    assert r.snapshot(now=NOW.timestamp()+70)['v']['authorization']=='EXPIRED'


def test_portable_json_schema_accepts_the_actual_producer_output(tmp_path):
    import jsonschema
    schema=json.loads((ROOT/'docs/contracts/fleet-exchange-v2.schema.json').read_bytes())
    jsonschema.Draft202012Validator.check_schema(schema)
    check=jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker())
    from_pipeline(PIPELINE,tmp_path/'replay')
    for line in(tmp_path/'replay/messages.jsonl').read_text().splitlines():check.validate(json.loads(line))
    check.validate(message())
    bad=message();bad['payload']['command']='ARM'
    with pytest.raises(jsonschema.ValidationError):check.validate(bad)


@pytest.mark.parametrize('failure',['CANCEL_REQUESTED','ERROR_OBSERVED','TIMEOUT','CONNECTION_LOST','RESOURCES_UNVERIFIED'])
def test_synthetic_external_failure_cannot_be_overwritten_as_completed(failure):
    from datetime import timedelta
    r=reader();seq=0
    def send(typ,p):
        nonlocal seq
        seq+=1;m=message(seq,typ,p);m['data_kind']='RECORDED_SITL'
        return r.consume(m,now=NOW.timestamp())
    assert send('AUTHORIZATION_STATUS',dict(state='APPROVED',approval_id='external',source='SAFEFLIGHT',
        expires_at=(NOW+timedelta(seconds=60)).isoformat()))['status']=='ACCEPTED'
    for n,event in enumerate(['START_OBSERVED','LAND_OBSERVED','LANDED_OBSERVED','DISARM_OBSERVED','RESOURCES_CLOSED',failure]):
        assert send('EXECUTION_EVENT',dict(event=event,sample_t_s=n))['status']=='ACCEPTED'
    receipt=send('END_STATE',dict(state='COMPLETED',completion_confirmed=True))
    assert receipt['status']=='REFUSED'and receipt['authority_granted']is False


def test_current_end_without_an_assigned_plan_is_never_confirmed():
    from datetime import timedelta
    binding={**B,'plan_hash':None,'plan_id':None};r=FleetReader('m','r',{'v':binding},version=2);seq=0
    def send(typ,payload):
        nonlocal seq
        seq+=1;m=envelope(mission_id='m',run_id='r',vehicle_id='v',binding=binding,plan_hash=None,sequence=seq,typ=typ,
            payload=payload,version=2,data_kind='RECORDED_SITL',sent_at=NOW.isoformat())
        return r.consume(m,now=NOW.timestamp())
    assert send('AUTHORIZATION_STATUS',dict(state='APPROVED',approval_id='external',source='SAFEFLIGHT',expires_at=(NOW+timedelta(seconds=60)).isoformat()))['status']=='ACCEPTED'
    for n,event in enumerate(['START_OBSERVED','LAND_OBSERVED','LANDED_OBSERVED','DISARM_OBSERVED','RESOURCES_CLOSED']):
        assert send('EXECUTION_EVENT',dict(event=event,sample_t_s=n))['status']=='ACCEPTED'
    assert send('END_STATE',dict(state='COMPLETED',completion_confirmed=True))['reason']=='MISSING_ASSIGNED_PLAN'


def test_delayed_disarm_does_not_overwrite_a_more_recent_armed_observation():
    r=reader();sample=message(payload=dict(sample_t_s=10,armed=True));sample['data_kind']='RECORDED_SITL'
    assert r.consume(sample,now=NOW.timestamp())['status']=='ACCEPTED'
    older=message(2,'EXECUTION_EVENT',dict(event='DISARM_OBSERVED',sample_t_s=5));older['data_kind']='RECORDED_SITL'
    assert r.consume(older,now=NOW.timestamp())['reason']=='ARMED_OBSERVATION_REORDER'
    assert r.state['v']['observed_armed']is True and r.state['v']['sequence']==1


def test_explicit_disconnected_sample_remains_disconnected():
    r=reader();m=message(payload=dict(sample_t_s=1,connected=False));m['data_kind']='RECORDED_SITL'
    assert r.consume(m,now=NOW.timestamp())['status']=='ACCEPTED'
    assert r.snapshot(now=NOW.timestamp())['v']['connected']is False


def test_fresh_envelope_cannot_hide_an_old_source_timestamp():
    from datetime import timedelta
    r=reader();m=message(payload=dict(sample_t_s=1,source_timestamp_utc=(NOW-timedelta(seconds=20)).isoformat()));m['data_kind']='RECORDED_SITL'
    assert r.consume(m,now=NOW.timestamp())['reason']=='STALE_OR_FUTURE_SOURCE_OBSERVATION'
    assert r.state['v']['sequence']==0
