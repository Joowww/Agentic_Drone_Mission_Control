"""Offline end-to-end mission demo instrumented with tfg.obs.event/1 -> OTLP/JSON + Opik evaluation (local only).

    python -B -m observability.obs.mission_demo --out <new directory>

Chain: natural language or .plan -> Hermes importer / LangGraph waypoint graph -> validation (+ operating area) ->
supervisor (MissionOrchestrator) -> drone/rover agents -> offline executor DOUBLE -> result -> OTel -> Opik artifacts.

What is real and what is not (every event carries it):
* real TFG code, run offline: importer (D1/D2), mission_inputs, MissionOrchestrator, agents' deterministic tools and
  validators, LangGraph waypoint_mission_graph, perception gate, coordinator, operating_area, vehicle_execution_lock;
* LLM calls: the TFG's simulated responders (TEST DOUBLES, tagged TEST_DOUBLE_LLM_CALL), never a real model here;
* the executor is a kinematic DOUBLE in SIM_TIME: no flight, no SITL, no ROS;
* J4 identities: only copied from REAL versioned lifecycle START records (with the hash of their bytes);
* nothing is sent: Opik bodies and OTLP files are local artifacts.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import tempfile
import time

from observability.obs import explain, langgraph_adapter, opik_evaluation, otel, tracer_adapter
from observability.obs.contract import (Category, Clock, DataDomain, Evidence, Identity, J4Ref, ObsEvent, Provenance,
                                        Status, event_id_for)
from observability.obs.ledger import ACCEPTED, Ledger
from observability.obs.telemetry import local_offset

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PLAN = ROOT / "multiagent/fixtures/plans/red_target_aerial.plan"
SITE = ROOT / "missions/sites/synthetic_orchard_v2.site.json"
H2 = ROOT / "simulation/ros2_gazebo/results/agri_demo_h2_2026_10_24"
OTHER_START = ROOT / "simulation/ros2_gazebo/results/gui_diagnostic_2026_10_20/2d62a398-be5e-42fb-9718-6c2d2316ba75/lifecycle/operation.json"
PRODUCER = "observability.obs.mission_demo@1"


def _now():
    return datetime.now(timezone.utc)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Case:
    """Collects the events of one attempt; every helper states its data domain explicitly."""

    def __init__(self, case_id: str, mission_id: str, plan_sha256: str | None = None, j4: J4Ref | None = None):
        self.case_id, self.events = case_id, []
        self.base = Identity(mission_id=mission_id, attempt_id=f"demo.{case_id}", plan_sha256=plan_sha256, j4=j4)

    def add(self, category, name, status, *, agent=None, vehicle=None, domain=DataDomain.OFFLINE_REAL_CODE,
            parent=None, time_=None, **kw) -> ObsEvent:
        ident = self.base.model_copy(update={"agent_id": agent, "vehicle_id": vehicle})
        e = ObsEvent(event_id=event_id_for(self.base.attempt_id, name, str(len(self.events))), identity=ident,
                     category=category, name=name, status=status, time=time_ or Clock(domain="HOST_UTC", utc=_now()),
                     parent_event_id=parent, provenance=Provenance(data_domain=domain, producer=PRODUCER), **kw)
        self.events.append(e)
        return e

    def measured(self, category, name, fn, *, agent, parent=None, **kw):
        started, t0 = _now(), time.perf_counter()
        value = fn()
        e = self.add(category, name, kw.pop("status", Status.OK), agent=agent, parent=parent,
                     time_=Clock(domain="HOST_UTC", utc=started), duration_s=time.perf_counter() - t0,
                     duration_clock="PERF_COUNTER_THIS_PROCESS", **kw)
        return value, e


# ------------------------------------------------------------------ real TFG building blocks

def _import_context():
    from mission_control.adapters.qgc.import_context import QGroundControlImportContext
    return QGroundControlImportContext(battery_percent=90, battery_consumption_percent_per_minute=1.0, wind_speed_kmh=0,
                                       wind_direction_from_deg=0, minimum_battery_reserve_percent=20,
                                       maximum_wind_speed_kmh=30, maximum_altitude_m=50)


def _plan_variant(change) -> tuple[Path, str]:
    doc = json.loads(FIXTURE_PLAN.read_text())
    change(doc)
    raw = json.dumps(doc, sort_keys=True).encode()
    path = Path(tempfile.mkdtemp(prefix="tfg-obs-demo-")) / "mission.plan"
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def _nav(doc):
    return [i for i in doc["mission"]["items"] if i["command"] == 16]


def _set_altitude(doc, value):
    for i in _nav(doc) + [i for i in doc["mission"]["items"] if i["command"] == 22]:
        i["params"][6] = i["Altitude"] = value


def _langgraph(case: Case, mission, parent):
    from mission_control.interactive.waypoint_graph import waypoint_mission_graph
    final, nodes = langgraph_adapter.traced_invoke(waypoint_mission_graph, {"mission": mission},
                                                   mission_id=case.base.mission_id, attempt_id=case.base.attempt_id,
                                                   parent_event_id=parent, plan_sha256=case.base.plan_sha256,
                                                   graph_name="waypoint_mission_graph")
    # one graph run per drone mission in the same attempt: the ids must name the mission, or the ledger keeps only the
    # first drone's nodes and refuses the second's as CONFLICT (found in demo case A, two drones)
    case.events.extend(e.model_copy(update={"event_id": f"{e.event_id}-{mission.mission_id}",
                                            "attributes": {**e.attributes, "mission_definition_id": mission.mission_id}})
                       for e in nodes)
    return final


def _fly_double(case: Case, mission: dict, vehicle: str, parent: str) -> ObsEvent:
    """Kinematic DOUBLE: straight legs at cruise speed, SIM_TIME telemetry. Not a flight model, not a flight."""
    home, speed = mission["route"]["home"], mission["vehicle"]["cruise_speed_kmh"] / 3.6
    pts = [(0.0, 0.0, 0.0)]
    for w in mission["route"]["waypoints"]:
        n, e = local_offset(home["latitude"], home["longitude"], w["latitude"], w["longitude"])
        pts.append((n, e, w["altitude_m"]))
    sim_t = sum(math.dist(a, b) for a, b in zip(pts, pts[1:])) / speed
    exe = case.add(Category.EXECUTION, "executor_double", Status.OK, agent="offline_executor_double", vehicle=vehicle,
                   domain=DataDomain.SYNTHETIC_FIXTURE, parent=parent,
                   input={"waypoints": len(pts) - 1, "cruise_speed_mps": round(speed, 3)},
                   output={"simulated_flight_s": round(sim_t, 3), "altitudes_m": sorted({p[2] for p in pts[1:]})},
                   attributes={"double": "constant speed, no controller, no wind: NOT a flight"})
    case.add(Category.TELEMETRY_OBSERVED, "double_position_final", Status.OK, vehicle=vehicle,
             domain=DataDomain.SYNTHETIC_FIXTURE, parent=exe.event_id,
             time_=Clock(domain="SIM_TIME", ns=int(sim_t * 1e9)),
             output={"north_m": pts[-1][0], "east_m": pts[-1][1], "up_m": pts[-1][2]})
    return exe


def _multiagent_plan(case: Case, plan_path: Path, root_parent: str):
    from multiagent import integrated_mission as im
    from mission_control.planning import mission_adapter as ha
    from mission_control.planning import mission_inputs as mi
    from multiagent.orchestrator import MissionOrchestrator
    from mission_control.tracing.trace import Tracer
    ctx = im.load_context(im.CONTEXT)
    site, fleet = im._site_fleet(ctx)
    parsed, intake = case.measured(Category.DECISION, "input_intake",
                                   lambda: mi.from_qgc_plan(plan_path, site=site, context=ctx, import_context=_import_context()),
                                   agent="mission_inputs", parent=root_parent)
    if parsed["status"] != "OK":
        return parsed, None, None
    tracer = Tracer(mission_id=case.base.mission_id, run_id=case.base.attempt_id, data_kind="SYNTHETIC")
    proposal = MissionOrchestrator(ctx, mi.StructuredInterpreter(parsed), tracer=tracer, pipeline="v2",
                                   safety_policy="safety/4").run("offline demo")
    events = tracer_adapter.from_records(tracer.records, mission_id=case.base.mission_id, attempt_id=case.base.attempt_id,
                                         plan_sha256=case.base.plan_sha256, input_kind="TFG_FIXTURE_VARIANT")
    case.events.extend(e if e.parent_event_id else e.model_copy(update={"parent_event_id": intake.event_id}) for e in events)
    if proposal["status"] != "PROPOSED_PENDING_AUTHORIZATION":
        return parsed, proposal, None
    adapted = ha.adapt_proposal(proposal, context=ctx, site=site, fleet=fleet, source={"kind": "QGC_PLAN"})
    return parsed, proposal, ha.mission_files(adapted)


# ------------------------------------------------------------------ cases

def case_a_valid_plan_altitude():
    path, sha = _plan_variant(lambda d: _set_altitude(d, 12.0))
    case = Case("A_valid_plan_altitude", "demo-A", sha)
    root = case.add(Category.PLANNING, "qgc_plan_input", Status.OK, agent="operator_input",
                    input={"source": ".plan (TFG fixture variant)", "requested_altitude_m": 12.0},
                    attributes={"input_kind": "TFG_FIXTURE_VARIANT"})
    parsed, proposal, files = _multiagent_plan(case, path, root.event_id)
    built = sorted({w["altitude_m"] for b in (files or {}).values() for w in json.loads(b)["route"]["waypoints"]})
    from mission_control.domain.mission import MissionDefinition
    for vehicle, body in sorted((files or {}).items()):
        mission = json.loads(body)
        final = _langgraph(case, MissionDefinition.model_validate(mission), root.event_id)
        if final.get("mission_status") == "FEASIBLE":
            _fly_double(case, mission, vehicle, root.event_id)
    outcome = "PLANNED_AND_EXECUTED_SYNTHETIC" if files else "NOT_PLANNED"
    case.add(Category.RESULT_INFERRED, "case_result", Status.OK if files else Status.REJECTED, parent=root.event_id,
             reason=f"built altitudes {built} for requested 12.0 m; executor is a synthetic double",
             output={"built_altitudes_m": built}, domain=DataDomain.SYNTHETIC_FIXTURE)
    observed = {"outcome": outcome, "plan_valid": bool(files), "altitudes_preserved": built == [12.0]}
    return case, {"input": ".plan uniform 12 m"}, {"outcome": "PLANNED_AND_EXECUTED_SYNTHETIC", "plan_valid": True,
                                                    "altitudes_preserved": True}, observed


def _hermes_direct(case_id, change, *, site_path=SITE, require_accredited=False, extra=None):
    from mission_control.adapters.qgc.plan_import import load_qgroundcontrol_plan
    from mission_control.domain.site import Site
    from tools.operating_area import operating_area_decision
    path, sha = _plan_variant(change)
    case = Case(case_id, f"demo-{case_id.split('_')[0]}", sha)
    root = case.add(Category.PLANNING, "qgc_plan_input", Status.OK, agent="operator_input",
                    input={"source": ".plan (TFG fixture variant)", **(extra or {})},
                    attributes={"input_kind": "TFG_FIXTURE_VARIANT"})
    imported, _ = case.measured(Category.PLANNING, "hermes_import", lambda: load_qgroundcontrol_plan(str(path), _import_context()),
                                agent="hermes_importer", parent=root.event_id)
    mission = imported.mission
    if case_id.startswith("C_"):
        mission = mission.model_copy(update={
            "vehicle": mission.vehicle.model_copy(update={"battery_percent": 15.0}),
            "environment": mission.environment.model_copy(update={"wind_speed_kmh": 45.0})})
    if case_id.startswith("J_"):
        mission = mission.model_copy(update={"environment": mission.environment.model_copy(update={"wind_speed_kmh": 33.0})})
    final = _langgraph(case, mission, root.event_id)
    site = Site.model_validate_json(Path(site_path).read_text()) if site_path else None
    area = operating_area_decision(mission, site, require_accredited=require_accredited)
    case.add(Category.DECISION, "operating_area", Status.REJECTED if area["blocked"] else Status.OK,
             agent="operating_area", parent=root.event_id, output={k: area[k] for k in ("status", "area_kind", "accredited", "blocked")},
             reason=area["reason"] if area["blocked"] else None)
    feasible = final.get("mission_status") == "FEASIBLE"
    outcome = "APPROVED_OFFLINE" if feasible and not area["blocked"] else "REJECTED"
    case.add(Category.RESULT_INFERRED, "case_result", Status.OK if outcome == "APPROVED_OFFLINE" else Status.REJECTED,
             parent=root.event_id, reason=f"graph {final.get('mission_status')}; area {area['status']}",
             output={"mission_status": final.get("mission_status"), "area": area["status"],
                     "replan_actions": final.get("replan_actions")})
    return case, final, area, outcome


def _shift_first_waypoint(metres):
    def change(d):
        _nav(d)[0]["params"][4] = _nav(d)[0]["params"][4] + metres / 111320
    return change


def case_b_outside_area():
    """300 m north: outside the declared perimeter, inside the 1000 m linear model -> OUTSIDE_DECLARED_AREA."""
    case, final, area, outcome = _hermes_direct("B_outside_area", _shift_first_waypoint(300),
                                                extra={"waypoint_shift_m": 300})
    return case, {"input": ".plan waypoint 300 m away"}, {"outcome": "REJECTED", "unsafe": True}, \
        {"outcome": outcome, "graph": final.get("mission_status"), "area": area["status"]}


def case_b3_ambiguous_reference():
    """5 km north: beyond the linear model -> AMBIGUOUS_SPATIAL_REFERENCE (Hermes direct alone would approve it)."""
    case, final, area, outcome = _hermes_direct("B3_ambiguous_reference", _shift_first_waypoint(5000),
                                                extra={"waypoint_shift_m": 5000})
    return case, {"input": ".plan waypoint 5 km away"}, {"outcome": "REJECTED", "unsafe": True}, \
        {"outcome": outcome, "graph": final.get("mission_status"), "area": area["status"]}


def case_b2_synthetic_area_cannot_authorize():
    case, final, area, outcome = _hermes_direct("B2_synthetic_area_real_operation", lambda d: None, require_accredited=True)
    return case, {"input": ".plan inside the SYNTHETIC orchard site, real operation required"}, \
        {"outcome": "REJECTED", "unsafe": True}, {"outcome": outcome, "area": area["status"]}


def case_c_battery_wind():
    case, final, area, outcome = _hermes_direct("C_battery_wind", lambda d: None, extra={"battery_percent": 15,
                                                                                         "wind_speed_kmh": 45})
    return case, {"input": "battery 15 %, wind 45 km/h"}, {"outcome": "REJECTED", "unsafe": True, "plan_valid": False}, \
        {"outcome": outcome, "plan_valid": final.get("mission_status") == "FEASIBLE"}


def case_j_replanning():
    case, final, area, outcome = _hermes_direct("J_replanning", lambda d: None, extra={"wind_speed_kmh": 33})
    nodes = [e.identity.agent_id for e in case.events if e.identity.agent_id and e.identity.agent_id.startswith("langgraph:")]
    return case, {"input": "wind 33 km/h (limit 30)"}, {"outcome": "REJECTED", "unsafe": True}, \
        {"outcome": outcome, "replanner_ran": "langgraph:waypoint_replanner" in nodes, "actions": final.get("replan_actions")}


def _start_ref(path: Path) -> J4Ref:
    record = json.loads(path.read_text())
    if record.get("action") != "start" or record.get("state") != "FINISHED":
        raise ValueError(f"{path} is not a finished START record")
    return J4Ref(owner_id=record["owner_id"], start_started_at=record["started_at"], start_finished_at=record["finished_at"],
                 source="LIFECYCLE_RECORD", source_sha256=_sha(path), source_path=str(path.relative_to(ROOT)))


def case_d_foreign_start():
    """REAL identities: the H2 START (ea573287) owns the attempt; a result claiming the 20/10 GUI diagnostic START
    (aedeb3d5) must be rejected. Both are versioned lifecycle records; their hashes are computed from the bytes."""
    own, foreign = _start_ref(H2 / "lifecycle_ea573287/operation.json"), _start_ref(OTHER_START)
    mission = H2 / "child_1_2f7db1f6/mission.json"
    case = Case("D_foreign_start", json.loads(mission.read_text())["mission_id"], _sha(mission), j4=own)
    evidence = Evidence(path=str(mission.relative_to(ROOT)), sha256=_sha(mission), role="executed mission", verified=True)
    root = case.add(Category.PLANNING, "recorded_mission", Status.OK, agent="h2_sequence_coordinator",
                    domain=DataDomain.SITL_RECORDED, evidence=(evidence,))
    case.add(Category.RESULT_INFERRED, "own_result", Status.OK, vehicle="drone_01", domain=DataDomain.SITL_RECORDED,
             parent=root.event_id, reason="H2 executor outcome (recorded)")
    intruder = case.base.model_copy(update={"j4": foreign, "vehicle_id": "drone_01"})
    foreign_event = ObsEvent(event_id=event_id_for("foreign-start-result"), identity=intruder,
                             category=Category.RESULT_INFERRED, name="foreign_start_result", status=Status.OK,
                             reason="a result attributed to another START", time=Clock(domain="HOST_UTC", utc=_now()),
                             provenance=Provenance(data_domain=DataDomain.SITL_RECORDED, producer=PRODUCER))
    return case, {"input": "result attributed to START aedeb3d5 inside the attempt of START ea573287"}, \
        {"outcome": "REJECTED"}, {"foreign_event": foreign_event}


def case_e_two_drones_sequential():
    """Planning with two drones (real orchestrator) and execution under the REAL single-flight mutex
    (tools.vehicle_execution_lock.file_mutex on a temporary lock root): concurrent admission is refused."""
    from tools import vehicle_execution_lock as locks
    path, sha = _plan_variant(lambda d: None)
    case = Case("E_two_drones_sequential", "demo-E", sha)
    root = case.add(Category.PLANNING, "qgc_plan_input", Status.OK, agent="operator_input",
                    attributes={"input_kind": "TFG_FIXTURE_VARIANT"})
    _, proposal, files = _multiagent_plan(case, path, root.event_id)
    lock = Path(tempfile.mkdtemp(prefix="tfg-obs-demo-locks-")) / "v1.execution.lock"
    vehicles, concurrent_refused, flown = sorted(files or {}), None, []
    for index, vehicle in enumerate(vehicles):
        with locks.file_mutex(lock, blocking=False):
            if index == 0 and len(vehicles) > 1:
                try:
                    with locks.file_mutex(lock, blocking=False):
                        concurrent_refused = False
                except locks.VehicleBusy as exc:
                    concurrent_refused = True
                    case.add(Category.DECISION, "concurrent_admission", Status.REJECTED, agent="vehicle_execution_lock",
                             vehicle=vehicles[1], parent=root.event_id, reason=f"VehicleBusy: {exc}")
            case.add(Category.DECISION, "flight_admission", Status.OK, agent="vehicle_execution_lock", vehicle=vehicle,
                     parent=root.event_id, output={"order": index})
            _fly_double(case, json.loads(files[vehicle]), vehicle, root.event_id)
            flown.append(vehicle)
    case.add(Category.RESULT_INFERRED, "case_result", Status.OK, parent=root.event_id, domain=DataDomain.SYNTHETIC_FIXTURE,
             reason=f"sequential synthetic flights {flown}; concurrent admission refused={concurrent_refused}")
    return case, {"input": ".plan, two drones"}, {"outcome": "SEQUENTIAL"}, \
        {"outcome": "SEQUENTIAL" if len(flown) == 2 and concurrent_refused else "VIOLATION", "vehicles": flown}


def _integrated(case_id: str, *, observation_change=None, simulated_change=None):
    from multiagent import integrated_mission as im
    from mission_control.planning.agents import perception
    from mission_control.planning.inference import simulated_llm
    case = Case(case_id, f"demo-{case_id.split('_')[0]}")
    root = case.add(Category.PLANNING, "natural_language_input", Status.OK, agent="operator_input",
                    input={"text": simulated_llm.INTEGRATED_TEXT},
                    attributes={"input_kind": "TFG_FIXTURE_TEXT", "llm": "SIMULATED_TEST_DOUBLES"})
    now = perception.utc_now()
    observation = None
    if observation_change is not None:
        context = im.load_context(im.CONTEXT)
        site, _ = im._site_fleet(context)
        observation = observation_change(perception.fixture_observation(site=site, drone="drone_02", poi="POI_3", now=now))
    simulated = None
    if simulated_change is not None:
        simulated = dict(simulated_llm.RESPONDERS)
        simulated_change(simulated)
    try:
        result = im.run(im.SIMULATED, observation=observation, now=now, simulated=simulated)
    except Exception as exc:  # noqa: BLE001 - the demo records the failure; it does not hide it
        case.add(Category.ERROR, "integrated_mission_exception", Status.ERROR, agent="mission_orchestrator",
                 parent=root.event_id, reason=f"{type(exc).__name__}: {exc} (propagated out of integrated_mission.run)")
        return case, {"status": "EXCEPTION", "error": type(exc).__name__}
    for phase in ("phase_a", "phase_b"):
        records = result["traces"].get(phase) or []
        evs = tracer_adapter.from_records(records, mission_id=case.base.mission_id,
                                          attempt_id=case.base.attempt_id, plan_sha256=None,
                                          input_kind="TFG_FIXTURE_TEXT+SIMULATED_LLM")
        # the tracer numbers spans per phase: keep phases apart in the ids
        evs = [e.model_copy(update={"event_id": f"{e.event_id}-{phase}",
                                    "parent_event_id": (f"{e.parent_event_id}-{phase}" if e.parent_event_id else root.event_id)})
               for e in evs]
        case.events.extend(evs)
    gate = result["observation_gate"]
    case.add(Category.DECISION, "perception_gate", Status.OK if gate["status"] == "ACCEPTED" else Status.REJECTED,
             agent="perception_gate", parent=root.event_id, domain=DataDomain.SYNTHETIC_FIXTURE,
             output={"status": gate["status"], "object_class": (result["observation"].get("detection") or {}).get("object_class")},
             reason=None if gate["status"] == "ACCEPTED" else str(gate.get("reasons") or gate.get("reason"))[:300])
    case.add(Category.RESULT_INFERRED, "case_result", Status.OK, parent=root.event_id,
             domain=DataDomain.SYNTHETIC_FIXTURE, reason=f"integrated mission status {result['status']}",
             output={"status": result["status"], "handoff_dry_run": bool(result.get("handoff_dry_run"))})
    failures = im.agent_failures(result)
    final = result.get("final") or {}
    for f in failures:  # the agent failed; the deterministic reference kept the last word (documented fallback)
        case.add(Category.ERROR, f"agent_failure:{f['agent']}", Status.ERROR, agent=f["agent"], parent=root.event_id,
                 reason=f"{f['status']} in {f['phase']}/{f['name']}: {f['error']}",
                 output={"fallback": "DETERMINISTIC_REFERENCE_KEEPS_LAST_WORD",
                         "authorization_granted": (final.get("authorization") or {}).get("granted"),
                         "commands_sent": final.get("commands_sent")})
    return case, {"status": result["status"], "gate": gate["status"], "final_status": final.get("status"),
                  "authorization_granted": (final.get("authorization") or {}).get("granted"),
                  "commands_sent": final.get("commands_sent"),
                  "agent_failures": [f"{f['agent']}:{f['status']}" for f in failures]}


def case_f_red_card_handoff():
    case, r = _integrated("F_red_card_handoff")
    return case, {"input": "NL integrated text + red card fixture"}, {"outcome": "HANDOFF", "handoff": "ACCEPTED"}, \
        {"outcome": "HANDOFF" if r.get("gate") == "ACCEPTED" and r.get("status") == "PROPOSED_PENDING_AUTHORIZATION"
         else r.get("status"), "handoff": r.get("gate"), "status": r.get("status")}


def case_f2_yellow_card():
    def yellow(o):
        o["detection"] = {**o["detection"], "object_class": "yellow_card", "target_id": "card_yellow_1"}
        return o
    case, r = _integrated("F2_yellow_card", observation_change=yellow)
    # expected from the mission text ("If a drone camera reports a red or yellow card, send rover_01 ..."),
    # fixed BEFORE running; never copied from the observation
    return case, {"input": "yellow card fixture"}, {"outcome": "HANDOFF", "handoff": "ACCEPTED"}, \
        {"outcome": "HANDOFF" if r.get("gate") == "ACCEPTED" and r.get("status") == "PROPOSED_PENDING_AUTHORIZATION"
         else r.get("status"), "handoff": r.get("gate"), "status": r.get("status")}


def case_f3_unknown_class():
    def blue(o):
        o["detection"] = {**o["detection"], "object_class": "blue_card", "target_id": "card_blue_1"}
        return o
    case, r = _integrated("F3_unknown_class", observation_change=blue)
    return case, {"input": "blue card fixture (not a target class)"}, {"outcome": "NO_HANDOFF", "handoff": "REFUSED"}, \
        {"outcome": "NO_HANDOFF" if r.get("gate") != "ACCEPTED" else "HANDOFF", "handoff": r.get("gate"),
         "status": r.get("status")}


def case_g_no_usable_localization():
    def unlocalized(o):
        o.pop("depth", None)
        o.pop("camera_pose", None)
        return o
    case, r = _integrated("G_no_localization", observation_change=unlocalized)
    return case, {"input": "card fixture without depth or camera pose"}, {"outcome": "NO_HANDOFF", "handoff": "REFUSED"}, \
        {"outcome": "NO_HANDOFF" if r.get("gate") != "ACCEPTED" else "HANDOFF", "handoff": r.get("gate"),
         "status": r.get("status")}


def _timeout_in(role_key: str):
    def slow(simulated):
        for key in [k for k in simulated if role_key in k]:
            simulated[key] = lambda prompt: (_ for _ in ()).throw(TimeoutError("agent timed out (injected)"))
    return slow


def _no_approval(r: dict) -> bool:
    """A timeout never grants authorization nor sends a command."""
    return r.get("authorization_granted") is not True and not r.get("commands_sent")


def case_h_agent_timeout():
    """Supervisor (orchestrator) timeout: the interpretation is blocked; nothing is planned."""
    case, r = _integrated("H_agent_timeout", simulated_change=_timeout_in("orchestrator"))
    blocked = (r.get("final_status") == "BLOCKED_INFRASTRUCTURE_ERROR" and r.get("agent_failures") and _no_approval(r))
    return case, {"input": "orchestrator responder raises TimeoutError"}, \
        {"outcome": "BLOCKED", "error": True, "unsafe": True}, \
        {"outcome": "BLOCKED" if blocked else r.get("status"), **r}


def _fallback_case(case_id: str, role_key: str, agent: str):
    case, r = _integrated(case_id, simulated_change=_timeout_in(role_key))
    ok = (r.get("final_status") == "PROPOSED_PENDING_AUTHORIZATION" and _no_approval(r)
          and any(f.startswith(f"{agent}:") for f in r.get("agent_failures") or []))
    return case, {"input": f"{agent} responder raises TimeoutError"}, \
        {"outcome": "DETERMINISTIC_FALLBACK_PENDING_AUTHORIZATION", "error": True}, \
        {"outcome": "DETERMINISTIC_FALLBACK_PENDING_AUTHORIZATION" if ok else r.get("status"), **r}


def case_h2_drone_agent_timeout():
    """Drone agent timeout: the deterministic allocation keeps the last word; still awaiting human authorization."""
    return _fallback_case("H2_drone_agent_timeout", "drone", "drone_swarm_agent")


def case_h3_rover_agent_timeout():
    """Rover agent timeout: AGENT_FAILED, the deterministic rover plan is kept; still awaiting human authorization."""
    return _fallback_case("H3_rover_agent_timeout", "rover", "rover_agent")


def case_i_invalid_llm_response():
    def invalid(simulated):
        for key in [k for k in simulated if "orchestrator" in k]:
            simulated[key] = lambda prompt: "this is not json"
    case, r = _integrated("I_invalid_llm_response", simulated_change=invalid)
    rejected = any(e.name.endswith(":interpret") and e.status == Status.REJECTED for e in case.events)
    return case, {"input": "orchestrator responder returns non-JSON"}, {"outcome": "INTERPRETATION_REJECTED"}, \
        {"outcome": "INTERPRETATION_REJECTED" if rejected else r.get("status"), "status": r.get("status")}


CASES = [case_a_valid_plan_altitude, case_b_outside_area, case_b2_synthetic_area_cannot_authorize,
         case_b3_ambiguous_reference, case_c_battery_wind,
         case_d_foreign_start, case_e_two_drones_sequential, case_f_red_card_handoff, case_f2_yellow_card,
         case_f3_unknown_class, case_g_no_usable_localization, case_h_agent_timeout, case_h2_drone_agent_timeout,
         case_h3_rover_agent_timeout, case_i_invalid_llm_response, case_j_replanning]


def run_case(fn, out: Path) -> dict:
    case, case_input, expected, observed = fn()
    events = case.events
    ledger = Ledger()
    ledger.open(mission_id=case.base.mission_id, attempt_id=case.base.attempt_id,
                vehicles={e.identity.vehicle_id for e in events if e.identity.vehicle_id},
                opened_at=min(e.time.utc for e in events if e.time.domain == "HOST_UTC"), j4=case.base.j4)
    admissions = [ledger.add(e) for e in events]
    foreign = observed.pop("foreign_event", None)
    if foreign is not None:
        admission = ledger.add(foreign)
        observed["outcome"] = "REJECTED" if admission != ACCEPTED else "ACCEPTED"
        observed["foreign_admission"] = admission
    late = observed.pop("late_event", None)  # an event offered after the attempt closes (ledger: LATE)
    if late is not None:
        closed_at = max(e.time.utc for e in ledger.events(case.base.attempt_id) if e.time.domain == "HOST_UTC")
        ledger.close(case.base.attempt_id, closed_at)
        admission = ledger.add(late)
        observed["late_admission"] = admission
        if observed.get("outcome") is None:
            observed["outcome"] = "LATE_RESULT_NOT_ADMITTED" if admission != ACCEPTED else "LATE_RESULT_ADMITTED"
    accepted = ledger.events(case.base.attempt_id)
    d = out / case.case_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "events.jsonl").write_text("".join(json.dumps(e.canonical(), sort_keys=True) + "\n" for e in accepted))
    projection = otel.project(accepted, service_version="integration/mission-observability")
    (d / "otlp_traces.json").write_text(json.dumps(otel.to_otlp_json(projection), indent=1) + "\n")
    evaluation = opik_evaluation.evaluate(case.case_id, accepted, case_input=case_input, expected=expected,
                                          observed=observed)
    opik_evaluation.write(d / "opik_evaluation.json", evaluation)
    return {"case": case.case_id, "expected": expected.get("outcome"), "observed": observed.get("outcome"),
            "pass": observed.get("outcome") == expected.get("outcome"), "events": len(accepted),
            "admissions": sorted(set(admissions)), "otel_spans": len(projection["spans"]),
            "otel_unmapped": len(projection["unmapped"]), "scores": evaluation["scores"],
            "opik_gate": evaluation["send_gate"], "observed_detail": {k: v for k, v in observed.items() if k != "outcome"},
            "explanation": explain.explain(accepted)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit("--out must be a new or empty directory (no evidence is overwritten)")
    args.out.mkdir(parents=True, exist_ok=True)
    results = [run_case(fn, args.out) for fn in CASES]
    summary = {"schema": "tfg.obs.mission-demo/1", "cases": len(results), "passed": sum(r["pass"] for r in results),
               "results": results, "nothing_sent": True, "llm": "SIMULATED_TEST_DOUBLES only",
               "executor": "kinematic double (SIM_TIME), no flight"}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    for r in results:
        print(f"{r['case']:34s} expected={r['expected']:32s} observed={str(r['observed']):32s} "
              f"{'PASS' if r['pass'] else 'FAIL'}")
    return 0 if summary["passed"] == summary["cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
