"""Real planning graph and frozen candidate interfaces, with no connected executor or fabricated flight."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import shutil
import socket
import sys

import pytest

from mission_control.authorization import approval
from mission_control.domain import plans
from mission_control.supervisor.agent_exchange import digest, verify_messages
from mission_control.observation.evidence_bundle import VerifiedBundle
from mission_control.supervisor import executor_preparation as ep
from mission_control.interfaces.cli.preparation_demo import fixture_records, planning_bundle, run
from mission_control.execution import dispatch
from mission_control.tracing import events

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(Path(path).read_bytes())


@pytest.fixture(scope='module')
def demonstration(tmp_path_factory):
    root = tmp_path_factory.mktemp('preparation-demo') / 'demo'
    result = run(root)
    assert result['status'] == 'EXPECTED_RESULTS_OBSERVED', result
    return root


@pytest.fixture(scope='module')
def candidate():
    from mission_control.execution import coordinator as multi_vehicle
    return multi_vehicle  # the integrated executor itself, verified by the pin


def test_candidate_pin_and_shared_authority_contract_are_exact(candidate):
    assert ep.FLEET == candidate.BASELINE_FLEET
    assert ep._pin()['commit'] == ep.EXECUTOR_CONTRACT_COMMIT == '3064b66bbb5f10683852cca74b756a9c71820bc3'


def test_real_delegation_revalidation_and_preparation_preserve_both_task_ids(demonstration):
    source = load(demonstration / 'success-source/mission/manifest.json')
    output = load(demonstration / 'success/preparation.json')
    assert output['status'] == 'PREPARED_OFFLINE_ONLY'
    assert output['manifest_sha256'] == source['manifest_sha256']
    assert output['mission_id'] == source['mission_id']
    assert output['dependencies'] == source['dependencies']
    assert output['execution_order'] == source['execution_order']
    for item in output['vehicles']:
        entry = approval.entry(source, item['vehicle_id'])
        assert item['executor_task_id'] == entry['task_id']
        assert item['plan_sha256'] == entry['plan']['sha256']
        assert item['binding']['sysid'] == ep.FLEET[item['vehicle_id']]['sysid']
        assert (demonstration / 'success/mission' / entry['plan']['path']).read_bytes() == (demonstration / 'success-source/mission' / entry['plan']['path']).read_bytes()
    assert {v['agent_task_id'] for v in output['vehicles']} == {'AIR_SECTOR_A', 'AIR_SECTOR_B', 'GROUND_rover_01'}
    assert not output['execution_authorized'] and not output['executable_now'] and output['commands_sent'] == 0
    assert output['runtime_gate']['dependencies_observed'] is False
    assert not (demonstration / 'success/mission/approvals').exists()
    assert all(v['stages']['EXECUTED'] == 'NOT_EXECUTED' and v['stages']['CONFIRMED'] == 'NOT_CONFIRMED' for v in output['validation']['dispatch']['vehicles'])


def test_independent_fixture_gate_and_real_candidate_checks_agree(demonstration, candidate):
    man = load(demonstration / 'success/mission/manifest.json')
    records = load(demonstration / 'test-fixtures/success-approvals.json')
    now = datetime.fromisoformat(next(iter(records.values()))['approved_at_utc'])
    execution_id = load(demonstration / 'demo-result.json')['execution_id']
    actual = candidate.pd.dispatch_mission(demonstration / 'success/mission', rover_profile='SITL_NATIVE')
    assert actual['global'] == 'ALL_VALIDATED_NOT_EXECUTED'
    for v in man['vehicles']:
        assert candidate.check_approval(records[v['vehicle_id']], manifest=man, mission_id=man['mission_id'],
            vehicle_id=v['vehicle_id'], plan_sha256=v['plan']['sha256'], execution_id=execution_id, now=now) == []
        assert 'FIXTURE_APPROVAL_NOT_ACCEPTED_IN_OPERATIONAL_MODE' in approval.check(records[v['vehicle_id']], man,
            v['vehicle_id'], now=now, mode='OPERATIONAL', session_id=execution_id,
            plan_sha256_on_disk=v['plan']['sha256'], mission_json_sha256_on_disk=(v.get('mission_json') or {}).get('sha256'))


def test_actual_candidate_rejects_unapproved_preparation_before_open(demonstration, candidate):
    class NeverOpened:
        data_kind = 'SIMULATED_ADAPTER'
        def open(self, *a, **kw):
            pytest.fail('an unapproved plan reached executor.open')
        def execute(self, *a, **kw):
            pytest.fail('an unapproved plan reached executor.execute')
    result = candidate.run_mission(demonstration / 'success/mission', NeverOpened(), {},
        execution_id=candidate.new_execution_id(), rover_profile='SITL_NATIVE')
    assert result['vehicles']['rover_01']['status'] == 'BLOCKED_DEPENDENCY'
    assert result['vehicles']['drone_01']['status'] == result['vehicles']['drone_02']['status'] == 'REFUSED'
    assert result['commands_delivered'] == 0 and result['commands_refused'] == []
    assert result['global'] != 'COMPLETED'


def test_missing_approval_is_not_inferred_from_plan_validation(demonstration):
    p = load(demonstration / 'without-approval/preparation.json')
    assert p['validation']['dispatch']['global'] == 'ALL_VALIDATED_NOT_EXECUTED'
    assert p['status'] == 'REVALIDATED_PENDING_TEST_APPROVAL'
    assert all(v['status'] == 'REJECTED_TEST_APPROVAL' for v in p['test_approval_checks'].values())


def test_failure_and_actual_specialist_revision_keep_same_limits(demonstration):
    failed = load(demonstration / 'failure/preparation.json')
    assert failed['status'] == 'REJECTED_OFFLINE_PREPARATION' and not failed['ready_for_offline_contract']
    old = load(demonstration / 'failure-source/mission/proposal.json')
    new = load(demonstration / 'replanned-source/mission/proposal.json')
    assert old['status'] == 'INFEASIBLE' and new['status'] == 'PLANNED'
    before = [json.loads(l) for l in (demonstration / 'failure-source/mission/agents/messages.jsonl').read_text().splitlines()]
    after = [json.loads(l) for l in (demonstration / 'replanned-source/mission/agents/messages.jsonl').read_text().splitlines()]
    assert any(m['type'] == 'REPLAN_PROPOSAL' for m in before)
    assert not any(m['type'] == 'REVISION_REQUEST' for m in before)
    revision = next(m for m in after if m['type'] == 'REVISION_REQUEST')
    original = next(m for m in after if m['type'] == 'TASK_DELEGATED' and m['vehicle_id'] == 'rover_01')
    assert revision['sender'] == 'SupervisorAgent' and revision['revision'] == 1
    assert revision['payload']['limits'] == original['payload']['limits']
    assert revision['payload']['ordering'] == 'MIN_MAX_LEG'
    assert original['payload']['ordering'] == 'AS_GIVEN'
    assert any('LEG_TOO_LONG' in r for r in old['reasons'])
    assert load(demonstration / 'replanned/preparation.json')['status'] == 'PREPARED_OFFLINE_ONLY'


def test_old_approvals_are_invalid_for_replanned_and_unchanged_vehicles(demonstration):
    p = load(demonstration / 'stale-approval/preparation.json')
    assert p['status'] == 'REVALIDATED_PENDING_TEST_APPROVAL'
    assert all('MANIFEST_SHA256_MISMATCH' in r['errors'] for r in p['test_approval_checks'].values())
    assert 'PLAN_SHA256_MISMATCH' in p['test_approval_checks']['rover_01']['errors']
    assert 'PLAN_SHA256_MISMATCH' not in p['test_approval_checks']['drone_01']['errors']


def test_same_mission_changed_dependency_alone_invalidates_all_grants(demonstration):
    man = load(demonstration / 'success-source/mission/manifest.json')
    records = load(demonstration / 'test-fixtures/success-approvals.json')
    changed = copy.deepcopy(man)
    changed['dependencies'].append(dict(task_id='GROUND_rover_01', after='AIR_drone_01', condition='COMPLETED', reason='explicit offline dependency negative control'))
    changed['manifest_sha256'] = plans.digest({k: v for k, v in changed.items() if k != 'manifest_sha256'})
    for vid, record in records.items():
        v = approval.entry(changed, vid)
        reasons = approval.check(record, changed, vid, now=datetime.fromisoformat(record['approved_at_utc']),
            mode='OFFLINE_TEST', session_id=record['session']['session_id'], plan_sha256_on_disk=v['plan']['sha256'],
            mission_json_sha256_on_disk=(v.get('mission_json') or {}).get('sha256'))
        assert reasons == ['MANIFEST_SHA256_MISMATCH']
    assert man['mission_id'] == changed['mission_id']


def test_same_mission_plan_revision_invalidates_bound_record(demonstration):
    man = load(demonstration / 'success-source/mission/manifest.json')
    records = load(demonstration / 'test-fixtures/success-approvals.json')
    revised = copy.deepcopy(man)
    target = approval.entry(revised, 'rover_01')
    # Use the actual other valid rover plan hash, not a random value presented as a flight.
    other = load(demonstration / 'replanned-source/mission/manifest.json')
    target['plan']['sha256'] = approval.entry(other, 'rover_01')['plan']['sha256']
    revised['manifest_sha256'] = plans.digest({k: v for k, v in revised.items() if k != 'manifest_sha256'})
    record = records['rover_01']
    errors = approval.check(record, revised, 'rover_01', mode='OFFLINE_TEST', now=datetime.fromisoformat(record['approved_at_utc']),
        session_id=record['session']['session_id'], plan_sha256_on_disk=target['plan']['sha256'])
    assert 'PLAN_SHA256_MISMATCH' in errors and 'MANIFEST_SHA256_MISMATCH' in errors


@pytest.mark.parametrize('fault', ['vehicle', 'mission', 'task', 'plan', 'session', 'expired', 'tampered', 'wrong-source', 'boolean'])
def test_approval_negative_controls(demonstration, tmp_path, fault):
    man = load(demonstration / 'success-source/mission/manifest.json')
    now = datetime.now(timezone.utc); ex = 'EXE-negative-approval'
    records = fixture_records(man, ex, now)
    record = records['drone_01']
    changes = {'vehicle': ('vehicle_id', 'drone_02'), 'mission': ('mission_id', 'SUP-other'), 'task': ('task_id', 'AIR_drone_02'),
        'plan': ('plan_sha256', '0' * 64), 'wrong-source': ('source', 'OPERATOR_CLI')}
    if fault in changes:
        key, value = changes[fault]; record[key] = value
    elif fault == 'session': record['session']['session_id'] = 'EXE-other'
    elif fault == 'expired': record['expires_at_utc'] = (now - timedelta(seconds=1)).isoformat()
    elif fault == 'tampered': record['statement'] += ' changed without resealing'
    elif fault == 'boolean': records['drone_01'] = True
    if fault not in {'tampered', 'boolean'}:
        record['approval_id'] = plans.digest({k: v for k, v in record.items() if k != 'approval_id'})
    output = ep.prepare(demonstration / 'success-source', tmp_path / 'out', execution_id=ex, fixture_approvals=records, now=now)
    assert output['status'] == 'REVALIDATED_PENDING_TEST_APPROVAL'
    assert output['test_approval_checks']['drone_01']['errors']
    assert not output['execution_authorized']


def changed_source(demonstration, tmp_path):
    source = tmp_path / 'changed'
    shutil.copytree(demonstration / 'success-source', source)
    for f in source.rglob('*'):
        if f.is_file(): f.chmod(0o644)
    return source


def reseal_manifest(source, manifest):
    manifest['manifest_sha256'] = plans.digest({k: v for k, v in manifest.items() if k != 'manifest_sha256'})
    ep.save(source / 'mission/manifest.json', manifest)


@pytest.mark.parametrize('fault,expected', [
    ('plan-bytes', 'PLAN_OR_MISSION_HASH'), ('mission-bytes', 'PLAN_OR_MISSION_HASH'),
    ('vehicle-class', 'VEHICLE_CLASS_BINDING'), ('duplicate-vehicle', 'FLEET_2_PLUS_1_REQUIRED'),
    ('task', 'EXECUTOR_TASK_BINDING'), ('dependencies', 'DEPENDENCY_BINDING'),
    ('manifest-digest', 'MANIFEST_INTEGRITY'), ('traversal', 'MANIFEST_FILE_BINDING'),
    ('agent-digest', 'AGENT_JOURNAL_INTEGRITY'), ('agent-run', 'AGENT_JOURNAL_INTEGRITY'),
    ('site', 'DELEGATION_INPUT_BINDING'), ('intent', 'INTENT_BINDING'),
    ('forged-plan', 'PLAN_REBUILD_DIFFERS'), ('delay', 'START_DELAY_UNSUPPORTED_BY_EXECUTOR'),
    ('unsupported-dag', 'DEPENDENCY_UNSUPPORTED_BY_EXECUTOR'),
    ('source-status', 'SOURCE_PLANNING_NOT_ACCEPTED'), ('source-authority', 'SOURCE_AUTHORITY'),
    ('sitl-binding', 'MANIFEST_SITL_BINDING'),
    ('land-removed', 'PLAN_REBUILD_DIFFERS'), ('out-of-bounds', 'PLAN_REBUILD_DIFFERS'),
])
def test_resealed_bad_inputs_do_not_pass_revalidation(demonstration, tmp_path, fault, expected):
    source = changed_source(demonstration, tmp_path)
    man = load(source / 'mission/manifest.json'); proposal = load(source / 'mission/proposal.json')
    if fault in {'plan-bytes', 'mission-bytes'}:
        key = 'plan' if fault == 'plan-bytes' else 'mission_json'
        path = source / 'mission' / man['vehicles'][0][key]['path']; path.write_bytes(path.read_bytes() + b' ')
    elif fault == 'vehicle-class': man['vehicles'][0]['vehicle_class'] = 'ArduRover'
    elif fault == 'sitl-binding': man['vehicles'][0]['sitl_binding']['simulated_vehicle'] = 'v2'
    elif fault == 'duplicate-vehicle': man['vehicles'][1]['vehicle_id'] = man['vehicles'][0]['vehicle_id']
    elif fault == 'task': man['vehicles'][0]['task_id'] = 'WRONG_TASK'; man['execution_order'][0] = 'WRONG_TASK'; proposal['plan']['execution_order'][0] = 'WRONG_TASK'
    elif fault == 'dependencies': man['dependencies'] = []
    elif fault == 'manifest-digest': man['manifest_sha256'] = '0' * 64
    elif fault == 'traversal': man['vehicles'][0]['plan']['path'] = '../manifest.json'
    elif fault in {'agent-digest', 'agent-run'}:
        path = source / 'mission/agents/messages.jsonl'; messages = [json.loads(l) for l in path.read_text().splitlines()]
        messages[-1]['planning_run_id'] = 'other-run'
        if fault == 'agent-run': messages[-1]['message_sha256'] = digest({k: v for k, v in messages[-1].items() if k != 'message_sha256'})
        path.write_text(''.join(json.dumps(m) + '\n' for m in messages))
        summary = load(source / 'mission/agents/summary.json'); summary['message_log_sha256'] = plans.sha256_file(path)
        ep.save(source / 'mission/agents/summary.json', summary)
    elif fault == 'site':
        site = load(source / 'inputs/site.json'); site['points'][0]['x_m'] += .001; ep.save(source / 'inputs/site.json', site)
    elif fault == 'intent': proposal['intent']['altitude_m'] = 4
    elif fault == 'forged-plan':
        v = man['vehicles'][0]; path = source / 'mission' / v['plan']['path']; path.write_bytes(path.read_bytes() + b' '); v['plan']['sha256'] = plans.sha256_file(path)
    elif fault in {'land-removed', 'out-of-bounds'}:
        v = man['vehicles'][0]; path = source / 'mission' / v['plan']['path']; doc = load(path)
        if fault == 'land-removed': doc['mission']['items'].pop()
        else: doc['mission']['items'][1]['params'][4] = 95
        ep.save(path, doc); v['plan']['sha256'] = plans.sha256_file(path)
    elif fault == 'delay': proposal['plan']['aerial_tasks'][0]['start_delay_s'] = 10
    elif fault == 'unsupported-dag':
        proposal['plan']['dependencies'].append(dict(task_id='AIR_drone_02', after='AIR_drone_01', condition='COMPLETED'))
        man['dependencies'] = proposal['plan']['dependencies']
    elif fault in {'source-status', 'source-authority'}:
        report = load(source / 'pipeline.json')
        report['status' if fault == 'source-status' else 'execution_authorized'] = 'BLOCKED_TOOL_ANALYSIS' if fault == 'source-status' else True
        ep.save(source / 'pipeline.json', report)
    man['proposal_sha256'] = plans.digest(proposal['plan'])
    ep.save(source / 'mission/proposal.json', proposal)
    if fault == 'manifest-digest': ep.save(source / 'mission/manifest.json', man)
    else: reseal_manifest(source, man)
    ep.refresh_artifacts(source)  # Deliberately valid outer checksums; semantics must still reject.
    result = ep.prepare(source, tmp_path / 'result', execution_id='EXE-negative')
    assert result['status'] == 'REJECTED_OFFLINE_PREPARATION', result
    assert expected in result['reasons'][0], result['reasons']


def test_unsealed_corruption_and_symlink_are_rejected_before_output(demonstration, tmp_path):
    source = changed_source(demonstration, tmp_path)
    path = source / 'mission/request.json'; original = path.read_bytes(); path.write_bytes(original + b' ')
    with pytest.raises(KeyError, match='checksum'):
        ep.prepare(source, tmp_path / 'bad', execution_id='EXE-bad')
    assert not (tmp_path / 'bad').exists()
    path.write_bytes(original); other = tmp_path / 'other.json'; other.write_bytes(original); path.unlink(); path.symlink_to(other)
    with pytest.raises(ep.PreparationRefused, match='SOURCE_SYMLINK'):
        ep.prepare(source, tmp_path / 'link', execution_id='EXE-bad')


def test_adapter_has_no_effectful_calls_or_hidden_network(demonstration, tmp_path, monkeypatch):
    import mission_control.execution.coordinator as old_runtime
    def forbidden(*a, **kw): pytest.fail('effectful entry was called')
    monkeypatch.setattr(old_runtime, 'run_mission', forbidden)
    monkeypatch.setattr(socket.socket, 'connect', forbidden)
    monkeypatch.setattr(socket.socket, 'connect_ex', forbidden)
    monkeypatch.setattr(socket.socket, 'bind', forbidden)
    source = demonstration / 'success-source'
    before = {str(p.relative_to(source)): plans.sha256_file(p) for p in source.rglob('*') if p.is_file()}
    output = ep.prepare(source, tmp_path / 'read-only', execution_id='EXE-offline')
    assert output['status'] == 'REVALIDATED_PENDING_TEST_APPROVAL'
    assert before == {str(p.relative_to(source)): plans.sha256_file(p) for p in source.rglob('*') if p.is_file()}
    with pytest.raises(FileExistsError): ep.prepare(source, tmp_path / 'read-only', execution_id='EXE-offline')


def test_conversation_and_trace_integrity_and_viewer_keep_stages_separate(demonstration, monkeypatch):
    from mission_control.interfaces.web import data
    monkeypatch.setattr(data, 'PIPELINES', demonstration)
    for case in ('success', 'failure', 'replanned', 'stale-approval'):
        view = data.pipeline_view(case)
        p = view['preparation']
        assert p['execution_authorized'] is False
        assert verify_messages(view['preparation_messages'], mission_id=p['mission_id'], planning_run_id=p['preparation_id'])
        assert not any(v['executed'] for v in view['vehicles'])
        assert all(v['state'] == 'NOT_EXECUTED' for v in view['vehicles'])
        anchor = load(demonstration / case / 'preparation/events-integrity.json')
        chain = [json.loads(l) for l in (demonstration / case / 'preparation/events.jsonl').read_text().splitlines()]
        assert events.verify(chain, expected_head=anchor['head'], expected_count=anchor['events'])
        assert VerifiedBundle(demonstration / case).verify() > 0
        assert (demonstration / case / 'preparation/opik_dry_run.json').exists()
    assert any(m['type'] == 'REPLAN_PROPOSAL' for m in data.pipeline_view('replanned')['agent_messages'])


def test_native_and_gazebo_envelopes_are_distinct_and_unchanged(demonstration):
    from mission_control.execution import dispatch as gazebo
    from mission_control.interfaces.cli.preparation_demo import SCENARIO
    assert load(SCENARIO)['rover_limits']['max_speed_mps'] == .5
    path = demonstration / 'success/mission'
    assert dispatch.dispatch_mission(path, rover_profile='SITL_NATIVE')['global'] == 'ALL_VALIDATED_NOT_EXECUTED'
    rover = next(v for v in gazebo.dispatch_mission(path)['vehicles'] if v['vehicle_id'] == 'rover_01')
    assert rover['stages']['VALIDATED'] == 'REJECTED'
    assert any('LEG_LONGER_THAN_ACCREDITED_1_M' in r for r in rover['reasons'])


def test_existing_submetre_planning_is_rejected_for_native_without_rewriting_it(tmp_path):
    from multiagent.supervisor.pipeline_demo import SCENARIO, TEXT
    planning_bundle(tmp_path / 'source', ROOT / SCENARIO, text=TEXT)
    before = (tmp_path / 'source/mission/plans/rover.plan').read_bytes()
    result = ep.prepare(tmp_path / 'source', tmp_path / 'native', execution_id='EXE-submetre')
    assert result['status'] == 'REJECTED_OFFLINE_PREPARATION'
    assert 'EXECUTOR_PROFILE_REJECTED' in result['reasons'][0]
    assert (tmp_path / 'native/mission/plans/rover.plan').read_bytes() == before


def test_approval_mode_follows_the_accredited_backend_and_fixtures_never_reach_real_sitl(demonstration, candidate, monkeypatch):
    """Closes the gap this test used to reproduce: the executor now derives the approval mode from the backend."""
    man = load(demonstration / 'success/mission/manifest.json'); v = man['vehicles'][0]
    record = load(demonstration / 'test-fixtures/success-approvals.json')[v['vehicle_id']]
    original = approval.check; modes = []
    def inspect(*args, **kwargs):
        modes.append(kwargs['mode'])
        return original(*args, **kwargs)
    monkeypatch.setattr(approval, 'check', inspect)
    args = dict(manifest=man, mission_id=man['mission_id'], vehicle_id=v['vehicle_id'], plan_sha256=v['plan']['sha256'],
                execution_id=record['session']['session_id'], now=datetime.fromisoformat(record['approved_at_utc']))
    assert candidate.check_approval(record, **args) == []                                   # default: simulated adapter
    assert candidate.check_approval(record, backend='SIMULATED_ADAPTER', **args) == []
    real = candidate.check_approval(record, backend='REAL_SITL', **args)
    assert 'FIXTURE_APPROVAL_NOT_ACCEPTED_IN_OPERATIONAL_MODE' in real
    assert modes == ['OFFLINE_TEST', 'OFFLINE_TEST', 'OPERATIONAL']
    # relabelling the fixture as an operator record breaks its own digest
    forged = dict(record, source='OPERATOR_CLI')
    assert any(r.startswith('TAMPERED') for r in candidate.check_approval(forged, backend='REAL_SITL', **args))
    for backend in ('REPLAY', 'OFFLINE_VALIDATION', 'REAL_SITL_UNACCREDITED'):
        assert candidate.check_approval(record, backend=backend, **args)[0].startswith('BACKEND_NOT_ADMITTED_FOR_APPROVAL')


def test_viewer_http_api_exposes_offline_stages_and_cannot_execute(demonstration, monkeypatch):
    import threading
    import urllib.request
    import urllib.error
    from http.server import ThreadingHTTPServer
    from mission_control.interfaces.web import data
    from mission_control.interfaces.web import server
    monkeypatch.setattr(data, 'PIPELINES', demonstration)
    srv = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True); thread.start()
    base = f'http://127.0.0.1:{srv.server_address[1]}'
    try:
        with urllib.request.urlopen(base + '/api/experiments/replanned/view', timeout=10) as response:
            view = json.load(response)
        assert view['preparation']['status'] == 'PREPARED_OFFLINE_ONLY'
        assert len(view['preparation_messages']) == 6
        assert any(m['type'] == 'REVISION_REQUEST' for m in view['agent_messages'])
        with urllib.request.urlopen(base + '/experiments.html', timeout=10) as response:
            assert 'Las aprobaciones de prueba no autorizan SITL' in response.read().decode()
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(urllib.request.Request(base + '/api/experiments/replanned/execute', data=b'{}'), timeout=10)
        assert error.value.code == 405
    finally:
        srv.shutdown(); srv.server_close(); thread.join(timeout=5)
