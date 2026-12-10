"""Offline tests of the combined one-metre START wiring (GUID_TIMEOUT held at 2 + socket admission). No Docker/ROS."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ros2_gazebo import rover_demo_inputs as di
from ros2_gazebo import rover_guid_timeout as gt
from ros2_gazebo.rover_control import RoverControlError

BOOT = '8a38e130-4e32-47ca-957a-c44aac8b007a'
ENV = {'persistent_identity': {'container_id': 'c'}, 'container_boot_id': BOOT}
REC = Path('/home/joelm/TFG/rover_demo_evidence/20261124/runtime/22992775-acf4-4801-9532-7a5bcfc2b446')
SID = '22992775-acf4-4801-9532-7a5bcfc2b446'


def combined_scope():
    from ros2_gazebo.rover_demo_control import CONTRACT as CONTROL
    from ros2_gazebo import rover_demo_target as t
    return {'schema': 'tfg.rover-demo-lifecycle/1', 'action': 'start', 'target': t.NAME, 'operator_id': 'joelm',
            'owner_id': SID, 'host_boot_id': BOOT, 'diagnostic_sha256': 'd', 'control_contract': CONTROL,
            'parameter_contract': dict(gt.CONTRACT)}


def test_guid_grants_of_parameter_and_combined_scopes_never_coincide():
    combined = combined_scope()
    param = {k: v for k, v in combined.items() if k != 'control_contract'}
    assert gt.declarations(combined) != gt.declarations(param)
    with pytest.raises(RoverControlError):
        gt.declarations({k: v for k, v in combined.items() if k != 'diagnostic_sha256'})


class FakeTransport:
    def __init__(self, values, fail=()):
        self.values, self.fail, self.calls = list(values), set(fail), []

    def _do(self, action):
        self.calls.append(action)
        if action in self.fail:
            raise RoverControlError('fake ' + action)
        return self.values.pop(0) if action == 'read' else None

    def read(self): return self._do('read')
    def set2(self): return self._do('set2')
    def restore3(self): return self._do('restore3')


@pytest.fixture
def held_env(monkeypatch, tmp_path):
    scope = combined_scope()
    monkeypatch.setattr(gt, 'fence', lambda s, i: None)
    monkeypatch.setattr(gt, 'active_execution_identity', lambda v, b: ENV)
    store = tmp_path / 'store'; store.mkdir(mode=0o700)
    from contextlib import contextmanager
    import os

    @contextmanager
    def directory(self):
        fd = os.open(store, os.O_RDONLY | os.O_DIRECTORY)
        try:
            yield fd
        finally:
            os.close(fd)
    monkeypatch.setattr(gt.EvidenceStore, 'directory', directory)
    holder = {}

    def make(values, fail=()):
        holder['t'] = FakeTransport(values, fail)
        monkeypatch.setattr(gt, '_NativeTransport', lambda *a: holder['t'])
        return holder['t']
    live = lambda: {'session_id': SID, 'armed': False, 'speed_mps': 0.0, 'observed_monotonic': gt.time.monotonic()}
    kw = dict(environment=ENV, writer={}, live_facts=live)
    return scope, make, kw, store


def test_held_restores_after_body(held_env):
    scope, make, kw, store = held_env
    t = make([3.0, 2.0, 2.0, 3.0])
    with gt.held(scope, {'container_boot_id': BOOT}, gt.declarations(scope), on_values=lambda: {'GUID_TIMEOUT': 2.0}, **kw) as v:
        assert v['GUID_TIMEOUT'] == 2.0 and t.calls == ['read', 'set2', 'read']
    assert t.calls == ['read', 'set2', 'read', 'read', 'restore3', 'read']
    assert json.loads((store / 'guid-timeout-result.json').read_text())['restored'] is True


def test_held_restores_even_when_body_fails_and_reraises(held_env):
    scope, make, kw, store = held_env
    t = make([3.0, 2.0, 2.0, 3.0])
    with pytest.raises(ValueError, match='body'):
        with gt.held(scope, {'container_boot_id': BOOT}, gt.declarations(scope), **kw):
            raise ValueError('body')
    assert t.calls[-2:] == ['restore3', 'read']
    assert json.loads((store / 'guid-timeout-result.json').read_text())['restored'] is True


def test_held_never_writes_when_initial_value_is_not_3(held_env):
    scope, make, kw, _ = held_env
    t = make([2.5])
    with pytest.raises(RoverControlError):
        with gt.held(scope, {'container_boot_id': BOOT}, gt.declarations(scope), **kw):
            pytest.fail('body must not run')
    assert t.calls == ['read']


def test_held_failed_restoration_is_unverified(held_env):
    scope, make, kw, store = held_env
    make([3.0, 2.0, 2.0], fail={'restore3'})
    with pytest.raises(gt.RestorationUnverified):
        with gt.held(scope, {'container_boot_id': BOOT}, gt.declarations(scope), **kw):
            pass
    assert json.loads((store / 'guid-timeout-result.json').read_text())['status'] == 'RESTORATION_UNVERIFIED'


def test_held_refuses_parameter_only_scope(held_env):
    scope, make, kw, _ = held_env
    param = {k: v for k, v in scope.items() if k != 'control_contract'}
    with pytest.raises(RoverControlError):
        with gt.held(param, {'container_boot_id': BOOT}, gt.declarations(param), **kw):
            pass


# ------------------------------------------------ socket admission on the REAL 06:47Z capture

def recorded_run(row_index=1, *, query_rc=0, monitor_override=None):
    monitor = json.loads((REC / 'diagnostic-monitor.json').read_text())
    if monitor_override:
        monitor.update(monitor_override)
    rows = (REC / 'diagnostic-sockets.jsonl').read_text().splitlines()
    calls = []

    def run(args, **kw):
        calls.append(args)
        if args[-1].endswith('/capture/monitor.json'):
            return SimpleNamespace(returncode=0, stdout=json.dumps(monitor), stderr='')
        return SimpleNamespace(returncode=query_rc, stdout=rows[row_index] + '\n' if query_rc == 0 else '', stderr='')
    return run, calls


def recorded_writer():
    for line in (REC / 'launch.log').read_text(errors='replace').splitlines():
        if 'TFG_XRCE_TRACE ' in line:
            w = json.loads(line.split('TFG_XRCE_TRACE ', 1)[1])
            if w.get('topic') == di.STATUS_TOPIC and w.get('event') == 'dds_writer':
                return w


pytestmark_rec = pytest.mark.skipif(not (REC / 'diagnostic-sockets.jsonl').exists(), reason='recorded capture absent')


@pytestmark_rec
def test_socket_admission_attributes_xrce_and_fdm_to_the_same_ardurover():
    run, calls = recorded_run()
    out = di.socket_admission('cid', session_id=SID, writer=recorded_writer(),
                              launch_log_text=(REC / 'launch.log').read_text(errors='replace'), run=run)
    assert out['status'] == 'SAME_PROCESS_XRCE_AND_FDM_CANDIDATE'
    assert out['owner']['pid'] == 81 and out['owner']['executable'].endswith('/ardurover')
    assert out['fdm']['receiver_pid'] == 81 and out['coverage'] == {'visible_pids': 18, 'fd_lists_completed': 36}
    assert ['docker', 'exec', *di.PROFILE_ENV, '-i', '-e', 'TFG_SIM_PROJECT=Agentic_Drone_Mission_Control', 'cid'] != calls[1][:9]


@pytestmark_rec
def test_socket_admission_refuses_inventory_before_the_fdm_peer_was_scoped():
    run, _ = recorded_run(row_index=0)   # first row: only the XRCE peer; FDM destination not in its scope
    with pytest.raises(RoverControlError, match='FDM'):
        di.socket_admission('cid', session_id=SID, writer=recorded_writer(),
                            launch_log_text=(REC / 'launch.log').read_text(errors='replace'), run=run)


@pytestmark_rec
@pytest.mark.parametrize('override', [{'phase': 'CLOSED'}, {'lifecycle_id': 'other'}])
def test_socket_admission_refuses_a_monitor_of_another_state_or_session(override):
    run, _ = recorded_run(monitor_override=override)
    with pytest.raises(RoverControlError):
        di.socket_admission('cid', session_id=SID, writer=recorded_writer(),
                            launch_log_text=(REC / 'launch.log').read_text(errors='replace'), run=run)


@pytestmark_rec
def test_socket_admission_refuses_another_agent_writer():
    w = {**recorded_writer(), 'pid': 76}
    run, _ = recorded_run()
    with pytest.raises(RoverControlError, match='agent'):
        di.socket_admission('cid', session_id=SID, writer=w,
                            launch_log_text=(REC / 'launch.log').read_text(errors='replace'), run=run)


@pytestmark_rec
def test_socket_admission_bounded_retries_then_refuses():
    run, calls = recorded_run(query_rc=2)
    with pytest.raises(RoverControlError, match='3 attempts'):
        di.socket_admission('cid', session_id=SID, writer=recorded_writer(),
                            launch_log_text=(REC / 'launch.log').read_text(errors='replace'), run=run)
    assert len(calls) == 4


@pytestmark_rec
def test_fd_coverage_detects_a_missing_listing():
    module, _ = di._socket_module()
    inv = module.unpack_inventory(json.loads((REC / 'diagnostic-sockets.jsonl').read_text().splitlines()[1]))
    assert di.fd_coverage(inv)['visible_pids'] == 18
    fd = next(r for r in inv['reads'] if r['source'] == '/proc/83/fd')
    fd['source'] = '/proc/83/cmdline'
    with pytest.raises(RoverControlError):
        di.fd_coverage(inv)


# ------------------------------------------------ motion_trial orchestration (fakes at the boundaries)

def _trial(monkeypatch, tmp_path, held_env, *, sockets_ok=True, values=(3.0, 2.0, 2.0, 3.0)):
    from ros2_gazebo import rover_demo_target as t
    import ros2_gazebo.reconciliation_environment as re_
    scope, make, kw, store = held_env
    transport = make(list(values))
    evidence = tmp_path / 'ev'; (evidence / 'runtime').mkdir(parents=True)
    (evidence / 'runtime' / SID).symlink_to(REC)
    monkeypatch.setattr(t, 'EVIDENCE', evidence)
    monkeypatch.setattr(re_, 'active_execution_identity', lambda v, b: ENV)
    monkeypatch.setattr(di, 'live_facts_reader', lambda *a, **k: kw['live_facts'])
    # held() reads the correlated values from the transcript the transport would have written
    reply = json.dumps({'event': 'rpc_reply', 'values': {'GUID_TIMEOUT': 2.0, 'ATC_ACCEL_MAX': 1.0, 'ATC_DECEL_MAX': 0.0,
                                                         'FS_GCS_ENABLE': 0, 'FS_ACTION': 2, 'FS_CRASH_CHECK': 0}})
    (store / 'guid-timeout-transcript.json').write_text(json.dumps([{'action': 'read', 'returncode': 0, 'stdout': reply}]))
    import os
    os.chmod(store / 'guid-timeout-transcript.json', 0o600)
    seen = {}

    def sockets(*a, **k):
        if not sockets_ok:
            raise RoverControlError('socket provenance missing')
        return {'status': 'SAME_PROCESS_XRCE_AND_FDM_CANDIDATE'}

    def control(scope_, observed, declarations, **inputs):
        seen.update(inputs)
        return {'status': 'CONTROL_COMPLETE_PENDING_PROTECTED_CLOSE', 'movement_success': True}
    out = di.motion_trial(scope, {'container_id': 'c', 'container_boot_id': BOOT},
                          {'declarations': {}, 'parameter_declarations': gt.declarations(scope)}, ready_s=1,
                          sockets=sockets, control_run=control,
                          binding_collect=lambda *a, **k: {'status': 'ACCREDITED_FOR_SESSION', 'evidence': {'b': 1}},
                          metrics_collect=lambda *a, **k: ({}, {}, {}))
    return out, transport, seen


@pytestmark_rec
def test_motion_trial_runs_control_with_guid_held_and_restores(monkeypatch, tmp_path, held_env):
    out, transport, seen = _trial(monkeypatch, tmp_path, held_env)
    assert out['movement_success'] is True and out['guid_timeout_restored'] is True, out.get('error')
    assert out['socket_admission']['status'] == 'SAME_PROCESS_XRCE_AND_FDM_CANDIDATE'
    assert seen['autopilot_failsafe']['values']['GUID_TIMEOUT'] == 2.0 and seen['binding_evidence'] == {'b': 1}
    assert transport.calls == ['read', 'set2', 'read', 'read', 'restore3', 'read']


@pytestmark_rec
def test_motion_never_starts_without_socket_provenance_and_guid_is_restored(monkeypatch, tmp_path, held_env):
    out, transport, seen = _trial(monkeypatch, tmp_path, held_env, sockets_ok=False)
    assert out['status'] == 'NOT_STARTED_GUID_RESTORED' and 'socket provenance' in out['error'] and not seen
    assert transport.calls[-2:] == ['restore3', 'read']


def test_prepare_refuses_combined_without_diagnostic():
    from ros2_gazebo import rover_demo_target as t
    with pytest.raises(Exception):
        t.prepare('start', control_trial=True, parameter_trial=True, diagnostic=False)


def test_all_seven_combined_grants_have_distinct_fingerprints():
    from ros2_gazebo.rover_demo_control import declarations as control
    scope = combined_scope()
    values = [*control(scope).values(), *gt.declarations(scope).values()]
    hashes = [v.rsplit(' ', 1)[1] for v in values]
    assert len(values) == 6 and len(set(hashes)) == 6


def test_execute_runs_the_combined_trial_and_closes(monkeypatch, tmp_path):
    """Regression 25/11 09:25: the combined scope fell into 'Passive START cannot be promoted to movement'."""
    from ros2_gazebo import rover_demo_target as t
    from ros2_gazebo.rover_demo_control import declarations as control
    from contextlib import nullcontext
    import hashlib
    lock = tmp_path / 'locks'; lock.mkdir(); (tmp_path / 'simulation_lifecycle').mkdir()
    monkeypatch.setattr(t.life.locks, 'LOCK_ROOT', lock)
    monkeypatch.setattr(t, 'EVIDENCE', tmp_path / 'evidence'); (tmp_path / 'evidence/runtime/' ).mkdir(parents=True)
    ident = lambda running, started: {'engine_id': 'e', 'container_id': 'c', 'image_id': t.IMAGE, 'name': '/' + t.NAME,
                                      'created_at': 'C', 'configuration_sha256': 'x', 'container_boot_id': BOOT,
                                      'state': {'Running': running, 'Pid': 5 if running else 0, 'StartedAt': started}}
    scope = {**combined_scope(), 'owner_id': '11111111-2222-4333-8444-555555555555',
             'issued_monotonic': t.time.monotonic(), 'expires_at_utc': '2999-01-01T00:00:00+00:00',
             'protected_state_sha256': 'p', 'max_duration_s': 300, 'movement_authorized': False,
             'snapshot': {'identity': ident(False, 'T0')}}
    (tmp_path / 'diagnostic-selection.json').write_text('{"artifacts_sha256":{}}')
    scope['diagnostic_sha256'] = hashlib.sha256(b'{"artifacts_sha256":{}}').hexdigest()
    runtime = tmp_path / 'evidence/runtime' / scope['owner_id']; runtime.mkdir()
    for name in ('launch.log', 'observer.log', 'trace.jsonl', 'runtime-check.json'):
        (runtime / name).write_text('x')
    states = iter([ident(True, 'T1'), ident(True, 'T1'), ident(False, 'T1')])
    monkeypatch.setattr(t, 'authorization', lambda s: 'GRANT')
    monkeypatch.setattr(t.life.locks, 'process_identity', lambda pid=None: {'pid': 1, 'start_ticks': 1, 'boot_id': BOOT})
    monkeypatch.setattr(t.prep, '_mutexes', lambda: nullcontext())
    monkeypatch.setattr(t.prep, '_admission', lambda: 'p')
    monkeypatch.setattr(t, 'snapshot', lambda a: scope['snapshot'])
    monkeypatch.setattr(t, 'FOLDER', tmp_path)
    monkeypatch.setattr(t, 'cli', lambda args, timeout=None: '')
    monkeypatch.setattr(t, 'metadata', lambda expected_image=None: next(states))
    monkeypatch.setattr(t, 'passive_payload', lambda o, diagnostic=False, **kw: 'true')
    monkeypatch.setattr(t, 'policies', lambda: None)
    monkeypatch.setattr(t.subprocess, 'Popen', lambda *a, **k: SimpleNamespace(wait=lambda timeout=None: 0))
    import ros2_gazebo.rover_control as rcmod
    monkeypatch.setattr(rcmod, 'synchronous_deadline', lambda s: nullcontext())
    seen = {}

    def fake_trial(scope_, observed, trial):
        seen['called'] = True
        return {'status': 'NOT_STARTED_GUID_RESTORED', 'movement_success': False, 'phase': 'GUID_TIMEOUT_HELD_AT_2'}
    trial = {'declarations': control(scope), 'parameter_declarations': gt.declarations(scope), 'prepare_inputs': fake_trial}
    out = t.execute('start', scope, 'GRANT', trial=trial)
    root = lock.parent / 'simulation_lifecycle' / scope['owner_id']
    assert seen['called'] and out['status'] == 'CLOSED_INCOMPLETE'
    assert json.loads((root / 'trial-result.json').read_text())['status'] == 'FAILED'
    with pytest.raises(Exception):
        t.execute('start', scope, 'GRANT', trial={**trial, 'parameter_declarations': {}})


def test_demo_worker_spawn_gets_profile_and_writable_log_dir(monkeypatch):
    """Regression 25/11 09:28: the control worker was spawned without ROS_LOG_DIR/profile -> hello mismatch."""
    from ros2_gazebo import rover_pipe_session as ps, rover_demo_control as demo
    calls = []
    monkeypatch.setattr(demo, 'active_authority', lambda: True)
    monkeypatch.setattr(demo, 'motion_allowed', lambda: True)
    def popen(args, **kw):
        calls.append(args)
        raise RuntimeError('stop after spawn')
    build = ps.demo_adapter_factory({'owner_id': 'x', 'host_boot_id': BOOT}, {'container_id': 'c'}, {}, {}, None, popen=popen)
    with pytest.raises(RuntimeError):
        build(lambda e: None)
    assert calls[0][:2] == ['docker', 'exec'] and 'ROS_LOG_DIR=' + di.EXEC_ROS_LOG_DIR in calls[0]
    assert 'FASTRTPS_DEFAULT_PROFILES_FILE=' + di.PROFILE in calls[0]


# ------------------------------------------------ worker hello after bounded DDS discovery (25/11 09:31 failure)

class _Graph:
    def __init__(self, sequence):
        self.sequence, self.i = list(sequence), 0

    def graph(self):
        g = self.sequence[min(self.i, len(self.sequence) - 1)]
        self.i += 1
        return dict(g)


def _g(n_status, n_odom, s='S' * 48, o='O' * 48):
    return {'status': s if n_status == 1 else None, 'odometry': o if n_odom == 1 else None,
            'status_publishers': n_status, 'odometry_publishers': n_odom}


def test_worker_waits_for_a_settled_graph_before_hello():
    from ros2_gazebo import rover_pipe_worker as w
    core = _Graph([_g(0, 0), _g(1, 0), _g(1, 1), _g(1, 1)])
    t = {'now': 0.0}
    backend = SimpleNamespace(spin=lambda s: t.update(now=t['now'] + s))
    core.mode = 'PASSIVE'
    graph = w.wait_for_graph(core, backend, lambda: t['now'])
    assert graph == _g(1, 1) and core.i == 4


def test_worker_never_selects_among_several_publishers_and_respects_deadline():
    from ros2_gazebo import rover_pipe_worker as w
    core = _Graph([_g(2, 1)])
    t = {'now': 0.0}
    backend = SimpleNamespace(spin=lambda s: t.update(now=t['now'] + s))
    core.mode = 'PASSIVE'
    graph = w.wait_for_graph(core, backend, lambda: t['now'], deadline_s=1.0)
    assert graph['status'] is None and graph['status_publishers'] == 2 and t['now'] >= 1.0


def test_host_hello_mismatch_names_the_failed_field():
    from ros2_gazebo import rover_pipe_session as ps
    sent = []
    ack = {'protocol': ps.PROTOCOL, 'op': 'hello', 'ok': True, 'session_id': 'sid', 'mode': 'OPERATIONAL',
           'boot_id': BOOT, 'graph': {'status': None, 'odometry': 'O' * 48, 'status_publishers': 0,
                                      'odometry_publishers': 1}}
    transport = SimpleNamespace(send=sent.append, receive=lambda timeout: ack, close=lambda: None)
    import ros2_gazebo.rover_pipe_session as mod
    from unittest import mock
    with mock.patch.object(mod, 'require_current', lambda *a, **k: SimpleNamespace(odometry_publisher_gid='O' * 48)):
        with pytest.raises(RoverControlError) as err:
            ps.PipeRos2Session(transport, lifecycle_id='sid', environment_execution={}, host_boot_id=BOOT,
                               binding_evidence={'status_publisher_gid': 'S' * 48, 'odometry_publisher_gid': 'O' * 48},
                               limits=ps.worker_limits(__import__('ros2_gazebo.rover_demo_control', fromlist=['x']).LIMITS,
                                                       watchdog_s=3., max_session_s=120.),
                               mode='OPERATIONAL', authority=lambda: None, fence=lambda e: None,
                               motion_allowed=lambda: True)
    assert '"status_gid"' in str(err.value) and '"status": 0' in str(err.value)


def test_demo_core_uses_two_fresh_observations_for_the_first_preparation_pair():
    """Regression 25/11 a646a571: the reused anchor sample was stale (>1.5 s) when validated."""
    import inspect
    from ros2_gazebo import rover_demo_control as demo, rover_control as rc
    assert 'core.fresh_initial_pair=True' in inspect.getsource(demo._consume)
    assert "getattr(self,'fresh_initial_pair',False)" in inspect.getsource(rc.RoverControlCore.prepare_guided_armed)


def test_operational_hello_waits_for_services_ready_and_settled():
    """Regression 25/11 639e0df3: GUIDED written before request-writer matching never reached the agent."""
    from ros2_gazebo import rover_pipe_worker as w
    core = _Graph([_g(1, 1)]); core.mode = 'OPERATIONAL'
    t = {'now': 0.0}
    ready_at = 1.0
    backend = SimpleNamespace(spin=lambda s: t.update(now=t['now'] + s),
                              service_ready=lambda name: t['now'] >= ready_at)
    graph = w.wait_for_graph(core, backend, lambda: t['now'])
    assert graph == _g(1, 1) and t['now'] >= ready_at + w.SERVICE_SETTLE_S - 1e-9


def test_operational_hello_gives_up_bounded_when_services_never_ready():
    from ros2_gazebo import rover_pipe_worker as w
    core = _Graph([_g(1, 1)]); core.mode = 'OPERATIONAL'
    t = {'now': 0.0}
    backend = SimpleNamespace(spin=lambda s: t.update(now=t['now'] + s), service_ready=lambda name: False)
    w.wait_for_graph(core, backend, lambda: t['now'], deadline_s=1.0, settle_s=0.5)
    assert 1.5 <= t['now'] <= 1.7


def test_active_authority_reuses_a_full_validation_for_at_most_one_second(monkeypatch):
    """Regression 25/11 7a389c28: three docker-inspect validations per command starved the 2 s call budget."""
    from ros2_gazebo import rover_demo_control as demo
    calls = []
    monkeypatch.setattr(demo, 'validate_live', lambda s, i: calls.append(1))
    now = {'t': 100.0}
    monkeypatch.setattr(demo.time, 'monotonic', lambda: now['t'])
    token = demo._ACTIVE.set({'scope': {}, 'identity': {}, 'phase': 'PREPARING', 'enabled': True})
    try:
        assert demo.active_authority() and demo.active_authority() and demo.active_authority()
        assert len(calls) == 1
        now['t'] += demo.AUTHORITY_REVALIDATE_S + 0.01
        assert demo.active_authority() and len(calls) == 2
    finally:
        demo._ACTIVE.reset(token)


def test_failed_validation_is_never_cached(monkeypatch):
    from ros2_gazebo import rover_demo_control as demo
    def boom(s, i):
        raise RoverControlError('identity changed')
    monkeypatch.setattr(demo, 'validate_live', boom)
    token = demo._ACTIVE.set({'scope': {}, 'identity': {}, 'phase': 'PREPARING', 'enabled': True})
    try:
        for _ in range(2):
            with pytest.raises(RoverControlError):
                demo.active_authority()
    finally:
        demo._ACTIVE.reset(token)


# ------------------------------------------------ ArduRover Status.flying == armed (25/11 2df9d3b1)

def _obs(**over):
    base = dict(vehicle_type=1, armed=False, flying=False)
    base.update(over)
    return SimpleNamespace(**base)


@pytest.mark.parametrize('obs,unexpected', [(_obs(), False), (_obs(armed=True, flying=True), False),
                                            (_obs(armed=False, flying=True), True),
                                            (_obs(vehicle_type=2, armed=True, flying=True), True),
                                            (_obs(armed=True, flying=False), False)])
def test_rover_flying_means_armed_not_airborne(obs, unexpected):
    from ros2_gazebo.rover_control import unexpected_flying
    assert unexpected_flying(obs) is unexpected


def test_control_report_is_persisted_even_if_guid_restoration_fails(monkeypatch, tmp_path, held_env):
    """2df9d3b1 lost its control report when RestorationUnverified was raised."""
    scope, make, kw, store = held_env
    from ros2_gazebo import rover_demo_target as t
    import ros2_gazebo.reconciliation_environment as re_
    make([3.0, 2.0, 2.0], fail={'restore3'})
    evidence = tmp_path / 'ev'; (evidence / 'runtime').mkdir(parents=True)
    (evidence / 'runtime' / SID).symlink_to(REC)
    monkeypatch.setattr(t, 'EVIDENCE', evidence)
    monkeypatch.setattr(re_, 'active_execution_identity', lambda v, b: ENV)
    monkeypatch.setattr(di, 'live_facts_reader', lambda *a, **k: kw['live_facts'])
    reply = json.dumps({'event': 'rpc_reply', 'values': {'GUID_TIMEOUT': 2.0, 'ATC_ACCEL_MAX': 1.0, 'ATC_DECEL_MAX': 0.0,
                                                         'FS_GCS_ENABLE': 0, 'FS_ACTION': 2, 'FS_CRASH_CHECK': 0}})
    import os
    (store / 'guid-timeout-transcript.json').write_text(json.dumps([{'action': 'read', 'returncode': 0, 'stdout': reply}]))
    os.chmod(store / 'guid-timeout-transcript.json', 0o600)
    with pytest.raises(gt.RestorationUnverified):
        di.motion_trial(scope, {'container_id': 'c', 'container_boot_id': BOOT},
                        {'declarations': {}, 'parameter_declarations': gt.declarations(scope)}, ready_s=1,
                        sockets=lambda *a, **k: {'status': 'SAME_PROCESS_XRCE_AND_FDM_CANDIDATE'},
                        control_run=lambda *a, **k: {'status': 'FAILED', 'movement_success': False, 'marker': 42},
                        binding_collect=lambda *a, **k: {'status': 'ACCREDITED_FOR_SESSION', 'evidence': {}},
                        metrics_collect=lambda *a, **k: ({}, {}, {}))
    saved = json.loads((store / 'control-report.json').read_text())
    assert saved['marker'] == 42 and saved['phase'] == 'CONTROL_RETURNED'


# ------------------------------------------------ incident close + restore-only START (25/11 2df9d3b1)

def _incident(monkeypatch, tmp_path, *, owed=True, running=False):
    from ros2_gazebo import rover_demo_target as t
    from contextlib import nullcontext
    owner = '2df9d3b1-5fbc-4b9a-ac5c-4c9bb59a5f95'
    lock = tmp_path / 'locks'; lock.mkdir()
    root = tmp_path / 'simulation_lifecycle' / owner; root.mkdir(parents=True)
    ident = {'engine_id': 'e', 'container_id': 'c', 'image_id': 'i', 'name': '/' + t.NAME, 'created_at': 'C',
             'state': {'Running': running, 'Pid': 1 if running else 0, 'Status': 'running' if running else 'exited',
                       'StartedAt': 'T1'}}
    scope = {**combined_scope(), 'owner_id': owner, 'snapshot': {'identity': {**ident, 'state': {'StartedAt': 'T0'}}}}
    lease = {'kind': 'SIMULATION_LIFECYCLE', 'target': t.NAME, 'owner_id': owner, 'state': 'UNCONFIRMED',
             'profile': 'rover_only', 'scope': scope, 'process': {'pid': 1, 'start_ticks': 1, 'boot_id': BOOT},
             'runtime_identity': ident, 'reason': 'RestorationUnverified'}
    for path in (lock / 'lifecycle.json', root / 'operation.json'):
        path.write_text(json.dumps(lease))
    ev = tmp_path / 'evidence'; (ev / 'host-transcripts' / owner).mkdir(parents=True)
    (ev / 'host-transcripts' / owner / 'guid-timeout-result.json').write_text(json.dumps(
        {'status': 'RESTORATION_UNVERIFIED', 'restored': not owed, 'restoration_owed': owed}))
    monkeypatch.setattr(t.life.locks, 'LOCK_ROOT', lock)
    monkeypatch.setattr(t, 'EVIDENCE', ev); monkeypatch.setattr(t, 'OWED', ev / 'restoration-owed.json')
    monkeypatch.setattr(t.life.locks, 'process_identity', lambda pid=None: {'pid': 9, 'start_ticks': 9, 'boot_id': BOOT})
    monkeypatch.setattr(t.life.locks, 'identity_alive', lambda i: False)
    monkeypatch.setattr(t.life.locks, 'restriction', lambda v=None: None)
    monkeypatch.setattr(t.life.locks, 'sequence_restriction', lambda: None)
    monkeypatch.setattr(t, 'policies', lambda: None)
    monkeypatch.setattr(t, 'metadata', lambda: ident)
    monkeypatch.setattr(t.prep, '_mutexes', lambda: nullcontext())
    return t, owner, lock


def test_ordinary_close_refuses_and_incident_close_records_owed_restoration(monkeypatch, tmp_path):
    t, owner, lock = _incident(monkeypatch, tmp_path)
    with pytest.raises(t.life.locks.VehicleBusy):
        t.inspect_unconfirmed_close(owner)
    grant = t.inspect_incident_close(owner)['required_authorization']
    assert grant.startswith('AUTHORIZE_ROVER_DEMO_CLOSE_INCIDENT joelm ')
    out = t.close_incident(owner, grant)
    assert out['restoration_owed'] is True and not (lock / 'lifecycle.json').exists()
    assert json.loads(t.OWED.read_text())['owner_id'] == owner


def test_incident_close_refuses_a_running_container(monkeypatch, tmp_path):
    t, owner, lock = _incident(monkeypatch, tmp_path, running=True)
    with pytest.raises(t.life.locks.VehicleBusy):
        t.inspect_incident_close(owner)
    assert (lock / 'lifecycle.json').exists()


def test_only_restore_only_start_can_be_prepared_while_owed(monkeypatch, tmp_path):
    from ros2_gazebo import rover_demo_target as t
    owed = tmp_path / 'owed.json'; owed.write_text('{}')
    monkeypatch.setattr(t, 'OWED', owed)
    for kw in ({'control_trial': True, 'parameter_trial': True}, {'diagnostic': True, 'parameter_trial': True}, {},
               {'control_trial': True, 'parameter_trial': True, 'diagnostic': True}):
        with pytest.raises(t.life.locks.VehicleBusy):
            t.prepare('start', **kw)
    owed.unlink()
    with pytest.raises(t.life.locks.VehicleBusy):
        t.prepare('start', diagnostic=True, restore_trial=True)


def test_restore_only_scope_has_one_distinct_grant_and_never_writes_2(monkeypatch):
    scope = {k: v for k, v in combined_scope().items() if k not in ('control_contract', 'parameter_contract')}
    scope['restore_contract'] = dict(gt.RESTORE_CONTRACT)
    grants = gt.declarations(scope)
    assert set(grants) == {'restore'} and grants['restore'].startswith('AUTHORIZE_ROVER_DEMO_GUID_TIMEOUT_RESTORE ')
    t = gt._NativeTransport.__new__(gt._NativeTransport)
    t.scope, t.approved, t.identity = scope, grants, {}
    monkeypatch.setattr(gt, 'fence', lambda s, i: None)
    with pytest.raises(RoverControlError, match='never writes 2'):
        t.call('set2')


@pytest.mark.parametrize('initial,calls', [(2.0, ['read', 'restore3', 'read']), (3.0, ['read', 'read'])])
def test_run_restore_writes_only_when_needed(held_env, monkeypatch, initial, calls):
    _, make, kw, store = held_env
    scope = {k: v for k, v in combined_scope().items() if k not in ('control_contract', 'parameter_contract')}
    scope['restore_contract'] = dict(gt.RESTORE_CONTRACT)
    t = make([initial, 3.0])
    out = gt.run_restore(scope, {'container_boot_id': BOOT}, gt.declarations(scope), environment=ENV, writer={},
                         live_facts=kw['live_facts'])
    assert out['status'] == 'RESTORED_VERIFIED' and t.calls == calls


def test_run_restore_refuses_unexpected_value_without_writing(held_env):
    _, make, kw, _ = held_env
    scope = {k: v for k, v in combined_scope().items() if k not in ('control_contract', 'parameter_contract')}
    scope['restore_contract'] = dict(gt.RESTORE_CONTRACT)
    t = make([1.5])
    out = gt.run_restore(scope, {'container_boot_id': BOOT}, gt.declarations(scope), environment=ENV, writer={},
                         live_facts=kw['live_facts'])
    assert out['status'] == 'FAILED' and t.calls == ['read']


def test_held_accepts_recorded_debt_of_2_without_writing_2_and_restores_3(held_env):
    scope, make, kw, store = held_env
    scope = {**scope, 'restoration_owed_sha256': 'x' * 64}
    t = make([2.0, 2.0, 2.0, 3.0])
    with gt.held(scope, {'container_boot_id': BOOT}, gt.declarations(scope), **kw):
        pass
    assert t.calls == ['read', 'read', 'read', 'restore3', 'read']
    assert json.loads((store / 'guid-timeout-result.json').read_text())['restored'] is True


def test_held_refuses_2_without_a_recorded_debt(held_env):
    scope, make, kw, _ = held_env
    t = make([2.0])
    with pytest.raises(RoverControlError):
        with gt.held(scope, {'container_boot_id': BOOT}, gt.declarations(scope), **kw):
            pass
    assert t.calls == ['read']


def test_native_authority_covers_the_whole_lease_not_90_s(monkeypatch):
    """Regression 25/11 fe03b239: restore3 ~150 s after set2 was refused because the authority file expired."""
    scope = combined_scope()
    monkeypatch.setattr(gt, 'fence', lambda s, i: None)
    monkeypatch.setattr(gt.target.life.locks, 'infrastructure_restriction', lambda: {'started_monotonic': 1000.0})
    sent = []

    def run(args, **kw):
        if 'INSTALL_AUTHORITY' in str(args) or (kw.get('input') and 'expires_monotonic' in kw['input']):
            sent.append(json.loads(kw['input']))
        raise RuntimeError('stop after authority')
    monkeypatch.setattr(gt.subprocess, 'run', run)
    t = gt._NativeTransport.__new__(gt._NativeTransport)
    t.scope, t.identity, t.approved = scope, {'container_id': 'c', 'image_id': 'i'}, gt.declarations(scope)
    with pytest.raises(RuntimeError):
        t.call('set2')
    assert sent and sent[0]['expires_monotonic'] == 1260.0
