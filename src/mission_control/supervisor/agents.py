"""Specialised agents the supervisor delegates to, and the sector decomposition.

DroneAgent (one per ArduCopter: DroneAgent_drone_01, DroneAgent_drone_02): evaluates ONE sector for ITS drone with
the existing Drone Agent code (mission_control.planning.agents.drone.plan_aerial restricted to that drone): site rules, altitude,
distance, speed, battery against the declared consumption model, wind against the declared limit, and the strict
ArduCopter .plan (TAKEOFF, waypoints, return + LAND). It returns a proposal or a structured refusal.

RoverAgent (one per ArduRover): plans the multi-point ground route (mission_control.planning.agents.rover_route), never with
aerial commands.

Sectors: the parcel's DECLARED survey points are split into k contiguous groups along the site x axis (then y), with
balanced sizes. Deterministic; it never adds a point.
"""
from __future__ import annotations
import copy

from mission_control.planning.agents.messages import AerialObjective
from mission_control.planning.agents.drone import plan_aerial
from mission_control.multiagent.integrated_mission import pinned_allocator
from mission_control.planning.agents.rover_route import plan_rover_route
from mission_control.supervisor.agent_exchange import SpecialistMemory, digest


def split_sectors(site, points: list[str], k: int) -> list[dict]:
    if k < 1:
        raise ValueError("at least one sector")
    ordered = sorted(points, key=lambda p: (site.point(p).x_m, site.point(p).y_m, p))
    sectors, start = [], 0
    for i in range(k):
        size = len(ordered) // k + (1 if i < len(ordered) % k else 0)
        sectors.append({"sector_id": f"SECTOR_{chr(ord('A') + i)}", "points": ordered[start:start + size]})
        start += size
    return [s for s in sectors if s["points"]]


def _objectives(points: list[str]) -> list[AerialObjective]:
    return [AerialObjective(objective_id=f"A_{p}", point_id=p) for p in points]


class DroneAgent(SpecialistMemory):
    def __init__(self, vehicle_id: str, *, inference=None):
        super().__init__(vehicle_id, 'DroneAgent')
        self.inference = inference

    def handle_task(self, task, *, exchange, **inputs):
        """Evaluate this vehicle, retain its task, and independently recommend a conservative alternative."""
        payload=task['payload']
        if any(payload['input_fingerprints'][k]!=digest(inputs[k].model_dump())for k in ('context','site','fleet')):
            raise ValueError('DELEGATED_INPUT_BINDING')
        profile=next(d for d in inputs['context'].drones if d.vehicle_id==self.vehicle_id)
        if (payload['profile']!=profile.model_dump() or payload['altitude_m']!=inputs['altitude_m']
            or payload['wind_speed_kmh']!=inputs['wind_speed_kmh']
            or payload['battery_percent']!=inputs['battery_percent'].get(self.vehicle_id,profile.battery_percent)):
            raise ValueError('DELEGATED_AERIAL_CONSTRAINT_BINDING')
        if not self.receive(task):return copy.deepcopy(self.responses[task['message_id']])
        exchange.check_budget()
        sector = copy.deepcopy(task['payload']['sector'])
        model_suggestion = None
        if self.inference and self.inference.enabled:
            model_suggestion = self.inference.propose(self.name, task['task_id'], dict(points=sector['points'],
                phase='AERIAL_TASK_INTERPRETATION', constraints=payload['profile'],
                point_coordinates={p:[inputs['site'].point(p).x_m,inputs['site'].point(p).y_m] for p in sector['points']}),
                vehicle_id=self.vehicle_id, revision=task['revision'], exchange=exchange, reply_to=task['message_id'])
            if model_suggestion.action in {'CLARIFY', 'REJECT', 'REASSIGN'}:
                raise ValueError('MODEL_AERIAL_PROPOSAL_REQUIRES_NEW_ASSIGNMENT_OR_CLARIFICATION')
            if model_suggestion.action == 'REORDER':
                sector['points'] = model_suggestion.point_sequence
        with exchange.tracer.span(self.name, 'tool', 'specialist:aerial_feasibility',
                inputs={'vehicle_id': self.vehicle_id, 'task_id': task['task_id'],
                        'input_sha256': digest(task['payload'])}) as span:
            result = self.propose(sector, **inputs)
            exchange.tracer.output(span, result)
        exchange.check_budget()
        self.proposed(task, result)
        proposal = exchange.reply(task, self, 'PLAN_PROPOSAL', result)
        if result['status']=='FEASIBLE' and task['payload'].get('available_drones',0)<task['payload'].get('sector_count',0):
            exchange.reply(task,self,'REPLAN_PROPOSAL',dict(action='REASSIGN_SECTOR',sector=task['payload']['sector'],
                           reason='MORE_SECTORS_THAN_AVAILABLE_VEHICLES',limits_changed=False,objectives_removed=False))
        if result['status'] != 'FEASIBLE':
            # Reassignment preserves every objective. The receiving vehicle must independently validate it.
            reasons = ' '.join(result['reasons']).upper()
            action = 'REQUEST_CLARIFICATION' if any(k in reasons for k in ('UNKNOWN', 'ALTITUDE', 'NOT_DECLARED')) else 'REASSIGN_SECTOR'
            exchange.reply(task, self, 'CLARIFICATION_REQUEST' if action=='REQUEST_CLARIFICATION' else 'REPLAN_PROPOSAL',
                           dict(action=action, sector=task['payload']['sector'], exclude_vehicle=self.vehicle_id,
                                reasons=result['reasons'], limits_changed=False, objectives_removed=False))
        self.responses[task['message_id']]=copy.deepcopy((result,proposal))
        return result, proposal

    def propose(self, sector: dict, *, context, site, fleet, wind_speed_kmh: float, battery_percent: dict,
                altitude_m: float | None, tracer=None) -> dict:
        """One sector for this drone only. Returns {agent, vehicle_id, sector_id, status, proposal | reasons}."""
        objectives = _objectives(sector["points"])
        allocator = pinned_allocator({self.vehicle_id: [o.objective_id for o in objectives]})
        battery = {k: v for k, v in battery_percent.items() if k == self.vehicle_id}
        result, artifacts = plan_aerial(objectives, context=context, site=site, fleet=fleet,
                                        wind_speed_kmh=wind_speed_kmh, battery_percent=battery, altitude_m=altitude_m,
                                        requested_drones=[self.vehicle_id], tracer=None, allocator=allocator)
        d = result.dump()
        proposal = next((p for p in d["proposals"] if p["vehicle_id"] == self.vehicle_id), None)
        covered = set(proposal["objective_ids"]) if proposal else set()
        ok = proposal is not None and covered == {o.objective_id for o in objectives} and \
            proposal["deterministic_validation"]["mission_status"] == "FEASIBLE"
        reasons = [r for i in d["incompatible"] for r in i["reasons"]] + list(d["clarifications"])
        check = (d["evidence"].get("model_proposal_check") or {})
        reasons += [str(v) for v in check.get("violations") or []]
        out = {"agent": self.name, "vehicle_id": self.vehicle_id, "sector_id": sector["sector_id"],
               "points": list(sector["points"]), "status": "FEASIBLE" if ok else "INFEASIBLE",
               "reasons": [] if ok else (reasons or ["NO_FEASIBLE_ROUTE"]),
               "flight_minutes": proposal["flight_minutes"] if proposal else None,
               "length_m": proposal["length_m"] if proposal else None,
               "mission_sha256": proposal["mission_sha256"] if proposal else None,
               "checks": proposal["deterministic_validation"] if proposal else None}
        if tracer is not None:
            tracer.validation(self.name, f"sector:{sector['sector_id']}", out["status"],
                              {"points": sector["points"], "reasons": out["reasons"][:5],
                               "flight_minutes": out["flight_minutes"]})
        return out


class RoverAgent(SpecialistMemory):
    def __init__(self, vehicle_id: str, *, inference=None):
        super().__init__(vehicle_id, 'RoverAgent')
        self.inference = inference

    def check_dependencies(self, required, observed):
        """A plan is allowed to depend on a future event; execution remains blocked until it is evidenced."""
        missing = [v for v in required if not (observed.get(v, {}).get('completion_confirmed') is True
                   and observed[v].get('status')=='COMPLETED')]
        return dict(status='WAITING_FOR_EXECUTION_DEPENDENCIES' if missing else 'DEPENDENCIES_OBSERVED',
                    missing=missing, execution_authorized=False)

    def handle_task(self, task, *, exchange, **inputs):
        payload=task['payload']
        if (any(payload['input_fingerprints'][k]!=digest(inputs[k].model_dump())for k in ('context','site','fleet'))
            or payload['limits']!=inputs['limits'].model_dump()or payload['return_to_start']!=inputs['return_to_start']):
            raise ValueError('DELEGATED_GROUND_CONSTRAINT_BINDING')
        if not self.receive(task):return copy.deepcopy(self.responses[task['message_id']])
        exchange.check_budget()
        if self.inference and self.inference.enabled:
            interpretation = self.inference.propose(self.name, task['task_id'], dict(points=payload['points'],
                phase='GROUND_TASK_INTERPRETATION', limits=payload['limits'], dependencies=payload.get('dependencies', []),
                instruction='KEEP the delegated order for the first validation. A separate revision is required to apply an alternative.'),
                vehicle_id=self.vehicle_id, revision=task['revision'], exchange=exchange, reply_to=task['message_id'])
            if interpretation.action not in {'KEEP', 'REORDER'}:
                raise ValueError('MODEL_GROUND_TASK_REQUIRES_CLARIFICATION')
            # Alternatives at intake are proposals only; the first validation preserves the delegated task.
        dependency=self.check_dependencies(payload.get('dependencies', []), payload.get('observed', {}))
        self.tasks[task['task_id']]['dependency']=dependency
        exchange.reply(task,self,'INDIVIDUAL_STATE',dependency)
        with exchange.tracer.span(self.name, 'tool', 'specialist:ground_feasibility',
                inputs={'vehicle_id':self.vehicle_id,'task_id':task['task_id'],'input_sha256':digest(payload)}) as span:
            route=self.propose(payload['points'],ordering=payload['ordering'],**inputs)
            exchange.tracer.output(span,route)
        exchange.check_budget()
        self.proposed(task,route)
        proposal=exchange.reply(task,self,'PLAN_PROPOSAL',route)
        geometric={f['kind'] for f in route['findings']} & {'ROUTE_NOT_FEASIBLE','LEG_TOO_LONG','ROUTE_TOO_LONG','BATTERY_INSUFFICIENT'}
        if route['status']=='INFEASIBLE' and geometric and payload['ordering']=='AS_GIVEN' and not payload['fixed_order']:
            if self.inference and self.inference.enabled:
                if not self.inference.config.generative_replanning:
                    return route, proposal
                suggestion = self.inference.propose(self.name, task['task_id'], dict(points=payload['points'],
                    phase='GROUND_REPLAN_AFTER_VALIDATION_FAILURE', failed_constraints=route['findings'],
                    limits=payload['limits'], start=[inputs['site'].point(route['start_point']).x_m,inputs['site'].point(route['start_point']).y_m],
                    point_coordinates={p:[inputs['site'].point(p).x_m,inputs['site'].point(p).y_m] for p in payload['points']}),
                    vehicle_id=self.vehicle_id, revision=task['revision'], exchange=exchange, reply_to=task['message_id'])
                if suggestion.action != 'REORDER':
                    exchange.reply(task,self,'CLARIFICATION_REQUEST',dict(reason='MODEL_DID_NOT_PROPOSE_GROUND_ALTERNATIVE'))
                    return route,proposal
                alternative = self.propose(suggestion.point_sequence, ordering='AS_GIVEN', **inputs)
                exchange.reply(task,self,'REPLAN_PROPOSAL',dict(action='REORDER_GROUND_ROUTE',ordering='AS_GIVEN',
                    model_points=suggestion.point_sequence, candidate=alternative,candidate_sha256=digest(alternative),
                    model_call_id=self.inference.records[-1]['call_id'],
                    limits_changed=False,objectives_removed=False,original_findings=route['findings'],
                    proposal_source='MODEL_OUTPUT_REVALIDATED' if self.inference.records[-1].get('data_kind')=='MODEL_OUTPUT' else 'SYNTHETIC_MODEL_FIXTURE_REVALIDATED'))
                self.responses[task['message_id']] = copy.deepcopy((route,proposal))
                return route,proposal
            # The specialist evaluates its alternative, rather than leaving the choice to a central script.
            with exchange.tracer.span(self.name,'tool','specialist:alternative_ground_order',
                    inputs={'vehicle_id':self.vehicle_id,'task_id':task['task_id']}) as span:
                alternative=self.propose(payload['points'],ordering='MIN_MAX_LEG',**inputs)
                exchange.tracer.output(span,alternative)
            exchange.check_budget()
            exchange.reply(task,self,'REPLAN_PROPOSAL',dict(action='REORDER_GROUND_ROUTE',ordering='MIN_MAX_LEG',
                           candidate=alternative,candidate_sha256=digest(alternative),limits_changed=False,
                           objectives_removed=False,original_findings=route['findings']))
        elif route['status'] in {'NEEDS_CLARIFICATION','PENDING_PARAMETERS'}:
            exchange.reply(task,self,'CLARIFICATION_REQUEST',dict(findings=route['findings']))
        self.responses[task['message_id']]=copy.deepcopy((route,proposal))
        return route,proposal

    def propose(self, points: list[str], *, context, site, fleet, limits, return_to_start: bool,
                ordering: str = "AS_GIVEN", tracer=None) -> dict:
        route = plan_rover_route(site=site, fleet=fleet, context=context, limits=limits, rover_id=self.vehicle_id,
                                 points=points, return_to_start=return_to_start, ordering=ordering, tracer=tracer)
        route["agent"] = self.name
        if tracer is not None:
            tracer.validation(self.name, f"ground_route:{ordering}", route["status"],
                              {"sequence": route.get("point_sequence"), "length_m": route.get("length_m"),
                               "findings": route["findings"][:5]})
        return route


def joint_aerial_plan(assignment: dict[str, list[str]], *, context, site, fleet, wind_speed_kmh: float,
                      battery_percent: dict, altitude_m: float | None, tracer=None):
    """The supervisor's joint check of the accepted sector assignment: same plan_aerial, all drones together, so
    the existing deconfliction (start delays / alternatives) applies. Returns (dumped result, artifacts, objectives)."""
    objectives = [o for points in assignment.values() for o in _objectives(points)]
    allocator = pinned_allocator({v: [f"A_{p}" for p in pts] for v, pts in assignment.items()})
    result, artifacts = plan_aerial(objectives, context=context, site=site, fleet=fleet, wind_speed_kmh=wind_speed_kmh,
                                    battery_percent=battery_percent, altitude_m=altitude_m,
                                    requested_drones=sorted(assignment), tracer=tracer, allocator=allocator)
    return result.dump(), artifacts, objectives
