"""With the shipped passive policy closed (False), every rover route that depends on it is refused before any
effect, while closing what is already open stays possible. Reads the real shipped value; everything external is
a fake (backend, Docker, precheck)."""
from datetime import datetime, timedelta, timezone
import time
import uuid

import pytest

from ros2_gazebo import simulation_lifecycle as life
from ros2_gazebo import rover_demo_target as d
from ros2_gazebo import rover_demo_control as control
from ros2_gazebo import rover_guid_timeout as guid
from tests.test_rover_passive_scope_start import scope_auth, setup, start
from tests.test_rover_demo_target import case, execute  # noqa: F401  (fixture)


def test_shipped_passive_policy_is_closed():
    assert life.PASSIVE_SCOPE_POLICY_ENABLED is False


@pytest.fixture
def closed_original(monkeypatch, tmp_path):
    ctx = setup(monkeypatch, tmp_path)
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', False)   # setup() forces True; restore shipped
    return ctx


def test_closed_policy_refuses_a_complete_valid_passive_start(closed_original):
    lockroot, sessions, claims, calls = closed_original
    p, s, digest, auth = scope_auth()
    r = start((p, s, digest, auth), auth)
    assert r['status'] == 'BLOCKED' and 'promotion gate is disabled' in r['message']
    assert calls == [] and not claims.exists() and not sessions.exists()
    assert not (lockroot / 'lifecycle.json').exists()


def test_closed_policy_still_lets_an_open_passive_session_stop(closed_original, monkeypatch):
    """Closing the gate never strands a session opened before: its same-session STOP is not gated."""
    lockroot, sessions, claims, calls = closed_original
    p, s, digest, auth = scope_auth()
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', True)
    assert start((p, s, digest, auth), auth)['status'] == 'SUCCESS'
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', False)
    r = life.run_lifecycle('stop', gui=False, profile='rover_only', passive_session_owner=s['session_id'])
    assert r['status'] == 'SUCCESS' and calls == ['start', 'stop']


@pytest.mark.parametrize('action', ['create', 'start', 'recreate'])
def test_closed_policy_refuses_demo_preparation(case, action, monkeypatch):
    calls, _ = case
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', False)   # the case fixture models a promoted True
    with pytest.raises(life.locks.VehicleBusy, match='True/False/False'):
        d.prepare(action)
    assert not any(x[0] in ('compose', 'start', 'stop', 'rm', 'exec') for x in calls)


def test_closed_policy_voids_a_demo_grant_prepared_while_open(case, monkeypatch):
    calls, _ = case
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', True)
    r = d.prepare('create')
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', False)
    calls.clear()
    result = execute(r)
    assert result['status'] == 'BLOCKED' and 'True/False/False' in result['message']
    assert not any(x[0] in ('compose', 'start', 'stop', 'rm', 'exec') for x in calls)
    assert not (life.locks.LOCK_ROOT / 'lifecycle.json').exists()


def test_closed_policy_refuses_demo_motion_and_parameter_fences(case, monkeypatch):
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', False)
    now = datetime.now(timezone.utc)
    scope = {'target': d.NAME, 'action': 'start', 'owner_id': str(uuid.uuid4()), 'operator_id': 'joelm',
             'host_boot_id': life.locks.process_identity()['boot_id'], 'issued_monotonic': time.monotonic(),
             'expires_at_utc': (now + timedelta(seconds=60)).isoformat(), 'snapshot': {'binding': {}, 'identity': {}},
             'control_contract': control.CONTRACT, 'parameter_contract': guid.CONTRACT}
    for call in (lambda: control.validate_live(scope, {}), lambda: guid.fence(scope, {})):
        with pytest.raises(life.locks.VehicleBusy, match='True/False/False'):
            call()
