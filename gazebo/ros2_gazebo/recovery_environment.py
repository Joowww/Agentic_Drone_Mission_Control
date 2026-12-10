"""One protected idle-container preparation, separate from simulator START.

inspect is read-only; execute requires an exact declaration. A delivered start
without a verified inventory retains the lifecycle restriction and is never retried.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import time
from uuid import UUID, uuid4

from ros2_gazebo import simulation_lifecycle as lifecycle, vehicle_execution_lock as locks

OPERATION = 'PREPARE_RECOVERY_ENVIRONMENT_V1'
PREFIX = 'AUTHORIZE_PREPARE_RECOVERY_ENVIRONMENT'
MAX_AGE_S = 3600
SETTLE_SECONDS = 5
CONTAINER_NAME = '/tfg-ardupilot-gazebo'
REVIEW = locks.PROJECT_ROOT/'evaluation/rover_r1_adoption_2026_11_20'
IDENTITY_REFERENCE = locks.PROJECT_ROOT/'missions/generated/simulation_lifecycle/891dab60-75f4-4008-b63d-2623ca5221a4/rover_environment_reference.json'
SOURCES = ('gazebo/ros2_gazebo/recovery_environment.py', 'gazebo/ros2_gazebo/simulation_lifecycle.py',
           'gazebo/ros2_gazebo/vehicle_execution_lock.py', 'gazebo/ros2_gazebo/sim/scripts/sim_processes.py',
           'gazebo/ros2_gazebo/rover_ground_executor.py', 'gazebo/ros2_gazebo/rover_sitl_trial_policy.py')
SCOPE_FIELDS = {'schema', 'operation', 'owner_id', 'operator_id', 'host_boot_id',
                'created_monotonic', 'max_age_s', 'identity', 'configuration_sha256',
                'stopped_state_sha256', 'startup_sha256', 'startup_checks',
                'protected_state_sha256', 'source_hashes', 'allowed_effect', 'movement_authorized'}
METADATA_FORMAT = ('{"Id":{{json .Id}},"Created":{{json .Created}},"Image":{{json .Image}},'
                   '"Name":{{json .Name}},"Path":{{json .Path}},"Args":{{json .Args}},'
                   '"State":{{json .State}},"Config":{{json .Config}},'
                   '"HostConfig":{{json .HostConfig}},"Mounts":{{json .Mounts}}}')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def source_hashes():
    return {name: hashlib.sha256((locks.PROJECT_ROOT/name).read_bytes()).hexdigest() for name in SOURCES}


def _state_root():
    return locks.LOCK_ROOT.parent/'recovery_environment'


def _admission():
    protected = lifecycle.protected_session_state()
    diagnostic = protected['diagnostic']
    if (locks.restriction() is not None or protected['passive_open']
            or diagnostic and diagnostic['state'] != 'CLOSED' or lifecycle.host_role_processes()):
        raise locks.VehicleBusy('Preparation blocked by reservation, protected session or host worker')
    # Bind even closed historical records. No cleanup or migration is performed.
    records = {}
    for name in lifecycle._list_protected_dir(locks.LOCK_ROOT, 'lock root') or ():
        if name.endswith('.tmp') or name.endswith('.json') and name not in lifecycle.LOCK_RECORDS:
            raise locks.VehicleBusy('Unknown reservation record')
    for name in lifecycle._list_protected_dir(lifecycle.PASSIVE_SESSION_ROOT, 'passive registry') or ():
        records[name] = lifecycle._read_protected_record(lifecycle.PASSIVE_SESSION_ROOT/name, name)
    return digest({'sessions': protected, 'closed_passive_records': records})


def _mutexes():
    stack = ExitStack()
    try:
        if os.path.lexists(locks.LOCK_ROOT):
            lifecycle._real_directory(locks.LOCK_ROOT, 'lock root')
        for name in ('v1.execution.lock', 'v2.execution.lock', 'v3.execution.lock', 'registry.lock'):
            if (locks.LOCK_ROOT/name).is_symlink():
                raise locks.VehicleBusy('Unsafe execution mutex')
            stack.enter_context(locks.file_mutex(locks.LOCK_ROOT/name, blocking=False))
        return stack
    except BaseException:
        stack.close()
        raise


def reviewed_startup(review=None):
    """Convert the preserved idle-boot review to exact file/directory/absence checks."""
    review = review or REVIEW
    checks = {}
    for filename in ('startup-files.json', 'startup-index.json'):
        for row in json.loads((review/filename).read_text()):
            path = row['path']
            if row['returncode']:
                if 'Could not find the file' not in row.get('diagnostic', ''):
                    raise ValueError('Startup review contains an unknown read')
                checks[path] = None
                continue
            directory = path == '/etc/profile.d' or '/resource_index/' in path
            members = {}
            for entry in row.get('files', []):
                if 'sha256' not in entry:
                    raise ValueError('Symlink or unsupported startup review member')
                relative = str(PurePosixPath(entry['member']).relative_to(PurePosixPath(path).name)) if directory else '.'
                members[relative] = entry['sha256']
            checks[path] = members
    for filename in ('startup-chain-extra.json', 'startup-fallbacks.json', 'startup-completion-helpers.json'):
        for row in json.loads((review/filename).read_text()):
            if row['returncode']:
                if 'Could not find the file' not in row.get('diagnostic', ''):
                    raise ValueError('Startup review contains an unknown read')
                checks[row['path']] = None
            else:
                checks[row['path']] = {'.': row['sha256']}
    for row in json.loads((review/'startup-hooks.json').read_text())['records']:
        if row['returncode'] == 0:
            checks[row['path']] = {'.': row['sha256']}
        elif 'Could not find the file' in row.get('diagnostic', ''):
            checks[row['path']] = None
        else:
            raise ValueError('Startup hook review contains an unknown read')
    return checks


class Docker:
    def _run(self, args, timeout=15):
        result = subprocess.run(['docker', *args], capture_output=True, timeout=timeout, check=False)
        if len(result.stdout) > 16*1024*1024:
            raise ValueError('Docker observation exceeds size limit')
        return result

    def _json(self, args):
        result = self._run(args)
        if result.returncode:
            raise ValueError('Docker metadata query failed')
        return json.loads(result.stdout)

    def metadata(self, cid):
        engine = self._json(['info', '--format', '{{json .ID}}'])
        value = self._json(['inspect', '--type', 'container', '--format', METADATA_FORMAT, cid])
        image = self._json(['image', 'inspect', '--format', '{"Id":{{json .Id}},"Config":{{json .Config}}}', value['Image']])
        if self._json(['info', '--format', '{{json .ID}}']) != engine:
            raise ValueError('Docker engine changed during observation')
        return {'engine_id': engine, 'container': value, 'image': image}

    def startup(self, cid, checks):
        def read(item):
            path, expected = item
            result = self._run(['cp', cid+':'+path, '-'])
            if result.returncode:
                if expected is None and b'Could not find the file' in result.stderr:
                    return path, None
                raise ValueError('Startup file absent or unreadable: '+path)
            if expected is None:
                raise ValueError('Previously absent startup input appeared: '+path)
            members = {}
            with tarfile.open(fileobj=io.BytesIO(result.stdout), mode='r:*') as archive:
                entries = archive.getmembers()
                directory = '.' not in expected
                for member in entries:
                    name = PurePosixPath(member.name)
                    if name.is_absolute() or '..' in name.parts:
                        raise ValueError('Unsafe startup archive path')
                    relative = str(name.relative_to(PurePosixPath(path).name)) if directory else '.'
                    if member.isdir() and relative == '.':
                        continue
                    if not member.isfile() or member.size > 2*1024*1024 or relative in members:
                        raise ValueError('Unknown or duplicate startup archive member')
                    members[relative] = hashlib.sha256(archive.extractfile(member).read()).hexdigest()
            if members != expected:
                raise ValueError('Startup bytes or directory membership changed: '+path)
            return path, members
        with ThreadPoolExecutor(max_workers=8) as pool:
            observed = dict(pool.map(read, checks.items()))
        return digest(observed)

    def start_once(self, cid):
        result = self._run(['start', cid], timeout=30)
        if result.returncode or result.stdout.decode().strip() != cid:
            raise ValueError('Container activation unconfirmed')

    def inventory(self, cid):
        return self._json(['exec', cid, 'python3', '-I', '-S', '-B', '-c', PROCESS_PROBE])


PROCESS_PROBE = '''import os,json
from pathlib import Path
def init():return int(Path('/proc/1/stat').read_text().rpartition(')')[2].split()[19])
before=init();rows=[]
for p in Path('/proc').iterdir():
 if not p.name.isdigit():continue
 try:
  fields=(p/'stat').read_text().rpartition(')')[2].split()
  args=[a.decode(errors='strict') for a in (p/'cmdline').read_bytes().split(b'\\0') if a]
  rows.append({'pid':int(p.name),'ppid':int(fields[1]),'start_ticks':int(fields[19]),'zombie':fields[0]=='Z','uid':p.stat().st_uid,'argv':args})
 except (FileNotFoundError,ProcessLookupError):continue
after=init()
if before!=after or not {1,os.getpid()}<={r['pid'] for r in rows}:raise ValueError('Incomplete or changing namespace')
print(json.dumps({'complete':True,'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'init_ticks':after,'observer_pid':os.getpid(),'pid_namespace':os.readlink('/proc/self/ns/pid'),'processes':rows}))
'''


def _configuration(observation):
    c = observation['container']
    return {'engine_id': observation['engine_id'], 'Id': c['Id'], 'Created': c['Created'],
            'Image': c['Image'], 'Name': c['Name'], 'Config': c['Config'],
            'Path': c['Path'], 'Args': c['Args'],
            'HostConfig': c['HostConfig'], 'Mounts': c['Mounts'], 'image': observation['image']}


def _validate_review(observation, identity, review):
    c = observation['container'];cfg = c['Config'];old = review['container']
    if (identity['container_id'] != old['Id'] or identity['image_id'] != old['Image']
            or identity['name'] != CONTAINER_NAME or identity['engine_id'] != review['engine_id']):
        raise ValueError('Preparation target differs from the preserved review')
    actual = {'engine_id': observation['engine_id'], 'container_id': c['Id'], 'created_at': c['Created'],
              'image_id': c['Image'], 'name': c['Name']}
    if actual != identity or observation['image']['Id'] != identity['image_id']:
        raise ValueError('Exact container/engine/image identity differs')
    for field in ('Entrypoint', 'Cmd', 'WorkingDir', 'User', 'Healthcheck', 'Tty', 'OpenStdin', 'StdinOnce'):
        expected = old.get(field)
        if field in ('Tty', 'OpenStdin', 'StdinOnce'):
            expected = True
        if cfg.get(field) != expected:
            raise ValueError('Reviewed startup configuration differs: '+field)
    host = c['HostConfig']
    if (host.get('RestartPolicy') != old['RestartPolicy'] or host.get('PidMode', '') != old['PidMode']
            or host.get('Init') != old.get('Init') or c['Mounts'] != old['Mounts']
            or c.get('Path') != old['Path'] or c.get('Args') != old['Args']
            or cfg.get('Entrypoint') != ['/ros_entrypoint.sh'] or cfg.get('Cmd') != ['bash']):
        raise ValueError('Reviewed mounts or startup mode differs')
    env = dict(item.split('=', 1) for item in cfg.get('Env', []) if '=' in item)
    if (any(env.get(key) for key in ('BASH_ENV', 'ENV', 'LD_PRELOAD', 'PYTHONPATH', 'PYTHONHOME',
                                    'AMENT_PYTHON_EXECUTABLE', 'AMENT_CURRENT_PREFIX', 'AMENT_PREFIX_PATH',
                                    'COLCON_PREFIX_PATH', 'BASHOPTS', 'SHELLOPTS'))
            or any(key.startswith('BASH_FUNC_') for key in env) or env.get('HOME', '/root') != '/root'
            or any(value for key, value in env.items() if key.startswith('PYTHON') and key not in {
                       'PYTHONUNBUFFERED', 'PYTHONDONTWRITEBYTECODE', 'PYTHON_PIP_VERSION',
                       'PYTHON_SETUPTOOLS_VERSION', 'PYTHON_GET_PIP_URL'}
                   or key.startswith('LD_') and key != 'LD_LIBRARY_PATH')
            or any(env.get(key) for key in ('GCONV_PATH', 'LOCPATH'))
            or env.get('ROS_DISTRO') != 'humble'):
        raise ValueError('Unknown startup environment override')
    for key, value in review['startup_environment'].items():
        if env.get(key) != value:
            raise ValueError('Reviewed startup environment changed: '+key)


def _stopped(observation):
    s = observation['container']['State']
    if (s.get('Status') != 'exited' or s.get('Running') is not False or type(s.get('Pid')) is not int or s['Pid'] != 0
            or any(s.get(key) is not False for key in ('Paused', 'Restarting', 'Dead'))):
        raise ValueError('Preparation requires a known stopped container')


def _initialization_command(args):
    if not args:
        return False
    name = Path(args[0]).name
    if args in (['bash'], ['/bin/bash'], ['/bin/bash', '/ros_entrypoint.sh', 'bash']):
        return True
    if name in ('python3', 'python'):
        return args[1:] in (['/opt/ros/humble/_local_setup_util.py', 'sh', 'bash'],
                            ['/usr/bin/register-python-argcomplete3', 'ros2'],
                            ['/usr/bin/register-python-argcomplete3', 'rosidl'])
    if name == 'register-python-argcomplete3':
        return args[1:] in (['ros2'], ['rosidl'])
    if name in ('sort', 'lesspipe'):
        return len(args) == 1
    if name == 'dircolors':
        return args[1:] == ['-b']
    if name == 'tput':
        return args[1:] == ['setaf', '1']
    if name == 'cat':
        return len(args) == 2 and (args[1] == '/etc/debian_chroot' or args[1].startswith('/opt/ros/humble/share/ament_index/'))
    if name == 'dirname':
        return len(args) == 2 and args[1].startswith('/opt/ros/humble/')
    if name == 'find':
        return args[1:] == ['/opt/ros/humble/share/ament_index/resource_index/parent_prefix_path', '-mindepth', '1', '-maxdepth', '1']
    return False


def _validate_inventory(value):
    if (type(value) is not dict or value.get('complete') is not True
            or not value.get('boot_id') or not value.get('pid_namespace')
            or type(value.get('init_ticks')) is not int or value['init_ticks'] < 0):
        raise ValueError('Incomplete process inventory')
    rows = value.get('processes');observer = value.get('observer_pid')
    if type(rows) is not list or type(observer) is not int or observer <= 1:
        raise ValueError('Missing process list')
    table = {r['pid']: r for r in rows}
    if len(table) != len(rows) or not {1, observer} <= table.keys():
        raise ValueError('Missing/duplicate namespace identities')
    roles = []
    for row in rows:
        pid = row['pid'];args = row['argv']
        if (type(pid) is not int or pid <= 0 or type(row['start_ticks']) is not int or row['start_ticks'] < 0
                or type(row['uid']) is not int or row['uid'] != 0 or type(row['ppid']) is not int
                or type(args) is not list or not all(type(a) is str for a in args)):
            raise ValueError('Unknown process identity or owner')
        if pid == observer:
            if not args or Path(args[0]).name != 'python3' or args[1:] != ['-I', '-S', '-B', '-c', PROCESS_PROBE]:
                raise ValueError('Observer command differs from the read-only probe')
            role = 'READ_ONLY_OBSERVER'
        elif pid == 1 and args in (['bash'], ['/bin/bash'], ['/bin/bash', '/ros_entrypoint.sh', 'bash']):
            role = 'SHELL_INITIALIZATION' if '/ros_entrypoint.sh' in args else 'CONTAINER_INIT'
        else:
            ancestor = row['ppid'];seen = {pid}
            while ancestor not in (0, 1) and ancestor in table and ancestor not in seen:
                seen.add(ancestor);ancestor = table[ancestor]['ppid']
            if ancestor != 1 or not _initialization_command(args):
                raise ValueError(f'Unexpected process pid={pid}, uid={row["uid"]}; no cleanup')
            role = 'SHELL_INITIALIZATION'
        roles.append({**row, 'role': role})
    if table[1]['start_ticks'] != value['init_ticks']:
        raise ValueError('PID1 generation changed')
    return roles


def inspect_plan(operator_id, *, docker=None, review_dir=None, clock=time.monotonic):
    if type(operator_id) is not str or not operator_id or any(c.isspace() for c in operator_id):
        raise ValueError('Explicit operator identifier required')
    docker = docker or Docker();review_dir = review_dir or REVIEW
    review = json.loads((review_dir/'container-config.json').read_text())
    review['startup_environment'] = json.loads((review_dir/'startup-environment-selected.json').read_text())
    identity = json.loads(IDENTITY_REFERENCE.read_text())['environment']
    checks = reviewed_startup(review_dir)
    with _mutexes():
        binding = _admission();before = docker.metadata(identity['container_id'])
        _validate_review(before, identity, review);_stopped(before)
        startup = docker.startup(identity['container_id'], checks)
        after = docker.metadata(identity['container_id'])
        if before != after or _admission() != binding:
            raise ValueError('Environment/protected records changed during inspection')
        return {'schema': 'tfg.recovery-environment-scope/1', 'operation': OPERATION,
                'owner_id': str(uuid4()), 'operator_id': operator_id,
                'host_boot_id': locks.process_identity()['boot_id'], 'created_monotonic': clock(),
                'max_age_s': MAX_AGE_S, 'identity': identity, 'configuration_sha256': digest(_configuration(before)),
                'stopped_state_sha256': digest(before['container']['State']), 'startup_sha256': startup,
                'startup_checks': checks, 'protected_state_sha256': binding, 'source_hashes': source_hashes(),
                'allowed_effect': 'START_EXACT_IDLE_CONTAINER_ONCE', 'movement_authorized': False}


def authorization(scope):
    return f'{PREFIX} {scope["operator_id"]} {digest(scope)}'


def execute(scope, declaration, *, docker=None, clock=time.monotonic):
    """One attempt; all preflight failures precede activation and preserve old records."""
    docker = docker or Docker();delivered = False;claimed = False
    try:
        if (type(scope) is not dict or set(scope) != SCOPE_FIELDS
                or type(scope.get('created_monotonic')) not in (int, float)
                or type(scope.get('operator_id')) is not str or not scope['operator_id']
                or any(c.isspace() for c in scope['operator_id'])
                or scope.get('schema') != 'tfg.recovery-environment-scope/1' or scope.get('operation') != OPERATION
                or declaration != authorization(scope) or scope.get('movement_authorized') is not False
                or scope.get('allowed_effect') != 'START_EXACT_IDLE_CONTAINER_ONCE'
                or scope.get('max_age_s') != MAX_AGE_S or not 0 <= clock()-scope['created_monotonic'] <= MAX_AGE_S
                or scope['host_boot_id'] != locks.process_identity()['boot_id']
                or scope['source_hashes'] != source_hashes() or str(UUID(scope['owner_id'])) != scope['owner_id']):
            raise ValueError('Exact unexpired preparation authorization and sources required')
        with _mutexes():
            if (scope['identity'] != json.loads(IDENTITY_REFERENCE.read_text())['environment']
                    or scope['startup_checks'] != reviewed_startup()):
                raise ValueError('Scope differs from the approved preparation review')
            if _admission() != scope['protected_state_sha256']:
                raise ValueError('Protected state changed')
            folder = _state_root()/scope['owner_id']
            if os.path.lexists(folder):
                raise ValueError('Preparation already claimed; no replay')
            cid = scope['identity']['container_id'];before = docker.metadata(cid);_stopped(before)
            if digest(_configuration(before)) != scope['configuration_sha256'] or digest(before['container']['State']) != scope['stopped_state_sha256']:
                raise ValueError('Reviewed configuration or stopped execution changed')
            if docker.startup(cid, scope['startup_checks']) != scope['startup_sha256']:
                raise ValueError('Startup review changed')
            if docker.metadata(cid) != before or _admission() != scope['protected_state_sha256']:
                raise ValueError('Environment changed before preparation')
            if source_hashes() != scope['source_hashes']:
                raise ValueError('Preparation code changed')
            if os.path.lexists(folder.parent):
                lifecycle._real_directory(folder.parent, 'preparation registry')
            else:
                folder.parent.mkdir(parents=True)
            folder.mkdir(mode=0o700)  # one-shot claim; an interrupted attempt is never reused
            record = {'kind': OPERATION, 'owner_id': scope['owner_id'], 'state': 'PREPARING',
                      'process': locks.process_identity(), 'scope_sha256': digest(scope),
                      'scope': scope, 'movement_authorized': False, 'created_at': locks.utc_now()}
            lease = locks.LOCK_ROOT/'lifecycle.json'
            try:
                claimed = True
                locks.atomic_json(lease, record);locks.atomic_json(folder/'operation.json', record)
                delivered = True;docker.start_once(cid)
                running = docker.metadata(cid);s = running['container']['State']
                if (digest(_configuration(running)) != scope['configuration_sha256'] or s.get('Status') != 'running'
                        or s.get('Running') is not True or type(s.get('Pid')) is not int or s['Pid'] <= 0
                        or any(s.get(key) is not False for key in ('Paused', 'Restarting', 'Dead'))
                        or not s.get('StartedAt') or s['StartedAt'] == before['container']['State']['StartedAt']):
                    raise ValueError('Activation execution changed or unconfirmed')
                deadline = time.monotonic()+SETTLE_SECONDS
                while True:
                    inventory = docker.inventory(cid);roles = _validate_inventory(inventory)
                    if docker.metadata(cid) != running:
                        raise ValueError('Container restarted during inventory')
                    if not any(p['role'] == 'SHELL_INITIALIZATION' for p in roles):
                        break
                    if time.monotonic() >= deadline:
                        raise ValueError('Known initialization did not settle; no activation retry')
                    time.sleep(0.1)  # observation only; start_once is never repeated
                # Check the same sessions without treating our own lease as a conflict.
                protected = lifecycle.protected_session_state()
                closed = {name: lifecycle._read_protected_record(lifecycle.PASSIVE_SESSION_ROOT/name, name)
                          for name in lifecycle._list_protected_dir(lifecycle.PASSIVE_SESSION_ROOT, 'passive registry') or ()}
                if (digest({'sessions': protected, 'closed_passive_records': closed}) != scope['protected_state_sha256']
                        or source_hashes() != scope['source_hashes']):
                    raise ValueError('Protected session changed during preparation')
                if any(os.path.lexists(locks.LOCK_ROOT/name) for name in lifecycle.LOCK_RECORDS if name != 'lifecycle.json'):
                    raise ValueError('Reservation appeared during preparation')
                if lifecycle._read_protected_record(lease, 'preparation lease') != record:
                    raise ValueError('Preparation lease changed')
                complete = {**record, 'state': 'PREPARED', 'inventory': inventory, 'attributed_processes': roles,
                            'execution': {'container_id': cid, 'StartedAt': s['StartedAt'], 'boot_id': inventory['boot_id'],
                                          'init_ticks': inventory['init_ticks'], 'pid_namespace': inventory['pid_namespace']}}
                locks.atomic_json(folder/'operation.json', complete)
                lease.unlink()  # only the new, verified lease; durable records are retained
                return {'status': 'PREPARED', 'operation_path': str(folder/'operation.json'), 'execution': complete['execution'], 'movement_authorized': False}
            except BaseException as exc:
                uncertain = {**record, 'state': 'UNCONFIRMED', 'reason': type(exc).__name__}
                locks.atomic_json(folder/'operation.json', uncertain)
                # Never overwrite a lease that has acquired another identity.
                if lifecycle._read_protected_record(lease, 'preparation lease') == record:
                    locks.atomic_json(lease, uncertain)
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                return {'status': 'UNCONFIRMED', 'reason': str(exc), 'start_delivered': delivered, 'retry_allowed': False}
    except (OSError, ValueError, KeyError, TypeError, locks.VehicleBusy, subprocess.SubprocessError) as exc:
        return {'status': 'UNCONFIRMED' if delivered else 'BLOCKED', 'reason': str(exc),
                'start_delivered': delivered, 'claim_created': claimed, 'retry_allowed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('inspect', 'execute'))
    parser.add_argument('--operator');parser.add_argument('--out', type=Path)
    parser.add_argument('--scope', type=Path);parser.add_argument('--authorization')
    args = parser.parse_args()
    if args.action == 'inspect':
        if not args.out or args.out.exists():parser.error('New --out file required')
        try:
            scope = inspect_plan(args.operator)
        except (OSError, ValueError, KeyError, TypeError, locks.VehicleBusy, subprocess.SubprocessError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'reason': str(exc), 'start_delivered': False}))
            return 1
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open('x') as handle:json.dump(scope, handle, indent=2)
        print(json.dumps({'status': 'AWAITING_AUTHORIZATION', 'scope_sha256': digest(scope), 'authorization': authorization(scope)}))
        return 0
    if not args.scope:parser.error('--scope required')
    result = execute(json.loads(args.scope.read_text()), args.authorization)
    print(json.dumps(result));return 0 if result['status'] == 'PREPARED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
