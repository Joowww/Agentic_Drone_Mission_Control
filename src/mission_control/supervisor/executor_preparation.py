"""Offline preparation of hierarchical proposals for the pinned multivehicle contract.

No executor, socket, provider or command API is invoked. A preparation is not a grant.
Input checksums detect changes, not the authenticity of a producer or an operator.
"""
from __future__ import annotations
from mission_control.paths import PROJECT_ROOT

from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
import re
import uuid

from mission_control.adapters.qgc import rover_plan_export as rover_export
from mission_control.adapters.qgc import plan_export as copter_export
from mission_control.domain.fleet import Fleet
from mission_control.domain.site import Site
from mission_control.planning.agents.messages import OperatingContext
from mission_control.multiagent.orchestrator import _swarm_summary
from mission_control.tracing.trace import Tracer, opik_dry_run
from mission_control.planning.scenario_instance import mission_bytes
from mission_control.supervisor import validation
from mission_control.authorization import approval
from mission_control.domain import plans
from mission_control.domain import registry
from mission_control.domain import scenario
from mission_control.supervisor.agent_exchange import (
    AgentExchange,
    CoordinationConfig,
    digest,
    verify_messages,
)
from mission_control.supervisor.agents import joint_aerial_plan, split_sectors
from mission_control.tracing.events import write_events
from mission_control.observation.evidence_bundle import VerifiedBundle
from mission_control.execution import dispatch as plan_dispatch
from mission_control.planning.agents.rover_route import plan_rover_route

ROOT = PROJECT_ROOT
SCHEMA = 'tfg.agent-executor-preparation/1'
from mission_control.domain.vehicle_binding import resolve_vehicle
from mission_control.execution.sitl_fleet import sitl_fleet

FLEET = {   # the 2+1 baseline; a mission's own bindings come from sitl_fleet(manifest vehicles)
    'drone_01': dict(vehicle_class='ArduCopter', sysid=1, instance=0, namespace='drone1', endpoint='tcp:5760'),
    'drone_02': dict(vehicle_class='ArduCopter', sysid=2, instance=1, namespace='drone2', endpoint='tcp:5770'),
    'rover_01': dict(vehicle_class='ArduRover', sysid=3, instance=2, namespace='rover1', endpoint='tcp:5780'),
}


class PreparationRefused(ValueError):
    pass


def save(path, value):
    plans.write_json(Path(path), value)


def refresh_artifacts(out):
    files = {str(p.relative_to(out)): plans.sha256_file(p) for p in sorted(out.rglob('*'))
        if p.is_file() and p != out / 'artifacts.json' and not any(part.startswith('.') for part in p.relative_to(out).parts)}
    save(out / 'artifacts.json', dict(schema='tfg.pipeline-artifacts/1', files=files))


def require(condition, cause):
    if not condition:
        raise PreparationRefused(cause)


# Commit at which the executor contract (dispatcher, coordinator, validators and the joint native
# fixtures) was last reviewed. Changes to those files are guarded by the test suite and the release
# tag, not by byte hashes of the source files.
EXECUTOR_CONTRACT_COMMIT = '3064b66bbb5f10683852cca74b756a9c71820bc3'


def _pin():
    return {'commit': EXECUTOR_CONTRACT_COMMIT}


def _load(source):
    bundle = VerifiedBundle(source)
    require(len(bundle.files) <= 2048, 'SOURCE_FILE_COUNT')
    # Copy only bounded indexed regular files; do not follow any symlink component.
    raw = {}
    for name in bundle.files:
        path = PurePosixPath(name)
        require(not path.is_absolute() and '..' not in path.parts and '\\' not in name, 'SOURCE_PATH')
        require(all(not (bundle.root / Path(*path.parts[:i])).is_symlink()
                    for i in range(1, len(path.parts) + 1)), 'SOURCE_SYMLINK')
        raw[name] = bundle.read(name, limit=4 * 1024 * 1024)
    require(sum(map(len, raw.values())) <= 32 * 1024 * 1024, 'SOURCE_SIZE')
    return bundle, raw


def _json(raw, name):
    def reject(value):
        raise PreparationRefused('NON_FINITE_JSON')
    return json.loads(raw[name], parse_constant=reject)


def _journal(bundle, raw, manifest, context, site, fleet):
    messages = [json.loads(line) for line in raw['mission/agents/messages.jsonl'].decode().splitlines()]
    summary = _json(raw, 'mission/agents/summary.json')
    require(summary['journal_complete'] is True and summary['messages'] == len(messages)
        and summary['message_log_sha256'] == plans.sha256_bytes(raw['mission/agents/messages.jsonl']), 'AGENT_JOURNAL_INCOMPLETE')
    require(verify_messages(messages, mission_id=manifest['mission_id'], planning_run_id=summary['planning_run_id']), 'AGENT_JOURNAL_INTEGRITY')
    require(_json(raw, 'pipeline.json')['planning_run_id'] == summary['planning_run_id'], 'PLANNING_RUN_BINDING')
    fingerprints = {k: digest(v.model_dump()) for k, v in dict(context=context, site=site, fleet=fleet).items()}
    for m in messages:
        if m['type'] in {'TASK_DELEGATED', 'REVISION_REQUEST'}:
            require(m['payload']['input_fingerprints'] == fingerprints, 'DELEGATION_INPUT_BINDING')
    return messages, summary


def _revalidate(bundle, raw, mission, exchange, execution_id):
    proposal = _json(raw, 'mission/proposal.json')
    require(proposal.get('status') == 'PLANNED', 'PROPOSAL_NOT_PLANNED')
    require(proposal.get('movement_authorized') is False and proposal.get('commands_sent') == 0
            and proposal.get('authorization', {}).get('granted') is False, 'PROPOSAL_AUTHORITY')
    manifest = _json(raw, 'mission/manifest.json')
    require(manifest['mission_id'] == proposal['mission_id'] == exchange.mission_id, 'MISSION_BINDING')
    entries = manifest['vehicles']
    ids = [v['vehicle_id'] for v in entries]
    try:
        bindings = sitl_fleet(ids)
    except ValueError:
        bindings = {}
    require(bindings and len(set(ids)) == len(ids) and ids.count('rover_01') == 1 and 'rover_01' in bindings
            and sum(b['vehicle_class'] == 'ArduCopter' for b in bindings.values()) >= 1
            and set(bindings) == set(ids) and all(i == 'rover_01' or i.startswith('drone_') for i in ids),
            'FLEET_DRONES_PLUS_ROVER_REQUIRED')
    require(len({v['task_id'] for v in entries}) == len(entries), 'DUPLICATE_TASK')
    paths = set()
    for v in entries:
        role = 'rover' if v['vehicle_id'] == 'rover_01' else 'drone'
        require(v['vehicle_class'] == bindings[v['vehicle_id']]['vehicle_class'] and v['role'] == role, 'VEHICLE_CLASS_BINDING')
        expected_binding = None if role == 'rover' else resolve_vehicle(v['vehicle_id']).as_dict()
        require(v.get('sitl_binding') == expected_binding, 'MANIFEST_SITL_BINDING')
        for key in ('plan', 'mission_json'):
            if key not in v:
                require(key != 'mission_json' or role == 'rover', 'MISSION_JSON_MISSING')
                continue
            rel = v[key]['path']
            require(re.fullmatch(r'plans/[A-Za-z0-9_.-]+', rel) and rel not in paths, 'MANIFEST_FILE_BINDING')
            paths.add(rel)
            require(plans.sha256_bytes(raw['mission/' + rel]) == v[key]['sha256'], 'PLAN_OR_MISSION_HASH')
    checked, problems = plans.check_manifest(mission)
    require(not problems and checked == manifest, 'MANIFEST_INTEGRITY')
    plan = proposal['plan']
    require(manifest['proposal_sha256'] == plans.digest(plan), 'ASSEMBLED_PLAN_HASH')
    require(manifest['dependencies'] == plan['dependencies'] and manifest['execution_order'] == plan['execution_order'], 'DEPENDENCY_BINDING')
    require(sorted(manifest['execution_order']) == sorted(v['task_id'] for v in entries), 'EXECUTION_ORDER')
    require(not validation.dependency_cycle(manifest['dependencies']), 'DEPENDENCY_CYCLE')
    air_tasks = plan['aerial_tasks']
    require(len(air_tasks) == 2 and {t['vehicle_id'] for t in air_tasks} == {'drone_01', 'drone_02'}, 'AIR_TASK_IDENTITY')
    require(plan['ground_task']['vehicle_id'] == 'rover_01', 'GROUND_TASK_IDENTITY')
    tasks = {t['vehicle_id']: t['task_id'] for t in [*air_tasks, plan['ground_task']]}
    require(all(tasks[v['vehicle_id']] == v['task_id'] for v in entries), 'EXECUTOR_TASK_BINDING')
    require(manifest['execution_order'][-1] == tasks['rover_01'], 'EXECUTOR_ORDER_UNSUPPORTED')
    # The inspected executor only implements this ordering, not an arbitrary dependency DAG.
    for dep in manifest['dependencies']:
        require(dep['task_id'] == tasks['rover_01'] and dep['after'] in {tasks['drone_01'], tasks['drone_02']}
                and dep['condition'] == 'COMPLETED', 'DEPENDENCY_UNSUPPORTED_BY_EXECUTOR')
    require(all(t.get('start_delay_s') == 0 for t in air_tasks), 'START_DELAY_UNSUPPORTED_BY_EXECUTOR')

    sc = scenario.Scenario.model_validate(_json(raw, 'inputs/scenario.json'))
    context = OperatingContext.model_validate(_json(raw, 'inputs/context.json'))
    site = Site.model_validate(_json(raw, 'inputs/site.json'))
    fleet = Fleet.model_validate(_json(raw, 'inputs/fleet.json'))
    messages, summary = _journal(bundle, raw, manifest, context, site, fleet)
    request = _json(raw, 'mission/request.json')
    model_intent = request.get('model_intent')
    if 'mission/inference/selected-intent.json' in raw:
        from mission_control.planning.inference.planning_inference import SupervisorSuggestion
        selected = _json(raw,'mission/inference/selected-intent.json')
        calls = [json.loads(line) for line in raw['mission/inference/calls.jsonl'].decode().splitlines()]
        call = next((c for c in calls if c['call_id']==selected['call_id']),None)
        require(call is not None and call['role']=='SupervisorAgent' and call['task_id']=='INTAKE'
            and call['mission_id']==manifest['mission_id'] and call['planning_run_id']==summary['planning_run_id']
            and call['status']=='VALID_SCHEMA' and plans.sha256_bytes(call['raw_text'].encode())==call['response_sha256'], 'MODEL_INTENT_EVIDENCE_BINDING')
        actual = SupervisorSuggestion.model_validate(json.loads(call['raw_text'])).intent.model_dump(exclude_none=True)
        require(actual==selected['model_intent'], 'MODEL_INTENT_EVIDENCE_BINDING')
        model_intent = actual
    intent, _, reasons = scenario.reconcile(request['text'], model_intent, sc)
    intent = intent.model_dump(by_alias=True)
    require(not reasons and not intent['unsafe_requests'] and not intent['contradictions'], 'REQUEST_NOT_ACCEPTABLE')
    require(intent == proposal['intent'] and plans.digest(intent) == manifest['intent_sha256'], 'INTENT_BINDING')
    require(sc.scenario_id == manifest['scenario_id'] == proposal['scenario_id'], 'SCENARIO_BINDING')
    reg = registry.build_registry(context, fleet, _json(raw, 'inputs/capabilities.json'),
        overrides={k: v.model_dump() for k, v in sc.availability_overrides.items()})
    require(all(registry.vehicle(reg, v)['availability']['status'] == 'AVAILABLE_DECLARED' for v in bindings), 'VEHICLE_UNAVAILABLE')
    for vid in bindings:
        fv = fleet.vehicle(vid)
        require(fv.sim_binding == vid, 'FLEET_SIM_BINDING')
    expected_air = intent['aerial_points'] if intent['aerial_scope'] == 'POINTS' else sc.parcel.aerial_survey_points
    require(plan['sectors'] == split_sectors(site, expected_air, intent['aerial_sectors'] or 2), 'SECTOR_BINDING')
    expected_ground = intent['ground_points'] or sc.parcel.ground_visit_points[:intent['ground_point_count'] or 0]
    require(plan['ground_points'] == expected_ground and len(expected_ground) == 3, 'GROUND_POINTS_BINDING')
    wind = intent['wind_speed_kmh'] if intent['wind_speed_kmh'] is not None else context.wind_speed_kmh
    aerial, artifacts, _ = joint_aerial_plan({t['vehicle_id']: t['poi_sequence'] for t in air_tasks},
        context=context, site=site, fleet=fleet, wind_speed_kmh=wind,
        battery_percent=intent['battery_percent'], altitude_m=intent['altitude_m'])
    require(aerial['status'] == 'PROPOSED_PENDING_AUTHORIZATION' and not aerial['incompatible'], 'AIR_REVALIDATION')
    require(_swarm_summary(aerial) == plan['swarm_coordination'], 'DECONFLICTION_BINDING')
    rebuilt_tasks = [{k: p[k] for k in t} for p, t in zip(aerial['proposals'], air_tasks)]
    require(rebuilt_tasks == air_tasks, 'AIR_PROPOSAL_REBUILD')
    limits = sc.rover_limits
    tightened = {k: min(v, getattr(limits, k) or v) for k, v in
        [('max_speed_mps', intent['ground_speed_mps']), ('max_leg_length_m', intent['ground_leg_max_m'])] if v is not None}
    require(all(getattr(limits, k) is None or v <= getattr(limits, k) for k, v in
        [('max_speed_mps', intent['ground_speed_mps']), ('max_leg_length_m', intent['ground_leg_max_m'])] if v is not None), 'STATED_LIMIT_ABOVE_DECLARED')
    limits = limits.model_copy(update=tightened)
    ground = plan['ground_task']
    ordering = ground['ordering']
    ground_points = expected_ground
    revisions = [m for m in messages if m['vehicle_id']=='rover_01' and m['type']=='REVISION_REQUEST']
    if revisions and revisions[-1]['payload']['points'] != expected_ground:
        revised_points = revisions[-1]['payload']['points']
        candidates = [m for m in messages if m['type']=='REPLAN_PROPOSAL' and m['sender']=='RoverAgent_rover_01'
            and m['payload'].get('model_points')==revised_points and m['payload']['candidate']['status']=='PROPOSED_PENDING_AUTHORIZATION']
        require(not intent['ground_points'] and sorted(revised_points)==sorted(expected_ground) and bool(candidates), 'MODEL_GROUND_REVISION_BINDING')
        ground_points = revised_points
    require(ordering in {'AS_GIVEN', 'MIN_MAX_LEG'} and (not intent['ground_points'] or ordering == 'AS_GIVEN'), 'GROUND_ORDER_BINDING')
    fresh_ground = plan_rover_route(site=site, fleet=fleet, context=context, limits=limits, rover_id='rover_01',
        points=ground_points, return_to_start=bool(intent['return_to_start']), ordering=ordering)
    require(ground.get('agent') == 'RoverAgent_rover_01' and
        {k: v for k, v in fresh_ground.items() if k != 'agent'} == {k: v for k, v in ground.items() if k != 'agent'}
        and fresh_ground['status'] == 'PROPOSED_PENDING_AUTHORIZATION', 'GROUND_REVALIDATION')
    home_amsl = site.vertical_reference.origin_ground_amsl_m
    rover_doc, _ = rover_export.build_rover_plan(start=(ground['start']['latitude'], ground['start']['longitude']),
        waypoints=ground['waypoints'], speed_mps=ground['speed_limit_mps'], planned_home_amsl_m=home_amsl,
        return_to_start=ground['return_to_start'])
    regenerated = dict(artifacts['plans'], rover_01=rover_export.plan_bytes(rover_doc))
    files, translations = {}, []
    for v in entries:
        vid = v['vehicle_id']; sha = v['plan']['sha256']
        require(regenerated[vid] == raw['mission/' + v['plan']['path']], 'PLAN_REBUILD_DIFFERS')
        if vid != 'rover_01':
            require(mission_bytes(artifacts['missions'][vid]) == raw['mission/' + v['mission_json']['path']], 'MISSION_REBUILD_DIFFERS')
        validated = [m for m in messages if m['type'] == 'VALIDATION_RESPONSE' and m['vehicle_id'] == vid and m['plan_sha256'] == sha]
        require(len(validated) == 1, 'FINAL_AGENT_VALIDATION_BINDING')
        message = validated[0]
        require(message['payload']['vehicle_validation']['status'] == 'PASS' and message['payload']['global_validation'] == 'PASS', 'AGENT_VALIDATION_REJECTED')
        proposed = next((m for m in messages if m['message_id'] == message['in_reply_to']), None)
        require(proposed is not None and proposed['type'] == 'PLAN_PROPOSAL'
            and message['payload']['proposal_sha256'] == digest(proposed['payload']), 'AGENT_PROPOSAL_BINDING')
        role = 'RoverAgent_' if vid == 'rover_01' else 'DroneAgent_'
        require(proposed['sender'] == role + vid and message['sender'] == 'SupervisorAgent', 'AGENT_ROLE_BINDING')
        delegation = next((m for m in messages if m['message_id'] == proposed['in_reply_to']), None)
        require(delegation is not None and delegation['type'] in {'TASK_DELEGATED', 'REVISION_REQUEST'}
            and delegation['sender'] == 'SupervisorAgent' and delegation['recipient'] == role + vid
            and delegation['revision'] == message['revision'], 'AGENT_DELEGATION_BINDING')
        if vid == 'rover_01':
            require(proposed['payload'] == ground and message['task_id'] == v['task_id']
                and delegation['payload']['points'] == ground_points and delegation['payload']['limits'] == limits.model_dump(),
                'GROUND_AGENT_PROPOSAL_BINDING')
        else:
            aerial_task = next(t for t in air_tasks if t['vehicle_id'] == vid)
            require(proposed['payload']['points'] == aerial_task['poi_sequence']
                and sorted(delegation['payload']['sector']['points']) == sorted(aerial_task['poi_sequence'])
                and message['task_id'] == 'AIR_' + delegation['payload']['sector']['sector_id']
                and proposed['payload']['vehicle_id'] == vid, 'AIR_AGENT_PROPOSAL_BINDING')
        require(v['validation'] == 'PASS', 'MANIFEST_VALIDATION_REJECTED')
        translation = dict(vehicle_id=vid, mission_id=manifest['mission_id'], planning_run_id=summary['planning_run_id'],
            agent_task_id=message['task_id'], executor_task_id=v['task_id'], revision=message['revision'],
            agent_proposal_message_id=proposed['message_id'], validation_message_id=message['message_id'],
            plan_sha256=sha, mission_json_sha256=(v.get('mission_json') or {}).get('sha256'),
            dependencies=[d for d in manifest['dependencies'] if d['task_id'] == v['task_id']], binding=bindings[vid],
            plan=v['plan'], mission_json=v.get('mission_json'),
            target_executor=dict(module='mission_control.execution.backends.mavlink_sitl.MavlinkSitlAdapter',
                consumes='EXACT_QGC_PLAN_BYTES', dispatch_profile='SITL_NATIVE', connection='NOT_OPENED'))
        translations.append(translation)
        exchange.emit('VALIDATION_RESPONSE', sender='OfflinePreparationValidator', recipient=role + vid,
            vehicle_id=vid, task_id=v['task_id'], revision=message['revision'], plan_hash=sha,
            execution_id=execution_id, payload=dict(status='REVALIDATED', **translation))
        verification = (rover_export.verify_rover_plan(regenerated[vid], start=(ground['start']['latitude'], ground['start']['longitude']),
            waypoints=ground['waypoints'], speed_mps=ground['speed_limit_mps'], return_to_start=ground['return_to_start'])
            if vid == 'rover_01' else copter_export.verify_plan(mission / v['plan']['path'], artifacts['missions'][vid], planned_home_amsl_m=home_amsl))
        files[vid] = dict(header=plans.plan_header(regenerated[vid]), verify=verification)
    glob = validation.validate_global(plan=plan, registry=reg, separation_policy=context.separation_policy, files=files)
    require(glob['status'] == 'PASS', 'GLOBAL_REVALIDATION')
    dispatch = plan_dispatch.dispatch_mission(mission, rover_profile='SITL_NATIVE')
    require(dispatch['global'] == 'ALL_VALIDATED_NOT_EXECUTED', 'EXECUTOR_PROFILE_REJECTED:' + json.dumps(
        {v['vehicle_id']: v['reasons'] for v in dispatch['vehicles'] if v['reasons']}))
    return manifest, translations, dict(primary='REBUILT_FROM_DECLARED_INPUTS', file_verification=files, global_validation=glob, dispatch=dispatch,
        interpretation='Dispatcher execution/TRANSFORMED descriptions are inherited metadata; native adapter consumes unchanged plan bytes. No transformation or upload was executed.')


def prepare(source, out, *, execution_id, fixture_approvals=None, now=None):
    """New immutable output, revalidating copied inputs before considering OFFLINE_TEST records.

    Revisions are separate preparations. Binding every grant to the exact manifest
    invalidates previous grants even if only dependencies changed, including plans
    of unchanged vehicles. No operational mode or execution hook is exposed.
    """
    source, out = Path(source), Path(out)
    require(re.fullmatch(r'EXE-[A-Za-z0-9_-]{1,100}', execution_id) is not None, 'EXECUTION_ID_FORMAT')
    if out.exists():
        raise FileExistsError('preparation output must be new')
    require(not out.resolve().is_relative_to(source.resolve()), 'OUTPUT_WITHIN_SOURCE')
    pin = _pin(); bundle, raw = _load(source)
    source_report = _json(raw, 'pipeline.json')
    mission_id = source_report['mission_id']
    run_id = 'PREP-' + uuid.uuid4().hex
    tracer = Tracer(mission_id=mission_id, run_id=run_id, data_kind='OFFLINE_PREPARATION')
    exchange = AgentExchange(mission_id, run_id, CoordinationConfig(enabled=True, budget_s=60), tracer)
    out.mkdir(parents=True)
    reasons = []; manifest = None; translations = []; checks = {}; grants = {}; ready = False
    # Snapshot consumed bytes once. A source mutated after copying cannot alter this validation.
    for name, data in raw.items():
        if name.startswith(('mission/', 'inputs/')):
            plans.write_once(out / name, data)
    plans.write_once(out / 'source-pipeline.json', raw['pipeline.json'])
    save(out / 'source-index.json', dict(source_artifacts_sha256=plans.sha256_bytes(bundle.index_raw), files=bundle.files))
    with tracer.span('SupervisorAgent', 'validation', 'offline_executor_preparation') as span:
        try:
            require(source_report.get('execution_authorized') is False and source_report.get('physical_commands_sent') == 0,
                'SOURCE_AUTHORITY')
            require(source_report.get('status') in {'PLANNED','PLANNED_PENDING_AUTHORIZATION'}, 'SOURCE_PLANNING_NOT_ACCEPTED')
            manifest, translations, checks = _revalidate(bundle, raw, out / 'mission', exchange, execution_id)
            now = now or datetime.now(timezone.utc)
            require(set(fixture_approvals or {}) <= {v['vehicle_id'] for v in manifest['vehicles']}, 'APPROVAL_UNKNOWN_VEHICLE')
            for v in manifest['vehicles']:
                vid = v['vehicle_id']
                received = (fixture_approvals or {}).get(vid)
                errors = approval.check(received, manifest, vid, now=now, mode='OFFLINE_TEST',
                    session_id=execution_id, plan_sha256_on_disk=plans.sha256_file(out / 'mission' / v['plan']['path']),
                    mission_json_sha256_on_disk=plans.sha256_file(out / 'mission' / v['mission_json']['path']) if v.get('mission_json') else None)
                grants[vid] = dict(status='APPROVED_TEST_ONLY' if not errors else 'REJECTED_TEST_APPROVAL', errors=errors,
                    approval_id=received.get('approval_id') if isinstance(received, dict) else None)
                item = next(t for t in translations if t['vehicle_id'] == vid)
                exchange.emit('SUPERVISOR_DECISION', sender='OfflineTestApprovalGate', recipient='SupervisorAgent',
                    vehicle_id=vid, task_id=v['task_id'], revision=item['revision'], plan_hash=v['plan']['sha256'],
                    execution_id=execution_id, payload=dict(decision=grants[vid]['status'], errors=errors, mode='OFFLINE_TEST'))
            ready = all(g['status'] == 'APPROVED_TEST_ONLY' for g in grants.values())
            status = 'PREPARED_OFFLINE_ONLY' if ready else 'REVALIDATED_PENDING_TEST_APPROVAL'
        except (PreparationRefused, KeyError, TypeError, ValueError, OSError, IndexError, AttributeError) as error:
            reasons.append(str(error) if isinstance(error, PreparationRefused) else 'INVALID_INPUT:' + type(error).__name__)
            status = 'REJECTED_OFFLINE_PREPARATION'
            exchange.emit('ERROR_REPORT', sender='OfflinePreparationValidator', recipient='SupervisorAgent',
                vehicle_id=None, task_id='PREPARE_MISSION', revision=0, execution_id=execution_id,
                payload=dict(status=status, reasons=reasons))
        tracer.output(span, dict(status=status, reasons=reasons, execution_authorized=False))
    prepared = dict(schema=SCHEMA, mission_id=mission_id, preparation_id=run_id, execution_id=execution_id,
        planning_run_id=source_report.get('planning_run_id'), status=status,
        manifest_sha256=(manifest or {}).get('manifest_sha256'), executor_contract_commit=pin['commit'],
        rover_profile='SITL_NATIVE', vehicles=translations, validation=checks, test_approval_checks=grants, reasons=reasons,
        source_artifacts_sha256=plans.sha256_bytes(bundle.index_raw),
        evaluated_at_utc=(now or datetime.now(timezone.utc)).isoformat(),
        test_approval_inputs_sha256=plans.digest(fixture_approvals or {}),
        dependencies=(manifest or {}).get('dependencies'), execution_order=(manifest or {}).get('execution_order'),
        runtime_gate=dict(rover_after_all_drones_completed_and_released=True, dependencies_observed=False,
                          execution_authorized=False, completion_confirmed=False),
        operational_authorization='NOT_REQUESTED', commands_sent=0, execution_authorized=False,
        executable_now=False, ready_for_offline_contract=ready)
    save(out / 'preparation.json', prepared)
    directory = out / 'preparation'; directory.mkdir()
    (directory / 'messages.jsonl').write_text(''.join(json.dumps(m, sort_keys=True) + '\n' for m in exchange.messages))
    tracer.write(directory / 'trace.jsonl')
    save(directory / 'events-integrity.json', write_events(directory / 'events.jsonl', tracer.records))
    save(directory / 'opik_dry_run.json', opik_dry_run(tracer.records, 'tfg-offline-executor-preparation'))
    report = dict(schema='tfg.pipeline-demo/1', mission_id=mission_id, run_id=run_id,
        planning_run_id=source_report.get('planning_run_id'), status=status, data_kind='OFFLINE_PREPARATION',
        interpretation='DETERMINISTIC_RULES_NO_LLM_INFERENCE', physical_commands_sent=0, opik_remote_sent=False,
        execution_authorized=False, correlation=dict(mission_id=mission_id, planning_run_id=source_report.get('planning_run_id'),
            preparation_id=run_id, execution_id=execution_id),
        stages=[dict(stage='hierarchical_planning', status=source_report['status']),
                dict(stage='plans_revalidated', status='PASS' if checks else 'REJECTED', reason=reasons),
                dict(stage='offline_test_approval', status='APPROVED_TEST_ONLY' if ready else 'NOT_APPROVED'),
                dict(stage='multivehicle_preparation', status=status), dict(stage='execution', status='NOT_REQUESTED')],
        errors=[dict(stage='preparation', reason=r) for r in reasons],
        limitations=['Offline preparation only; no new SITL run, telemetry or mission completion',
            'Fixture approvals are not authenticated human authorization and are never exported as an operational grant',
            'The candidate runtime still needs explicit separation of fixture approval and real-backend authority',
            'Task aliases preserve both agent task and assembled executor task identities',
            'Rover dependencies remain unobserved until independently confirmed terminal drone results and session release',
            'No attribution of replanning improvement to the number of roles; previous comparative results remain unchanged'])
    save(out / 'pipeline.json', report); refresh_artifacts(out)
    return prepared


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--execution-id', required=True)
    parser.add_argument('--test-approvals', type=Path)
    args = parser.parse_args()
    records = json.loads(args.test_approvals.read_bytes()) if args.test_approvals else None
    result = prepare(args.source, args.out, execution_id=args.execution_id, fixture_approvals=records)
    print(json.dumps(dict(status=result['status'], execution_authorized=False, commands_sent=0), indent=2))
    raise SystemExit(2 if result['status'] == 'REJECTED_OFFLINE_PREPARATION' else 0)


if __name__ == '__main__':
    main()
