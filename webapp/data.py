"""Read-only data layer of the mission web viewer. Reuses the supervisor readers; never executes anything.

Sources (configurable): supervisor missions (TFG_SUPERVISOR_OUT, default ~/tfg-supervisor-runs/out), rover
lifecycle records (controller checkout) and recorded rover telemetry (rover_demo_evidence runtime/host files).
The replay uses ONLY recorded odometry (observer trace.jsonl) and the controller's own leg records.
"""
from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path

from multiagent.supervisor import mission_report as mr
from multiagent.supervisor import plan_dispatch as pd

OUT = Path(os.environ.get("TFG_SUPERVISOR_OUT", Path.home() / "tfg-supervisor-runs/out"))
CONTROLLER = Path(os.environ.get("TFG_ROVER_CONTROLLER_ROOT", "/home/joelm/TFG/Agentic_Drone_Mission_Control"))
EVIDENCE = Path(os.environ.get("TFG_ROVER_EVIDENCE", "/home/joelm/TFG/rover_demo_evidence/20261124"))
MISSION_ID = re.compile(r"^SUP-\d{8}T\d{6}Z-[0-9a-f]{10}$")
SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# Our states -> SafeFlight Android MissionStatus (PENDING, APPROVED, RUNNING, COMPLETED, FAILED, CANCELLED)
ANDROID_STATUS = {"PLANNED": "PENDING", "APPROVED": "APPROVED", "EXECUTING": "RUNNING", "COMPLETED": "COMPLETED",
                  "FAILED": "FAILED", "ABORTED": "CANCELLED", "INCOMPLETE": "FAILED"}


def _json(path):
    return json.loads(Path(path).read_bytes())


def rover_sessions() -> list[str]:
    root = CONTROLLER / "missions/generated/simulation_lifecycle"
    out = []
    for p in sorted(root.glob("*/operation.json")) if root.is_dir() else []:
        try:
            op = _json(p)
        except ValueError:
            continue
        if "control_contract" in (op.get("scope") or {}) and SESSION_ID.fullmatch(p.parent.name):
            host = EVIDENCE / "host-transcripts" / p.parent.name
            if (p.parent / "trial-result.json").exists() or (host / "control-report.json").exists():
                out.append(p.parent.name)
    return out


def rover_sources(sid: str) -> dict:
    life = CONTROLLER / "missions/generated/simulation_lifecycle" / sid
    host = EVIDENCE / "host-transcripts" / sid
    return {"rover_01": {"operation": life / "operation.json",
                         "trial": life / "trial-result.json" if (life / "trial-result.json").exists() else None,
                         "control": host / "control-report.json" if (host / "control-report.json").exists() else None,
                         "guid": host / "guid-timeout-result.json" if (host / "guid-timeout-result.json").exists() else None}}


def plan_executions() -> dict[str, str]:
    """rover.plan SHA-256 -> the latest protected rover session whose START scope bound EXACTLY those bytes.

    The binding is the plan hash inside the operator-authorized scope (route_contract), never a name or a date: a
    supervisor mission is shown as executed only by a real session of its own plan."""
    out = {}
    for sid in rover_sessions():
        op = _json(CONTROLLER / "missions/generated/simulation_lifecycle" / sid / "operation.json")
        rc = (op.get("scope") or {}).get("route_contract") or {}
        sha = rc.get("plan_sha256") or (rc.get("route") or {}).get("plan_sha256")
        if sha and op.get("state") == "FINISHED":
            prev = out.get(sha)
            if prev is None or (op.get("finished_at") or "") > prev[1]:
                out[sha] = (sid, op.get("finished_at") or "")
    return {k: v[0] for k, v in out.items()}


def _mission_sources(d: Path, executions: dict) -> tuple[dict, dict]:
    """(vehicle_sources, {vehicle_id: session}) for the vehicles of a supervisor mission that were executed."""
    sources, sessions = {}, {}
    for v in _json(d / "manifest.json")["vehicles"]:
        sid = executions.get((v.get("plan") or {}).get("sha256"))
        if sid and v["vehicle_id"].startswith("rover_"):
            sources[v["vehicle_id"]] = rover_sources(sid)["rover_01"]
            sessions[v["vehicle_id"]] = sid
    return sources, sessions


def list_missions() -> list[dict]:
    executions = plan_executions()
    rows = []
    for d in sorted(OUT.glob("SUP-*"), reverse=True) if OUT.is_dir() else []:
        if not (MISSION_ID.fullmatch(d.name) and (d / "manifest.json").exists()):
            continue
        man = _json(d / "manifest.json"); glob = _json(d / "results/global_result.json") if (d / "results/global_result.json").exists() else {}
        req = _json(d / "request.json") if (d / "request.json").exists() else {}
        state = "PLANNED" if glob.get("status", "").startswith("PLANNED") else glob.get("status", "PLANNED")
        sources, sessions = _mission_sources(d, executions)
        if sources:   # executed: the state comes from the real session evidence, never from the plan
            state = mr.build_report(d, vehicle_sources=sources)["global"]
        rows.append({"id": d.name, "kind": "SUPERVISOR_MISSION", "created_at": man.get("created_at"),
                     "vehicles": [v["vehicle_id"] for v in man["vehicles"]], "state": state,
                     "android_status": ANDROID_STATUS.get(state, "PENDING"), "data_kind": man.get("data_kind"),
                     "provider": (req.get("intent_provenance") or {}).get("provider"), "result": glob.get("status"),
                     "executed_by": sessions or None})
    rows.extend(multi_vehicle_runs())
    for sid in rover_sessions():
        rep = mr.build_report(vehicle_sources=rover_sources(sid), mission_id=f"ROVER-{sid}", scenario="ROVER_SESSION")
        op = _json(CONTROLLER / "missions/generated/simulation_lifecycle" / sid / "operation.json")
        rows.append({"id": sid, "kind": "ROVER_SESSION", "created_at": op.get("finished_at") or op.get("started_at"),
                     "vehicles": ["rover_01"], "state": rep["global"], "android_status": ANDROID_STATUS.get(rep["global"]),
                     "data_kind": "REAL_SITL_SESSION", "provider": None,
                     "result": rep["vehicles"][0]["execution"].get("kind")})
    return rows


RUN_ID = re.compile(r"^(SUP-\d{8}T\d{6}Z-[0-9a-f]{10})__(EXE-[0-9a-f]{12})$")
RUNS = OUT / "multi_vehicle_runs"


def multi_vehicle_runs() -> list[dict]:
    rows = []
    for d in sorted(RUNS.glob("SUP-*__EXE-*"), reverse=True) if RUNS.is_dir() else []:
        if RUN_ID.fullmatch(d.name) and (d / "run.json").exists():
            run = _json(d / "run.json")
            rows.append({"id": d.name, "kind": "MULTI_VEHICLE_RUN", "created_at": run["decisions"][0]["at"] if run["decisions"] else None,
                         "vehicles": sorted(run["vehicles"]), "state": run["global"],
                         "android_status": ANDROID_STATUS.get(run["global"], "PENDING"), "data_kind": run["data_kind"],
                         "provider": None, "result": f"{run['execution_id']} (mission {run['mission_id']})"})
    return rows


def run_detail(rid: str) -> dict:
    m = RUN_ID.fullmatch(rid)
    if not m:
        raise KeyError(rid)
    run = _json(RUNS / rid / "run.json")
    mission = OUT / m.group(1)
    dispatch = pd.dispatch_mission(mission)
    routes = [{"vehicle_id": v["vehicle_id"], "vehicle_class": v.get("vehicle_class"),
               "points": [w["gazebo_xy"] for w in (v.get("validation") or {}).get("waypoints") or []],
               "plan_file": Path(v["plan_path"]).name, "plan_sha256": v["plan_sha256"]} for v in dispatch["vehicles"]]
    states = {k: v["status"] for k, v in run["vehicles"].items()}
    summary = (f"Ejecución {run['execution_id']} de la misión {run['mission_id']}: {run['global']} "
               f"({run['data_kind']}). " + ", ".join(f"{k}: {v}" for k, v in states.items()) + ". "
               + ("Adaptadores simulados deterministas: no es una ejecución en SITL." if run["data_kind"] == "SIMULATED_ADAPTER" else ""))
    report = {"mission_id": f"RUN {run['mission_id']} · {run['execution_id']}", "global": run["global"], "summary_es": summary,
              "vehicles": [{"vehicle_id": k, "vehicle_class": (v.get("binding") or {}).get("vehicle_class"),
                            "validation": "VALIDATED" if v["status"] != "REFUSED" else "REFUSED", "state": v["status"],
                            "execution": {"state": v["status"], "metrics": {
                                "duration_s": (v.get("result") or {}).get("duration_s"),
                                "path_m": (v.get("result") or {}).get("path_m"),
                                "wall_duration_s": v.get("wall_duration_s"), "samples": v.get("samples"),
                                "analysis_status": (v.get("experimental_analysis") or {}).get("status")}}}
                           for k, v in run["vehicles"].items()],
              "decisions": run["decisions"]}
    return {"id": rid, "report": report, "planned_routes": routes, "replay": None, "executed_by": None, "run": run}


def mission_detail(mid: str) -> dict:
    if RUN_ID.fullmatch(mid):
        return run_detail(mid)
    if MISSION_ID.fullmatch(mid):
        d = OUT / mid
        sources, sessions = _mission_sources(d, plan_executions())
        rep = mr.build_report(d, vehicle_sources=sources)
        dispatch = pd.dispatch_mission(d)
        routes = [{"vehicle_id": v["vehicle_id"], "vehicle_class": v.get("vehicle_class"),
                   "points": [w["gazebo_xy"] for w in (v.get("validation") or {}).get("waypoints") or []],
                   "plan_file": Path(v["plan_path"]).name, "plan_sha256": v["plan_sha256"]} for v in dispatch["vehicles"]]
        rover = sessions.get("rover_01")
        if rover:   # the planned route starts at the accredited start the session drove from
            op = _json(CONTROLLER / "missions/generated/simulation_lifecycle" / rover / "operation.json")
            start = ((op["scope"].get("route_contract") or {}).get("route") or {}).get("start_xy")
            for r in routes:
                if r["vehicle_id"] == "rover_01" and start:
                    r["points"] = [start] + r["points"]
        return {"id": mid, "report": rep, "planned_routes": routes, "executed_by": sessions or None,
                "replay": f"/api/replay/{rover}" if rover else None}
    if SESSION_ID.fullmatch(mid):
        rep = mr.build_report(vehicle_sources=rover_sources(mid), mission_id=f"ROVER-{mid}", scenario="ROVER_SESSION")
        op = _json(CONTROLLER / "missions/generated/simulation_lifecycle" / mid / "operation.json")
        route = ((op.get("scope") or {}).get("route_contract") or {}).get("route")
        start = route["start_xy"] if route else None
        points = [start] + [[w["x_m"], w["y_m"]] for w in route["waypoints"]] if route else []
        return {"id": mid, "report": rep, "replay": f"/api/replay/{mid}",
                "planned_routes": [{"vehicle_id": "rover_01", "vehicle_class": "ArduRover", "points": points,
                                    "plan_sha256": route and route["plan_sha256"]}] if route else []}
    raise KeyError(mid)


def plan_bytes(mid: str, name: str) -> bytes:
    run = RUN_ID.fullmatch(mid)
    if run:   # a multi-vehicle run serves the plans of its own mission
        mid = run.group(1)
    if not (MISSION_ID.fullmatch(mid) and re.fullmatch(r"[A-Za-z0-9_.-]+\.plan", name)):
        raise KeyError(name)
    p = OUT / mid / "plans" / name
    if not p.is_file():
        raise KeyError(name)
    return p.read_bytes()


def replay(sid: str, *, max_points: int = 1500) -> dict:
    """Recorded odometry (observer) as a timeline + the controller's leg arrivals as events. Times are seconds
    from the first recorded odometry sample (host/container monotonic clock, same kernel)."""
    if not SESSION_ID.fullmatch(sid):
        raise KeyError(sid)
    trace = EVIDENCE / "runtime" / sid / "trace.jsonl"
    rows = []
    for line in trace.read_text().splitlines() if trace.exists() else []:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("kind") == "odometry" and all(isinstance(r.get(k), (int, float)) for k in ("monotonic", "x", "y")):
            rows.append(r)
    if not rows:
        return {"session": sid, "source": str(trace), "samples": [], "events": [], "duration_s": 0.0}
    t0 = rows[0]["monotonic"]
    step = max(1, math.ceil(len(rows) / max_points))
    samples = [{"t": round(r["monotonic"] - t0, 3), "x": r["x"], "y": r["y"], "yaw": r.get("yaw"),
                "speed": r.get("speed")} for r in rows[::step]]
    if samples[-1]["t"] != round(rows[-1]["monotonic"] - t0, 3):
        r = rows[-1]; samples.append({"t": round(r["monotonic"] - t0, 3), "x": r["x"], "y": r["y"], "yaw": r.get("yaw"), "speed": r.get("speed")})
    events = []
    host = EVIDENCE / "host-transcripts" / sid
    life = CONTROLLER / "missions/generated/simulation_lifecycle" / sid
    report = _json(life / "trial-result.json") if (life / "trial-result.json").exists() else (
        _json(host / "control-report.json") if (host / "control-report.json").exists() else None)
    for leg in (report or {}).get("legs") or []:
        s = leg.get("samples") or []
        if s and "received_monotonic_s" in s[-1]:
            events.append({"t": round(s[-1]["received_monotonic_s"] - t0, 3), "type": "WAYPOINT",
                           "label": f"WP{leg['leg']} {leg['status']} (error {leg.get('arrival_error_m', 0):.3f} m)"})
    single = (report or {}).get("samples") or []
    if single and not events and "received_monotonic_s" in single[-1]:
        events.append({"t": round(single[-1]["received_monotonic_s"] - t0, 3), "type": "GOAL", "label": "Objetivo (1 m) alcanzado"})
    return {"session": sid, "source": str(trace), "samples": samples, "events": sorted(events, key=lambda e: e["t"]),
            "duration_s": samples[-1]["t"], "downsample_step": step, "recorded_samples": len(rows)}


PIPELINES = Path(os.environ.get('TFG_PIPELINE_ROOT', Path.home() / 'tfg-pipeline-runs'))
PIPELINE_ID = re.compile(r'^[A-Za-z0-9_-]{1,100}$')


def pipeline_detail(identifier):
    if not PIPELINE_ID.fullmatch(identifier):raise KeyError(identifier)
    d=PIPELINES/identifier
    if not (d/'pipeline.json').is_file()or not (d/'artifacts.json').is_file():raise KeyError(identifier)
    import hashlib
    if not d.resolve().is_relative_to(PIPELINES.resolve()):raise KeyError(identifier)
    raw=(d/'pipeline.json').read_bytes();artifacts=_json(d/'artifacts.json')
    if artifacts.get('schema')!='tfg.pipeline-artifacts/1'or not isinstance(artifacts.get('files'),dict):raise KeyError(identifier)
    if hashlib.sha256(raw).hexdigest()!=artifacts['files'].get('pipeline.json'):raise KeyError('report changed')
    return dict(id=identifier,report=json.loads(raw),artifacts=sorted(artifacts['files']))


def pipelines():
    result=[]
    for d in sorted(PIPELINES.iterdir())if PIPELINES.is_dir()else[]:
        if d.is_dir()and PIPELINE_ID.fullmatch(d.name)and(d/'pipeline.json').is_file()and(d/'artifacts.json').is_file():
            try:r=pipeline_detail(d.name)['report']
            except(KeyError,ValueError,OSError):continue
            result.append(dict(id=d.name,status=r['status'],mission_id=r.get('mission_id'),
                run_id=r['run_id'],data_kind=r['data_kind'],interpretation=r['interpretation']))
    return result


def pipeline_artifact(identifier,relative):
    import hashlib
    detail=pipeline_detail(identifier)
    if relative not in detail['artifacts']:raise KeyError(relative)
    base=(PIPELINES/identifier).resolve();p=(base/relative).resolve()
    if not p.is_relative_to(base)or not p.is_file():raise KeyError(relative)
    raw=p.read_bytes();expected=_json(base/'artifacts.json')['files'][relative]
    if hashlib.sha256(raw).hexdigest()!=expected:raise KeyError('artifact changed')
    return raw
