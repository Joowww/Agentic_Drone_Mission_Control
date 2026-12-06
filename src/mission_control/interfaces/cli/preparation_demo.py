"""Reproducible hierarchical delegation -> revalidation -> fixture gate -> offline preparation."""
from __future__ import annotations
from mission_control.paths import PROJECT_ROOT

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import uuid

from mission_control.authorization import approval
from mission_control.domain import plans
from mission_control.domain import scenario
from mission_control.supervisor.agent_exchange import CoordinationConfig
from mission_control.supervisor.executor_preparation import prepare, refresh_artifacts, save
from mission_control.supervisor.graph import Supervisor

ROOT = PROJECT_ROOT
SCENARIO = ROOT / 'multiagent/fixtures/supervisor/sitl_joint_native.scenario.json'
TEXT = ('Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el '
        'rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen.')


def planning_bundle(out, scenario_path=SCENARIO, *, replan=True, text=TEXT, session=None):
    """Call the existing Supervisor with stateful specialists. Preserve its complete new mission directory."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    supervisor = Supervisor(scenario_path, out_root=out / 'generated', coordination_config=CoordinationConfig(enabled=True, replan=replan))
    result = supervisor.plan(text)
    shutil.move(result['mission_dir'], out / 'mission')
    supervisor.mission_dir = out / 'mission'
    if session is not None:
        session['supervisor'] = supervisor   # keeps the stateful specialists for execution feedback
    (out / 'generated').rmdir()
    inputs = out / 'inputs'; inputs.mkdir()
    paths = dict(scenario=Path(scenario_path), context=scenario.resolve(supervisor.scenario.context_path),
        site=supervisor.context.resolve(supervisor.context.site_path), fleet=supervisor.context.resolve(supervisor.context.fleet_path),
        capabilities=scenario.resolve(supervisor.scenario.evidence_path))
    for name, path in paths.items():
        shutil.copyfile(path, inputs / (name + '.json'))
    source_files = ['executor_preparation.py', 'executor_preparation_demo.py', 'agents.py', 'graph.py', 'agent_exchange.py']
    from mission_control.paths import source_path
    code = [str(source_path('multiagent/supervisor/' + name).relative_to(ROOT)) for name in source_files]
    source = dict(git_head=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip(),
        files_sha256={name: plans.sha256_file(ROOT / name) for name in code},
        code_dirty=bool(subprocess.check_output(['git', 'status', '--porcelain', '--', *code], cwd=ROOT).strip()))
    report = dict(schema='tfg.pipeline-demo/1', mission_id=result['mission_id'], run_id='PLAN-' + result['run_id'],
        planning_run_id=result['run_id'], status=result['status'], source=source,
        data_kind='SYNTHETIC_PLANNING', interpretation='DETERMINISTIC_RULES_NO_LLM_INFERENCE',
        physical_commands_sent=0, execution_authorized=False, opik_remote_sent=False,
        stages=[dict(stage='request_received', request=text, status='PASS'), dict(stage='hierarchical_planning', status=result['status'])],
        errors=[dict(stage='planning', reason=r) for r in result['reasons']],
        limitations=['Synthetic declarations, no live telemetry or new SITL execution',
            'Three planning roles with deterministic heuristics; no generative inference',
            'Scenario limits describe the native SITL profile; the Gazebo controller policy is unchanged'])
    save(out / 'pipeline.json', report); refresh_artifacts(out)
    return result


def fixture_records(manifest, execution_id, now):
    """Explicit test harness, outside agents and adapter. Never operational authority."""
    return {v['vehicle_id']: approval.record(manifest, v['vehicle_id'], operator_id='offline-test-fixture',
        session_id=execution_id, session_expires_at=now + timedelta(minutes=5), at=now, valid_for_s=120,
        statement='OFFLINE TEST ONLY: no execution or physical movement', source='TEST_FIXTURE') for v in manifest['vehicles']}


def run(out):
    out = Path(out); out.mkdir(parents=True, exist_ok=False)
    scenarios = out / 'scenarios'; scenarios.mkdir()
    baseline = json.loads(SCENARIO.read_bytes())
    # Two valid routes can have different bytes. The failing route is repaired under the SAME 6m/0.5m/s limits.
    baseline['scenario_id'] = 'native_offline_success_reverse_v1'
    baseline['parcel']['ground_visit_points'] = ['GP_N3', 'GP_N2', 'GP_N1']
    save(scenarios / 'success.json', baseline)
    problem = json.loads(SCENARIO.read_bytes())
    problem['scenario_id'] = 'native_offline_order_fault_v1'
    problem['parcel']['ground_visit_points'] = ['GP_N3', 'GP_N1', 'GP_N2']
    save(scenarios / 'reorder.json', problem)
    now = datetime.now(timezone.utc); execution_id = 'EXE-' + uuid.uuid4().hex[:12]
    results = {}
    planning_bundle(out / 'success-source', scenarios / 'success.json')
    old_manifest = json.loads((out / 'success-source/mission/manifest.json').read_bytes())
    old = fixture_records(old_manifest, execution_id, now)
    fixtures = out / 'test-fixtures'; fixtures.mkdir()
    save(fixtures / 'success-approvals.json', old)
    results['without-approval'] = prepare(out / 'success-source', out / 'without-approval', execution_id=execution_id, now=now)
    results['success'] = prepare(out / 'success-source', out / 'success', execution_id=execution_id, fixture_approvals=old, now=now)
    planning_bundle(out / 'failure-source', scenarios / 'reorder.json', replan=False)
    results['failure'] = prepare(out / 'failure-source', out / 'failure', execution_id=execution_id, fixture_approvals=old, now=now)
    planning_bundle(out / 'replanned-source', scenarios / 'reorder.json')
    revised = json.loads((out / 'replanned-source/mission/manifest.json').read_bytes())
    results['stale-approval'] = prepare(out / 'replanned-source', out / 'stale-approval', execution_id=execution_id, fixture_approvals=old, now=now)
    new = fixture_records(revised, execution_id, now)
    save(fixtures / 'replanned-approvals.json', new)
    results['replanned'] = prepare(out / 'replanned-source', out / 'replanned', execution_id=execution_id, fixture_approvals=new, now=now)
    expected = {'without-approval': 'REVALIDATED_PENDING_TEST_APPROVAL', 'success': 'PREPARED_OFFLINE_ONLY',
        'failure': 'REJECTED_OFFLINE_PREPARATION', 'stale-approval': 'REVALIDATED_PENDING_TEST_APPROVAL', 'replanned': 'PREPARED_OFFLINE_ONLY'}
    changed = [v['vehicle_id'] for v in revised['vehicles'] if v['plan']['sha256'] != approval.entry(old_manifest, v['vehicle_id'])['plan']['sha256']]
    report = dict(schema='tfg.agent-executor-demo/1', status='EXPECTED_RESULTS_OBSERVED' if all(results[k]['status'] == v for k, v in expected.items()) else 'UNEXPECTED_RESULT',
        expected=expected, observed={k: r['status'] for k, r in results.items()},
        execution_id=execution_id, execution_started=False, execution_authorized=False, commands_sent=0,
        planning_lineage=dict(parent_mission_id=old_manifest['mission_id'], revised_mission_id=revised['mission_id'],
            relation='NEW_PLANNING_SESSION_AFTER_DECLARED_ROUTE_ORDER_FAULT', changed_plan_vehicles=changed,
            old_manifest_sha256=old_manifest['manifest_sha256'], revised_manifest_sha256=revised['manifest_sha256']),
        note='Each Supervisor.plan call has its own original mission ID. Internal specialist revision occurs within the replanned source; no historical mission ID is rewritten.')
    save(out / 'demo-result.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(); result = run(args.out)
    print(json.dumps(result, indent=2)); raise SystemExit(0 if result['status'] == 'EXPECTED_RESULTS_OBSERVED' else 2)


if __name__ == '__main__':
    main()
