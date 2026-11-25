"""Explicit recovery of a passive STOP rejected by its missing deployment context.

Preparation is read only. Execution remains inside the existing lifecycle locks,
lease, exact-session reader, selective shutdown and final inventory path.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import UUID

from tools import simulation_lifecycle as life

PREFIX = 'AUTHORIZE_PASSIVE_STOP_RECOVERY'
TTL_S = life.PRELAUNCH_CLOSE_TTL_S


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def authorization(scope):
    return f'{PREFIX} {scope["operator_id"]} {scope["session_id"]} {digest(scope)}'


def _read(path):
    return life._prelaunch_bytes(Path(path))


def snapshot_locked(owner):
    """Called under both lifecycle mutexes; never signals or mutates a reservation."""
    from simulation.ros2_gazebo.scripts import sim_processes as reader
    if str(UUID(owner)) != owner:
        raise life.locks.VehicleBusy('Canonical session owner required')
    protected = life.protected_session_state()
    active = protected['passive_open']
    if len(active) != 1 or active[0]['session_id'] != owner or active[0]['state'] != 'UNCONFIRMED':
        raise life.locks.VehicleBusy('Not the unique uncertain passive session')
    session = active[0]
    barrier = life.locks.restriction()
    if (not barrier or barrier.get('kind') != 'SIMULATION_LIFECYCLE'
            or barrier.get('action') != 'stop' or barrier.get('state') != 'UNCONFIRMED'
            or barrier.get('profile') != 'rover_only' or barrier.get('passive_session_id') != owner
            or barrier.get('error') != 'RuntimeError: stop backend returned 1; inspect before another lifecycle'
            or barrier.get('closing_passive_session', {}).get('state') != 'STARTED'
            or life.locks.identity_alive(barrier.get('process'))):
        raise life.locks.VehicleBusy('Not the terminated context-failure STOP')
    root = life.locks.LOCK_ROOT.parent / 'simulation_lifecycle'
    start_path = root / owner / 'operation.json'
    stop_path = root / barrier['owner_id'] / 'operation.json'
    if session.get('start_operation') != str(start_path) or session.get('stop_operation') != str(stop_path):
        raise life.locks.VehicleBusy('Original operation association differs')
    paths = [life._passive_session_path(owner), life.locks.LOCK_ROOT/'lifecycle.json',
             start_path, stop_path, root/owner/'rover_environment_reference.json',
             root/barrier['owner_id']/'backend.log',
             life.PASSIVE_SCOPE_CLAIM_ROOT/(session['scope_sha256']+'.json')]
    raw = {str(p): _read(p) for p in paths}
    start = json.loads(raw[str(start_path)])
    reference = json.loads(raw[str(root/owner/'rover_environment_reference.json')])
    if (json.loads(raw[str(life.locks.LOCK_ROOT/'lifecycle.json')]) != barrier
            or json.loads(raw[str(life._passive_session_path(owner))]) != session
            or json.loads(raw[str(life.PASSIVE_SCOPE_CLAIM_ROOT/(session['scope_sha256']+'.json'))]) != start.get('passive_claim')
            or session.get('scope') != start.get('passive_scope')
            or json.loads(raw[str(stop_path)]) != barrier or start.get('state') != 'FINISHED'
            or start.get('action') != 'start' or start.get('owner_id') != owner
            or start.get('passive_scope_sha256') != session['scope_sha256']
            or start.get('environment_execution') != session['environment_execution']
            or barrier.get('environment_execution') != session['environment_execution']
            or reference.get('lifecycle_id') != owner or reference.get('profile') != 'rover_only'
            or reference.get('environment') != session['environment_execution']['persistent_identity']):
        raise life.locks.VehicleBusy('Original START/STOP context differs')
    log = raw[str(root/barrier['owner_id']/'backend.log')].decode()
    if (not log.startswith('Traceback (most recent call last):\n')
            or not log.endswith("KeyError: 'TFG_SIM_START_CONTEXT'\n")
            or 'in verify_passive_stop\n' not in log or 'in verify_private_deployment\n' not in log
            or 'shutdown' in log or log.count('Traceback') != 1):
        raise life.locks.VehicleBusy('STOP failure not proven to precede shutdown')
    names = life._list_protected_dir(life.locks.LOCK_ROOT, 'STOP recovery registry') or ()
    if {n for n in names if n.endswith(('.json','.tmp'))} != {'lifecycle.json'}:
        raise life.locks.VehicleBusy('Other/unknown reservation present')
    if ((protected['diagnostic'] and protected['diagnostic'].get('state') != 'CLOSED')
            or (life.locks.LOCK_ROOT/'reconciliation.json').exists()
            or any(life.locks.restriction(v) is not None for v in life.locks.RESERVATION_INTERFACES)
            or life.locks.sequence_restriction() is not None or life.host_role_processes()):
        raise life.locks.VehicleBusy('Other restriction or host execution present')
    source_names = (*reader.PASSIVE_START_SOURCES,
                    'simulation/ros2_gazebo/scripts/stop_sim_backend.sh',
                    'tools/simulation_lifecycle.py', 'tools/rover_passive_stop_recovery.py')
    sources = {n: _read(life.locks.PROJECT_ROOT/n) for n in source_names}
    hashes = {n: hashlib.sha256(b).hexdigest() for n,b in sources.items()}
    if reference.get('passive_source_hashes') != {n:hashes[n] for n in reader.PASSIVE_START_SOURCES}:
        raise life.locks.VehicleBusy('Current readers differ from the actual START capture')
    execution = session['environment_execution']
    life.assert_environment_execution(execution)
    env = {'TFG_SIM_PROFILE':'rover_only', 'TFG_PASSIVE_SESSION_ID':owner,
           'TFG_PASSIVE_SESSION_BOOT_ID':execution['container_boot_id'],
           'TFG_PASSIVE_SESSION_EXECUTION':json.dumps(execution),
           'TFG_SIM_START_CONTEXT':json.dumps(reference)}
    probe = reader.readonly_probe_source('verify_passive_stop',
                source=sources[reader.PASSIVE_START_SOURCES[0]].decode(),
                profiles=sources['tools/simulation_profiles.py'].decode())
    cmd = ['docker', 'exec']
    for name,value in env.items(): cmd += ['-e', name+'='+value]
    cmd += [execution['persistent_identity']['container_id'], 'python3', '-B', '-c', probe]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
    if result.returncode:
        raise life.locks.VehicleBusy('Read-only STOP probe failed: '+result.stderr[-500:])
    check = json.loads(result.stdout, object_pairs_hook=reader._unique_json_object)
    reader.validate_stop_probe_result(check, owner)
    inventory = life.read_container_inventory(execution['persistent_identity']['container_id'])
    state = json.loads(inventory['state_files']['/tmp/tfg_demo.processes.json'])
    if (inventory.get('ambiguous') or inventory.get('container_init_ticks') != check['container_init_ticks']
            or state['passive_session']['container_init_ticks'] != check['container_init_ticks']
            or any(p.get('passive_session_id') != owner or p.get('passive_boot_id') != execution['container_boot_id']
                   or p.get('profile_tag') != 'rover_only' or not p.get('tagged') for p in inventory['owned'])
            or sorted(check['processes']) != sorted([[p['pid'],p['start_ticks']] for p in inventory['owned']])):
        raise life.locks.VehicleBusy('Process identity/generation/ownership changed or uncertain')
    life.assert_environment_execution(execution)
    if any(_read(p) != b for p,b in raw.items()) or any(_read(life.locks.PROJECT_ROOT/n)!=b for n,b in sources.items()):
        raise life.locks.VehicleBusy('Protected recovery input changed during inspection')
    return {'session_id':owner, 'failed_stop_owner':barrier['owner_id'], 'environment_execution':execution,
            'container_init_ticks':check['container_init_ticks'], 'source_hashes':hashes,
            'protected_hashes':{p:hashlib.sha256(b).hexdigest() for p,b in raw.items()},
            'state_files':inventory['state_files'],
            'processes':sorted(inventory['owned'],key=lambda p:p['pid'])}


def prepare(owner, operator):
    if not isinstance(operator,str) or not operator or any(c.isspace() for c in operator):
        raise life.locks.VehicleBusy('Operator required')
    with (life.locks.file_mutex(life.locks.LOCK_ROOT/'v1.execution.lock',blocking=False),
          life.locks.file_mutex(life.locks.LOCK_ROOT/'registry.lock',blocking=False)):
        facts = snapshot_locked(owner)
        now = datetime.now(timezone.utc)
        scope = {'schema':'tfg.passive-stop-recovery/1','operator_id':operator,'session_id':owner,
                 'issued_at_utc':now.isoformat(),'expires_at_utc':(now+timedelta(seconds=TTL_S)).isoformat(),
                 'issued_host_monotonic_s':time.monotonic(),'host_boot_id':life.locks.process_identity()['boot_id'],
                 'snapshot':facts,'allowed_operation':'STOP_SAME_SESSION','movement_authorized':False}
    return {'status':'ELIGIBLE','scope':scope,'required_authorization':authorization(scope)}


def validate_locked(request, owner, session, barrier):
    scope = request['scope']
    if (scope.get('schema') != 'tfg.passive-stop-recovery/1' or scope.get('session_id') != owner
            or scope.get('allowed_operation') != 'STOP_SAME_SESSION' or scope.get('movement_authorized') is not False
            or scope.get('host_boot_id') != life.locks.process_identity()['boot_id']
            or request.get('authorization') != authorization(scope)
            or not 0 <= time.monotonic()-scope['issued_host_monotonic_s'] <= TTL_S
            or not datetime.fromisoformat(scope['issued_at_utc']) <= datetime.now(timezone.utc) < datetime.fromisoformat(scope['expires_at_utc'])):
        raise life.locks.VehicleBusy('STOP recovery authorization absent, different or expired')
    if snapshot_locked(owner) != scope['snapshot']:
        raise life.locks.VehicleBusy('STOP recovery scope changed; new authorization required')
    # The existing lifecycle passed these objects before invoking the same locked snapshot.
    if session != life._read_passive_session(owner) or barrier != life.locks.restriction():
        raise life.locks.VehicleBusy('STOP recovery reservation changed')


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    inspect=sub.add_parser('prepare');inspect.add_argument('--owner',required=True);inspect.add_argument('--operator',required=True)
    execute=sub.add_parser('execute');execute.add_argument('--request-file',required=True);execute.add_argument('--authorization',required=True)
    args=parser.parse_args()
    try:
        if args.action=='prepare':
            result=prepare(args.owner,args.operator)
        else:
            request=json.loads(_read(args.request_file))
            result=life.run_lifecycle('stop',gui=False,profile='rover_only',
                passive_session_owner=request['scope']['session_id'],
                passive_stop_recovery={'scope':request['scope'],'authorization':args.authorization})
        print(json.dumps(result,indent=2))
        return 0 if result.get('status') in {'ELIGIBLE','SUCCESS'} else 1
    except (life.locks.VehicleBusy,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({'status':'BLOCKED','reason':str(exc),'signals_authorized':False}))
        return 1


if __name__=='__main__':
    raise SystemExit(main())
