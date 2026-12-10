"""Supervisor-side connection to the future ground executor of ``tfg.rover.plan-mission-execution/1``.

Complements ``rover_contract`` (build_request / check_request). Nothing here starts, arms, uploads or moves
anything, and nothing here imports the rover controller: the controller (gazebo/ros2_gazebo/rover_demo_control.py,
gazebo/ros2_gazebo/rover_ground_executor.py, owned by the rover-controller work) stays the only operational path.

What this module adds:

``safety_check``       Limits the supervisor can check offline and ``check_request`` does not: every
                       DO_CHANGE_SPEED speed, the requested speed against the CONTROLLER envelope (not only against
                       the scenario), leg and route lengths from the plan coordinates, the stop/lateral limits.
``binding_check``      The request's ``execution_binding`` against the lifecycle record the protected lifecycle
                       writes (its START ``request.json`` scope + ``result.json`` identity). It proves consistency
                       with a recorded session, never liveness: live admission belongs to the controller.
``read_first_metre``   Reads the controller's one-metre report (``rover_demo_control.run`` return value) and
                       RE-DERIVES the verdict from its samples. The result is controller-readiness evidence for a
                       GUIDED single goal; it is never a ``.plan`` mission result and never completes a task.
``read_plan_result``   Reads a ``safeflight.sitl-result`` v1 + receipt for a ``.plan`` execution, verifies the HMAC
                       and the binding to the request, and returns a ``tfg.multiagent.vehicle-observation/1``.
``vehicle_state``      Integrates admission, first-metre evidence and observation into the multiagent vehicle result.

No result is ever synthesized here: without an authentic file the state is NOT_EXECUTED.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
from pathlib import Path

from mission_control.execution import requests as ex
from mission_control.execution import results as rs
from mission_control.execution import rover_contract as rc

# The controller's first-trial envelope, as declared in gazebo/ros2_gazebo/rover_demo_control.py (LIMITS / CONTRACT) of the
# rover-controller work, sha256 fe88dea3ba59ff3c53434b37cb1c8ded10339e77c0b06637fbe7e2210185e439 (the hash bound in
# its START scope of 2026-11-25; re-pinned 25/11 after a read_execution-only change, LIMITS/CONTRACT unchanged). Pinned, not imported: the supervisor must not load the controller.
# Since 2.0 the hash only records which version was reviewed: the test compares these values with LIMITS/CONTRACT (D7).
CONTROLLER_ENVELOPE = {
    "source": "gazebo/ros2_gazebo/rover_demo_control.py",
    "source_sha256": "fe88dea3ba59ff3c53434b37cb1c8ded10339e77c0b06637fbe7e2210185e439",
    "max_forward_mps": 0.10, "distance_m": 1.0, "longitudinal_tolerance_m": 0.15, "lateral_abort_m": 0.15,
    "absolute_abort_m": 1.50, "stopped_linear_mps": 0.02, "stopped_dwell_s": 3.0,
    "scope": "ONE bounded GUIDED goal; a full route needs a new complete mission scope",
}
DO_CHANGE_SPEED = 178
NAV_WAYPOINT = 16
EARTH_RADIUS_M = 6371008.8
FIRST_METRE_KIND = "GUIDED_SINGLE_GOAL_FIRST_METRE"
FIRST_METRE_STATUSES = ("CONTROL_COMPLETE_PENDING_PROTECTED_CLOSE", "FAILED", "UNCONFIRMED",
                        # ros2_gazebo.rover_demo_target.execute rewrites the control status after the protected close:
                        "SUCCESS", "NOT_STARTED", "NOT_STARTED_GUID_RESTORED")
# Combined motion START (ros2_gazebo.rover_demo_inputs.motion_trial, 25/11/2026): the report must also prove that
# GUID_TIMEOUT was restored and that the same-session socket admission attributed XRCE and FDM to one ardurover.
COMBINED_REQUIRED = {"guid_timeout_restored": True,
                     "socket_admission.status": "SAME_PROCESS_XRCE_AND_FDM_CANDIDATE"}
MANDATORY_CRITERIA = ("mission_readback_match", "all_waypoints_reached", "mission_end_reached")


def _ground_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Haversine distance between two (lat, lon) in degrees. Planning arithmetic, not a frame transform."""
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def plan_geometry(plan_bytes: bytes) -> dict:
    mission = json.loads(plan_bytes)["mission"]
    home = mission.get("plannedHomePosition")
    points = [(it["params"][4], it["params"][5]) for it in mission["items"]
              if it.get("command") == NAV_WAYPOINT and it.get("params")]
    stops = ([(home[0], home[1])] if isinstance(home, list) and len(home) >= 2 else []) + points
    legs = [round(_ground_m(a, b), 3) for a, b in zip(stops, stops[1:])]
    speeds = [{"index": i, "speed_type": it["params"][0], "speed_mps": it["params"][1]}
              for i, it in enumerate(mission["items"]) if it.get("command") == DO_CHANGE_SPEED]
    return {"home": home, "waypoints": len(points), "legs_m": legs, "route_m": round(sum(legs), 3),
            "cruise_speed_mps": mission.get("cruiseSpeed"), "speed_changes": speeds,
            "note": "great-circle lengths between declared WGS84 points; not odometry, not a frame transform"}


def safety_check(req: dict, plan_bytes: bytes, *, envelope: dict = CONTROLLER_ENVELOPE) -> dict:
    """Offline safety limits. ``blocking`` must be empty before a request can be handed to the controller."""
    blocking, notes = [], []
    geo = plan_geometry(plan_bytes)
    limits = req.get("limits") or {}
    speed = limits.get("speed_mps")
    if not isinstance(speed, (int, float)) or speed <= 0:
        blocking.append("SPEED_LIMIT_MISSING")
    elif speed > envelope["max_forward_mps"] + 1e-9:
        blocking.append(f"REQUEST_SPEED_EXCEEDS_CONTROLLER: {speed} > {envelope['max_forward_mps']} m/s "
                        "(scenario limit is not the controller envelope)")
    cap = min(v for v in (speed if isinstance(speed, (int, float)) and speed > 0 else math.inf,
                          envelope["max_forward_mps"]))
    cruise = geo["cruise_speed_mps"]
    if isinstance(cruise, (int, float)) and cruise > cap + 1e-9:
        blocking.append(f"PLAN_CRUISE_SPEED_EXCEEDS_LIMIT: {cruise} > {cap} m/s (no silent rewrite)")
    for change in geo["speed_changes"]:
        value = change["speed_mps"]
        if change["speed_type"] not in (0, 1):
            blocking.append(f"SPEED_CHANGE_TYPE_UNSUPPORTED: index {change['index']} type {change['speed_type']}")
        elif not isinstance(value, (int, float)) or value <= 0:
            # -1 / 0 mean "no change" or "stop" in MAVLink; neither is a declared bounded speed
            blocking.append(f"SPEED_CHANGE_NOT_EXPLICIT: index {change['index']} value {value}")
        elif value > cap + 1e-9:
            blocking.append(f"SPEED_CHANGE_EXCEEDS_LIMIT: index {change['index']} {value} > {cap} m/s")
    distance = limits.get("distance_m")
    if isinstance(distance, (int, float)) and geo["route_m"] > distance + 0.01:
        blocking.append(f"ROUTE_EXCEEDS_DISTANCE_LIMIT: {geo['route_m']} > {distance} m")
    for key in ("lateral_m", "stop"):
        if limits.get(key) in (None, ""):
            blocking.append(f"LIMIT_NOT_APPROVED: {key}")
    lateral = limits.get("lateral_m")
    if isinstance(lateral, (int, float)) and lateral > envelope["lateral_abort_m"] + 1e-9:
        blocking.append(f"LATERAL_LIMIT_EXCEEDS_CONTROLLER: {lateral} > {envelope['lateral_abort_m']} m")
    if geo["waypoints"] > 1 or geo["route_m"] > envelope["distance_m"] + envelope["longitudinal_tolerance_m"]:
        notes.append("OUTSIDE_FIRST_METRE_SCOPE: a route needs its own complete mission scope and approvals")
    return {"status": "BLOCKED" if blocking else "WITHIN_DECLARED_LIMITS", "blocking": blocking,
            "notes": notes, "geometry": geo, "envelope": envelope,
            "note": "WITHIN_DECLARED_LIMITS is an offline verdict; it never authorizes motion"}


def _lifecycle_binding(scope: dict, result: dict) -> dict:
    identity = result.get("identity") or {}
    state = identity.get("state") or {}
    return {"session_id": scope.get("owner_id"), "engine_id": identity.get("engine_id"),
            "container_id": identity.get("container_id"), "image_id": identity.get("image_id"),
            "container_created_at": identity.get("created_at"), "container_started_at": state.get("StartedAt"),
            "host_boot_id": scope.get("host_boot_id")}


def binding_from_lifecycle(request_json: dict, result_json: dict) -> dict:
    """Derive the binding fields from the protected lifecycle files (START request.json + result.json)."""
    scope = request_json.get("scope") if "scope" in request_json else request_json
    return _lifecycle_binding(scope or {}, result_json)


def binding_check(req: dict, request_json: dict, result_json: dict) -> dict:
    """Consistency of ``execution_binding`` with one recorded protected lifecycle session."""
    reasons = []
    scope = request_json.get("scope") if "scope" in request_json else request_json
    if not isinstance(scope, dict) or scope.get("action") != "start":
        reasons.append("LIFECYCLE_SCOPE_NOT_A_START")
    if result_json.get("movement_authorized") not in (False, True):
        reasons.append("LIFECYCLE_RESULT_SHAPE_UNKNOWN")
    op = str(result_json.get("operation_path") or "")
    expected = _lifecycle_binding(scope or {}, result_json)
    if expected["session_id"] and expected["session_id"] not in op:
        reasons.append("LIFECYCLE_RESULT_FOR_ANOTHER_SESSION")
    binding = req.get("execution_binding")
    if not isinstance(binding, dict):
        reasons.append("EXECUTION_BINDING_MISSING")
    else:
        for key in rc.BINDING_FIELDS:
            if not expected.get(key):
                reasons.append(f"LIFECYCLE_FIELD_ABSENT: {key}")
            elif binding.get(key) != expected[key]:
                reasons.append(f"BINDING_MISMATCH: {key}")
    running = ((result_json.get("identity") or {}).get("state") or {}).get("Running")
    return {"status": "CONSISTENT_WITH_RECORDED_SESSION" if not reasons else "MISMATCH", "reasons": reasons,
            "recorded_running": running,
            "note": "consistency with a recorded session; liveness is checked only by the controller"}


def _sha(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_first_metre(report: dict, *, request_json: dict, result_json: dict,
                     envelope: dict = CONTROLLER_ENVELOPE) -> dict:
    """Re-derive the one-metre verdict from the controller report; never trust its labels alone.

    Returns tfg.multiagent.first-metre-evidence/1 with ``state`` MEASURED_SUCCESS, MEASURED_FAILURE, INCOMPLETE
    or REJECTED. Even MEASURED_SUCCESS is controller readiness for one GUIDED goal, not a ``.plan`` execution."""
    out = {"schema": "tfg.multiagent.first-metre-evidence/1", "kind": FIRST_METRE_KIND, "state": "REJECTED",
           "reasons": [], "binding": binding_from_lifecycle(request_json, result_json),
           "report_sha256": _sha(report), "counts_as_plan_execution": False, "envelope": envelope}
    r = out["reasons"]
    if not isinstance(report, dict) or report.get("status") not in FIRST_METRE_STATUSES:
        r.append(f"UNKNOWN_REPORT_STATUS: {report.get('status') if isinstance(report, dict) else type(report)}")
        return out
    if report["status"].startswith("NOT_STARTED"):
        out["state"] = "INCOMPLETE"
        r.append("CONTROL_NOT_STARTED: " + str(report.get("error") or report.get("phase"))[:200])
        return out
    if "phase" in report:   # combined motion START report
        if report.get("guid_timeout_restored") is not True:
            r.append("GUID_TIMEOUT_RESTORATION_NOT_PROVEN")
        if (report.get("socket_admission") or {}).get("status") != COMBINED_REQUIRED["socket_admission.status"]:
            r.append("SOCKET_ADMISSION_NOT_PROVEN")
        if r:
            return out
        out["socket_owner_pid"] = report["socket_admission"].get("owner", {}).get("pid")
    samples = report.get("samples")
    if report["status"] == "UNCONFIRMED" or not isinstance(samples, list) or not samples:
        out["state"] = "INCOMPLETE"
        r.append("NO_MEASURED_SAMPLES" if not samples else "CONTROLLER_UNCONFIRMED")
        if report.get("error"):
            r.append(f"CONTROLLER_ERROR: {str(report['error'])[:200]}")
        return out
    keys = ("x", "y", "along_m", "lateral_m", "speed_mps", "received_monotonic_s")
    if any(not isinstance(s, dict) or any(not isinstance(s.get(k), (int, float)) or not math.isfinite(s[k])
                                          for k in keys) for s in samples):
        r.append("SAMPLE_SHAPE_INVALID")
        return out
    times = [s["received_monotonic_s"] for s in samples]
    if any(b < a for a, b in zip(times, times[1:])):
        r.append("SAMPLE_CLOCK_NOT_MONOTONIC")
        return out
    path = sum(math.hypot(b["x"] - a["x"], b["y"] - a["y"]) for a, b in zip(samples, samples[1:]))
    if isinstance(report.get("path_distance_m"), (int, float)) and abs(path - report["path_distance_m"]) > 1e-6:
        r.append("PATH_DISTANCE_CONTRADICTS_SAMPLES")
    # anchor = first sample minus its own along/lateral offset is not recoverable in general; use the reported
    # along/lateral (controller's projection) and check they are consistent with the sample-to-sample geometry.
    last = samples[-1]
    max_speed = max(s["speed_mps"] for s in samples)
    max_lateral = max(abs(s["lateral_m"]) for s in samples)
    net = report.get("net_displacement_m")
    checks = {
        "speed_within_limit": max_speed <= envelope["max_forward_mps"] + 1e-9,
        "lateral_within_abort": max_lateral <= envelope["lateral_abort_m"] + 1e-9,
        "along_within_tolerance": abs(last["along_m"] - envelope["distance_m"]) <= envelope["longitudinal_tolerance_m"],
        "net_consistent_with_projection": isinstance(net, (int, float))
        and abs(net - math.hypot(last["along_m"], last["lateral_m"])) <= 1e-3,
        "net_within_absolute_abort": isinstance(net, (int, float)) and net <= envelope["absolute_abort_m"],
        "stopped_dwell": isinstance(report.get("stopped_dwell_s"), (int, float))
        and report["stopped_dwell_s"] >= envelope["stopped_dwell_s"],
        "final_speed_stopped": last["speed_mps"] <= envelope["stopped_linear_mps"] + 1e-9,
        "disarmed": (report.get("finalization") or {}).get("status") == "DISARMED_STATIONARY_OBSERVED",
        "policies_restored": report.get("policies_restored") == [True, False, False],
    }
    lifecycle_closed = (result_json.get("success") is True
                        and str(result_json.get("status", "")).startswith("CLOSED")
                        and ((result_json.get("identity") or {}).get("state") or {}).get("Running") is False)
    checks["protected_close_recorded"] = lifecycle_closed
    out["checks"] = checks
    out["metrics"] = {"along_m": last["along_m"], "lateral_m": last["lateral_m"], "path_m": round(path, 4),
                      "net_displacement_m": net, "max_speed_mps": max_speed, "max_lateral_m": max_lateral,
                      "samples": len(samples), "duration_s": times[-1] - times[0]}
    out["controller_claims"] = {"status": report["status"], "movement_success": report.get("movement_success")}
    failed = [k for k, ok in checks.items() if not ok]
    if "PATH_DISTANCE_CONTRADICTS_SAMPLES" in r:
        out["state"] = "REJECTED"
    elif not failed and report.get("movement_success") is True:
        out["state"] = "MEASURED_SUCCESS"
    elif failed == ["protected_close_recorded"] and report.get("movement_success") is True:
        out["state"] = "INCOMPLETE"
        r.append("PROTECTED_CLOSE_NOT_RECORDED")
    else:
        out["state"] = "MEASURED_FAILURE"
        r += [f"CHECK_FAILED: {k}" for k in failed]
        if report.get("movement_success") is True and failed:
            r.append("CONTROLLER_LABEL_CONTRADICTS_SAMPLES")
    return out


def verify_receipt(result_bytes: bytes, receipt: dict, key: bytes) -> list[str]:
    reasons = []
    if receipt.get("schema") != "safeflight.sitl-receipt" or receipt.get("schema_version") != 1 \
            or receipt.get("algorithm") != "HMAC-SHA256":
        return ["RECEIPT_SCHEMA_UNKNOWN"]
    digest = hashlib.sha256(result_bytes).hexdigest()
    if receipt.get("result_sha256") != digest:
        reasons.append("RECEIPT_FOR_OTHER_BYTES")
    msg = f"{rs.RECEIPT_DOMAIN}\n{receipt.get('run_id')}\n{digest}\n".encode("utf-8")
    if not hmac.compare_digest(hmac.new(key, msg, hashlib.sha256).hexdigest(), str(receipt.get("hmac_sha256"))):
        reasons.append("RECEIPT_HMAC_INVALID")
    return reasons


def read_plan_result(result_path: Path, receipt_path: Path, *, key: bytes, req: dict, task_id: str) -> dict:
    """Authentic ``.plan`` execution result -> vehicle observation. Refuses anything it cannot bind."""
    result_bytes = Path(result_path).read_bytes()
    result = json.loads(result_bytes)
    receipt = json.loads(Path(receipt_path).read_bytes())
    reasons = verify_receipt(result_bytes, receipt, key)
    if result.get("schema") != "safeflight.sitl-result" or result.get("schema_version") != 1:
        reasons.append("RESULT_SCHEMA_UNKNOWN")
    if result.get("synthetic") is not False:
        reasons.append("RESULT_SYNTHETIC")
    if receipt.get("run_id") != result.get("run_id"):
        reasons.append("RECEIPT_RUN_ID_MISMATCH")
    vehicle = result.get("vehicle") or {}
    if vehicle.get("vehicle_id") != req.get("vehicle_id") or vehicle.get("vehicle") != "ArduRover":
        reasons.append("RESULT_FOR_ANOTHER_VEHICLE")
    mission = result.get("mission") or {}
    if mission.get("source_plan_sha256") != (req.get("plan") or {}).get("sha256"):
        reasons.append("RESULT_FOR_ANOTHER_PLAN")
    env = result.get("environment") or {}
    binding = req.get("execution_binding") or {}
    for key_name in ("session_id", "container_id", "image_id"):
        if key_name in env and env[key_name] != binding.get(key_name):
            reasons.append(f"RESULT_ENVIRONMENT_MISMATCH: {key_name}")
    status = (result.get("execution") or {}).get("status")
    reverse = {v: k for k, v in rs.SF_STATUS.items()}
    if status not in reverse:
        reasons.append(f"RESULT_STATUS_UNKNOWN: {status}")
    if reasons:
        return {"status": "REJECTED", "reasons": reasons, "observation": None}
    criteria = result.get("criteria") or []
    missing = [c for c in MANDATORY_CRITERIA if c not in {x.get("id") for x in criteria}]
    obs = ex.observation(
        req["vehicle_id"], task_id, data_kind="REAL_SITL", status=reverse[status],
        plan_sha256=mission["source_plan_sha256"], executed_artifact_sha256=mission.get("executed_plan_sha256"),
        transformed=bool(mission.get("transformed")), transformations=mission.get("transformations"),
        started_at=result["execution"].get("started_at"), finished_at=result["execution"].get("finished_at"),
        criteria=criteria, metrics=result.get("metrics"),
        evidence=[{"path": str(result_path), "sha256": hashlib.sha256(result_bytes).hexdigest()},
                  {"path": str(receipt_path), "sha256": hashlib.sha256(Path(receipt_path).read_bytes()).hexdigest()}],
        failure_reason=result["execution"].get("failure_reason"), executor="tfg.rover.plan-mission-execution/1",
        request={"request_id": req.get("request_id")})
    return {"status": "ACCEPTED", "reasons": [f"MANDATORY_CRITERION_ABSENT: {c}" for c in missing],
            "observation": obs, "verdict": result.get("verdict")}


def vehicle_state(vehicle: dict, *, validation: str, approval: dict | None, admission: dict,
                  safety: dict | None = None, observation: dict | None = None,
                  first_metre: dict | None = None, safeflight: dict | None = None) -> dict:
    """Multiagent vehicle result. A first-metre evidence never changes the .plan task's execution state."""
    errors = list(admission.get("formal") or []) + list((safety or {}).get("blocking") or [])
    if observation is None:
        errors += list(admission.get("pending") or [])
    vr = rs.vehicle_result(vehicle, validation=validation, approval=approval, gate=None, obs=observation,
                           errors=errors, safeflight=safeflight)
    vr["controller_readiness"] = None if first_metre is None else {
        "kind": first_metre["kind"], "state": first_metre["state"], "reasons": first_metre["reasons"],
        "metrics": first_metre.get("metrics"), "report_sha256": first_metre["report_sha256"],
        "counts_as_plan_execution": False}
    if observation is None:
        vr["execution"]["state"] = "BLOCKED" if errors else "NOT_EXECUTED"
    return vr


# ================================================================ multi-waypoint .plan route (25/11/2026)

ROUTE_KIND = "PLAN_ROUTE_GUIDED_SEQUENCE"


def read_route_execution(report: dict, *, request_json: dict, result_json: dict, plan_bytes: bytes | None = None,
                         envelope: dict = CONTROLLER_ENVELOPE) -> dict:
    """Controller report of a .plan route (ros2_gazebo.rover_demo_control._consume_route) -> plan-mission evidence.

    Re-derives every leg from its samples. PLAN_MISSION_COMPLETED only if: the plan hash bound in the START scope is
    the executed one, every waypoint arrived in order within tolerance, every leg stayed in its corridor and under
    the speed limit, the final stop and DISARM were observed, GUID_TIMEOUT and policies were restored, the socket
    admission passed and the protected close was recorded. Executed as sequential GUIDED goals: transformed=True,
    mission_readback_match NOT_APPLICABLE (no AUTO upload)."""
    scope = (request_json or {}).get("scope") or request_json or {}
    route_contract = scope.get("route_contract") or {}
    route = route_contract.get("route") or {}
    out = {"schema": "tfg.multiagent.plan-route-evidence/1", "kind": ROUTE_KIND, "state": "REJECTED", "reasons": [],
           "plan_sha256": route.get("plan_sha256"), "counts_as_plan_execution": False,
           "binding": binding_from_lifecycle(request_json, result_json), "report_sha256": _sha(report)}
    r = out["reasons"]
    if not isinstance(report, dict) or report.get("kind") != ROUTE_KIND:
        r.append("NOT_A_ROUTE_REPORT")
        return out
    if not route or report.get("plan_sha256") != route.get("plan_sha256") or report.get("route_sha256") != route.get("route_sha256"):
        r.append("PLAN_OR_ROUTE_NOT_THE_AUTHORIZED_ONE")
        return out
    if plan_bytes is not None and hashlib.sha256(plan_bytes).hexdigest() != route["plan_sha256"]:
        r.append("PLAN_BYTES_DIFFER")
        return out
    if str(report.get("status", "")).startswith("NOT_STARTED"):
        out["state"] = "INCOMPLETE"
        r.append("CONTROL_NOT_STARTED: " + str(report.get("error"))[:200])
        return out
    waypoints, legs = route["waypoints"], report.get("legs") or []
    per_leg = []
    for n, wp in enumerate(waypoints):
        leg = legs[n] if n < len(legs) else None
        expected = "STOP_OBSERVED" if wp["final"] else "ARRIVED_STATIONARY_GUIDED"
        if leg is None:
            per_leg.append({"leg": n + 1, "reached": False, "reason": "NOT_EXECUTED"}); continue
        samples = leg.get("samples") or []
        vmax = max((s["speed_mps"] for s in samples), default=None)
        lat = max((abs(s["lateral_m"]) for s in samples), default=None)
        arrival = leg.get("arrival_xy")
        err = math.hypot(arrival[0] - wp["x_m"], arrival[1] - wp["y_m"]) if arrival else None
        ok = (leg.get("status") == expected and err is not None and err <= 0.15 and vmax is not None
              and vmax <= envelope["max_forward_mps"] + 1e-9 and lat is not None and lat <= envelope["lateral_abort_m"] + 1e-9)
        per_leg.append({"leg": n + 1, "item_index": wp["item_index"], "status": leg.get("status"), "reached": ok,
                        "arrival_error_m": err, "max_speed_mps": vmax, "max_lateral_m": lat,
                        "path_m": leg.get("path_m"), "samples": len(samples)})
    out["legs"] = per_leg
    checks = {
        "all_waypoints_reached_in_order": len(legs) == len(waypoints) and all(l["reached"] for l in per_leg),
        "final_stop_and_hold": (report.get("stopped_dwell_s") or 0) >= envelope["stopped_dwell_s"],
        "disarmed": (report.get("finalization") or {}).get("status") == "DISARMED_STATIONARY_OBSERVED",
        "guid_timeout_restored": report.get("guid_timeout_restored") is True,
        "policies_restored": report.get("policies_restored") == [True, False, False],
        "socket_admission": (report.get("socket_admission") or {}).get("status") == COMBINED_REQUIRED["socket_admission.status"],
        "protected_close_recorded": (result_json.get("success") is True and str(result_json.get("status", "")).startswith("CLOSED")
                                     and ((result_json.get("identity") or {}).get("state") or {}).get("Running") is False),
    }
    out["checks"] = checks
    out["metrics"] = {"waypoints": len(waypoints), "legs_executed": len(legs), "path_m": report.get("path_distance_m"),
                      "final_error_m": report.get("final_error_m"),
                      "max_speed_mps": max((l.get("max_speed_mps") or 0) for l in per_leg) if per_leg else None,
                      "max_lateral_m": max((l.get("max_lateral_m") or 0) for l in per_leg) if per_leg else None}
    failed = [k for k, v in checks.items() if not v]
    if not failed and report.get("movement_success") is True:
        out.update(state="PLAN_MISSION_COMPLETED", counts_as_plan_execution=True)
    elif failed == ["protected_close_recorded"]:
        out["state"] = "INCOMPLETE"; r.append("PROTECTED_CLOSE_NOT_RECORDED")
    else:
        out["state"] = "MEASURED_FAILURE"; r += [f"CHECK_FAILED: {k}" for k in failed]
    out["safeflight_criteria"] = [
        {"id": "mission_readback_match", "result": "not_applicable",
         "detail": "executed as sequential GUIDED goals, no AUTO mission upload"},
        {"id": "all_waypoints_reached", "result": "pass" if checks["all_waypoints_reached_in_order"] else "fail"},
        {"id": "mission_end_reached", "result": "pass" if checks["final_stop_and_hold"] and checks["disarmed"] else "fail"}]
    out["transformed"] = True
    out["executed_artifact"] = {"kind": route.get("executed_as"), "route_sha256": route.get("route_sha256")}
    return out
