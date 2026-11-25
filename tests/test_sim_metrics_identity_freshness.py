"""Simulation metrics: vehicle identity, source freshness and clock integrity (no Docker, Gazebo or ROS).

Raw samples are SYNTHETIC, shaped like the sampler output (dense clocks, the rover_only rates of 03/11). They check
that no drone sample can satisfy a rover telemetry requirement, that a recently received old header is stale, that a
clock reset inside the window is detected, and that incomplete data never accredits a measurement.
"""
from __future__ import annotations

import copy
import itertools
import json
import types
from pathlib import Path

import pytest

from tools import rover_first_navigation as nav
from tools import rover_sim_metrics as metrics
from tools.rover_control import RoverControlError
from tests.test_rover_sitl_preparation import EXECUTION, LIFECYCLE

ROOT = Path(__file__).resolve().parents[1]
S = 10**9
BOOT = EXECUTION['container_boot_id']
CONTAINER = EXECUTION['persistent_identity']['container_id']
WALL0 = 70_000 * S
EPOCH = 1_793_728_000 * S
RTF = 0.6
VEHICLES = ('drone_01', 'drone_02', 'rover_01')
PROFILE_OF = {'drone_01': 'two_drones', 'drone_02': 'two_drones', 'rover_01': 'rover_only'}


def raw_sample(vehicle='rover_01', *, window=20.0, status_lag_s=0.0, clock_reset_at=None, clock_stops_at=None,
               last_status_stamp=None):
    """20 s wall window. Gazebo clock from 30 s sim, ArduPilot clock in epoch, both 50 Hz wall, RTF 0.6."""
    identity = metrics.vehicle_identity(vehicle)
    wall = lambda t: WALL0 + int(t * S)

    def clock(base):
        rows = []
        for i in range(int(window * 50)):
            t = i / 50
            if clock_stops_at is not None and t > clock_stops_at:
                break
            sim = base + int(t * RTF * S)
            if clock_reset_at is not None and t >= clock_reset_at:
                sim = base + int((t - clock_reset_at) * RTF * S)  # reset, then advances again
            rows.append([wall(t), sim])
        return rows

    gz, ap = clock(30 * S), clock(EPOCH)
    odometry = [[wall(t), 30 * S + int(t * RTF * S), {'frame_id': 'odom', 'child_frame_id': 'base_link'}]
                for t in (i / 30 for i in range(int(window * 30)))]
    status = [[wall(t), EPOCH + int(t * RTF * S) - int(status_lag_s * S),
               {'vehicle_type': identity['autopilot_vehicle_type'], 'armed': False, 'mode': 0, 'flying': False,
                'external_control': True, 'failsafe': []}] for t in (0.2 + i / 1.2 for i in range(int(window * 1.2)))]
    if last_status_stamp is not None:
        status[-1][1] = last_status_stamp
    navsat = [[wall(t), EPOCH + int(t * RTF * S), {'status': 2, 'latitude': -35.36, 'longitude': 149.16,
                                                   'altitude': 584.0}] for t in (i / 3 for i in range(int(window * 3)))]
    publishers = {name: [{**who, 'type': 'x'}] for name, who in identity['publishers'].items()}
    return {'wall_start_ns': wall(0), 'wall_end_ns': wall(window), 'boot_id': BOOT, 'topics': identity['topics'],
            'publishers': publishers,
            'seen': {'gazebo_clock': gz, 'ardupilot_clock': ap, 'odometry': odometry, 'status': status,
                     'navsat': navsat}}


STATS = {'Container': CONTAINER, 'CPUPerc': '291.11%', 'MemUsage': '914MiB / 15.5GiB'}


def summarize(raw, vehicle='rover_01', stats=STATS):
    return metrics.summarize(raw, stats, vehicle=metrics.vehicle_identity(vehicle))


def run_double(raw, calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd[:2])
        if cmd[1] == 'stats':
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(STATS), stderr='')
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(raw) + '\n', stderr='')
    return run


def start_record(profile, lifecycle=LIFECYCLE, **changes):
    return {'kind': 'SIMULATION_LIFECYCLE', 'owner_id': lifecycle, 'action': 'start', 'state': 'FINISHED',
            'profile': profile, **changes}


def acquire(vehicle='rover_01', *, raw=None, profile=None, record=None, calls=None):
    out = metrics.collect(CONTAINER, lifecycle_id=LIFECYCLE, vehicle_id=vehicle, run=run_double(raw or raw_sample(vehicle), calls),
                          inspect_execution=lambda: copy.deepcopy(EXECUTION),
                          lifecycle_reader=lambda _id: copy.deepcopy(record or start_record(profile or PROFILE_OF[vehicle])))
    raw_out, summary, binding = out
    return {'summary': summary, 'raw': raw_out, 'binding': binding}


def consume(sample):
    end = sample['raw']['wall_end_ns']
    return nav.cadence_from_metrics(sample, lifecycle_id=LIFECYCLE, environment_execution=EXECUTION,
                                    host_boot_id=BOOT, now_monotonic_ns=end + S)


# ---------------------------------------------------------------- positive --
def test_normal_rover_sample_is_measured_and_accepted_by_the_rover_consumer():
    sample = acquire('rover_01')
    summary = sample['summary']
    assert summary['accreditation'] == 'MEASURED' and summary['accreditation_reasons'] == []
    assert summary['vehicle'] == {'vehicle_id': 'rover_01', 'interface': 'v3', 'namespace': '/rover1'}
    assert summary['real_time_factor'] == pytest.approx(RTF, rel=1e-3)
    for name in metrics.STREAMS:
        stream = summary[name]
        assert stream['fresh'] and stream['receipt_fresh'] and stream['source_fresh'] and stream['problems'] == []
        assert stream['source_age_basis'] == 'SAME_DOMAIN_CLOCK' and stream['source_age_sim_s'] < 1.0
    parsed = consume(sample)
    assert parsed['container_id'] == CONTAINER and parsed['rtf'] == pytest.approx(RTF, rel=1e-3)
    assert parsed['status_hz_wall'] == pytest.approx(1.2, rel=0.05)


@pytest.mark.parametrize('vehicle', VEHICLES)
def test_each_declared_vehicle_is_measured_with_its_own_identity(vehicle):
    sample = acquire(vehicle)
    assert sample['summary']['accreditation'] == 'MEASURED'
    assert sample['binding']['vehicle']['vehicle_id'] == vehicle == sample['summary']['vehicle']['vehicle_id']
    assert sample['binding']['profile'] == PROFILE_OF[vehicle]


def test_container_load_is_labelled_as_whole_container_never_per_vehicle():
    load = acquire('drone_01')['summary']['container_load']
    assert load == {'scope': 'CONTAINER', 'basis': metrics.CONTAINER_LOAD_BASIS, 'per_vehicle': 'NOT_MEASURED',
                    'stats': STATS}
    assert 'CONTAINER_LOAD_UNAVAILABLE' in summarize(raw_sample(), stats=None)['accreditation_reasons']


# ------------------------------------------------------- vehicle identity --
@pytest.mark.parametrize('drone', ['drone_01', 'drone_02'])
def test_a_measured_drone_sample_never_satisfies_the_rover_consumer(drone):
    sample = acquire(drone, profile='two_drones_rover')
    assert sample['summary']['accreditation'] == 'MEASURED'  # a valid drone measurement...
    with pytest.raises(RoverControlError, match='not of rover_01'):
        consume(sample)  # ...that is never the rover's cadence


@pytest.mark.parametrize('drone', ['drone_01', 'drone_02'])
@pytest.mark.parametrize('relabel', ['binding', 'summary', 'both', 'all'])
def test_relabelled_drone_sample_is_refused(drone, relabel):
    sample = acquire(drone, profile='two_drones_rover')
    rover = metrics.public_identity(metrics.vehicle_identity('rover_01'))
    if relabel in ('binding', 'both', 'all'):
        sample['binding']['vehicle'] = copy.deepcopy(rover)
    if relabel in ('summary', 'both', 'all'):
        sample['summary']['vehicle'] = copy.deepcopy(rover)
    if relabel == 'all':  # topics too: the drone's own data stays wrong for the rover
        sample['raw']['topics'] = metrics.vehicle_identity('rover_01')['topics']
        sample['summary'] = summarize(sample['raw'], 'rover_01')
        assert sample['summary']['accreditation'] == 'NOT_ACCREDITED'
    with pytest.raises(RoverControlError, match='not of rover_01|not a fresh'):
        consume(sample)


@pytest.mark.parametrize('data_of,declared', [p for p in itertools.permutations(VEHICLES, 2)])
def test_data_of_one_vehicle_summarized_as_another_is_never_measured(data_of, declared):
    raw = raw_sample(data_of)
    out = summarize(raw, declared)
    assert out['accreditation'] == 'NOT_ACCREDITED'
    assert 'SAMPLED_TOPICS_ABSENT_OR_NOT_THE_VEHICLE_TOPICS' in out['accreditation_reasons']
    assert any(r.startswith('PUBLISHER_ABSENT_AMBIGUOUS_OR_FOREIGN') for r in out['accreditation_reasons'])


def test_rover_topics_carrying_a_copter_autopilot_are_refused():
    raw = raw_sample('rover_01')
    for row in raw['seen']['status']:
        row[2]['vehicle_type'] = 2  # ArduCopter on /ap/v3: miswired namespace
    out = summarize(raw)
    assert out['accreditation_reasons'] == ['AUTOPILOT_VEHICLE_TYPE_ABSENT_OR_NOT_THE_VEHICLE']


@pytest.mark.parametrize('case', ['foreign_node', 'second_publisher', 'none', 'absent_key', 'not_a_list'])
def test_publisher_identity_must_be_exactly_the_declared_node(case):
    raw = raw_sample('rover_01')
    if case == 'foreign_node':
        raw['publishers']['status'] = [{'node': 'ap_v1', 'namespace': '/', 'type': 'x'}]
    elif case == 'second_publisher':
        raw['publishers']['odometry'].append({'node': 'ros_gz_bridge', 'namespace': '/drone1', 'type': 'x'})
    elif case == 'none':
        raw['publishers']['navsat'] = []
    elif case == 'absent_key':
        del raw['publishers']['gazebo_clock']
    else:
        raw['publishers'] = None
    out = summarize(raw)
    assert out['accreditation'] == 'NOT_ACCREDITED'
    assert any(r.startswith('PUBLISHER_ABSENT_AMBIGUOUS_OR_FOREIGN') for r in out['accreditation_reasons'])


def test_missing_identity_or_undeclared_vehicle_is_never_measured():
    raw = raw_sample('rover_01')
    assert metrics.summarize(raw, STATS)['accreditation_reasons'] == ['VEHICLE_IDENTITY_UNDECLARED']
    del raw['topics']
    assert 'SAMPLED_TOPICS_ABSENT_OR_NOT_THE_VEHICLE_TOPICS' in summarize(raw)['accreditation_reasons']
    with pytest.raises(ValueError):
        metrics.vehicle_identity('drone_03')


def test_sampler_reporting_other_topics_is_not_a_sample():
    raw = raw_sample('rover_01')
    raw['topics'] = metrics.vehicle_identity('drone_01')['topics']
    with pytest.raises(RuntimeError, match='other topics'):
        acquire('rover_01', raw=raw)


@pytest.mark.parametrize('vehicle,profile', [('drone_01', 'rover_only'), ('drone_02', 'rover_only'),
                                             ('rover_01', 'two_drones')])
def test_vehicle_outside_the_active_lifecycle_profile_is_not_sampled(vehicle, profile):
    calls = []
    with pytest.raises(RuntimeError, match='not part of the active lifecycle profile'):
        acquire(vehicle, profile=profile, calls=calls)
    assert calls == []


@pytest.mark.parametrize('change', [{'action': 'stop'}, {'state': 'UNCONFIRMED'}, {'state': 'EXECUTING'},
                                    {'owner_id': '00000000-0000-4000-8000-000000000000'}, {'profile': None}])
def test_unconfirmed_or_foreign_lifecycle_record_is_not_an_active_profile(change):
    calls = []
    with pytest.raises(RuntimeError, match='not a confirmed START'):
        acquire('rover_01', record={**start_record('rover_only'), **change}, calls=calls)
    assert calls == []


def test_unreadable_lifecycle_record_is_unknown_not_absent():
    def unreadable(_id):
        raise FileNotFoundError('operation.json')
    calls = []
    with pytest.raises(RuntimeError, match='active profile is unknown'):
        metrics.collect(CONTAINER, lifecycle_id=LIFECYCLE, vehicle_id='rover_01', run=run_double(raw_sample(), calls),
                        inspect_execution=lambda: copy.deepcopy(EXECUTION), lifecycle_reader=unreadable)
    assert calls == []
    with pytest.raises(ValueError):
        metrics.lifecycle_operation('../escape')


def test_consumer_refuses_a_rover_sample_bound_to_a_drone_only_profile():
    sample = acquire('rover_01')
    sample['binding']['profile'] = 'two_drones'
    with pytest.raises(RoverControlError, match='not of rover_01'):
        consume(sample)


# -------------------------------------------------------------- freshness --
def test_recently_received_old_header_is_stale_and_refused():
    sample = acquire('rover_01', raw=raw_sample('rover_01', status_lag_s=5.0))
    status = sample['summary']['status']
    assert status['receipt_fresh'] is True and status['source_fresh'] is False and status['fresh'] is False
    assert status['source_age_sim_s'] == pytest.approx(5.0, abs=0.6)
    assert 'STREAM_NOT_FRESH:status' in sample['summary']['accreditation_reasons']
    with pytest.raises(RoverControlError, match='not a fresh'):
        consume(sample)


def test_clock_reset_inside_the_window_is_detected_although_the_extremes_advance():
    raw = raw_sample('rover_01', clock_reset_at=12.0)
    gz = raw['seen']['gazebo_clock']
    assert gz[-1][1] > gz[0][1]  # first/last alone would look like normal progress
    out = summarize(raw)
    assert out['clocks']['gazebo']['reason'] == 'CLOCK_REGRESSION_OR_RESET' and out['clocks']['gazebo']['regressions'] == 1
    assert out['real_time_factor'] is None and out['real_time_factor_basis'] == 'UNKNOWN'
    assert out['odometry']['source_age_basis'] == 'NOT_ACCREDITED_CLOCK_CLOCK_REGRESSION_OR_RESET'
    assert out['odometry']['fresh'] is False and out['accreditation'] == 'NOT_ACCREDITED'


def test_a_clock_that_stopped_cannot_make_old_messages_look_recent():
    out = summarize(raw_sample('rover_01', clock_stops_at=5.0))
    for name in metrics.STREAMS:
        assert out[name]['source_age_basis'] == 'NOT_ACCREDITED_CLOCK_STALE' and out[name]['fresh'] is False
    assert out['accreditation'] == 'NOT_ACCREDITED'


@pytest.mark.parametrize('stamp,problem', [(0, 'MISSING_HEADER_STAMP'), (-1, 'MISSING_HEADER_STAMP'),
                                           (EPOCH, 'HEADER_STAMP_REGRESSION')])
def test_missing_or_regressive_header_stamps_are_not_fresh(stamp, problem):
    out = summarize(raw_sample('rover_01', last_status_stamp=stamp))
    assert problem in out['status']['problems'] and out['status']['fresh'] is False
    assert out['accreditation'] == 'NOT_ACCREDITED'


def test_stamp_ahead_of_its_clock_is_not_comparable():
    raw = raw_sample('rover_01')
    raw['seen']['status'][-1][1] += 30 * S
    out = summarize(raw)
    assert out['status']['source_age_basis'] == 'NOT_COMPARABLE_STAMP_OUTSIDE_CLOCK_RANGE'
    assert out['status']['source_age_sim_s'] is None and out['status']['fresh'] is False


@pytest.mark.parametrize('damage', ['row_type', 'stamp_float', 'receipt_order', 'clock_float', 'clock_receipt_order'])
def test_malformed_rows_are_never_fresh_or_measured(damage):
    raw = raw_sample('rover_01')
    seen = raw['seen']
    if damage == 'row_type':
        seen['odometry'][3] = 'x'
    elif damage == 'stamp_float':
        seen['odometry'][-1][1] = float(seen['odometry'][-1][1])
    elif damage == 'receipt_order':
        seen['odometry'][-1][0] = seen['odometry'][0][0]
    elif damage == 'clock_float':
        seen['gazebo_clock'][5][1] = 1.5
    else:
        seen['gazebo_clock'][-1][0] = seen['gazebo_clock'][0][0]
    out = summarize(raw)
    assert out['accreditation'] == 'NOT_ACCREDITED' and out['odometry']['fresh'] is False


def test_receipt_older_than_the_wall_limit_is_stale():
    raw = raw_sample('rover_01')
    raw['wall_end_ns'] += 3 * S
    out = summarize(raw)
    assert all(out[name]['receipt_fresh'] is False for name in metrics.STREAMS)
    assert out['accreditation'] == 'NOT_ACCREDITED'


# -------------------------------------------------------------- history --
def test_sealed_03_11_rover_metrics_keep_their_rates_but_are_not_accredited_today():
    sealed = json.loads((ROOT / 'simulation/ros2_gazebo/results/rover_only_binding_final_2026_11_03/metrics.stdout').read_text())
    out = summarize(sealed['raw'], stats=sealed['summary']['docker_stats'])
    # Same rates and RTF as recorded, and the real stream ages are well inside the limits...
    assert out['real_time_factor'] == pytest.approx(0.606, abs=1e-3)
    assert out['status']['rate_per_wall_s'] == pytest.approx(1.1999, abs=1e-3)
    assert all(out[name]['fresh'] for name in metrics.STREAMS)
    # ...but the file predates topic and publisher identity: it can never accredit a measurement.
    assert out['accreditation'] == 'NOT_ACCREDITED'
    assert 'SAMPLED_TOPICS_ABSENT_OR_NOT_THE_VEHICLE_TOPICS' in out['accreditation_reasons']
