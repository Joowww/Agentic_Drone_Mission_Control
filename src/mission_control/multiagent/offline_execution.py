"""Execution fixture for existing validated proposals; no controller, network or process access.

This is a deterministic logical mission, not a flight or a vehicle simulator. Approval
applies only to this in-memory fixture. Operational authorization remains unchanged.
"""
from __future__ import annotations

import copy
import math

from mission_control.domain.scenario_template import ScenarioTemplate
from mission_control.planning import mission_adapter as hermes_mission_adapter
from mission_control.persistence.artifact_store import fingerprint
from mission_control.planning.scenario_instance import coordination_checks
from mission_control.safety.site_validation import validate_ground_route

LABEL = "OFFLINE_EXECUTOR_TEST_DOUBLE"


class OfflineExecution:
    """One mission attempt with a cached terminal result and task-scoped fixture approval.

    The input is copied, revalidated and sealed. No operational adapter can be supplied.
    Failures/timeouts are injected outcomes, never evidence about a running vehicle.
    """

    def __init__(self, proposal: dict, *, context, site, fleet, attempt_id: str):
        if not isinstance(attempt_id, str) or not attempt_id.strip():
            raise ValueError("attempt_id is required")
        self._proposal = copy.deepcopy(proposal)
        self._context, self._site, self._fleet = context, site, fleet
        self._attempt = attempt_id
        self._seal = fingerprint(self._proposal)
        self._report = None
        self._effects = []
        self._events = []

    def _event(self, task_id, state, **details):
        self._events.append({"sequence": len(self._events), "mission_id": self._proposal.get("mission_id"),
                             "attempt_id": self._attempt, "task_id": task_id, "state": state,
                             "source": LABEL, **details})

    def _validate(self):
        p = self._proposal
        if p.get("status") != "PROPOSED_PENDING_AUTHORIZATION":
            raise ValueError(f"PROPOSAL_NOT_COMPLETE: {p.get('status')}")
        if not p.get("mission_id") or fingerprint(p) != self._seal:
            raise ValueError("MISSION_ID_MISSING_OR_PLAN_CHANGED")
        if p.get("movement_authorized") or p.get("authorization", {}).get("granted"):
            raise ValueError("OPERATIONAL_AUTHORITY_NOT_ACCEPTED_BY_FIXTURE")
        template = ScenarioTemplate.model_validate(p["template"])
        air, ground = template.aerial_tasks, template.ground_tasks
        if not air or not ground:
            raise ValueError("AIR_AND_GROUND_TASKS_REQUIRED")
        order = template.execution_order
        tasks = {t.task_id: t for t in [*air, *ground]}
        if len(tasks) != len(air) + len(ground) or len(set(order)) != len(order) or set(order) != set(tasks):
            raise ValueError("INVALID_TASK_IDENTITIES_OR_ORDER")
        if {(t["task_id"], t["vehicle_id"]) for t in p["tasks"]} != {
                (t.task_id, t.vehicle_id) for t in tasks.values()} or len(p["tasks"]) != len(tasks):
            raise ValueError("TASK_ASSIGNMENT_MISMATCH")
        for dep in template.dependencies:
            if dep.task_id not in tasks or dep.after not in tasks or order.index(dep.after) >= order.index(dep.task_id):
                raise ValueError("DEPENDENCY_MISSING_OR_OUT_OF_ORDER")
            if dep.condition == "POI_REACHED" and dep.point not in getattr(tasks[dep.after], "poi_sequence", []):
                raise ValueError("DEPENDENCY_POINT_NOT_VISITED")
        # The minimum demo is sequential: every ground task waits for every flight to close.
        for g in ground:
            if any(order.index(a.task_id) >= order.index(g.task_id) for a in air):
                raise ValueError("GROUND_BEFORE_FLIGHT_CLOSURE")
            for a in air:
                if not any(d.task_id == g.task_id and d.after == a.task_id for d in template.dependencies):
                    raise ValueError("GROUND_DEPENDENCY_MISSING")
        if coordination_checks(template, self._fleet)["status"] != "PASS":
            raise ValueError("COORDINATION_REJECTED")
        adapted = hermes_mission_adapter.adapt_proposal(p, context=self._context, site=self._site,
                                                       fleet=self._fleet, source={"kind": LABEL})
        if adapted["status"] != "PLANNING_VALID":
            raise ValueError(f"HERMES_REJECTED: {adapted['findings']}")
        air_records = {d["task_id"]: d for d in adapted["drones"]}
        proposed_air = {t["task_id"]: t for t in p["aerial"]["proposals"]}
        if set(air_records) != {a.task_id for a in air}:
            raise ValueError("AIR_TASK_SET_MISMATCH")
        for a in air:
            declared = proposed_air[a.task_id]
            if any(declared.get(k) != getattr(a, k) for k in ("vehicle_id", "takeoff_point", "poi_sequence")):
                raise ValueError("AIR_PLAN_MISMATCH")
            if air_records[a.task_id]["altitude_m"] != [a.altitude_m]:
                raise ValueError("AIR_ALTITUDE_MISMATCH")
        from mission_control.planning.agents.messages import parse_brief
        from mission_control.planning.agents.rover import plan_ground
        brief = parse_brief(p["brief"])
        ground_check = plan_ground(brief.ground_objectives, context=self._context, site=self._site,
                                  fleet=self._fleet, rover_id=brief.rover)
        if ground_check.status != "PROPOSED_PENDING_AUTHORIZATION":
            raise ValueError("ROVER_AGENT_REVALIDATION_REJECTED")
        proposed_ground = {t["task_id"]: t for t in p["ground"]["proposals"]}
        if ground_check.proposals != p["ground"]["proposals"]:
            raise ValueError("ROVER_AGENT_REVALIDATION_MISMATCH")
        for g in ground:
            declared = proposed_ground.get(g.task_id, {})
            if any(declared.get(k) != getattr(g, k) for k in ("vehicle_id", "start_point", "target_point")):
                raise ValueError("GROUND_PLAN_MISMATCH")
            checked = validate_ground_route(self._site, g.start_point, g.target_point,
                                            self._context.planning_margin_m, self._fleet.vehicle(g.vehicle_id))
            if checked["status"] != "PASS":
                raise ValueError("GROUND_ROUTE_REJECTED")
        return template, tasks

    def approval_scope(self):
        """An exact fixture scope; never accepted by an operational executor."""
        return {"kind": LABEL, "mission_id": self._proposal.get("mission_id"), "attempt_id": self._attempt,
                "plan_sha256": self._seal}

    def run(self, *, approval: dict | None = None, outcomes: dict | None = None, cancel_before: str | None = None):
        """Resume after fixture approval; terminal calls return the same report without new effects.

        ``outcomes`` maps task IDs to FAILED or TIMEOUT for deterministic fault tests.
        Cancellation is cooperative between fixture steps, not a physical stop facility.
        """
        if self._report is not None:
            return copy.deepcopy(self._report)
        try:
            template, tasks = self._validate()
        except (ValueError, KeyError, TypeError) as exc:
            return self._finish("REJECTED", {}, str(exc))
        states = {t: "PENDING_AUTHORIZATION" for t in tasks}
        if approval != self.approval_scope():
            return self._snapshot("PENDING_AUTHORIZATION", states, "FIXTURE_APPROVAL_REQUIRED")
        outcomes = outcomes or {}
        if set(outcomes) - tasks.keys() or any(v not in ("FAILED", "TIMEOUT") for v in outcomes.values()):
            return self._finish("REJECTED", states, "INVALID_INJECTED_OUTCOME")
        if cancel_before is not None and cancel_before not in tasks:
            return self._finish("REJECTED", states, "INVALID_CANCELLATION_TARGET")
        results = {}
        for tid in template.execution_order:
            task = tasks[tid]
            if tid == cancel_before:
                for pending in states:
                    if states[pending] != "COMPLETED":
                        states[pending] = "CANCELLED"
                        self._event(pending, "CANCELLED")
                return self._finish("CANCELLED", states, "FIXTURE_CANCELLED", results)
            if any(states[d.after] != "COMPLETED" for d in template.dependencies if d.task_id == tid):
                return self._finish("FAILED", states, "DEPENDENCY_NOT_COMPLETED", results)
            for state in ("VALIDATING", "APPROVED", "RUNNING"):
                states[tid] = state
                self._event(tid, state)
            if tid in outcomes:
                states[tid] = "FAILED"
                self._event(tid, "FAILED", error=outcomes[tid])
                for pending in states:
                    if states[pending] == "PENDING_AUTHORIZATION":
                        states[pending] = "CANCELLED"
                        self._event(pending, "CANCELLED", error="DEPENDENCY_FAILED")
                return self._finish("FAILED", states, outcomes[tid], results)
            result = self._execute_fixture(task)
            self._effects.append(tid)
            results[tid] = result
            states[tid] = "COMPLETED"
            self._event(tid, "COMPLETED", evidence_sha256=fingerprint(result))
        return self._finish("COMPLETED_OFFLINE", states, None, results)

    def _execute_fixture(self, task):
        """Compute traceable fixture samples from validated points, with final standstill."""
        airborne = hasattr(task, "poi_sequence")
        names = ([task.takeoff_point, *task.poi_sequence, task.takeoff_point] if airborne
                 else [task.start_point, task.target_point])
        samples = []
        for name in names:
            point = self._site.point(name)
            samples.append({"point_id": name, "x_m": point.x_m, "y_m": point.y_m,
                            "frame": self._site.local_frame.frame_id, "source": LABEL})
        distance = sum(math.hypot(b["x_m"] - a["x_m"], b["y_m"] - a["y_m"])
                       for a, b in zip(samples, samples[1:]))
        return {"mission_id": self._proposal["mission_id"], "attempt_id": self._attempt,
                "task_id": task.task_id, "vehicle_id": task.vehicle_id,
                "agent": "drone_swarm_agent" if airborne else "rover_agent", "source": LABEL,
                "samples": samples, "planned_distance_m": distance,
                "points_reached": task.poi_sequence if airborne else [task.target_point],
                "stopped": True, "physical_effect": False,
                "note": "Computed test samples, not telemetry or measured displacement"}

    def _snapshot(self, status, states, error, results=None):
        return {"schema": "tfg.multiagent.offline-execution/1", **self.approval_scope(), "status": status,
                "tasks": dict(states), "results": copy.deepcopy(results or {}), "error": error,
                "events": copy.deepcopy(self._events), "fixture_executions": list(self._effects),
                "commands_sent": 0, "vehicles_contacted": 0, "movement_authorized": False,
                "operational_authorization": "NOT_GRANTED"}

    def _finish(self, status, states, error, results=None):
        self._report = self._snapshot(status, states, error, results)
        return copy.deepcopy(self._report)
