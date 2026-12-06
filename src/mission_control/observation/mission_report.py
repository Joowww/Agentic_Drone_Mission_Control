"""Automatic mission report: stable JSON (tfg.multiagent.mission-report/1) + readable Markdown. Offline, read-only.

Built ONLY from files that exist: the supervisor mission (manifest, request, decisions, trace, global result,
model-call log) and, per vehicle, an authentic execution source (controller trial/control report + lifecycle
operation record). Every number in the human summary comes from those files; anything absent is stated as absent
(e.g. battery: NOT_RECORDED). Vehicle states: PLANNED, APPROVED, EXECUTING, COMPLETED, FAILED, ABORTED, INCOMPLETE.
Existing readers decide the execution verdicts (plan_dispatch, rover_plan_execution); this module only assembles.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from multiagent.supervisor import plan_dispatch as pd
from multiagent.supervisor import rover_plan_execution as rpe

SCHEMA = "tfg.multiagent.mission-report/1"
STATES = ("PLANNED", "APPROVED", "EXECUTING", "COMPLETED", "FAILED", "ABORTED", "INCOMPLETE")
NAMES = {"drone_01": "el dron 1", "drone_02": "el dron 2", "rover_01": "el rover"}


def _load(path):
    return json.loads(Path(path).read_bytes()) if path and Path(path).exists() else None


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest() if path and Path(path).exists() else None


def rover_execution(source: dict) -> dict:
    """source: {'operation': path, 'trial': path|None, 'control': path|None, 'guid': path|None}."""
    op = _load(source.get("operation")) or {}
    trial = _load(source.get("trial"))
    control = _load(source.get("control"))
    guid = _load(source.get("guid")) or {}
    scope = op.get("scope") or {}
    result_json = {"status": op.get("outcome") or op.get("state"), "success": op.get("state") == "FINISHED",
                   "identity": op.get("identity") or (op.get("close_facts") or {}).get("container"),
                   "operation_path": str(source.get("operation")), "movement_authorized": False}
    report = trial or control
    out = {"lifecycle_id": scope.get("owner_id"), "lifecycle_state": op.get("state"), "lifecycle_outcome": op.get("outcome"),
           "evidence": {k: {"path": str(v), "sha256": _sha(v)} for k, v in source.items() if v}}
    if report is None:
        out.update(state="APPROVED" if op else "PLANNED", reasons=["NO_EXECUTION_REPORT"])
        return out
    is_route = report.get("kind") == rpe.ROUTE_KIND
    if is_route:
        ev = rpe.read_route_execution(report if trial else {**report, "guid_timeout_restored": guid.get("restored") is True,
                                                            "policies_restored": report.get("policies_restored")},
                                      request_json={"scope": scope}, result_json=result_json)
    else:
        ev = rpe.read_first_metre(report, request_json={"scope": scope}, result_json=result_json)
    legs = report.get("legs") or []
    samples = [s for l in legs for s in (l.get("samples") or [])] or (report.get("samples") or [])
    times = [s["received_monotonic_s"] for s in samples if "received_monotonic_s" in s]
    out["metrics"] = {
        "waypoints_planned": len(((scope.get("route_contract") or {}).get("route") or {}).get("waypoints") or []) or (1 if samples else 0),
        "waypoints_reached": sum(1 for l in (ev.get("legs") or []) if l.get("reached")) if is_route
                             else (1 if ev["state"] == "MEASURED_SUCCESS" else 0),
        "distance_m": report.get("path_distance_m"),
        "max_speed_mps": max((s["speed_mps"] for s in samples), default=None),
        "max_lateral_m": max((abs(s["lateral_m"]) for s in samples), default=None),
        "arrival_errors_m": [l.get("arrival_error_m") for l in legs] if legs else None,
        "motion_duration_s": round(times[-1] - times[0], 2) if len(times) > 1 else None,
        "battery": "NOT_RECORDED"}
    safety = []
    if report.get("abort_stop"):
        safety.append("ABORT_STOP")
    if not (guid.get("restored") is True or report.get("guid_timeout_restored") is True):
        safety.append("GUID_TIMEOUT_RESTORATION_NOT_VERIFIED")
    if op.get("state") == "UNCONFIRMED" or op.get("outcome") == "CLOSED_AFTER_INCIDENT":
        safety.append("LEASE_INCIDENT")
    out["safety_events"] = safety
    out["verdict_source"] = ev["state"]
    out["reasons"] = ev.get("reasons", [])
    if ev["state"] in ("PLAN_MISSION_COMPLETED", "MEASURED_SUCCESS") and not safety:
        out["state"] = "COMPLETED"
    elif report.get("movement_success") is True:
        out["state"] = "INCOMPLETE"       # motion succeeded, but closure / restoration not verified
    elif report.get("abort_stop") or report.get("abort_disarm"):
        out["state"] = "ABORTED"
    elif str(report.get("status", "")).startswith("NOT_STARTED"):
        out["state"] = "INCOMPLETE"
    else:
        out["state"] = "FAILED"
    out["kind"] = rpe.ROUTE_KIND if is_route else rpe.FIRST_METRE_KIND
    out["counts_as_plan_execution"] = bool(ev.get("counts_as_plan_execution"))
    return out


def summary_text(report: dict) -> str:
    parts = []
    g = report["global"]
    if report.get("data_kind") == "SYNTHETIC":
        parts.append("El escenario de la parcela es sintético (declarado); la planificación y los archivos son reales.")
    head = {"COMPLETED": "La misión se ha completado correctamente.",
            "PLANNED": "La misión está planificada y pendiente de aprobación: no se ha ejecutado.",
            "APPROVED": "La misión está aprobada pero no se ha ejecutado.",
            "INCOMPLETE": "La misión no se ha completado formalmente.",
            "FAILED": "La misión ha fallado.", "ABORTED": "La misión se ha abortado.",
            "EXECUTING": "La misión está en ejecución."}[g]
    parts.append(head)
    for v in report["vehicles"]:
        name = NAMES.get(v["vehicle_id"], v["vehicle_id"])
        ex, m = v.get("execution") or {}, (v.get("execution") or {}).get("metrics") or {}
        st = ex.get("state") or v["state"]
        if st == "COMPLETED":
            parts.append(f"{name.capitalize()} ha alcanzado {m.get('waypoints_reached')} de {m.get('waypoints_planned')} puntos"
                         f" y ha terminado detenido y desarmado.")
        elif st == "INCOMPLETE" and m:
            parts.append(f"{name.capitalize()} ha alcanzado {m.get('waypoints_reached')} de {m.get('waypoints_planned')} puntos"
                         f" ({m.get('distance_m') and round(m['distance_m'], 3)} m), pero la ejecución no se cerró formalmente: "
                         + ", ".join(ex.get("safety_events") or ex.get("reasons") or ["cierre no verificado"]) + ".")
        elif st in ("FAILED", "ABORTED"):
            parts.append(f"{name.capitalize()}: ejecución {st.lower()} ({'; '.join(ex.get('reasons') or [])[:160]}).")
        elif v["validation"] == "REJECTED":
            parts.append(f"El plan de {name} fue rechazado por la validación y no se ejecutó.".replace("de el ", "del "))
        else:
            parts.append(f"{name.capitalize()} no se ha ejecutado ({st}).")
    events = [e for v in report["vehicles"] for e in ((v.get("execution") or {}).get("safety_events") or [])]
    parts.append("Eventos de seguridad: " + ", ".join(sorted(set(events))) + "." if events
                 else "No se han registrado eventos de seguridad." if any(v.get("execution") for v in report["vehicles"])
                 else "No hay telemetría de ejecución.")
    return " ".join(parts)


def build_report(mission_dir: Path | None = None, *, vehicle_sources: dict | None = None, mission_id: str | None = None,
                 scenario: str | None = None) -> dict:
    vehicle_sources = vehicle_sources or {}
    rep = {"schema": SCHEMA, "generated_at": datetime.now(timezone.utc).isoformat(), "vehicles": []}
    if mission_dir is not None:
        mission_dir = Path(mission_dir)
        manifest = _load(mission_dir / "manifest.json")
        request = _load(mission_dir / "request.json") or {}
        glob = _load(mission_dir / "results/global_result.json") or {}
        trace = [json.loads(l) for l in (mission_dir / "trace/trace.jsonl").read_text().splitlines()] \
            if (mission_dir / "trace/trace.jsonl").exists() else []
        dispatch = pd.dispatch_mission(mission_dir)
        prov = request.get("intent_provenance") or {}
        rep.update(mission_id=manifest["mission_id"], created_at=manifest.get("created_at"), scenario=manifest.get("scenario_id"),
                   data_kind=manifest.get("data_kind"), request_text=request.get("text"),
                   ai={"provider": prov.get("provider"), "model": prov.get("model"), "status": prov.get("status")},
                   langgraph_steps=len(trace), planning_status=glob.get("status"),
                   manifest_sha256=manifest["manifest_sha256"])
        for d in dispatch["vehicles"]:
            v = {"vehicle_id": d["vehicle_id"], "vehicle_class": d.get("vehicle_class"), "plan_sha256": d["plan_sha256"],
                 "validation": d["stages"]["VALIDATED"], "validation_reasons": d["reasons"],
                 "strategy": (d.get("execution") or {}).get("strategy"),
                 "waypoints": len((d.get("validation") or {}).get("waypoints") or []),
                 "state": "APPROVED" if glob.get("status") in ("APPROVED_NOT_EXECUTED", "READY_TO_REQUEST_EXECUTION") else "PLANNED"}
            if d["vehicle_id"] in vehicle_sources:
                v["execution"] = rover_execution(vehicle_sources[d["vehicle_id"]])
            rep["vehicles"].append(v)
    else:
        rep.update(mission_id=mission_id, scenario=scenario, data_kind="REAL_SITL_SESSION", ai=None)
        for vid, src in vehicle_sources.items():
            ex = rover_execution(src)
            rep["vehicles"].append({"vehicle_id": vid, "vehicle_class": "ArduRover", "validation": "VALIDATED",
                                    "plan_sha256": ex.get("evidence", {}).get("plan", {}).get("sha256"), "execution": ex,
                                    "state": ex["state"]})
    states = [(v.get("execution") or {}).get("state") or v["state"] for v in rep["vehicles"]]
    rep["global"] = (states[0] if len(set(states)) == 1 else
                     "FAILED" if "FAILED" in states else "ABORTED" if "ABORTED" in states else
                     "INCOMPLETE" if any(s in ("INCOMPLETE", "COMPLETED") for s in states) else "PLANNED")
    rep["summary_es"] = summary_text(rep)
    return rep


def markdown(rep: dict) -> str:
    out = [f"# Informe de misión {rep.get('mission_id')}", "", rep["summary_es"], "",
           f"- Estado global: **{rep['global']}**", f"- Escenario: {rep.get('scenario')} ({rep.get('data_kind')})"]
    if rep.get("ai"):
        out.append(f"- IA: {rep['ai'].get('provider')} / {rep['ai'].get('model')}; pasos LangGraph: {rep.get('langgraph_steps')}")
    if rep.get("request_text"):
        out.append(f"- Petición: «{rep['request_text']}»")
    out += ["", "| Vehículo | Clase | Validación | Estado | Puntos | Distancia (m) | v máx (m/s) | Eventos |",
            "|---|---|---|---|---|---|---|---|"]
    for v in rep["vehicles"]:
        ex = v.get("execution") or {}; m = ex.get("metrics") or {}
        pts = f"{m.get('waypoints_reached')}/{m.get('waypoints_planned')}" if m else f"0/{v.get('waypoints', '?')}"
        out.append(f"| {v['vehicle_id']} | {v.get('vehicle_class')} | {v['validation']} | {ex.get('state') or v['state']} | {pts} | "
                   f"{round(m['distance_m'], 3) if m.get('distance_m') else '—'} | "
                   f"{round(m['max_speed_mps'], 3) if m.get('max_speed_mps') else '—'} | {', '.join(ex.get('safety_events') or []) or '—'} |")
    out += ["", "Batería: no registrada en la telemetría actual.", "",
            "Evidencias: " + ", ".join(f"`{e['path']}` ({e['sha256'][:12]}…)" for v in rep["vehicles"]
                                       for e in ((v.get('execution') or {}).get('evidence') or {}).values() if e.get('sha256'))]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mission-dir", type=Path)
    ap.add_argument("--rover-session", help="lifecycle id of a rover session to attach")
    ap.add_argument("--controller-root", type=Path, default=Path("/home/joelm/TFG/Agentic_Drone_Mission_Control"))
    ap.add_argument("--evidence-root", type=Path, default=Path("/home/joelm/TFG/rover_demo_evidence/20261124"))
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    sources = {}
    if args.rover_session:
        s = args.rover_session; life = args.controller_root / "missions/generated/simulation_lifecycle" / s
        host = args.evidence_root / "host-transcripts" / s
        sources["rover_01"] = {"operation": life / "operation.json",
                               "trial": life / "trial-result.json" if (life / "trial-result.json").exists() else None,
                               "control": host / "control-report.json" if (host / "control-report.json").exists() else None,
                               "guid": host / "guid-timeout-result.json" if (host / "guid-timeout-result.json").exists() else None}
    rep = build_report(args.mission_dir, vehicle_sources=sources,
                       mission_id=None if args.mission_dir else f"ROVER-{args.rover_session}",
                       scenario=None if args.mission_dir else "ROVER_SESSION")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps(rep, indent=2, default=str) + "\n")
    (args.out / "report.md").write_text(markdown(rep))
    print(rep["summary_es"])


if __name__ == "__main__":
    main()
