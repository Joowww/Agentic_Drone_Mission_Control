"""Candidate session ownership and real shell boundaries, with fake processes/Docker only."""
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from ros2_gazebo.sim.scripts import sim_processes as processes

OWNER = '72f72345-f60c-46c9-af70-9dfad66f51b0'
OTHER = 'c60c8074-e906-415b-9a87-29681a419ffc'
BOOT = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
EXECUTION = {'persistent_identity': {'container_id': 'a' * 64, 'engine_id': 'engine',
              'image_id': 'image', 'name': '/tfg-ardupilot-gazebo', 'created_at': 'created'},
             'container_started_at': '2026-11-19T00:00:00Z', 'container_boot_id': BOOT}
INIT_TICKS = int(Path('/proc/1/stat').read_text().rpartition(')')[2].split()[19])
CONTEXT = {'session_id': OWNER, 'boot_id': BOOT, 'profile': 'rover_only', 'environment_execution': EXECUTION, 'container_init_ticks': INIT_TICKS}


@dataclass(frozen=True)
class ScopedProcess(processes.Process):
    passive_session_id: str | None = None
    passive_boot_id: str | None = None
    profile_tag: str | None = None


def row(pid, parent=1, owner=OWNER):
    return ScopedProcess(pid, parent, pid * 10, ('relay',), True,
                         passive_session_id=owner, passive_boot_id=BOOT, profile_tag='rover_only')


@pytest.fixture
def world(tmp_path, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith(('TFG_PASSIVE_', 'TFG_DIAGNOSTIC_')):
            monkeypatch.delenv(key)
    monkeypatch.setenv('TFG_SIM_PROFILE', 'rover_only')
    monkeypatch.setenv('TFG_PASSIVE_SESSION_ID', OWNER)
    monkeypatch.setenv('TFG_PASSIVE_SESSION_BOOT_ID', BOOT)
    monkeypatch.setenv('TFG_PASSIVE_SESSION_EXECUTION', json.dumps(EXECUTION))
    monkeypatch.setenv('TFG_SIM_START_CONTEXT', json.dumps({'lifecycle_id': OWNER, 'profile': 'rover_only',
                                                        'environment': EXECUTION['persistent_identity']}))
    monkeypatch.setattr(processes, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(processes, 'PID_FILE', tmp_path / 'pid')
    monkeypatch.setattr(processes, 'DIAGNOSTIC_STATE', tmp_path / 'diagnostic.json')
    monkeypatch.setattr(processes, 'LOG_FILE', tmp_path / 'launch.log')
    processes.STATE.write_text(json.dumps({'project': processes.PROJECT, 'identities': [[10, 100]],
                                          'passive_session': CONTEXT}))
    table = {10: row(10), 11: row(11, 10)}
    sent = []
    clock = [0.0]
    def send(pid, sig):
        sent.append((pid, sig))
        if sig == signal.SIGINT:
            for target in (10, 11):
                table.pop(target, None)
    def stop(read=None, scan=None):
        return processes.shutdown(scan=scan or (lambda: dict(table)), send=send, read=read or table.get,
                                  monotonic=lambda: clock[0], sleep=lambda delay: clock.__setitem__(0, clock[0]+delay))
    return table, sent, stop


def test_passive_stop_only_signals_its_own_generation(world):
    table, sent, stop = world
    table[90] = processes.Process(90, 1, 900, ('unrelated',))
    result = stop()
    assert result['success'] and sent == [(10, signal.SIGINT)]
    assert set(table) == {90} and not processes.STATE.exists()


def test_other_session_blocks_before_any_signal_or_state_write(world):
    table, sent, stop = world
    table[20] = row(20, owner=OTHER)
    before = processes.STATE.read_bytes()
    try:
        stop()
    except ValueError:
        pass
    assert sent == [] and processes.STATE.read_bytes() == before


def test_unmarked_descendant_blocks_before_signals(world):
    table, sent, stop = world
    table[11] = replace(table[11], passive_session_id=None)
    with pytest.raises(ValueError):
        stop()
    assert not sent


def test_pid_recycled_between_inventory_and_signal_is_never_signalled(world):
    table, sent, stop = world
    result = stop(read=lambda pid: replace(table[pid], start_ticks=99999) if pid in table else None)
    assert not result['success'] and not sent and processes.STATE.exists()


def test_owner_replacement_between_inventory_and_signal_is_never_signalled(world):
    table, sent, stop = world
    result = stop(read=lambda pid: replace(table[pid], passive_session_id=OTHER) if pid in table else None)
    assert not result['success'] and not sent and processes.STATE.exists()


@pytest.mark.parametrize('field,value', [('TFG_PASSIVE_SESSION_BOOT_ID', 'other-boot'),
    ('TFG_PASSIVE_SESSION_ID', OTHER), ('TFG_PASSIVE_SESSION_EXECUTION', '{}'),
    ('TFG_SIM_PROFILE', 'two_drones'), ('TFG_DIAGNOSTIC_CLOSE_BOOT_ID', BOOT)])
def test_wrong_boot_owner_execution_profile_or_mixed_mode_is_refused(world, monkeypatch, field, value):
    _, sent, stop = world
    monkeypatch.setenv(field, value)
    with pytest.raises(ValueError):
        stop()
    assert not sent


def test_unknown_inventory_blocks_and_preserves_evidence(world):
    _, sent, stop = world
    before = processes.STATE.read_bytes()
    def unreadable():
        raise PermissionError('incomplete process inventory')
    with pytest.raises(PermissionError):
        stop(scan=unreadable)
    assert sent == [] and processes.STATE.read_bytes() == before


def test_scoped_state_cannot_fall_back_to_general_project_cleanup(world, monkeypatch):
    _, sent, stop = world
    monkeypatch.delenv('TFG_PASSIVE_SESSION_ID')
    monkeypatch.delenv('TFG_PASSIVE_SESSION_BOOT_ID')
    monkeypatch.delenv('TFG_PASSIVE_SESSION_EXECUTION')
    with pytest.raises(ValueError):
        stop()
    assert not sent


def test_diagnostic_descriptor_without_boot_does_not_use_general_selection(world, monkeypatch):
    _, sent, stop = world
    for key in ('TFG_PASSIVE_SESSION_ID', 'TFG_PASSIVE_SESSION_BOOT_ID', 'TFG_PASSIVE_SESSION_EXECUTION'):
        monkeypatch.delenv(key)
    monkeypatch.setenv('TFG_DIAGNOSTIC_CLOSE_TARGET', '{}')
    with pytest.raises(ValueError):
        stop()
    assert not sent


def test_uncertain_signal_followed_by_process_exit_keeps_state(world):
    table, sent, stop = world
    count = [0]
    def scan():
        count[0] += 1
        return dict(table) if count[0] <= 2 else {}
    result = stop(read=lambda pid: replace(table[pid], passive_session_id=OTHER), scan=scan)
    assert not result['success'] and result['errors'] and not sent
    assert processes.STATE.exists()


DOCKER = r'''#!PYTHON
import json,os,sys
from pathlib import Path
args=sys.argv[1:]
with open(os.environ['CALLS'],'a') as stream:stream.write(json.dumps(args)+'\n')
if args[0]=='info':
    print(json.dumps('engine'));sys.exit(0)
if args[0]=='inspect' and '--type' in args:
    print(json.dumps({'container_id':'a'*64,'engine_id':'engine','image_id':'image','name':'/tfg-ardupilot-gazebo','created_at':'created',
        'state':{'Status':'running','Running':True,'Pid':100,'Paused':False,'Restarting':False,'Dead':False,'StartedAt':os.environ['STARTED_AT']}}));sys.exit(0)
if args[0]=='inspect':
    print(os.environ.get('RUNNING','true') if 'Running' in ' '.join(args) else os.environ['STARTED_AT'] if 'StartedAt' in ' '.join(args) else '{}')
elif args[0]=='exec':
    if '-c' in args and 'tfg_readonly_processes' in args[-1]:
        print(json.dumps({'success':True,'container_init_ticks':123,'session_id':os.environ['TFG_PASSIVE_SESSION_ID'],'processes':[]}));sys.exit(int(os.environ.get('PROBE_RC','0')))
    if 'ros2 topic list' in args[-1]:print('/ap/v1/status\n/ap/v2/status\n/ap/v3/status')
sys.exit(0)
'''


@pytest.fixture
def shell(tmp_path):
    project = tmp_path/'project'
    source = Path(processes.__file__).resolve().parents[4]
    for relative in ['gazebo/ros2_gazebo/sim/scripts/start_sim_backend.sh',
                     'gazebo/ros2_gazebo/sim/scripts/stop_sim_backend.sh',
                     'gazebo/ros2_gazebo/sim/scripts/sim_processes.py', 'gazebo/ros2_gazebo/simulation_profiles.py', 'gazebo/ros2_gazebo/__init__.py']:
        target = project/relative; target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((source/relative).read_bytes())
        if target.suffix == '.sh':
            target.write_text(target.read_text().replace('/tmp/tfg_simulation_control.lock', str(tmp_path/'shell.lock')))
    for name in ('tfg_rover_only.launch.py','tfg_demo_2drones.launch.py'):
        target=project/'gazebo/ros2_gazebo/sim/launch'/name;target.parent.mkdir(parents=True,exist_ok=True);target.touch()
    python=project/'.venv/bin/python';python.parent.mkdir(parents=True)
    python.write_text('#!'+sys.executable+'\nimport os,sys\nif sys.argv[1:]==["-m","ros2_gazebo.simulation_lifecycle","verify"]:sys.exit(0)\nos.execv(sys.executable,[sys.executable,*sys.argv[1:]])\n')
    python.chmod(0o755)
    bindir=tmp_path/'bin';bindir.mkdir()
    docker=bindir/'docker';docker.write_text(DOCKER.replace('PYTHON',sys.executable,1));docker.chmod(0o755)
    calls=tmp_path/'calls'
    def invoke(action='start',profile='rover_only',probe=0,running='true',started=None,**extra):
        calls.write_text('')
        env={k:v for k,v in os.environ.items() if not k.startswith('TFG_')}
        env.update(PATH=str(bindir)+':/usr/bin:/bin',PYTHONPATH=str(project),CALLS=str(calls),
                   RUNNING=running,STARTED_AT=started or EXECUTION['container_started_at'],PROBE_RC=str(probe),
                   TFG_SIM_PROFILE=profile)
        if profile=='rover_only':
            env.update(TFG_PASSIVE_SESSION_ID=OWNER,TFG_PASSIVE_SESSION_BOOT_ID=BOOT,
                       TFG_PASSIVE_SESSION_EXECUTION=json.dumps(EXECUTION),
                       TFG_SIM_START_CONTEXT=json.dumps({'lifecycle_id':OWNER,'profile':profile,'environment':EXECUTION['persistent_identity']}))
        if profile=='rover_only':
            import hashlib
            from ros2_gazebo.sim.scripts.sim_processes import PASSIVE_START_SOURCES
            context=json.loads(env['TFG_SIM_START_CONTEXT'])
            context['passive_source_hashes']={name:hashlib.sha256((project/name).read_bytes()).hexdigest() for name in PASSIVE_START_SOURCES}
            env['TFG_SIM_START_CONTEXT']=json.dumps(context)
        env['TEST_PROJECT']=str(project)
        env.update(extra)
        result=subprocess.run(['bash',str(project/f'gazebo/ros2_gazebo/sim/scripts/{action}_sim_backend.sh')],
                               cwd=project,env=env,capture_output=True,text=True,timeout=15)
        return result,[json.loads(line) for line in calls.read_text().splitlines()]
    return invoke


def mutations(calls):
    return [c for c in calls if c[0] in ('cp','start') or c[-1]=='stop' or 'mkdir' in c]


def test_passive_start_never_cleans_existing_processes_and_does_not_start_container(shell):
    result,calls=shell()
    assert result.returncode==0, result.stderr
    assert not [c for c in calls if c[0]=='start' or c[-1]=='stop']
    launch=next(c for c in calls if c[0]=='exec' and 'Starting' not in c[-1] and c[-1].startswith('\nsource /opt/ros'))
    assert f'TFG_PASSIVE_SESSION_ID={OWNER}' in launch and f'TFG_PASSIVE_SESSION_BOOT_ID={BOOT}' in launch


@pytest.mark.parametrize('action',['start','stop'])
def test_unknown_inventory_blocks_before_copy_start_or_signal(shell,action):
    result,calls=shell(action=action,probe=1)
    assert result.returncode!=0 and not mutations(calls)


def test_other_profile_runs_exactly_one_cleanup_not_two(shell):
    result,calls=shell(profile='two_drones')
    assert result.returncode==0, result.stderr
    assert len([c for c in calls if c[-1]=='stop'])==1


def test_passive_stop_valid_scope_preflights_then_cleans_exact_session_once(shell):
    result,calls=shell(action='stop')
    assert result.returncode==0, result.stderr
    stop=[c for c in calls if c[-1]=='stop']
    assert len(stop)==1 and f'TFG_PASSIVE_SESSION_ID={OWNER}' in stop[0]
    assert 'a'*64 in stop[0]


@pytest.mark.parametrize('action',['start','stop'])
@pytest.mark.parametrize('change',['boot_container','unknown_state','stopped'])
def test_changed_or_unknown_container_blocks_before_effects(shell,action,change):
    kwargs={'started':'changed'} if change=='boot_container' else {'running':'unknown' if change=='unknown_state' else 'false'}
    result,calls=shell(action=action,**kwargs)
    assert result.returncode!=0 and not mutations(calls)


def test_container_init_generation_change_before_cleanup_blocks(world, monkeypatch):
    _, sent, stop = world
    reads = [0]
    def generation():
        reads[0] += 1
        return INIT_TICKS if reads[0] == 1 else INIT_TICKS + 1
    monkeypatch.setattr(processes, 'container_init_ticks', generation)
    before = processes.STATE.read_bytes()
    with pytest.raises(ValueError):
        stop()
    assert not sent and processes.STATE.read_bytes() == before


def test_passive_launch_inherits_and_persists_exact_scope(world, monkeypatch):
    from types import SimpleNamespace
    processes.STATE.unlink()
    monkeypatch.setenv('TFG_PASSIVE_SESSION_INIT_TICKS', str(INIT_TICKS))
    monkeypatch.setattr(processes, 'snapshot', lambda: {})
    monkeypatch.setattr(processes.signal, 'signal', lambda *args: None)
    # This attribution test doubles deployment just as it doubles Popen; the
    # private-deployment tests exercise real creation, verification and argv.
    private=processes.LOG_FILE.parent/'private-launch';private.mkdir()
    (private/'deployment.json').write_text('{}')
    monkeypatch.setattr(processes,'verify_private_deployment',lambda context:private)
    root = replace(row(10), argv=('python3', '/opt/ros/humble/bin/ros2', 'launch',
                                  'ardupilot_gz_bringup', 'tfg_rover_only.launch.py'))
    monkeypatch.setattr(processes, 'read_process', lambda pid: root)
    calls = []
    def spawn(args, **kwargs):
        calls.append(kwargs['env'])
        return SimpleNamespace(pid=10)
    monkeypatch.setattr(processes.subprocess, 'Popen', spawn)
    result = processes.start('rover_only')
    assert result['success'] and len(calls) == 1
    assert calls[0]['TFG_PASSIVE_SESSION_ID'] == OWNER and calls[0]['TFG_PASSIVE_SESSION_BOOT_ID'] == BOOT
    saved = json.loads(processes.STATE.read_text())
    assert saved['passive_session'] == CONTEXT and saved['identities'] == [[10, 100]]


def test_compiled_readonly_probe_uses_the_same_validation_without_writing(world, tmp_path, capsys):
    payload = processes.readonly_probe_source('check_passive_start')
    prefix, call = payload.rsplit('print(json.dumps(', 1)
    code = prefix + f"m.STATE=m.Path({str(tmp_path/'absent-state')!r});m.PID_FILE=m.Path({str(tmp_path/'absent-pid')!r});m.snapshot=lambda:{{}}\nprint(json.dumps(" + call
    previous = {k: sys.modules.get(k) for k in ('tfg_simulation_profiles', 'tfg_readonly_processes')}
    try:
        exec(compile(code, '<readonly-probe>', 'exec'), {})
    finally:
        for k, value in previous.items():
            if value is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = value
    result = json.loads(capsys.readouterr().out)
    assert result['success'] and result['container_init_ticks'] == INIT_TICKS
    assert not (tmp_path/'absent-state').exists() and not (tmp_path/'absent-pid').exists()
