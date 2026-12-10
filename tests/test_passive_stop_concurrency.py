"""Passive rover STOP under concurrency, with an explicit order (no sleeps, no thread names, no wall-clock races).

The host-monotonic supervisor timer is replaced by a manual trigger, the in-process gate by an instrumented lock and
the protected STOP's completion is observed through events. Every wait is a bounded Event.wait whose expiry fails the
test. The backend is the double of test_rover_passive_scope_start.setup (no Docker, Gazebo or SITL); the policy flag
is enabled only inside that double's monkeypatch scope.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import subprocess
import sys
import threading

import pytest

from ros2_gazebo import simulation_lifecycle as life
from tests.test_rover_passive_scope_start import scope_auth, setup
from tests.test_rover_passive_vertical_integration import phase_operations

WAIT = 10.0  # upper bound for any ordering wait; reaching it is a failure, never a pass


class ManualTimer:
    """Stands in for the supervisor's threading.Timer: nothing fires until the test calls fire()."""
    def __init__(self, interval, function):
        self.interval, self.function, self.daemon, self.cancelled = interval, function, False, False

    def start(self):
        Harness.current.timers.append(self)

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.function()


class InstrumentedGate:
    """The real lock semantics, plus events for the STOP's timed wait and its expiry."""
    def __init__(self):
        self.lock = threading.Lock()
        self.stop_waiting = threading.Event()
        self.stop_timed_out = threading.Event()
        self.timeouts = 0

    def acquire(self, blocking=True, timeout=-1):
        if timeout != -1:  # only the protected STOP waits with a timeout
            self.stop_waiting.set()
            got = self.lock.acquire(blocking, timeout)
            if not got:
                self.timeouts += 1
                self.stop_timed_out.set()
            return got
        return self.lock.acquire(blocking)

    def release(self):
        self.lock.release()


class Harness:
    current = None

    def __init__(self, monkeypatch, tmp_path):
        Harness.current = self
        self.timers = []
        now = datetime.now(timezone.utc)
        _, self.scope, self.digest, self.authorization = scope_auth(now)
        self.owner = self.scope['session_id']
        _, _, _, self.calls = setup(monkeypatch, tmp_path)
        self.gate = InstrumentedGate()
        monkeypatch.setattr(life, '_PASSIVE_PROCESS_GATE', self.gate)
        monkeypatch.setattr(life, '_deadline_timer', ManualTimer)
        monkeypatch.setattr(life, '_PASSIVE_STOP_REQUESTED', set())
        self.stop_returned = threading.Event()
        self.stop_results = []
        original = life.run_lifecycle

        def observed(action, **kwargs):
            result = original(action, **kwargs)
            if action == 'stop':
                self.stop_results.append(result)
                self.stop_returned.set()
            return result
        monkeypatch.setattr(life, 'run_lifecycle', observed)
        self.ops = phase_operations('host-boot-1')

    def fire(self):
        assert len(self.timers) == 1 and not self.timers[0].cancelled
        self.timers[0].fire()

    def run(self):
        return life.run_passive_sequence(self.scope, self.digest, self.authorization, self.ops, gui=False)

    def state(self):
        return json.loads((life.PASSIVE_SESSION_ROOT / (self.owner + '.json')).read_text())

    def phases(self):
        """Coordinator phases only (the lifecycle's own START, STOP and FINAL_INVENTORY receipts excluded)."""
        lifecycle = {'START', 'STOP', 'FINAL_INVENTORY'}
        return [r['phase'] for r in self.state()['phase_journal']['receipts'] if r['phase'] not in lifecycle]

    def lifecycle_phases(self):
        return [r['phase'] for r in self.state()['phase_journal']['receipts'] if r['phase'] in {'START', 'STOP', 'FINAL_INVENTORY'}]


def wait(event, what):
    assert event.wait(WAIT), what


def wrap_record(monkeypatch, after_phase, hook):
    original = life.record_passive_phase

    def record(owner, phase, evidence):
        receipt = original(owner, phase, evidence)
        if phase == after_phase:
            hook()
        return receipt
    monkeypatch.setattr(life, 'record_passive_phase', record)


def wrap_validate(monkeypatch, during_phase, hook):
    original = life._validate_passive_phase

    def validate(phase, evidence, journal):
        if phase == during_phase:
            hook()
        return original(phase, evidence, journal)
    monkeypatch.setattr(life, '_validate_passive_phase', validate)


@pytest.fixture
def h(monkeypatch, tmp_path):
    return Harness(monkeypatch, tmp_path)


# ------------------------------------------------------------ ordering ----
def test_stop_before_the_first_phase_record(h, monkeypatch):
    ready = h.ops['ready']

    def ready_then_stop(ctx):
        h.fire()
        wait(h.stop_returned, 'STOP did not return')
        return ready(ctx)
    h.ops['ready'] = ready_then_stop
    result = h.run()
    assert h.calls == ['start', 'stop'] and h.stop_results[0]['status'] == 'SUCCESS'
    assert h.phases() == []  # nothing recorded after the STOP was requested
    assert h.lifecycle_phases() == ['START', 'STOP', 'FINAL_INVENTORY']
    assert any('STOP' in f for f in result['failures'])
    assert result['status'] == 'CLOSED_INCOMPLETE' and result['session_state'] == 'CLOSED_INCOMPLETE'
    assert [a['status'] for a in result['stop_attempts']] == ['SUCCESS']


def test_stop_during_a_phase_record_waits_for_that_section_only(h, monkeypatch):
    def during_observations():
        h.fire()
        wait(h.gate.stop_waiting, 'STOP never waited for the gate')
        assert h.calls == ['start']  # the section still holds the OS mutexes: nothing reached the backend
    wrap_validate(monkeypatch, 'OBSERVATIONS', during_observations)
    result = h.run()
    assert h.calls == ['start', 'stop'] and h.gate.timeouts == 0
    assert h.phases()[-1] == 'OBSERVATIONS'  # the in-flight record completed; no later phase was admitted
    assert 'WORKER_CLOSE_UNCONFIRMED_AFTER_SUPERVISOR_STOP' in result['failures']
    assert result['status'] == 'CLOSED_INCOMPLETE' and result['session_state'] == 'CLOSED_INCOMPLETE'


def test_stop_after_a_phase_record_blocks_every_later_section(h, monkeypatch):
    def after_parameters():
        h.fire()
        wait(h.stop_returned, 'STOP did not return')
    wrap_record(monkeypatch, 'PARAMETERS_READ', after_parameters)
    result = h.run()
    assert h.phases() == ['READY_ARMABLE', 'MOTION_BINDING_V2', 'PARAMETERS_READ']
    assert h.state()['phase_journal'].get('worker_reservation_id') is None  # no worker slot after the STOP
    assert h.calls == ['start', 'stop'] and result['status'] == 'CLOSED_INCOMPLETE'


def test_late_worker_close_cannot_complete_after_the_supervisor_stop(h, monkeypatch):
    closed = []

    def close_while_stopping(ctx):
        h.fire()
        wait(h.stop_returned, 'STOP did not return')
        closed.append(ctx['worker_id'])
        return {'worker_id': ctx['worker_id'], 'closed': True}
    h.ops['close_worker'] = close_while_stopping
    result = h.run()
    assert closed == ['worker-1'] and h.calls == ['start', 'stop']
    assert 'WORKER_CLOSE' not in h.phases()  # the late close is never recorded as a completed phase
    assert any(f.startswith('WORKER_CLOSE:') for f in result['failures'])
    assert result['status'] == 'CLOSED_INCOMPLETE' and result['session_state'] == 'CLOSED_INCOMPLETE'


# ------------------------------------------------------- gate exhaustion --
def test_gate_exhaustion_is_redelivered_once_after_the_section_ends(h, monkeypatch):
    monkeypatch.setattr(life, 'PASSIVE_STOP_GATE_WAIT_S', 0.05)

    def section_outlives_the_gate_wait():
        h.fire()
        wait(h.gate.stop_timed_out, 'STOP gate wait did not expire')
        assert h.calls == ['start']
    wrap_validate(monkeypatch, 'OBSERVATIONS', section_outlives_the_gate_wait)
    result = h.run()
    first, second = result['stop_attempts']
    assert first['status'] == 'NOT_DELIVERED' and first['reason'] == 'PASSIVE_STOP_GATE_TIMEOUT' and not first['delivered']
    assert second['status'] == 'SUCCESS' and second['delivered']
    assert h.calls == ['start', 'stop'] and len(h.stop_results) == 1
    assert result['status'] == 'CLOSED_INCOMPLETE' and result['session_state'] == 'CLOSED_INCOMPLETE'


def test_gate_held_through_both_attempts_leaves_the_session_open_and_blocks_new_sessions(h, monkeypatch):
    monkeypatch.setattr(life, 'PASSIVE_STOP_GATE_WAIT_S', 0.05)
    ready = h.ops['ready']

    def hold_the_gate(ctx):
        assert h.gate.lock.acquire(blocking=False)  # a section that never ends during this run
        h.fire()
        wait(h.gate.stop_timed_out, 'STOP gate wait did not expire')
        return ready(ctx)
    h.ops['ready'] = hold_the_gate
    result = h.run()
    assert [a['status'] for a in result['stop_attempts']] == ['NOT_DELIVERED', 'NOT_DELIVERED']
    assert result['status'] == 'STOP_NOT_DELIVERED' and result['session_state'] == 'STARTED'  # never CLOSED
    assert h.calls == ['start']
    blocked = life.run_lifecycle('start', gui=False, profile='two_drones')
    assert blocked['status'] == 'BLOCKED' and 'passive rover session is open' in blocked['message']
    other = life.run_lifecycle('stop', gui=False, profile='two_drones')
    assert other['status'] == 'BLOCKED' and h.calls == ['start']
    h.gate.lock.release()
    own = life.run_lifecycle('stop', gui=False, profile='rover_only', passive_session_owner=h.owner)
    assert own['status'] == 'SUCCESS' and h.calls == ['start', 'stop']
    assert h.state()['state'] == 'CLOSED_INCOMPLETE'


# ----------------------------------------------------- concurrent STOPs --
def test_concurrent_stop_requests_reach_the_backend_once(h, monkeypatch):
    observe = h.ops['observe']
    barrier = threading.Barrier(3)

    def racing_stops(ctx):
        def fire():
            barrier.wait(WAIT)
            h.fire()
        threads = [threading.Thread(target=fire) for _ in range(2)]
        for t in threads:
            t.start()
        barrier.wait(WAIT)
        for t in threads:
            t.join(WAIT)
            assert not t.is_alive()
        wait(h.stop_returned, 'STOP did not return')
        return observe(ctx)
    h.ops['observe'] = racing_stops
    result = h.run()  # the finally path requests the STOP a third time
    assert h.calls == ['start', 'stop'] and len(h.stop_results) == 1
    assert len(result['stop_attempts']) == 1 and result['status'] == 'CLOSED_INCOMPLETE'


# ---------------------------------------------------- uncertain outcomes --
def test_uncertain_stop_is_preserved_and_never_redelivered(h, monkeypatch):
    original = life._backend

    def stop_then_lose_response(action, gui, descriptor, process, log_path):
        code = original(action, gui, descriptor, process, log_path)
        if action == 'stop':
            raise ConnectionError('synthetic response lost after the stop side effect')
        return code
    monkeypatch.setattr(life, '_backend', stop_then_lose_response)
    result = h.run()
    assert h.calls == ['start', 'stop'] and len(result['stop_attempts']) == 1
    assert result['status'] == 'UNCONFIRMED' and result['stop']['status'] == 'UNCONFIRMED'
    assert h.state()['state'] == 'UNCONFIRMED'
    again = life.run_lifecycle('start', gui=False, profile='two_drones')
    assert again['status'] == 'BLOCKED' and h.calls == ['start', 'stop']


def test_another_process_holding_the_os_mutex_is_never_bypassed(h, monkeypatch):
    lock_path = life.locks.LOCK_ROOT / 'v1.execution.lock'
    holder = subprocess.Popen([sys.executable, '-c', (
        'import fcntl,sys\n'
        f'f=open({str(lock_path)!r},"a+")\n'
        'fcntl.flock(f,fcntl.LOCK_EX)\n'
        'print("locked",flush=True)\n'
        'sys.stdin.read()\n')], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        ready = h.ops['ready']

        def stop_while_another_process_holds(ctx):
            assert holder.stdout.readline().strip() == 'locked'
            h.fire()
            wait(h.stop_returned, 'STOP did not return')
            return ready(ctx)
        h.ops['ready'] = stop_while_another_process_holds
        result = h.run()
        assert h.stop_results[0]['status'] == 'BLOCKED' and 'OS mutex' in h.stop_results[0]['message']
        assert result['status'] == 'STOP_NOT_DELIVERED' and len(result['stop_attempts']) == 1  # no in-process retry
        assert result['session_state'] == 'STARTED' and h.calls == ['start']
    finally:
        holder.stdin.close()
        holder.wait(WAIT)
    own = life.run_lifecycle('stop', gui=False, profile='rover_only', passive_session_owner=h.owner)
    assert own['status'] == 'SUCCESS' and h.calls == ['start', 'stop']


def test_policies_stay_closed_in_the_shipped_sources():
    """Read from the committed sources, independently of any fixture that patches the module attribute."""
    from pathlib import Path
    root = Path(life.__file__).resolve().parents[2]
    for path, name in (('gazebo/ros2_gazebo/simulation_lifecycle.py', 'PASSIVE_SCOPE_POLICY_ENABLED'),
                       ('gazebo/ros2_gazebo/rover_sitl_trial_policy.py', 'SITL_TRIAL_POLICY_ENABLED'),
                       ('gazebo/ros2_gazebo/rover_ground_executor.py', 'OPERATIONAL_ROVER_ENABLED')):
        assignments = [line for line in (root / path).read_text().splitlines() if line.startswith(name + ' =')]
        assert assignments == [name + ' = False'], (path, assignments)
