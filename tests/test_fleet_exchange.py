"""Portable read-only fleet contract: identity, sequencing, stale data and authority isolation."""
import copy
from datetime import datetime,timezone,timedelta
import pytest
from mission_control.observation.safeflight.fleet_exchange import FleetReader,envelope

B={'drone_01':dict(sysid=1,link_id='link-1',plan_hash='a'*64),
   'drone_02':dict(sysid=2,link_id='link-2',plan_hash='b'*64)}
NOW=datetime.now(timezone.utc)


def message(seq=1,typ='STATE',payload=None,vehicle='drone_01'):
    return envelope(mission_id='m',run_id='r',vehicle_id=vehicle,binding=B[vehicle],plan_hash=B[vehicle]['plan_hash'],
                    sequence=seq,typ=typ,payload=payload or dict(state='MONITORING'),sent_at=NOW.isoformat())


def reader():return FleetReader('m','r',B)


def consume(r,m):return r.consume(m,now=NOW.timestamp())


def test_duplicates_are_idempotent_and_collision_rejected():
    r=reader();m=message();assert consume(r,m)['status']=='ACCEPTED'
    assert consume(r,m)['status']=='DUPLICATE'
    m['payload']['state']='OTHER';assert consume(r,m)['reason']=='MESSAGE_ID_COLLISION'
    assert r.state['drone_01']['sequence']==1


@pytest.mark.parametrize('field,value,reason', [('version',2,'INCOMPATIBLE_VERSION'),('sysid',2,'VEHICLE_LINK_MISMATCH'),
    ('link_id','link-2','VEHICLE_LINK_MISMATCH'),('plan_hash','c'*64,'PLAN_HASH_MISMATCH'),
    ('run_id','old','RUN_BINDING'),('sequence',3,'SEQUENCE_GAP_OR_REORDER'),('type','ARM','COMMAND_OR_TYPE_NOT_ALLOWED')])
def test_rejected_envelopes_never_mutate_display_or_authority(field,value,reason):
    r=reader();m=message();m[field]=value
    assert consume(r,m)['reason']==reason
    assert r.state['drone_01']['sequence']==0


def test_commands_cannot_hide_inside_payload():
    m=message();m['payload']['command']='TAKEOFF'
    assert consume(reader(),m)['reason']=='PAYLOAD_SCHEMA'


def test_stale_state_and_clock_are_explicit():
    r=reader();m=message();m['sent_at']=(NOW-timedelta(seconds=10)).isoformat()
    assert consume(r,m)['reason']=='STALE_OR_FUTURE_MESSAGE'
    m['sent_at']=NOW.isoformat();consume(r,m)
    assert r.snapshot(now=NOW.timestamp()+10)['drone_01']['stale']is True


def test_validation_cannot_grant_approval():
    r=reader();m=message(typ='VALIDATION_RESULT',payload=dict(status='VALIDATED',authorized_for_execution=False))
    result=consume(r,m)
    assert result['status']=='ACCEPTED'and result['authority_granted']is False
    assert r.state['drone_01']['authorization']=='NOT_APPROVED'
    m=message(2,'VALIDATION_RESULT',dict(status='VALIDATED',authorized_for_execution=True))
    assert consume(r,m)['reason']=='VALIDATION_IS_NOT_AUTHORITY'


def test_expired_and_revoked_approvals_are_not_reactivated():
    r=reader();p=dict(state='APPROVED',approval_id='ap',source='SAFEFLIGHT',expires_at=(NOW-timedelta(seconds=1)).isoformat())
    assert consume(r,message(typ='AUTHORIZATION_STATUS',payload=p))['reason']=='EXPIRED_OR_REVOKED_APPROVAL'
    assert consume(r,message(typ='REVOCATION',payload=dict(approval_id='ap',reason='operator')))['status']=='ACCEPTED'
    p['expires_at']=(NOW+timedelta(seconds=60)).isoformat()
    assert consume(r,message(2,'AUTHORIZATION_STATUS',p))['reason']=='EXPIRED_OR_REVOKED_APPROVAL'


def test_one_vehicle_loss_does_not_change_other_vehicle():
    r=reader();consume(r,message(typ='TELEMETRY',payload=dict(sample_t_s=1,speed_mps=2)))
    consume(r,message(typ='TELEMETRY',payload=dict(sample_t_s=1,speed_mps=3),vehicle='drone_02'))
    consume(r,message(2,'EXECUTION_EVENT',dict(event='CONNECTION_LOST',sample_t_s=2)))
    assert not r.state['drone_01']['connected']and r.state['drone_02']['connected']


def test_end_sequence_and_provenance_are_not_inferred_from_a_waypoint():
    r=reader();p=dict(state='COMPLETED_SIMULATED_ADAPTERS',completion_confirmed=True)
    assert consume(r,message(typ='END_STATE',payload=p))['status']=='REFUSED'
    for i,event in enumerate(('WAYPOINT_REACHED','LAND_OBSERVED','LANDED_OBSERVED','DISARM_OBSERVED'),1):
        assert consume(r,message(i,'EXECUTION_EVENT',dict(event=event,sample_t_s=i)))['status']=='ACCEPTED'
    assert consume(r,message(5,'END_STATE',p))['status']=='ACCEPTED'
    assert consume(r,message(6,'END_STATE',dict(state='COMPLETED',completion_confirmed=True)))['reason']=='SIMULATION_CANNOT_COMPLETE_REAL'
    m=message(6);m['data_kind']='RECORDED_SITL'
    assert consume(r,m)['reason']=='PROVENANCE_CHANGED'


@pytest.mark.parametrize('value',[-1,101,float('nan'),True])
def test_invalid_battery_does_not_become_measurement(value):
    assert consume(reader(),message(typ='TELEMETRY',payload=dict(sample_t_s=1,battery_percent=value)))['status']=='REFUSED'
