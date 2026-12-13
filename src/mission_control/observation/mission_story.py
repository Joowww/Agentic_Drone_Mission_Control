"""Read-only, correlated story of a recorded mission: request -> Supervisor -> specialists -> validation ->
authorization -> coordinator -> MAVLink -> telemetry -> completion. Plus metrics and CSV/JSON exports.

Nothing here executes, plans or writes into evidence. Every item comes from a recorded file and keeps its source path;
nothing is inferred about the agents' internal reasoning (only messages, decisions and events that were logged).

Sources (sealed, versioned):
  REAL_SITL flight   evaluation/first_agent_sitl_flight_20261128   (run.json, telemetry, approvals, sitl_verify)
  its planning       evaluation/first_agent_sitl_review_20261128   (agent journal, revalidation, manifest, plans)
  integrated modes   evaluation/agents_sitl_integration_20261128   (OFFLINE_VALIDATION, SIMULATED_ADAPTERS, REPLAY, REAL_SITL prep)

Clocks: coordinator decisions, agent messages and approvals carry UTC (host wall clock). The MAVLink timeline (mode
and arm transitions, positions, speeds) is read from the tlog itself: pymavlink writes the host wall-clock receipt time
before every message, the same clock as the coordinator decisions. events.jsonl and the trace use the adapter's
monotonic clock since the link opened ("t"); against the wall clock that axis shows a growing difference in the
recorded run, so it is shown as relative seconds only and never placed on UTC.

    python -m mission_control.observation.mission_story export --out DIR [--story ID]
"""
from __future__ import annotations
from mission_control.paths import PROJECT_ROOT

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import struct

from mission_control.execution import coordinator as mv

ROOT = PROJECT_ROOT
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
REVIEW = ROOT / "evaluation/first_agent_sitl_review_20261128"
INTEGRATION = ROOT / "evaluation/agents_sitl_integration_20261128"
GENERATIVE = ROOT / "evaluation/generative_planning_20261128"          # sealed benchmark + recorded trials
LLM_RUN = ROOT / "evaluation/llm_integration_20261128"                 # integration run of this candidate
STRATEGY = ROOT / "evaluation/agent_strategy_20261128"                  # extended five-strategy evaluation (sealed)
OBSERVATION = ROOT / "evaluation/mission_observation_20261128"          # tfg.mission-observation/1 timelines
ADAPTATION = ROOT / "evaluation/observation_adaptation_20261128"         # observation -> engine -> timeline cycles
FIGURES = {"benchmark": GENERATIVE / "figures", "strategy": STRATEGY / "analysis/figures"}
FLIGHT_ID = "EXE-240672bc97e8"
MODES = ("OFFLINE_VALIDATION", "SIMULATED_ADAPTERS", "REPLAY", "REAL_SITL")
DECISION_CLASSES = ("REAL_LLM_INFERENCE", "HEURISTIC", "DETERMINISTIC_VALIDATION", "REPLAY", "REAL_SITL",
                    "SYNTHETIC_MODEL_FIXTURE", "MODEL_INFERENCE_ERROR")
ROLES = {"SupervisorAgent": "supervisor", "DroneAgent_drone_01": "drone", "DroneAgent_drone_02": "drone",
         "RoverAgent_rover_01": "rover"}


def role_of(agent: str) -> str:
    """supervisor / drone / rover for any number of specialists (DroneAgent_drone_NN, RoverAgent_rover_NN)."""
    if agent == "SupervisorAgent":
        return "supervisor"
    if agent.startswith("DroneAgent_"):
        return "drone"
    if agent.startswith("RoverAgent_"):
        return "rover"
    return "validator"


def agents_of(messages) -> dict[str, str]:
    """The agents that took part, supervisor first, then drones and rovers in id order."""
    names = {m["sender"] for m in messages} | {m.get("recipient") for m in messages}
    found = sorted((n for n in names if n and role_of(n) != "validator"),
                   key=lambda n: ({"supervisor": 0, "drone": 1, "rover": 2}[role_of(n)], n))
    return {n: role_of(n) for n in found} or dict(ROLES)
COPTER_MODES = {0: "STABILIZE", 4: "GUIDED", 5: "LOITER", 6: "RTL", 9: "LAND"}
ROVER_MODES = {0: "MANUAL", 4: "HOLD", 10: "AUTO", 11: "RTL", 15: "GUIDED", 16: "INITIALISING"}


def _load(path: Path):
    return json.loads(Path(path).read_bytes())


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _utc(text) -> datetime | None:
    if not text:
        return None
    value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _seconds(a, b) -> float | None:
    return None if a is None or b is None else round((b - a).total_seconds(), 3)


def seal_status(folder: Path) -> dict:
    """Recompute every SHA256SUMS* line of a folder. Read-only."""
    total, bad = 0, []
    for seal in sorted(Path(folder).glob("SHA256SUMS*")):
        for line in seal.read_text().splitlines():
            digest, name = line.split(maxsplit=1)
            total += 1
            f = Path(folder) / name.removeprefix("./")
            if not f.exists() or _sha(f) != digest:
                bad.append(name)
    return {"folder": str(Path(folder).relative_to(ROOT)), "files": total, "mismatches": bad, "verified": total > 0 and not bad}


def tlog_frames(path: Path):
    """(receipt wall time, sysid, msgid, payload) of every MAVLink 1/2 frame of a pymavlink tlog. Read-only."""
    raw, i = Path(path).read_bytes(), 0
    while i + 10 < len(raw):
        ts, j = struct.unpack(">Q", raw[i:i + 8])[0] / 1e6, i + 8
        if raw[j] == 0xFD:
            n, incompat = raw[j + 1], raw[j + 2]
            sysid, msgid = raw[j + 5], raw[j + 7] | raw[j + 8] << 8 | raw[j + 9] << 16
            payload, end = raw[j + 10:j + 10 + n], j + 10 + n + 2 + (13 if incompat & 1 else 0)
        elif raw[j] == 0xFE:
            n, sysid, msgid = raw[j + 1], raw[j + 3], raw[j + 5]
            payload, end = raw[j + 6:j + 6 + n], j + 6 + n + 2
        else:
            i += 1
            continue
        yield ts, sysid, msgid, payload
        i = end


def tlog_series(path: Path, sysid: int) -> dict:
    """HEARTBEAT transitions (mode, armed) and GLOBAL_POSITION_INT samples of one autopilot, on receipt UTC."""
    transitions, positions, landed, prev, prev_landed = [], [], [], None, None
    for ts, sid, msgid, p in tlog_frames(path):
        if sid != sysid:
            continue
        utc = datetime.fromtimestamp(ts, timezone.utc).isoformat()
        if msgid == 0:                                            # HEARTBEAT (payload zero-truncated in MAVLink 2)
            custom_mode, _type, autopilot, base_mode = struct.unpack("<IBBB", p.ljust(9, b"\0")[:7])
            if autopilot != 3:
                continue
            key = (custom_mode, bool(base_mode & 128))
            if key != prev:
                transitions.append({"utc": utc, "custom_mode": custom_mode, "armed": key[1]})
                prev = key
        elif msgid == 245:                                        # EXTENDED_SYS_STATE: vtol_state, landed_state
            state = p.ljust(2, b"\0")[1]
            if state != prev_landed:
                landed.append({"utc": utc, "landed_state": {0: "UNDEFINED", 1: "ON_GROUND", 2: "IN_AIR", 3: "TAKEOFF", 4: "LANDING"}.get(state, state)})
                prev_landed = state
        elif msgid == 33:                                         # GLOBAL_POSITION_INT
            _tb, lat, lon, _alt, rel, vx, vy, _vz = struct.unpack("<IiiiihhH", p.ljust(28, b"\0")[:26])[:8]
            if lat == 0 and lon == 0:                             # no position yet (before the EKF origin is set)
                continue
            positions.append({"utc": utc, "lat": lat / 1e7, "lon": lon / 1e7, "rel_alt_m": rel / 1000.0,
                              "speed_mps": round(math.hypot(vx, vy) / 100.0, 3)})
    return {"transitions": transitions, "positions": positions, "landed": landed}


def _local(lat, lon, lat0, lon0):
    """Metres east/north of a reference point (equirectangular; enough for a 50 m mission area)."""
    return (round((lon - lon0) * 111320.0 * math.cos(math.radians(lat0)), 3), round((lat - lat0) * 111320.0, 3))


# ------------------------------------------------------------------------------------------- the REAL_SITL flight
def flight_story(flight: Path = FLIGHT, review: Path = REVIEW) -> dict:
    run_dir = next((flight / "runs").glob(f"*__{FLIGHT_ID}"))
    run = _load(run_dir / "run.json")
    mission_dir = review / "proposal/real-sitl-mission"
    manifest = _load(mission_dir / "manifest.json")
    request = _load(mission_dir / "request.json")
    telemetry = flight / "telemetry" / run["execution_id"]
    messages = _jsonl(mission_dir / "agents/messages.jsonl")
    prep_dir = review / "proposal/validation"
    preparation = _load(prep_dir / "preparation.json")
    prep_messages = _jsonl(prep_dir / "preparation/messages.jsonl")
    supervisor_decisions = _load(mission_dir / "decisions.json")
    verify = _load(flight / "verify-from-repository-copy.json")
    approvals = {p.stem.split(".")[0]: _load(p) for p in sorted((flight / "approvals").glob("*.approval.json"))}
    decisions = run["decisions"]
    at = lambda name, vid=None: next((_utc(d["at"]) for d in decisions if d["decision"] == name
                                      and (vid is None or d.get("vehicle_id") == vid)), None)

    # ---- agents and their logged messages (no reconstruction)
    timeline = [{"utc": m["timestamp"], "lane": role_of(m["sender"]), "source": "agents/messages.jsonl",
                 "kind": m["type"], "from": m["sender"], "to": m["recipient"], "task_id": m["task_id"],
                 "vehicle_id": m.get("vehicle_id"), "plan_sha256": m.get("plan_sha256"),
                 "message_id": m["message_id"], "in_reply_to": m.get("in_reply_to"),
                 "decision_kind": m.get("decision_kind"), "status": (m.get("payload") or {}).get("status")}
                for m in messages]
    timeline += [{"utc": m["timestamp"], "lane": "validator", "source": "validation/preparation/messages.jsonl",
                  "kind": m["type"], "from": m["sender"], "to": m["recipient"], "task_id": m["task_id"],
                  "vehicle_id": m.get("vehicle_id"), "plan_sha256": m.get("plan_sha256"), "message_id": m["message_id"],
                  "status": (m.get("payload") or {}).get("status") or (m.get("payload") or {}).get("decision")}
                 for m in prep_messages]
    timeline += [{"utc": a["approved_at_utc"], "lane": "operator", "source": f"approvals/{vid}.approval.json",
                  "kind": "OPERATOR_APPROVAL", "from": a["approved_by"]["id"], "to": vid, "vehicle_id": vid,
                  "plan_sha256": a["plan_sha256"], "approval_id": a["approval_id"], "status": a["source"]}
                 for vid, a in approvals.items()]
    timeline += [{"utc": d["at"], "lane": "coordinator", "source": "run.json decisions", "kind": d["decision"],
                  "vehicle_id": d.get("vehicle_id"), "status": d.get("status")} for d in decisions]

    vehicles, trajectories = {}, {}
    home0 = None
    for v in manifest["vehicles"]:
        vid = v["vehicle_id"]
        rec = run["vehicles"][vid]
        res = rec.get("result") or {}
        plan = mv.plan_route((mission_dir / v["plan"]["path"]).read_bytes())
        home0 = home0 or plan["home"]
        events = _jsonl(telemetry / f"{vid}.events.jsonl")
        series = tlog_series(telemetry / f"{vid}.tlog", rec["binding"]["sysid"])
        names = ROVER_MODES if v["vehicle_class"] == "ArduRover" else COPTER_MODES
        modes = [{"utc": m["utc"], "mode": names.get(m["custom_mode"], m["custom_mode"]), "armed": m["armed"]}
                 for m in series["transitions"]]
        for m in modes:
            timeline.append({"utc": m["utc"], "lane": "mavlink", "source": f"telemetry/{vid}.tlog (HEARTBEAT)",
                             "kind": f"MODE {m['mode']}" + (" (armed)" if m["armed"] else " (disarmed)"), "vehicle_id": vid})
        for m in series["landed"]:
            timeline.append({"utc": m["utc"], "lane": "mavlink", "source": f"telemetry/{vid}.tlog (EXTENDED_SYS_STATE)",
                             "kind": f"LANDED_STATE {m['landed_state']}", "vehicle_id": vid})
        admission = next((e for e in events if e["event"] == "ADMISSION_OBSERVATION"), None)
        steps = res.get("steps", [])
        wps = [{"step": s["step"], "kind": s["kind"], "target": s.get("target"), "closest_m": s.get("closest_m"),
                "tolerance_m": s.get("tolerance_m"), "reached": s.get("reached"), "t_adapter_s": s.get("t"),
                "max_speed_mps": s.get("max_speed_mps"), "speed_limit_mps": s.get("speed_limit_mps"),
                "within_absolute_limit": s.get("within_absolute_limit")} for s in steps]
        t_first = _utc(series["positions"][0]["utc"]) if series["positions"] else None
        executed = [{"t": _seconds(t_first, _utc(q["utc"])), "utc": q["utc"],
                     "east_m": _local(q["lat"], q["lon"], home0[0], home0[1])[0],
                     "north_m": _local(q["lat"], q["lon"], home0[0], home0[1])[1], "alt_m": q["rel_alt_m"],
                     "speed_mps": q["speed_mps"]} for q in series["positions"]]
        planned = [{"kind": k, "east_m": _local(lat, lon, home0[0], home0[1])[0],
                    "north_m": _local(lat, lon, home0[0], home0[1])[1], "alt_m": alt} for k, lat, lon, alt in plan["steps"]]
        start = _local(plan["home"][0], plan["home"][1], home0[0], home0[1])
        trajectories[vid] = {"home": {"east_m": start[0], "north_m": start[1]}, "planned": planned, "executed": executed}
        delegated = [m for m in messages if m["type"] == "TASK_DELEGATED" and m.get("vehicle_id") == vid]
        selected = next((m for m in messages if m["type"] == "VALIDATION_RESPONSE" and m.get("vehicle_id") == vid
                         and m.get("plan_sha256") == v["plan"]["sha256"]), None)
        proposal = next((m for m in messages if selected and m["message_id"] == selected.get("in_reply_to")), None)
        decision = next((m for m in messages if m["type"] == "SUPERVISOR_DECISION" and selected
                         and (m.get("payload") or {}).get("evidence", {}).get("validation_message_id") == selected["message_id"]), None)
        revalidation = next((m for m in prep_messages if m["type"] == "VALIDATION_RESPONSE" and m.get("vehicle_id") == vid), None)
        completion = res.get("completion") or {}
        vehicles[vid] = {
            "vehicle_class": v["vehicle_class"], "sysid": rec["binding"]["sysid"], "endpoint": rec["binding"]["endpoint"],
            "executor_task_id": v["task_id"], "status": rec["status"], "plan_sha256": v["plan"]["sha256"],
            "executed_plan_sha256": rec["plan_sha256"], "approved_plan_sha256": approvals[vid]["plan_sha256"],
            "plan_hash_chain_ok": v["plan"]["sha256"] == rec["plan_sha256"] == approvals[vid]["plan_sha256"],
            "speed_limit_mps": plan["speed"], "max_speed_mps": res.get("max_speed_mps"),
            "speed_compliance": res.get("speed_compliance"), "max_alt_m": res.get("max_alt_m"), "path_m": res.get("path_m"),
            "duration_s": res.get("duration_s"), "final_mode": res.get("final_mode"), "final_armed": res.get("final_armed"),
            "completion": completion.get("status"), "completion_errors": completion.get("errors"),
            "waypoints": wps, "modes": modes, "admission": admission,
            "telemetry_source": {"tlog": f"telemetry/{vid}.tlog", "heartbeat_transitions": len(series["transitions"]),
                                 "position_samples": len(series["positions"]),
                                 "clock": "host wall-clock receipt time written by pymavlink before each message"},
            "evidence_sha256": rec.get("evidence_sha256"),
            "chain": {
                "request": request["text"],
                "delegated_to": sorted({m["recipient"] for m in delegated}),
                "delegations": [{"message_id": m["message_id"], "task_id": m["task_id"], "to": m["recipient"]} for m in delegated],
                "proposed_by": proposal and proposal["sender"], "proposal_message_id": proposal and proposal["message_id"],
                "proposal_task_id": proposal and proposal["task_id"],
                "supervisor_validation_message_id": selected and selected["message_id"],
                "proposal": proposal and {k: proposal["payload"].get(k) for k in ("status", "points", "length_m", "flight_minutes", "sector_id", "reasons") if k in proposal["payload"]},
                "supervisor_validation": selected and {k: selected["payload"].get(k) for k in ("validator", "global_validation", "vehicle_validation")},
                "supervisor_decision": decision and {"message_id": decision["message_id"], "decision": decision["payload"].get("decision")},
                "validators": ["scenario.reconcile (intent)", "QGC plan verifiers + validate_global",
                               "executor_preparation: rebuild from agent models, byte comparison",
                               "plan_dispatch SITL_NATIVE", "approval.check OPERATIONAL (backend REAL_SITL)",
                               "admission.check (live MAVLink)", "completion.assess_copter_execution", "sitl_verify"],
                "offline_revalidation_message_id": revalidation and revalidation["message_id"],
                "approval_id": approvals[vid]["approval_id"], "approved_by": approvals[vid]["approved_by"],
                "coordinator": [d["decision"] for d in decisions if d.get("vehicle_id") == vid],
                "executed_by": f"{v['vehicle_class']} SITL SYSID {rec['binding']['sysid']} ({rec['binding']['endpoint']})",
                "completion_evidence": ([f"{vid}.completion.json -> {completion.get('status')}"] if completion else [])
                                       + [f"MODE {m['mode']} armed={m['armed']} at {m['utc'][11:23]} (tlog)" for m in modes[-2:]]
                                       + [f"LANDED_STATE {m['landed_state']} at {m['utc'][11:23]} (tlog)" for m in series["landed"][-1:]
                                          if m["landed_state"] != "UNDEFINED"],
            }}
    timeline = sorted((e for e in timeline if e.get("utc")), key=lambda e: _utc(e["utc"]))

    # ---- metrics (all REAL_SITL recorded except where stated)
    msg_t = [_utc(m["timestamp"]) for m in messages]
    approvals_t = [_utc(a["approved_at_utc"]) for a in approvals.values()]
    drone_results = [at("RESULT", v) for v in vehicles if not v.startswith("rover")]
    phases = [
        {"phase": "planning (agent messages)", "start": min(msg_t), "end": max(msg_t), "source": "agents/messages.jsonl"},
        {"phase": "offline revalidation", "start": _utc(preparation["evaluated_at_utc"]), "end": _utc(preparation["evaluated_at_utc"]),
         "source": "validation/preparation.json (single evaluation instant)"},
        {"phase": "operator approvals", "start": min(approvals_t), "end": max(approvals_t), "source": "approvals/*.approval.json"},
        {"phase": "admission (run start -> first EXECUTE)", "start": at("RUN_START"), "end": at("EXECUTE"), "source": "run.json"},
        {"phase": "drones in flight (EXECUTE -> last drone RESULT)", "start": min(at("EXECUTE", v) for v in vehicles if not v.startswith("rover")), "end": max(drone_results), "source": "run.json"},
        {"phase": "rover (EXECUTE -> RESULT)", "start": at("EXECUTE", "rover_01"), "end": at("RESULT", "rover_01"), "source": "run.json"},
        {"phase": "execution total (RUN_START -> RUN_END)", "start": at("RUN_START"), "end": at("RUN_END"), "source": "run.json"},
    ]
    for p in phases:
        p["duration_s"] = _seconds(p["start"], p["end"])
        p["start"], p["end"] = p["start"].isoformat(), p["end"].isoformat()
    metrics = {
        "data_kind": run["data_kind"], "execution_backend": run["execution_backend"], "global": run["global"],
        "phases": phases,
        "dependency_latency_s": {"last_drone_result_to_rover_execute": _seconds(max(drone_results), at("EXECUTE", "rover_01"))},
        "commands_delivered": run["commands_delivered"], "commands_refused": run["commands_refused"],
        "rejections": [d for d in decisions if "REFUSED" in d["decision"]],
        "vehicles": {vid: {k: x[k] for k in ("status", "completion", "speed_limit_mps", "max_speed_mps", "speed_compliance",
                                             "path_m", "duration_s", "max_alt_m", "final_mode", "final_armed")}
                     | {"max_waypoint_error_m": max((w["closest_m"] for w in x["waypoints"] if w["closest_m"] is not None), default=None),
                        "waypoints_reached": f"{sum(bool(w['reached']) for w in x['waypoints'])}/{len(x['waypoints'])}"}
                     for vid, x in vehicles.items()},
    }
    integrity = [seal_status(flight), seal_status(review)]
    return {
        "id": f"real-sitl-{run['execution_id']}", "title": "Primera misión de los agentes en ArduPilot SITL",
        "mode": "REAL_SITL", "presentation": "RECORDED_EVIDENCE_REPLAY", "planning_kind": "HEURISTIC",
        "banner": "Reproducción de evidencia REAL_SITL registrada el 28/11/2026 (14:43–14:45 UTC). No es un vuelo en directo. "
                  "Planificación heurística y determinista: ningún LLM intervino en esta misión.",
        "mission_id": run["mission_id"], "execution_id": run["execution_id"], "manifest_sha256": manifest["manifest_sha256"],
        "request": request["text"], "interpretation": supervisor_decisions[0]["decision"] if supervisor_decisions else None,
        "agents": [{"name": n, "role": r, "messages_sent": sum(m["sender"] == n for m in messages),
                    "messages_received": sum(m["recipient"] == n for m in messages),
                    "decision_kind": sorted({m.get("decision_kind") for m in messages if m["sender"] == n})}
                   for n, r in agents_of(messages).items()],
        "dependencies": manifest["dependencies"], "coordinator_rule": "rover released only after the drones it depends on COMPLETED",
        "vehicles": vehicles, "trajectories": trajectories, "timeline": timeline, "metrics": metrics,
        "verification": {"sitl_verify": {"verified": verify["verified"], "global": verify["global"],
                                         "checks": len(verify["checks"]), "failed": [c["check"] for c in verify["checks"] if not c["ok"]]},
                         "seals": integrity},
        "clock_note": ("events.jsonl/trace 't' (adapter monotonic since link open) diverges from the host wall clock "
                       "during the run (difference grows to ~3.7 s for the drones and ~6.1 s for the rover over 130 s); "
                       "UTC placement therefore uses tlog receipt times only. Cause not investigated in this sprint."),
        "exports_reused": {"planning_opik_dry_run": str((prep_dir / "preparation/opik_dry_run.json").relative_to(ROOT)),
                           "execution_opik_dry_run": str((run_dir / "observability/opik_dry_run.json").relative_to(ROOT))},
        "sources": {"flight": str(flight.relative_to(ROOT)), "planning": str(review.relative_to(ROOT))},
        "inference": "DETERMINISTIC_AND_HEURISTIC_AGENTS_NO_LLM",
    }


# ----------------------------------------------------------------------------------- integrated-mode runs (offline)
def mode_story(folder: Path) -> dict:
    doc = _load(folder / "integrated-result.json")
    labels = {"OFFLINE_VALIDATION": "Validación offline: plan validado, no autorizado, sin ejecución",
              "SIMULATED_ADAPTERS": "Adaptador determinista (cinemático): no es SITL ni física",
              "REPLAY": "Reproducción de la evidencia REAL_SITL EXE-d068372b60b9: no es una ejecución nueva",
              "REAL_SITL": "Solo preparación operativa: sin aprobaciones ni observaciones vivas, no se arranca nada"}
    return {"id": folder.name, "title": f"{doc['mode']} · {doc['scenario']}", "mode": doc["mode"],
            "presentation": "RECORDED_INTEGRATED_RUN", "banner": labels[doc["mode"]], "scenario": doc["scenario"],
            "status": doc["status"], "mission_id": doc.get("mission_id"), "execution_id": doc.get("execution_id"),
            "stages": doc["stages"], "inference": doc.get("inference"),
            "verification": {"seals": [seal_status(folder.parent)]}, "sources": {"run": str(folder.relative_to(ROOT))}}


# ------------------------------------------------------------------------------------ generative planning (LLM)
VALIDATION_TYPES = {"VALIDATION_RESPONSE", "SUPERVISOR_DECISION", "REVISION_REQUEST"}


def decision_class(message: dict, calls: dict) -> str:
    """Classify a RECORDED message by what produced it. Nothing is inferred beyond the recorded fields."""
    if message["type"] == "MODEL_PROPOSAL":
        call = calls.get((message.get("payload") or {}).get("call_id")) or {}
        if call.get("data_kind") == "MODEL_OUTPUT" and message["payload"].get("status") == "VALID_SCHEMA":
            return "REAL_LLM_INFERENCE"
        if "SYNTHETIC" in str(call.get("data_kind")) or "SYNTHETIC" in str(message.get("decision_kind")):
            return "SYNTHETIC_MODEL_FIXTURE"
        return "MODEL_INFERENCE_ERROR"
    if message["type"] in VALIDATION_TYPES or message["sender"] in ("PlanningValidator", "OfflinePreparationValidator"):
        return "DETERMINISTIC_VALIDATION"
    return "HEURISTIC"


def generative_story(case_dir: Path, *, sid: str, origin: str) -> dict:
    mission = case_dir / "mission"
    pipeline = _load(case_dir / "pipeline.json") if (case_dir / "pipeline.json").exists() else {}
    request = _load(mission / "request.json") if (mission / "request.json").exists() else {}
    calls_raw = _jsonl(mission / "inference/calls.jsonl") if (mission / "inference/calls.jsonl").exists() else []
    calls = {c["call_id"]: c for c in calls_raw}
    messages = _jsonl(mission / "agents/messages.jsonl") if (mission / "agents/messages.jsonl").exists() else []
    manifest = _load(mission / "manifest.json") if (mission / "manifest.json").exists() else None
    summary = _load(mission / "inference/summary.json") if (mission / "inference/summary.json").exists() else {}
    selected = _load(mission / "inference/selected-intent.json") if (mission / "inference/selected-intent.json").exists() else None
    rows = []
    for m in messages:
        p = m.get("payload") or {}
        rows.append({"sequence": m.get("sequence"), "utc": m.get("timestamp"), "kind": m["type"], "from": m["sender"],
                     "to": m["recipient"], "task_id": m["task_id"], "revision": m["revision"], "vehicle_id": m.get("vehicle_id"),
                     "class": decision_class(m, calls), "plan_sha256": m.get("plan_sha256"),
                     "summary": {k: p[k] for k in ("status", "decision", "ordering", "points", "reasons", "action",
                                                    "point_sequence", "proposal", "error_class") if k in p}})
    # what the deterministic side did right after each model proposal of the same agent and task
    outcomes = []
    for i, m in enumerate(messages):
        if m["type"] != "MODEL_PROPOSAL":
            continue
        after = next((x for x in messages[i + 1:] if x["sender"] == m["sender"] and x["task_id"] == m["task_id"]
                      and x["type"] in ("PLAN_PROPOSAL", "REPLAN_PROPOSAL")), None)
        decision = next((x for x in messages[i + 1:] if x["type"] in VALIDATION_TYPES and x["task_id"] == m["task_id"]), None)
        call = calls.get(m["payload"].get("call_id")) or {}
        outcomes.append({"agent": m["sender"], "task_id": m["task_id"], "revision": m["revision"],
                         "class": decision_class(m, calls), "model_proposal": m["payload"].get("proposal"),
                         "schema_status": m["payload"].get("status"),
                         "deterministic_result": after and {"type": after["type"], "status": after["payload"].get("status")},
                         "next_supervisor_step": decision and {"type": decision["type"],
                                                               "decision": decision["payload"].get("decision")},
                         "consumed_as_intent": bool(selected and selected.get("call_id") == call.get("call_id")),
                         "call_id": call.get("call_id"), "duration_s": call.get("duration_s"), "usage": call.get("usage")})
    agents = list(agents_of(messages)) if messages else ["SupervisorAgent", "DroneAgent_drone_01", "DroneAgent_drone_02",
                                                            "RoverAgent_rover_01"]
    per_agent = {a: sum(1 for c in calls_raw if c.get("role") == a and c.get("data_kind") == "MODEL_OUTPUT") for a in agents}
    call_rows = [{"call_id": c["call_id"], "role": c.get("role"), "vehicle_id": c.get("vehicle_id"), "task_id": c.get("task_id"),
                  "revision": c.get("revision"), "status": c.get("status"), "data_kind": c.get("data_kind"),
                  "provider": c.get("provider"), "requested_model": c.get("requested_model"), "response_model": c.get("response_model"),
                  "transport": c.get("transport"), "duration_s": c.get("duration_s"), "usage": c.get("usage"),
                  "error_class": c.get("error_class"), "prompt_sha256": c.get("prompt_sha256"),
                  "response_sha256": c.get("response_sha256"),
                  "response_hash_verified": (hashlib.sha256((c.get("raw_text") or "").encode()).hexdigest() == c.get("response_sha256"))
                                            if c.get("raw_text") is not None else None,
                  "response_text": (c.get("raw_text") or "")[:1200]} for c in calls_raw]
    real = sum(1 for c in calls_raw if c.get("data_kind") == "MODEL_OUTPUT")
    providers = sorted({(c.get("provider"), c.get("response_model") or c.get("requested_model")) for c in calls_raw}, key=str)
    status = pipeline.get("status") or (manifest and "PLANNED") or "UNKNOWN"
    vehicles = {v["vehicle_id"]: {"vehicle_class": v["vehicle_class"], "task_id": v["task_id"], "plan_sha256": v["plan"]["sha256"],
                                  "validation": v.get("validation")} for v in (manifest or {}).get("vehicles", [])}
    return {"id": sid, "title": f"LLM · {case_dir.name}", "mode": "OFFLINE_VALIDATION", "presentation": "GENERATIVE_PLANNING",
            "planning_kind": "REAL_LLM_INFERENCE" if real else ("SYNTHETIC_MODEL_FIXTURE" if calls_raw else "HEURISTIC"),
            "banner": (f"Planificación con inferencia real ({real} respuestas de {', '.join(str(p[1]) for p in providers)}) "
                       "y validación determinista. Plan pendiente de autorización: no se ha ejecutado." if real else
                       "Control sin inferencia real: respuesta sintética o fallo de proveedor registrado. No es una salida del modelo."),
            "origin": origin, "case": case_dir.name, "status": status, "request": request.get("text"),
            "mission_id": (manifest or {}).get("mission_id") or request.get("mission_id"),
            "manifest_sha256": (manifest or {}).get("manifest_sha256"), "dependencies": (manifest or {}).get("dependencies"),
            "vehicles": vehicles, "providers": [{"provider": p[0], "model": p[1]} for p in providers],
            "inference_summary": summary, "real_model_responses": real, "calls_per_agent": per_agent,
            "agents_without_model_calls": [a for a, n in per_agent.items() if n == 0],
            "model_outcomes": outcomes, "calls": call_rows, "messages": rows,
            "selected_intent": selected, "verification": {"seals": [seal_status(GENERATIVE if GENERATIVE in case_dir.parents else LLM_RUN)]},
            "sources": {"run": str(case_dir.relative_to(ROOT))},
            "note": "Solo se muestran mensajes, llamadas y decisiones registrados; no hay razonamiento interno del modelo."}


def benchmark_story() -> dict:
    summary = _load(GENERATIVE / "comparison/summary.json")
    metrics = list(csv.DictReader(io.StringIO((GENERATIVE / "comparison/service-metrics.csv").read_text())))
    measurements = list(csv.DictReader(io.StringIO((GENERATIVE / "comparison/measurements.csv").read_text())))
    lineage = _load(GENERATIVE / "demo/lineage.json")
    ids = [r["call_id"] for r in metrics]
    by_variant = {}
    for r in metrics:
        by_variant[r["variant"]] = by_variant.get(r["variant"], 0) + 1
    demo_ids, demo_hash_ok = [], []
    for entry in lineage:
        f = GENERATIVE / "demo" / entry["case"] / "mission/inference/calls.jsonl"
        if f.exists() and entry.get("source_trial"):
            for c in _jsonl(f):
                demo_ids.append(c["call_id"])
                demo_hash_ok.append(hashlib.sha256((c.get("raw_text") or "").encode()).hexdigest() == c.get("response_sha256"))
    variants = {"A": "Supervisor anterior, reparaciones centrales (heurístico)", "B": "Jerarquía heurística actual",
                "C": "Jerarquía + LLM sin reparación", "D": "Jerarquía + LLM con reparación generativa"}
    table = [{"variant": v, "description": d, **{k: summary[v].get(k) for k in (
        "tp", "tn", "fp", "fn", "accuracy", "recall", "precision", "recovery_rate", "median_total_s", "actual_model_responses",
        "response_contract_violations", "provider_errors", "first_repetition_accuracy_wilson95")},
        "prompt_tokens": summary[v]["tokens"]["prompt_tokens"], "completion_tokens": summary[v]["tokens"]["completion_tokens"]}
        for v, d in variants.items()]
    return {"id": "llm-benchmark", "title": "Comparación científica: heurísticas frente a LLM", "mode": "OFFLINE_VALIDATION",
            "presentation": "BENCHMARK", "planning_kind": "REAL_LLM_INFERENCE",
            "banner": "Benchmark registrado (6 escenarios × 4 variantes × 3 repeticiones = 72 ensayos). Las heurísticas y el LLM con "
                      "reparación empatan en calidad; el LLM tarda mucho más. No es una prueba unitaria ni un vuelo.",
            "status": "OBSERVED", "table": table, "trials": len(measurements),
            "traceability": {"service_metric_rows": len(metrics), "unique_call_ids": len(set(ids)),
                             "all_model_output": all(r["data_kind"] == "MODEL_OUTPUT" for r in metrics),
                             "response_models": sorted({r["response_model"] for r in metrics}), "per_variant": by_variant,
                             "demo_trial_calls": len(demo_ids), "demo_calls_in_benchmark": all(i in set(ids) for i in demo_ids),
                             "demo_response_hashes_verified": all(demo_hash_ok) if demo_hash_ok else None,
                             "raw_archive": _load(GENERATIVE / "comparison/raw-archive.json")},
            "cases": sorted({m["case"] for m in measurements}),
            "figures": sorted(p.name for p in FIGURES["benchmark"].glob("*.png")),
            "verification": {"seals": [seal_status(GENERATIVE)]},
            "sources": {"run": str((GENERATIVE / "comparison").relative_to(ROOT))},
            "reading": ["A, B y D: 9/9 factibles aceptados y 9/9 inviables rechazados; C: 3/9 factibles (sin reparación).",
                        "D recupera frente a C, pero no mejora la calidad frente a A o B.",
                        "Mediana total: A 0,144 s, B 0,152 s, C 7,9 s, D 10,1 s (incluye la inferencia).",
                        "0 violaciones del contrato de respuesta en las 228 respuestas reales: mide formato, no ausencia de errores semánticos.",
                        "Seis escenarios elegidos a mano: los intervalos de Wilson son descriptivos, no una garantía poblacional."]}



def figure(benchmark: str, name: str) -> bytes:
    """Original PNG of a sealed benchmark, served read-only by exact file name (no paths)."""
    folder = FIGURES[benchmark]
    if "/" in name or not name.endswith(".png") or name not in {p.name for p in folder.glob("*.png")}:
        raise KeyError(name)
    return (folder / name).read_bytes()


def strategy_story() -> dict:
    """The extended evaluation (five strategies), kept as its OWN experiment with its own denominators."""
    a = STRATEGY / "analysis"
    summary = _load(a / "strategy-summary.json")
    review = list(csv.DictReader(io.StringIO((a / "case-review.csv").read_text())))
    latency = list(csv.DictReader(io.StringIO((a / "new-matched-cases.csv").read_text())))
    lexical = _load(STRATEGY / "lexical-control.json")
    names = {"A": "Centralizada (heurística)", "B": "Jerárquica heurística", "C": "Jerárquica LLM sin reparación",
             "D": "Jerárquica LLM con reparación", "E": "Híbrida selectiva (B y, solo si falta el rover pedido, D)"}
    plan_cases = summary["A"]["strata"]["PLAN"]["cases"]
    reject_cases = summary["A"]["strata"]["REJECT"]["cases"]
    table = []
    for v, name in names.items():
        x, mp = summary[v], summary[v]["metrics_by_provenance"]
        table.append({"variant": v, "description": name, "uses_model": bool(x["model_calls"]),
                      "plan_correct": x["strata"]["PLAN"]["correct"], "plan_total": x["strata"]["PLAN"]["unique_cases"],
                      "plan_wilson95": x["strata"]["PLAN"]["wilson95"],
                      "reject_correct": x["strata"]["REJECT"]["correct"], "reject_total": x["strata"]["REJECT"]["unique_cases"],
                      "tp": x["tp"], "fn": x["fn"], "tn": x["tn"], "fp": x["fp"],
                      "binary_accuracy": x["binary_accuracy"], "binary_wilson95": x["binary_accuracy_wilson95"],
                      "reused_model_responses": sum(m["model_calls"] for k, m in mp.items() if k.startswith("ARCHIVED")),
                      "new_model_responses": sum(m["model_calls"] for k, m in mp.items() if k.startswith("NEW_REAL")),
                      "prompt_hash_mismatches": sum(m["prompt_hash_mismatches"] for m in mp.values()),
                      "tokens": x["tokens"]})
    matrix = {}
    for r in review:
        if r["case"] in plan_cases + reject_cases:
            matrix.setdefault(r["case"], {"expected": r["expected"], "criterion": r["criterion"], "results": {}})
            matrix[r["case"]]["results"][r["variant"]] = {"observed": json.loads(r["observed"]),
                                                          "correct": r["discrepancy"] == "False"}
    ok = lambda case, v: matrix[case]["results"][v]["correct"]
    llm_fails = [{"case": c, "llm_wrong": [v for v in "CD" if not ok(c, v)], "heuristic_right": [v for v in "AB" if ok(c, v)],
                  "criterion": matrix[c]["criterion"]}
                 for c in plan_cases if any(not ok(c, v) for v in "CD") and all(ok(c, v) for v in "AB")]
    heuristic_fails = [{"case": c, "heuristic_wrong": [v for v in "AB" if not ok(c, v)], "right": [v for v in "CDE" if ok(c, v)],
                        "criterion": matrix[c]["criterion"]}
                       for c in plan_cases if any(not ok(c, v) for v in "AB")]
    lat = [{"case": r["case"], **{v: {"median_s": float(r[f"{v}_median_s"]), "calls": int(r[f"{v}_calls"]),
                                      "outcomes": json.loads(r[f"{v}_outcomes"])} for v in "ABCDE"}} for r in latency]
    new_total = sum(t["new_model_responses"] for t in table)
    reused_total = sum(t["reused_model_responses"] for t in table)
    return {"id": "llm-strategy-benchmark", "title": "Evaluación ampliada: cinco estrategias", "mode": "OFFLINE_VALIDATION",
            "presentation": "STRATEGY_BENCHMARK", "planning_kind": "REAL_LLM_INFERENCE",
            "banner": (f"Experimento distinto del benchmark anterior: {len(plan_cases)} casos factibles y {len(reject_cases)} negativos "
                       f"de primera repetición. {new_total} respuestas Qwen nuevas y {reused_total} reutilizadas del benchmark "
                       "anterior. No es un vuelo ni una prueba unitaria."),
            "status": "OBSERVED", "table": table, "plan_cases": plan_cases, "reject_cases": reject_cases, "matrix": matrix,
            "llm_fails_heuristic_right": llm_fails, "heuristic_fails": heuristic_fails, "latency": lat,
            "lexical_control": {"status": lexical["status"], "external_check": lexical["external_check"],
                                "total_s": lexical["total_s"], "model_calls": lexical["metrics"]["model_calls"]},
            "responses": {"previous_benchmark_real": 228, "new_real": new_total, "reused_in_this_matrix": reused_total,
                          "in_this_matrix": new_total + reused_total, "distinct_real_overall": 228 + new_total,
                          "note": "Las reutilizadas son respuestas del benchmark anterior: no se suman de nuevo."},
            "figures": sorted(p.name for p in FIGURES["strategy"].glob("*.png")),
            "verification": {"seals": [seal_status(STRATEGY)]},
            "sources": {"run": str(STRATEGY.relative_to(ROOT))},
            "reading": [
                "Casos factibles: A 6/7, B 6/7, C 4/7, D 6/7, E 7/7. Los 2 negativos los rechazan las cinco.",
                "El 7/7 de E se debe solo a B_paraphrase, una paráfrasis que una regla léxica determinista también "
                f"resuelve sin modelo ({lexical['total_s']:.3f} s): no demuestra superioridad general del LLM ni de la híbrida.",
                "El LLM falla donde la heurística acierta: E_energy_assignment (C y D insisten en una asignación "
                "energéticamente inviable), F_unavailable e I_route_alternatives (C, sin reparación).",
                "Con 7 y 2 casos, los intervalos de Wilson son anchos (p. ej. 6/7: [0,487; 0,974]); casos elegidos a mano, sin revisión externa.",
                "La inferencia añade varios segundos por misión y no mejora distancias ni makespan de los planes completos.",
                "Pendiente: el registro de prompts fallidos guarda el hash del prompt anterior en 4 controles de proveedor "
                "(prompt_hash_mismatches); no afecta a las respuestas aceptadas y no se corrige retroactivamente."]}


def _observation_dirs() -> list[Path]:
    """Recorded timelines: the sealed scenarios plus any folder listed in TFG_OBSERVATION_TIMELINES (read-only)."""
    import os
    dirs = sorted(p.parent for p in OBSERVATION.glob("*/timeline.jsonl")) if OBSERVATION.exists() else []
    dirs += sorted(p.parent for p in ADAPTATION.glob("*/cycle/timeline.jsonl")) if ADAPTATION.exists() else []
    for extra in filter(None, os.environ.get("TFG_OBSERVATION_TIMELINES", "").split(os.pathsep)):
        dirs += sorted(p.parent for p in Path(extra).glob("*/timeline.jsonl"))
    return dirs


def observation_story(folder: Path) -> dict:
    from mission_control.observation import mission_observation as mo
    events = _jsonl(folder / "timeline.jsonl")
    summary = _load(folder / "timeline-summary.json")
    problems = {e["event_id"]: mo.validate(e) for e in events if mo.validate(e)}
    by_id = {e["event_id"]: e for e in events}
    rows = []
    for e in events:
        p = e["payload"]
        rows.append({"sequence": e["sequence"], "kind": e["kind"], "provenance": e["provenance"],
                     "clock": e["clock"], "vehicle_id": e["vehicle_id"], "recipient": e["recipient"],
                     "plan_version": e["plan_version"], "plan_sha256": e["plan_sha256"],
                     "manifest_sha256": e["manifest_sha256"], "authorization_required": e["authorization_required"],
                     "caused_by": e["caused_by"] and {"sequence": by_id.get(e["caused_by"], {}).get("sequence"),
                                                      "kind": by_id.get(e["caused_by"], {}).get("kind")},
                     "payload": p, "source": e["source"], "event_id": e["event_id"]})
    versions = [r for r in rows if r["kind"] == "PLAN_VERSION"]
    outcome = next((r for r in rows if r["kind"] == "OUTCOME"), None)
    clock = _load(folder / "clock-report.json") if (folder / "clock-report.json").exists() else None
    sc = summary["scenario"]
    banners = {"REPLAY": "Reproducción de eventos registrados: no es una ejecución en directo.",
               "SYNTHETIC": "Escenario declarado (sintético) entregado al Supervisor real ejecutado offline. No hay telemetría real."}
    adaptation = _adaptation_summary(rows) if sc.get("engine") else None
    return {"id": "obs-" + sc["id"], "title": sc["title"], "mode": sc["mode"], "presentation": "OBSERVATION_TIMELINE",
            "adaptation": adaptation,
            "banner": f"{banners.get(sc['mode'], '')} Fuente: {sc['source_kind']}. Contrato tfg.mission-observation/1.",
            "status": outcome and outcome["payload"].get("global"), "scenario": sc, "rows": rows, "versions": versions,
            "outcome": outcome, "clock_report": clock, "invalid_events": problems,
            "provenance": summary["provenance"], "kinds": summary["kinds"],
            "timeline_sha256_ok": _sha(folder / "timeline.jsonl") == summary["timeline_sha256"],
            "verification": {"seals": [seal_status(d) for d in (folder.parent, folder.parent.parent)
                                       if (d / "SHA256SUMS").exists()][:1]},
            "sources": {"run": str(folder.relative_to(ROOT)) if ROOT in folder.parents else str(folder)}}


def _adaptation_summary(rows: list[dict]) -> dict:
    """What the engine did, read from its recorded timeline rows (nothing recomputed or inferred)."""
    inputs = [r for r in rows if r["kind"] in ("VEHICLE_STATE", "VEHICLE_AVAILABILITY") and r["provenance"] != "OFFLINE_REAL_CODE"]
    analysis = next((r for r in rows if r["kind"] == "MISSION_STATE" and "labels" in r["payload"]), None)
    outcome = next((r for r in rows if r["kind"] == "OUTCOME"), None)
    versions = [r for r in rows if r["kind"] == "PLAN_VERSION"]
    labels = (analysis or {}).get("payload", {}).get("labels", {})
    return {"observation": [{"vehicle_id": r["vehicle_id"], "provenance": r["provenance"], "fields": {k: v for k, v in r["payload"].items()
                                                                                                     if k not in ("profile", "derived", "completion_result")},
                             "derived": r["payload"].get("derived"), "has_completion_result": "completion_result" in r["payload"]} for r in inputs],
            "affected": {v: l for v, l in labels.items() if l},
            "completed_tasks": (outcome or {}).get("payload", {}).get("completed_tasks_preserved", []),
            "pending_tasks": (analysis or {}).get("payload", {}).get("pending_tasks", []),
            "consulted": sorted({r["recipient"] for r in rows if r["kind"] == "DELIVERY" and r["recipient"]}
                                | {r["payload"].get("proposed_by") for r in rows if r["kind"] == "REVISION_PROPOSAL"} - {None}),
            "alternatives": [r["payload"] for r in rows if r["kind"] == "REVISION_PROPOSAL"],
            "validations": [r["payload"] for r in rows if r["kind"] == "REVISION_DECISION"],
            "versions": [{"version": v["plan_version"], "mission_id": v["source"]["path"], "manifest_sha256": v["manifest_sha256"],
                          "plans": v["payload"]["vehicles"], "tasks": v["payload"].get("tasks"),
                          "superseded_by": v["payload"].get("superseded_by")} for v in versions],
            "previous_approvals": (outcome or {}).get("payload", {}).get("previous_approvals"),
            "authorization_required": (outcome or {}).get("authorization_required"),
            "result": (outcome or {}).get("payload", {}).get("global"), "reason": (outcome or {}).get("payload", {}).get("reason"),
            "commands_sent": (outcome or {}).get("payload", {}).get("commands_sent")}


def adaptation_compare_story() -> dict:
    """Nominal versus adapted cycle of the same request, side by side (both recorded by the real engine)."""
    pick = {}
    for f in _observation_dirs():
        sc = _load(f / "timeline-summary.json")["scenario"]
        if sc.get("engine"):
            pick[sc["case"]] = observation_story(f)
    cases = [c for c in ("nominal", "A-drone-unavailable", "B-no-viable-option") if c in pick]
    return {"id": "adapt-compare", "title": "Comparación: misión nominal frente a misiones adaptadas", "mode": "SYNTHETIC",
            "presentation": "ADAPTATION_COMPARE", "status": "COMPARISON",
            "banner": "Ciclos registrados del motor de adaptación real con observaciones declaradas y un resultado simulado reproducido. Sin comandos ni SITL.",
            "cases": [{"case": c, "title": pick[c]["title"], "story_id": pick[c]["id"], **pick[c]["adaptation"]} for c in cases],
            "verification": {"seals": [seal_status(ADAPTATION)] if (ADAPTATION / "SHA256SUMS").exists() else []},
            "sources": {"run": str(ADAPTATION.relative_to(ROOT))}}


HOLDS = ROOT / "evaluation/plan_hold_20261129"


def _hold_dirs() -> list[Path]:
    return sorted(f.parent for f in HOLDS.glob("*/hold-view.json")) if HOLDS.exists() else []


def hold_story(folder: Path) -> dict:
    """tfg.plan-hold/1 states of one recorded case: four separate facts, as recorded (nothing recomputed here)."""
    v = _load(Path(folder) / "hold-view.json")
    return {"id": "hold-" + v["case"], "title": v["title"], "mode": "REPLAY" if v["case"].startswith("C") else "SYNTHETIC",
            "presentation": "PLAN_HOLD", "status": v["states"]["hold_status"],
            "banner": "Retención lógica de nuevos inicios (tfg.plan-hold/1). Registros offline con el adaptador determinista; "
                      "sin MAVLink ni SITL. " + v["authentication_in_repository"],
            "view": v, "verification": {"seals": [seal_status(HOLDS)] if (HOLDS / "SHA256SUMS").exists() else []},
            "sources": {"run": str(Path(folder).relative_to(ROOT))}}


def stories() -> list[dict]:
    rows = [{"id": f"real-sitl-{FLIGHT_ID}", "mode": "REAL_SITL", "presentation": "RECORDED_EVIDENCE_REPLAY",
             "title": "Primera misión de los agentes en ArduPilot SITL (EXE-240672bc97e8)", "status": "COMPLETED"}]
    for f in sorted(p for p in (INTEGRATION.iterdir() if INTEGRATION.is_dir() else []) if (p / "integrated-result.json").exists()):
        d = _load(f / "integrated-result.json")
        rows.append({"id": f.name, "mode": d["mode"], "presentation": "RECORDED_INTEGRATED_RUN",
                     "title": f"{d['mode']} · {d['scenario']}", "status": d["status"]})
    for sid, folder, origin in _generative_sources():
        pipe = _load(folder / "pipeline.json") if (folder / "pipeline.json").exists() else {}
        rows.append({"id": sid, "mode": "OFFLINE_VALIDATION", "presentation": "GENERATIVE_PLANNING",
                     "title": f"LLM · {folder.name} ({origin})", "status": pipe.get("status", "?")})
    if (GENERATIVE / "comparison/summary.json").exists():
        rows.append({"id": "llm-benchmark", "mode": "OFFLINE_VALIDATION", "presentation": "BENCHMARK",
                     "title": "Comparación científica heurísticas / LLM (72 ensayos)", "status": "OBSERVED"})
    if (STRATEGY / "analysis/strategy-summary.json").exists():
        rows.append({"id": "llm-strategy-benchmark", "mode": "OFFLINE_VALIDATION", "presentation": "STRATEGY_BENCHMARK",
                     "title": "Evaluación ampliada: cinco estrategias", "status": "OBSERVED"})
    for f in _observation_dirs():
        sc = _load(f / "timeline-summary.json")["scenario"]
        rows.append({"id": "obs-" + sc["id"], "mode": sc["mode"], "presentation": "OBSERVATION_TIMELINE",
                     "title": sc["title"], "status": "TIMELINE"})
    if ADAPTATION.exists() and any(ADAPTATION.glob("*/cycle/timeline.jsonl")):
        rows.append({"id": "adapt-compare", "mode": "SYNTHETIC", "presentation": "ADAPTATION_COMPARE",
                     "title": "Comparación: misión nominal frente a misiones adaptadas", "status": "COMPARISON"})
    for f in _hold_dirs():
        s = hold_story(f)
        rows.append({k: s[k] for k in ("id", "mode", "presentation", "title", "status")})
    demo = {f"real-sitl-{FLIGHT_ID}": "A · Misión heurística: replay del vuelo REAL_SITL",
            "llm-run-nominal": "B · Misión generada con LLM y validada offline",
            "llm-run-reorder": "C · Fallo y replanificación generativa",
            "llm-benchmark": "D1 · Comparación científica: benchmark anterior (4 variantes, 72 ensayos)",
            "llm-strategy-benchmark": "D2 · Comparación científica: evaluación ampliada (5 estrategias)"}
    for r in rows:
        r["demo"] = demo.get(r["id"])
    return sorted(rows, key=lambda r: (r["demo"] is None, r["demo"] or ""))


def _generative_sources():
    """(story id, folder, origin) of every recorded generative case: this candidate's run and the sealed trials."""
    out = []
    if (LLM_RUN / "fresh-run-2-nominal/mission").exists():
        out.append(("llm-run-nominal", LLM_RUN / "fresh-run-2-nominal", "ejecución de integración"))
    for f in sorted((LLM_RUN / "fresh-run-2").glob("*/mission")) if (LLM_RUN / "fresh-run-2").exists() else []:
        if f.parent.name != "nominal":
            out.append((f"llm-run-{f.parent.name}", f.parent, "ejecución de integración"))
    for f in sorted((GENERATIVE / "demo").glob("*/mission")) if (GENERATIVE / "demo").exists() else []:
        out.append((f"llm-trial-{f.parent.name}", f.parent, "ensayo del benchmark"))
    return out


def story(sid: str) -> dict:
    if sid == f"real-sitl-{FLIGHT_ID}":
        return flight_story()
    if sid == "llm-benchmark":
        return benchmark_story()
    if sid == "llm-strategy-benchmark":
        return strategy_story()
    if sid == "adapt-compare":
        return adaptation_compare_story()
    for f in _hold_dirs():
        if sid == "hold-" + f.name:
            return hold_story(f)
    for f in _observation_dirs():
        if "obs-" + _load(f / "timeline-summary.json")["scenario"]["id"] == sid:
            return observation_story(f)
    for gid, folder, origin in _generative_sources():
        if gid == sid:
            return generative_story(folder, sid=sid, origin=origin)
    folder = INTEGRATION / sid
    if folder.parent != INTEGRATION or not (folder / "integrated-result.json").exists():
        raise KeyError(sid)
    return mode_story(folder)


# --------------------------------------------------------------------------------------------------- exports
def _csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()})
    return buf.getvalue()


def export(out: Path, sid: str = f"real-sitl-{FLIGHT_ID}") -> dict:
    """JSON + CSV files in a NEW folder. Time-series CSVs start with t_s (seconds) for PlotJuggler (Data > Load CSV)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    s = story(sid)
    files = {"story.json": json.dumps(s, indent=2, ensure_ascii=False, default=str)}
    if s["mode"] == "REAL_SITL" and s["presentation"] == "RECORDED_EVIDENCE_REPLAY":
        files["metrics.json"] = json.dumps(s["metrics"], indent=2, default=str)
        files["phases.csv"] = _csv(s["metrics"]["phases"])
        files["vehicles.csv"] = _csv([{"vehicle_id": k, **v} for k, v in s["metrics"]["vehicles"].items()])
        files["waypoints.csv"] = _csv([{"vehicle_id": vid, **{k: w[k] for k in ("step", "kind", "closest_m", "tolerance_m", "reached",
                                                                                  "max_speed_mps", "speed_limit_mps", "within_absolute_limit", "t_adapter_s")}}
                                       for vid, v in s["vehicles"].items() for w in v["waypoints"]])
        files["timeline.csv"] = _csv([{k: e.get(k) for k in ("utc", "lane", "kind", "from", "to", "vehicle_id", "task_id",
                                                              "status", "plan_sha256", "source")} for e in s["timeline"]])
        for vid, tr in s["trajectories"].items():
            files[f"trajectory_{vid}.csv"] = _csv([{"t_s": p["t"], "east_m": p["east_m"], "north_m": p["north_m"],
                                                    "alt_m": p["alt_m"], "speed_mps": p["speed_mps"]} for p in tr["executed"]])
    for name, text in files.items():
        (out / name).write_text(text)
    manifest = {"schema": "tfg.mission-story-export/1", "story": sid, "mode": s["mode"], "presentation": s["presentation"],
                "data_kind_note": "values come from recorded evidence of the stated mode; nothing is presented as live",
                "opik": {"status": "DRY_RUN_NOT_SENT", "reused": s.get("exports_reused")},
                "files_sha256": {n: _sha(out / n) for n in files}}
    (out / "export-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export"); e.add_argument("--out", type=Path, required=True)
    e.add_argument("--story", default=f"real-sitl-{FLIGHT_ID}")
    sub.add_parser("list")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        print(json.dumps(stories(), indent=2))
    else:
        print(json.dumps(export(args.out, args.story), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
