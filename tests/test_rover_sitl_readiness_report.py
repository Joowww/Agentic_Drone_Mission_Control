"""Environment inventory cannot be mistaken for motion approval or observed completion."""
from datetime import datetime, timezone

import pytest

from mission_control.planning.agents.rover import sitl_readiness_feedback
from mission_control.execution.rover_request import feedback_event
from tools.rover_sitl_readiness import assess


def report(**policies):
    return assess(container={'state': {'Running': False}}, binding={'status': 'UNKNOWN', 'bound': False},
                  policies={'passive_start': False, 'operational_execution': False, 'sitl_trial': False, **policies})


def test_current_blocker_categories_are_separate_from_vehicle_movement():
    result = report()
    assert {'SIMULATION_CONTAINER_NOT_RUNNING_OR_UNKNOWN', 'NO_CURRENT_SIMULATION_BINDING',
            'ROVER_ONLY_START_PROMOTION_DISABLED', 'ALL_ROVER_MOVEMENT_POLICIES_DISABLED'} <= set(result['blockers'])
    assert result['measured_displacement_m'] is None and result['stop_verified'] is False
    assert result['movement_authorized'] is False and result['commands_sent'] == 0


def test_running_simulation_and_enabled_policies_do_not_approve_a_trial():
    result = assess(container={'state': {'Running': True}}, binding={'status': 'BOUND', 'bound': True},
                    policies={'passive_start': True, 'operational_execution': True, 'sitl_trial': True})
    assert result['status'] == 'BLOCKED' and len(result['blockers']) == 2
    assert not result['movement_authorized']


def test_rover_agent_reports_actual_blockers_through_existing_refusal_contract():
    feedback = sitl_readiness_feedback(report())
    event = feedback_event(feedback, task_id='GROUND_rover_01', at=datetime.now(timezone.utc))
    assert event['type'] == 'GROUND_TASK_REFUSED_BY_EXECUTOR'
    assert 'ROVER_ONLY_START_PROMOTION_DISABLED' in feedback['error']
    assert event['physical_effect'] is False


@pytest.mark.parametrize('value', [{}, None, {'schema': 'tfg.rover.sitl-readiness/1', 'status': 'COMPLETED'},
                                    {'schema': 'tfg.rover.sitl-readiness/1', 'status': 'READY', 'vehicle_id': 'rover_01'}])
def test_environment_report_cannot_claim_execution_success(value):
    assert sitl_readiness_feedback(value)['status'] == 'REFUSED'


def test_disabled_public_start_gate_runs_before_process_or_reservation_access(monkeypatch):
    from tools import simulation_lifecycle as lifecycle
    def tripwire(*args, **kwargs):
        raise AssertionError('side effect attempted before rejection')
    monkeypatch.setattr(lifecycle, 'PASSIVE_SCOPE_POLICY_ENABLED', False)
    monkeypatch.setattr(lifecycle.subprocess, 'run', tripwire)
    monkeypatch.setattr(lifecycle.subprocess, 'Popen', tripwire)
    monkeypatch.setattr(lifecycle.locks, 'file_mutex', tripwire)
    result = lifecycle.run_lifecycle('start', gui=False, profile='rover_only')
    assert result['status'] == 'BLOCKED' and not result['success']
    assert 'promotion gate is disabled' in result['message']
