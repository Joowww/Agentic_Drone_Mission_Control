"""Offline tests for the first multi-waypoint .plan route (25/11/2026). No Docker, no ROS, no START."""
import hashlib
import json
import math
from pathlib import Path

import pytest

from mission_control.persistence.artifact_store import fingerprint
from ros2_gazebo import rover_demo_control as demo
from ros2_gazebo import rover_control as control, rover_ros2_adapter as ros
from ros2_gazebo import rover_plan_route as pr
from tests.test_rover_control import Clock, observation
from tests.test_rover_demo_control import BIND

START = (0.0, -3.0)
ROUTE = [(0.0, -2.0), (1.0, -2.0), (1.0, -1.0)]
H01 = Path('/home/joelm/tfg-supervisor-runs/out/SUP-20261124T215735Z-9c3e8ce770/plans/rover.plan')
RUNWAY = Path('/home/joelm/TFG/ardupilot_ros2_ws/install/ardupilot_gz_gazebo/share/ardupilot_gz_gazebo/worlds/runway.sdf')


def plan(**over):
    return pr.synthetic_plan(START, over.pop('waypoints', ROUTE), **over)


def mutate(data, fn):
    doc = json.loads(data); fn(doc); return json.dumps(doc).encode()


# ---------------------------------------------------------------- geometry and validation

@pytest.mark.skipif(not RUNWAY.exists(), reason='runway world absent')
def test_world_origin_is_the_runway_world_origin():
    text = RUNWAY.read_text()
    assert f"<latitude_deg>{pr.WORLD_ORIGIN['latitude_deg']}</latitude_deg>" in text
    assert f"<longitude_deg>{pr.WORLD_ORIGIN['longitude_deg']}</longitude_deg>" in text
    assert '<heading_deg>0</heading_deg>' in text


def test_geo_local_roundtrip_is_sub_millimetre():
    for x, y in [START, *ROUTE, (30.0, 5.0)]:
        assert math.dist(pr.to_local(*pr.to_geo(x, y)), (x, y)) < 1e-3


@pytest.mark.skipif(not H01.exists(), reason='session-h01 plan absent')
def test_session_h01_rover_plan_maps_to_the_known_gazebo_points_and_is_rejected_intact():
    before = hashlib.sha256(H01.read_bytes()).hexdigest()
    doc = json.loads(H01.read_bytes())['mission']
    pts = [pr.to_local(i['params'][4], i['params'][5]) for i in doc['items'] if i['command'] == 16]
    assert [tuple(round(v, 1) for v in p) for p in pts] == [(-30.0, 5.0), (-0.0, 5.0), (29.9, 5.0), (-0.0, -8.0)]
    with pytest.raises(pr.PlanRouteError) as err:
        pr.plan_to_route(H01.read_bytes(), start_xy=START)
    msg = str(err.value)
    assert 'CRUISE_SPEED_NOT_WITHIN_LIMIT' in msg and 'SPEED_CHANGE_NOT_WITHIN_LIMIT' in msg
    assert 'PLANNED_HOME_NOT_THE_ACCREDITED_START' in msg and 'LEG_LENGTH_OUT_OF_ENVELOPE' in msg
    assert hashlib.sha256(H01.read_bytes()).hexdigest() == before == '1cc10a728ef039017514564d9ab9efcbd7b8cb85d55c9c3da9dba34ce08d3de9'


def test_first_route_builds_three_one_metre_legs_with_two_90_degree_turns():
    data = plan()
    route = pr.plan_to_route(data, start_xy=START)
    assert route['plan_sha256'] == hashlib.sha256(data).hexdigest()
    assert [round(l['length_m'], 3) for l in route['legs']] == [1.0, 1.0, 1.0]
    assert [round(t, 3) for t in route['turns_rad']] == [round(math.pi / 2, 3)] * 2
    wps = route['waypoints']
    assert [(round(w['x_m'], 3), round(w['y_m'], 3)) for w in wps] == ROUTE
    assert round(wps[0]['yaw_rad'], 3) == 0.0 and round(wps[1]['yaw_rad'], 3) == round(math.pi / 2, 3)
    assert wps[-1]['final'] and not wps[0]['final'] and route['transformed'] is True
    assert route['route_sha256'] == fingerprint({k: v for k, v in route.items() if k != 'route_sha256'})


@pytest.mark.parametrize('fn,reason', [
    (lambda d: d['mission']['items'].append({'type': 'SimpleItem', 'command': 21, 'frame': 3, 'params': [0] * 7, 'autoContinue': True}), 'COMMAND_UNSUPPORTED'),
    (lambda d: d['mission']['items'][1].update(frame=0), 'WAYPOINT_FRAME_UNSUPPORTED'),
    (lambda d: d['mission']['items'][1]['params'].__setitem__(6, 5), 'WAYPOINT_ALTITUDE_NOT_ZERO'),
    (lambda d: d['mission']['items'][0]['params'].__setitem__(1, 0.2), 'SPEED_CHANGE_NOT_WITHIN_LIMIT'),
    (lambda d: d['mission'].update(cruiseSpeed=1.0), 'CRUISE_SPEED_NOT_WITHIN_LIMIT'),
    (lambda d: d['mission']['items'].pop(0), 'EXPLICIT_DO_CHANGE_SPEED_REQUIRED'),
    (lambda d: d['mission'].update(vehicleType=2), 'NOT_AN_ARDUROVER_PLAN'),
    (lambda d: d['mission']['items'][1]['params'].__setitem__(0, 5), 'WAYPOINT_HOLD_OR_RADIUS_UNSUPPORTED'),
    (lambda d: d['geoFence']['circles'].append({}), 'GEOFENCE_OR_RALLY_NOT_SUPPORTED'),
])
def test_incompatible_plans_are_rejected_never_rewritten(fn, reason):
    with pytest.raises(pr.PlanRouteError, match=reason):
        pr.plan_to_route(mutate(plan(), fn), start_xy=START)


def test_start_must_be_the_accredited_start_and_legs_within_the_envelope():
    with pytest.raises(pr.PlanRouteError, match='PLANNED_HOME_NOT_THE_ACCREDITED_START'):
        pr.plan_to_route(plan(), start_xy=(0.0, -2.7))
    with pytest.raises(pr.PlanRouteError, match='LEG_LENGTH_OUT_OF_ENVELOPE'):
        pr.plan_to_route(plan(waypoints=[(0.0, -1.5)]), start_xy=START)
    with pytest.raises(pr.PlanRouteError, match='LEG_LENGTH_OUT_OF_ENVELOPE'):
        pr.plan_to_route(plan(waypoints=[(0.0, -2.9)]), start_xy=START)


def test_route_budget_uses_measured_rtf_and_is_bounded():
    route = pr.plan_to_route(plan(), start_xy=START)
    budget = pr.control_budget_s(route, max_forward_mps=.10, max_yaw_rate_rad_s=.20, rtf=.66,
                                 dwell_intermediate_s=1., dwell_final_s=3.)
    assert 80 < budget < 120
    with pytest.raises(pr.PlanRouteError):
        pr.control_budget_s(route, max_forward_mps=.10, max_yaw_rate_rad_s=.20, rtf=0.,
                            dwell_intermediate_s=1., dwell_final_s=3.)


# ---------------------------------------------------------------- execution in a realistic 2-D ArduRover model

def quat(yaw):
    return (0., 0., math.sin(yaw / 2), math.cos(yaw / 2))


class Rover2D:
    """Skid-steer ArduRover model: flying == armed; velocity 1 m/s^2 and yaw-rate 1 rad/s^2 tracking of the GUIDED
    setpoint; moves only armed + GUIDED; Status every `period` seconds. Optional faults per test."""
    def __init__(self, period=.77, fault=None, x=0., y=-3., yaw=math.pi / 2):
        self.clock = Clock(); self.clock.sleep = self.sleep
        self.x, self.y, self.yaw, self.v, self.w = x, y, yaw, 0., 0.
        self.cmd_v = self.cmd_w = 0.; self.mode = 0; self.armed = False
        self.commands = []; self.closed = False; self.i = 0; self.period = period; self.fault = fault
        self.session = self; self.trace = []

    def sleep(self, dt):
        steps = max(1, int(dt / .01))
        for _ in range(steps):
            on = self.armed and self.mode == 15
            gv, gw = (self.cmd_v, self.cmd_w) if on else (0., 0.)
            self.v += max(-.01, min(.01, gv - self.v)); self.w += max(-.01, min(.01, gw - self.w))
            h = dt / steps
            self.yaw += self.w * h; self.x += self.v * math.cos(self.yaw) * h; self.y += self.v * math.sin(self.yaw) * h
            if self.fault == 'drift' and on and self.v > .05:
                self.x += .08 * h  # strong lateral push the heading controller cannot absorb -> corridor breach
            self.clock.now += h
        self.trace.append((self.x, self.y))

    def probe(self, **kw):
        return {}

    def observe(self, **kw):
        self.sleep(self.period); self.i += 1
        changes = {}
        if self.fault == 'telemetry' and self.i == 30:
            changes['received_monotonic_s'] = self.clock.now - 10
        return observation(self.clock, self.i, position_m=(self.x, self.y, 0.), orientation_xyzw=quat(self.yaw),
                           mode=self.mode, armed=self.armed, flying=self.armed, linear_mps=(self.v, 0., 0.),
                           angular_rad_s=(0., 0., self.w),
                           observation_provenance_sha256=fingerprint(__import__('dataclasses').asdict(BIND)),
                           pose_covariance=(0.,) * 36, twist_covariance=(0.,) * 36, **changes)
    current = observe

    def exchange(self, command, **kw):
        self.commands.append(command); p = command['payload']
        if command['endpoint'] == ros.MODE:
            self.mode = p['mode']; self.cmd_v = self.cmd_w = 0.
            return control.Reply(True, 0, {'status': True, 'curr_mode': self.mode})
        if command['endpoint'] == ros.DISARM:
            self.armed = p['arm']; return control.Reply(True, 0, {'result': True})
        self.cmd_v = p['twist']['linear']['x']; self.cmd_w = p['twist']['angular']['z']
        assert self.cmd_v <= .10 + 1e-9 and abs(self.cmd_w) <= .20 + 1e-9
        return control.Reply(True, 0)

    def close(self):
        self.closed = True


def contract(data=None, leg_timeout=45.):
    route = pr.plan_to_route(data or plan(), start_xy=START)
    return {'route': route, 'leg_timeout_s': leg_timeout}


@pytest.mark.parametrize('period', [.77, 1.0, 1.3])
def test_three_waypoints_arrive_in_order_with_pivot_turns_inside_the_corridor(period):
    rover = Rover2D(period)
    r = demo._consume_route({'phase': 'PREPARING'}, BIND, lambda j: rover, contract())
    assert r['movement_success'], (r.get('error'), [(l['status'], l.get('error_evidence')) for l in r['legs']])
    assert [l['status'] for l in r['legs']] == ['ARRIVED_STATIONARY_GUIDED'] * 2 + ['STOP_OBSERVED']
    assert all(l['arrival_error_m'] <= .15 for l in r['legs'])
    assert all(l['max_lateral_m'] <= .15 and l['max_speed_mps'] <= .10 + 1e-9 for l in r['legs'])
    assert r['finalization']['status'] == 'DISARMED_STATIONARY_OBSERVED' and r['stopped_dwell_s'] >= 3.
    modes = [c['payload']['mode'] for c in rover.commands if c['endpoint'] == ros.MODE]
    arms = [c['payload']['arm'] for c in rover.commands if c['endpoint'] == ros.DISARM]
    assert modes == [15, 4] and arms == [True, False]      # GUIDED once, HOLD only at the end
    assert not rover.armed and rover.mode == 4 and rover.closed
    assert math.dist((rover.x, rover.y), ROUTE[-1]) <= .15


@pytest.mark.parametrize('fault', ['drift', 'telemetry'])
def test_corridor_breach_or_stale_telemetry_stops_holds_and_disarms(fault):
    rover = Rover2D(fault=fault)
    r = demo._consume_route({'phase': 'PREPARING'}, BIND, lambda j: rover, contract())
    assert not r['movement_success'] and r['status'] in ('FAILED', 'UNCONFIRMED')
    assert rover.mode == 4 and not rover.armed and rover.closed
    assert any(c['endpoint'] == ros.DISARM and c['payload']['arm'] is False for c in rover.commands)


def test_leg_timeout_stops_holds_and_disarms():
    rover = Rover2D()
    r = demo._consume_route({'phase': 'PREPARING'}, BIND, lambda j: rover, contract(leg_timeout=16.))
    evidence = json.dumps(r['legs'][0].get('error_evidence'))
    assert not r['movement_success'] and ('GOAL_TIMEOUT' in evidence or 'deadline' in evidence)
    assert r['legs'][0]['status'] != 'ARRIVED_STATIONARY_GUIDED' and len(r['legs']) == 1
    assert rover.mode == 4 and not rover.armed


def test_wrong_accredited_start_refuses_before_guided():
    rover = Rover2D(x=0.3)
    r = demo._consume_route({'phase': 'PREPARING'}, BIND, lambda j: rover, contract())
    assert 'Route start differs' in r['error'] and not any(c['endpoint'] == ros.MODE and c['payload']['mode'] == 15
                                                            for c in rover.commands)


# ---------------------------------------------------------------- scope / budgets / dispatch

def test_route_contract_binds_plan_hash_and_derives_budgets_inside_the_existing_caps():
    from ros2_gazebo import rover_demo_target as t
    data = plan()
    c = t.route_contract(data)
    assert c['plan_sha256'] == hashlib.sha256(data).hexdigest() == c['route']['plan_sha256']
    assert c['leg_timeout_s'] <= demo.LIMITS.max_duration_s and c['min_rtf'] == .5
    assert t.ROUTE_PREP_S + c['control_budget_s'] <= 220 and c['trial_deadline_s'] < 225 and c['launch_timeout_s'] <= 270


def test_route_that_does_not_fit_one_start_is_refused():
    from ros2_gazebo import rover_demo_target as t
    long = plan(waypoints=[(0, -2), (1, -2), (1, -1), (0, -1), (0, 0)])
    with pytest.raises(Exception, match='225 s motion window|Leg needs'):
        t.route_contract(long)


def test_launch_budget_is_bounded_and_defaults_to_the_accredited_150_s():
    from ros2_gazebo import rover_demo_target as t
    sid = '11111111-2222-4333-8444-555555555555'
    assert ' 150s python3 -B /demo/config/diagnostic_runtime.py' in t.passive_payload(sid, diagnostic=True)
    assert ' 270s python3' in t.passive_payload(sid, diagnostic=True, diagnostic_timeout_s=270)
    with pytest.raises(Exception):
        t.passive_payload(sid, diagnostic=True, diagnostic_timeout_s=400)


def test_route_needs_the_combined_motion_start():
    from ros2_gazebo import rover_demo_target as t
    for kw in ({'diagnostic': True, 'parameter_trial': True}, {'control_trial': True, 'parameter_trial': True}):
        with pytest.raises(Exception, match='combined motion START'):
            t.prepare('start', route_plan=plan(), **kw)


def test_run_dispatches_route_scopes_to_the_route_consumer():
    import inspect
    src = inspect.getsource(demo.run)
    assert "if 'route_contract' in scope:" in src and '_consume_route(context, binding, adapter_factory' in src
    assert "cadence['rtf']>=scope['route_contract']['min_rtf']" in src
