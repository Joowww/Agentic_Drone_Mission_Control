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

from ros2_gazebo import simulation_lifecycle as life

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
    from ros2_gazebo.sim.scripts import sim_processes as reader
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
                    'gazebo/ros2_gazebo/sim/scripts/stop_sim_backend.sh',
                    'gazebo/ros2_gazebo/simulation_lifecycle.py', 'gazebo/ros2_gazebo/rover_passive_stop_recovery.py')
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
                profiles=sources['gazebo/ros2_gazebo/simulation_profiles.py'].decode())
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



FINALIZE_SCHEMA = 'tfg.passive-stop-finalize/1'
FINALIZE_PREFIX = 'AUTHORIZE_PASSIVE_STOP_FINALIZE'
COOLDOWN_ERROR = 'VehicleBusy: Final passive precheck BLOCKED: Present resources: RELEVANT_TCP_TIME_WAIT_COOLDOWN'


def finalize_authorization(scope):
    return f'{FINALIZE_PREFIX} {scope["operator_id"]} {scope["session_id"]} {digest(scope)}'


def _final_resources(lease, execution, init_ticks):
    from ros2_gazebo.rover_xrce_trace import historical_disposition as history, present_recovery
    context = {}
    records, current = history.current_records(context)
    report = present_recovery.review(records, current)
    conditions = report.get('conditions', {})
    expected = {'fresh_observation','host_window_complete','reader_complete','no_restrictions','no_guards',
                'no_other_sessions','no_host_processes','host_identity_known','audit_available',
                'no_container_processes','resource_context','resource_duration','resource_complete',
                'resources_free','reader_version','resource_scope'}
    # This exact retained guard must be present. It blocks START; only this
    # zero-signal finalization may discharge it after every other check passes.
    if (set(conditions) != expected or any(conditions[k] is not True for k in expected-{'no_restrictions','no_guards'})
            or current.get('restriction') != lease
            or current.get('guards') != {'lifecycle.json': history.digest(lease)}
            or context.get('current_environment_execution') != execution
            or records['inventory'].get('container_init_ticks') != init_ticks):
        raise life.locks.VehicleBusy('Finalization observation rejected: '+str(report.get('reason')))
    inventory = records['inventory']
    receipt = life._verify_passive_final_inventory(inventory, {'environment_execution':execution})
    return {'report':report,'receipt':receipt,'inventory':inventory,
            'started_monotonic':current['host_acquisition']['started_monotonic']}


def finalize_snapshot_locked(owner):
    if str(UUID(owner)) != owner: raise life.locks.VehicleBusy('Canonical passive owner required')
    session = life._read_passive_session(owner); lease = life.locks.restriction()
    protected = life.protected_session_state()
    if (session['state'] != 'UNCONFIRMED' or protected['passive_open'] != [session]
            or not lease or lease.get('kind') != 'SIMULATION_LIFECYCLE' or lease.get('profile') != 'rover_only'
            or lease.get('state') != 'UNCONFIRMED' or lease.get('action') != 'stop'
            or lease.get('passive_session_id') != owner or lease.get('error') != COOLDOWN_ERROR
            or life.locks.identity_alive(lease.get('process'))):
        raise life.locks.VehicleBusy('Not this completed STOP awaiting cooldown finalization')
    root = life.locks.LOCK_ROOT.parent/'simulation_lifecycle'
    start = root/owner/'operation.json'; stop = root/lease['owner_id']/'operation.json'
    ref = root/owner/'rover_environment_reference.json'; log = root/lease['owner_id']/'backend.log'
    claim = life.PASSIVE_SCOPE_CLAIM_ROOT/(session['scope_sha256']+'.json')
    paths = [life._passive_session_path(owner),life.locks.LOCK_ROOT/'lifecycle.json',start,stop,ref,log,claim]
    raw = {str(p):_read(p) for p in paths}
    original = json.loads(raw[str(start)]); reference = json.loads(raw[str(ref)])
    if (session.get('start_operation') != str(start) or session.get('stop_operation') != str(stop)
            or json.loads(raw[str(stop)]) != lease or original.get('state') != 'FINISHED'
            or original.get('action') != 'start' or original.get('owner_id') != owner
            or session.get('scope') != original.get('passive_scope')
            or session['scope_sha256'] != original.get('passive_scope_sha256')
            or json.loads(raw[str(claim)]) != original.get('passive_claim')
            or original['environment_execution'] != session['environment_execution']
            or lease['environment_execution'] != session['environment_execution']
            or reference['lifecycle_id'] != owner
            or reference['environment'] != session['environment_execution']['persistent_identity']):
        raise life.locks.VehicleBusy('START/STOP reservation or consumed scope differs')
    rows = []
    for line in raw[str(log)].decode().splitlines():
        if line.startswith('{'):
            row = json.loads(line)
            if isinstance(row,dict) and 'remaining' in row: rows.append(row)
    if (len(rows)!=1 or rows[0].get('success') is not True
            or any(rows[0].get(k)!=[] for k in ('remaining','errors','unattributed_auxiliaries','diagnostic_coordination_errors'))
            or not raw[str(log)].decode().endswith('SIMULATION STOPPED: exact passive session closure confirmed.\n')):
        raise life.locks.VehicleBusy('Own completed STOP receipt absent/uncertain')
    authorized = lease.get('recovering_passive_stop',{}).get('scope',{}).get('snapshot',{})
    identities = {(p['pid'],p['start_ticks']) for p in authorized.get('processes',[])}
    if not identities or any((v['pid'],v['start_ticks']) not in identities
            or v.get('process',{}).get('passive_session_id') != owner for v in rows[0].get('signals',[])):
        raise life.locks.VehicleBusy('STOP receipt contains a foreign or unknown signal identity')
    source_names = (*reference['passive_source_hashes'],'gazebo/ros2_gazebo/sim/scripts/stop_sim_backend.sh',
                    'gazebo/ros2_gazebo/simulation_lifecycle.py','gazebo/ros2_gazebo/rover_passive_stop_recovery.py')
    sources = {n:hashlib.sha256(_read(life.locks.PROJECT_ROOT/n)).hexdigest() for n in source_names}
    if {n:sources[n] for n in reference['passive_source_hashes']} != reference['passive_source_hashes']:
        raise life.locks.VehicleBusy('Original START reader revision changed')
    init_ticks = authorized['container_init_ticks']
    # The idle verifier also rejects pending Docker ExecIDs, unknown processes,
    # another registry owner and changed container generation/configuration.
    idle = life._prelaunch_environment(session['environment_execution'])
    if idle['init_ticks'] != init_ticks or life._prelaunch_host_workers(owner):
        raise life.locks.VehicleBusy('Pending execution or changed generation')
    observation = _final_resources(lease, session['environment_execution'], init_ticks)
    if any(_read(p)!=b for p,b in raw.items()): raise life.locks.VehicleBusy('Protected closure record changed')
    if any(hashlib.sha256(_read(life.locks.PROJECT_ROOT/n)).hexdigest()!=sha for n,sha in sources.items()):
        raise life.locks.VehicleBusy('Finalization source changed during observation')
    facts = {'session_id':owner,'stop_owner':lease['owner_id'],'environment_execution':session['environment_execution'],
             'init_ticks':init_ticks,'idle_environment':idle,'source_hashes':sources,
             'originals_hex':{p:b.hex() for p,b in raw.items()},
             'resource_scope_sha256':observation['report']['scope_sha256']}
    return facts, observation


def prepare_finalize(owner, operator):
    if not isinstance(operator,str) or not operator or any(c.isspace() for c in operator):
        raise life.locks.VehicleBusy('Operator required')
    with (life.locks.file_mutex(life.locks.LOCK_ROOT/'v1.execution.lock',blocking=False),
          life.locks.file_mutex(life.locks.LOCK_ROOT/'registry.lock',blocking=False)):
        facts, observation = finalize_snapshot_locked(owner); now = datetime.now(timezone.utc)
        scope = {'schema':FINALIZE_SCHEMA,'session_id':owner,'operator_id':operator,'snapshot':facts,
                 'issued_at_utc':now.isoformat(),'expires_at_utc':(now+timedelta(seconds=TTL_S)).isoformat(),
                 'issued_host_monotonic_s':time.monotonic(),'host_boot_id':life.locks.process_identity()['boot_id'],
                 'allowed_operation':'FINALIZE_COMPLETED_STOP_NO_SIGNALS','movement_authorized':False}
    return {'status':'ELIGIBLE','scope':scope,'observation':observation,
            'required_authorization':finalize_authorization(scope)}


def finalize(scope, declaration):
    """No backend calls, no signalling: finish only the proven completed STOP."""
    from uuid import uuid4
    try:
        with (life.locks.file_mutex(life.locks.LOCK_ROOT/'v1.execution.lock',blocking=False),
              life.locks.file_mutex(life.locks.LOCK_ROOT/'registry.lock',blocking=False)):
            def valid():
                if (scope.get('schema')!=FINALIZE_SCHEMA or declaration!=finalize_authorization(scope)
                        or scope.get('allowed_operation')!='FINALIZE_COMPLETED_STOP_NO_SIGNALS'
                        or scope.get('movement_authorized') is not False
                        or scope['host_boot_id']!=life.locks.process_identity()['boot_id']
                        or not 0<=time.monotonic()-scope['issued_host_monotonic_s']<=TTL_S
                        or not datetime.fromisoformat(scope['issued_at_utc'])<=datetime.now(timezone.utc)<datetime.fromisoformat(scope['expires_at_utc'])):
                    raise life.locks.VehicleBusy('Exact current STOP finalization authorization required')
            valid(); owner=scope['session_id']; facts, observation=finalize_snapshot_locked(owner)
            if facts!=scope['snapshot']: raise life.locks.VehicleBusy('STOP finalization scope changed')
            root=life.locks.LOCK_ROOT.parent/'simulation_lifecycle'/str(uuid4());root.mkdir(mode=0o700)
            claim=root.parent/facts['stop_owner']/'stop-finalize-claim';claim.mkdir(mode=0o700)
            record={'kind':'SIMULATION_LIFECYCLE','owner_id':root.name,'state':'EXECUTING',
                    'action':'finalize_passive_stop','profile':'rover_only','passive_session_id':owner,
                    'scope':scope,'authorization':declaration,'process':life.locks.process_identity(),
                    'environment_execution':facts['environment_execution'],'signals_sent':0,'movement_authorized':False}
            lease_path=life.locks.LOCK_ROOT/'lifecycle.json'
            try:
                life.locks.atomic_json(root/'operation.json',record)
                fresh,observation=finalize_snapshot_locked(owner)
                if fresh!=facts:raise life.locks.VehicleBusy('Finalization changed before commit')
                valid()
                if time.monotonic()-observation['started_monotonic']>3:
                    raise life.locks.VehicleBusy('Finalization observation older than three seconds')
                life.locks.atomic_json(lease_path,record)
                session=life._read_passive_session(owner)
                closed={**session,'state':'CLOSED_INCOMPLETE','administrative_outcome':'COMPLETED_STOP_COOLDOWN_CLEARED',
                        'administrative_close_operation':str(root/'operation.json'),'final_inventory':observation['receipt'],
                        'validation_incomplete':True,'updated_at':life.locks.utc_now()}
                life.locks.atomic_json(life._passive_session_path(owner),closed)
                if (life._read_passive_session(owner)!=closed or life.locks.restriction()!=record
                        or life._prelaunch_environment(facts['environment_execution'])!=facts['idle_environment']):
                    raise life.locks.VehicleBusy('Administrative commit state/identity changed')
                post=_final_resources(record,facts['environment_execution'],facts['init_ticks'])
                for path,raw_hex in facts['originals_hex'].items():
                    if path not in (str(lease_path),str(life._passive_session_path(owner))) and _read(path)!=bytes.fromhex(raw_hex):
                        raise life.locks.VehicleBusy('Original STOP evidence changed during closure')
                if any(hashlib.sha256(_read(life.locks.PROJECT_ROOT/n)).hexdigest()!=sha for n,sha in facts['source_hashes'].items()):
                    raise life.locks.VehicleBusy('Closure code changed during commit')
                # Keep the prior stop, original scope and all prior records intact.
                complete={**record,'state':'FINISHED','outcome':'CLOSED_INCOMPLETE',
                          'stop_confirmed':True,'resources_free':True,'final_observation':post,
                          'finished_at':life.locks.utc_now()}
                life.locks.atomic_json(root/'operation.json',complete)
                if life.locks.restriction()!=record:raise life.locks.VehicleBusy('Finalization lease changed')
                valid()
                if time.monotonic()-post['started_monotonic']>3:raise life.locks.VehicleBusy('Final resource observation expired')
                lease_path.unlink()
                return {'status':'CLOSED_INCOMPLETE','success':True,'signals_sent':0,
                        'remaining':[],'reservation_closed':True,'operation_path':str(root/'operation.json'),
                        'movement_authorized':False}
            except BaseException as exc:
                uncertain={**record,'state':'UNCONFIRMED','error':str(exc)}
                life.locks.atomic_json(root/'operation.json',uncertain)
                if life.locks.restriction()==record:
                    life.locks.atomic_json(lease_path,uncertain)
                    state=life._read_passive_session(owner)
                    if state.get('administrative_close_operation')==str(root/'operation.json'):
                        life.locks.atomic_json(life._passive_session_path(owner),{**state,'state':'UNCONFIRMED',
                            'uncertainty':str(exc),'updated_at':life.locks.utc_now()})
                if isinstance(exc,(KeyboardInterrupt,SystemExit)):raise
                return {'status':'UNCONFIRMED','reason':str(exc),'retry_allowed':False}
    except (OSError,ValueError,KeyError,TypeError,life.locks.VehicleBusy,subprocess.SubprocessError) as exc:
        return {'status':'BLOCKED','reason':str(exc),'signals_sent':0}


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    inspect=sub.add_parser('prepare');inspect.add_argument('--owner',required=True);inspect.add_argument('--operator',required=True)
    inspect_final=sub.add_parser('prepare-finalize');inspect_final.add_argument('--owner',required=True);inspect_final.add_argument('--operator',required=True)
    final=sub.add_parser('finalize');final.add_argument('--request-file',required=True);final.add_argument('--authorization',required=True)
    execute=sub.add_parser('execute');execute.add_argument('--request-file',required=True);execute.add_argument('--authorization',required=True)
    args=parser.parse_args()
    try:
        if args.action=='prepare':
            result=prepare(args.owner,args.operator)
        elif args.action=='prepare-finalize':
            result=prepare_finalize(args.owner,args.operator)
        elif args.action=='finalize':
            request=json.loads(_read(args.request_file));result=finalize(request['scope'],args.authorization)
        else:
            request=json.loads(_read(args.request_file))
            result=life.run_lifecycle('stop',gui=False,profile='rover_only',
                passive_session_owner=request['scope']['session_id'],
                passive_stop_recovery={'scope':request['scope'],'authorization':args.authorization})
        print(json.dumps(result,indent=2))
        return 0 if result.get('status') in {'ELIGIBLE','SUCCESS','CLOSED_INCOMPLETE'} else 1
    except (life.locks.VehicleBusy,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        print(json.dumps({'status':'BLOCKED','reason':str(exc),'signals_authorized':False}))
        return 1


if __name__=='__main__':
    raise SystemExit(main())
