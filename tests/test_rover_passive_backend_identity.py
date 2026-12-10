"""Lease-to-backend identity transport; subprocess effects are captured, never run."""
import json
from types import SimpleNamespace

import pytest
from ros2_gazebo import simulation_lifecycle as life
from tests.test_rover_session_process_revision import OWNER, BOOT, EXECUTION


@pytest.mark.parametrize('action', ['start', 'stop'])
def test_backend_transports_exact_lease_execution_and_strips_inherited_modes(tmp_path, monkeypatch, action):
    from ros2_gazebo import reconciliation_environment as environment
    life.locks.LOCK_ROOT.mkdir(parents=True)
    lease = {'profile': 'rover_only', 'owner_id': OWNER, 'environment_execution': EXECUTION}
    lease.update({'passive_session_id': OWNER} if action == 'start' else {'closing_passive_session': {'session_id': OWNER}})
    (life.locks.LOCK_ROOT/'lifecycle.json').write_text(json.dumps(lease))
    observed = {**EXECUTION['persistent_identity'], 'status': 'ACTIVE', 'state': 'running'}
    monkeypatch.setattr(environment, 'inspect_environment', lambda: observed)
    for key in ('TFG_DIAGNOSTIC_AGENT', 'TFG_DIAGNOSTIC_CLOSE_BOOT_ID', 'TFG_PASSIVE_SESSION_INIT_TICKS'):
        monkeypatch.setenv(key, 'inherited-untrusted-value')
    captured = []
    def run(args, **kwargs):
        captured.append(kwargs['env'])
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(life.subprocess, 'run', run)
    assert life._backend(action, False, 123, {'pid': 456}, tmp_path/'backend.log') == 0
    assert len(captured) == 1
    env = captured[0]
    assert env['TFG_PASSIVE_SESSION_ID'] == OWNER
    assert env['TFG_PASSIVE_SESSION_BOOT_ID'] == BOOT
    assert json.loads(env['TFG_PASSIVE_SESSION_EXECUTION']) == EXECUTION
    assert not set(env) & {'TFG_DIAGNOSTIC_AGENT', 'TFG_DIAGNOSTIC_CLOSE_BOOT_ID', 'TFG_PASSIVE_SESSION_INIT_TICKS'}
    if action == 'start':
        context = json.loads(env['TFG_SIM_START_CONTEXT'])
        assert context['lifecycle_id'] == OWNER and context['environment'] == EXECUTION['persistent_identity']


@pytest.mark.parametrize('value', [None, '{}', '{"container_boot_id":"other"}'])
def test_verifier_rejects_missing_or_changed_execution_before_descriptor_or_backend(tmp_path, monkeypatch, value):
    life.locks.LOCK_ROOT.mkdir(parents=True)
    lease = {'profile': 'rover_only', 'passive_session_id': OWNER, 'environment_execution': EXECUTION}
    (life.locks.LOCK_ROOT/'lifecycle.json').write_text(json.dumps(lease))
    for key in tuple(life.os.environ):
        if key.startswith(('TFG_DIAGNOSTIC_', 'TFG_PASSIVE_')):
            monkeypatch.delenv(key)
    monkeypatch.setenv('TFG_LIFECYCLE_PROCESS', '{}')
    monkeypatch.setenv('TFG_SIM_PROFILE', 'rover_only')
    monkeypatch.setenv('TFG_PASSIVE_SESSION_ID', OWNER)
    monkeypatch.setenv('TFG_PASSIVE_SESSION_BOOT_ID', BOOT)
    if value is not None:
        monkeypatch.setenv('TFG_PASSIVE_SESSION_EXECUTION', value)
    with pytest.raises(life.locks.VehicleBusy, match='exact container execution mismatch'):
        life.verify_backend()
