"""QGroundControl ``.plan`` files as a mission input of the Supervisor (``tfg.supervisor-qgc-input/1``).

Alternative to the operator's text, never a second planner. The chain reuses what already exists:

  .plan bytes -> mission_control.adapters.qgc.plan_import.load_qgroundcontrol_plan   (structure, versions, frames, altitudes)
              -> mission_control.planning.mission_inputs.from_mission_definition         (WGS84 -> site frame, return endpoint)
              -> mission_control.planning.site_points.resolve_point                      (the one coordinate -> declared point rule)
              -> supervisor intent (tfg.multiagent.supervisor-intent/1, source QGC_PLAN_FILE)
              -> Supervisor.plan: the same graph, agents, exporters and validators as a text request.

A ``.plan`` names coordinates; the Supervisor plans over DECLARED site points. Every positional item must therefore
be a declared point (and the home a declared takeoff pad or rover start); anything else is rejected with its reason,
never approximated. The file is a request: the Drone and Rover Agents may reassign sectors or reorder points, and
every difference is recorded against the file. Nothing here approves, starts or sends anything.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from mission_control.adapters.qgc.plan_import import (
    MAV_CMD_DO_CHANGE_SPEED,
    MAV_CMD_NAV_LAND,
    MAV_CMD_NAV_RETURN_TO_LAUNCH,
    MAV_CMD_NAV_TAKEOFF,
    MAV_CMD_NAV_WAYPOINT,
    MULTIROTOR_TYPES,
    load_qgroundcontrol_plan,
)
from mission_control.adapters.qgc.import_context import QGroundControlImportContext
from mission_control.planning import mission_inputs as mi
from mission_control.planning.site_points import resolve_point

from mission_control.domain import plans as pl
from mission_control.domain.scenario import INTENT_SCHEMA, Intent

SCHEMA = "tfg.supervisor-qgc-input/1"
SOURCE = "QGC_PLAN_FILE"
ARDUPILOT = 3
MAV_TYPE_GROUND_ROVER = 10
# Commands the Supervisor can represent. Anything else (loiter, camera, DO_* other than speed, ...) is refused:
# the importer would only skip it with a warning, and a skipped item may have been part of the mission.
DRONE_COMMANDS = {MAV_CMD_NAV_TAKEOFF, MAV_CMD_DO_CHANGE_SPEED, MAV_CMD_NAV_WAYPOINT, MAV_CMD_NAV_LAND,
                  MAV_CMD_NAV_RETURN_TO_LAUNCH}
ROVER_COMMANDS = {MAV_CMD_DO_CHANGE_SPEED, MAV_CMD_NAV_WAYPOINT, MAV_CMD_NAV_RETURN_TO_LAUNCH}
# Not operator statements: the importer requires them, mission_inputs records them as IMPORT_CONTEXT and drops them.
_NEUTRAL_IMPORT_CONTEXT = dict(battery_percent=100.0, battery_consumption_percent_per_minute=1.0, wind_speed_kmh=0.0,
                               wind_direction_from_deg=0.0, minimum_battery_reserve_percent=0.0,
                               maximum_wind_speed_kmh=1000.0, maximum_altitude_m=10000.0)


class QgcInputRejected(ValueError):
    def __init__(self, record: dict):
        super().__init__("; ".join(f"{f['kind']}: {f['detail']}" for f in record["findings"]
                                   if f["action"] == "REJECTED")[:500])
        self.record = record


def parse_spec(spec: str) -> tuple[str | None, Path]:
    """``[VEHICLE=]PATH``. The vehicle is optional: without it the home position must identify it."""
    vehicle, sep, path = spec.partition("=")
    if sep and vehicle and "/" not in vehicle and not vehicle.endswith(".plan"):
        return vehicle, Path(path)
    return None, Path(spec)


def _finding(kind, detail, action="REJECTED", file=None):
    return {"kind": kind, "detail": detail, "action": action, **({"file": file} if file is not None else {})}


def _commands(raw: dict) -> list:
    items = ((raw.get("mission") or {}).get("items")) if isinstance(raw, dict) else None
    return [it.get("command") for it in items if isinstance(it, dict)] if isinstance(items, list) else []


def _local(site, latitude, longitude):
    from mission_control.domain.geometry import geo_to_local
    g, f = site.geo_reference, site.local_frame
    return geo_to_local(latitude, longitude, origin_latitude=g.latitude, origin_longitude=g.longitude,
                        y_axis_bearing_deg=f.y_axis_bearing_deg)


def _read_one(sup, vehicle: str | None, path: Path, index: int) -> dict:
    """One file -> {role, vehicle_id, points, altitude_m, speed_mps, return_to_start} or findings."""
    rec = {"index": index, "path": str(path), "name": path.name, "sha256": None, "vehicle_requested": vehicle,
           "findings": []}
    bad = rec["findings"]
    try:
        data = path.read_bytes()
    except OSError as exc:
        bad.append(_finding("QGC_PLAN_UNREADABLE", f"{type(exc).__name__}: {exc}"[:200]))
        return rec
    rec["sha256"] = hashlib.sha256(data).hexdigest()
    try:
        raw = json.loads(data)
    except (ValueError, UnicodeDecodeError) as exc:
        bad.append(_finding("QGC_PLAN_INVALID", f"not JSON: {exc}"[:200]))
        return rec
    mission = raw.get("mission") if isinstance(raw, dict) else None
    mission = mission if isinstance(mission, dict) else {}
    vtype, firmware = mission.get("vehicleType"), mission.get("firmwareType")
    if type(vtype) is int and vtype in MULTIROTOR_TYPES:
        role, allowed = "drone", DRONE_COMMANDS
    elif vtype == MAV_TYPE_GROUND_ROVER:
        role, allowed = "rover", ROVER_COMMANDS
    else:
        bad.append(_finding("UNSUPPORTED_VEHICLE_TYPE", f"MAV_TYPE {vtype!r}: only multirotors (drones) and "
                                                         f"ground rovers ({MAV_TYPE_GROUND_ROVER}) are planned"))
        return rec
    rec["role"] = role
    if firmware != ARDUPILOT:
        bad.append(_finding("UNSUPPORTED_FIRMWARE", f"firmwareType {firmware!r}: the fleet is ArduPilot "
                                                    f"({ARDUPILOT})"))
    unsupported = sorted({c for c in _commands(raw) if c not in allowed}, key=str)
    if unsupported:
        bad.append(_finding("UNSUPPORTED_COMMAND", f"MAV_CMD {unsupported} in a {role} plan: the Supervisor "
                                                   f"represents only {sorted(allowed)}"))
    if bad:
        return rec
    ic = QGroundControlImportContext(**_NEUTRAL_IMPORT_CONTEXT, vehicle_id=vehicle or f"qgc_{role}_{index}")
    try:
        imported = load_qgroundcontrol_plan(str(path), ic)
    except (OSError, ValueError) as exc:
        bad.append(_finding("QGC_PLAN_INVALID", " ".join(str(exc).split())[:240]))
        return rec
    rec["importer_warnings"] = list(imported.warnings)
    md = imported.mission
    # the home identifies the vehicle: a declared takeoff pad (drone) or rover start
    home_kind = "planned_takeoff" if role == "drone" else "rover_start"
    try:
        hx, hy = _local(sup.site, md.route.home.latitude, md.route.home.longitude)
    except ValueError as exc:
        bad.append(_finding("OUTSIDE_SITE_GEOREFERENCE", str(exc)[:200]))
        return rec
    tol = sup.context.coordinate_match_tolerance_m
    home_point, reasons = resolve_point(sup.site, point_id=None, coordinates=(hx, hy), kind=home_kind,
                                        tolerance_m=tol)
    if home_point is None:
        bad.append(_finding("HOME_NOT_DECLARED", f"home ({hx:.3f}, {hy:.3f}): " + "; ".join(reasons)))
        return rec
    owners = ([d.vehicle_id for d in sup.context.drones if d.takeoff_point == home_point] if role == "drone" else
              [r.vehicle_id for r in sup.context.rovers if r.start_point == home_point])
    if vehicle is not None and vehicle not in owners:
        bad.append(_finding("HOME_DOES_NOT_MATCH_VEHICLE", f"{vehicle} does not start at {home_point} "
                                                           f"(declared there: {owners or 'nobody'})"))
    elif vehicle is None and len(owners) != 1:
        bad.append(_finding("VEHICLE_NOT_IDENTIFIED", f"home {home_point} belongs to {owners or 'no vehicle'}; "
                                                      "name it as VEHICLE=PATH"))
    if bad:
        return rec
    rec.update(vehicle_id=vehicle or owners[0], home_point=home_point)
    # the existing geo -> site conversion (return endpoint, altitude reference, foreign site)
    conv = mi.from_mission_definition(md, site=sup.site, context=sup.context,
                                      source={"kind": SOURCE, "sha256": rec["sha256"]})
    altitude_kinds = {"ALTITUDE_NOT_POSITIVE", "ALTITUDE_PROFILE_NOT_REPRESENTABLE",
                      "ALTITUDE_REFERENCE_NOT_COMPARABLE"}
    ignore = {"SENSOR_NOT_STATED", "VEHICLE_NOT_IN_FLEET"} | (altitude_kinds if role == "rover" else set())
    for f in conv["findings"]:
        if f["kind"] not in ignore:
            bad.append(_finding(f["kind"], f.get("detail"),
                                "REJECTED"))  # the Supervisor input admits no clarification: the file is redone
    if conv["brief"] is None or bad:
        return rec
    rec["transit"] = conv.get("transit_waypoints", [])
    points = []
    for obj in conv["brief"]["aerial_objectives"]:
        pid, reasons = resolve_point(sup.site, point_id=None, coordinates=tuple(obj["coordinates"]), kind="poi",
                                     tolerance_m=tol)
        if pid is None:
            bad.append(_finding("WAYPOINT_NOT_A_DECLARED_POINT", f"{obj['description']} at {obj['coordinates']}: "
                                + "; ".join(reasons)))
        elif pid in points:
            bad.append(_finding("WAYPOINT_REPEATED", f"{pid} appears twice: one visit per point"))
        else:
            points.append(pid)
    rec["points"] = points
    alts = sorted({wp.altitude_m for wp in md.route.waypoints})
    speeds = sorted({wp.speed_kmh for wp in md.route.waypoints})
    if role == "drone":
        rec["altitude_m"] = conv["brief"]["altitude_m"]
        limit = sup.site.vertical_limits.max_altitude_m
        if rec["altitude_m"] is not None and limit is not None and rec["altitude_m"] > limit + 1e-9:
            bad.append(_finding("ALTITUDE_ABOVE_SITE_LIMIT", f"{rec['altitude_m']} m > {limit} m"))
        rec["speed_mps"] = round(speeds[-1] / 3.6, 3) if speeds else None
        rec["return_to_start"] = bool(rec["transit"]) or md.route.return_to_home
    else:
        if alts and (alts[0] != 0 or alts[-1] != 0):
            bad.append(_finding("ROVER_ALTITUDE_NOT_GROUND", f"rover waypoint altitudes {alts}: must be 0"))
        if len(speeds) > 1:
            bad.append(_finding("ROVER_SPEED_PROFILE_NOT_REPRESENTABLE", f"speeds {speeds} km/h: one limit per route"))
        rec["speed_mps"] = round(speeds[0] / 3.6, 3) if speeds else None
        rec["return_to_start"] = bool(rec["transit"]) or md.route.return_to_home
    if not points and not bad:
        bad.append(_finding("NO_OBJECTIVE", "the file visits no declared point"))
    return rec


def import_plans(sup, specs: list[tuple[str | None, Path]]) -> dict:
    """All files -> one supervisor intent, or REJECTED with every finding. Read-only."""
    files = [_read_one(sup, v, Path(p), i) for i, (v, p) in enumerate(specs, 1)]
    findings = [{**f, "file": r["name"]} for r in files for f in r["findings"]]
    if not specs:
        findings.append(_finding("NO_QGC_PLAN", "no file given"))
    ok = [r for r in files if not r["findings"]]
    drones = [r for r in ok if r["role"] == "drone"]
    rovers = [r for r in ok if r["role"] == "rover"]
    for role in ("drone", "rover"):
        seen = [r["vehicle_id"] for r in ok if r["role"] == role]
        dup = sorted({v for v in seen if seen.count(v) > 1})
        if dup:
            findings.append(_finding("VEHICLE_REPEATED", f"{dup}: one .plan per vehicle"))
    if len(rovers) > 1:
        findings.append(_finding("MORE_THAN_ONE_ROVER_PLAN", f"{len(rovers)} rover files: the fleet plans one rover"))
    air = [p for r in drones for p in r["points"]]
    if len(air) != len(set(air)):
        findings.append(_finding("AERIAL_POINT_IN_TWO_FILES", f"{sorted({p for p in air if air.count(p) > 1})}"))
    altitudes = sorted({r["altitude_m"] for r in drones if r["altitude_m"] is not None})
    if len(altitudes) > 1:
        findings.append(_finding("ALTITUDE_DIFFERS_BETWEEN_PLANS", f"{altitudes}: the Supervisor flies one altitude"))
    record = {"schema": SCHEMA, "status": "REJECTED" if findings else "OK", "files": files, "findings": findings,
              "movement_authorized": False, "commands_sent": 0}
    if findings:
        return record
    rover = rovers[0] if rovers else None
    intent = Intent.model_validate({
        "schema": INTENT_SCHEMA, "source": SOURCE,
        "drones_requested": len(drones), "rovers_requested": 1 if rover else 0,
        "named_vehicles": sorted(r["vehicle_id"] for r in ok),
        "aerial_scope": "POINTS" if drones else None, "aerial_points": air,
        "aerial_sectors": len(drones) or None,
        "ground_point_count": len(rover["points"]) if rover else None,
        "ground_points": list(rover["points"]) if rover else [],
        "return_to_start": rover["return_to_start"] if rover else None,
        "altitude_m": altitudes[0] if altitudes else None,
        "ground_speed_mps": rover["speed_mps"] if rover else None,
    }).model_dump(by_alias=True)
    record["intent"] = intent
    record["intent_sha256"] = pl.digest(intent)
    record["text"] = summary_text(files)
    record["not_carried"] = [
        {"field": "drone speed", "values_mps": sorted({r["speed_mps"] for r in drones if r["speed_mps"]}),
         "reason": "the drone agents fly each profile's declared survey speed"} if drones else None,
        {"field": "drone return", "reason": "every drone plan ends with LAND at its takeoff pad (exporter profile)"}
        if drones else None]
    record["not_carried"] = [x for x in record["not_carried"] if x]
    return record


def summary_text(files: list[dict]) -> str:
    """The request text stored with the mission (the intent comes from the files, not from parsing this)."""
    parts = []
    for r in files:
        pts = ", ".join(r["points"])
        if r["role"] == "drone":
            parts.append(f"{r['vehicle_id']} visita {pts} a {r['altitude_m']} m ({r['name']})")
        else:
            back = "volviendo al inicio" if r["return_to_start"] else "sin volver al inicio"
            parts.append(f"{r['vehicle_id']} visita {pts} a {r['speed_mps']} m/s, {back} ({r['name']})")
    return "Misión importada de QGroundControl: " + "; ".join(parts) + "."


def deviations(record: dict, proposal: dict | None) -> list[dict]:
    """What the agents changed with respect to the files (the plan they proposed is what gets validated)."""
    plan = (proposal or {}).get("plan")
    if not plan:
        return []
    out = []
    tasks = {t["vehicle_id"]: t["poi_sequence"] for t in plan["aerial_tasks"]}
    for r in record["files"]:
        if r["role"] == "drone":
            got = tasks.get(r["vehicle_id"])
            if got is None:
                out.append({"vehicle_id": r["vehicle_id"], "kind": "VEHICLE_NOT_ASSIGNED", "file": r["points"]})
            elif got != r["points"]:
                kind = "ORDER_CHANGED" if sorted(got) == sorted(r["points"]) else "POINTS_REASSIGNED"
                out.append({"vehicle_id": r["vehicle_id"], "kind": kind, "file": r["points"], "proposed": got})
        else:
            g = plan.get("ground_task") or {}
            if plan.get("ground_points") != r["points"]:
                out.append({"vehicle_id": r["vehicle_id"], "kind": "GROUND_ORDER_CHANGED", "file": r["points"],
                            "proposed": plan.get("ground_points")})
            if g and g.get("speed_limit_mps") is not None and r["speed_mps"] is not None \
                    and abs(g["speed_limit_mps"] - r["speed_mps"]) > 1e-6:
                out.append({"vehicle_id": r["vehicle_id"], "kind": "GROUND_SPEED_CHANGED", "file": r["speed_mps"],
                            "proposed": g["speed_limit_mps"]})
    return out


def plan_from_files(sup, specs: list[tuple[str | None, Path]]) -> dict:
    """Import, plan with the unchanged Supervisor graph, then bind the files to the mission directory."""
    record = import_plans(sup, specs)
    if record["status"] != "OK":
        raise QgcInputRejected(record)
    provenance = {"source": SOURCE, "files": [{"name": r["name"], "sha256": r["sha256"], "vehicle_id": r["vehicle_id"]}
                                              for r in record["files"]], "intent_sha256": record["intent_sha256"]}
    out = sup.plan(record["text"], structured_intent=record["intent"], intent_provenance=provenance)
    mdir = Path(out["mission_dir"])
    copies = []
    for r in record["files"]:
        rel = f"inputs/qgc/{r['index']:02d}-{r['vehicle_id']}.plan"
        digest = pl.write_once(mdir / rel, Path(r["path"]).read_bytes())
        if digest != r["sha256"]:
            raise ValueError(f"{r['path']} changed while planning ({r['sha256']} -> {digest})")
        copies.append(rel)
    proposal = json.loads((mdir / "proposal.json").read_bytes())
    manifest = mdir / "manifest.json"
    trace = {**{k: v for k, v in record.items() if k != "files"},
             "files": [{k: r.get(k) for k in ("index", "name", "sha256", "role", "vehicle_id", "vehicle_requested",
                                                "home_point", "points", "altitude_m", "speed_mps", "return_to_start",
                                                "importer_warnings")} | {"copy": c}
                       for r, c in zip(record["files"], copies)],
             "mission_id": out["mission_id"], "planning_status": out["status"],
             "proposal_intent_sha256": pl.digest(proposal.get("intent")),
             "manifest_sha256": pl.sha256_bytes(manifest.read_bytes()) if manifest.exists() else None,
             "deviations": deviations(record, proposal)}
    if trace["proposal_intent_sha256"] != record["intent_sha256"]:
        raise ValueError("the planned intent is not the imported one")
    pl.write_json_once(mdir / "inputs" / "qgc-import.json", trace)
    return {**out, "qgc_input": {"record": "inputs/qgc-import.json", "deviations": trace["deviations"],
                                 "manifest_sha256": trace["manifest_sha256"]}}
