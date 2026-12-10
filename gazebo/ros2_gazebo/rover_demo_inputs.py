"""Live inputs for the demo GUID_TIMEOUT transaction (ros2_gazebo.rover_guid_timeout.run). Read-only.

Added 25/11/2026 for same-session input collection. It composes the EXISTING collectors; it does not
re-implement them:
  binding      ros2_gazebo.rover_motion_binding.collect   (ACCREDITED_FOR_SESSION or refused)
  cadence      ros2_gazebo.rover_sim_metrics.collect -> rover_first_navigation.cadence_from_metrics/control_timing
  writer       the /ap/v3/status XRCE writer record the agent traced in THIS session's launch.log
  live_facts   one new Status + one new Odometry sample (armed flag, speed) from inside the container
  verify_limits  the GUID_TIMEOUT=2 readback (correlated native GetParameters reply) + rover_autopilot_failsafe.assess

Never sends ARM, mode, velocity or parameter writes; the only writer is rover_guid_timeout._NativeTransport.
Every docker exec into the demo container exports the same loopback Fast DDS profile the launch uses.
"""
from __future__ import annotations

from dataclasses import asdict
import json
import math
import subprocess
import time

from ros2_gazebo.rover_control import RoverControlError

PROFILE = '/demo/config/fastdds-loopback.xml'
# /evidence is host-owned (UID 1000) since 25/11 07:56Z; container root has no CAP_DAC_OVERRIDE (cap_drop ALL), so
# the compose default ROS_LOG_DIR=/evidence/ros cannot be created. rcl logs of these read-only collectors go to tmpfs.
EXEC_ROS_LOG_DIR = '/tmp/tfg_demo_exec_ros_log'
PROFILE_ENV = ['-e', 'FASTRTPS_DEFAULT_PROFILES_FILE=' + PROFILE, '-e', 'FASTDDS_DEFAULT_PROFILES_FILE=' + PROFILE,
               '-e', 'ROS_LOG_DIR=' + EXEC_ROS_LOG_DIR]
STATUS_TOPIC = 'rt/ap/v3/status'
READY_MARK = 'AP: ArduPilot Ready'
INPUTS_FILE = 'parameter-inputs.json'


def check(ok, message):
    if not ok:
        raise RoverControlError(message)


def demo_run(args, **kwargs):
    """subprocess.run, with the demo loopback profile added to every `docker exec` (env only; same command)."""
    args = list(args)
    if args[:2] == ['docker', 'exec']:
        args = args[:2] + PROFILE_ENV + args[2:]
    return subprocess.run(args, **kwargs)


LIVE_FACTS = r'''
import json, math, sys, time
import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from ardupilot_msgs.msg import Status
from nav_msgs.msg import Odometry
cfg = json.loads(sys.stdin.read())
rclpy.init()
node = rclpy.create_node('tfg_demo_live_facts')
qos = QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT, durability=DurabilityPolicy.VOLATILE,
                 history=HistoryPolicy.KEEP_LAST)
seen = {}
def on_status(m):
    seen['status'] = {'received_monotonic': time.monotonic(), 'armed': bool(m.armed), 'mode': int(m.mode),
                      'flying': bool(m.flying), 'vehicle_type': int(m.vehicle_type)}
def on_odom(m):
    v = m.twist.twist.linear
    seen['odometry'] = {'received_monotonic': time.monotonic(),
                        'speed_mps': math.sqrt(v.x * v.x + v.y * v.y + v.z * v.z),
                        'frame_id': m.header.frame_id, 'child_frame_id': m.child_frame_id}
node.create_subscription(Status, cfg['status'], on_status, qos)
node.create_subscription(Odometry, cfg['odometry'], on_odom, qos)
deadline = time.monotonic() + cfg['timeout_s']
while time.monotonic() < deadline and len(seen) < 2:
    rclpy.spin_once(node, timeout_sec=0.05)
node.destroy_node(); rclpy.shutdown()
print(json.dumps({'schema': 'tfg.rover.demo-live-facts/1', 'seen': seen,
                  'boot_id': open('/proc/sys/kernel/random/boot_id').read().strip()}))
'''


def parse_live_facts(stdout, *, session_id, host_boot_id):
    raw = json.loads(stdout.strip().splitlines()[-1])
    check(raw.get('schema') == 'tfg.rover.demo-live-facts/1' and raw.get('boot_id') == host_boot_id,
          'Live facts from another boot or schema')
    status, odom = (raw.get('seen') or {}).get('status'), (raw.get('seen') or {}).get('odometry')
    check(isinstance(status, dict) and isinstance(odom, dict), 'No new Status and Odometry sample')
    check(status.get('vehicle_type') == 1, 'Status is not from a rover')
    check(odom.get('frame_id') == 'odom' and odom.get('child_frame_id') == 'base_link', 'Unexpected odometry frames')
    speed = odom['speed_mps']
    check(isinstance(speed, (int, float)) and math.isfinite(speed), 'Invalid odometry speed')
    # Same kernel CLOCK_MONOTONIC inside and outside the container; the OLDER of the two samples is the age.
    return {'session_id': session_id, 'armed': status['armed'], 'speed_mps': float(speed), 'mode': status['mode'],
            'observed_monotonic': min(status['received_monotonic'], odom['received_monotonic']), 'raw': raw}


def live_facts_reader(container_id, *, session_id, host_boot_id, run=demo_run, timeout_s=4.0):
    def read():
        p = run(['docker', 'exec', '-i', container_id, 'bash', '-lc',
                 'source /opt/ros/humble/setup.bash; source /root/ardu_ws/install/setup.bash; '
                 'exec python3 -B -c "$0"', LIVE_FACTS],
                input=json.dumps({'status': '/ap/v3/status', 'odometry': '/rover1/odometry', 'timeout_s': timeout_s}),
                capture_output=True, text=True, timeout=timeout_s + 12, check=False)
        check(p.returncode == 0, 'Live facts reader failed: ' + p.stderr[-300:])
        return parse_live_facts(p.stdout, session_id=session_id, host_boot_id=host_boot_id)
    return read


def status_writer(launch_log_text, *, host_boot_id):
    """The unique /ap/v3/status dds_writer record this session's agent traced (TFG_XRCE_TRACE)."""
    rows = []
    for line in launch_log_text.splitlines():
        if 'TFG_XRCE_TRACE ' not in line:
            continue
        try:
            row = json.loads(line.split('TFG_XRCE_TRACE ', 1)[1])
        except ValueError:
            continue
        if row.get('schema') == 'tfg.xrce-writer/1' and row.get('event') == 'dds_writer' and row.get('topic') == STATUS_TOPIC:
            rows.append(row)
    check(len(rows) == 1, f'Expected exactly one status writer, found {len(rows)}')
    w = rows[0]
    check(w.get('boot_id') == host_boot_id and w.get('domain') == 87, 'Status writer from another boot/domain')
    check((w.get('transport_peer') or {}).get('generation_binding') == 'SAME_PROXYCLIENT_REFERENCE',
          'Status writer without generation-bound peer')
    return w


def last_read_values(transcript):
    """Values of the LAST successful native GetParameters reply in the transaction transcript."""
    reads = [r for r in transcript if r.get('action') == 'read' and r.get('returncode') == 0]
    check(reads, 'No completed parameter read in the transcript')
    rows = [json.loads(l) for l in reads[-1]['stdout'].splitlines() if l.strip()]
    replies = [r for r in rows if r.get('event') == 'rpc_reply']
    check(len(replies) == 1 and isinstance(replies[0].get('values'), dict), 'Ambiguous parameter reply')
    return replies[0]['values']


def wait_ready(runtime, *, deadline_s, clock=time.monotonic, sleep=time.sleep, host_boot_id):
    end = clock() + deadline_s
    while True:
        try:
            text = (runtime / 'launch.log').read_text(errors='replace')
        except OSError:
            text = ''
        if READY_MARK in text:
            try:
                return text, status_writer(text, host_boot_id=host_boot_id)
            except RoverControlError:
                pass
        check(clock() < end, 'ArduPilot Ready and status writer not observed in time')
        sleep(0.5)


def parameter_inputs(scope, observed, *, run=demo_run, ready_s=50.0, binding_collect=None, metrics_collect=None,
                     clock=time.monotonic, sleep=time.sleep):
    """prepare_inputs for rover_demo_target.execute(parameter_trial=...). Called inside the protected START."""
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo import rover_demo_control as demo
    from ros2_gazebo import rover_first_navigation as nav
    from ros2_gazebo import rover_autopilot_failsafe as failsafe
    from ros2_gazebo import rover_motion_binding as mb
    from ros2_gazebo import rover_sim_metrics as sm
    from ros2_gazebo.reconciliation_environment import active_execution_identity
    from ros2_gazebo.rover_guid_timeout import EvidenceStore, CONTRACT
    check(scope.get('parameter_contract') == CONTRACT and 'control_contract' not in scope,
          'Parameter-only scope required')
    sid, boot, cid = scope['owner_id'], scope['host_boot_id'], observed['container_id']
    environment = active_execution_identity({**observed, 'status': 'ACTIVE'}, observed['container_boot_id'])
    record = {'schema': 'tfg.rover.demo-parameter-inputs/1', 'session_id': sid, 'movement_authorized': False}
    evidence = EvidenceStore(scope)

    def persist():
        try:
            value = json.loads(json.dumps(record, default=repr))
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as exc:  # never let evidence encoding mask the transaction outcome
            value = {'schema': record['schema'], 'session_id': sid, 'encoding_error': repr(exc),
                     'keys': sorted(record), 'movement_authorized': False}
        with evidence.directory() as fd:
            EvidenceStore.write_at(fd, INPUTS_FILE, value)

    try:
        _, writer = wait_ready(target.EVIDENCE / 'runtime' / sid, deadline_s=ready_s, clock=clock, sleep=sleep,
                               host_boot_id=boot)
        record['writer'] = writer
        collected = (binding_collect or mb.collect)(cid, lifecycle_id=sid, environment_execution=environment,
                                                    host_boot_id=boot, run=run, discovery_s=15.0, sample_s=15.0,
                                                    samples=3)
        record['binding_collection'] = {k: collected.get(k) for k in ('status', 'reason', 'host_window')}
        check(collected.get('status') == 'ACCREDITED_FOR_SESSION', 'Motion binding not accredited: '
              + str(collected.get('reason')))
        raw, summary, mbinding = (metrics_collect or sm.collect)(cid, lifecycle_id=sid, window_s=10.0, run=run)
        metrics = {'raw': raw, 'summary': summary, 'binding': mbinding}
        cadence = nav.cadence_from_metrics(metrics, lifecycle_id=sid, environment_execution=environment,
                                           host_boot_id=boot)
        timing = nav.control_timing(cadence, lifecycle_id=sid, limits=demo.LIMITS,
                                    goal={**nav.GOAL_PARAMETERS, 'tolerance_m': .15, 'dwell_s': 3., 'timeout_s': 60.,
                                          'progress_m': .02}, forward_m=1.)
        record.update(cadence=cadence, timing={k: v for k, v in timing.items() if k != 'limits'},
                      metrics_summary=summary)
        check(timing['status'] == 'VIABLE', 'Measured cadence not viable: ' + ','.join(timing.get('reasons', [])))
    except Exception as exc:
        record['error'] = f'{type(exc).__name__}: {exc}'
        persist()
        raise

    def verify_limits():
        with evidence.directory() as fd:
            transcript = EvidenceStore.read(fd, 'guid-timeout-transcript.json')
        values = last_read_values(transcript)
        check(values.get('GUID_TIMEOUT') == 2.0, 'Last correlated readback is not GUID_TIMEOUT=2')
        fact = failsafe.autopilot_fact({k: values[k] for k in failsafe.PARAMETERS}, lifecycle_id=sid,
                                       environment_execution=environment, host_boot_id=boot)
        assessment = failsafe.assess(fact, limits=asdict(demo.LIMITS), goal={'tolerance_m': .15}, forward_m=1.,
                                     max_distance_m=1.5, worker_watchdog_s=3., timing=timing, lifecycle_id=sid,
                                     environment_execution=environment, host_boot_id=boot)
        record['assessment_with_guid_timeout_2'] = assessment
        persist()
        return assessment['status'] == 'VERIFIED_WITHIN_ENVELOPE'

    persist()
    return {'binding': collected['evidence'], 'environment': environment, 'writer': writer,
            'live_facts': live_facts_reader(cid, session_id=sid, host_boot_id=boot, run=run),
            'verify_limits': verify_limits}


# ================================================================ combined motion START (GUID held at 2)

DIAGNOSTIC_PREFIX = '/tmp/tfg_diagnostic_agents/'
SOCKET_HELPER = 'gazebo/ros2_gazebo/sim/demo_20261124/diagnostic_helpers/socket_inventory.py'
SOCKET_ATTEMPTS = 3


def _socket_module():
    """The reviewed diagnostic analyzer (hash-bound by the scope's diagnostic selection), loaded by path."""
    import importlib.util, sys
    from ros2_gazebo import rover_demo_target as target
    path = target.life.locks.PROJECT_ROOT / SOCKET_HELPER
    if str(path.parent) not in sys.path:
        sys.path.append(str(path.parent))
    spec = importlib.util.spec_from_file_location('tfg_demo_socket_inventory_admission', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, path


def fd_coverage(inventory):
    """F3 hardening for admission: every PID seen in a sweep had its fd directory listed in BOTH sweeps."""
    counts = (inventory.get('size_diagnostics') or {}).get('search_counts') or {}
    visible, lists = counts.get('visible_pids'), counts.get('fd_lists_completed')
    check(type(visible) is int and visible > 0 and lists == 2 * visible, 'FD coverage incomplete: '
          + f'{lists} fd listings for {visible} visible PIDs over two sweeps')
    stats = {}
    for r in inventory['reads']:
        source = r.get('source', '')
        parts = source.split('/')
        if len(parts) == 4 and parts[1] == 'proc' and parts[2].isdigit():
            stats.setdefault(parts[2], {'stat': 0, 'fd': 0})
            if parts[3] == 'stat':
                stats[parts[2]]['stat'] += 1
            elif parts[3] == 'fd' and r.get('operation') == 'list' and r.get('state') == 'OBSERVED':
                stats[parts[2]]['fd'] += 1
    swept = {p for p, v in stats.items() if v['fd']}
    check(len(swept) == visible, 'Swept PID set differs from the visible PID count')
    check(all(v['fd'] == 2 for p, v in stats.items() if p in swept), 'A visible PID lacks one of its two fd listings')
    return {'visible_pids': visible, 'fd_lists_completed': lists}


def socket_admission(container_id, *, session_id, writer, launch_log_text, run=demo_run, attempts=SOCKET_ATTEMPTS):
    """Same-session socket provenance, REQUIRED before motion (required motion precondition).

    A fresh inventory by the protected monitor's own helper and context (bounded retry; each accepted inventory is
    the helper's full two-sweep REPEATED_READS_AGREE). Requires: status XRCE peer -> ONE visible ardurover owner
    (EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE), full fd coverage, and the latest successful FDM send's
    destination owned by that SAME process. Metadata attribution, never packet-origin proof."""
    import hashlib
    module, helper = _socket_module()
    p = run(['docker', 'exec', container_id, 'cat', DIAGNOSTIC_PREFIX + session_id + '/capture/monitor.json'],
            capture_output=True, text=True, timeout=10, check=False)
    check(p.returncode == 0, 'Protected monitor state unreadable')
    monitor = json.loads(p.stdout)
    query = (monitor.get('socket_inventory') or {}).get('query_diagnostic') or {}
    context, model = query.get('context'), monitor.get('model_source')
    check(monitor.get('lifecycle_id') == session_id and monitor.get('phase') == 'OBSERVING' and not monitor.get('errors'),
          'Monitor is not observing this session')
    check(isinstance(context, dict) and context.get('lifecycle_id') == session_id, 'Monitor socket context absent')
    check(query.get('helper_sha256') == hashlib.sha256(helper.read_bytes()).hexdigest(),
          'In-container socket helper differs from the reviewed helper')
    agent = context['agent_process']
    check(agent['pid'] == writer['pid'] and str(agent['start_ticks']) == str(writer['process_start_ticks']),
          'Monitor agent differs from the status writer process')
    sends = []
    for line in launch_log_text.splitlines():
        if 'TFG_MODEL_TRACE ' in line:
            try:
                e = json.loads(line.split('TFG_MODEL_TRACE ', 1)[1])
            except ValueError:
                continue
            if e.get('event') == 'fdm_send' and e.get('lifecycle_id') == session_id:
                sends.append(e)
    check(sends, 'No FDM send traced in this session')
    record = {'attempts': []}
    accepted = None
    for _ in range(attempts):
        q = run(['docker', 'exec', '-i', '-e', 'TFG_SIM_PROJECT=Agentic_Drone_Mission_Control', container_id,
                 'python3', '-B', query['command'][1]], input=json.dumps(context, separators=(',', ':')),
                capture_output=True, text=True, timeout=10, check=False)
        if q.returncode != 0 or not q.stdout.strip():
            record['attempts'].append({'state': 'QUERY_FAILED', 'returncode': q.returncode})
            continue
        row = json.loads(q.stdout.strip().splitlines()[-1])
        inventory = module.unpack_inventory(row)
        state = inventory.get('snapshot_state')
        record['attempts'].append({'state': state, 'reasons': inventory.get('reasons')})
        if state == 'REPEATED_READS_AGREE':
            accepted = (row, inventory)
            break
    check(accepted is not None, 'No complete socket inventory in ' + str(attempts) + ' attempts')
    row, inventory = accepted
    record['coverage'] = fd_coverage(inventory)
    match = module.match_peer(row, writer, session_id)
    record['xrce'] = {'link_state': match['link_state'], 'reason': match.get('reason')}
    check(match['link_state'] == 'EXACT_ENDPOINT_UNIQUE_VISIBLE_PROCESS_CANDIDATE',
          'Status XRCE peer has no unique visible owner: ' + str(match['link_state']))
    owner = match['candidates'][0]['owners'][0]['process']
    check(owner['executable'].rsplit('/', 1)[-1] == 'ardurover', 'XRCE client owner is not ardurover')
    fdm = module.match_fdm_receiver(row, sends[-1], model, session_id, expected_sitl=owner)
    record['fdm'] = {'state': fdm['state'], 'reason': fdm.get('reason'), 'receiver_pid': (fdm.get('receiver') or {}).get('pid')}
    check(fdm['state'] == 'FDM_DESTINATION_TO_VISIBLE_SITL_SOCKET_OBSERVED', 'FDM receiver not the same ardurover: '
          + str(fdm.get('reason')))
    record.update(status='SAME_PROCESS_XRCE_AND_FDM_CANDIDATE', owner=owner,
                  scope='Kernel endpoint/FD ownership metadata in this session; not packet-origin proof')
    return record


def motion_trial(scope, observed, trial, *, run=demo_run, ready_s=50.0, binding_collect=None, metrics_collect=None,
                 sockets=socket_admission, control_run=None, clock=time.monotonic, sleep=time.sleep):
    """The combined motion START body. Returns a report for every attributable outcome; raises only when the
    outcome cannot be attributed (RestorationUnverified / fence loss) so the lease stays UNCONFIRMED."""
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo import rover_demo_control as demo
    from ros2_gazebo import rover_autopilot_failsafe as failsafe
    from ros2_gazebo import rover_motion_binding as mb
    from ros2_gazebo import rover_sim_metrics as sm
    from ros2_gazebo import rover_guid_timeout as gt
    from ros2_gazebo.reconciliation_environment import active_execution_identity
    check('control_contract' in scope and 'parameter_contract' in scope, 'Combined motion scope required')
    sid, boot, cid = scope['owner_id'], scope['host_boot_id'], observed['container_id']
    report = {'status': 'NOT_STARTED', 'movement_success': False, 'phase': 'PREPARING', 'session_id': sid}
    try:
        environment = active_execution_identity({**observed, 'status': 'ACTIVE'}, observed['container_boot_id'])
        launch, writer = wait_ready(target.EVIDENCE / 'runtime' / sid, deadline_s=ready_s, clock=clock, sleep=sleep,
                                    host_boot_id=boot)
        report['writer'] = writer
        live = live_facts_reader(cid, session_id=sid, host_boot_id=boot, run=run)
        evidence = gt.EvidenceStore(scope)

        def values():
            with evidence.directory() as fd:
                return last_read_values(EvidenceStore_read(gt, fd))
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        return report
    held = gt.held(scope, observed, trial['parameter_declarations'], environment=environment, writer=writer,
                   live_facts=live, on_values=values)
    try:
        with held as readback:
            report.update(phase='GUID_TIMEOUT_HELD_AT_2', guid_timeout_readback=readback.get('GUID_TIMEOUT'))
            check(readback.get('GUID_TIMEOUT') == 2.0, 'Held readback is not 2')
            # Fresh, AFTER the change: the motion binding must be <=60 s old when rover_demo_control.run checks it.
            launch_text = (target.EVIDENCE / 'runtime' / sid / 'launch.log').read_text(errors='replace')
            report['socket_admission'] = sockets(cid, session_id=sid, writer=writer, launch_log_text=launch_text, run=run)
            collected = (binding_collect or mb.collect)(cid, lifecycle_id=sid, environment_execution=environment,
                                                        host_boot_id=boot, run=run, discovery_s=10.0, sample_s=10.0,
                                                        samples=3)
            check(collected.get('status') == 'ACCREDITED_FOR_SESSION', 'Motion binding not accredited: '
                  + str(collected.get('reason')))
            raw, summary, mbinding = (metrics_collect or sm.collect)(cid, lifecycle_id=sid, window_s=10.0, run=run)
            fact = failsafe.autopilot_fact({k: readback[k] for k in failsafe.PARAMETERS}, lifecycle_id=sid,
                                           environment_execution=environment, host_boot_id=boot)
            report['phase'] = 'CONTROL'
            control = (control_run or demo.run)(scope, observed, trial['declarations'],
                                                binding_evidence=collected['evidence'],
                                                metrics={'raw': raw, 'summary': summary, 'binding': mbinding},
                                                autopilot_failsafe=fact)
            report.update(control)
            report['phase'] = 'CONTROL_RETURNED'
            # Persist NOW: a failed GUID restoration below raises and must not erase the control evidence.
            _persist_control(evidence, report)
    except gt.RestorationUnverified:
        raise
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'[:800]
        if report['phase'] in ('CONTROL', 'CONTROL_RETURNED'):
            _persist_control(evidence, report)
        if report['phase'] == 'CONTROL':
            # rover_demo_control.run raised instead of returning: motion state is not attributable.
            raise
    report['guid_timeout_restored'] = True   # held() raised otherwise
    if report['status'] == 'NOT_STARTED' and report['phase'] != 'PREPARING':
        report['status'] = 'NOT_STARTED_GUID_RESTORED'
    return report


def _persist_control(evidence, report):
    try:
        value = json.loads(json.dumps(report, default=repr))
        with evidence.directory() as fd:
            evidence.write_at(fd, 'control-report.json', value)
    except Exception as exc:  # evidence write failure is recorded, never masks the trial outcome
        report['control_report_persist_error'] = f'{type(exc).__name__}: {exc}'[:300]


def EvidenceStore_read(gt, fd):
    return gt.EvidenceStore.read(fd, 'guid-timeout-transcript.json')


def restore_inputs(scope, observed, *, run=demo_run, ready_s=50.0, clock=time.monotonic, sleep=time.sleep):
    """prepare_inputs of the incident restore-only START: writer + live facts only (no binding, no motion)."""
    from ros2_gazebo import rover_demo_target as target
    from ros2_gazebo.reconciliation_environment import active_execution_identity
    check('restore_contract' in scope, 'Restore-only scope required')
    sid, boot, cid = scope['owner_id'], scope['host_boot_id'], observed['container_id']
    environment = active_execution_identity({**observed, 'status': 'ACTIVE'}, observed['container_boot_id'])
    _, writer = wait_ready(target.EVIDENCE / 'runtime' / sid, deadline_s=ready_s, clock=clock, sleep=sleep,
                           host_boot_id=boot)
    return {'environment': environment, 'writer': writer,
            'live_facts': live_facts_reader(cid, session_id=sid, host_boot_id=boot, run=run)}
