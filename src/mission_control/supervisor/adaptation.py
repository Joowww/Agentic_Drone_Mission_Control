"""Offline event-driven adaptation over the existing supervisor and specialist contracts.

This module has no execution/approval entry point. REAL-labelled input is not an accredited observer.
The local revocation ledger applies only to this offline session, never an operational runs root.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import shutil
import sqlite3
import time
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field
from mission_control.execution import coordinator as multi_vehicle
from mission_control.execution import completion
from mission_control.domain import plans
from mission_control.domain import scenario as sc
from mission_control.supervisor.agents import RoverAgent
from mission_control.supervisor.agent_exchange import CoordinationConfig
from mission_control.supervisor.graph import Supervisor

STRATEGIES = ('HIERARCHICAL', 'LLM_REPAIR', 'SELECTIVE_HYBRID')


class Observation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    vehicle_id: str
    task_id: str
    plan_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    observed_at: str
    task_state: Literal['NOT_STARTED', 'RUNNING', 'FAILED', 'COMPLETED', 'UNKNOWN']
    available: bool | None = None
    link: Literal['CONNECTED', 'DISCONNECTED', 'UNKNOWN'] = 'UNKNOWN'
    battery_percent: float | None = Field(None, ge=0, le=100)
    on_ground: bool | None = None
    armed: bool | None = None
    at_declared_start: bool | None = None
    waypoint_error_m: float | None = Field(None, ge=0)
    waypoint_tolerance_m: float | None = Field(None, gt=0)
    completion_result: dict | None = None


class ExecutionEvent(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    schema_version: Literal['tfg.execution-observation/1'] = 'tfg.execution-observation/1'
    event_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,80}$')
    sequence: int = Field(ge=1)
    mission_id: str
    manifest_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    execution_id: str = Field(pattern=r'^EXE-[A-Za-z0-9_-]{1,100}$')
    source_kind: Literal['SYNTHETIC', 'REPLAY', 'REAL']
    origin_kind: Literal['SYNTHETIC', 'SIMULATED_ADAPTER', 'REAL_SITL']
    observations: list[Observation] = Field(min_length=1, max_length=10)


def utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('timezone required')
    return stamp.astimezone(timezone.utc)


def read_json(path):
    return json.loads(Path(path).read_bytes())


def classify(observation, *, reserve_percent):
    """Only explicit measured fields. No link-loss inference from an incomplete log."""
    labels = []
    if observation.link == 'DISCONNECTED':
        labels.append('COMMUNICATION_LOST')
    if observation.available is False:
        labels.append('VEHICLE_UNAVAILABLE')
    if observation.waypoint_error_m is not None and observation.waypoint_tolerance_m is not None and observation.waypoint_error_m > observation.waypoint_tolerance_m:
        labels.append('WAYPOINT_ERROR')
    if observation.battery_percent is not None and observation.battery_percent <= reserve_percent:
        labels.append('BATTERY_AT_OR_BELOW_RESERVE')
    if observation.task_state == 'FAILED':
        labels.append('TASK_FAILED')
    return labels


class MissionAdaptation:
    """Single-writer, recoverable offline session. SQLite commits precede external side effects.

    A process loss before CANDIDATE_READY stops preparation. After that checkpoint recovery
    revalidates the candidate and completes existing executor supersession exactly once.
    No recovery path reruns inference. Content hashes detect changes, not author authenticity.
    """
    def __init__(self, root):
        self.root = Path(root).resolve()
        if not (self.root / 'session.sqlite').is_file():
            raise ValueError('existing adaptation session required')
        self.db = sqlite3.connect(self.root / 'session.sqlite')
        self.db.execute('PRAGMA synchronous=FULL')
        self._verify_journal()

    @classmethod
    def create(cls, root, mission_dir, scenario_path, *, execution_id, strategy='HIERARCHICAL'):
        if strategy not in STRATEGIES or not re.fullmatch(r'EXE-[A-Za-z0-9_-]{1,100}', execution_id):
            raise ValueError('strategy/execution binding')
        manifest, errors = plans.check_manifest(Path(mission_dir))
        proposal = read_json(Path(mission_dir) / 'proposal.json')
        if errors or proposal['status'] != 'PLANNED' or proposal.get('movement_authorized') is not False:
            raise ValueError('validated unapproved source required')
        root = Path(root); root.mkdir(parents=True, exist_ok=False)
        shutil.copytree(mission_dir, root / 'versions/v0001/mission')
        shutil.copyfile(scenario_path, root / 'versions/v0001/scenario.json')
        db = sqlite3.connect(root / 'session.sqlite')
        db.executescript('CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);'
            'CREATE TABLE attempts (event_id TEXT PRIMARY KEY, digest TEXT NOT NULL, phase TEXT NOT NULL, value TEXT NOT NULL);'
            'CREATE TABLE journal (n INTEGER PRIMARY KEY, value TEXT NOT NULL, hash TEXT NOT NULL);')
        state = dict(schema='tfg.adaptation-session/1', session_id=uuid.uuid4().hex, strategy=strategy,
            execution_id=execution_id, version=1, mission='versions/v0001/mission', scenario='versions/v0001/scenario.json',
            manifest_sha256=manifest['manifest_sha256'], scenario_sha256=plans.sha256_file(root / 'versions/v0001/scenario.json'), last_sequence=0, completion={}, preparation='MONITORING',
            execution_authorized=False, commands_sent=0)
        db.execute('INSERT INTO state VALUES (1,?)', (json.dumps(state),)); db.commit(); db.close()
        return cls(root)

    @contextmanager
    def _lock(self):
        with (self.root / '.writer.lock').open('a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    @property
    def state(self):
        return json.loads(self.db.execute('SELECT value FROM state WHERE id=1').fetchone()[0])

    def _state(self, state):
        self.db.execute('UPDATE state SET value=? WHERE id=1', (json.dumps(state),))
        self.db.commit()

    def _note(self, event_id, agent, decision, **detail):
        prior = self.db.execute('SELECT n,hash FROM journal ORDER BY n DESC LIMIT 1').fetchone()
        value = dict(sequence=prior[0] + 1 if prior else 1, previous_hash=prior[1] if prior else None,
            at=datetime.now(timezone.utc).isoformat(), event_id=event_id, agent=agent, decision=decision,
            detail=detail, execution_authorized=False, commands_sent=0)
        self.db.execute('INSERT INTO journal VALUES (?,?,?)', (value['sequence'], json.dumps(value), plans.digest(value)))
        self.db.commit()

    def _verify_journal(self):
        previous = None
        for number, raw, digest in self.db.execute('SELECT n,value,hash FROM journal ORDER BY n'):
            value = json.loads(raw)
            if value['sequence'] != number or value['previous_hash'] != previous or plans.digest(value) != digest:
                raise ValueError('adaptation journal integrity')
            previous = digest

    def export(self):
        self._verify_journal()
        entries = [dict(json.loads(raw), decision_sha256=digest) for raw, digest in self.db.execute('SELECT value,hash FROM journal ORDER BY n')]
        plans.write_json(self.root / 'decisions.json', entries)
        plans.write_json(self.root / 'state.json', self.state)
        return entries

    def _manifest(self, relative):
        mission = self.root / relative
        manifest, errors = plans.check_manifest(mission)
        if errors or not manifest:
            raise ValueError('mission integrity: ' + str(errors))
        proposal = read_json(mission / 'proposal.json')
        if proposal['mission_id'] != manifest['mission_id'] or plans.digest(proposal['plan']) != manifest['proposal_sha256']:
            raise ValueError('proposal/manifest binding')
        return manifest

    def _attempt(self, event_id, phase, value):
        self.db.execute('UPDATE attempts SET phase=?,value=? WHERE event_id=?', (phase, json.dumps({k:v for k,v in value.items() if k != '_started'}), event_id))
        self.db.commit()

    def _finish(self, event_id, value, action, reason, **extra):
        state = self.state
        state['preparation'] = action
        self._state(state)
        self._note(event_id, 'SupervisorAgent', action, reason=reason)
        result = dict(action=action, reason=reason, version=state['version'], manifest_sha256=state['manifest_sha256'],
            source_kind=value['event']['source_kind'], origin_kind=value['event']['origin_kind'],
            execution_authorized=False, commands_sent=0, **extra)
        result['metrics'] = dict(total_s=time.perf_counter() - value['_started'] if '_started' in value else None,
            decisions=self.db.execute('SELECT count(*) FROM journal WHERE json_extract(value,\'$.event_id\')=?', (event_id,)).fetchone()[0],
            replan_attempts=value.get('replan_attempts', 0), model_calls=value.get('model_calls', 0),
            synthetic_calls=value.get('synthetic_calls', 0), inference_attempts=value.get('inference_attempts', 0),
            validation_s=value.get('validation_s', 0), inference_s=value.get('inference_s', 0), tokens=value.get('tokens'),
            invalid_responses=value.get('invalid_responses', 0), provider_errors=value.get('provider_errors', 0),
            active_planning_before_checkpoint_s=value.get('planning_total_s'),
            validity=True if action == 'NEW_VERSION_PENDING_REVIEW' else False if value.get('replan_attempts') else None)
        # Never persist a process-local perf_counter for use after restart.
        value.pop('_started', None)
        value['result'] = result
        self._attempt(event_id, 'DONE', value)
        self.export()
        return result

    def process(self, path, *, now=None, replay_at=None, inference_factory=None, candidate_ground_order=None, interrupt=None):
        with self._lock():
            return self._process(path, now=now, replay_at=replay_at, inference_factory=inference_factory,
                candidate_ground_order=candidate_ground_order, interrupt=interrupt)

    def _process(self, path, *, now, replay_at, inference_factory, candidate_ground_order, interrupt):
        start = time.perf_counter()
        raw = Path(path).read_bytes()
        if len(raw) > 1024 * 1024:
            raise ValueError('bounded observation required')
        def unique(items):
            if len(dict(items)) != len(items):
                raise ValueError('duplicate observation JSON key')
            return dict(items)
        event = ExecutionEvent.model_validate(json.loads(raw, object_pairs_hook=unique))
        if replay_at:
            event = event.model_copy(update=dict(source_kind='REPLAY'))
        if event.source_kind == 'REPLAY' and replay_at is None:
            raise ValueError('explicit replay clock required')
        if event.source_kind == 'REAL' and event.origin_kind != 'REAL_SITL':
            raise ValueError('real source origin mismatch')
        if event.source_kind == 'SYNTHETIC' and event.origin_kind != 'SYNTHETIC':
            raise ValueError('synthetic source cannot claim real origin')
        digest = plans.digest(dict(raw_sha256=plans.sha256_bytes(raw), replay_at=replay_at,
            candidate_ground_order=candidate_ground_order))
        prior = self.db.execute('SELECT digest,phase,value FROM attempts WHERE event_id=?', (event.event_id,)).fetchone()
        if prior:
            if prior[0] != digest:
                raise ValueError('event ID collision')
            if prior[1] != 'DONE':
                raise ValueError('recover unfinished event before processing')
            return json.loads(prior[2])['result']
        if self.db.execute("SELECT 1 FROM attempts WHERE phase!='DONE'").fetchone():
            raise ValueError('pending recovery required')
        state = self.state
        manifest = self._manifest(state['mission'])
        if state.get('scenario_sha256') != plans.sha256_file(self.root / state['scenario']):
            raise ValueError('scenario changed after version checkpoint')
        if (event.mission_id != manifest['mission_id'] or event.manifest_sha256 != manifest['manifest_sha256'] or
            event.execution_id != state['execution_id'] or event.sequence <= state['last_sequence'] or manifest['manifest_sha256'] != state['manifest_sha256']):
            raise ValueError('event mission/execution/version/order binding')
        entries = {v['vehicle_id']: v for v in manifest['vehicles']}
        if len({o.vehicle_id for o in event.observations}) != len(event.observations):
            raise ValueError('duplicate vehicle observation')
        clock = utc(replay_at) if replay_at else (now or datetime.now(timezone.utc))
        for o in event.observations:
            entry = entries.get(o.vehicle_id)
            if not entry or o.task_id != entry['task_id'] or o.plan_sha256 != entry['plan']['sha256']:
                raise ValueError('observation identity/task/plan binding')
            age = (clock - utc(o.observed_at)).total_seconds()
            if not 0 <= age <= 30:
                raise ValueError('observation stale or future')
        value = dict(event=event.model_dump(), input_sha256=plans.sha256_bytes(raw), candidate_ground_order=candidate_ground_order)
        # Input is durably copied before recording PROCESSING; raw source remains unchanged.
        plans.write_once(self.root / 'observations' / (event.event_id + '.json'), raw)
        self.db.execute('INSERT INTO attempts VALUES (?,?,?,?)', (event.event_id, digest, 'PROCESSING', json.dumps(value)))
        self.db.commit()
        value['_started'] = start
        state.update(last_sequence=event.sequence, preparation='PROCESSING')
        self._state(state)
        self._note(event.event_id, 'SupervisorAgent', 'OBSERVATION_RECEIVED', input_sha256=value['input_sha256'], source_kind=event.source_kind)
        if interrupt:
            interrupt('PROCESSING')
        if event.source_kind == 'REAL':
            return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'LIVE_OBSERVER_NOT_ACCREDITED_IN_OFFLINE_MODULE')
        return self._adapt(event, value, manifest, inference_factory, interrupt)

    def _adapt(self, event, value, manifest, inference_factory, interrupt):
        state = self.state
        proposal = read_json(self.root / state['mission'] / 'proposal.json')
        scenario = sc.load_scenario(self.root / state['scenario'])
        supervisor = Supervisor(self.root / state['scenario'], out_root=self.root / 'unused')
        observations = {o.vehicle_id: o for o in event.observations}
        completed = dict(state['completion'])
        for entry in manifest['vehicles']:
            o = observations.get(entry['vehicle_id'])
            if o and entry['task_id'] in completed and o.task_state != 'COMPLETED':
                return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'COMPLETION_STATE_REGRESSION')
            if not o or o.task_state != 'COMPLETED':
                continue
            if entry['role'] != 'drone' or event.origin_kind not in {'SYNTHETIC', 'SIMULATED_ADAPTER'}:
                return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'COMPLETION_REQUIRES_TRUSTED_EVIDENCE_READER')
            assessment = completion.assess_copter_execution((self.root / state['mission'] / entry['plan']['path']).read_bytes(),
                o.completion_result or {}, mission_id=manifest['mission_id'], vehicle_id=entry['vehicle_id'],
                execution_id=event.execution_id, data_kind='SIMULATED_ADAPTER')
            if assessment['status'] != 'CONFIRMED_SIMULATED':
                return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'COMPLETION_NOT_CONFIRMED', assessment=assessment)
            completed[entry['task_id']] = dict(status='COMPLETED', completion_confirmed=True,
                source_kind=event.source_kind, input_sha256=value['input_sha256'], assessment=assessment)
        state['completion'] = completed; self._state(state)
        value['completed_tasks'] = completed
        pending = [v for v in manifest['vehicles'] if v['task_id'] not in completed]
        labels = {o.vehicle_id: classify(o, reserve_percent=supervisor.context.minimum_battery_reserve_percent)
                  for o in event.observations}
        self._note(event.event_id, 'SupervisorAgent', 'EVENT_CLASSIFIED', labels=labels, pending_tasks=[v['task_id'] for v in pending])
        if any('COMMUNICATION_LOST' in v for v in labels.values()):
            return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'COMMUNICATION_LOST_NO_STATE_ASSUMPTIONS')
        if any(o.task_state == 'RUNNING' and labels[o.vehicle_id] for o in event.observations):
            return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'ACTIVE_TASK_SAFETY_EVENT')
        for v in pending:
            if v['role'] != 'rover':
                continue
            required = [d['after'] for d in manifest['dependencies'] if d['task_id'] == v['task_id']]
            dependency = RoverAgent(v['vehicle_id']).check_dependencies(required, completed)
            self._note(event.event_id, 'RoverAgent_' + v['vehicle_id'], dependency['status'], **dependency)
            if any(observations.get(e['vehicle_id']) and observations[e['vehicle_id']].task_state == 'RUNNING'
                   for e in manifest['vehicles'] if e['task_id'] in dependency['missing']):
                return self._finish(event.event_id, value, 'WAIT_FOR_DEPENDENCY', 'PREDECESSOR_NOT_CONFIRMED', dependency=dependency)
        if not any(labels.values()):
            return self._finish(event.event_id, value, 'CONTINUE_MONITORING', 'NO_ADAPTATION_TRIGGER', pending_tasks=[v['task_id'] for v in pending])
        # No mid-air route stitching from a remembered launch position.
        if any(o.task_state in {'RUNNING', 'UNKNOWN'} for o in event.observations):
            return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'ACTIVE_OR_UNKNOWN_TASK_REQUIRES_SAFE_HANDOFF')
        if not pending:
            return self._finish(event.event_id, value, 'CONTINUE_MONITORING', 'NO_PENDING_TASKS_NOT_A_NEW_COMPLETION_CERTIFICATE')
        available = []
        for v in manifest['vehicles']:
            o = observations.get(v['vehicle_id'])
            if not o and v['task_id'] in completed:
                continue
            if not o:
                return self._finish(event.event_id, value, 'STOP_PREPARATION', 'MISSING_OBSERVATION:' + v['vehicle_id'])
            if o.available is False:
                continue
            if o.available is not True or o.link != 'CONNECTED' or o.battery_percent is None:
                return self._finish(event.event_id, value, 'STOP_PREPARATION', 'INCOMPLETE_CAPABILITY_OBSERVATION:' + v['vehicle_id'])
            if not ((o.task_state == 'NOT_STARTED' or o.task_state == 'COMPLETED' and v['task_id'] in completed) and o.on_ground is True and o.armed is False and o.at_declared_start is True):
                return self._finish(event.event_id, value, 'INTERVENTION_REQUIRED', 'SAFE_HANDOFF_NOT_OBSERVED:' + v['vehicle_id'])
            available.append(v)
        air = [p for t in proposal['plan']['aerial_tasks'] if t['task_id'] not in completed for p in t['poi_sequence']]
        old_ground = proposal['plan'].get('ground_task') or {}
        ground = old_ground.get('point_sequence', []) if old_ground.get('task_id') not in completed else []
        if air and not any(v['role'] == 'drone' for v in available) or ground and not any(v['role'] == 'rover' for v in available):
            return self._finish(event.event_id, value, 'REJECT_INFEASIBLE', 'NO_RECEIVING_VEHICLE_FOR_PENDING_OBJECTIVES')
        if ground and value.get('candidate_ground_order') is not None:
            order = value['candidate_ground_order']
            if Counter(order) != Counter(ground):
                return self._finish(event.event_id, value, 'REJECT_ALTERNATIVE', 'PROPOSAL_CHANGED_PENDING_OBJECTIVES')
            limits = scenario.rover_limits.model_copy(update=dict(battery_percent=observations[old_ground['vehicle_id']].battery_percent))
            candidate = RoverAgent(old_ground['vehicle_id']).propose(order, context=supervisor.context, site=supervisor.site,
                fleet=supervisor.fleet, limits=limits, return_to_start=old_ground['return_to_start'])
            self._note(event.event_id, 'RoverAgent_' + old_ground['vehicle_id'], 'ALTERNATIVE_EVALUATED',
                proposal_not_telemetry=order, status=candidate['status'], findings=candidate['findings'])
            if candidate['status'] != 'PROPOSED_PENDING_AUTHORIZATION':
                return self._finish(event.event_id, value, 'REJECT_ALTERNATIVE', 'INDEPENDENT_GROUND_CONSTRAINT_REJECTION')
            ground = order
        path = self.root / 'candidates' / event.event_id
        path.mkdir(parents=True, exist_ok=False)
        data = scenario.model_dump(by_alias=True)
        data['scenario_id'] += '_adapt_' + event.event_id
        data['parcel'].update(aerial_survey_points=air, ground_visit_points=ground)
        for o in observations.values():
            if o.available is not None:
                data['availability_overrides'][o.vehicle_id] = dict(available=o.available, reason='Bound execution observation ' + event.event_id)
        if ground:
            data['rover_limits']['battery_percent'] = observations[old_ground['vehicle_id']].battery_percent
            for field, value_limit in [('max_speed_mps', old_ground['speed_limit_mps']), ('max_leg_length_m', proposal['intent'].get('ground_leg_max_m'))]:
                if value_limit is not None:
                    previous = data['rover_limits'].get(field)
                    data['rover_limits'][field] = min(previous, value_limit) if previous is not None else value_limit
        plans.write_json(path / 'scenario.json', data)
        count = sum(v['role'] == 'drone' for v in available)
        parts = [f'Planifica una inspección de la zona con {count} drones. Divide la zona en {max(1,min(count,len(air)))} sectores aéreos.'] if air else []
        if ground:
            parts.append(f'Un rover visita {len(ground)} puntos terrestres, ' + ('regresa al origen.' if old_ground['return_to_start'] else 'sin volver al origen.'))
        for v in available:
            if v['role'] == 'drone':
                parts.append(f"La batería del {v['vehicle_id']} está al {observations[v['vehicle_id']].battery_percent} %.")
        for field in ('wind_speed_kmh', 'altitude_m'):
            if proposal['intent'].get(field) is not None:
                prefix = 'Viento de' if field == 'wind_speed_kmh' else 'Altura de'
                parts.append(f"{prefix} {proposal['intent'][field]} {'km/h' if field == 'wind_speed_kmh' else 'm'}.")
        text = ' '.join(parts)
        # Only an explicit missing-task condition permits hybrid inference; hard refusals stay closed.
        attempts = ['MODEL'] if state['strategy'] == 'LLM_REPAIR' else ['HEURISTIC']
        final = None
        for index, mode in enumerate(attempts):
            inference = inference_factory() if mode == 'MODEL' and inference_factory else None
            if mode == 'MODEL' and (inference is None or not inference.enabled):
                return self._finish(event.event_id, value, 'STOP_PREPARATION', 'EXPLICIT_MODEL_PROVIDER_REQUIRED')
            planner = Supervisor(path / 'scenario.json', out_root=path / ('attempt_' + str(index)),
                coordination_config=CoordinationConfig(enabled=True, replan=True, max_replans=1, budget_s=60), inference=inference)
            self._note(event.event_id, 'SupervisorAgent', 'PENDING_TASKS_DELEGATED', mode=mode, pending_air=air, pending_ground=ground)
            final = planner.plan(text)
            value['replan_attempts'] = value.get('replan_attempts', 0) + 1
            records = inference.records if inference else []
            for key, amount in dict(model_calls=sum(r.get('data_kind') == 'MODEL_OUTPUT' for r in records),
                synthetic_calls=sum(r.get('data_kind') == 'SYNTHETIC' for r in records), inference_attempts=len(records),
                inference_s=sum(r['duration_s'] for r in records), invalid_responses=sum(r['status'] == 'INVALID_RESPONSE' for r in records),
                provider_errors=sum(r['status'] == 'PROVIDER_ERROR' for r in records),
                validation_s=sum(t['duration_s'] for t in planner.stage_timings if t['stage'] == 'validate')).items():
                value[key] = value.get(key, 0) + amount
            if records:
                value['tokens'] = {k: sum((r.get('usage') or {}).get(k) or 0 for r in records) if all(r.get('usage') for r in records) else None for k in ('prompt_tokens','completion_tokens')}
            p = read_json(Path(final['mission_dir']) / 'proposal.json')
            if (state['strategy'] == 'SELECTIVE_HYBRID' and mode == 'HEURISTIC' and p['status'] == 'PLANNED'
                and ground and not p['plan'].get('ground_task') and inference_factory):
                attempts.append('MODEL')
        if final['status'] != 'PLANNED':
            action = 'REJECT_INFEASIBLE' if final['status'] == 'INFEASIBLE' else 'STOP_PREPARATION'
            return self._finish(event.event_id, value, action, 'SPECIALIST_OR_SUPERVISOR_REFUSAL', reasons=final['reasons'])
        candidate = Path(final['mission_dir'])
        candidate_manifest = self._manifest(str(candidate.relative_to(self.root)))
        self._check_residual(proposal, manifest, completed, read_json(candidate / 'proposal.json'), candidate_manifest, air, ground)
        value.update(candidate_mission=str(candidate.relative_to(self.root)), candidate_scenario=str((path/'scenario.json').relative_to(self.root)),
            old_mission=state['mission'], new_version=state['version']+1)
        value['planning_total_s'] = time.perf_counter() - value['_started']
        value['candidate_manifest_sha256'] = candidate_manifest['manifest_sha256']
        value['candidate_scenario_sha256'] = plans.sha256_file(path / 'scenario.json')
        value['candidate_proposal_sha256'] = plans.sha256_file(candidate / 'proposal.json')
        self._attempt(event.event_id, 'CANDIDATE_READY', value)
        if interrupt:
            interrupt('CANDIDATE_READY')
        return self._commit_candidate(event.event_id, value)

    @staticmethod
    def _check_residual(old_proposal, old_manifest, completed, proposal, manifest, air, ground):
        plan = proposal['plan']
        if (Counter(p for t in plan['aerial_tasks'] for p in t['poi_sequence']) != Counter(air) or
            Counter((plan.get('ground_task') or {}).get('point_sequence', [])) != Counter(ground) or
            proposal['global_validation']['status'] != 'PASS' or any(v['validation'] != 'PASS' for v in manifest['vehicles'])):
            raise ValueError('residual coverage/validation mismatch')
        old_tasks = {t['task_id']: set(t['poi_sequence']) for t in old_proposal['plan']['aerial_tasks']}
        new_tasks = {t['task_id']: set(t['poi_sequence']) for t in plan['aerial_tasks']}
        dependencies = {(d['task_id'], d['after']) for d in manifest['dependencies']}
        for edge in old_manifest['dependencies']:
            if edge['task_id'] in completed or edge['after'] in completed:
                continue
            predecessors = [k for k,v in new_tasks.items() if v & old_tasks.get(edge['after'], set())]
            if edge['task_id'].startswith('GROUND_') and ground:
                task = plan['ground_task']['task_id']
                if not predecessors or any((task,p) not in dependencies for p in predecessors):
                    raise ValueError('pending dependency not preserved')
            else:
                raise ValueError('unsupported pending dependency mapping')

    def _commit_candidate(self, event_id, value):
        old = self._manifest(value['old_mission'])
        new = self._manifest(value['candidate_mission'])
        candidate_file = self.root / value['candidate_mission'] / 'proposal.json'
        p = read_json(candidate_file)
        if (new['manifest_sha256'] != value['candidate_manifest_sha256'] or plans.sha256_file(candidate_file) != value['candidate_proposal_sha256']
            or plans.sha256_file(self.root / value['candidate_scenario']) != value['candidate_scenario_sha256']):
            raise ValueError('checkpointed candidate changed')
        if p['status'] != 'PLANNED' or (p.get('authorization') or {}).get('granted') is not False:
            raise ValueError('candidate is not pending independent review')
        revoked = multi_vehicle.supersede(self.root / 'offline-runs', old, new_manifest=new,
            reason='Observed execution change; offline mission adaptation ' + event_id)
        if revoked['superseded_by_manifest_sha256'] != new['manifest_sha256']:
            raise ValueError('conflicting persistent supersession')
        state = self.state
        state.update(version=value['new_version'], mission=value['candidate_mission'], scenario=value['candidate_scenario'],
            manifest_sha256=new['manifest_sha256'], scenario_sha256=value['candidate_scenario_sha256'], completion={})
        self._state(state)
        plans.write_json_once(self.root / 'versions' / f"v{state['version']:04d}" / 'lineage.json',
            dict(event_id=event_id, previous_manifest_sha256=old['manifest_sha256'], manifest_sha256=new['manifest_sha256'],
                 completed_tasks=value.get('completed_tasks', {}), source_observation_sha256=value['input_sha256'],
                 previous_mission_id=old['mission_id'], mission_id=new['mission_id'],
                 mission=value['candidate_mission'], version=state['version'], execution_authorized=False))
        return self._finish(event_id, value, 'NEW_VERSION_PENDING_REVIEW', 'REVALIDATED_AND_PREVIOUS_MANIFEST_SUPERSEDED',
            previous_manifest_sha256=old['manifest_sha256'], candidate_mission=value['candidate_mission'])

    def recover(self):
        start = time.perf_counter()
        with self._lock():
            results = []
            for event_id, phase, raw in self.db.execute("SELECT event_id,phase,value FROM attempts WHERE phase!='DONE'").fetchall():
                value = json.loads(raw)
                self._note(event_id, 'SupervisorAgent', 'RECOVERY_STARTED', phase=phase)
                if phase == 'CANDIDATE_READY':
                    try:
                        result = self._commit_candidate(event_id, value)
                    except (ValueError, OSError) as error:
                        result = self._finish(event_id, value, 'INTERVENTION_REQUIRED', 'CHECKPOINT_INTEGRITY_FAILURE:' + type(error).__name__)
                else:
                    result = self._finish(event_id, value, 'INTERVENTION_REQUIRED', 'INTERRUPTION_BEFORE_VALIDATED_CANDIDATE')
                results.append(result)
            self.export()
        return dict(results=results, recovery_s=time.perf_counter()-start, execution_authorized=False, commands_sent=0)

    def close(self):
        self.db.close()
