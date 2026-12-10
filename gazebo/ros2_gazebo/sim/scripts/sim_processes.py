#!/usr/bin/env python3
"""Container-side ownership and bounded shutdown of this project's launch tree.

Standard library only. No substring pkill, no process-group-wide signals, and no
trust in a PID file without a process identity. Imported by offline tests.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from uuid import UUID, uuid4

try:
    from ros2_gazebo.simulation_profiles import get_profile
except ModuleNotFoundError as exc:
    if exc.name not in {"ros2_gazebo", "ros2_gazebo.simulation_profiles"}:
        raise
    # Copied next to this standalone helper by the protected backend.
    from tfg_simulation_profiles import get_profile

PROJECT = "Agentic_Drone_Mission_Control"
MARKER = "TFG_SIM_PROJECT"
STATE = Path("/tmp/tfg_demo.processes.json")
PID_FILE = Path("/tmp/tfg_demo.pid")
LOG_FILE = Path("/tmp/tfg_demo.log")
ROVER_IDENTITY_ROOT = Path('/tmp/tfg_rover_identity')
INSTALLED_ROVER_LAUNCH = Path('/root/ardu_ws/install/ardupilot_gz_bringup/share/ardupilot_gz_bringup/launch/tfg_demo.launch.py')
DIAGNOSTIC_STATE = Path("/tmp/tfg_demo.diagnostic.json")

LAUNCHES = {"tfg_demo.launch.py", "tfg_demo_2drones.launch.py", "tfg_rover_only.launch.py"}
PASSIVE_DEPLOYMENT_BASE = Path('/tmp')


@dataclass(frozen=True)
class Process:
    pid: int
    ppid: int
    start_ticks: int
    argv: tuple[str, ...]
    tagged: bool = False
    zombie: bool = False
    diagnostic_selection_sha256: str | None = None
    passive_session_id: str | None = None
    passive_boot_id: str | None = None
    profile_tag: str | None = None

    @property
    def identity(self):
        return self.pid, self.start_ticks


def read_process(pid: int, proc_root=Path("/proc")) -> Process | None:
    try:
        directory = proc_root / str(pid)
        fields = (directory / "stat").read_text().rpartition(")")[2].split()
        argv = tuple(arg.decode(errors="replace") for arg in
                     (directory / "cmdline").read_bytes().split(b"\0") if arg)
        environment = (directory / "environ").read_bytes().split(b"\0")
        tagged = f"{MARKER}={PROJECT}".encode() in environment
        selection = None
        for item in environment:
            if item.startswith(b'TFG_DIAGNOSTIC_AGENT='):
                # The digest is a pure wire-format operation. Never resolve a
                # project API while inventorying processes (including empty marks).
                try:
                    descriptor = json.loads(item.split(b'=', 1)[1])
                    selection = hashlib.sha256(json.dumps(
                        descriptor, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
                except (ValueError, TypeError):
                    pass
        env = dict(item.split(b'=', 1) for item in environment if b'=' in item)
        text = lambda key: env.get(key.encode(), b'').decode(errors='strict') or None
        return Process(pid, int(fields[1]), int(fields[19]), argv, tagged, fields[0] == "Z", selection,
                       text('TFG_PASSIVE_SESSION_ID'), text('TFG_PASSIVE_SESSION_BOOT_ID'), text('TFG_SIM_PROFILE'))
    except (FileNotFoundError, ProcessLookupError):
        return None


def snapshot() -> dict[int, Process]:
    table = {p.pid: p for entry in Path("/proc").iterdir() if entry.name.isdigit()
             if (p := read_process(int(entry.name))) is not None}
    if 1 not in table or os.getpid() not in table:
        raise ValueError('Process inventory lacks namespace init or observer identity')
    return table


def is_project_launch(process: Process) -> bool:
    args = process.argv
    # Exact argv tokens; a bash -c string or a different launch is never a root.
    offset = 1 if args and Path(args[0]).name.startswith("python") else 0
    if (len(args)>=offset+3 and Path(args[offset]).name=='ros2' and args[offset+1]=='launch'
            and process.tagged and process.profile_tag=='rover_only' and process.passive_session_id):
        try:
            owner=str(UUID(process.passive_session_id))
            private=PASSIVE_DEPLOYMENT_BASE/('tfg-passive-'+owner)/get_profile('rover_only').launch_file
            if owner==process.passive_session_id and args[offset+2]==str(private):return True
        except ValueError:pass
    return (len(args) >= offset + 4 and Path(args[offset]).name == "ros2"
            and args[offset + 1] == "launch" and args[offset + 2] == "ardupilot_gz_bringup"
            and args[offset + 3] in LAUNCHES)


def select_owned(table: dict[int, Process], remembered: set[tuple[int, int]]) -> dict[int, Process]:
    owned = {pid: p for pid, p in table.items()
             if p.tagged or is_project_launch(p) or p.identity in remembered}
    # Include every descendant, including shells, bridges, TF relays, spawn/create,
    # RSP, Gazebo GUI/server wrappers, SITL, MAVProxy and the micro-ROS agent.
    while True:
        children = {pid: p for pid, p in table.items() if p.ppid in owned}
        added = children.keys() - owned.keys()
        owned.update(children)
        if not added:
            return owned


def select_session_owned(table, selection_sha256, remembered=()):
    """Exact inherited descriptor or descendants of identities established here."""
    def compatible(p):return p.diagnostic_selection_sha256 in (None,selection_sha256)
    owned={pid:p for pid,p in table.items() if compatible(p) and (p.diagnostic_selection_sha256==selection_sha256 or p.identity in remembered)}
    while True:
        children={pid:p for pid,p in table.items() if p.ppid in owned and compatible(p)}
        added=children.keys()-owned.keys();owned.update(children)
        if not added:return owned


def unattributed_auxiliaries(table, owned):
    """Conservative blockers, never targets: legacy orphans lack ownership proof.

    Only exact ROS namespaces/known SITL defaults identify these candidates;
    an executable name alone does not establish that it belongs to this project.
    """
    candidates = []
    for pid, process in table.items():
        if pid in owned or process.zombie or not process.argv:
            continue
        args = process.argv
        offset = 1 if Path(args[0]).name.startswith("python") and len(args) > 1 else 0
        executable = args[offset]
        name = Path(executable).name
        namespaced = (
            name in {"parameter_bridge", "robot_state_publisher", "relay", "create", "rviz2", "micro_ros_agent"}
            and executable.startswith(("/opt/ros/humble/lib/", "/root/ardu_ws/install/", "/tmp/tfg_diagnostic_agents/"))
            and any(arg in {"__ns:=/drone1", "__ns:=/drone2", "__ns:=/rover1"} for arg in args)
        )
        sitl = name in {"arducopter", "ardurover"} and any(
            "/root/ardu_ws/install/ardupilot_gazebo/share/ardupilot_gazebo/config/" in arg for arg in args
        )
        rover_defaults = name == "ardurover" and any(
            item.endswith("/ardupilot_sitl/config/default_params/" + default)
            for arg in args for item in arg.split(",")
            for default in ("rover.parm", "rover-skid.parm")
        )
        diagnostic_monitor = name == 'monitor.py' and Path(executable).is_relative_to('/tmp/tfg_diagnostic_agents')
        if namespaced or sitl or rover_defaults or diagnostic_monitor:
            candidates.append(process)
    return candidates


def readonly_inventory(files=()):
    """Public metadata-only reuse of shutdown ownership rules; never cleans state."""
    table=snapshot(); owned=select_owned(table,remembered_identities())
    result={'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'owned':[asdict(p) for p in owned.values()],
            'ambiguous':[asdict(p) for p in unattributed_auxiliaries(table,owned)],
            'agents':[asdict(p) for p in table.values() if not p.zombie and p.argv
                      and Path(p.argv[0]).name=='micro_ros_agent'],
            'state_files':{str(p):p.read_text() for p in (STATE,PID_FILE,DIAGNOSTIC_STATE) if p.exists()},
            'files':{}}
    for name in files:
        p=Path(name)
        if p.is_symlink() or not p.is_file() or p.stat().st_size>2097152:
            raise ValueError('Required inventory record absent/unsafe/too large')
        result['files'][name]=p.read_text()
    return result


def protected_pids(table: dict[int, Process]) -> set[int]:
    protected = {1, os.getpid()}
    current = os.getpid()
    while current in table and table[current].ppid not in protected:
        current = table[current].ppid
        protected.add(current)
    return protected


def save_state(identities: set[tuple[int, int]], *, passive=None, deployment=None) -> None:
    temporary = STATE.with_suffix(".tmp")
    value = {"project": PROJECT, "identities": sorted(identities)}
    if passive is not None:
        value['passive_session'] = passive
    if deployment is not None:value['deployment']=deployment
    temporary.write_text(json.dumps(value))
    temporary.replace(STATE)


def remembered_identities() -> set[tuple[int, int]]:
    if not STATE.exists():
        return set()
    data = json.loads(STATE.read_text())
    if data.get("project") != PROJECT:
        raise ValueError("Process state belongs to another project")
    return {tuple(identity) for identity in data["identities"]}


def container_init_ticks():
    """Namespace generation uses /proc/1/stat only; init environment is not needed."""
    fields = Path('/proc/1/stat').read_text().rpartition(')')[2].split()
    ticks = int(fields[19])
    if fields[0] == 'Z' or ticks < 0:
        raise ValueError('Container init generation invalid')
    return ticks


def passive_context():
    """Existing lifecycle session/boot plus its exact container execution, never a guessed owner."""
    owner = os.environ.get('TFG_PASSIVE_SESSION_ID')
    boot = os.environ.get('TFG_PASSIVE_SESSION_BOOT_ID')
    raw = os.environ.get('TFG_PASSIVE_SESSION_EXECUTION')
    if not any((owner, boot, raw)):
        return None
    if (not owner or str(UUID(owner)) != owner or not boot or not raw
            or os.environ.get('TFG_SIM_PROFILE') != 'rover_only'
            or os.environ.get('TFG_DIAGNOSTIC_CLOSE_TARGET')
            or os.environ.get('TFG_DIAGNOSTIC_CLOSE_BOOT_ID') or os.environ.get('TFG_DIAGNOSTIC_AGENT')):
        raise ValueError('Passive session identity/profile/mode invalid')
    execution = json.loads(raw)
    identity = execution.get('persistent_identity', {})
    cid = identity.get('container_id')
    if (not isinstance(cid, str) or len(cid) != 64 or any(c not in '0123456789abcdef' for c in cid)
            or execution.get('container_boot_id') != boot
            or not execution.get('container_started_at')
            or Path('/proc/sys/kernel/random/boot_id').read_text().strip() != boot):
        raise ValueError('Passive container execution/boot changed or unknown')
    init_ticks = container_init_ticks()
    expected_init = os.environ.get('TFG_PASSIVE_SESSION_INIT_TICKS')
    if expected_init is not None and (not expected_init.isdigit() or int(expected_init) != init_ticks):
        raise ValueError('Container init generation changed after preflight')
    return {'session_id': owner, 'boot_id': boot, 'profile': 'rover_only',
            'environment_execution': execution, 'container_init_ticks': init_ticks}


def select_passive_owned(table, context, remembered=()):
    """Select exact inherited owner+boot+profile; incomplete or conflicting descendants block."""
    def matches(p):
        return (p.passive_session_id == context['session_id'] and p.passive_boot_id == context['boot_id']
                and p.profile_tag == context['profile'] and p.tagged)
    owned = {pid: p for pid, p in table.items() if matches(p)}
    for p in table.values():
        if p.identity in remembered and not matches(p):
            raise ValueError('Remembered process changed passive ownership')
    while True:
        children = {pid: p for pid, p in table.items() if p.ppid in owned}
        if any(not matches(p) for p in children.values()):
            raise ValueError('Passive descendant ownership incomplete or conflicting')
        added = children.keys() - owned.keys()
        owned.update(children)
        if not added:
            return owned


def passive_stop_inventory(context, *, scan=snapshot):
    if context is None or STATE.is_symlink() or not STATE.is_file():
        raise ValueError('Passive recorded launch state unavailable')
    value = json.loads(STATE.read_text())
    if value.get('project') != PROJECT or value.get('passive_session') != context:
        raise ValueError('Passive recorded session differs from requested STOP')
    if 'deployment' in value:
        root=verify_private_deployment(context)
        if value['deployment']!={'root':str(root),'manifest_sha256':hashlib.sha256((root/'deployment.json').read_bytes()).hexdigest()}:
            raise ValueError('Recorded private deployment differs before STOP')
    remembered = remembered_identities()
    table = scan()  # raises on unreadable/incomplete /proc; nothing has been signalled
    owned = select_passive_owned(table, context, remembered)
    all_owned = select_owned(table, remembered)
    if any(pid not in owned and not p.zombie for pid, p in all_owned.items()):
        raise ValueError('Another project session present; no passive cleanup')
    if unattributed_auxiliaries(table, owned):
        raise ValueError('Unattributed auxiliary processes present')
    return table, owned, remembered


def check_passive_start():
    context = passive_context()
    if context is None:
        raise ValueError('Passive START requires session identity')
    launch = json.loads(os.environ.get('TFG_SIM_START_CONTEXT', '{}'))
    if (launch.get('lifecycle_id') != context['session_id'] or launch.get('profile') != context['profile']
            or launch.get('environment') != context['environment_execution']['persistent_identity']):
        raise ValueError('Passive START lifecycle/environment identity differs')
    table = snapshot()
    owned = select_owned(table, remembered_identities())
    if STATE.exists() or PID_FILE.exists() or owned or unattributed_auxiliaries(table, owned):
        raise ValueError('Passive START inventory not clear; cleanup is never automatic')
    return {'success': True, 'session_id': context['session_id'], 'container_init_ticks': context['container_init_ticks'], 'scope': 'READ_ONLY_CLEAR_INVENTORY'}


def readonly_probe_source(probe, *, source=None, profiles=None):
    """Bundle trusted source into a read-only stdio probe, without copying files into the container."""
    if probe not in ('check_passive_start', 'verify_passive_stop'):
        raise ValueError('Unknown read-only probe')
    if profiles is None:
        profiles = Path(sys.modules[get_profile.__module__].__file__).read_text()
    if source is None:
        source = Path(__file__).read_text()
    return ("import sys,types,json,builtins\n"
            "p=types.ModuleType('tfg_simulation_profiles');sys.modules[p.__name__]=p\n"
            f"profile_code={profiles!r}\nexec(profile_code,p.__dict__)\n"
            "m=types.ModuleType('tfg_readonly_processes');sys.modules[m.__name__]=m\n"
            "m.__file__='/tmp/tfg_sim_processes.py'\n"
            "original_import=builtins.__import__\n"
            "def verified_import(name,globals=None,locals=None,fromlist=(),level=0):\n"
            " if level==0 and name in ('ros2_gazebo.simulation_profiles','tfg_simulation_profiles'):return p\n"
            " if level or name.split('.')[0] not in {'__future__','argparse','ast','hashlib','dataclasses','datetime','json','os','pathlib','signal','stat','subprocess','sys','time','uuid','re'}:raise ImportError('Unverified import in passive reader: '+name)\n"
            " return original_import(name,globals,locals,fromlist,level)\n"
            "m.__dict__['__builtins__']=dict(vars(builtins),__import__=verified_import)\n"
            f"source_code={source!r}\nexec(source_code,m.__dict__)\n"
            f"print(json.dumps(m.{probe}()))\n")


PASSIVE_START_SOURCES = (
    'gazebo/ros2_gazebo/sim/scripts/sim_processes.py',
    'gazebo/ros2_gazebo/sim/scripts/start_sim_backend.sh',
    'gazebo/ros2_gazebo/simulation_profiles.py',
    'gazebo/ros2_gazebo/sim/launch/tfg_rover_only.launch.py',
)


def stage_passive_start(directory):
    """Capture the lifecycle-bound inputs once; no Docker calls or container writes."""
    root = Path(__file__).resolve().parents[4]
    context = json.loads(os.environ['TFG_SIM_START_CONTEXT'])
    expected = context.get('passive_source_hashes')
    if not isinstance(expected, dict) or set(expected) != set(PASSIVE_START_SOURCES):
        raise ValueError('Exact lifecycle passive source hashes required')
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir() or any(directory.iterdir()):
        raise ValueError('Fresh private staging directory required')
    captured = {}
    for name in PASSIVE_START_SOURCES:
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('Passive source unavailable')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected[name]:
            raise ValueError('Passive source differs from lifecycle reference')
        captured[name] = raw
    for name, raw in captured.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        path.chmod(0o400)
    package_init = directory/'gazebo/ros2_gazebo/__init__.py'
    package_init.write_bytes(b''); package_init.chmod(0o400)
    manifest = {'project_root': str(root), 'source_hashes': expected}
    (directory / 'sources.json').write_text(json.dumps(manifest))
    (directory / 'sources.json').chmod(0o400)
    verify_passive_sources(directory)


def verify_passive_sources(directory):
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError('Passive staging directory replaced')
    package_init = directory/'gazebo/ros2_gazebo/__init__.py'
    if package_init.is_symlink() or package_init.read_bytes() != b'':
        raise ValueError('Captured package initializer changed')
    manifest = json.loads((directory / 'sources.json').read_text())
    expected = json.loads(os.environ['TFG_SIM_START_CONTEXT']).get('passive_source_hashes')
    if not isinstance(expected, dict) or set(expected) != set(PASSIVE_START_SOURCES) or manifest['source_hashes'] != expected:
        raise ValueError('Passive source reference changed')
    captured = {}
    for name, digest in expected.items():
        for path in (Path(manifest['project_root']) / name, directory / name):
            if path.is_symlink() or not path.is_file():
                raise ValueError('Passive source unavailable or replaced')
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError('Passive source changed after capture')
        captured[name] = raw
    return captured


def guard_passive_start(directory):
    """Full metadata bracket. A new PID1 generation cannot legitimize a new execution."""
    verify_passive_sources(directory)
    expected = json.loads(os.environ['TFG_PASSIVE_SESSION_EXECUTION'])
    identity = expected['persistent_identity']
    def read(args):
        result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=3, check=True)
        return json.loads(result.stdout)
    engine = read(['info', '--format', '{{json .ID}}'])
    fmt = ('{"container_id":{{json .Id}},"name":{{json .Name}},'
           '"created_at":{{json .Created}},"image_id":{{json .Image}},"state":{{json .State}}}')
    observed = read(['inspect', '--type', 'container', '--format', fmt, identity['container_id']])
    current = {key: observed.get(key) for key in ('container_id', 'name', 'created_at', 'image_id')}
    current['engine_id'] = engine
    state = observed['state']
    if (current != identity or not isinstance(engine, str) or not engine
            or read(['info', '--format', '{{json .ID}}']) != engine
            or state.get('Status') != 'running' or state.get('Running') is not True
            or type(state.get('Pid')) is not int or state['Pid'] <= 0
            or any(state.get(key) is not False for key in ('Paused', 'Restarting', 'Dead'))
            or state.get('StartedAt') != expected['container_started_at']):
        raise ValueError('Passive execution changed or UNKNOWN')
    verify_passive_sources(directory)


def _private_directory(context, *, create=False):
    import stat
    base=PASSIVE_DEPLOYMENT_BASE
    before=base.lstat()
    if not stat.S_ISDIR(before.st_mode):raise ValueError('Unsafe private deployment base')
    parent=os.open(base,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    name='tfg-passive-'+str(UUID(context['session_id']))
    try:
        if create:os.mkdir(name,0o700,dir_fd=parent) # no reuse, even after partial failure
        fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
        current=os.fstat(fd);linked=os.stat(name,dir_fd=parent,follow_symlinks=False)
        if (current.st_uid!=os.geteuid() or current.st_mode&0o077
                or (current.st_dev,current.st_ino)!=(linked.st_dev,linked.st_ino)
                or (before.st_dev,before.st_ino)!=(os.fstat(parent).st_dev,os.fstat(parent).st_ino)):
            os.close(fd);raise ValueError('Private deployment directory changed/foreign')
        return base/name,fd
    finally:os.close(parent)


def _private_read(fd,name):
    import stat
    descriptor=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    with os.fdopen(descriptor,'rb') as handle:
        before=os.fstat(handle.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.geteuid() or before.st_nlink!=1
                or before.st_mode&0o222 or before.st_size>2*1024*1024):raise ValueError('Unsafe private input')
        raw=handle.read(2*1024*1024+1);after=os.fstat(handle.fileno())
    linked=os.stat(name,dir_fd=fd,follow_symlinks=False)
    key=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns,s.st_mode)
    if key(before)!=key(after) or key(before)!=key(linked) or len(raw)!=before.st_size:
        raise ValueError('Private input changed during read')
    return raw


def verify_private_deployment(context):
    root,fd=_private_directory(context)
    try:
        value=json.loads(_private_read(fd,'deployment.json'),object_pairs_hook=_unique_json_object)
        hashes=json.loads(os.environ['TFG_SIM_START_CONTEXT'])['passive_source_hashes']
        expected={'tfg_sim_processes.py':hashes[PASSIVE_START_SOURCES[0]],
                  'tfg_simulation_profiles.py':hashes['gazebo/ros2_gazebo/simulation_profiles.py'],
                  get_profile('rover_only').launch_file:hashes['gazebo/ros2_gazebo/sim/launch/tfg_rover_only.launch.py']}
        if value!={'schema':'tfg.private-passive-deployment/1','context':context,'files':expected}:
            raise ValueError('Private deployment identity/source revision differs')
        if set(os.listdir(fd))-set(expected)-{'deployment.json','tfg_demo.log'}:
            raise ValueError('Unexpected private deployment input')
        if 'tfg_demo.log' in os.listdir(fd):
            import stat
            log=os.stat('tfg_demo.log',dir_fd=fd,follow_symlinks=False)
            if not stat.S_ISREG(log.st_mode) or log.st_uid!=os.geteuid() or log.st_nlink!=1:
                raise ValueError('Unsafe private runtime log')
        for name,sha in expected.items():
            if hashlib.sha256(_private_read(fd,name)).hexdigest()!=sha:raise ValueError('Private deployed source differs')
        return root
    finally:os.close(fd)


def deploy_private_passive(source,profiles,launch):
    context=passive_context()
    if context is None:raise ValueError('Protected passive context required')
    hashes=json.loads(os.environ['TFG_SIM_START_CONTEXT'])['passive_source_hashes']
    files={'tfg_sim_processes.py':source,'tfg_simulation_profiles.py':profiles,get_profile('rover_only').launch_file:launch}
    expected={'tfg_sim_processes.py':hashes[PASSIVE_START_SOURCES[0]],
              'tfg_simulation_profiles.py':hashes['gazebo/ros2_gazebo/simulation_profiles.py'],
              get_profile('rover_only').launch_file:hashes['gazebo/ros2_gazebo/sim/launch/tfg_rover_only.launch.py']}
    if {n:hashlib.sha256(raw).hexdigest() for n,raw in files.items()}!=expected:
        raise ValueError('Captured deployment hashes differ before any write')
    root,fd=_private_directory(context,create=True)
    try:
        manifest={'schema':'tfg.private-passive-deployment/1','context':context,'files':expected}
        for name,raw in {**files,'deployment.json':json.dumps(manifest).encode()}.items():
            descriptor=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400,dir_fd=fd)
            with os.fdopen(descriptor,'wb') as handle:handle.write(raw);handle.flush();os.fsync(handle.fileno())
        os.fsync(fd)
    finally:os.close(fd)
    if verify_private_deployment(context)!=root or passive_context()!=context:
        raise ValueError('Deployment execution changed')
    return root


def passive_start_payload(directory, kind):
    """Probe and launch use the SAME captured bytes; no later read of host source."""
    captured = verify_passive_sources(directory)
    source = captured[PASSIVE_START_SOURCES[0]].decode()
    profiles = captured['gazebo/ros2_gazebo/simulation_profiles.py'].decode()
    probe = readonly_probe_source('check_passive_start', source=source, profiles=profiles)
    if kind == 'probe':
        return probe
    if kind not in ('launch','verify'):
        raise ValueError('Unknown passive payload')
    tree=ast.parse(probe)
    terminal=ast.parse('print(json.dumps(m.check_passive_start()))').body[0]
    if ast.dump(tree.body[-1])!=ast.dump(terminal):raise ValueError('Unexpected captured START probe structure')
    prefix=ast.unparse(ast.fix_missing_locations(ast.Module(body=tree.body[:-1],type_ignores=[])))+'\n'
    if kind=='verify':
        return (prefix+'context=m.passive_context()\nroot=m.verify_private_deployment(context)\n'
                'm.LOG_FILE=root/"tfg_demo.log"\nprint(json.dumps(m.verify_start_log()))\n')
    launch = captured['gazebo/ros2_gazebo/sim/launch/tfg_rover_only.launch.py']
    # One exec: namespace generation check precedes ALL writes and the launch.
    # A restart kills this runner; it cannot continue in the next namespace.
    return (prefix + 'm.check_passive_start()\n' + f'launch={launch!r}\n'
            + 'root=m.deploy_private_passive(source_code.encode(),profile_code.encode(),launch)\n'
            + 'm.__file__=str(root/"tfg_sim_processes.py")\np.__file__=str(root/"tfg_simulation_profiles.py")\n'
            + 'result=m.start("rover_only");print(json.dumps(result));sys.exit(0 if result["success"] else 1)\n')


def validate_stop_probe_result(value, session_id, generation=None):
    """One exact positive wire contract, shared by host and in-container revalidation."""
    if (type(value) is not dict or set(value) != {'success', 'session_id', 'container_init_ticks', 'processes'}
            or value['success'] is not True or value['session_id'] != session_id
            or type(value['session_id']) is not str
            or type(value['container_init_ticks']) is not int or value['container_init_ticks'] < 0
            or type(value['processes']) is not list):
        raise ValueError('Invalid or non-positive passive STOP probe')
    if generation is not None and value['container_init_ticks'] != generation:
        raise ValueError('Passive STOP generation differs from positive probe')
    seen = set()
    for identity in value['processes']:
        if (type(identity) is not list or len(identity) != 2
                or type(identity[0]) is not int or identity[0] <= 0
                or type(identity[1]) is not int or identity[1] < 0 or identity[0] in seen):
            raise ValueError('Invalid or duplicate passive process identity')
        seen.add(identity[0])
    return value['container_init_ticks']


def _unique_json_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Duplicate STOP probe field')
        value[key] = item
    return value


def passive_stop_probe(directory):
    """Generate from explicit captured bytes, independent of ambient host imports."""
    captured = verify_passive_sources(directory)
    return readonly_probe_source('verify_passive_stop',
        source=captured[PASSIVE_START_SOURCES[0]].decode(),
        profiles=captured['gazebo/ros2_gazebo/simulation_profiles.py'].decode())


def passive_stop_runner(directory, probe=None):
    """Transform the exact captured producer AST, preserving its preflight call."""
    canonical = passive_stop_probe(directory)
    tree = ast.parse(canonical if probe is None else probe)
    expected = ast.parse(canonical)
    terminal = ast.parse('print(json.dumps(m.verify_passive_stop()))').body[0]
    if (not tree.body or ast.dump(tree, include_attributes=False) != ast.dump(expected, include_attributes=False)
            or ast.dump(tree.body[-1], include_attributes=False) != ast.dump(terminal, include_attributes=False)):
        raise ValueError('Unexpected passive probe structure or captured code')
    tree.body[-1:] = ast.parse(
        '_stop_check = m.verify_passive_stop()\n'
        'm.validate_stop_probe_result(_stop_check, m.os.environ["TFG_PASSIVE_SESSION_ID"], '
        'int(m.os.environ["TFG_PASSIVE_SESSION_INIT_TICKS"]))\n'
        'result = m.shutdown()\n'
        'print(json.dumps(result))\n'
        'sys.exit(0 if type(result) is dict and result.get("success") is True else 1)\n').body
    return ast.unparse(ast.fix_missing_locations(tree))


def verify_passive_stop():
    context = passive_context()
    _, owned, _ = passive_stop_inventory(context)
    return {'success': True, 'session_id': context['session_id'], 'container_init_ticks': context['container_init_ticks'], 'processes': [list(p.identity) for p in owned.values()]}


def shutdown(*, scan=snapshot, send=os.kill, read=read_process,
             monotonic=time.monotonic, sleep=time.sleep) -> dict:
    passive = passive_context()
    raw_descriptor = os.environ.get('TFG_DIAGNOSTIC_CLOSE_TARGET')
    boot_fence = os.environ.get('TFG_DIAGNOSTIC_CLOSE_BOOT_ID')
    if bool(raw_descriptor) != bool(boot_fence):
        raise ValueError('Diagnostic STOP requires descriptor and boot together')
    if passive:
        _, _, remembered = passive_stop_inventory(passive, scan=scan)
    else:
        if STATE.exists() and json.loads(STATE.read_text()).get('passive_session'):
            raise ValueError('Passive state requires exact session STOP; no general fallback')
        remembered = remembered_identities()
    boot_fence = os.environ.get('TFG_DIAGNOSTIC_CLOSE_BOOT_ID')
    selection_fence = None
    if boot_fence:
        if Path('/proc/sys/kernel/random/boot_id').read_text().strip() != boot_fence:
            raise ValueError('Failed-start close boot changed; no signals')
        selection_fence = diagnostic_api().digest(json.loads(os.environ['TFG_DIAGNOSTIC_CLOSE_TARGET']))
    sent = []
    observed = {}
    errors = []
    # Diagnostic observers drain until vehicle/server cleanup finishes. Their
    # exit is then observed inside the SAME 12+5+3 second total cleanup budget.
    coordination=begin_diagnostic_closure(read=read)
    observers=coordination['observers'] if coordination else set()
    total_deadline=monotonic()+20.0

    def discover():
        table = scan()
        if passive:
            if passive_context() != passive:
                raise ValueError('Passive execution changed during shutdown')
            _, owned, _ = passive_stop_inventory(passive, scan=lambda: table)
        elif selection_fence:
            # Exact inherited session descriptor, or descendants/identities first
            # established in THIS cleanup. Generic project tags are insufficient.
            owned = select_session_owned(table,selection_fence,scoped_remembered)
            scoped_remembered.update(p.identity for p in owned.values())
        else:owned = select_owned(table, remembered)
        observed.update({p.identity:asdict(p) for p in owned.values()})
        remembered.update(p.identity for p in owned.values())
        # Retain ownership across parent exit, reparenting, or interrupted cleanup.
        save_state(remembered, passive=passive)
        return table, {pid: p for pid, p in owned.items() if not p.zombie}

    def signal_one(process, sig, protected):
        if process.pid in protected:
            errors.append(f"Refusing to signal own shell/ancestor PID {process.pid}")
            return
        current = read(process.pid)
        if current is None or current.identity != process.identity:
            return  # PID exited or was reused; never signal its replacement.
        if passive and (passive_context() != passive or current.argv != process.argv
                or current.ppid != process.ppid or current.passive_session_id != passive['session_id']
                or current.passive_boot_id != passive['boot_id'] or current.profile_tag != 'rover_only'
                or not current.tagged):
            errors.append('Passive process identity/ownership changed; no signal')
            return
        if selection_fence and (Path('/proc/sys/kernel/random/boot_id').read_text().strip()!=boot_fence
                or current.argv!=process.argv or current.diagnostic_selection_sha256!=process.diagnostic_selection_sha256):
            errors.append('Close process/session context changed; no signal')
            return
        try:
            send(process.pid, sig)
            sent.append({"pid": process.pid, "start_ticks": process.start_ticks, "signal": sig.name,
                         "process":asdict(current),"boot_id":boot_fence})
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            errors.append(str(exc))

    scoped_remembered=set()
    for sig, grace in ((signal.SIGINT, 12.0), (signal.SIGTERM, 5.0), (signal.SIGKILL, 3.0)):
        table, owned = discover()
        infrastructure={pid:p for pid,p in owned.items() if p.identity not in observers}
        if not infrastructure:
            break
        protected = protected_pids(table)
        # Give all project supervisors a chance to shut their own children down.
        # Orphans (no live project ancestor) get SIGINT as well.
        roots = {pid: p for pid, p in infrastructure.items() if p.ppid not in infrastructure or is_project_launch(p)}
        targets = roots if sig == signal.SIGINT else infrastructure
        for process in targets.values():
            signal_one(process, sig, protected)
        deadline = min(total_deadline,monotonic() + grace)
        while monotonic() < deadline:
            _, owned = discover()
            if not any(p.identity not in observers for p in owned.values()):
                break
            sleep(0.25)
    if coordination:
        table,owned=discover()
        infrastructure=[p for p in owned.values() if p.identity not in observers]
        ambiguous=unattributed_auxiliaries(table,owned) if selection_fence else unattributed_auxiliaries(table,select_owned(table,remembered))
        finish_diagnostic_closure(coordination,success=not infrastructure and not errors and not ambiguous)
        while monotonic()<total_deadline:
            _,owned=discover()
            if not any(p.identity in observers for p in owned.values()):break
            sleep(0.1)
    final_table, remaining = discover()
    ambiguous = unattributed_auxiliaries(final_table, remaining) if selection_fence else unattributed_auxiliaries(final_table, select_owned(final_table, remembered))
    if selection_fence:
        # Other project sessions must never be signaled or cleared incidentally.
        ambiguous = list({p.pid:p for p in [*ambiguous,*select_owned(final_table,remembered).values()]
                          if p.pid not in remaining and not p.zombie}.values())
    if not remaining and not ambiguous and not errors:
        STATE.unlink(missing_ok=True)
        PID_FILE.unlink(missing_ok=True)
    return {"success": not remaining and not ambiguous and not errors, "signals": sent, "errors": errors,
            "diagnostic_coordination_errors":coordination['observer_errors'] if coordination else [],
            "unattributed_auxiliaries": [asdict(p) for p in ambiguous],
            "remaining": [asdict(p) for p in remaining.values()],
            "observed_processes":list(observed.values()),
            "diagnostic_agent": diagnostic_summary()}


def begin_diagnostic_closure(*,read=read_process):
    """Only the protected explicit close path; no historical-pointer inference."""
    raw=os.environ.get('TFG_DIAGNOSTIC_CLOSE_TARGET')
    if not raw:return None
    value=json.loads(raw);diagnostic_api().check_frozen_descriptor(value)
    if json.loads(DIAGNOSTIC_STATE.read_text())!={**value,'status':'BLOCKED','source_association_verified':False,'movement_authorized':False}:
        raise ValueError('Diagnostic close pointer differs')
    prefix=Path(value['prefix']);monitor=json.loads((prefix/'capture/monitor.json').read_text())
    if monitor.get('cleanup_protocol')!='DEFERRED_OBSERVER_SHUTDOWN_V1':return None
    parent=json.loads((prefix/'capture/monitor_supervisor.json').read_text())
    identities=[monitor['monitor']]
    observer_errors=[]
    if parent.get('supervisor'):identities.append(parent['supervisor'])
    else:observer_errors.append('Retained diagnostic parent identity unavailable')
    boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip();current=read(os.getpid())
    if current is None or any(i['boot_id']!=boot for i in identities):raise ValueError('Closure owner/monitor identity unknown')
    observers=set()
    for i in identities:
        p=read(i['pid'])
        if p is None or p.start_ticks!=i['start_ticks'] or str(prefix/'monitor.py') not in p.argv:
            observer_errors.append('Diagnostic observer missing/changed before cleanup')
            continue
        observers.add(p.identity)
    payload={'lifecycle_id':value['lifecycle_id'],'selection_sha256':value['selection_sha256'],
        'cleanup_owner':{'pid':current.pid,'start_ticks':current.start_ticks,'boot_id':boot},
        'source':'PROTECTED_PROCESS_CLEANUP','observer_errors':observer_errors,
        'requested_at_utc':datetime.now(timezone.utc).isoformat()}
    target=prefix/'capture/closure-request.json'
    if target.exists():raise ValueError('Prior cleanup request exists; inspect without replay')
    diagnostic_api().atomic_record(target,payload)
    return {'prefix':prefix,'request':payload,'observers':observers,'observer_errors':observer_errors}


def finish_diagnostic_closure(value,*,success):
    diagnostic_api().atomic_record(value['prefix']/'capture/cleanup-finished.json',
        {**value['request'],'infrastructure_cleanup_complete':success,
         'finished_at_utc':datetime.now(timezone.utc).isoformat()})


def diagnostic_api():
    try:
        from ros2_gazebo.rover_xrce_trace import selection
    except ModuleNotFoundError as exc:
        if exc.name not in {'ros2_gazebo','ros2_gazebo.rover_xrce_trace'}: raise
        import tfg_diagnostic_agent as selection
    return selection


def diagnostic_summary():
    if not DIAGNOSTIC_STATE.exists(): return None
    try:
        pointer=json.loads(DIAGNOSTIC_STATE.read_text())
        prefix=Path(pointer['prefix'])
        return {'selection':pointer,'monitor':json.loads((prefix/'capture/monitor.json').read_text()),
                'monitor_exit':json.loads((prefix/'capture/monitor_exit.json').read_text()) if (prefix/'capture/monitor_exit.json').exists() else
                    {'state':'UNKNOWN','return_code':None,'reason':'NO_PARENT_WAIT_STATUS_AVAILABLE'},
                'monitor_supervisor':json.loads((prefix/'capture/monitor_supervisor.json').read_text()) if (prefix/'capture/monitor_supervisor.json').exists() else
                    {'phase':'UNKNOWN','reason':'NO_RETAINED_PARENT_RECORD'},
                'scope':'LAST_DIAGNOSTIC_SESSION_NOT_A_RESERVATION_OR_IDENTITY_APPROVAL'}
    except (OSError,ValueError,KeyError) as exc:
        return {'capture_complete':False,'error':str(exc),'status':'BLOCKED'}


def record_monitor_exit(child, return_code, prefix, identity):
    """Only actual Popen parent wait status; never inferred from a receipt/PID absence.

    Once this short-lived supervisor exits there is no retained wait handle;
    subsequent summaries explicitly report UNKNOWN unless this record exists.
    """
    if child.pid!=identity.pid or type(return_code) is not int:
        raise ValueError('Monitor wait identity/status mismatch')
    # A retained monitor parent may already have recorded its child's real rc.
    # This startup poll concerns the parent; do not overwrite the child's record.
    retained_parent=('--supervise' in getattr(child,'args',()) or '--supervise' in getattr(identity,'argv',()))
    path=prefix/('capture/monitor_supervisor_exit.json' if retained_parent or (prefix/'capture/monitor_exit.json').exists()
                 else 'capture/monitor_exit.json')
    diagnostic_api().atomic_record(path,
        {'state':'PARENT_WAIT_STATUS_OBSERVED','return_code':return_code,
         'pid':identity.pid,'start_ticks':identity.start_ticks,
         'observed_monotonic':time.monotonic(),'observed_at_utc':datetime.now(timezone.utc).isoformat(),
         'source':'SUPERVISOR_POPEN_POLL_NOT_MONITOR_RECEIPT'})


def verify_start_log():
    """Read only this launch's bounded log; fail closed on acquisition errors.

    This is a late guard, not a promise that project locks exclude foreign binds.
    """
    with LOG_FILE.open('rb') as stream:data=stream.read(2*1024*1024+1)
    if len(data)>2*1024*1024:raise RuntimeError('Startup log coverage budget exceeded')
    import re
    if re.search(rb'address already in use|eaddrinuse|(?:bind|binding)[^\r\n]{0,80}(?:fail|error)|(?:fail|unable)[^\r\n]{0,80}bind',data,re.I):
        raise RuntimeError('Startup resource acquisition/bind failure reported; no automatic retry')
    return {'success':True,'scope':'CURRENT_LAUNCH_LOG_ACQUISITION_ERRORS_ONLY'}


def verify_acquisition():
    """At readiness, require actual fixed endpoints owned by this launch tree."""
    import sys
    sys.path[:0]=['/workspace/tfg/gazebo','/workspace/tfg/src']
    from ros2_gazebo.rover_xrce_trace import present_resources as resources
    result={'success':False,'scope':'FIXED_ENDPOINTS_ACQUIRED_BY_CURRENT_PROJECT_TREE',
            'observed_at_utc':datetime.now(timezone.utc).isoformat(),
            'resource_observation':None,'decision':None}
    try:
        verify_start_log()
        config=resources.read_config()
        scope=resources.scope(INSTALLED_ROVER_LAUNCH.read_text(),config)
        table=snapshot()
        if os.environ.get('TFG_DIAGNOSTIC_AGENT'):
            selected=json.loads(os.environ['TFG_DIAGNOSTIC_AGENT'])
            diagnostic_api().check_frozen_descriptor(selected)
            pointer=json.loads(DIAGNOSTIC_STATE.read_text())
            if pointer!={**selected,'status':'BLOCKED','source_association_verified':False,'movement_authorized':False}:
                raise ValueError('Acquisition diagnostic pointer/session differs')
            sha=diagnostic_api().digest(selected)
            owned=select_session_owned(table,sha)
            result['ownership_context']={'lifecycle_id':selected['lifecycle_id'],
                                         'descriptor_sha256':sha,'basis':'EXACT_SESSION_AND_DESCENDANTS'}
        else:owned=select_owned(table,remembered_identities())
        result['known_processes']=[{'pid':p.pid,'start_ticks':p.start_ticks} for p in owned.values()]
        observation=resources.collect(scope,known_processes={p.identity for p in owned.values()})
        result['resource_observation']=observation
        result['resource_serialized_bytes']=len(json.dumps(observation).encode())
        result['resource_byte_limit']=resources.s.MAX_BYTES
        result['decision']=resources.acquisition_decision(observation)
        resources.require_acquired(observation)
        result['success']=True
    except Exception as exc:
        result['error']=type(exc).__name__+': '+str(exc)
    return result


def start(profile="two_drones") -> dict:
    global LOG_FILE
    selected = get_profile(profile)
    passive = passive_context()
    if selected.name == 'rover_only':
        check_passive_start()
        if not os.environ.get('TFG_PASSIVE_SESSION_INIT_TICKS'):
            raise ValueError('Passive launch requires the preflight init generation')
        private=verify_private_deployment(passive)
        LOG_FILE=private/'tfg_demo.log'
    elif passive is not None:
        raise ValueError('Passive identity with non-passive profile')
    table = snapshot()
    owned = select_owned(table, remembered_identities())
    if owned or unattributed_auxiliaries(table, owned):
        raise RuntimeError("Project processes remain; refusing a second launch")
    if LOG_FILE.exists():
        if passive:raise ValueError('Private launch log already exists; no replay')
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        LOG_FILE.rename(LOG_FILE.with_name(f"tfg_demo.{timestamp}.{uuid4().hex[:8]}.log"))
    environment = {**os.environ, MARKER: PROJECT}
    if passive:environment['PYTHONDONTWRITEBYTECODE']='1'
    diagnostic = None
    if environment.get('TFG_DIAGNOSTIC_AGENT'):
        if selected.name != 'two_drones_rover':raise ValueError('Diagnostic selection/profile mismatch')
        environment, diagnostic = diagnostic_api().configure(environment)
    else:
        environment.pop('TFG_XRCE_TRACE',None)
    # Background shell/nohup SIGINT inheritance must not disable graceful shutdown.
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    watcher = None
    with LOG_FILE.open("wb") as log:
        if diagnostic:
            prefix=Path(diagnostic['prefix'])
            diagnostic_api().atomic_record(DIAGNOSTIC_STATE,diagnostic)
            with (prefix/'capture/supervisor.log').open('xb') as watcher_log:
                watcher=subprocess.Popen(['/usr/bin/python3',str(prefix/'monitor.py'),'--supervise',str(prefix)],
                    env=environment,cwd='/',start_new_session=True,stdin=subprocess.DEVNULL,
                    stdout=watcher_log,stderr=subprocess.STDOUT)
            observed_watcher=read_process(watcher.pid)
            if observed_watcher is None:raise RuntimeError('Diagnostic monitor disappeared before launch')
            save_state({observed_watcher.identity})
        child = subprocess.Popen(
            ["ros2", "launch", *([str(private/selected.launch_file)] if passive else [selected.launch_package,selected.launch_file]),
             *selected.fixed_launch_arguments, "gui:=" + ("false" if os.environ.get("TFG_SIM_GUI") == "false" else "true")],
            env=environment, cwd="/", start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
        )
    process = read_process(child.pid)
    if process is None:
        raise RuntimeError("Launch exited before its identity could be saved; inspect /tmp/tfg_demo.log")
    if passive and (passive_context() != passive or not process.tagged
            or process.passive_session_id != passive['session_id'] or process.passive_boot_id != passive['boot_id']
            or process.profile_tag != 'rover_only' or not is_project_launch(process)):
        raise ValueError('Launched process ownership/generation not confirmed; retain restrictions')
    if diagnostic:
        diagnostic_api().atomic_record(Path(diagnostic['prefix'])/'launch.json',
            {'process':{'pid':process.pid,'start_ticks':process.start_ticks,
                        'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}})
    deployment=({'root':str(private),'manifest_sha256':hashlib.sha256((private/'deployment.json').read_bytes()).hexdigest()}
                if passive else None)
    save_state({process.identity} | ({observed_watcher.identity} if watcher else set()), passive=passive,deployment=deployment)
    PID_FILE.write_text(str(child.pid))  # compatibility only; never used to select a victim
    rover_identity = start_rover_identity(process, environment) if selected.name == "two_drones_rover" else None
    if diagnostic:
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            verify_start_log()
            report=diagnostic_summary()
            monitor_rc=watcher.poll()
            if monitor_rc is not None:
                record_monitor_exit(watcher,monitor_rc,Path(diagnostic['prefix']),observed_watcher)
            if monitor_rc is not None or report and report.get('monitor',{}).get('phase') in {'FAILED','INCOMPLETE'}:
                raise RuntimeError('Diagnostic monitor/agent startup failed; inspect retained evidence')
            if report and report.get('monitor',{}).get('phase')=='OBSERVING':break
            time.sleep(.1)
        else:raise RuntimeError('Diagnostic agent/library identity not confirmed; no retry')
    return {"success": True, "pid": child.pid, "start_ticks": process.start_ticks,
            "log_path": str(LOG_FILE), "rover_identity_worker": rover_identity,
            "diagnostic_agent": diagnostic_summary() if diagnostic else None}



def start_rover_identity(launch_process, environment):
    """Start ONE passive child. It owns no execution reservation or command API."""
    try:
        from ros2_gazebo.rover_identity_worker import publish_record
    except ModuleNotFoundError as exc:
        if exc.name not in {"ros2_gazebo", "ros2_gazebo.rover_identity_worker"}:
            raise
        from tfg_rover_identity_worker import publish_record
    context = json.loads(environment.get("TFG_SIM_START_CONTEXT", "{}"))
    identifier = context["lifecycle_id"]
    if str(UUID(identifier)) != identifier or context["profile"] != "two_drones_rover":
        raise ValueError("Wrong protected lifecycle/profile context")
    installed = INSTALLED_ROVER_LAUNCH
    if hashlib.sha256(installed.read_bytes()).hexdigest() != context['launch_sha256']:
        raise ValueError('Installed launch differs from protected host launch')
    root = ROVER_IDENTITY_ROOT / identifier
    root.mkdir(parents=True, exist_ok=False)  # never overwrite/restart a previous worker
    context.update(vehicle_id='rover_01', interface='v3', namespace='/rover1',
                   launch_process={'pid': launch_process.pid, 'start_ticks': launch_process.start_ticks,
                                   'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()})
    context_path = root/'context.json'
    publish_record(context_path, context)
    with (root/'worker.log').open('xb') as log:
        worker = subprocess.Popen(['python3', '/tmp/tfg_rover_identity_worker.py', '--context', str(context_path)],
            env=environment, cwd='/', start_new_session=True, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT)
    identity = read_process(worker.pid)
    if identity is None:
        raise RuntimeError('Passive worker disappeared at start; no automatic restart')
    save_state(remembered_identities() | {launch_process.identity, identity.identity})
    return {'pid': identity.pid, 'start_ticks': identity.start_ticks,
            'context_path': str(context_path), 'record_path': str(root/'worker.json'),
            'log_path': str(root/'worker.log'), 'scope': 'READ_ONLY_IDENTITY_NOT_MOVEMENT'}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "verify-start", "verify-acquisition", "probe-source", "stage-passive-start", "guard-passive-start", "passive-start-payload", "passive-stop-runner", "passive-stop-probe", "validate-stop-response"))
    parser.add_argument("--probe", choices=("check_passive_start", "verify_passive_stop"))
    parser.add_argument("--profile", default=os.environ.get("TFG_SIM_PROFILE", "two_drones"))
    parser.add_argument("--directory")
    parser.add_argument("--kind", choices=("probe", "launch", "verify"))
    args = parser.parse_args()
    if args.action in {"stage-passive-start", "guard-passive-start", "passive-start-payload", "passive-stop-runner", "passive-stop-probe", "validate-stop-response"}:
        if args.action == "stage-passive-start":stage_passive_start(args.directory)
        elif args.action == "guard-passive-start":guard_passive_start(args.directory)
        elif args.action == "passive-stop-probe":print(passive_stop_probe(args.directory))
        elif args.action == "passive-stop-runner":print(passive_stop_runner(args.directory))
        elif args.action == "validate-stop-response":
            value = json.load(sys.stdin, object_pairs_hook=_unique_json_object)
            print(validate_stop_probe_result(value, os.environ['TFG_PASSIVE_SESSION_ID']))
        else:print(passive_start_payload(args.directory, args.kind))
        return 0
    if args.action == 'probe-source':
        print(readonly_probe_source(args.probe))
        return 0
    try:
        selected = get_profile(args.profile)
        result = verify_acquisition() if args.action=="verify-acquisition" else verify_start_log() if args.action=="verify-start" else start(selected.name) if args.action == "start" else shutdown()
    except Exception as exc:
        result = {"success": False, "error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
