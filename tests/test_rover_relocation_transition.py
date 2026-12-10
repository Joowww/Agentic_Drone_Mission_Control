"""The package move is one reviewed transition: archived pre-move bytes -> current bytes."""
import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from ros2_gazebo.pin_names import pin_path
from ros2_gazebo.rover_xrce_trace import historical_disposition as d
from tests.test_rover_consumer_successor import setup  # noqa: F401  (fixture)

ROOT = Path(d.__file__).resolve().parents[3]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_pin_keys_keep_historical_names_and_resolve_to_the_package():
    assert pin_path('tools/simulation_profiles.py') == 'gazebo/ros2_gazebo/simulation_profiles.py'
    assert pin_path('simulation/ros2_gazebo/scripts/sim_processes.py') == 'gazebo/ros2_gazebo/sim/scripts/sim_processes.py'
    assert pin_path('gazebo/ros2_gazebo/rover_control.py') == 'gazebo/ros2_gazebo/rover_control.py'


def test_relocation_table_binds_archived_and_current_bytes():
    table = d._verified_relocation_transition()
    assert table['protocol'] == 'PACKAGE_RELOCATION_2026_12_10'
    assert table['readers']
    for key, row in table['readers'].items():
        assert row['path'] == pin_path(key)
        assert sha(ROOT/row['archive']) == row['from_sha256'] != row['to_sha256'] == sha(ROOT/row['path'])
    # The successor pin is revisable on its own and is never part of the move table.
    assert d.SUCCESSOR_PIN not in table['readers']


@pytest.mark.parametrize('side', ['archive', 'current'])
def test_relocation_refuses_bytes_that_are_not_the_reviewed_pair(side, tmp_path, monkeypatch):
    table = json.loads((ROOT/d.RELOCATION_TABLE).read_bytes())
    fake = tmp_path/'repo'
    for row in table['readers'].values():
        for rel in (row['archive'], row['path']):
            (fake/rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT/rel, fake/rel)
    (fake/d.RELOCATION_TABLE).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT/d.RELOCATION_TABLE, fake/d.RELOCATION_TABLE)
    row = next(iter(table['readers'].values()))
    changed = fake/(row['archive'] if side == 'archive' else row['path'])
    changed.write_bytes(changed.read_bytes() + b'\n')
    fake_module = fake/'gazebo/ros2_gazebo/rover_xrce_trace/historical_disposition.py'
    monkeypatch.setattr(d, '__file__', str(fake_module))
    with pytest.raises(ValueError, match='not the reviewed pair'):
        d._verified_relocation_transition()


@pytest.mark.parametrize('key', ['tools/rover_xrce_trace/session_precheck.py', 'tools/reconciliation_environment.py'])
def test_relocated_reader_with_other_bytes_is_still_refused(setup, key):
    engine, records, current, now = setup
    parent = engine.predecessor_binding()
    scope = copy.deepcopy(d.dry_run(records, current, now=now)['scope'])
    scope['reader_hashes'][key] = 'f'*64
    with pytest.raises(ValueError):
        d._successor_link(parent, scope)


def test_relocation_is_recorded_in_the_successor_link(setup):
    engine, records, current, now = setup
    v = d.dry_run(records, {**current, 'consumer_predecessor': engine.predecessor_binding()}, now=now)
    assert v['status'] == 'DRY_RUN_ELIGIBLE', v
    link = v['scope']['consumer_revision']
    assert link['relocation_transition']['protocol'] == 'PACKAGE_RELOCATION_2026_12_10'
    assert set(link['relocation_transition']['reader_revisions']) >= {
        'tools/rover_xrce_trace/session_precheck.py', 'tools/reconciliation_environment.py'}
