"""Administrative closure after a host reboot: metadata/proc reads only, never Docker exec.
A completed historical STOP, exact stopped container and changed host generation
are all required. Preparation never modifies the retained reservation.
"""
import argparse
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import UUID, uuid4

from tools import simulation_lifecycle as life
from tools import reconciliation_environment as env
from tools import rover_passive_stop_recovery as old

SCHEMA = 'tfg.passive-stop-post-reboot/1'
PREFIX = 'AUTHORIZE_PASSIVE_STOP_POST_REBOOT_FINALIZE'
TTL_S = 300


def require(ok, message):
    if not ok:
        raise life.locks.VehicleBusy(message)


def mutexes():
    stack = ExitStack()
    try:
        for name in ('v1.execution.lock', 'registry.lock'):
            stack.enter_context(life.locks.file_mutex(life.locks.LOCK_ROOT/name, blocking=False))
        return stack
    except BaseException:
        stack.close()
        raise


def authorization(scope):
    return f'{PREFIX} {scope["operator_id"]} {scope["session_id"]} {old.digest(scope)}'


def resources():
    # Old-boot processes cannot survive the reboot. New simulation roles still block.
    require(not life.host_role_processes(), 'Host execution role present')
    roles = {'ardurover', 'arducopter', 'mavproxy.py', 'sim_vehicle.py',
             'start_sim_backend.sh', 'stop_sim_backend.sh', 'sim_processes.py',
             'micro_ros_agent', 'parameter_bridge', 'ros2-daemon', '_ros2_daemon'}
    for p in Path('/proc').iterdir():
        if not p.name.isdigit() or int(p.name) == os.getpid():
            continue
        try:
            args = [x.decode(errors='replace') for x in (p/'cmdline').read_bytes().split(bytes([0])) if x]
        except (FileNotFoundError, ProcessLookupError):
            continue
        tokens = {Path(x).name for x in args}
        require(not (tokens & roles) and not any('ros2cli.daemon' in x for x in args)
                and not ('gz' in tokens and 'sim' in tokens), 'Host simulation/daemon process present: '+p.name)
    from tools.rover_xrce_trace.present_resources import expected_scope
    endpoints = expected_scope()['endpoints']
    # Host namespace only; the exact stopped container has no processes/network execution.
    for proto in ('tcp', 'udp'):
        ports = {x['port'] for x in endpoints if x['protocol'] == proto}
        for suffix in ('', '6'):
            for line in Path('/proc/net/'+proto+suffix).read_text().splitlines()[1:]:
                fields = line.split()
                require(len(fields) >= 4, 'Incomplete socket row')
                local = int(fields[1].rsplit(':', 1)[1], 16)
                remote = int(fields[2].rsplit(':', 1)[1], 16)
                require(not ({local, remote} & ports), 'Protected host socket present')
    return {'host_roles': [], 'host_endpoints_free': endpoints,
            'container_processes': 'ABSENT_BY_EXACT_STOPPED_METADATA'}


def snapshot(owner, *, intent=None):
    require(str(UUID(owner)) == owner, 'Canonical session owner required')
    session = life._read_passive_session(owner)
    lease = (json.loads(old._read(life.locks.LOCK_ROOT/'lifecycle.json'))
             if intent else life.locks.restriction())
    protected = life.protected_session_state()
    require(session['state'] == 'UNCONFIRMED' and protected['passive_open'] == [session],
            'Not the unique uncertain passive session')
    require(lease and lease['kind'] == 'SIMULATION_LIFECYCLE' and lease['action'] == 'stop'
            and lease['state'] == 'UNCONFIRMED' and lease['profile'] == 'rover_only'
            and lease['passive_session_id'] == owner and lease.get('error') == old.COOLDOWN_ERROR,
            'Not the completed STOP awaiting finalization')
    require(not life.locks.identity_alive(lease['process']), 'STOP worker still live')
    names = set(life._list_protected_dir(life.locks.LOCK_ROOT, 'post-reboot registry'))
    allowed = {'lifecycle.json'} | ({'reconciliation.json'} if intent else set())
    require({n for n in names if n.endswith(('.json', '.tmp'))} == allowed,
            'Other or unknown reservation present')
    if intent:
        require(json.loads(old._read(life.locks.LOCK_ROOT/'reconciliation.json')) == intent,
                'Reconciliation intent changed')
    require(not protected['diagnostic'] or protected['diagnostic']['state'] == 'CLOSED',
            'Diagnostic session open')
    require(not any(life.locks.restriction(v) for v in life.locks.RESERVATION_INTERFACES)
            and life.locks.sequence_restriction() is None, 'Other vehicle restriction')
    root = life.locks.LOCK_ROOT.parent/'simulation_lifecycle'
    start_path = root/owner/'operation.json'
    stop_path = root/lease['owner_id']/'operation.json'
    ref_path = root/owner/'rover_environment_reference.json'
    claim_path = life.PASSIVE_SCOPE_CLAIM_ROOT/(session['scope_sha256']+'.json')
    log_path = root/lease['owner_id']/'backend.log'
    paths = (life._passive_session_path(owner), life.locks.LOCK_ROOT/'lifecycle.json',
             start_path, stop_path, ref_path, claim_path, log_path)
    raw = {str(p): old._read(p) for p in paths}
    start, stop, ref, claim = [json.loads(raw[str(p)]) for p in (start_path, stop_path, ref_path, claim_path)]
    execution = session['environment_execution']
    require(session['start_operation'] == str(start_path) and session['stop_operation'] == str(stop_path)
            and start['state'] == 'FINISHED' and start['action'] == 'start' and start['owner_id'] == owner
            and stop == lease and start['passive_scope'] == session['scope']
            and start['passive_scope_sha256'] == session['scope_sha256']
            and old.digest(session['scope']) == session['scope_sha256']
            and claim == start['passive_claim']
            and start['environment_execution'] == execution == lease['environment_execution']
            and ref['lifecycle_id'] == owner and ref['environment'] == execution['persistent_identity'],
            'START/STOP identity or claim mismatch')
    log = raw[str(log_path)].decode()
    rows = [json.loads(line) for line in log.splitlines() if line.startswith('{') and 'remaining' in json.loads(line)]
    require(len(rows) == 1 and rows[0].get('success') is True
            and all(rows[0].get(k) == [] for k in ('remaining', 'errors', 'unattributed_auxiliaries', 'diagnostic_coordination_errors'))
            and log.endswith('SIMULATION STOPPED: exact passive session closure confirmed.'+chr(10)),
            'Completed STOP receipt absent or uncertain')
    authorized = lease.get('recovering_passive_stop', {}).get('scope', {}).get('snapshot', {})
    identities = {(p['pid'], p['start_ticks']) for p in authorized.get('processes', [])}
    require(identities and all((p['pid'], p['start_ticks']) in identities
            and p.get('process', {}).get('passive_session_id') == owner for p in rows[0].get('signals', [])),
            'STOP signalled foreign or uncertain identities')
    boot = life.locks.process_identity()['boot_id']
    require(boot != session['host_boot_id'] and session['host_boot_id'] == start['process']['boot_id'],
            'Host reboot not established')
    current = env.inspect_environment()
    require(not env.stopped_reasons(current), 'Exact container is not verifiably stopped')
    require(env.persistent_identity(current) == execution['persistent_identity']
            and current['state']['StartedAt'] == execution['container_started_at'],
            'Container replaced or restarted since the session')
    extras = subprocess.run(['docker', 'inspect', '--format', '{{json .ExecIDs}}', current['container_id']],
                            capture_output=True, text=True, timeout=3, check=True)
    require(json.loads(extras.stdout) in (None, []), 'Pending Docker exec')
    require(env._timestamp(current['state']['FinishedAt']) >= env._timestamp(lease['started_at']),
            'Container termination predates the STOP')
    boot_epoch = int(next(line.split()[1] for line in Path('/proc/stat').read_text().splitlines()
                          if line.startswith('btime ')))
    require(env._timestamp(current['state']['FinishedAt']).timestamp() <= boot_epoch,
            'Container stopped after this host boot; requires separate reconciliation')
    from tools import rover_sitl_trial_policy as trial, rover_ground_executor as ground
    require((life.PASSIVE_SCOPE_POLICY_ENABLED, trial.SITL_TRIAL_POLICY_ENABLED,
             ground.OPERATIONAL_ROVER_ENABLED) == (True, False, False), 'Policies changed')
    observed = resources()
    require(env.environment_identity(env.inspect_environment()) == env.environment_identity(current),
            'Container changed during observation')
    sources = {n: hashlib.sha256(old._read(life.locks.PROJECT_ROOT/n)).hexdigest()
               for n in ref['passive_source_hashes']}
    require(sources == ref['passive_source_hashes'], 'Original START readers changed')
    for name in ('tools/rover_post_reboot_close.py', 'tools/rover_passive_stop_recovery.py',
                 'tools/simulation_lifecycle.py', 'tools/vehicle_execution_lock.py',
                 'tools/reconciliation_environment.py', 'tools/rover_xrce_trace/present_resources.py',
                 'tools/rover_sitl_trial_policy.py', 'tools/rover_ground_executor.py'):
        sources[name] = hashlib.sha256(old._read(life.locks.PROJECT_ROOT/name)).hexdigest()
    require(all(old._read(Path(p)) == b for p, b in raw.items()), 'Evidence changed during observation')
    return {'session_id': owner, 'stop_owner': lease['owner_id'], 'host_boot_id': boot,
            'previous_host_boot_id': session['host_boot_id'], 'termination_precedes_current_boot': True, 'environment': env.environment_identity(current),
            'evidence_sha256': {p: hashlib.sha256(b).hexdigest() for p, b in raw.items()},
            'source_sha256': sources, 'resources': observed}


def prepare(owner, operator):
    require(isinstance(operator, str) and operator and not any(x.isspace() for x in operator), 'Operator required')
    with mutexes():
        facts = snapshot(owner)
        now = datetime.now(timezone.utc)
        scope = {'schema': SCHEMA, 'session_id': owner, 'operator_id': operator,
                 'snapshot': facts, 'host_boot_id': facts['host_boot_id'],
                 'issued_at_utc': now.isoformat(), 'expires_at_utc': (now+timedelta(seconds=TTL_S)).isoformat(),
                 'issued_monotonic': time.monotonic(), 'movement_authorized': False,
                 'allowed_operation': 'CLOSE_COMPLETED_STOP_AFTER_HOST_REBOOT_NO_SIGNALS'}
        return {'status': 'ELIGIBLE', 'scope': scope, 'required_authorization': authorization(scope)}


def validate(scope, declaration):
    require(scope['schema'] == SCHEMA and scope['allowed_operation'] == 'CLOSE_COMPLETED_STOP_AFTER_HOST_REBOOT_NO_SIGNALS'
            and scope['movement_authorized'] is False and declaration == authorization(scope)
            and scope['host_boot_id'] == life.locks.process_identity()['boot_id']
            and 0 <= time.monotonic()-scope['issued_monotonic'] <= TTL_S
            and datetime.fromisoformat(scope['issued_at_utc']) <= datetime.now(timezone.utc)
                < datetime.fromisoformat(scope['expires_at_utc']), 'Authorization absent, changed or expired')


def apply(scope, declaration):
    # No backend/signal calls. Any interrupted application retains reconciliation.json.
    with mutexes():
        validate(scope, declaration)
        require(snapshot(scope['session_id']) == scope['snapshot'], 'Snapshot changed; prepare again')
        root = life.locks.LOCK_ROOT.parent/'simulation_lifecycle'/str(uuid4())
        root.mkdir(mode=0o700)
        intent = {'kind': 'POST_REBOOT_PASSIVE_CLOSE', 'owner_id': root.name, 'scope': scope, 'authorization': declaration,
                  'operation': str(root/'operation.json'), 'state': 'EXECUTING', 'movement_authorized': False}
        guard = life.locks.LOCK_ROOT/'reconciliation.json'
        life.locks.atomic_json(root/'operation.json', intent)
        life.locks.atomic_json(guard, intent)
        try:
            require(snapshot(scope['session_id'], intent=intent) == scope['snapshot'], 'Snapshot changed after intent')
            validate(scope, declaration)
            # Retain exact original bytes, plus the authorization scope and closure record.
            for i, path in enumerate(scope['snapshot']['evidence_sha256']):
                (root/(str(i)+'.original')).write_bytes(old._read(Path(path)))
            session_path = life._passive_session_path(scope['session_id'])
            session = life._read_passive_session(scope['session_id'])
            closed = {**session, 'state': 'CLOSED_INCOMPLETE', 'validation_incomplete': True,
                      'administrative_outcome': 'COMPLETED_STOP_HOST_REBOOT_CONFIRMED',
                      'administrative_close_operation': str(root/'operation.json'), 'updated_at': life.locks.utc_now()}
            # Keep the extra reconciliation guard until all durable writes and final checks succeed.
            life.locks.atomic_json(session_path, closed)
            require(json.loads(old._read(life.locks.LOCK_ROOT/'lifecycle.json'))['passive_session_id']
                    == scope['session_id'], 'Reservation changed')
            require(env.environment_identity(env.inspect_environment()) == scope['snapshot']['environment'], 'Container changed')
            resources()
            validate(scope, declaration)
            require(life._read_passive_session(scope['session_id']) == closed, 'Session changed')
            for path, sha in scope['snapshot']['source_sha256'].items():
                require(hashlib.sha256(old._read(life.locks.PROJECT_ROOT/path)).hexdigest() == sha, 'Source changed')
            for path, sha in scope['snapshot']['evidence_sha256'].items():
                if path != str(session_path):
                    require(hashlib.sha256(old._read(Path(path))).hexdigest() == sha, 'Historical evidence changed')
            life.locks.atomic_json(root/'operation.json', {**intent, 'state': 'FINISHED', 'outcome': 'CLOSED_INCOMPLETE',
                                   'signals_sent': 0, 'finished_at': life.locks.utc_now()})
            # Both guards are removed only under the existing mutexes and exact authorization.
            require(json.loads(old._read(guard)) == intent, 'Reconciliation guard changed')
            require(hashlib.sha256(old._read(life.locks.LOCK_ROOT/'lifecycle.json')).hexdigest()
                    == scope['snapshot']['evidence_sha256'][str(life.locks.LOCK_ROOT/'lifecycle.json')], 'Lease changed')
            (life.locks.LOCK_ROOT/'lifecycle.json').unlink()
            guard.unlink()
            return {'status': 'CLOSED_INCOMPLETE', 'reservation_closed': True, 'signals_sent': 0,
                    'movement_authorized': False, 'operation_path': str(root/'operation.json')}
        except BaseException:
            # Never report an interrupted administrative attempt as a completed closure.
            path = life._passive_session_path(scope['session_id'])
            state = life._read_passive_session(scope['session_id'])
            if state.get('administrative_close_operation') == str(root/'operation.json'):
                life.locks.atomic_json(path, {**state, 'state': 'UNCONFIRMED',
                                      'uncertainty': 'POST_REBOOT_CLOSE_INTERRUPTED'})
            raise



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    pre = sub.add_parser('prepare'); pre.add_argument('--owner', required=True); pre.add_argument('--operator', required=True)
    close = sub.add_parser('apply'); close.add_argument('--request-file', required=True); close.add_argument('--authorization', required=True)
    args = parser.parse_args()
    try:
        result = prepare(args.owner, args.operator) if args.action == 'prepare' else apply(
            json.loads(old._read(Path(args.request_file)))['scope'], args.authorization)
    except (OSError, ValueError, KeyError, TypeError, life.locks.VehicleBusy, subprocess.SubprocessError) as exc:
        result = {'status': 'BLOCKED', 'reason': str(exc), 'movement_authorized': False}
    print(json.dumps(result, indent=2))
    return 0 if result['status'] in ('ELIGIBLE', 'CLOSED_INCOMPLETE') else 1


if __name__ == '__main__':
    raise SystemExit(main())
