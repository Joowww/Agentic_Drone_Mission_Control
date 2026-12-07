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

from mission_control.observation import mission_report as mr
from mission_control.execution import dispatch as pd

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
                     "evidence": "REPLAY" if sessions else "OFFLINE_VALIDATION",
                     "provider": (req.get("intent_provenance") or {}).get("provider"), "result": glob.get("status"),
                     "executed_by": sessions or None})
    rows.extend(multi_vehicle_runs())
    for sid in rover_sessions():
        rep = mr.build_report(vehicle_sources=rover_sources(sid), mission_id=f"ROVER-{sid}", scenario="ROVER_SESSION")
        op = _json(CONTROLLER / "missions/generated/simulation_lifecycle" / sid / "operation.json")
        rows.append({"id": sid, "kind": "ROVER_SESSION", "created_at": op.get("finished_at") or op.get("started_at"),
                     "vehicles": ["rover_01"], "state": rep["global"], "android_status": ANDROID_STATUS.get(rep["global"]),
                     "data_kind": "REAL_SITL_SESSION", "evidence": "REPLAY", "provider": None,
                     "result": rep["vehicles"][0]["execution"].get("kind")})
    return rows


RUN_ID = re.compile(r"^(SUP-\d{8}T\d{6}Z-[0-9a-f]{10})__(EXE-[0-9a-f]{12})$")
RUNS = OUT / "multi_vehicle_runs"
# Extra run folders (os.pathsep-separated), e.g. the isolated SITL runs: <repo>/evaluation/multivehicle_sitl_runs/runs.
# Their telemetry (tlog, events) is read from the sibling folder ../telemetry/<EXE-…>/ when present.
EXTRA_RUNS = [Path(p) for p in os.environ.get("TFG_MULTI_VEHICLE_RUNS", "").split(os.pathsep) if p]
# What the evidence of a row is: a real autopilot run is never shown like a replay, a simulation or a validation.
EVIDENCE_KIND = {"REAL_SITL": "REAL_SITL", "SIMULATED_ADAPTER": "SIMULATED_ADAPTERS"}


def _run_dirs():
    return [RUNS, *EXTRA_RUNS]


def _run_dir(rid: str) -> Path:
    for base in _run_dirs():
        if _run_file(base / rid):
            return base / rid
    raise KeyError(rid)


def _annotation(run_dir: Path, execution_id: str) -> dict | None:
    """Review note of a run (ANNOTATIONS.json next to runs/), shown beside it. run.json is never edited."""
    for f in sorted((run_dir.parent.parent).glob("ANNOTATIONS*.json"), reverse=True):   # newest file first
        note = _json(f).get("runs", {}).get(execution_id)
        if note:
            return note
    return None


def _run_file(d: Path) -> Path | None:
    """run.json, or run.recovered.json for a run whose supervisor died (rebuilt by sitl_recover, never completed)."""
    for name in ("run.json", "run.recovered.json"):
        if (d / name).is_file():
            return d / name
    return None


def multi_vehicle_runs() -> list[dict]:
    rows = []
    found = {d.name: d for base in reversed(_run_dirs()) if base.is_dir() for d in base.glob("SUP-*__EXE-*")}
    for name in sorted(found, key=lambda n: found[n].stat().st_mtime, reverse=True):
        d = found[name]
        if RUN_ID.fullmatch(d.name) and _run_file(d):
            run = _json(_run_file(d))
            rows.append({"id": d.name, "kind": "MULTI_VEHICLE_RUN", "created_at": run["decisions"][0]["at"] if run["decisions"] else None,
                         "vehicles": sorted(run["vehicles"]), "state": run["global"],
                         "android_status": ANDROID_STATUS.get(run["global"], "PENDING"), "data_kind": run["data_kind"],
                         "evidence": EVIDENCE_KIND.get(run["data_kind"], "UNKNOWN"),
                         "annotation": _annotation(d, run["execution_id"]),
                         "provider": None, "result": f"{run['execution_id']} (mission {run['mission_id']})"})
    return rows


def _sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tracks(run_dir: Path, run: dict, max_points: int = 600) -> list[dict]:
    """Executed route of each vehicle from its own recorded trace (autopilot positions, Gazebo ENU metres)."""
    out = []
    for vid, rec in run["vehicles"].items():
        f = run_dir / f"{vid}.trace.jsonl"
        if not f.is_file():
            continue
        pts = [json.loads(line) for line in f.read_text().splitlines() if line.strip()]
        # the route the vehicle executed: armed samples with a position (not the boot/GPS-convergence samples)
        pts = [p for p in pts if "x" in p and p.get("armed") and not (p.get("lat") == 0 and p.get("lon") == 0)]
        step = max(1, len(pts) // max_points)
        kept = pts[::step]
        out.append({"vehicle_id": vid, "vehicle_class": (rec.get("binding") or {}).get("vehicle_class"),
                    "points": [[round(p["x"], 3), round(p["y"], 3)] for p in kept], "samples": len(pts),
                    # recorded time (s, the vehicle's own trace clock) and altitude of each kept point, for playback
                    "times": [round(p.get("t", 0.0), 2) for p in kept],
                    "alts": [round(p.get("alt", 0.0), 2) for p in kept]})
    return out


def _vehicle_rows(run_dir: Path, run: dict) -> list[dict]:
    tele = run_dir.parent.parent / "telemetry" / run["execution_id"]
    rows = []
    for vid, rec in run["vehicles"].items():
        res, b = rec.get("result") or {}, rec.get("binding") or {}
        files = {f.name: _sha256(f) for f in sorted(tele.glob(f"{vid}.*"))} if tele.is_dir() else {}
        rows.append({"vehicle_id": vid, "vehicle_class": b.get("vehicle_class"), "sysid": b.get("sysid"),
                     "endpoint": b.get("endpoint"), "plan_sha256": rec.get("plan_sha256"), "state": rec["status"],
                     "final_mode": res.get("final_mode"), "final_armed": res.get("final_armed"),
                     "path_m": res.get("path_m"), "duration_s": res.get("duration_s"),
                     "max_alt_m": res.get("max_alt_m"), "max_speed_mps": res.get("max_speed_mps"),
                     "waypoint_errors_m": [s.get("closest_m") for s in res.get("steps", []) if s.get("kind") == "WAYPOINT"],
                     "steps": res.get("steps", []), "failure": res.get("failure"), "recovery": res.get("recovery"),
                     "command_latency": res.get("command_latency", []), "released": rec.get("released"),
                     "trace_sha256": (run.get("files_sha256") or {}).get(f"{vid}.trace.jsonl"),
                     "telemetry_files": files,
                     "events": [e for e in res.get("events", []) if e.get("event") in ("MODE", "STATUSTEXT")][-12:]})
    return rows


def run_detail(rid: str) -> dict:
    m = RUN_ID.fullmatch(rid)
    if not m:
        raise KeyError(rid)
    run_dir = _run_dir(rid)
    run = _json(_run_file(run_dir))
    mission = OUT / m.group(1)
    dispatch = pd.dispatch_mission(mission, rover_profile=run.get("rover_profile", "ACCREDITED_GAZEBO"))
    routes = [{"vehicle_id": v["vehicle_id"], "vehicle_class": v.get("vehicle_class"),
               "points": [w["gazebo_xy"] for w in (v.get("validation") or {}).get("waypoints") or []],
               "plan_file": Path(v["plan_path"]).name, "plan_sha256": v["plan_sha256"]} for v in dispatch["vehicles"]]
    for r in routes:      # a rover plan has no takeoff item: its route starts at the plan's home position
        if r["vehicle_class"] == "ArduRover":
            home = _json(mission / "plans" / r["plan_file"])["mission"].get("plannedHomePosition")
            if home:
                r["points"] = [[round(c, 3) for c in pd.to_gazebo(home[0], home[1])]] + r["points"]
    states = {k: v["status"] for k, v in run["vehicles"].items()}
    summary = (f"Ejecución {run['execution_id']} de la misión {run['mission_id']}: {run['global']} "
               f"({run['data_kind']}). " + ", ".join(f"{k}: {v}" for k, v in states.items()) + ". "
               + {"SIMULATED_ADAPTER": "Adaptadores simulados deterministas: no es una ejecución en SITL.",
                  "REAL_SITL": "Autopilotos ArduPilot SITL reales (física nativa de ArduPilot, sin Gazebo) en un "
                               "contenedor sin red; todos los datos proceden de los mensajes MAVLink de cada autopiloto."
                  }.get(run["data_kind"], ""))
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
    return {"id": rid, "report": report, "planned_routes": routes, "replay": None, "executed_by": None, "run": run,
            "evidence": EVIDENCE_KIND.get(run["data_kind"], "UNKNOWN"), "executed_tracks": _tracks(run_dir, run),
            "vehicle_details": _vehicle_rows(run_dir, run), "isolation": run.get("isolation"),
            "fault_injection": run.get("fault_injection") or {}, "annotation": _annotation(run_dir, run["execution_id"])}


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


def _pipeline_bundle(identifier):
    from mission_control.observation.evidence_bundle import VerifiedBundle
    if not PIPELINE_ID.fullmatch(identifier):raise KeyError(identifier)
    d=PIPELINES/identifier
    if not d.resolve().is_relative_to(PIPELINES.resolve()):raise KeyError(identifier)
    try:
        bundle=VerifiedBundle(d);report=bundle.json('pipeline.json')
        if not isinstance(report,dict)or not {'status','run_id','data_kind','interpretation'}<=set(report):raise ValueError('report schema')
    except(ValueError,OSError):raise KeyError(identifier)from None
    return bundle,report


def pipeline_detail(identifier):
    bundle,report=_pipeline_bundle(identifier)
    return dict(id=identifier,report=report,artifacts=sorted(bundle.files))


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
    bundle,_=_pipeline_bundle(identifier)
    return bundle.read(relative)


def pipeline_view(identifier):
    """Verified read model for plans, samples and source events; never interprets them as commands."""
    import csv
    import io
    import math
    from mission_control.observation.evidence_bundle import VerifiedBundle
    bundle,report=_pipeline_bundle(identifier)
    prefix='source/'if report['data_kind']=='OFFLINE_REPLAY'and'source/pipeline.json'in bundle.files else''
    execution=report.get('execution',report.get('recorded_execution'))or{}
    manifest_name=prefix+'mission/manifest.json'
    manifest=bundle.json(manifest_name)if manifest_name in bundle.files else{'vehicles':[]}
    result=dict(vehicles=[],events=[],agent_messages=[],decisions=execution.get('decisions',[]),validations=[],gaps=[],
                authority_granted=False,commands_sent=0,data_kind=report['data_kind'],recorded=bool(prefix))
    request_path=prefix+'mission/request.json'
    if request_path in bundle.files:
        request=bundle.json(request_path)
        if isinstance(request.get('text'),str):
            result['recorded_request']=dict(text=request['text'],artifact=request_path,source='CONSERVED_REQUEST_FILE')
    decisions_path=prefix+'mission/decisions.json'
    if decisions_path in bundle.files:result['planning_decisions']=bundle.json(decisions_path)
    proposal_path=prefix+'mission/proposal.json'
    if proposal_path in bundle.files:
        proposal=bundle.json(proposal_path)
        if proposal.get('vehicle_validation')is not None:
            result['validations'].append(dict(artifact=proposal_path,provenance='RECORDED_PLANNING_REPORT',
                vehicle_validation=proposal['vehicle_validation'],global_validation=proposal.get('global_validation')))
    conversation=prefix+'mission/agents/messages.jsonl'
    if conversation in bundle.files:
        from mission_control.supervisor.agent_exchange import verify_messages
        messages=[json.loads(line)for line in bundle.read(conversation).decode().splitlines()]
        if not verify_messages(messages,mission_id=report['mission_id']):raise KeyError('agent conversation integrity')
        result['agent_messages']=messages
    calls_path=prefix+'mission/inference/calls.jsonl'
    if calls_path in bundle.files:
        calls=[json.loads(line)for line in bundle.read(calls_path).decode().splitlines()]
        if any(c.get('mission_id')!=report['mission_id']or c.get('execution_authorized')is not False
            or c.get('commands_sent')!=0 for c in calls):raise KeyError('inference correlation or authority')
        result['model_calls']=calls
    if 'preparation.json' in bundle.files:
        preparation=bundle.json('preparation.json')
        if (preparation.get('schema')!='tfg.agent-executor-preparation/1'
            or preparation.get('mission_id')!=report['mission_id']
            or preparation.get('preparation_id')!=report['run_id']
            or preparation.get('execution_authorized')is not False
            or preparation.get('commands_sent')!=0):raise KeyError('preparation binding')
        name='preparation/messages.jsonl'
        messages=[json.loads(line)for line in bundle.read(name).decode().splitlines()]
        from mission_control.supervisor.agent_exchange import verify_messages
        if not verify_messages(messages,mission_id=report['mission_id'],planning_run_id=report['run_id']):raise KeyError('preparation conversation integrity')
        if any(m.get('execution_id')!=preparation['execution_id'] for m in messages):raise KeyError('preparation execution identity')
        result['preparation']=preparation
        result['preparation_messages']=messages
        result['validations'].append(dict(artifact='preparation.json',result=preparation['validation']))
    mirror_name='fleet-v2/snapshot.json'
    mirror=bundle.json(mirror_name)if mirror_name in bundle.files else{}
    if not manifest['vehicles']and report.get('telemetry_source'):
        source_path=report['telemetry_source'];metrics=bundle.json(source_path+'/metrics.json')
        from mission_control.observation.fleet_replay import read_samples
        rows=read_samples(bundle.read(source_path+'/trajectory.csv'));step=max(1,math.ceil(len(rows)/600));shown=rows[::step]
        if rows and shown[-1]!=rows[-1]:shown.append(rows[-1])
        session=bundle.json('fleet-v2/session.json');vid=metrics['vehicle_id'];binding=session['bindings'][vid]
        result['recorded']=True
        result['vehicles'].append(dict(vehicle_id=vid,sysid=binding['sysid'],plan_id=None,plan_hash=None,plan_path=None,
            state=report['recorded_result'],source_data_kind=binding['source_data_kind'],planned=[],executed=shown,
            total_samples=len(rows),shown_samples=len(shown),released=None,current_waypoint=(rows[-1].get('waypoint_index')if rows else None),
            latest=rows[-1]if rows else{},recorded_connected=mirror.get(vid,{}).get('recorded_connected'),
            final_armed_summary=metrics.get('final_armed'),sample_clock=binding['sample_clock']))
        result['gaps']+=['No .plan recorded; GUIDED setpoints are not a generated .plan','No per-sample channels are inferred from summary values']
    for vehicle in manifest['vehicles']:
        vid=vehicle['vehicle_id'];plan=vehicle['plan'];path=prefix+'mission/'+plan['path'];points=[]
        value=bundle.json(path)
        for item in value.get('mission',{}).get('items',[]):
            params=item.get('params',[])
            if item.get('command')not in(16,21,22)or len(params)!=7:continue
            lat,lon,alt=params[4:]
            if any(type(n)not in(int,float)or not math.isfinite(n)for n in(lat,lon,alt)):continue
            if not(-90<=lat<=90 and -180<=lon<=180)or(lat==0 and lon==0):continue
            points.append(dict(latitude_deg=lat,longitude_deg=lon,relative_height_m=alt))
        csvname=prefix+'telemetry/'+vid+'/trajectory.csv';samples=[];total=0
        if csvname in bundle.files:
            from mission_control.observation.fleet_replay import read_samples
            rows=read_samples(bundle.read(csvname));total=len(rows);step=max(1,math.ceil(total/600))
            samples=rows[::step]
            if rows and samples[-1]!=rows[-1]:samples.append(rows[-1])
        observed=(execution.get('vehicles')or{}).get(vid,{})
        result['vehicles'].append(dict(vehicle_id=vid,sysid=(observed.get('binding')or{}).get('sysid'),
            plan_id='sha256:'+plan['sha256'],plan_hash=plan['sha256'],plan_path=path,
            state=observed.get('status','NOT_EXECUTED'),source_data_kind=observed.get('data_kind',report.get('source_data_kind',report['data_kind'])),
            planned=points,executed=samples,total_samples=total,shown_samples=len(samples),released=observed.get('released'),
            current_waypoint=(samples[-1].get('waypoint_index')if samples else None),latest=samples[-1]if samples else{},
            recorded_connected=mirror.get(vid,{}).get('recorded_connected'),final_armed_summary=(observed.get('result')or{}).get('final_armed'),
            sample_clock=mirror.get(vid,{}).get('sample_clock',('MODEL_SECONDS'if observed.get('data_kind')=='SIMULATED_ADAPTER'else'SOURCE_SECONDS')if total else None)))
        if not samples:result['gaps'].append(vid+': no executed trajectory recorded')
    events_name=prefix+'fleet/messages.jsonl'
    if events_name in bundle.files:
        for line in bundle.read(events_name).decode().splitlines():
            event=json.loads(line)
            if event['type']in{'EXECUTION_EVENT','ERROR'}:result['events'].append(event)
    for name in bundle.files:
        if name.startswith((prefix+'mission/analysis/',prefix+'mcp/'))and name.endswith('/response.json'):
            result['validations'].append(dict(artifact=name,result=bundle.json(name)))
    if not execution:result['gaps'].append('Recorded telemetry exists, but no complete native execution report is available'if report.get('telemetry_source')else'No execution evidence: a valid plan does not complete a mission')
    return result
