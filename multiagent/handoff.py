"""Hand-off of an ADMITTED observation (multiagent.observation_contract) to a rover: rover selection, ground-route
check, navigation PROPOSAL and an authorization REQUEST. Planning only: nothing here grants authority or moves a vehicle.

Every step is a capability-gated call (multiagent.capabilities) by the role that owns it:
  supervisor   select_rover, check_dependency, request_authorization
  rover_agent  validate_ground_target (the real multiagent rover tool), propose_navigation
Outcomes: PROPOSED_PENDING_AUTHORIZATION, or REJECTED with OBSERVATION_NOT_ADMITTED, NO_MATCHED_POINT,
NO_ROVER_IN_ATTEMPT, ROVER_UNAVAILABLE, TARGET_NOT_REACHABLE, NO_DRONE_TASK_AT_TARGET, CAPABILITY_DENIED:<reason>.
"""
from __future__ import annotations

import hashlib
import json

from multiagent.capabilities import ALLOW, CapabilityGate, Session, gated_tool_runner


def _rejected(reasons, **extra):
    return {"status": "REJECTED", "reasons": reasons, "authorization": {"required": True, "granted": False},
            "executable_now": False, **extra}


def plan_handoff(admission, *, site, context, fleet, attempt_vehicles, aerial_tasks: list[dict],
                 gate: CapabilityGate, supervisor: Session, rover_agent: Session, availability: dict | None = None) -> dict:
    """``aerial_tasks``: [{task_id, vehicle_id, poi_sequence}] already proposed; ``availability``: rover_id -> bool
    reported after planning (overrides the declared profile)."""
    from mission_control.planning.agents.tools import rover_tools
    if admission.status != "ACCEPTED":
        return _rejected(["OBSERVATION_NOT_ADMITTED"] + list(admission.reasons))
    target = admission.target
    point = target.get("matched_point")
    if point is None:
        return _rejected(["NO_MATCHED_POINT"])
    d = gate.check(supervisor, "select_rover", {"target_point": point}, claimed_role="supervisor")
    if d.verdict != ALLOW:
        return _rejected([f"CAPABILITY_DENIED:{d.reason}"])
    availability = availability or {}
    in_attempt = [r for r in context.rovers if r.vehicle_id in attempt_vehicles]
    if not in_attempt:
        return _rejected(["NO_ROVER_IN_ATTEMPT"])
    ready = [r for r in in_attempt if availability.get(r.vehicle_id, r.available)]
    if not ready:
        return _rejected([f"ROVER_UNAVAILABLE: {[r.vehicle_id for r in in_attempt]}"])
    rover = ready[0]
    tools = rover_tools(site=site, context=context, fleet=fleet, rover_id=rover.vehicle_id,
                        aerial_points=sorted({p for t in aerial_tasks for p in t["poi_sequence"]}))
    runner = gated_tool_runner(gate, rover_agent, "rover_agent", tools)
    route = runner.call("validate_ground_target", {"target_point": point})
    if route["status"] != "OK" or route["output"].get("status") != "PASS":
        return _rejected([f"TARGET_NOT_REACHABLE: {route['status']} {route['output']}"[:300]], rover_id=rover.vehicle_id)
    visitor = next((t for t in aerial_tasks if point in t["poi_sequence"]), None)
    dep = gate.check(supervisor, "check_dependency", {"point": point, "aerial_points": [p for t in aerial_tasks
                                                                                        for p in t["poi_sequence"]]})
    if dep.verdict != ALLOW:
        return _rejected([f"CAPABILITY_DENIED:{dep.reason}"])
    if visitor is None:
        return _rejected([f"NO_DRONE_TASK_AT_TARGET: {point}"], rover_id=rover.vehicle_id)
    nav_args = {"rover_id": rover.vehicle_id, "target_point": point, "after_task": visitor["task_id"]}
    nav = gate.check(rover_agent, "propose_navigation", nav_args, claimed_role="rover_agent")
    if nav.verdict != ALLOW:
        return _rejected([f"CAPABILITY_DENIED:{nav.reason}"], rover_id=rover.vehicle_id)
    p = site.point(point)
    proposal = {"kind": "ROVER_NAVIGATION_TARGET", "rover_id": rover.vehicle_id, "target_point": point,
                "frame": site.local_frame.frame_id, "target_x_m": p.x_m, "target_y_m": p.y_m,
                "observed_x_m": target["x_m"], "observed_y_m": target["y_m"], "color": target["color"],
                "observation_id": admission.observation_id, "after_task": visitor["task_id"],
                "condition": "POI_REACHED", "start_point": route["output"].get("start_point"),
                "speed_and_timeout_from": "human authorization, never an agent",
                "blocked_by": ["AUTHORIZATION_NOT_GRANTED", "LOCALIZATION_NOT_ACCREDITED",
                               "SITE_FRAME_TO_ROVER_ODOMETRY_NOT_ACCREDITED"]}
    sha = hashlib.sha256(json.dumps(proposal, sort_keys=True).encode()).hexdigest()
    req = gate.check(supervisor, "request_authorization", {"proposal_sha256": sha, "scope": "rover navigation"})
    if req.verdict != ALLOW:
        return _rejected([f"CAPABILITY_DENIED:{req.reason}"], rover_id=rover.vehicle_id)
    return {"status": "PROPOSED_PENDING_AUTHORIZATION", "reasons": [], "proposal": proposal, "proposal_sha256": sha,
            "authorization": {"required": True, "granted": False, "requested": True,
                              "how": "a human authorization bound to proposal_sha256; never granted here"},
            "executable_now": False, "rover_id": rover.vehicle_id}
