"""PASSIVE_SCOPE_POLICY_ENABLED=True opens no operation by itself.

Security tests, independent of the shipped value: the policy is forced to True here, and every rover entry point
must still refuse without an exact, fresh, scope-bound, single-use session (no backend call, no Docker effect,
no session record). All backends, Docker and protected state are fakes.
"""
from datetime import datetime, timedelta, timezone
import json
import time
import uuid

import pytest

from ros2_gazebo import simulation_lifecycle as life
from ros2_gazebo import rover_passive_scope as passive
from ros2_gazebo import rover_demo_target as d
from ros2_gazebo import rover_demo_control as control
from ros2_gazebo import rover_guid_timeout as guid
from ros2_gazebo.rover_control import RoverControlError
from tests.test_rover_passive_scope_start import precheck, scope_auth, setup, start
from tests.test_rover_demo_target import case, execute  # noqa: F401  (fixture)


@pytest.fixture
def passive_true(monkeypatch, tmp_path):
    lockroot, sessions, claims, calls = setup(monkeypatch, tmp_path)
    assert life.PASSIVE_SCOPE_POLICY_ENABLED is True
    return lockroot, sessions, claims, calls


def _nothing_happened(ctx):
    lockroot, sessions, claims, calls = ctx
    assert calls == []
    assert not claims.exists() or not any(claims.iterdir())
    assert not sessions.exists() or not any(sessions.iterdir())
    assert not (lockroot / 'lifecycle.json').exists()


# --- original lifecycle route (rover_only on the original container) -------------------------------------------

@pytest.mark.parametrize('missing', ['all', 'scope', 'sha256', 'authorization'])
def test_policy_true_without_complete_session_arguments_is_refused(passive_true, missing):
    p, s, digest, auth = scope_auth()
    kwargs = {'passive_scope': s, 'passive_scope_sha256': digest, 'passive_authorization': auth}
    if missing == 'all':
        kwargs = {}
    else:
        kwargs[{'scope': 'passive_scope', 'sha256': 'passive_scope_sha256',
                'authorization': 'passive_authorization'}[missing]] = None
    r = life.run_lifecycle('start', gui=False, profile='rover_only', **kwargs)
    assert r['status'] == 'BLOCKED' and 'required' in r['message']
    _nothing_happened(passive_true)


def test_policy_true_declaration_is_bound_to_its_own_scope(passive_true):
    """A valid declaration for one scope never opens another one (scope binding)."""
    _, s1, d1, a1 = scope_auth()
    _, s2, d2, a2 = scope_auth()
    assert d1 != d2
    for scope, digest, auth in ((s1, d1, a2), (s2, d2, a1), (s1, d2, a2), (s2, d1, a1)):
        r = life.run_lifecycle('start', gui=False, profile='rover_only', passive_scope=scope,
                               passive_scope_sha256=digest, passive_authorization=auth)
        assert r['status'] == 'BLOCKED'
    _nothing_happened(passive_true)


@pytest.mark.parametrize('change', ['other_operator', 'paraphrased', 'other_prefix'])
def test_policy_true_requires_the_exact_operator_declaration(passive_true, change):
    _, s, digest, auth = scope_auth()
    bad = {'other_operator': passive.authorization_text('uid:1001', digest),
           'paraphrased': auth.lower(),
           'other_prefix': auth.replace(passive.AUTHORIZATION_PREFIX, 'AUTHORIZE_ROVER_DEMO_START')}[change]
    assert bad != auth
    r = start((None, s, digest, None), bad)
    assert r['status'] == 'BLOCKED'
    _nothing_happened(passive_true)


def test_policy_true_expired_scope_is_refused(passive_true):
    """Expiration: a scope declared more than MAX_SCOPE_AGE_S ago is refused even with a fresh precheck."""
    old = datetime.now(timezone.utc) - timedelta(seconds=passive.MAX_SCOPE_AGE_S + 5)
    _, s, digest, auth = scope_auth(old)
    r = start((None, s, digest, None), auth)
    assert r['status'] == 'BLOCKED' and 'SCOPE_EXPIRED_OR_STALE' in r['message']
    _nothing_happened(passive_true)


def test_policy_true_scope_from_another_host_boot_is_refused(passive_true, monkeypatch):
    _, s, digest, auth = scope_auth()
    monkeypatch.setattr(life.locks, 'process_identity', lambda: {'pid': 1, 'start_ticks': 1, 'boot_id': 'host-boot-2'})
    r = start((None, s, digest, None), auth)
    assert r['status'] == 'BLOCKED' and 'HOST_BOOT_MISMATCH' in r['message']
    _nothing_happened(passive_true)


def test_policy_true_authorization_is_single_use_even_after_a_clean_close(passive_true):
    """Reuse: after its START and same-session STOP, the same scope and declaration open nothing again."""
    lockroot, sessions, claims, calls = passive_true
    p, s, digest, auth = scope_auth()
    assert start((p, s, digest, auth), auth)['status'] == 'SUCCESS'
    assert life.run_lifecycle('stop', gui=False, profile='rover_only',
                              passive_session_owner=s['session_id'])['status'] == 'SUCCESS'
    assert calls == ['start', 'stop']
    replay = start((p, s, digest, auth), auth)
    assert replay['status'] == 'BLOCKED' and calls == ['start', 'stop']
    assert 'no replay' in replay['message']
    again = life.run_lifecycle('stop', gui=False, profile='rover_only', passive_session_owner=s['session_id'])
    assert again['status'] == 'BLOCKED' and calls == ['start', 'stop']


@pytest.mark.parametrize('profile,action,reason', [
    ('two_drones_rover', 'start', 'only apply to protected rover_only'),
    ('two_drones', 'start', 'only apply to protected rover_only'),
    ('rover_only', 'restart', 'restart is not admitted'),
    ('rover_only', 'stop', 'does not accept a new scope')])
def test_policy_true_passive_scope_is_bound_to_rover_only_start(passive_true, profile, action, reason):
    _, s, digest, auth = scope_auth()
    r = life.run_lifecycle(action, gui=False, profile=profile, passive_scope=s,
                           passive_scope_sha256=digest, passive_authorization=auth)
    assert r['status'] == 'BLOCKED' and reason in r['message'], r
    _nothing_happened(passive_true)


def test_policy_true_stop_without_or_with_foreign_owner_is_refused(passive_true):
    for owner in (None, '', str(uuid.uuid4())):
        r = life.run_lifecycle('stop', gui=False, profile='rover_only', passive_session_owner=owner)
        assert r['status'] == 'BLOCKED'
    _nothing_happened(passive_true)


def test_policy_true_scope_never_carries_movement(passive_true):
    _, s, digest, auth = scope_auth()
    assert s['single_use'] is True
    assert not set(passive.PROHIBITED_OPERATIONS) & set(s['allowed_operations'])
    for op in ('ARM', 'GUIDED', 'CMD_VEL', 'MOVE', 'ACTIVATE_POLICY'):
        mutated = json.loads(json.dumps(s))
        mutated['allowed_operations'].append(op)
        r = life.run_lifecycle('start', gui=False, profile='rover_only', passive_scope=mutated,
                               passive_scope_sha256=passive.scope_sha256(mutated),
                               passive_authorization=passive.authorization_text(s['operator_id'],
                                                                                passive.scope_sha256(mutated)))
        assert r['status'] == 'BLOCKED'
    _nothing_happened(passive_true)


# --- isolated demo route (tfg-rover-demo container) ---------------------------------------------------------------

@pytest.fixture
def demo_true(case, monkeypatch):
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', True)
    return case


def _no_docker_effect(calls):
    assert not any(x[0] in ('compose', 'start', 'stop', 'rm', 'exec') for x in calls)
    assert not (life.locks.LOCK_ROOT / 'lifecycle.json').exists()


@pytest.mark.parametrize('action', ['create', 'start', 'stop', 'recreate'])
def test_policy_true_demo_without_scope_or_declaration_is_refused(demo_true, action):
    calls, _ = demo_true
    for scope, decl in ((None, None), ({}, None), (None, 'AUTHORIZE_ROVER_DEMO_START joelm x')):
        r = life.run_lifecycle(action, gui=False, profile='rover_only', target_container=d.NAME,
                               demo_scope=scope, demo_authorization=decl)
        assert r['status'] == 'BLOCKED'
    _no_docker_effect(calls)


def test_policy_true_demo_declaration_is_bound_to_action_and_scope(demo_true):
    calls, _ = demo_true
    create, start_ = d.prepare('create'), d.prepare('start')
    calls.clear()
    for scope, decl in ((start_['scope'], create['required_authorization']),
                        (create['scope'], start_['required_authorization'])):
        r = life.run_lifecycle(scope['action'], gui=False, profile='rover_only', target_container=d.NAME,
                               demo_scope=scope, demo_authorization=decl)
        assert r['status'] == 'BLOCKED' and 'Exact demo authorization required' in r['message']
    # a create scope relabelled as start keeps a create declaration and is refused
    relabelled = dict(create['scope'], action='start')
    r = life.run_lifecycle('start', gui=False, profile='rover_only', target_container=d.NAME,
                           demo_scope=relabelled, demo_authorization=create['required_authorization'])
    assert r['status'] == 'BLOCKED'
    _no_docker_effect(calls)


@pytest.mark.parametrize('clock', ['monotonic', 'wall'])
def test_policy_true_demo_expired_declaration_is_refused(demo_true, clock):
    calls, _ = demo_true
    r = d.prepare('create')
    if clock == 'monotonic':
        r['scope']['issued_monotonic'] = time.monotonic() - d.TTL - 1
    else:
        r['scope']['expires_at_utc'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    r['required_authorization'] = d.authorization(r['scope'])   # re-declared for the altered scope: still expired
    calls.clear()
    result = execute(r)
    assert result['status'] == 'BLOCKED' and 'expired' in result['message']
    _no_docker_effect(calls)


def test_policy_true_demo_declaration_from_another_host_boot_is_refused(demo_true, monkeypatch):
    calls, _ = demo_true
    r = d.prepare('create')
    calls.clear()
    real = life.locks.process_identity()
    monkeypatch.setattr(life.locks, 'process_identity', lambda: dict(real, boot_id='another-boot'))
    result = execute(r)
    assert result['status'] == 'BLOCKED'
    _no_docker_effect(calls)


def test_policy_true_demo_declaration_is_single_use(demo_true):
    calls, _ = demo_true
    r = d.prepare('create')
    assert execute(r)['status'] == 'CREATED'
    compose = sum(x[0] == 'compose' for x in calls)
    replay = execute(r)
    assert replay['status'] == 'BLOCKED' and replay['success'] is False, replay
    # remove the create-only precondition (new evidence folder): the one-shot owner claim still refuses the replay
    import shutil
    shutil.rmtree(d.EVIDENCE)
    claimed = execute(r)
    assert claimed['status'] == 'BLOCKED' and 'exists' in claimed['message'], claimed
    assert sum(x[0] == 'compose' for x in calls) == compose == 1


def test_policy_true_demo_motion_and_parameter_fences_require_an_open_session(demo_true, monkeypatch):
    """No lifecycle lease (no open demo session): motion and GUID_TIMEOUT fences refuse with the policy True."""
    monkeypatch.setattr(d, 'files', lambda: {'proposal_sha256': 'fixed', 'sources': {}})
    now = datetime.now(timezone.utc)
    scope = {'target': d.NAME, 'action': 'start', 'owner_id': str(uuid.uuid4()), 'operator_id': 'joelm',
             'host_boot_id': life.locks.process_identity()['boot_id'], 'issued_monotonic': time.monotonic(),
             'expires_at_utc': (now + timedelta(seconds=60)).isoformat(),
             'snapshot': {'binding': d.files(), 'identity': {}},
             'control_contract': control.CONTRACT, 'parameter_contract': guid.CONTRACT}
    identity = {'name': '/' + d.NAME, 'image_id': d.IMAGE, 'state': {'Running': True, 'Pid': 7}}
    assert life.locks.infrastructure_restriction() is None
    with pytest.raises(RoverControlError, match='Missing, closed, foreign or different-process demo reservation'):
        control.validate_live(scope, identity)
    with pytest.raises((RoverControlError, life.locks.VehicleBusy), match='Missing exact parameter lifecycle lease'):
        guid.fence(scope, identity)


def test_policy_true_demo_grant_is_void_once_the_live_container_state_changes(demo_true):
    """Defense in depth, independent of the one-shot claim: a demo START grant binds the full live Docker state it
    was prepared on, so any later change of that state (e.g. the start/stop its own use produces) voids it."""
    calls, identity = demo_true
    r = d.prepare('start')
    calls.clear()
    identity['state'] = dict(identity['state'], StartedAt='2026-11-28T10:00:00Z', FinishedAt='2026-11-28T10:04:00Z')
    result = execute(r)
    assert result['status'] == 'BLOCKED' and 'Demo identity/configuration changed' in result['message'], result
    _no_docker_effect(calls)
    assert not (life.locks.LOCK_ROOT.parent / 'simulation_lifecycle' / r['scope']['owner_id']).exists()
