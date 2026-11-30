"""Post-reboot closure in sandbox copies; no Docker execution or real reservations.

The closure tool only acts while PASSIVE_SCOPE_POLICY_ENABLED is True. That policy was closed by default on purpose
(commit 835702e64) and stays False, so the tests are split:

A. always run: with the policy as it is in the source, the tool refuses before any write (``test_current_policy_*``);
B. research only: the original closure tests (written while the policy was True). They run only when the operator
   sets TFG_RESEARCH_PASSIVE_POLICY=1, and then only inside the sandbox of the ``case`` fixture: lock and session
   roots in a temporary directory, Docker replaced by an inspect-only stub, backend forbidden. The policy is set True
   in the test process memory for those tests alone; the source constant is never changed.
"""
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.test_rover_stop_cooldown_finalize import final_case, OWNER
from tools import rover_post_reboot_close as close
from tools import simulation_lifecycle as life
from tools import rover_sitl_trial_policy as trial


RESEARCH_ENV = 'TFG_RESEARCH_PASSIVE_POLICY'
research_only = pytest.mark.skipif(
    os.environ.get(RESEARCH_ENV) != '1',
    reason='B: closure behaviour under the deliberately disabled passive scope policy; run with '
           f'{RESEARCH_ENV}=1 (sandboxed, in-memory policy only). Group A covers the current policy.')


def test_the_passive_scope_policy_is_closed_in_the_source():
    import ast
    tree = ast.parse((Path(life.__file__)).read_text())
    values = [n.value.value for n in ast.walk(tree) if isinstance(n, ast.Assign)
              and any(getattr(t, 'id', None) == 'PASSIVE_SCOPE_POLICY_ENABLED' for t in n.targets)]
    assert values == [False]


@pytest.fixture
def sandbox(final_case, monkeypatch):
    generated, data, previous = final_case
    monkeypatch.setattr(life.locks, 'process_identity', lambda pid=None:
                        {'pid': 100, 'start_ticks': 100, 'boot_id': 'new-host-boot'})
    execution = data['session']['environment_execution']
    current = {**execution['persistent_identity'], 'status': 'STOPPED',
               'state': {'Status': 'exited', 'Running': False, 'Paused': False,
                         'Restarting': False, 'Dead': False, 'Pid': 0,
                         'StartedAt': execution['container_started_at'],
                         'FinishedAt': '2026-11-23T23:00:00Z'}}
    monkeypatch.setattr(close.env, 'inspect_environment', lambda: copy.deepcopy(current))
    monkeypatch.setattr(close, 'resources', lambda: {'host_roles': [], 'host_endpoints_free': []})
    def inspect_only(argv, **kw):
        assert argv[:4] == ['docker', 'inspect', '--format', '{{json .ExecIDs}}']
        assert argv[4] == current['container_id']
        return SimpleNamespace(stdout='null')
    monkeypatch.setattr(close.subprocess, 'run', inspect_only)
    monkeypatch.setattr(life, '_backend', lambda *a: pytest.fail('No backend allowed'))
    return generated, current


@pytest.fixture
def case(sandbox, monkeypatch):
    """B only: the sandbox with the passive scope policy set True in memory (never in the source)."""
    assert os.environ.get(RESEARCH_ENV) == '1', 'research fixture used outside the research environment'
    assert str(life.locks.LOCK_ROOT).startswith(str(sandbox[0])), 'research tests run only inside the sandbox'
    monkeypatch.setattr(life, 'PASSIVE_SCOPE_POLICY_ENABLED', True)
    return sandbox


def _sandbox_state(generated):
    """Every file of the sandbox; the empty flock files of the tool's mutexes are not state and must stay empty."""
    files = {p: p.read_bytes() for p in generated.rglob('*') if p.is_file()}
    assert all(b == b'' for p, b in files.items() if p.suffix == '.lock')
    return {p: b for p, b in files.items() if p.suffix != '.lock'}


# ------------------------------------------------------------------ A: the current policy refuses, safely
def test_current_policy_refuses_preparation_without_touching_anything(sandbox):
    generated, _ = sandbox
    assert life.PASSIVE_SCOPE_POLICY_ENABLED is False
    before = _sandbox_state(generated)
    with pytest.raises(life.locks.VehicleBusy, match='Policies changed'):
        close.prepare(OWNER, 'joelm')
    assert _sandbox_state(generated) == before
    assert not (life.locks.LOCK_ROOT/'reconciliation.json').exists()
    assert life._read_passive_session(OWNER)['state'] == 'UNCONFIRMED'


def test_current_policy_refuses_an_exactly_authorized_application(sandbox):
    """Even a well-formed, unexpired authorization for this host boot is refused before the intent is written."""
    generated, _ = sandbox
    now = close.datetime.now(close.timezone.utc)
    scope = {'schema': close.SCHEMA, 'session_id': OWNER, 'operator_id': 'joelm', 'snapshot': {},
             'host_boot_id': life.locks.process_identity()['boot_id'], 'issued_at_utc': now.isoformat(),
             'expires_at_utc': (now+close.timedelta(seconds=close.TTL_S)).isoformat(),
             'issued_monotonic': close.time.monotonic(), 'movement_authorized': False,
             'allowed_operation': 'CLOSE_COMPLETED_STOP_AFTER_HOST_REBOOT_NO_SIGNALS'}
    close.validate(scope, close.authorization(scope))                        # the authorization itself is valid
    before = _sandbox_state(generated)
    with pytest.raises(life.locks.VehicleBusy, match='Policies changed'):
        close.apply(scope, close.authorization(scope))
    assert _sandbox_state(generated) == before
    assert not (life.locks.LOCK_ROOT/'reconciliation.json').exists()
    assert life._read_passive_session(OWNER)['state'] == 'UNCONFIRMED'


# ------------------------------------------------- B: original closure tests, research environment only


@research_only
def test_prepare_is_readonly_and_exact_authorization_closes_only_sandbox(case):
    generated, _ = case
    originals = {p: p.read_bytes() for p in generated.rglob('*') if p.is_file()}
    result = close.prepare(OWNER, 'joelm')
    assert result['status'] == 'ELIGIBLE'
    assert all(p.read_bytes() == b for p, b in originals.items())
    applied = close.apply(result['scope'], result['required_authorization'])
    assert applied['status'] == 'CLOSED_INCOMPLETE' and applied['signals_sent'] == 0
    assert life._read_passive_session(OWNER)['validation_incomplete'] is True
    assert not (life.locks.LOCK_ROOT/'lifecycle.json').exists()
    assert not (life.locks.LOCK_ROOT/'reconciliation.json').exists()
    for p, b in originals.items():
        if p not in (life._passive_session_path(OWNER), life.locks.LOCK_ROOT/'lifecycle.json'):
            assert p.read_bytes() == b
    with pytest.raises(life.locks.VehicleBusy):
        close.apply(result['scope'], result['required_authorization'])


@research_only
@pytest.mark.parametrize('change', ['same_boot', 'running', 'replaced', 'restarted', 'missing',
                                  'finished_before_stop', 'finished_after_boot', 'stop_receipt',
                                  'start_association', 'lease', 'foreign_guard', 'host_resources',
                                  'pending_exec', 'policy', 'source', 'expired', 'auth', 'boot_changed'])
def test_fail_closed_before_intent_preserves_reservation(case, monkeypatch, change):
    generated, current = case
    result = close.prepare(OWNER, 'joelm')
    scope, declaration = result['scope'], result['required_authorization']
    before = (life.locks.LOCK_ROOT/'lifecycle.json').read_bytes()
    if change == 'same_boot':
        monkeypatch.setattr(life.locks, 'process_identity', lambda pid=None:
                            {'boot_id': scope['snapshot']['previous_host_boot_id']})
    elif change == 'boot_changed':
        monkeypatch.setattr(life.locks, 'process_identity', lambda pid=None: {'boot_id': 'another-boot'})
    elif change == 'running':
        current.update(status='ACTIVE'); current['state'].update(Status='running', Running=True, Pid=123)
    elif change == 'replaced': current['container_id'] = 'a'*64
    elif change == 'restarted': current['state']['StartedAt'] = '2026-11-22T10:00:00Z'
    elif change == 'missing': current['status'] = 'CONTAINER_ABSENT'
    elif change == 'finished_before_stop': current['state']['FinishedAt'] = '2026-11-21T23:00:00Z'
    elif change == 'finished_after_boot': current['state']['FinishedAt'] = '2099-01-01T00:00:00Z'
    elif change == 'stop_receipt':
        log = generated/'simulation_lifecycle'/scope['snapshot']['stop_owner']/'backend.log'
        log.write_text('STOP not confirmed')
    elif change == 'start_association':
        path = life._passive_session_path(OWNER)
        value = json.loads(path.read_text()); value['start_operation'] = 'another-session'
        path.write_text(json.dumps(value))
    elif change == 'lease':
        path = life.locks.LOCK_ROOT/'lifecycle.json'
        value = json.loads(path.read_text()); value['passive_session_id'] = 'foreign'
        path.write_text(json.dumps(value)); before = path.read_bytes()
    elif change == 'foreign_guard':
        (life.locks.LOCK_ROOT/'foreign.json').write_text('{}')
    elif change == 'host_resources':
        def busy(): raise life.locks.VehicleBusy('Protected host socket present')
        monkeypatch.setattr(close, 'resources', busy)
    elif change == 'pending_exec':
        monkeypatch.setattr(close.subprocess, 'run', lambda *a, **k: SimpleNamespace(stdout='["pending"]'))
    elif change == 'policy': monkeypatch.setattr(trial, 'SITL_TRIAL_POLICY_ENABLED', True)
    elif change == 'source':
        read = close.old._read
        monkeypatch.setattr(close.old, '_read', lambda p: b'changed' if str(p).endswith('start_sim_backend.sh') else read(p))
    elif change == 'expired':
        scope['issued_monotonic'] -= close.TTL_S+1; declaration = close.authorization(scope)
    else: declaration = 'not-authorized'
    with pytest.raises((life.locks.VehicleBusy, ValueError, KeyError)):
        close.apply(scope, declaration)
    assert (life.locks.LOCK_ROOT/'lifecycle.json').read_bytes() == before
    assert life._read_passive_session(OWNER)['state'] == 'UNCONFIRMED'
    assert not (life.locks.LOCK_ROOT/'reconciliation.json').exists()


@research_only
@pytest.mark.parametrize('stage', ['after_intent', 'after_session', 'final_check'])
def test_interruption_retains_guards_and_uncertain_session(case, monkeypatch, stage):
    result = close.prepare(OWNER, 'joelm')
    if stage == 'after_intent':
        base = close.snapshot
        def changed(owner, **kwargs):
            if kwargs: raise life.locks.VehicleBusy('changed after intent')
            return base(owner)
        monkeypatch.setattr(close, 'snapshot', changed)
    elif stage == 'after_session':
        base = close.resources
        def changed():
            if life._read_passive_session(OWNER)['state'] == 'CLOSED_INCOMPLETE':
                raise life.locks.VehicleBusy('resource appeared')
            return base()
        monkeypatch.setattr(close, 'resources', changed)
    else:
        base = close.validate
        def changed(*args):
            if life._read_passive_session(OWNER)['state'] == 'CLOSED_INCOMPLETE':
                raise life.locks.VehicleBusy('expired at final check')
            return base(*args)
        monkeypatch.setattr(close, 'validate', changed)
    with pytest.raises(life.locks.VehicleBusy):
        close.apply(result['scope'], result['required_authorization'])
    assert (life.locks.LOCK_ROOT/'lifecycle.json').exists()
    assert (life.locks.LOCK_ROOT/'reconciliation.json').exists()
    assert life._read_passive_session(OWNER)['state'] == 'UNCONFIRMED'


@pytest.mark.parametrize('case_name', ['free', 'rover', 'daemon', 'socket4', 'socket6', 'unreadable'])
def test_real_resource_reader_is_passive_and_fail_closed(monkeypatch, case_name):
    monkeypatch.setattr(life, 'host_role_processes', lambda: [])
    real_path = Path
    reads = []
    class Entry:
        name = '999999'
        def __truediv__(self, name):
            assert name == 'cmdline'
            return self
        def read_bytes(self):
            if case_name == 'unreadable': raise PermissionError('unknown process')
            if case_name == 'rover': return b'/opt/ardurover'+bytes([0])
            if case_name == 'daemon': return b'python3'+bytes([0])+b'ros2cli.daemon.daemonize'+bytes([0])
            return b'/usr/bin/unrelated'+bytes([0])
    class Proc:
        def iterdir(self): return [Entry()]
    class Net:
        def __init__(self, name): self.name = name
        def read_text(self):
            reads.append(self.name)
            rows = 'header'+chr(10)
            if (case_name == 'socket4' and self.name == '/proc/net/tcp'
                    or case_name == 'socket6' and self.name == '/proc/net/tcp6'):
                rows += '0: 00000000:1694 00000000:0000 0A'+chr(10)  # 5780
            return rows
    def paths(name):
        if str(name) == '/proc': return Proc()
        if str(name).startswith('/proc/net/'): return Net(str(name))
        return real_path(name)
    monkeypatch.setattr(close, 'Path', paths)
    if case_name == 'free':
        assert close.resources()['host_roles'] == []
        assert set(reads) == {'/proc/net/tcp', '/proc/net/tcp6', '/proc/net/udp', '/proc/net/udp6'}
    else:
        with pytest.raises((life.locks.VehicleBusy, PermissionError)):
            close.resources()


@research_only
def test_proc_btime_clock_adjustment_does_not_change_boot_identity(case, monkeypatch):
    first = close.prepare(OWNER, 'joelm')
    read = Path.read_text
    def adjusted(path, *args, **kwargs):
        text = read(path, *args, **kwargs)
        if str(path) == '/proc/stat':
            return chr(10).join('btime '+str(int(line.split()[1])+2)
                               if line.startswith('btime ') else line for line in text.splitlines())
        return text
    monkeypatch.setattr(Path, 'read_text', adjusted)
    second = close.prepare(OWNER, 'joelm')
    assert first['scope']['snapshot'] == second['scope']['snapshot']
