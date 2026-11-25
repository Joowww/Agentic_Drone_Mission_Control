"""Read-only inventory of rover SITL blockers. Never starts containers or grants authority."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

from tools import rover_ground_executor, rover_sitl_trial_policy, simulation_lifecycle
from tools.active_simulation import resolve_active_simulation

ROOT = Path(__file__).resolve().parents[1]
CONTAINER = 'tfg-ardupilot-gazebo'
SCHEMA = 'tfg.rover.sitl-readiness/1'


def assess(*, container, binding, policies):
    blockers = []
    if container.get('state', {}).get('Running') is not True:
        blockers.append('SIMULATION_CONTAINER_NOT_RUNNING_OR_UNKNOWN')
    if binding.get('bound') is not True or binding.get('status') != 'BOUND':
        blockers.append('NO_CURRENT_SIMULATION_BINDING')
    if policies.get('passive_start') is not True:
        blockers.append('ROVER_ONLY_START_PROMOTION_DISABLED')
    if policies.get('operational_execution') is not True and policies.get('sitl_trial') is not True:
        blockers.append('ALL_ROVER_MOVEMENT_POLICIES_DISABLED')
    # This inventory cannot establish a scope, localize a vehicle or approve a trial.
    blockers += ['CURRENT_ROVER_IDENTITY_LOCALIZATION_AND_STOP_NOT_VERIFIED',
                 'EXACT_TRIAL_SCOPE_AND_OPERATOR_DECLARATIONS_REQUIRED']
    return {'schema': SCHEMA, 'vehicle_id': 'rover_01', 'status': 'BLOCKED',
            'source': 'ENVIRONMENT_INSPECTION_NOT_VEHICLE_TELEMETRY', 'blockers': blockers,
            'policies': policies, 'container': container, 'binding': binding,
            'movement_authorized': False, 'commands_sent': 0,
            'measured_displacement_m': None, 'stop_verified': False}


def _command(argv):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=15)
        return {'argv': argv, 'exit': p.returncode, 'stdout': p.stdout, 'stderr': p.stderr}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'argv': argv, 'exit': None, 'stdout': '', 'stderr': type(exc).__name__}


def installed_container_packages():
    """Read dpkg metadata from the stopped container via tar; no docker exec or start."""
    try:
        p = subprocess.run(['docker', 'cp', f'{CONTAINER}:/var/lib/dpkg/status', '-'],
                           capture_output=True, timeout=15)
        if p.returncode:
            return {'status': 'UNKNOWN', 'packages': {}}
        with tarfile.open(fileobj=io.BytesIO(p.stdout)) as archive:
            member = next(m for m in archive.getmembers() if m.isfile())
            data = archive.extractfile(member).read().decode()
        packages = {}
        for entry in data.split('\n\n'):
            fields = dict(line.split(': ', 1) for line in entry.splitlines() if ': ' in line and not line.startswith(' '))
            name = fields.get('Package', '')
            if name in {'ros-humble-ros-environment', 'ros-humble-rclpy', 'libgz-sim8', 'gz-harmonic', 'gz-tools2'}:
                packages[name] = {k: fields.get(k) for k in ('Version', 'Status')}
        return {'status': 'READ_INSTALLED_METADATA_ONLY', 'packages': packages}
    except (OSError, subprocess.TimeoutExpired, tarfile.TarError, StopIteration, UnicodeError):
        return {'status': 'UNKNOWN', 'packages': {}}


def collect():
    inspection = _command(['docker', 'inspect', '--format', '{"id":"{{.Id}}","state":{{json .State}}}', CONTAINER])
    try:
        container = json.loads(inspection['stdout']) if inspection['exit'] == 0 else {}
    except ValueError:
        container = {}
    report = assess(container=container, binding=resolve_active_simulation(), policies={
        'passive_start': simulation_lifecycle.PASSIVE_SCOPE_POLICY_ENABLED,
        'operational_execution': rover_ground_executor.OPERATIONAL_ROVER_ENABLED,
        'sitl_trial': rover_sitl_trial_policy.SITL_TRIAL_POLICY_ENABLED})
    report['observed_at_utc'] = datetime.now(timezone.utc).isoformat()
    report['inventory'] = {'container_inspect': inspection,
        'containers': _command(['docker', 'ps', '-a', '--format', '{{.Names}}\t{{.Status}}\t{{.Image}}']),
        'volumes': _command(['docker', 'volume', 'ls', '--format', '{{.Name}}']),
        'host_ros2_in_path': shutil.which('ros2'), 'host_gazebo_version': _command(['gz', 'sim', '--versions']),
        'container_packages': installed_container_packages()}
    binary = ROOT.parent / 'ardupilot_ros2_ws/install/ardupilot_sitl/bin/ardurover'
    report['ardurover_binary'] = {'path': str(binary), 'exists': binary.is_file(),
        'sha256': hashlib.sha256(binary.read_bytes()).hexdigest() if binary.is_file() else None,
        'executed': False}
    report['policy_source_sha256'] = {str(Path(m.__file__).relative_to(ROOT)):
        hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
        for m in (simulation_lifecycle, rover_ground_executor, rover_sitl_trial_policy)}
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error('--out must be a new file')
    report = collect()
    with args.out.open('x') as output:
        json.dump(report, output, indent=2)
        output.write('\n')
    print(json.dumps({'status': report['status'], 'blockers': report['blockers'], 'movement_authorized': False}))
    return 1 if report['status'] == 'BLOCKED' else 0


if __name__ == '__main__':
    raise SystemExit(main())
