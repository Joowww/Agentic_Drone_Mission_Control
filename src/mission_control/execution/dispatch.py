"""Per-vehicle dispatch of the supervisor's QGroundControl ``.plan`` files. Offline: never uploads, arms or moves.

For every plan of a mission manifest it records SEPARATE stages, which are never inferred from each other:

  IMPORTED      the exact bytes were read and their SHA-256 matches the manifest
  VALIDATED     the commands, frames, coordinates, altitudes and speeds fit the vehicle class and its executor
  TRANSFORMED   the plan was converted into what the executor really consumes (route / mission JSON), with its hash
  LOADED_AUTO   an AUTO mission upload + readback happened (no executor does this yet: always NOT_AVAILABLE)
  EXECUTED      a protected session ran it (only from an authentic result file, never from this module)
  CONFIRMED     telemetry confirmed every waypoint (only from an authentic result file)

Execution strategies (declared, with their real accreditation level):
  ArduCopter -> COPTER_GUIDED_SEQUENCE_H2: ros2_gazebo.preflight_sequences / virtual_preflight, DEMONSTRATED_SITL on
                24/10/2026; it flies the paired mission JSON produced with the .plan, not the .plan bytes themselves.
  ArduRover  -> ROVER_GUIDED_ROUTE: sequential GUIDED goals of the demo rover controller (ros2_gazebo.rover_plan_route),
                envelope 0.10 m/s and <=1 m legs; driven in Gazebo on 25/11 (fe03b239) but not yet formally COMPLETED.
  any        -> AUTO_MISSION_UPLOAD: NOT_IMPLEMENTED (no MAVLink mission upload/readback executor exists).
A plan outside its executor's envelope is REJECTED intact; it is never rewritten to fit.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from mission_control.execution import rover_contract as rc
from mission_control.execution import rover_plan as rpe

SCHEMA = "tfg.multiagent.plan-dispatch/1"
VEHICLE_CLASSES = {2: "ArduCopter", 10: "ArduRover"}
TAKEOFF, WAYPOINT, LAND, RTL, SPEED = 22, 16, 21, 20, 178
COPTER_ALLOWED = {(TAKEOFF, 3), (WAYPOINT, 3), (LAND, 3), (RTL, 2), (SPEED, 2)}
COPTER_MAX_ALT_M = 120.0          # same ceiling as the project QGC importer context
COPTER_MAX_SPEED_MPS = 15.0       # ArduCopter WPNAV ceiling used by the scenario fleet
STRATEGIES = {
    "ArduCopter": {"strategy": "COPTER_GUIDED_SEQUENCE_H2", "accreditation": "DEMONSTRATED_SITL_2026-10-24",
                   "consumes": "paired mission JSON (plans/<drone>.mission.json)", "auto_upload": "NOT_IMPLEMENTED"},
    "ArduRover": {"strategy": "ROVER_GUIDED_ROUTE", "accreditation": "PLAN_MISSION_COMPLETED_IN_GAZEBO_2026-11-25 (session 29cb7a93)",
                  "consumes": "tfg.rover.plan-route/1 (sequential GUIDED goals)", "auto_upload": "NOT_IMPLEMENTED"},
}
# runway.sdf <spherical_coordinates> of the project Gazebo worlds (heading 0): Gazebo ENU = local tangent plane.
WORLD_ORIGIN = (-35.3632621, 149.1652374)
EARTH_RADIUS_M = 6371008.8


def to_gazebo(lat: float, lon: float, origin=WORLD_ORIGIN) -> tuple[float, float]:
    lat0 = math.radians(origin[0])
    return ((math.radians(lon) - math.radians(origin[1])) * EARTH_RADIUS_M * math.cos(lat0),
            (math.radians(lat) - lat0) * EARTH_RADIUS_M)


def _finite(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def classify(doc: dict) -> str | None:
    m = doc.get("mission") or {}
    return VEHICLE_CLASSES.get(m.get("vehicleType")) if m.get("firmwareType") == 3 else None


def validate_copter(doc: dict) -> dict:
    """Command/frame/altitude/speed checks of an ArduCopter plan. The detailed geometry, battery and wind checks
    stay with the Hermes validators that produced the plan; this only refuses what the H2 executor cannot fly."""
    reasons, waypoints = [], []
    items = (doc.get("mission") or {}).get("items") or []
    if not items or items[0].get("command") != TAKEOFF:
        reasons.append("FIRST_ITEM_MUST_BE_TAKEOFF")
    if not items or items[-1].get("command") not in (LAND, RTL):
        reasons.append("LAST_ITEM_MUST_BE_LAND_OR_RTL")
    cruise = (doc.get("mission") or {}).get("cruiseSpeed")
    if not _finite(cruise) or not 0 < cruise <= COPTER_MAX_SPEED_MPS:
        reasons.append(f"CRUISE_SPEED_OUT_OF_RANGE: {cruise}")
    for i, it in enumerate(items):
        cmd, frame, p = it.get("command"), it.get("frame"), it.get("params") or []
        if (cmd, frame) not in COPTER_ALLOWED:
            reasons.append(f"COMMAND_FRAME_UNSUPPORTED: {i} {cmd}/{frame}"); continue
        if cmd == SPEED:
            if not (_finite(p[1]) and 0 < p[1] <= COPTER_MAX_SPEED_MPS):
                reasons.append(f"SPEED_OUT_OF_RANGE: {i} {p[1]}")
            continue
        if cmd == RTL:
            continue
        if not (len(p) == 7 and _finite(p[4]) and _finite(p[5])):
            reasons.append(f"POSITION_INVALID: {i}"); continue
        alt = p[6]
        if cmd == LAND:
            if alt not in (0, 0.0):
                reasons.append(f"LAND_ALTITUDE_NOT_ZERO: {i}")
        elif not (_finite(alt) and 0 < alt <= COPTER_MAX_ALT_M):
            reasons.append(f"ALTITUDE_OUT_OF_RANGE: {i} {alt}")
        x, y = to_gazebo(p[4], p[5])
        waypoints.append({"item_index": i, "command": cmd, "latitude_deg": p[4], "longitude_deg": p[5],
                          "relative_alt_m": alt, "gazebo_xy": [round(x, 3), round(y, 3)]})
    return {"status": "REJECTED" if reasons else "VALIDATED", "reasons": reasons, "waypoints": waypoints}


def validate_rover(plan_bytes: bytes, plan_path: Path | None, *, distance_m: float | None) -> dict:
    """Rover rules of the controller envelope, through the existing supervisor checks (no second rule set)."""
    doc = json.loads(plan_bytes)
    req = {"schema": rc.SCHEMA, "request_id": "dispatch", "vehicle_id": "rover_01",
           "plan": {"path": str(plan_path) if plan_path else "", "sha256": hashlib.sha256(plan_bytes).hexdigest(),
                    "firmware_type": doc["mission"].get("firmwareType"), "vehicle_type": doc["mission"].get("vehicleType")},
           "execution_binding": None, "route": rc.route_from_plan(plan_bytes), "frame_evidence": None,
           "limits": {"speed_mps": rpe.CONTROLLER_ENVELOPE["max_forward_mps"], "distance_m": distance_m,
                      "lateral_m": rpe.CONTROLLER_ENVELOPE["lateral_abort_m"],
                      "stop": {"speed_mps": rpe.CONTROLLER_ENVELOPE["stopped_linear_mps"],
                               "dwell_s": rpe.CONTROLLER_ENVELOPE["stopped_dwell_s"]}},
           "authority": None}
    formal = rc.check_request(req, plan_bytes, plan_path=plan_path)["formal"]
    safety = rpe.safety_check(req, plan_bytes)
    legs = safety["geometry"]["legs_m"]
    reasons = list(formal) + list(safety["blocking"])
    if any(l > 1.0 + 1e-6 for l in legs):
        reasons.append(f"LEG_LONGER_THAN_ACCREDITED_1_M: max {max(legs):.2f} m")
    waypoints = [{"item_index": i, "latitude_deg": it["params"][4], "longitude_deg": it["params"][5],
                  "gazebo_xy": [round(v, 3) for v in to_gazebo(it["params"][4], it["params"][5])]}
                 for i, it in enumerate(doc["mission"]["items"]) if it.get("command") == WAYPOINT]
    return {"status": "REJECTED" if reasons else "VALIDATED", "reasons": reasons, "waypoints": waypoints,
            "route_m": safety["geometry"]["route_m"], "legs_m": legs}


ROVER_NATIVE_SITL = {"strategy": "ROVER_NATIVE_GUIDED_SITL", "max_speed_mps": 1.0, "min_leg_m": 2.0, "max_leg_m": 10.0,
                     "max_route_m": 50.0, "accreditation": "ArduRover SITL native physics (no Gazebo), MAVLink GUIDED",
                     "consumes": "the .plan bytes (position targets, one per waypoint)", "auto_upload": "NOT_IMPLEMENTED"}


def validate_rover_native(doc: dict) -> dict:
    """Rover plan for ArduRover's OWN GUIDED navigation in SITL (WP_RADIUS-scale legs), not the sub-metre Gazebo
    controller. Strict: ArduRover plan, explicit speed <= 1 m/s, waypoints at altitude 0 in frame 3, 2-10 m legs."""
    m, reasons, wps = doc["mission"], [], []
    if (m.get("firmwareType"), m.get("vehicleType")) != (3, 10):
        reasons.append("NOT_AN_ARDUROVER_PLAN")
    if (doc.get("geoFence") or {}).get("polygons") or (doc.get("geoFence") or {}).get("circles") \
            or (doc.get("rallyPoints") or {}).get("points"):
        reasons.append("GEOFENCE_OR_RALLY_NOT_SUPPORTED")
    home = m.get("plannedHomePosition")
    if not (isinstance(home, list) and len(home) >= 2):
        reasons.append("PLANNED_HOME_MISSING")
    speed = None
    for i, it in enumerate(m.get("items", [])):
        c, p = it.get("command"), it.get("params") or []
        if c == SPEED:
            speed = p[1] if len(p) > 1 else None
            if not isinstance(speed, (int, float)) or not 0 < speed <= ROVER_NATIVE_SITL["max_speed_mps"]:
                reasons.append(f"SPEED_OUT_OF_PROFILE: index {i} {speed}")
        elif c == WAYPOINT:
            if it.get("frame") != 3 or (p[6] not in (0, 0.0)):
                reasons.append(f"WAYPOINT_FRAME_OR_ALTITUDE: index {i}")
            wps.append((p[4], p[5]))
        else:
            reasons.append(f"COMMAND_NOT_IN_PROFILE: index {i} {c}")
    if speed is None:
        reasons.append("EXPLICIT_SPEED_REQUIRED")
    legs = []
    prev = (home[0], home[1]) if isinstance(home, list) and len(home) >= 2 else None
    for lat, lon in wps:
        if prev:
            x0, y0 = to_gazebo(*prev); x1, y1 = to_gazebo(lat, lon)
            legs.append(round(math.hypot(x1 - x0, y1 - y0), 3))
        prev = (lat, lon)
    if any(not ROVER_NATIVE_SITL["min_leg_m"] <= l <= ROVER_NATIVE_SITL["max_leg_m"] for l in legs):
        reasons.append(f"LEG_OUT_OF_PROFILE: {legs}")
    if sum(legs) > ROVER_NATIVE_SITL["max_route_m"]:
        reasons.append(f"ROUTE_TOO_LONG: {sum(legs):.1f} m")
    if not wps:
        reasons.append("NO_WAYPOINTS")
    waypoints = [{"item_index": i, "latitude_deg": la, "longitude_deg": lo,
                  "gazebo_xy": [round(v, 3) for v in to_gazebo(la, lo)]} for i, (la, lo) in enumerate(wps)]
    return {"status": "REJECTED" if reasons else "VALIDATED", "reasons": reasons, "waypoints": waypoints,
            "legs_m": legs, "route_m": round(sum(legs), 3), "profile": ROVER_NATIVE_SITL["strategy"]}


def dispatch_plan(plan_path: Path, *, vehicle_id: str, expected_sha256: str | None = None,
                  rover_distance_m: float | None = None, rover_profile: str = "ACCREDITED_GAZEBO") -> dict:
    data = Path(plan_path).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    rec = {"vehicle_id": vehicle_id, "plan_path": str(plan_path), "plan_sha256": sha,
           "stages": {"IMPORTED": "FAILED", "VALIDATED": "NOT_REACHED", "TRANSFORMED": "NOT_REACHED",
                      "LOADED_AUTO": "NOT_AVAILABLE", "EXECUTED": "NOT_EXECUTED", "CONFIRMED": "NOT_CONFIRMED"},
           "reasons": []}
    if expected_sha256 is not None and sha != expected_sha256:
        rec["reasons"].append("PLAN_SHA256_DIFFERS_FROM_MANIFEST")
        return rec
    try:
        doc = json.loads(data)
    except ValueError:
        rec["reasons"].append("PLAN_NOT_JSON")
        return rec
    rec["stages"]["IMPORTED"] = "DONE"
    vclass = classify(doc)
    rec["vehicle_class"] = vclass
    if vclass is None:
        rec["stages"]["VALIDATED"] = "REJECTED"; rec["reasons"].append("UNKNOWN_VEHICLE_CLASS")
        return rec
    rec["execution"] = dict(STRATEGIES[vclass])
    if vclass == "ArduCopter":
        check = validate_copter(doc)
    elif rover_profile == "SITL_NATIVE":
        rec["execution"] = {k: v for k, v in ROVER_NATIVE_SITL.items() if k in ("strategy", "accreditation", "consumes", "auto_upload")}
        check = validate_rover_native(doc)
    elif rover_profile == "ACCREDITED_GAZEBO":
        check = validate_rover(data, Path(plan_path), distance_m=rover_distance_m)
    else:
        raise ValueError(f"unknown rover profile {rover_profile!r}")
    rec["validation"] = check
    rec["stages"]["VALIDATED"] = check["status"]
    rec["reasons"] += check["reasons"]
    if check["status"] == "VALIDATED":
        rec["stages"]["TRANSFORMED"] = ("READY: controller rebuilds tfg.rover.plan-route/1 from the same bytes at START"
                                        if vclass == "ArduRover" else "PAIRED_MISSION_JSON (generated with the plan)")
    return rec


def dispatch_mission(mission_dir: Path, *, rover_profile: str = "ACCREDITED_GAZEBO") -> dict:
    """All plans of one supervisor mission (manifest.json), vehicle by vehicle, plus the global view."""
    mission_dir = Path(mission_dir)
    manifest = json.loads((mission_dir / "manifest.json").read_bytes())
    vehicles = []
    for v in manifest["vehicles"]:
        rec = dispatch_plan(mission_dir / v["plan"]["path"], vehicle_id=v["vehicle_id"],
                            expected_sha256=v["plan"]["sha256"], rover_profile=rover_profile)
        declared = {"drone": "ArduCopter", "rover": "ArduRover"}.get(v.get("role"))
        if declared and rec.get("vehicle_class") not in (None, declared):
            rec["reasons"].append(f"PLAN_CLASS_{rec['vehicle_class']}_FOR_{v['role']}")
            rec["stages"]["VALIDATED"] = "REJECTED"
        vehicles.append(rec)
    dispatchable = [v["vehicle_id"] for v in vehicles if v["stages"]["VALIDATED"] == "VALIDATED"]
    return {"schema": SCHEMA, "mission_id": manifest["mission_id"], "manifest_sha256": manifest["manifest_sha256"],
            "execution_order": manifest.get("execution_order"), "vehicles": vehicles,
            "dispatchable": dispatchable,
            "global": ("ALL_VALIDATED_NOT_EXECUTED" if len(dispatchable) == len(vehicles)
                       else "PARTIALLY_VALIDATED_NOT_EXECUTED" if dispatchable else "NONE_VALIDATED"),
            "note": "Validation and transformation only. Receiving or validating a plan never authorizes executing it."}
