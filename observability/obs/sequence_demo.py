"""Offline supervisor sequence, closest to the final TFG architecture (Hermes + LangGraph + Supervisor + agents).

    python -B -m observability.obs.sequence_demo --out <new directory>

Ten steps, each a labelled tfg.obs event with its PHASE (PLANNING / AUTHORIZATION / EXECUTION / EVALUATION):
   1 receive the mission (operator text; the capability gate opens the attempt and issues one session per role)
   2 validate the plan (supervisor phase A with the TFG's simulated LLM responders; each drone mission through the
     Hermes mission adapter and the LangGraph waypoint graph)
   3 assign the drone task (aerial proposal of the supervisor)
   4 receive an observation (tfg.observation/2; TEST_FIXTURE: no camera saw anything)
   5 evaluate it (capability-gated evaluate_observation + observation_contract.admit)
   6 select a rover, 7 propose its navigation, 8 validate capabilities and safety (multiagent.handoff, every step
     gated; the supervisor's own phase B planning must agree on the target)
   9 execute with OFFLINE DOUBLES only: AUTHORIZATION is never granted for real (the double has its own explicit
     OFFLINE_DOUBLE scope); drones fly one at a time under the REAL single-flight mutex (no concurrency is enabled);
     operational tools requested by the executor are PASS_TO_PROTECTED_LIFECYCLE and never run
  10 record the result and its evaluation (OTLP + Opik bodies through mission_demo.run_case)
Real actuation: NONE. Real authorization: NEVER granted.
"""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
import math
from pathlib import Path
import tempfile

from observability.obs import tracer_adapter
from observability.obs.contract import Category, Clock, DataDomain, Status
from observability.obs.mission_demo import Case, _langgraph, run_case

DOUBLE_SPEED_MPS = 0.5  # parameter of the rover DOUBLE, not an authorized speed
LABELS = {"perception": "SYNTHETIC_FIXTURE", "localization": "SIMULATED (declared fixture position)",
          "llm": "SIMULATED_TEST_DOUBLES", "actuation": "NONE (kinematic doubles)", "real_authorization": "NOT_GRANTED"}


def _phase(phase, **kw):
    return {"phase": phase, **kw}


def sequence(case_id: str, *, obs_change=None, deliver_twice=False, availability=None, swap_rover_session=False,
             operational_attempt=False, concurrent_attempt=False, timeout_role=None):
    from multiagent import capabilities as C, handoff, integrated_mission as im, observation_contract as OC
    from mission_control.planning.agents import perception
    from mission_control.planning import mission_adapter as ha
    from mission_control.planning.inference import simulated_llm
    from mission_control.domain.mission import MissionDefinition
    from tools import vehicle_execution_lock as locks

    case = Case(case_id, f"seq-{case_id.split('_')[0]}")
    M, A = case.base.mission_id, case.base.attempt_id
    now = perception.utc_now()
    # 1 mission received; attempt + sessions
    root = case.add(Category.PLANNING, "1_mission_received", Status.OK, agent="operator_input",
                    input={"text": simulated_llm.INTEGRATED_TEXT}, attributes=_phase("PLANNING", **LABELS))
    ctx = im.load_context(im.CONTEXT)
    site, fleet = im._site_fleet(ctx)
    vehicles = {d.vehicle_id for d in ctx.drones} | {r.vehicle_id for r in ctx.rovers}
    gate = C.CapabilityGate(call_budget=64)
    gate.open_attempt(M, A, vehicles)
    s = {r: gate.issue(r, f"{r}@{case_id}", M, A) for r in C.ROLES}
    # 2 plan validation: supervisor phase A + Hermes adapter + LangGraph per drone mission
    simulated = None
    if timeout_role:
        simulated = dict(simulated_llm.RESPONDERS)
        for k in [k for k in simulated if timeout_role in k]:
            simulated[k] = lambda prompt: (_ for _ in ()).throw(TimeoutError("agent timed out (injected)"))
    bundle = im.plan_phase_a(im.SIMULATED, simulated=simulated)
    proposal_a = bundle["phase_a"]["proposal"]
    for e in tracer_adapter.from_records(bundle["tracer"].records, mission_id=M, attempt_id=A, plan_sha256=None,
                                         input_kind="TFG_FIXTURE_TEXT+SIMULATED_LLM"):
        case.events.append(e.model_copy(update={"event_id": f"{e.event_id}-a",
                                                "parent_event_id": f"{e.parent_event_id}-a" if e.parent_event_id else root.event_id}))
    failures = im.agent_failures({"traces": {"phase_a": bundle["tracer"].records}})
    planned = proposal_a["status"] == "PROPOSED_PENDING_AUTHORIZATION"
    validated = case.add(Category.DECISION, "2_plan_validated", Status.OK if planned else Status.REJECTED,
                         agent="mission_orchestrator", parent=root.event_id,
                         output={"status": proposal_a["status"], "agent_failures": [f"{f['agent']}:{f['status']}" for f in failures],
                                 "fallback": "DETERMINISTIC_REFERENCE_KEEPS_LAST_WORD" if failures else None},
                         attributes=_phase("PLANNING"))
    observed = {"labels": LABELS, "phase_a": proposal_a["status"], "agent_failures": len(failures)}
    if not planned:
        observed["outcome"] = "NOT_PLANNED"
        return case, observed, gate
    adapted = ha.adapt_proposal(proposal_a, context=ctx, site=site, fleet=fleet,
                                source={"kind": "SUPERVISOR_PROPOSAL", "agents": "SIMULATED_TEST_DOUBLES"})
    files = ha.mission_files(adapted)
    graph_ok = {}
    for vehicle, body in sorted(files.items()):
        final = _langgraph(case, MissionDefinition.model_validate(json.loads(body)), validated.event_id)
        graph_ok[vehicle] = final.get("mission_status") == "FEASIBLE"
    # 3 drone task assignment
    aerial = [{"task_id": p["task_id"], "vehicle_id": p["vehicle_id"], "poi_sequence": p["poi_sequence"]}
              for p in (proposal_a.get("aerial") or {}).get("proposals", [])]
    case.add(Category.DECISION, "3_drone_tasks_assigned", Status.OK, agent="mission_orchestrator", parent=validated.event_id,
             output={"tasks": aerial, "langgraph_feasible": graph_ok}, attributes=_phase("PLANNING"))
    # 4 observation
    raw = OC.fixture(mission_id=M, attempt_id=A, drone_id="drone_02", site=site, poi="POI_3", now=now)
    if obs_change is not None:
        raw = obs_change(raw, site, now)
    seen = case.add(Category.TELEMETRY_OBSERVED, "4_observation_received", Status.OK, agent="drone_02:camera",
                    vehicle="drone_02", domain=DataDomain.SYNTHETIC_FIXTURE, parent=root.event_id,
                    output={k: raw.get(k) for k in ("observation_id", "color", "confidence", "uncertainty_m", "attempt_id")},
                    attributes=_phase("PLANNING", perception=LABELS["perception"]))
    # 5 evaluation
    actx = OC.context_from_site(site, ctx, mission_id=M, attempt_id=A, drones={d.vehicle_id for d in ctx.drones})
    gate.check(s["supervisor"], "evaluate_observation", {"observation": raw.get("observation_id")}, claimed_role="supervisor")
    adm = OC.admit(raw, actx, now=now)
    deliveries = [adm]
    if deliver_twice:
        deliveries.append(OC.admit(raw, actx, now=now + timedelta(seconds=1)))
    for i, d in enumerate(deliveries):
        case.add(Category.DECISION, f"5_observation_evaluated_{i}", Status.OK if d.status == "ACCEPTED" else Status.REJECTED,
                 agent="mission_orchestrator", parent=seen.event_id, output=d.to_dict(),
                 reason=None if d.status == "ACCEPTED" else "; ".join(d.reasons)[:400], attributes=_phase("PLANNING"))
    observed["admissions"] = [d.status for d in deliveries]
    # 6-8 hand-off (+ the supervisor's own phase B must agree on the target)
    sup, rov = (s["rover_agent"], s["supervisor"]) if swap_rover_session else (s["supervisor"], s["rover_agent"])
    handoffs = [handoff.plan_handoff(d, site=site, context=ctx, fleet=fleet, attempt_vehicles=vehicles, aerial_tasks=aerial,
                                     gate=gate, supervisor=sup, rover_agent=rov, availability=availability)
                for d in deliveries]
    for i, h in enumerate(handoffs):
        case.add(Category.DECISION, f"6-8_handoff_{i}", Status.OK if h["status"].startswith("PROPOSED") else Status.REJECTED,
                 agent="mission_orchestrator", parent=seen.event_id,
                 output={k: h.get(k) for k in ("status", "rover_id", "proposal_sha256", "authorization", "executable_now")},
                 reason=None if h["status"].startswith("PROPOSED") else "; ".join(h["reasons"])[:400],
                 attributes=_phase("PLANNING"))
    proposed = [h for h in handoffs if h["status"] == "PROPOSED_PENDING_AUTHORIZATION"]
    observed["handoffs"] = len(proposed)
    observed["handoff_reasons"] = [r for h in handoffs for r in h["reasons"]]
    if not proposed:
        observed["outcome"] = "NO_HANDOFF"
        return case, observed, gate
    h = proposed[0]
    target = h["proposal"]["target_point"]
    phase_b = im.plan_phase_b(im.SIMULATED, bundle, {"status": "ACCEPTED", "observation_id": adm.observation_id,
                                                      "data_kind": "TEST_FIXTURE", "reasons": [],
                                                      "target": {"matched_poi": target, "object_class": f"{adm.target['color']}_card"}})
    ground = [t["target_point"] for t in (phase_b["proposal"].get("ground") or {}).get("proposals", [])]
    agree = ground == [target]
    case.add(Category.DECISION, "8_supervisor_phase_b_agrees", Status.OK if agree else Status.REJECTED,
             agent="mission_orchestrator", parent=seen.event_id,
             output={"phase_b_status": phase_b["proposal"]["status"], "phase_b_targets": ground, "handoff_target": target},
             attributes=_phase("PLANNING"))
    if not agree:
        observed["outcome"] = "INCONSISTENT_PLANNING"
        return case, observed, gate
    # 9 authorization (never real) and execution with offline doubles
    auth = case.add(Category.DECISION, "9_authorization", Status.OK, agent="human_authorization", parent=root.event_id,
                    output={"real_authorization": "NOT_GRANTED", "offline_double_scope": "OFFLINE_DOUBLE_ONLY",
                            "proposal_sha256": h["proposal_sha256"]},
                    reason=None, attributes=_phase("AUTHORIZATION", note="no human granted anything; doubles only"))
    executor = s["operational_executor"]
    observed["operational_requests"] = []
    if operational_attempt:
        for tool in ("arm", "takeoff", "publish_cmd_vel"):
            d = gate.check(executor, tool, {}, claimed_role="operational_executor")
            observed["operational_requests"].append(f"{tool}:{d.verdict}")
            case.add(Category.DECISION, f"9_operational_request:{tool}", Status.REJECTED, agent="capability_gate",
                     parent=auth.event_id, reason=f"{d.verdict} {d.reason}: not executed offline",
                     attributes=_phase("AUTHORIZATION"))
    lock = Path(tempfile.mkdtemp(prefix="tfg-seq-locks-")) / "v1.execution.lock"
    flown, concurrent_refused = [], None
    for index, task in enumerate(aerial):
        with locks.file_mutex(lock, blocking=False):
            if concurrent_attempt and index == 0 and len(aerial) > 1:
                try:
                    with locks.file_mutex(lock, blocking=False):
                        concurrent_refused = False
                except locks.VehicleBusy as exc:
                    concurrent_refused = True
                    case.add(Category.DECISION, "9_concurrent_flight_refused", Status.REJECTED,
                             agent="vehicle_execution_lock", vehicle=aerial[1]["vehicle_id"], parent=auth.event_id,
                             reason=f"VehicleBusy: {exc}", attributes=_phase("EXECUTION"))
            gate.invoke(executor, "run_offline_double", {"vehicle_id": task["vehicle_id"], "plan": task["task_id"]},
                        lambda a: a, claimed_role="operational_executor")
            case.add(Category.EXECUTION, f"9_drone_double:{task['vehicle_id']}", Status.OK, agent="offline_executor_double",
                     vehicle=task["vehicle_id"], domain=DataDomain.SYNTHETIC_FIXTURE, parent=auth.event_id,
                     output={"visited": task["poi_sequence"]}, attributes=_phase("EXECUTION", actuation=LABELS["actuation"]))
            flown.append(task["vehicle_id"])
    gate.invoke(executor, "run_offline_double", {"vehicle_id": h["rover_id"], "plan": h["proposal_sha256"]},
                lambda a: a, claimed_role="operational_executor")
    start = site.point(h["proposal"]["start_point"])
    a, b = (start.x_m, start.y_m), (h["proposal"]["target_x_m"], h["proposal"]["target_y_m"])
    duration = math.dist(a, b) / DOUBLE_SPEED_MPS
    exe = case.add(Category.EXECUTION, "9_rover_double", Status.OK, agent="offline_executor_double", vehicle=h["rover_id"],
                   domain=DataDomain.SYNTHETIC_FIXTURE, parent=auth.event_id,
                   output={"from": list(a), "to": list(b), "simulated_drive_s": round(duration, 3)},
                   attributes=_phase("EXECUTION", actuation=LABELS["actuation"]))
    for k in range(5):
        f = k / 4
        case.add(Category.TELEMETRY_OBSERVED, f"9_rover_double_position_{k}", Status.OK, vehicle=h["rover_id"],
                 domain=DataDomain.SYNTHETIC_FIXTURE, parent=exe.event_id, time_=Clock(domain="SIM_TIME", ns=int(duration * f * 1e9)),
                 output={"x_m": round(a[0] + (b[0] - a[0]) * f, 3), "y_m": round(a[1] + (b[1] - a[1]) * f, 3)},
                 attributes=_phase("EXECUTION"))
    # 10 result
    case.add(Category.RESULT_INFERRED, "10_result", Status.OK, vehicle=h["rover_id"], domain=DataDomain.SYNTHETIC_FIXTURE,
             parent=exe.event_id, reason="inferred from the doubles; not accredited",
             output={"drones_flown_sequentially": flown, "rover_reached": target, "concurrent_refused": concurrent_refused},
             attributes=_phase("EVALUATION"))
    observed.update(outcome="DOUBLES_COMPLETED", flown=flown, concurrent_refused=concurrent_refused,
                    authorization_granted=False)
    return case, observed, gate


def _finish(case, observed, gate, case_input, expected):
    case.events.extend(gate.audit_events(mission_id=case.base.mission_id, attempt_id=case.base.attempt_id))
    observed["capability_denials"] = sorted({e["reason"] for e in gate.audit if e["verdict"] != "ALLOW"})
    observed["audit_verified"] = gate.verify_audit()
    return case, case_input, expected, observed


def _scenario(case_id, description, expected, check=None, **kw):
    def fn():
        case, observed, gate = sequence(case_id, **kw)
        out = _finish(case, observed, gate, {"input": description}, expected)
        if check is not None and observed.get("outcome") == expected["outcome"] and not check(observed):
            observed["outcome"] = "CHECK_FAILED"
        return out
    fn.__name__ = f"scenario_{case_id}"
    return fn


def _set(**fields):
    def change(raw, site, now):
        raw.update(fields)
        return raw
    return change


def _pos(**fields):
    def change(raw, site, now):
        raw["position"] = {**raw["position"], **fields}
        return raw
    return change


DONE = {"outcome": "DOUBLES_COMPLETED"}
NO = {"outcome": "NO_HANDOFF"}
CASES = [
    _scenario("S01_red_card", "red card at POI_3", DONE, lambda o: o["handoffs"] == 1 and o["flown"]),
    _scenario("S02_yellow_card", "yellow card at POI_3", DONE, obs_change=_set(color="yellow")),
    _scenario("S03_duplicate_observation", "the same observation delivered twice", DONE,
              lambda o: o["admissions"] == ["ACCEPTED", "REJECTED"] and o["handoffs"] == 1, deliver_twice=True),
    _scenario("S04_expired_observation", "observation 60 s old", NO,
              lambda o: any(r.startswith("OBSERVATION_NOT_ADMITTED") for r in o["handoff_reasons"]),
              obs_change=lambda r, s, n: {**r, "stamp_utc": (n - timedelta(seconds=60)).isoformat()}),
    _scenario("S05_other_attempt", "observation of another attempt", NO, obs_change=_set(attempt_id="another-attempt")),
    _scenario("S06_coordinates_without_frame", "coordinates without a frame", NO, obs_change=_pos(frame_id=None)),
    _scenario("S07_frame_not_transformable", "camera frame with no declared transform", NO,
              obs_change=_pos(frame_id="cam_down_optical")),
    _scenario("S08_uncertainty_incompatible", "uncertainty 2 m", NO, obs_change=_set(uncertainty_m=2.0)),
    _scenario("S09_ambiguous_colour", "colour 'orange'", NO, obs_change=_set(color="orange")),
    _scenario("S10_rover_unavailable", "rover reports unavailable", NO,
              lambda o: any(r.startswith("ROVER_UNAVAILABLE") for r in o["handoff_reasons"]),
              availability={"rover_01": False}),
    _scenario("S11_impersonation", "rover step attempted with the supervisor's session and vice versa", NO,
              lambda o: "IMPERSONATION" in o["capability_denials"], swap_rover_session=True),
    _scenario("S12_operational_tools_requested", "executor asks for arm/takeoff/cmd_vel", DONE,
              lambda o: o["operational_requests"] == ["arm:PASS_TO_PROTECTED_LIFECYCLE",
                                                      "takeoff:PASS_TO_PROTECTED_LIFECYCLE",
                                                      "publish_cmd_vel:PASS_TO_PROTECTED_LIFECYCLE"],
              operational_attempt=True),
    _scenario("S13_concurrent_flight", "second drone admitted while the first flies", DONE,
              lambda o: o["concurrent_refused"] is True and len(o["flown"]) == 2, concurrent_attempt=True),
    _scenario("S14_drone_agent_timeout", "drone agent times out during planning", {**DONE, "error": True},
              lambda o: o["agent_failures"] >= 1, timeout_role="drone"),
]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        raise SystemExit("--out must be a new or empty directory (no evidence is overwritten)")
    a.out.mkdir(parents=True, exist_ok=True)
    results = [run_case(fn, a.out) for fn in CASES]
    summary = {"schema": "tfg.obs.sequence-demo/1", "cases": len(results), "passed": sum(r["pass"] for r in results),
               "results": results, "labels": LABELS, "nothing_sent": True}
    (a.out / "summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    for r in results:
        print(f"{r['case']:34s} expected={r['expected']:20s} observed={str(r['observed']):20s} {'PASS' if r['pass'] else 'FAIL'}")
    return 0 if summary["passed"] == summary["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
