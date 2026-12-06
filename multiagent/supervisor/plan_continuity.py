"""Can the ORIGINAL plan (V1) continue? A read-only assessment of observations, kept apart from the question
"is the new proposal viable?". It changes no authorization and grants nothing.

  A  V1_OBSERVED_SAFE            the proposal may be infeasible, V1 is observed sound -> V1 continues under its own
                                 existing authorization (nothing new is granted)
  B  V1_OPERATIONALLY_INVALID    a current observation shows a V1 vehicle cannot continue safely
  C  V1_STATE_UNKNOWN            some V1 vehicle with work left is not observed well enough to say either

B wins over C, and C over A: evidence of invalidity is never diluted by missing data, and missing data is never read
as safety. The labels are the adaptation engine's own ``classify`` (no second rule set).

The second half is the earlier PROPOSAL (``tfg.plan-hold/0``), kept for its tests. The wired mechanism is
``plan_hold`` (``tfg.plan-hold/1``): persistent, read by check_approval at every start, operator-only, and disabled
until a verifiable operator authentication exists. The observer can only produce a recommendation or a request.
"""
from __future__ import annotations

import hashlib
import json

from multiagent.supervisor import multi_vehicle as mv
from multiagent.supervisor.mission_adaptation import ExecutionEvent, classify

CRITICAL = ("task_state", "link", "available", "battery_percent")
REJECTIONS = {"REJECT_INFEASIBLE", "REJECT_ALTERNATIVE"}

# What exists today to stop V1, and what each covers (checked in tests/test_task_observer.py)
MECHANISMS = {
    "ADMISSION_AT_START": "admission.check refuses a vehicle at start unless a live, current, bound, disarmed, ready "
                          "SITL observation exists: covers COMMUNICATION_LOST / VEHICLE_UNAVAILABLE / identity for "
                          "tasks NOT yet started. Does not check battery reserve or mission validity.",
    "DEPENDENCY_RELEASE": "run_mission releases a dependent task only after its predecessor COMPLETED "
                          "(ROVER_NOT_RELEASED): covers dependents of a failed or unconfirmed predecessor.",
    "AUTOPILOT_FAILSAFES": "ArduPilot GCS/battery failsafes act on a vehicle in flight; unchanged and not driven "
                           "by the supervisor.",
    "SUPERSESSION": "check_approval refuses MANIFEST_SUPERSEDED approvals, but only once a successor version exists.",
    "ENGINE_INTERVENTION": "MissionAdaptation answers INTERVENTION_REQUIRED for a safety event on a RUNNING task and "
                           "for any REAL-labelled input; it records, it does not stop anything.",
}
GAP = ("Without a successor version, only an ACTIVE tfg.plan-hold/1 (mission_control.authorization.plan_hold) makes "
       "check_approval refuse new starts of V1 (PLAN_ON_HOLD). Creating one needs a verifiable operator authentication, "
       "which does not exist yet: until then a B case can only be REQUESTED and stays INTERVENTION_REQUIRED, with the "
       "existing admission and dependency controls as the only blocks.")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def assess_v1(event: dict, manifest: dict, *, reserve_percent: float, completed: set | frozenset = frozenset(),
              proposal_result: dict | None = None) -> dict:
    ev = ExecutionEvent.model_validate(event)
    if (ev.mission_id, ev.manifest_sha256) != (manifest["mission_id"], manifest["manifest_sha256"]):
        raise ValueError("EVENT_NOT_ABOUT_THIS_V1")
    obs = {o.vehicle_id: o for o in ev.observations}
    vehicles = {}
    for v in manifest["vehicles"]:
        vid = v["vehicle_id"]
        if v["task_id"] in completed:
            vehicles[vid] = {"status": "DONE", "task_id": v["task_id"]}
            continue
        o = obs.get(vid)
        if o is None:
            vehicles[vid] = {"status": "UNKNOWN", "task_id": v["task_id"], "missing": ["observation"]}
            continue
        labels = classify(o, reserve_percent=reserve_percent)
        missing = [k for k in CRITICAL if getattr(o, k) in (None, "UNKNOWN")]
        vehicles[vid] = {"status": "INVALID" if labels else "UNKNOWN" if missing else "SAFE", "task_id": v["task_id"],
                         "task_state": o.task_state, "labels": labels, "missing": missing, "observed_at": o.observed_at}
    statuses = {x["status"] for x in vehicles.values()}
    if "INVALID" in statuses:
        case, v1, response = "B", "V1_OPERATIONALLY_INVALID", "DO_NOT_CONTINUE_V1_PENDING_OPERATOR_DECISION"
    elif "UNKNOWN" in statuses:
        case, v1, response = "C", "V1_STATE_UNKNOWN", "INTERVENTION_REQUIRED"
    else:
        case, v1, response = "A", "V1_OBSERVED_SAFE", "CONTINUE_V1_UNDER_ITS_EXISTING_AUTHORIZATION"
    proposal = (proposal_result or {}).get("action")
    labels = {l for x in vehicles.values() for l in x.get("labels", [])}
    not_started = {vid for vid, x in vehicles.items() if x.get("task_state") == "NOT_STARTED"}
    covered = []
    if labels & {"COMMUNICATION_LOST", "VEHICLE_UNAVAILABLE"} and not_started & {vid for vid, x in vehicles.items() if x.get("labels")}:
        covered.append("ADMISSION_AT_START")
    if any(d["after"] in {vehicles[v]["task_id"] for v in vehicles if vehicles[v]["status"] != "DONE"}
           for d in manifest.get("dependencies", [])):
        covered.append("DEPENDENCY_RELEASE")
    if any(x.get("task_state") == "RUNNING" and x.get("labels") for x in vehicles.values()):
        covered += ["AUTOPILOT_FAILSAFES", "ENGINE_INTERVENTION"]
    return {"schema": "tfg.v1-continuity/1", "case": case, "v1": v1, "required_response": response,
            "proposal_action": proposal, "proposal_rejected": proposal in REJECTIONS, "vehicles": vehicles,
            "event_id": ev.event_id, "source_kind": ev.source_kind, "origin_kind": ev.origin_kind,
            "mechanisms_that_apply": covered, "gap": GAP if case == "B" else None,
            "authorization_changed": False, "execution_authorized": False, "commands_sent": 0}


def v1_approvals_still_accepted(approvals: dict, manifest: dict, *, execution_id: str, runs_root=None, now=None,
                                backend: str = "SIMULATED_ADAPTER") -> dict:
    """What check_approval answers TODAY for each V1 approval (read-only; shows the gap rather than closing it)."""
    sup = mv.superseded(runs_root, manifest) if runs_root else None
    return {v["vehicle_id"]: mv.check_approval(approvals.get(v["vehicle_id"]), mission_id=manifest["mission_id"],
                                               vehicle_id=v["vehicle_id"], plan_sha256=v["plan"]["sha256"],
                                               execution_id=execution_id, manifest=manifest, now=now, backend=backend,
                                               superseded=sup) for v in manifest["vehicles"]}


# ------------------------------------------------------------------------------ PROPOSAL: tfg.plan-hold/0
HOLD_SCHEMA = "tfg.plan-hold/0"
HOLD_EFFECT = "BLOCK_NEW_STARTS_OF_THIS_MANIFEST"
NOT_OPERATORS = ("observer", "agent", "supervisor", "droneagent", "roveragent", "engine", "adapter", "llm", "model")


def recommend_hold(assessment: dict) -> dict | None:
    """All the observer side may produce: a recommendation with no effect, for an operator to read."""
    if assessment["case"] not in ("B", "C"):
        return None
    return {"kind": "HOLD_RECOMMENDATION", "effective": False, "for_schema": HOLD_SCHEMA, "case": assessment["case"],
            "assessment_sha256": _sha(assessment), "requires": "an operator-issued tfg.plan-hold/0 record",
            "execution_authorized": False, "commands_sent": 0}


def make_hold(manifest: dict, *, execution_id: str, assessment: dict, operator_id: str, issued_at: str,
              evidence_event_ids: list[str]) -> dict:
    body = {"schema": HOLD_SCHEMA, "mission_id": manifest["mission_id"], "manifest_sha256": manifest["manifest_sha256"],
            "execution_id": execution_id, "effect": HOLD_EFFECT, "case": assessment["case"],
            "assessment_sha256": _sha(assessment), "evidence_event_ids": list(evidence_event_ids),
            "issued_by": {"role": "OPERATOR", "operator_id": operator_id}, "issued_at": issued_at}
    return body | {"hold_id": _sha(body)}


def validate_hold(hold: dict, *, manifest: dict, execution_id: str, assessment: dict, evidence: list[dict]) -> list[str]:
    """[] only for an operator-issued hold of THIS manifest and execution, grounded on a B or C assessment whose
    evidence records are given and bound to the same identities. A hold restricts; it never authorizes or releases."""
    if not isinstance(hold, dict) or hold.get("schema") != HOLD_SCHEMA:
        return ["NOT_A_HOLD_RECORD"]
    e = []
    body = {k: v for k, v in hold.items() if k != "hold_id"}
    if hold.get("hold_id") != _sha(body):
        e.append("HOLD_TAMPERED")
    allowed = {"schema", "mission_id", "manifest_sha256", "execution_id", "effect", "case", "assessment_sha256",
               "evidence_event_ids", "issued_by", "issued_at"}
    if set(body) - allowed:
        e.append(f"FIELDS_NOT_ALLOWED_IN_A_HOLD {sorted(set(body) - allowed)}")
    if hold.get("effect") != HOLD_EFFECT:
        e.append("HOLD_EFFECT_IS_ONLY_BLOCKING")
    who = hold.get("issued_by") or {}
    oid = str(who.get("operator_id") or "").lower()
    if who.get("role") != "OPERATOR" or not oid or any(oid.startswith(x) or x in oid.replace("_", "") for x in NOT_OPERATORS):
        e.append("ISSUER_IS_NOT_AN_OPERATOR")
    if (hold.get("mission_id"), hold.get("manifest_sha256"), hold.get("execution_id")) != \
            (manifest["mission_id"], manifest["manifest_sha256"], execution_id):
        e.append("HOLD_NOT_FOR_THIS_MANIFEST_OR_EXECUTION")
    if assessment.get("case") not in ("B", "C") or hold.get("case") != assessment.get("case"):
        e.append("NO_GROUNDS: the assessment is not B or C")
    if hold.get("assessment_sha256") != _sha(assessment):
        e.append("ASSESSMENT_MISMATCH")
    ids = {r.get("event_id") for r in evidence}
    if not hold.get("evidence_event_ids") or set(hold["evidence_event_ids"]) - ids:
        e.append("EVIDENCE_NOT_PROVIDED")
    for r in evidence:
        if (r.get("mission_id"), r.get("execution_id"), r.get("manifest_sha256")) != \
                (manifest["mission_id"], execution_id, manifest["manifest_sha256"]):
            e.append(f"EVIDENCE_FROM_ANOTHER_MISSION {r.get('event_id')}")
    return e


def check_with_hold(approval_errors: list[str], hold_errors: list[str] | None) -> list[str]:
    """What the PROPOSED wiring would add in front of check_approval: a valid hold refuses; nothing else changes and
    an invalid hold is ignored (it cannot widen anything either)."""
    return (["PLAN_ON_HOLD"] if hold_errors == [] else []) + approval_errors
