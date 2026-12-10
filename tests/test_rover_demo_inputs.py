"""Offline tests for the GUID_TIMEOUT START wiring (25/11/2026). No Docker, no ROS, no START."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ros2_gazebo import rover_demo_inputs as di
from ros2_gazebo.rover_control import RoverControlError

RUNTIME = Path('/home/joelm/TFG/rover_demo_evidence/20261124/runtime/22992775-acf4-4801-9532-7a5bcfc2b446')
BOOT = '8a38e130-4e32-47ca-957a-c44aac8b007a'


def test_demo_run_adds_only_the_loopback_profile_to_docker_exec(monkeypatch):
    calls = []
    monkeypatch.setattr(di.subprocess, 'run', lambda args, **kw: calls.append(args))
    di.demo_run(['docker', 'exec', '-i', 'cid', 'bash'])
    di.demo_run(['docker', 'stats', '--no-stream', 'cid'])
    assert calls[0] == ['docker', 'exec', *di.PROFILE_ENV, '-i', 'cid', 'bash']
    assert calls[1] == ['docker', 'stats', '--no-stream', 'cid']


def facts(**change):
    seen = {'status': {'received_monotonic': 10.0, 'armed': False, 'mode': 4, 'flying': False, 'vehicle_type': 1},
            'odometry': {'received_monotonic': 10.2, 'speed_mps': 0.001, 'frame_id': 'odom',
                         'child_frame_id': 'base_link'}}
    for key, value in change.items():
        stream, field = key.split('__')
        if value is None:
            seen.pop(stream)
        else:
            seen[stream][field] = value
    return json.dumps({'schema': 'tfg.rover.demo-live-facts/1', 'seen': seen, 'boot_id': BOOT})


def test_live_facts_use_the_older_sample_and_session():
    out = di.parse_live_facts(facts(), session_id='s', host_boot_id=BOOT)
    assert out['armed'] is False and out['speed_mps'] == 0.001 and out['observed_monotonic'] == 10.0
    assert out['session_id'] == 's'


@pytest.mark.parametrize('change', [{'status__x': None}, {'odometry__x': None}, {'status__vehicle_type': 2},
                                    {'odometry__frame_id': 'map'}, {'odometry__speed_mps': float('nan')}])
def test_live_facts_refuse_missing_or_foreign_samples(change):
    with pytest.raises(RoverControlError):
        di.parse_live_facts(facts(**change), session_id='s', host_boot_id=BOOT)


def test_live_facts_refuse_another_boot():
    with pytest.raises(RoverControlError):
        di.parse_live_facts(facts(), session_id='s', host_boot_id='other')


@pytest.mark.skipif(not (RUNTIME / 'launch.log').exists(), reason='recorded session absent')
def test_status_writer_from_a_real_recorded_launch_log():
    w = di.status_writer((RUNTIME / 'launch.log').read_text(errors='replace'), host_boot_id=BOOT)
    assert w['pid'] == 75 and w['process_start_ticks'] == '4016849' and w['session_id'] == 129
    assert w['transport_peer']['port'] == 20713 and w['domain'] == 87


def writer_line(**over):
    row = {'schema': 'tfg.xrce-writer/1', 'event': 'dds_writer', 'topic': di.STATUS_TOPIC, 'boot_id': BOOT,
           'domain': 87, 'transport_peer': {'generation_binding': 'SAME_PROXYCLIENT_REFERENCE'}, **over}
    return 'x TFG_XRCE_TRACE ' + json.dumps(row)


@pytest.mark.parametrize('text', ['', writer_line() + '\n' + writer_line(), writer_line(domain=0),
                                  writer_line(boot_id='old'), writer_line(transport_peer={})])
def test_status_writer_must_be_unique_current_and_generation_bound(text):
    with pytest.raises(RoverControlError):
        di.status_writer(text, host_boot_id=BOOT)


def transcript(value):
    reply = {'event': 'rpc_reply', 'values': {'GUID_TIMEOUT': value, 'ATC_ACCEL_MAX': 1.0}}
    return [{'action': 'read', 'returncode': 0, 'stdout': json.dumps({'event': 'header'}) + '\n' + json.dumps(reply)},
            {'action': 'set2', 'returncode': 0, 'stdout': ''},
            {'action': 'read', 'returncode': 2, 'stdout': ''}]


def test_last_read_values_ignores_failed_reads_and_writes():
    assert di.last_read_values(transcript(2.0))['GUID_TIMEOUT'] == 2.0


def test_last_read_values_requires_a_completed_read():
    with pytest.raises(RoverControlError):
        di.last_read_values([{'action': 'set2', 'returncode': 0, 'stdout': ''}])


def test_wait_ready_times_out_without_ready_mark(tmp_path):
    (tmp_path / 'launch.log').write_text(writer_line())
    t = iter(range(100))
    with pytest.raises(RoverControlError):
        di.wait_ready(tmp_path, deadline_s=3, clock=lambda: next(t), sleep=lambda s: None, host_boot_id=BOOT)


def test_wait_ready_returns_writer_after_ready(tmp_path):
    (tmp_path / 'launch.log').write_text(di.READY_MARK + '\n' + writer_line(pid=75))
    _, w = di.wait_ready(tmp_path, deadline_s=3, clock=lambda: 0, sleep=lambda s: None, host_boot_id=BOOT)
    assert w['pid'] == 75


def test_parameter_inputs_refuse_a_control_scope():
    from ros2_gazebo.rover_guid_timeout import CONTRACT
    from ros2_gazebo.rover_demo_control import CONTRACT as CONTROL
    with pytest.raises(RoverControlError):
        di.parameter_inputs({'parameter_contract': CONTRACT, 'control_contract': CONTROL}, {})


def test_read_execution_uses_parameter_fence_for_parameter_scope(monkeypatch):
    from ros2_gazebo import rover_demo_control as demo
    from ros2_gazebo import rover_guid_timeout as gt
    from ros2_gazebo.rover_guid_timeout import CONTRACT
    scope = {'parameter_contract': CONTRACT, 'owner_id': 'sid'}
    identity = {'container_boot_id': BOOT}
    monkeypatch.setattr(demo.target.life.locks, 'infrastructure_restriction',
                        lambda: {'owner_id': 'sid', 'scope': scope, 'runtime_identity': identity})
    seen = []
    monkeypatch.setattr(gt, 'fence', lambda s, i: seen.append((s, i)))
    monkeypatch.setattr(demo, 'validate_live', lambda *a: pytest.fail('control fence used for parameter scope'))
    import ros2_gazebo.reconciliation_environment as re_
    monkeypatch.setattr(re_, 'active_execution_identity', lambda v, b: {'ok': b})
    assert demo.read_execution('sid') == {'ok': BOOT} and seen == [(scope, identity)]


def test_read_execution_keeps_control_fence_for_control_scope(monkeypatch):
    from ros2_gazebo import rover_demo_control as demo
    scope = {'control_contract': demo.CONTRACT, 'owner_id': 'sid'}
    monkeypatch.setattr(demo.target.life.locks, 'infrastructure_restriction',
                        lambda: {'owner_id': 'sid', 'scope': scope, 'runtime_identity': {'container_boot_id': BOOT}})
    monkeypatch.setattr(demo, 'validate_live', lambda *a: (_ for _ in ()).throw(RoverControlError('control fence')))
    with pytest.raises(RoverControlError, match='control fence'):
        demo.read_execution('sid')


def test_run_lifecycle_forwards_trial_inputs_to_demo_execute(monkeypatch):
    from ros2_gazebo import simulation_lifecycle as life
    from ros2_gazebo import rover_demo_target as demo
    seen = {}
    monkeypatch.setattr(demo, 'execute', lambda a, s, d, **kw: seen.update(action=a, **kw) or {'status': 'X'})
    trial = {'declarations': {}, 'prepare_inputs': lambda *a: {}}
    out = life.run_lifecycle('start', gui=False, profile='rover_only', target_container=demo.NAME,
                             demo_scope={}, demo_authorization='A', demo_parameter_trial=trial)
    assert out == {'status': 'X'} and seen == {'action': 'start', 'trial': None, 'parameter_trial': trial}
    life.run_lifecycle('start', gui=False, profile='rover_only', target_container=demo.NAME,
                       demo_scope={}, demo_authorization='A')
    assert seen['trial'] is None and seen['parameter_trial'] is None


def test_bound_sources_include_the_new_input_provider():
    from ros2_gazebo import rover_demo_target as demo
    src = Path(demo.__file__).read_text()
    assert "'gazebo/ros2_gazebo/rover_demo_inputs.py'" in src and "'gazebo/ros2_gazebo/rover_demo_session.py'" in src


# ---------------------------------------------------------------- UNCONFIRMED close (25/11 incident)

def _unconfirmed(monkeypatch, tmp_path, *, running=False, alive=False, started='T1', control=False, result=None):
    from ros2_gazebo import rover_demo_target as t
    from ros2_gazebo.rover_guid_timeout import CONTRACT
    owner = '45127bdf-2e63-4a13-b2e4-b03ae2587e2a'
    lock = tmp_path / 'locks'; lock.mkdir()
    root = tmp_path / 'simulation_lifecycle' / owner; root.mkdir(parents=True)
    ident = {'engine_id': 'e', 'container_id': 'c', 'image_id': 'i', 'name': '/' + t.NAME, 'created_at': 'C',
             'state': {'Running': running, 'Pid': 1 if running else 0, 'Status': 'running' if running else 'exited',
                       'StartedAt': started}}
    scope = {'operator_id': 'joelm', 'host_boot_id': BOOT, 'parameter_contract': CONTRACT,
             'snapshot': {'identity': {**ident, 'state': {'StartedAt': 'T0'}}}}
    if control:
        scope['control_contract'] = {}
    lease = {'kind': 'SIMULATION_LIFECYCLE', 'target': t.NAME, 'owner_id': owner, 'state': 'UNCONFIRMED',
             'profile': 'rover_only', 'scope': scope, 'process': {'pid': 1, 'start_ticks': 1, 'boot_id': BOOT},
             'runtime_identity': {**ident, 'state': {**ident['state'], 'StartedAt': 'T1'}}, 'reason': 'RoverControlError'}
    for path in (lock / 'lifecycle.json', root / 'operation.json'):
        path.write_text(json.dumps(lease))
    evidence = tmp_path / 'evidence'; (evidence / 'host-transcripts' / owner).mkdir(parents=True)
    if result is not None:
        (evidence / 'host-transcripts' / owner / 'guid-timeout-result.json').write_text(json.dumps(result))
    monkeypatch.setattr(t.life.locks, 'LOCK_ROOT', lock)
    monkeypatch.setattr(t, 'EVIDENCE', evidence)
    monkeypatch.setattr(t.life.locks, 'process_identity', lambda pid=None: {'pid': 9, 'start_ticks': 9, 'boot_id': BOOT})
    monkeypatch.setattr(t.life.locks, 'identity_alive', lambda i: alive)
    monkeypatch.setattr(t.life.locks, 'restriction', lambda v=None: None)
    monkeypatch.setattr(t.life.locks, 'sequence_restriction', lambda: None)
    monkeypatch.setattr(t, 'policies', lambda: None)
    monkeypatch.setattr(t, 'metadata', lambda: ident)
    from contextlib import nullcontext
    monkeypatch.setattr(t.prep, '_mutexes', lambda: nullcontext())
    return t, owner, lock


def test_unconfirmed_close_releases_after_verified_stop_with_exact_grant(monkeypatch, tmp_path):
    t, owner, lock = _unconfirmed(monkeypatch, tmp_path)
    grant = t.inspect_unconfirmed_close(owner)['required_authorization']
    assert grant.startswith('AUTHORIZE_ROVER_DEMO_CLOSE_UNCONFIRMED joelm ')
    with pytest.raises(t.life.locks.VehicleBusy):
        t.close_unconfirmed(owner, grant[:-1] + '0')
    assert (lock / 'lifecycle.json').exists()
    out = t.close_unconfirmed(owner, grant)
    assert out['status'] == 'CLOSED_AFTER_UNCONFIRMED' and not (lock / 'lifecycle.json').exists()
    pointer = json.loads((t.EVIDENCE / 'last-close.json').read_text())
    assert pointer['owner_id'] == owner and pointer['outcome'] == 'CLOSED_AFTER_UNCONFIRMED'


@pytest.mark.parametrize('kw', [{'running': True}, {'alive': True}, {'started': 'T2'}, {'control': True},
                                {'result': {'restored': False, 'status': 'RESTORATION_UNVERIFIED'}}])
def test_unconfirmed_close_refuses_any_uncertainty(monkeypatch, tmp_path, kw):
    t, owner, lock = _unconfirmed(monkeypatch, tmp_path, **kw)
    with pytest.raises(t.life.locks.VehicleBusy):
        t.inspect_unconfirmed_close(owner)
    assert (lock / 'lifecycle.json').exists()


def test_unconfirmed_close_accepts_a_verified_restoration(monkeypatch, tmp_path):
    t, owner, _ = _unconfirmed(monkeypatch, tmp_path, result={'restored': True, 'status': 'VERIFIED_TEMPORARY_CHANGE'})
    assert t.inspect_unconfirmed_close(owner)['facts']['parameter']['result_sha256']


def test_profile_env_includes_writable_ros_log_dir():
    assert 'ROS_LOG_DIR=' + di.EXEC_ROS_LOG_DIR in di.PROFILE_ENV and di.EXEC_ROS_LOG_DIR.startswith('/tmp/')


def test_failed_read_only_preparation_closes_cleanly_without_writes(monkeypatch, tmp_path):
    """25/11 incident: prepare_inputs raised before any write and left the lease UNCONFIRMED. Now the verified STOP
    path runs, parameter-result says NOT_STARTED and the lease is released only after STOP is confirmed."""
    from ros2_gazebo import rover_demo_target as t
    from ros2_gazebo.rover_guid_timeout import CONTRACT, declarations
    from contextlib import nullcontext
    lock = tmp_path / 'locks'; lock.mkdir()
    monkeypatch.setattr(t.life.locks, 'LOCK_ROOT', lock)
    monkeypatch.setattr(t, 'EVIDENCE', tmp_path / 'evidence'); (tmp_path / 'evidence').mkdir()
    ident = lambda running, started: {'engine_id': 'e', 'container_id': 'c', 'image_id': t.IMAGE, 'name': '/' + t.NAME,
                                      'created_at': 'C', 'configuration_sha256': 'x', 'container_boot_id': BOOT,
                                      'state': {'Running': running, 'Pid': 5 if running else 0, 'StartedAt': started}}
    scope = {'schema': 'tfg.rover-demo-lifecycle/1', 'action': 'start', 'target': t.NAME, 'operator_id': 'joelm',
             'owner_id': '11111111-2222-4333-8444-555555555555', 'host_boot_id': BOOT, 'issued_monotonic': t.time.monotonic(),
             'expires_at_utc': '2999-01-01T00:00:00+00:00', 'protected_state_sha256': 'p', 'max_duration_s': 300,
             'movement_authorized': False, 'diagnostic_sha256': 'd', 'parameter_contract': dict(CONTRACT),
             'snapshot': {'identity': ident(False, 'T0')}}
    states = iter([ident(True, 'T1'), ident(True, 'T1'), ident(False, 'T1')])
    calls = []
    monkeypatch.setattr(t, 'authorization', lambda s: 'GRANT')
    monkeypatch.setattr(t.life.locks, 'process_identity', lambda pid=None: {'pid': 1, 'start_ticks': 1, 'boot_id': BOOT})
    monkeypatch.setattr(t.prep, '_mutexes', lambda: nullcontext())
    monkeypatch.setattr(t.prep, '_admission', lambda: 'p')
    monkeypatch.setattr(t, 'snapshot', lambda a: scope['snapshot'])
    monkeypatch.setattr(t, 'FOLDER', tmp_path)
    (tmp_path / 'diagnostic-selection.json').write_text('{"artifacts_sha256":{}}')
    import hashlib
    scope['diagnostic_sha256'] = hashlib.sha256(b'{"artifacts_sha256":{}}').hexdigest()
    monkeypatch.setattr(t, 'cli', lambda args, timeout=None: calls.append(args[0]) or '')
    monkeypatch.setattr(t, 'metadata', lambda expected_image=None: next(states))
    monkeypatch.setattr(t, 'passive_payload', lambda o, diagnostic=False, **kw: 'true')
    monkeypatch.setattr(t, 'policies', lambda: None)
    monkeypatch.setattr(t.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(wait=lambda timeout=None: 0))
    import ros2_gazebo.rover_control as rcmod
    monkeypatch.setattr(rcmod, 'synchronous_deadline', lambda s: nullcontext())

    def failing(scope_, observed):
        raise RoverControlError('collector failed before any write')
    (lock.parent / 'simulation_lifecycle').mkdir()
    out = t.execute('start', scope, 'GRANT', parameter_trial={'declarations': declarations(scope), 'prepare_inputs': failing})
    root = lock.parent / 'simulation_lifecycle' / scope['owner_id']
    result = json.loads((root / 'parameter-result.json').read_text())
    assert out['status'] == 'CLOSED_INCOMPLETE' and calls == ['start', 'stop']
    assert result['status'] == 'NOT_STARTED' and result['parameter_writes'] is False
    assert json.loads((root / 'operation.json').read_text())['state'] == 'FINISHED'
    assert not (lock / 'lifecycle.json').exists()
    assert json.loads((tmp_path / 'evidence/last-close.json').read_text())['owner_id'] == scope['owner_id']


# ---------------------------------------------------------------- offline end-to-end of prepare_inputs (25/11)

REAL_45127 = Path('/home/joelm/TFG/rover_demo_evidence/20261124/runtime/45127bdf-2e63-4a13-b2e4-b03ae2587e2a')
MEASURED = Path(__file__).resolve().parents[1] / 'evaluation/rover_status_discovery_start_20261124T223146Z/functional-result.json'


@pytest.mark.skipif(not (REAL_45127 / 'launch.log').exists() or not MEASURED.exists(), reason='recorded evidence absent')
@pytest.mark.parametrize('readback,verified', [(2.0, True), (3.0, None)])
def test_parameter_inputs_flow_with_recorded_launch_and_measured_timing(monkeypatch, tmp_path, readback, verified):
    """Real launch.log of 45127bdf (writer) + measured VIABLE timing; collectors replaced only at the docker
    boundary. Checks every docker exec carries the profile + ROS_LOG_DIR and that verify_limits uses the real
    rover_autopilot_failsafe.assess on the correlated readback."""
    from ros2_gazebo import rover_demo_target as t, rover_first_navigation as nav, rover_guid_timeout as gt
    from ros2_gazebo.rover_guid_timeout import CONTRACT
    import ros2_gazebo.reconciliation_environment as re_
    sid = '45127bdf-2e63-4a13-b2e4-b03ae2587e2a'
    evidence = tmp_path / 'evidence'
    (evidence / 'runtime').mkdir(parents=True)
    (evidence / 'runtime' / sid).symlink_to(REAL_45127)
    monkeypatch.setattr(t, 'EVIDENCE', evidence)
    # host-transcripts must be private/host-owned: create as the store expects
    store_parent = evidence / 'host-transcripts'
    monkeypatch.setattr(gt.EvidenceStore, 'directory', _tmp_directory(tmp_path / 'store'))
    env = {'persistent_identity': {'container_id': 'c'}, 'container_boot_id': BOOT}
    monkeypatch.setattr(re_, 'active_execution_identity', lambda v, b: env)
    timing = json.loads(MEASURED.read_text())['measured_timing']['timing']
    from ros2_gazebo.rover_demo_control import LIMITS
    timing = {**timing, 'limits': LIMITS}
    monkeypatch.setattr(nav, 'cadence_from_metrics', lambda m, **k: {'lifecycle_id': sid, 'rtf': 0.66})
    monkeypatch.setattr(nav, 'control_timing', lambda c, **k: timing)
    seen = []

    def binding_collect(cid, **kw):
        seen.append(kw['run'])
        return {'status': 'ACCREDITED_FOR_SESSION', 'evidence': {'e': 1}, 'reason': None, 'host_window': {}}
    scope = {'parameter_contract': dict(CONTRACT), 'owner_id': sid, 'host_boot_id': BOOT, 'operator_id': 'joelm'}
    out = di.parameter_inputs(scope, {'container_id': 'c', 'container_boot_id': BOOT}, ready_s=1,
                              binding_collect=binding_collect,
                              metrics_collect=lambda cid, **kw: ({}, {'summary': 1}, {'binding': 1}))
    assert seen == [di.demo_run] and out['writer']['topic'] == di.STATUS_TOPIC and out['writer']['pid'] == 75
    values = {'MAV_SYSID': 3, 'DDS_USE_NS': 1, 'GUID_TIMEOUT': readback, 'ATC_ACCEL_MAX': 1.0, 'ATC_DECEL_MAX': 0.0,
              'FS_GCS_ENABLE': 0, 'FS_ACTION': 2, 'FS_CRASH_CHECK': 0}
    reply = json.dumps({'event': 'rpc_reply', 'values': values})
    with gt.EvidenceStore(scope).directory() as fd:
        gt.EvidenceStore.write_at(fd, 'guid-timeout-transcript.json', [{'action': 'read', 'returncode': 0, 'stdout': reply}])
    if verified is None:
        with pytest.raises(RoverControlError):
            out['verify_limits']()
    else:
        assert out['verify_limits']() is True
        with gt.EvidenceStore(scope).directory() as fd:
            record = gt.EvidenceStore.read(fd, di.INPUTS_FILE)
        assert record['assessment_with_guid_timeout_2']['status'] == 'VERIFIED_WITHIN_ENVELOPE'


def _tmp_directory(path):
    from contextlib import contextmanager
    import os

    @contextmanager
    def directory(self):
        path.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            yield fd
        finally:
            os.close(fd)
    return directory


def test_every_collector_exec_gets_profile_and_log_dir(monkeypatch):
    """motion binding, metrics and live facts all go through demo_run; record their argv offline."""
    from ros2_gazebo import rover_motion_binding as mb
    calls = []
    monkeypatch.setattr(di.subprocess, 'run', lambda args, **kw: calls.append(args) or SimpleNamespace(
        returncode=1, stdout='', stderr='offline'))
    env = {'persistent_identity': {'container_id': 'c'}, 'container_boot_id': BOOT}
    mb.collect('c', lifecycle_id='x', environment_execution=env, host_boot_id=BOOT, run=di.demo_run,
               fence=lambda e: None, session_fence=lambda *a: None, samples=3)
    with pytest.raises(RoverControlError):
        di.live_facts_reader('c', session_id='s', host_boot_id=BOOT)()
    execs = [c for c in calls if c[:2] == ['docker', 'exec']]
    assert len(execs) == 2 and all('ROS_LOG_DIR=' + di.EXEC_ROS_LOG_DIR in c for c in execs)
