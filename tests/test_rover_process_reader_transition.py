"""Exact archived reader pairs; synthetic audit stores, no production application."""
import copy
from pathlib import Path
import shutil

import pytest

from ros2_gazebo.rover_xrce_trace import historical_disposition as d
from tests.test_rover_consumer_successor import setup, report, apply, snapshot


def test_process_readers_are_not_generically_revisable():
    assert set(d.REVISABLE_PINS) == {'tools/rover_xrce_trace/historical_disposition.py', 'tools/simulation_profiles.py'}
    assert not set(d.PROCESS_READER_REVISIONS) & set(d.REVISABLE_PINS)
    proof = d._verified_process_reader_transition()
    assert proof['protocol'] == 'ROVER_PROCESS_READERS_SUCCESSOR_V2'
    assert proof['opening_authorized'] is proof['movement_authorized'] is False


def test_exact_pair_successor_keeps_originals_and_requires_its_own_scope(setup):
    engine, records, current, now = setup
    before = snapshot(engine)
    reviewed = report(setup)
    assert reviewed['status'] == 'DRY_RUN_ELIGIBLE', reviewed
    link = reviewed['scope']['consumer_revision']
    assert link['process_reader_transition'] == d._verified_process_reader_transition()
    assert set(link['process_reader_transition']['reader_revisions']) == set(d.PROCESS_READER_REVISIONS)
    with pytest.raises(ValueError, match='Exact new successor scope authorization required'):
        engine.apply_successor(records, lambda: pytest.fail('old authorization must not read current state'),
                               scope_sha256=reviewed['scope_sha256'], authorization=engine.query()['authorization'])
    assert snapshot(engine) == before
    successor = apply(setup)
    assert successor['scope']['consumer_revision']['process_reader_transition'] == link['process_reader_transition']
    assert snapshot(engine) == before
    assert not successor['opening_authorized'] and not successor['movement_authorized']


@pytest.mark.parametrize('mutation', ['one_reader_only', 'wrong_before', 'wrong_after', 'other_reader', 'added_reader'])
def test_pair_is_atomic_and_does_not_permit_any_other_reader_revision(setup, mutation):
    engine, records, current, now = setup
    parent = copy.deepcopy(engine.predecessor_binding())
    scope = copy.deepcopy(d.dry_run(records, current, now=now)['scope'])
    pin = next(iter(d.PROCESS_READER_REVISIONS))
    if mutation == 'one_reader_only':
        scope['reader_hashes'][pin] = parent['audit']['scope']['reader_hashes'][pin]
    elif mutation == 'wrong_before':
        parent['audit']['scope']['reader_hashes'][pin] = 'a'*64
        parent['audit']['scope_sha256'] = d.digest(parent['audit']['scope'])
        parent['audit']['authorization'] = f"AUTHORIZE_DIAGNOSTIC_DISPOSITION {parent['audit']['owner_id']} {parent['audit']['scope_sha256']}"
    elif mutation == 'wrong_after':
        scope['reader_hashes'][pin] = 'b'*64
    elif mutation == 'other_reader':
        scope['reader_hashes']['gazebo/ros2_gazebo/rover_xrce_trace/budget.py'] = 'c'*64
    else:
        scope['reader_hashes']['unknown-reader.py'] = 'd'*64
    with pytest.raises(ValueError):
        d._successor_link(parent, scope)


@pytest.mark.parametrize('side', ['archive', 'current'])
def test_reviewed_source_bytes_are_verified_not_only_declared(side, tmp_path):
    root = Path(d.__file__).resolve().parents[3]
    for name, revision in d.PROCESS_READER_REVISIONS.items():
        for path in (d.pin_path(name), d.pin_path(revision['archive'])):
            destination = tmp_path/path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root/path, destination)
    for name in d.PROCESS_READER_V1_REVISIONS:
        archive = d.pin_path('tools/rover_xrce_trace/reader_compat/process_readers_r1/' + Path(name).name)
        destination = tmp_path/archive; destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root/archive, destination)
    name, revision = next(iter(d.PROCESS_READER_REVISIONS.items()))
    changed = tmp_path/d.pin_path(revision['archive'] if side == 'archive' else name)
    changed.write_bytes(changed.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='not the reviewed pair'):
        d._verified_process_reader_transition(tmp_path)


@pytest.mark.parametrize('mutation', ['missing', 'altered', 'unknown_field'])
def test_process_transition_proof_must_be_exact(setup, mutation):
    engine, records, current, now = setup
    reviewed = report(setup)
    scope = copy.deepcopy(reviewed['scope'])
    proof = scope['consumer_revision']['process_reader_transition']
    if mutation == 'missing':
        del scope['consumer_revision']['process_reader_transition']
    elif mutation == 'altered':
        proof['movement_authorized'] = True
    else:
        proof['extra_permission'] = True
    with pytest.raises(ValueError):
        d._successor_link(engine.predecessor_binding(), scope)
