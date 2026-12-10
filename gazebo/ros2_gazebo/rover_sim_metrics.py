"""Read-only performance and readiness metrics for one declared simulated vehicle (rover by default).

Four time bases are kept apart and never subtracted across domains:
- host wall time (monotonic receipt of each message, in the container's clock);
- Gazebo simulated time (/<robot>/clock, bridged from gz /clock): domain of odometry stamps;
- ArduPilot time (/ap/<interface>/clock, AP_DDS): domain of /ap/<interface> message stamps;
- message header stamps, compared only with the clock of their own domain.
Two ages are reported per stream and never merged: the RECEIPT age (end of window minus the host receipt of the
newest message) and the SOURCE age (simulated time elapsed since its header stamp, measured with the newest clock
of the same domain, which must itself have been received fresh). A recent receipt of an old header is stale; a
stamp that cannot be placed against a fresh clock of its own domain is NOT_ACCREDITED, never given an invented
time. A clock that goes backwards (reset or regression) invalidates the
real-time factor and every stream stamped in its domain.
The sample names the vehicle, the topics actually subscribed and their publishers; a summary is MEASURED only
when that identity matches the declared profile vehicle and every stream is complete and fresh.
docker stats is one snapshot of the WHOLE container (all vehicles, Gazebo, agents): never a per-vehicle load.
No service calls, mode changes, arming or publications; ROS subscriptions only.
AP_DDS exposes neither EKF flags nor pre-arm reasons, so both are NOT_EXPOSED.
"""
import argparse
import json
import subprocess
from pathlib import Path
from uuid import UUID

SCHEMA = 'tfg.rover.sim-metrics/3'
# Binds a sample to the lifecycle that asked for it, the exact container execution it was taken in, the active
# profile of that lifecycle and the declared vehicle whose topics were sampled.
BINDING_SCHEMA = 'tfg.rover.sim-metrics-binding/2'
MAX_WALL_AGE_S = 1.0       # newest receipt vs end of window; older means the stream is stale
MAX_SOURCE_AGE_SIM_S = 1.0  # newest same-domain clock minus the header stamp; older means an old message
DOMAIN_TOLERANCE_S = 1.0   # stamp must lie within its clock's observed range +- this
STREAMS = {  # stream -> (topic suffix, clock domain of its header stamps)
    'odometry': ('odometry', 'gazebo'),
    'status': ('status', 'ardupilot'),
    'navsat': ('navsat', 'ardupilot'),
}
CLOCKS = {'gazebo': 'gazebo_clock', 'ardupilot': 'ardupilot_clock'}
# ardupilot_msgs/Status.vehicle_type published by AP_DDS for each SITL executable (APM_ROVER=1, ARDUCOPTER=2);
# rover_01 = 1 is what ros2_gazebo.rover_control and the passive journal already require.
AUTOPILOT_VEHICLE_TYPE = {'ardurover': 1, 'arducopter': 2}
CONTAINER_LOAD_BASIS = 'DOCKER_STATS_SINGLE_SNAPSHOT_WHOLE_CONTAINER'


def vehicle_identity(vehicle_id):
    """Topics, publishers and autopilot type of a declared profile vehicle; nothing else is ever sampled.

    Publisher identities are the ones the rover's MotionBinding resolved live (status: node ap_<interface> in /,
    odometry: ros_gz_bridge in /<robot>); the drones follow the same launch (03/11 node list: /ap_v1, /ap_v2,
    /drone1/ros_gz_bridge, /drone2/ros_gz_bridge). Clock publishers are expected from the same two nodes.
    """
    from ros2_gazebo.simulation_profiles import get_profile
    for vehicle in get_profile('two_drones_rover').vehicles:
        if vehicle.vehicle_id == vehicle_id:
            namespace = '/' + vehicle.robot_name
            autopilot = {'node': 'ap_' + vehicle.interface, 'namespace': '/'}
            bridge = {'node': 'ros_gz_bridge', 'namespace': namespace}
            return {'vehicle_id': vehicle.vehicle_id, 'interface': vehicle.interface, 'namespace': namespace,
                    'autopilot_vehicle_type': AUTOPILOT_VEHICLE_TYPE[vehicle.sitl_executable],
                    'topics': {'gazebo_clock': namespace + '/clock', 'ardupilot_clock': f'/ap/{vehicle.interface}/clock',
                               'odometry': namespace + '/odometry', 'status': f'/ap/{vehicle.interface}/status',
                               'navsat': f'/ap/{vehicle.interface}/navsat'},
                    'publishers': {'gazebo_clock': bridge, 'ardupilot_clock': autopilot, 'odometry': bridge,
                                   'status': autopilot, 'navsat': autopilot}}
    raise ValueError('Unknown simulated vehicle: ' + str(vehicle_id))


def public_identity(identity):
    return {k: identity[k] for k in ('vehicle_id', 'interface', 'namespace')}


def vehicle_topics(vehicle_id):
    """(AP_DDS interface, Gazebo namespace) of a declared profile vehicle."""
    identity = vehicle_identity(vehicle_id)
    return identity['interface'], identity['namespace']


SAMPLER = r'''
import json, sys, time
cfg = json.load(sys.stdin)
import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
from rosgraph_msgs.msg import Clock
from nav_msgs.msg import Odometry
from sensor_msgs.msg import NavSatFix
from ardupilot_msgs.msg import Status
rclpy.init(); node = rclpy.create_node('tfg_rover_metrics_probe')
qos = QoSProfile(depth=50, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE)
seen = {'gazebo_clock': [], 'ardupilot_clock': [], 'odometry': [], 'status': [], 'navsat': []}
def stamp(m): return m.sec * 10**9 + m.nanosec
node.create_subscription(Clock, cfg['gazebo_clock'], lambda m: seen['gazebo_clock'].append((time.monotonic_ns(), stamp(m.clock))), qos)
node.create_subscription(Clock, cfg['ardupilot_clock'], lambda m: seen['ardupilot_clock'].append((time.monotonic_ns(), stamp(m.clock))), qos)
node.create_subscription(Odometry, cfg['odometry'], lambda m: seen['odometry'].append((time.monotonic_ns(), stamp(m.header.stamp),
    {'frame_id': m.header.frame_id, 'child_frame_id': m.child_frame_id})), qos)
node.create_subscription(Status, cfg['status'], lambda m: seen['status'].append((time.monotonic_ns(), stamp(m.header.stamp),
    {'vehicle_type': m.vehicle_type, 'armed': m.armed, 'mode': m.mode, 'flying': m.flying,
     'external_control': m.external_control, 'failsafe': list(m.failsafe)})), qos)
node.create_subscription(NavSatFix, cfg['navsat'], lambda m: seen['navsat'].append((time.monotonic_ns(), stamp(m.header.stamp),
    {'status': m.status.status, 'latitude': m.latitude, 'longitude': m.longitude, 'altitude': m.altitude})), qos)
start = time.monotonic_ns(); deadline = time.monotonic() + cfg['window_s']
while time.monotonic() < deadline:
    rclpy.spin_once(node, timeout_sec=0.05)
end = time.monotonic_ns()
topics = {k: cfg[k] for k in seen}
publishers = {k: [{'node': i.node_name, 'namespace': i.node_namespace, 'type': i.topic_type}
                  for i in node.get_publishers_info_by_topic(cfg[k])] for k in seen}
node.destroy_node(); rclpy.shutdown()
boot_id = open('/proc/sys/kernel/random/boot_id').read().strip()  # host kernel boot: binds the monotonic times
print(json.dumps({'wall_start_ns': start, 'wall_end_ns': end, 'boot_id': boot_id, 'topics': topics,
                  'publishers': publishers, 'seen': seen}))
'''


def _int(value):
    return type(value) is int


def _clock(rows):
    if not isinstance(rows, list) or any(not isinstance(r, (list, tuple)) or len(r) < 2 for r in rows):
        return {'messages': None, 'real_time_factor': None, 'valid': False, 'reason': 'MALFORMED_CLOCK_ROWS'}
    if any(not _int(r[0]) or not _int(r[1]) or r[1] < 0 for r in rows):
        return {'messages': len(rows), 'real_time_factor': None, 'valid': False, 'reason': 'MISSING_OR_INVALID_CLOCK_STAMP'}
    if any(b[0] < a[0] for a, b in zip(rows, rows[1:])):
        return {'messages': len(rows), 'real_time_factor': None, 'valid': False, 'reason': 'RECEIPT_ORDER_REGRESSION'}
    regressions = sum(1 for a, b in zip(rows, rows[1:]) if b[1] < a[1])
    if regressions:
        # Comparing only the extremes would hide a reset inside the window.
        return {'messages': len(rows), 'real_time_factor': None, 'valid': False, 'regressions': regressions,
                'reason': 'CLOCK_REGRESSION_OR_RESET', 'first_ns': rows[0][1], 'last_ns': rows[-1][1]}
    if len(rows) < 2:
        return {'messages': len(rows), 'real_time_factor': None, 'valid': False, 'reason': 'FEWER_THAN_TWO_CLOCK_MESSAGES',
                'absent': True}
    sim_s = (rows[-1][1] - rows[0][1]) / 1e9
    wall_s = (rows[-1][0] - rows[0][0]) / 1e9
    rtf = sim_s / wall_s if wall_s > 0 and sim_s > 0 else None
    out = {'messages': len(rows), 'sim_advance_s': sim_s, 'wall_span_s': wall_s, 'real_time_factor': rtf,
           'regressions': 0, 'first_ns': rows[0][1], 'last_ns': rows[-1][1], 'last_receipt_ns': rows[-1][0],
           'valid': rtf is not None}
    if rtf is None:
        out['reason'] = 'CLOCK_DID_NOT_ADVANCE'
    return out


def _stream(rows, clock, wall_end_ns, wall_s):
    if not isinstance(rows, list) or not rows:
        return {'messages': 0, 'reason': 'NO_MESSAGES_IN_WINDOW', 'fresh': False, 'valid': False,
                'source_age_basis': 'NOT_ACCREDITED_NO_MESSAGES'}
    if any(not isinstance(r, (list, tuple)) or len(r) < 2 or not _int(r[0]) or not _int(r[1]) for r in rows):
        return {'messages': len(rows), 'reason': 'MALFORMED_ROWS', 'fresh': False, 'valid': False,
                'source_age_basis': 'NOT_ACCREDITED_MALFORMED'}
    problems = []
    stamps = [r[1] for r in rows]
    if any(stamp < 0 for stamp in stamps) or stamps[-1] == 0:
        problems.append('MISSING_HEADER_STAMP')  # an unset header (0) cannot date the newest message
    if any(b[0] < a[0] for a, b in zip(rows, rows[1:])):
        problems.append('RECEIPT_ORDER_REGRESSION')
    if any(b < a for a, b in zip(stamps, stamps[1:])):
        problems.append('HEADER_STAMP_REGRESSION')
    span_sim_s = (stamps[-1] - stamps[0]) / 1e9
    receipt_age = (wall_end_ns - rows[-1][0]) / 1e9
    out = {'messages': len(rows), 'rate_per_wall_s': len(rows) / wall_s if wall_s > 0 else None,
           'rate_per_sim_s': (len(rows) - 1) / span_sim_s if len(rows) > 1 and span_sim_s > 0 else None,
           'stamps_strictly_increasing': all(b > a for a, b in zip(stamps, stamps[1:])),
           'receipt_age_wall_s': receipt_age, 'last_age_wall_s': receipt_age,
           'last': rows[-1][2] if len(rows[-1]) > 2 else None}
    if receipt_age < 0:
        problems.append('RECEIPT_AFTER_WINDOW_END')
    receipt_fresh = 0 <= receipt_age <= MAX_WALL_AGE_S
    source_age = None
    tolerance = DOMAIN_TOLERANCE_S * 1e9
    if clock.get('absent'):
        basis = 'UNKNOWN_CLOCK_ABSENT'
    elif not clock.get('valid'):
        basis = 'NOT_ACCREDITED_CLOCK_' + str(clock.get('reason', 'INVALID'))
    elif not 0 <= wall_end_ns - clock['last_receipt_ns'] <= MAX_WALL_AGE_S * 1e9:
        basis = 'NOT_ACCREDITED_CLOCK_STALE'  # an old clock would make an old header look recent
    elif not clock['first_ns'] - tolerance <= stamps[-1] <= clock['last_ns'] + tolerance:
        basis = 'NOT_COMPARABLE_STAMP_OUTSIDE_CLOCK_RANGE'
    else:
        source_age = max(0, clock['last_ns'] - stamps[-1]) / 1e9
        basis = 'SAME_DOMAIN_CLOCK'
    out.update(source_age_sim_s=source_age, source_age_basis=basis,
               # kept for readers of schema /2: the same source age, under its former name
               last_age_sim_s=source_age, sim_age_basis=basis)
    source_fresh = source_age is not None and source_age <= MAX_SOURCE_AGE_SIM_S
    out['valid'] = not problems
    out['problems'] = problems
    out['receipt_fresh'] = receipt_fresh
    out['source_fresh'] = source_fresh
    out['fresh'] = receipt_fresh and source_fresh and not problems
    return out


def _identity_problems(raw, vehicle, streams):
    if vehicle is None:
        return ['VEHICLE_IDENTITY_UNDECLARED']
    problems = []
    if raw.get('topics') != vehicle['topics']:
        problems.append('SAMPLED_TOPICS_ABSENT_OR_NOT_THE_VEHICLE_TOPICS')
    publishers = raw.get('publishers')
    for name, expected in vehicle['publishers'].items():
        found = (publishers or {}).get(name) if isinstance(publishers, dict) else None
        if (not isinstance(found, list) or len(found) != 1 or not isinstance(found[0], dict)
                or {k: found[0].get(k) for k in ('node', 'namespace')} != expected):
            problems.append('PUBLISHER_ABSENT_AMBIGUOUS_OR_FOREIGN:' + name)
    rows = (raw.get('seen') or {}).get('status') or []
    types = {r[2].get('vehicle_type') if len(r) > 2 and isinstance(r[2], dict) else None for r in rows
             if isinstance(r, (list, tuple))}
    if not rows or types != {vehicle['autopilot_vehicle_type']}:
        problems.append('AUTOPILOT_VEHICLE_TYPE_ABSENT_OR_NOT_THE_VEHICLE')
    return problems


def summarize(raw, docker_stats=None, *, vehicle=None):
    """Pure computation from the sampler output; clock domains never mixed. ``vehicle`` is vehicle_identity()."""
    seen = raw.get('seen') if isinstance(raw.get('seen'), dict) else {}
    start, end = raw.get('wall_start_ns'), raw.get('wall_end_ns')
    wall_s = (end - start) / 1e9 if _int(start) and _int(end) else 0.0
    clocks = {domain: _clock(seen.get(key, [])) for domain, key in CLOCKS.items()}
    out = {'schema': SCHEMA, 'window_wall_s': wall_s,
           'vehicle': public_identity(vehicle) if vehicle else None,
           'docker_stats': docker_stats,
           'container_load': {'scope': 'CONTAINER', 'basis': CONTAINER_LOAD_BASIS, 'per_vehicle': 'NOT_MEASURED',
                              'stats': docker_stats},
           'clocks': clocks,
           'real_time_factor': clocks['gazebo']['real_time_factor'],
           'real_time_factor_basis': 'GAZEBO_CLOCK' if clocks['gazebo']['real_time_factor'] is not None else 'UNKNOWN',
           'ekf_state': 'NOT_EXPOSED_BY_AP_DDS', 'prearm_reasons': 'NOT_EXPOSED_BY_AP_DDS',
           'movement_authorized': False}
    for name, (_, domain) in STREAMS.items():
        out[name] = {'clock_domain': domain, **_stream(seen.get(name, []), clocks[domain], end if _int(end) else 0, wall_s)}
    navsat = out['navsat']
    out['gps_fix'] = (navsat['last']['status'] >= 0) if isinstance(navsat.get('last'), dict) else None
    out['stale_streams'] = [name for name in STREAMS if not out[name]['fresh']]
    reasons = []
    if wall_s <= 0:
        reasons.append('WINDOW_INVALID')
    reasons += ['CLOCK_' + d + ':' + c['reason'] for d, c in clocks.items() if not c.get('valid')]
    reasons += ['STREAM_NOT_FRESH:' + name for name in out['stale_streams']]
    reasons += _identity_problems(raw, vehicle, out)
    if docker_stats is None:
        reasons.append('CONTAINER_LOAD_UNAVAILABLE')
    out['accreditation'] = 'MEASURED' if not reasons else 'NOT_ACCREDITED'
    out['accreditation_reasons'] = reasons
    return out


def lifecycle_operation(lifecycle_id):
    """The lifecycle's own START record (read-only); its profile is the profile the sample may belong to."""
    from ros2_gazebo import vehicle_execution_lock as locks
    if str(UUID(lifecycle_id)) != lifecycle_id:
        raise ValueError('Canonical lifecycle UUID required')
    path = locks.LOCK_ROOT.parent / 'simulation_lifecycle' / lifecycle_id / 'operation.json'
    return json.loads(Path(path).read_bytes())


def _active_profile(lifecycle_id, vehicle_id, reader):
    from ros2_gazebo.simulation_profiles import get_profile
    try:
        record = reader(lifecycle_id)
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError('Lifecycle record unreadable; the active profile is unknown: ' + type(exc).__name__) from None
    if isinstance(record,dict) and record.get('target')=='tfg-rover-demo-20261124':
        if vehicle_id!='rover_01':raise RuntimeError('Demo metrics permit only rover_01')
        from ros2_gazebo.rover_demo_control import read_execution
        read_execution(lifecycle_id) # must be the actual live lease, never a reader-supplied label
        from ros2_gazebo import vehicle_execution_lock as locks
        if record!=locks.infrastructure_restriction():
            raise RuntimeError('Demo metrics record differs from the current lease')
        return 'rover_only'
    if (not isinstance(record, dict) or record.get('owner_id') != lifecycle_id or record.get('action') != 'start'
            or record.get('state') != 'FINISHED' or not isinstance(record.get('profile'), str)):
        raise RuntimeError('Lifecycle is not a confirmed START; the active profile is unknown')
    profile = get_profile(record['profile'])
    if vehicle_id not in {v.vehicle_id for v in profile.vehicles}:
        raise RuntimeError(f'{vehicle_id} is not part of the active lifecycle profile {profile.name}')
    return profile.name


def collect(container_id, *, lifecycle_id, window_s=20.0, run=subprocess.run, vehicle_id='rover_01',
            inspect_execution=None, lifecycle_reader=lifecycle_operation):
    """(raw, summary, binding) of one window, sealed to ``lifecycle_id``, its profile, the vehicle and the execution.

    The vehicle must belong to the profile the lifecycle START recorded. The active execution (persistent container
    identity, container start time and boot) is read before and after sampling with the lifecycle's own reader; the
    sample is discarded if it cannot be read, is another container, changes during the window, the sampler ran under
    another boot or reports other topics than the ones requested. The lifecycle id is the caller's declaration at
    acquisition and is checked again when the sample is consumed."""
    if not isinstance(lifecycle_id, str) or not lifecycle_id:
        raise ValueError('A lifecycle_id is required to bind the sample')
    vehicle = vehicle_identity(vehicle_id)
    profile = _active_profile(lifecycle_id, vehicle_id, lifecycle_reader)
    if inspect_execution is None:
        record=lifecycle_reader(lifecycle_id)
        if record.get('target')=='tfg-rover-demo-20261124':
            from ros2_gazebo.rover_demo_control import read_execution
            inspect_execution=lambda:read_execution(lifecycle_id)
        else:
            from ros2_gazebo.reconciliation_environment import inspect_active_execution as inspect_execution
    before = inspect_execution()
    if not isinstance(before, dict) or (before.get('persistent_identity') or {}).get('container_id') != container_id:
        raise RuntimeError('Sampled container is not the active container execution')
    cfg = {**vehicle['topics'], 'window_s': window_s}
    stats = run(['docker', 'stats', '--no-stream', '--format', '{{json .}}', container_id],
                capture_output=True, text=True, timeout=30, check=False)
    result = run(['docker', 'exec', '-i', container_id, 'bash', '-lc',
                  'source /opt/ros/humble/setup.bash; source /root/ardu_ws/install/setup.bash; '
                  'exec python3 -B -c "$0"', SAMPLER],
                 input=json.dumps(cfg), capture_output=True, text=True, timeout=window_s + 40, check=False)
    if result.returncode:
        raise RuntimeError('Metrics sampler failed: ' + result.stderr[-512:])
    raw = json.loads(result.stdout.strip().splitlines()[-1])
    after = inspect_execution()
    if after != before:
        raise RuntimeError('Container execution changed or became unreadable during sampling')
    if raw.get('boot_id') != before.get('container_boot_id'):
        raise RuntimeError('Sampler boot differs from the container execution boot')
    if raw.get('topics') != vehicle['topics']:
        raise RuntimeError('Sampler reports other topics than the declared vehicle topics')
    docker_stats = json.loads(stats.stdout) if stats.returncode == 0 and stats.stdout.strip() else None
    binding = {'schema': BINDING_SCHEMA, 'lifecycle_id': lifecycle_id, 'environment_execution': before,
               'profile': profile, 'vehicle': public_identity(vehicle)}
    return raw, summarize(raw, docker_stats, vehicle=vehicle), binding


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('container_id')
    parser.add_argument('--lifecycle-id', required=True, help='the lifecycle this sample is taken for')
    parser.add_argument('--window-s', type=float, default=20.0)
    parser.add_argument('--vehicle', default='rover_01', choices=('drone_01', 'drone_02', 'rover_01'),
                        help='declared profile vehicle whose clocks and streams are sampled (default rover_01)')
    args = parser.parse_args(argv)
    raw, summary, binding = collect(args.container_id, lifecycle_id=args.lifecycle_id, window_s=args.window_s,
                                    vehicle_id=args.vehicle)
    print(json.dumps({'summary': summary, 'raw': raw, 'binding': binding}))


if __name__ == '__main__':
    main()
