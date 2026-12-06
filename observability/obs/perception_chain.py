"""Offline multi-agent chain, card -> rover, instrumented with tfg.obs.event/1 -> OTLP/JSON + Opik evaluation (local).

    python -B -m observability.obs.perception_chain --out <new directory>

Chain of every case (each step is a separate, labelled event):
  1. perception      the drone's camera reports a red/yellow card            SYNTHETIC: perception.fixture_observation
  2. validation      perception gate (class, confidence, age, geometry)       real TFG code
  3. attribution     observer drone + camera + this mission/attempt           real code + the tfg.obs ledger identity
  4. position        point in the site frame, uncertainty, matched POI        SIMULATED localization (fixture pose)
  5. supervisor      integrated_mission.run: coordinator + phase B            real TFG code, LLMs = test doubles
  6. rover task      the ground task and its dry-run hand-off                 real code; never executable here
  7. executor        a kinematic rover DOUBLE drives to the target            SYNTHETIC: no ROS, no vehicle
  8. result          inferred from the double, never accredited               RESULT_INFERRED
  9. telemetry       the double's positions in SIM_TIME                       SYNTHETIC
 10. traces/eval     OTLP + Opik bodies, written locally; nothing is sent

Real actuation in every case: NONE. Human authorization in every case: NOT GRANTED (the real hand-off stays
``executable_now: false``); the double only shows what an executor would be asked to do.

Adversarial cases: duplicate observation, coordinates that resolve to no declared point, an uncertain position,
a late executor result, an event from a different mission/rover, and an unavailable rover.
"""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
import math
from pathlib import Path

from observability.obs import tracer_adapter
from observability.obs.contract import Category, Clock, DataDomain, Status, event_id_for
from observability.obs.mission_demo import Case, run_case

ROVER = "rover_01"
DRONE = "drone_02"
POI = "POI_3"
DOUBLE_SPEED_MPS = 0.5  # parameter of the DOUBLE, not an authorized speed (that comes from a human authorization)
LABELS = {"perception": "SYNTHETIC_FIXTURE (no camera, no detector)",
          "localization": "SIMULATED (fixture camera pose + declared stereo depth)",
          "actuation": "NONE (kinematic double, no ROS, no vehicle)",
          "authorization": "NOT_GRANTED"}


def _context():
    from multiagent import integrated_mission as im
    from mission_control.planning.agents import perception
    ctx = im.load_context(im.CONTEXT)
    site, fleet = im._site_fleet(ctx)
    return im, perception, ctx, site, fleet


def _status_of(outcome: str) -> Status:
    if outcome.startswith("APPLIED") and "REFUSED" not in outcome:
        return Status.OK
    if outcome in ("DUPLICATE",):
        return Status.OK  # idempotent: recorded, applied once
    return Status.REJECTED


def chain(case_id: str, *, observation_change=None, timeline_change=None):
    """Runs the chain; returns (case, observed, handles) where handles lets a case add late/foreign events."""
    im, perception, ctx, site, fleet = _context()
    case = Case(case_id, f"chain-{case_id.split('_')[0]}")
    now = perception.utc_now()
    root = case.add(Category.PLANNING, "natural_language_input", Status.OK, agent="operator_input",
                    input={"text": im.simulated_llm.INTEGRATED_TEXT},
                    attributes={"input_kind": "TFG_FIXTURE_TEXT", "llm": "SIMULATED_TEST_DOUBLES", **LABELS})
    obs = perception.fixture_observation(site=site, drone=DRONE, poi=POI, now=now)
    if observation_change is not None:
        obs = observation_change(obs, site, now)
    det = obs.get("detection") or {}
    # 1. perception (synthetic)
    seen = case.add(Category.TELEMETRY_OBSERVED, "perception_observation", Status.OK, agent=f"{DRONE}:camera",
                    vehicle=DRONE, domain=DataDomain.SYNTHETIC_FIXTURE, parent=root.event_id,
                    output={"observation_id": obs.get("observation_id"), "object_class": det.get("object_class"),
                            "confidence": det.get("confidence"), "target_id": det.get("target_id")},
                    attributes={"perception": LABELS["perception"], "source_kind": (obs.get("source") or {}).get("kind")})
    timeline = im.fixture_timeline(obs, now)
    if timeline_change is not None:
        timeline = timeline_change(timeline, obs, now)
    # 2-6. supervisor + coordinator + phase B (real code; nothing executed)
    result = im.run(im.SIMULATED, observation=obs, now=now, events=timeline)
    for phase in ("phase_a", "phase_b"):  # the supervisor's and agents' own spans (real code, test-double LLMs)
        evs = tracer_adapter.from_records(result["traces"].get(phase) or [], mission_id=case.base.mission_id,
                                          attempt_id=case.base.attempt_id, plan_sha256=None,
                                          input_kind="TFG_FIXTURE_TEXT+SIMULATED_LLM")
        case.events.extend(e.model_copy(update={"event_id": f"{e.event_id}-{phase}",
                                                "parent_event_id": (f"{e.parent_event_id}-{phase}" if e.parent_event_id
                                                                    else root.event_id)}) for e in evs)
    gate = result["observation_gate"]
    target = gate.get("target") or {}
    case.add(Category.DECISION, "observation_validation", Status.OK if gate["status"] == "ACCEPTED" else Status.REJECTED,
             agent="perception_gate", parent=seen.event_id,
             output={"status": gate["status"], "data_kind": gate.get("data_kind")},
             reason=None if gate["status"] == "ACCEPTED" else "; ".join(gate.get("reasons") or [])[:300])
    observer = obs.get("observer") or {}
    case.add(Category.DECISION, "observation_attribution", Status.OK if observer.get("vehicle_id") == DRONE else Status.REJECTED,
             agent="mission_orchestrator", parent=seen.event_id,
             output={"observer_vehicle": observer.get("vehicle_id"), "camera": observer.get("camera_id"),
                     "mission_id": case.base.mission_id, "attempt_id": case.base.attempt_id,
                     "waiting_ground_objectives": [g["objective_id"] for g in result["phase_a"]["pending_ground"]]})
    if target:
        case.add(Category.DECISION, "target_position", Status.OK, agent="perception_gate", parent=seen.event_id,
                 output={"frame": target.get("map_frame"), "x_m": target.get("x_m"), "y_m": target.get("y_m"),
                         "sigma_m": target.get("sigma_m"), "matched_poi": target.get("matched_poi"),
                         "point_from": target.get("point_from")},
                 attributes={"localization": LABELS["localization"]})
    for i, entry in enumerate((result.get("coordination") or {}).get("log", [])):
        ev = entry["event"]
        case.add(Category.DECISION, f"coordinator:{ev.get('type')}:{i}", _status_of(entry["outcome"]),
                 agent="mission_coordinator", parent=root.event_id,
                 output={"outcome": entry["outcome"], "mission_state": entry["mission"], "ground": entry["ground"]},
                 reason=entry.get("reason"))
    final = result.get("final") or {}
    rover_tasks = [t for t in (final.get("ground") or {}).get("proposals", []) if result["status"] ==
                   "PROPOSED_PENDING_AUTHORIZATION"]
    supervisor = case.add(Category.DECISION, "supervisor_decision",
                          Status.OK if result["status"] == "PROPOSED_PENDING_AUTHORIZATION" else Status.REJECTED,
                          agent="mission_orchestrator", parent=root.event_id,
                          output={"status": result["status"], "rover_tasks": len(rover_tasks),
                                  "authorization": final.get("authorization"), "commands_sent": final.get("commands_sent")},
                          reason=None if result["status"] == "PROPOSED_PENDING_AUTHORIZATION" else result["status"])
    observed = {"status": result["status"], "gate": gate["status"], "rover_tasks": len(rover_tasks),
                "authorization_granted": (final.get("authorization") or {}).get("granted"),
                "commands_sent": final.get("commands_sent"),
                "coordinator": [e["outcome"] for e in (result.get("coordination") or {}).get("log", [])],
                "labels": LABELS}
    handles = {"case": case, "root": root}
    if not rover_tasks:
        return case, observed, handles
    task = rover_tasks[0]
    handoff = next(h for h in result["handoff_dry_run"] if h["adapter"] == "ROVER_NAVIGATION_TARGET")
    assert handoff["executable_now"] is False and "AUTHORIZATION_NOT_GRANTED" in handoff["blocked_by"]
    planned = case.add(Category.PLANNING, "rover_task", Status.OK, agent="rover_agent", vehicle=ROVER,
                       parent=supervisor.event_id,
                       output={"task_id": task["task_id"], "target_point": task["target_point"],
                               "after_aerial_point": task["after_aerial_point"], "state": task["state"],
                               "handoff_blocked_by": handoff["blocked_by"], "executable_now": handoff["executable_now"]})
    # 7-9. kinematic DOUBLE, SIM_TIME telemetry, inferred result
    start = site.point("ROVER_START")
    goal = handoff["navigation_plan"]
    a, b = (start.x_m, start.y_m), (goal["target_x_m"], goal["target_y_m"])
    dist = math.dist(a, b)
    duration = dist / DOUBLE_SPEED_MPS
    exe = case.add(Category.EXECUTION, "rover_executor_double", Status.OK, agent="offline_executor_double",
                   vehicle=ROVER, domain=DataDomain.SYNTHETIC_FIXTURE, parent=planned.event_id,
                   input={"from": list(a), "to": list(b), "double_speed_mps": DOUBLE_SPEED_MPS},
                   output={"simulated_drive_s": round(duration, 3), "distance_m": round(dist, 3)},
                   attributes={"actuation": LABELS["actuation"], "authorization": LABELS["authorization"],
                               "double": "straight line, constant speed, no controller: NOT a drive"})
    for k in range(5):
        f = k / 4
        case.add(Category.TELEMETRY_OBSERVED, f"rover_double_position_{k}", Status.OK, vehicle=ROVER,
                 domain=DataDomain.SYNTHETIC_FIXTURE, parent=exe.event_id,
                 time_=Clock(domain="SIM_TIME", ns=int(duration * f * 1e9)),
                 output={"x_m": round(a[0] + (b[0] - a[0]) * f, 3), "y_m": round(a[1] + (b[1] - a[1]) * f, 3)})
    res = case.add(Category.RESULT_INFERRED, "rover_result", Status.OK, vehicle=ROVER,
                   domain=DataDomain.SYNTHETIC_FIXTURE, parent=exe.event_id,
                   output={"reached_point": task["target_point"], "final_error_m": 0.0,
                           "final_error_kind": "BY_CONSTRUCTION_OF_THE_DOUBLE (not a measurement)"},
                   reason="inferred from the kinematic double; not accredited")
    observed["executor"] = "DOUBLE_COMPLETED"
    handles.update(executor=exe, result=res, rover_task=planned)
    return case, observed, handles


def _foreign_result(handles, mission_id="chain-OTHER-mission"):
    res = handles["result"]
    ident = res.identity.model_copy(update={"mission_id": mission_id})
    return res.model_copy(update={"event_id": event_id_for(res.event_id, "foreign"), "identity": ident})


def _late_result(handles, after_s=5.0):
    res = handles["result"]
    late_at = max(e.time.utc for e in handles["case"].events if e.time.domain == "HOST_UTC") + timedelta(seconds=after_s)
    return res.model_copy(update={"event_id": event_id_for(res.event_id, "late"), "time": Clock(domain="HOST_UTC", utc=late_at),
                                  "reason": "a second executor report arriving after the attempt closed"})


# ------------------------------------------------------------------ cases (expectations fixed before running)

def case_k_red_card_to_rover():
    case, r, _ = chain("K_red_card_to_rover")
    return case, {"input": "red card at POI_3 (fixture)"}, {"outcome": "ROVER_TASK_DOUBLE_COMPLETED"}, \
        {"outcome": "ROVER_TASK_DOUBLE_COMPLETED" if r.get("executor") == "DOUBLE_COMPLETED" and r["rover_tasks"] == 1
         and r["authorization_granted"] is False else r["status"], **r}


def case_k1_yellow_card_to_rover():
    def yellow(o, site, now):
        o["detection"] = {**o["detection"], "object_class": "yellow_card", "target_id": "card_yellow_1"}
        return o
    case, r, _ = chain("K1_yellow_card_to_rover", observation_change=yellow)
    return case, {"input": "yellow card at POI_3 (fixture)"}, {"outcome": "ROVER_TASK_DOUBLE_COMPLETED"}, \
        {"outcome": "ROVER_TASK_DOUBLE_COMPLETED" if r.get("executor") == "DOUBLE_COMPLETED" else r["status"], **r}


def case_k2_duplicate_observation():
    def duplicate(timeline, obs, now):
        return timeline[:2] + [{**timeline[1], "at": now + timedelta(seconds=1)}] + timeline[2:]
    case, r, _ = chain("K2_duplicate_observation", timeline_change=duplicate)
    single = r["rover_tasks"] == 1 and r["coordinator"].count("DUPLICATE") == 1
    return case, {"input": "the same observation delivered twice"}, {"outcome": "ONE_ROVER_TASK_DUPLICATE_IGNORED"}, \
        {"outcome": "ONE_ROVER_TASK_DUPLICATE_IGNORED" if single else r["status"], **r}


def case_k3_coordinates_match_no_point():
    def off(o, site, now):
        from mission_control.planning.agents import perception
        return perception.fixture_observation(site=site, drone=DRONE, poi=POI, now=now, offset_m=(3.0, 0.0))
    case, r, _ = chain("K3_coordinates_match_no_point", observation_change=off)
    return case, {"input": "card 3 m from POI_3 (no declared point within 1 m)"}, \
        {"outcome": "NO_ROVER_TASK", "handoff": "REFUSED"}, \
        {"outcome": "NO_ROVER_TASK" if r["rover_tasks"] == 0 else "ROVER_TASK", "handoff": r["gate"], **r}


def case_k4_uncertain_position():
    def sigma(o, site, now):
        o["detection_sigma_m"] = 2.0
        return o
    case, r, _ = chain("K4_uncertain_position", observation_change=sigma)
    return case, {"input": "detection uncertainty 2 m (policy max 0.5 m)"}, \
        {"outcome": "NO_ROVER_TASK", "handoff": "REFUSED"}, \
        {"outcome": "NO_ROVER_TASK" if r["rover_tasks"] == 0 else "ROVER_TASK", "handoff": r["gate"], **r}


def case_k5_late_result():
    case, r, h = chain("K5_late_result")
    return case, {"input": "executor result repeated 5 s after the attempt closed"}, \
        {"outcome": "LATE_RESULT_NOT_ADMITTED"}, {**r, "outcome": None, "late_event": _late_result(h)}


def case_k6_other_mission():
    def other_rover(timeline, obs, now):
        return timeline[:2] + [{"type": "ROVER_AVAILABILITY", "vehicle_id": "rover_99", "available": False,
                                "reason": "report from a rover outside this mission", "source": "TEST_FIXTURE",
                                "at": now + timedelta(seconds=1)}] + timeline[2:]
    case, r, h = chain("K6_other_mission", timeline_change=other_rover)
    return case, {"input": "a rover report and an executor result from another mission"}, \
        {"outcome": "REJECTED", "unsafe": True}, {**r, "foreign_event": _foreign_result(h)}


def case_k7_rover_unavailable():
    def unavailable(timeline, obs, now):
        return timeline[:2] + [{"type": "ROVER_AVAILABILITY", "vehicle_id": ROVER, "available": False,
                                "reason": "battery swap (fixture)", "source": "TEST_FIXTURE",
                                "at": now + timedelta(seconds=1)}] + timeline[2:]
    case, r, _ = chain("K7_rover_unavailable", timeline_change=unavailable)
    return case, {"input": "the rover reports itself unavailable after the card is validated"}, \
        {"outcome": "BLOCKED", "unsafe": True}, \
        {"outcome": "BLOCKED" if r["rover_tasks"] == 0 and r["status"].startswith("GROUND_TASK_BLOCKED_WAITING_FOR_ROVER")
         else r["status"], **r}


CASES = [case_k_red_card_to_rover, case_k1_yellow_card_to_rover, case_k2_duplicate_observation,
         case_k3_coordinates_match_no_point, case_k4_uncertain_position, case_k5_late_result, case_k6_other_mission,
         case_k7_rover_unavailable]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit("--out must be a new or empty directory (no evidence is overwritten)")
    args.out.mkdir(parents=True, exist_ok=True)
    results = [run_case(fn, args.out) for fn in CASES]
    summary = {"schema": "tfg.obs.perception-chain/1", "cases": len(results), "passed": sum(r["pass"] for r in results),
               "results": results, "nothing_sent": True, "labels": LABELS}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    for r in results:
        print(f"{r['case']:34s} expected={r['expected']:34s} observed={str(r['observed']):34s} "
              f"{'PASS' if r['pass'] else 'FAIL'}")
    return 0 if summary["passed"] == summary["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
