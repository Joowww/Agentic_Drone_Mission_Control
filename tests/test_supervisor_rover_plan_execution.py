"""Offline tests of the supervisor connection to tfg.rover.plan-mission-execution/1.

Every report/result below is a labelled TEST FIXTURE built in this file: none claims to be, or replaces, a real
rover execution. Nothing starts, arms or moves anything; the rover controller is never imported."""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
from pathlib import Path

import pytest

from mission_control.execution import results as rs
from mission_control.execution import rover_contract as rc
from mission_control.execution import rover_plan as rpe

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_PLAN = ROOT / "multiagent/fixtures/supervisor/examples/agri_parcel_3v/plans/rover.plan"
CONTROLLER = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control")
RECORDED = CONTROLLER / "evaluation/rover_socket_admission_start_20261125T064438Z"
HOME = (-35.36333386, 149.165237)


def plan_bytes(points, *, cruise=0.1, speed_change=0.1):
    items = []
    if speed_change is not None:
        items.append({"type": "SimpleItem", "command": 178, "frame": 2, "doJumpId": 1,
                      "params": [1, speed_change, 0, 0, 0, 0, 0], "autoContinue": True})
    for n, (lat, lon) in enumerate(points):
        items.append({"type": "SimpleItem", "command": 16, "frame": 3, "doJumpId": len(items) + 1,
                      "params": [0, 0, 0, None, lat, lon, 0], "autoContinue": True})
    return json.dumps({"fileType": "Plan", "version": 1, "groundStation": "QGroundControl",
                       "mission": {"cruiseSpeed": cruise, "firmwareType": 3, "vehicleType": 10, "hoverSpeed": 1,
                                   "globalPlanAltitudeMode": 1, "plannedHomePosition": [*HOME, 584.0],
                                   "version": 2, "items": items},
                       "geoFence": {"circles": [], "polygons": [], "version": 2},
                       "rallyPoints": {"points": [], "version": 2}}).encode()


def one_metre_north():
    return (HOME[0] + 1.0 / 111194.9, HOME[1])


def request(data, *, speed=0.1, distance=1.2, lateral=0.15, stop={"speed_mps": 0.02, "dwell_s": 3.0}):
    mission = json.loads(data)["mission"]
    return {"schema": rc.SCHEMA, "request_id": "fixture.rover1.0001", "vehicle_id": "rover1",
            "plan": {"path": "plans/rover.plan", "sha256": hashlib.sha256(data).hexdigest(),
                     "firmware_type": mission["firmwareType"], "vehicle_type": mission["vehicleType"]},
            "execution_binding": None, "route": rc.route_from_plan(data), "frame_evidence": None,
            "limits": {"speed_mps": speed, "distance_m": distance, "lateral_m": lateral, "stop": stop},
            "authority": None}


LIFECYCLE_REQUEST = {"status": "AWAITING_AUTHORIZATION", "scope": {
    "schema": "tfg.rover-demo-lifecycle/1", "action": "start", "target": "tfg-rover-demo-20261124",
    "owner_id": "fixture-session", "host_boot_id": "fixture-boot"}}
LIFECYCLE_RESULT = {"status": "CLOSED_COMPLETE", "success": True,
                    "operation_path": "/x/simulation_lifecycle/fixture-session/operation.json",
                    "identity": {"engine_id": "fixture-engine", "container_id": "fixture-container",
                                 "image_id": "sha256:fixture", "name": "/tfg-rover-demo-20261124",
                                 "created_at": "2026-11-24T17:30:19Z",
                                 "state": {"Running": False, "StartedAt": "2026-11-25T06:47:45Z"}},
                    "movement_authorized": False}


def first_metre_report(*, along=1.02, lateral=0.03, speed=0.09, success=True):
    """TEST FIXTURE in the shape returned by rover_demo_control.run(); not a real run."""
    samples, t = [], 0.0
    for n in range(11):
        f = n / 10
        samples.append({"x": along * f, "y": lateral * f, "along_m": along * f, "lateral_m": lateral * f,
                        "speed_mps": speed if 0 < n < 10 else 0.0, "received_monotonic_s": t})
        t += 1.2
    path = sum(math.hypot(b["x"] - a["x"], b["y"] - a["y"]) for a, b in zip(samples, samples[1:]))
    return {"status": "CONTROL_COMPLETE_PENDING_PROTECTED_CLOSE" if success else "FAILED",
            "movement_success": success, "samples": samples, "path_distance_m": path,
            "net_displacement_m": math.hypot(along, lateral), "stopped_dwell_s": 3.1,
            "finalization": {"status": "DISARMED_STATIONARY_OBSERVED"}, "policies_restored": [True, False, False]}


# ---------------------------------------------------------------- safety limits

def test_one_metre_plan_within_controller_envelope_is_offline_valid():
    data = plan_bytes([one_metre_north()])
    out = rpe.safety_check(request(data), data)
    assert out["status"] == "WITHIN_DECLARED_LIMITS", out["blocking"]
    assert abs(out["geometry"]["route_m"] - 1.0) < 0.01 and out["notes"] == []


def test_do_change_speed_above_limit_is_blocked_even_if_cruise_is_low():
    data = plan_bytes([one_metre_north()], cruise=0.1, speed_change=2.0)
    assert rc.check_request(request(data), data)["formal"] == []       # the existing check does not see it
    out = rpe.safety_check(request(data), data)
    assert any(b.startswith("SPEED_CHANGE_EXCEEDS_LIMIT") for b in out["blocking"])


@pytest.mark.parametrize("value", [-1, 0, "fast"])
def test_do_change_speed_without_explicit_bounded_value_is_blocked(value):
    data = plan_bytes([one_metre_north()], speed_change=value)
    assert any(b.startswith("SPEED_CHANGE_NOT_EXPLICIT") for b in rpe.safety_check(request(data), data)["blocking"])


def test_scenario_speed_is_capped_by_controller_envelope():
    """The example scenario declares 1.0 m/s; check_request accepts it because it compares the plan with the
    request's own limit. The controller envelope is 0.10 m/s."""
    data = EXAMPLE_PLAN.read_bytes()
    req = request(data, speed=1.0, distance=None)
    assert not any("SPEED" in f for f in rc.check_request(req, data)["formal"])
    blocking = rpe.safety_check(req, data)["blocking"]
    assert any(b.startswith("REQUEST_SPEED_EXCEEDS_CONTROLLER") for b in blocking)
    assert any(b.startswith("SPEED_CHANGE_EXCEEDS_LIMIT") for b in blocking)


def test_route_longer_than_approved_distance_and_multi_leg_scope():
    data = plan_bytes([one_metre_north(), (one_metre_north()[0], HOME[1] + 1 / 91000)])
    out = rpe.safety_check(request(data, distance=1.2), data)
    assert any(b.startswith("ROUTE_EXCEEDS_DISTANCE_LIMIT") for b in out["blocking"])
    assert out["notes"] and out["notes"][0].startswith("OUTSIDE_FIRST_METRE_SCOPE")


def test_missing_stop_or_wider_lateral_limit_blocks():
    data = plan_bytes([one_metre_north()])
    assert "LIMIT_NOT_APPROVED: stop" in rpe.safety_check(request(data, stop=None), data)["blocking"]
    assert any(b.startswith("LATERAL_LIMIT_EXCEEDS_CONTROLLER")
               for b in rpe.safety_check(request(data, lateral=0.5), data)["blocking"])


# ---------------------------------------------------------------- identity / hashes

def bound_request(data):
    req = request(data)
    req["execution_binding"] = rpe.binding_from_lifecycle(LIFECYCLE_REQUEST, LIFECYCLE_RESULT)
    return req


def test_binding_consistent_with_recorded_lifecycle():
    data = plan_bytes([one_metre_north()])
    out = rpe.binding_check(bound_request(data), LIFECYCLE_REQUEST, LIFECYCLE_RESULT)
    assert out["status"] == "CONSISTENT_WITH_RECORDED_SESSION", out["reasons"]


@pytest.mark.parametrize("field", rc.BINDING_FIELDS)
def test_every_binding_field_is_compared(field):
    data = plan_bytes([one_metre_north()])
    req = bound_request(data)
    req["execution_binding"][field] = "other"
    assert f"BINDING_MISMATCH: {field}" in rpe.binding_check(req, LIFECYCLE_REQUEST, LIFECYCLE_RESULT)["reasons"]


def test_result_of_another_session_is_rejected():
    other = copy.deepcopy(LIFECYCLE_RESULT)
    other["operation_path"] = "/x/simulation_lifecycle/another/operation.json"
    data = plan_bytes([one_metre_north()])
    assert "LIFECYCLE_RESULT_FOR_ANOTHER_SESSION" in rpe.binding_check(bound_request(data), LIFECYCLE_REQUEST,
                                                                       other)["reasons"]


@pytest.mark.skipif(not (RECORDED / "result.json").exists(), reason="controller evidence not present")
def test_binding_derivation_reads_the_real_lifecycle_record_shape():
    """Read-only: the controller's recorded files have every field the binding needs."""
    req_json = json.loads((RECORDED / "request.json").read_bytes())
    res_json = json.loads((RECORDED / "result.json").read_bytes())
    binding = rpe.binding_from_lifecycle(req_json, res_json)
    assert all(binding[k] for k in rc.BINDING_FIELDS), binding
    assert binding["session_id"] in res_json["operation_path"]


# ---------------------------------------------------------------- first metre evidence

def test_first_metre_success_is_rederived_and_never_a_plan_execution():
    out = rpe.read_first_metre(first_metre_report(), request_json=LIFECYCLE_REQUEST, result_json=LIFECYCLE_RESULT)
    assert out["state"] == "MEASURED_SUCCESS", out
    assert out["counts_as_plan_execution"] is False and all(out["checks"].values())


@pytest.mark.parametrize("kwargs,check", [({"speed": 0.12}, "speed_within_limit"),
                                          ({"lateral": 0.2}, "lateral_within_abort"),
                                          ({"along": 0.7}, "along_within_tolerance")])
def test_controller_success_label_contradicted_by_samples(kwargs, check):
    out = rpe.read_first_metre(first_metre_report(**kwargs), request_json=LIFECYCLE_REQUEST,
                               result_json=LIFECYCLE_RESULT)
    assert out["state"] == "MEASURED_FAILURE" and f"CHECK_FAILED: {check}" in out["reasons"]
    assert "CONTROLLER_LABEL_CONTRADICTS_SAMPLES" in out["reasons"]


def test_tampered_path_distance_is_rejected():
    report = first_metre_report()
    report["path_distance_m"] += 0.5
    assert rpe.read_first_metre(report, request_json=LIFECYCLE_REQUEST,
                                result_json=LIFECYCLE_RESULT)["state"] == "REJECTED"


def test_without_protected_close_success_stays_incomplete():
    open_result = copy.deepcopy(LIFECYCLE_RESULT)
    open_result["identity"]["state"]["Running"] = True
    out = rpe.read_first_metre(first_metre_report(), request_json=LIFECYCLE_REQUEST, result_json=open_result)
    assert out["state"] == "INCOMPLETE" and "PROTECTED_CLOSE_NOT_RECORDED" in out["reasons"]


def test_unconfirmed_or_sampleless_report_is_incomplete():
    out = rpe.read_first_metre({"status": "UNCONFIRMED", "movement_success": False, "error": "X"},
                               request_json=LIFECYCLE_REQUEST, result_json=LIFECYCLE_RESULT)
    assert out["state"] == "INCOMPLETE"
    assert rpe.read_first_metre({"status": "SOMETHING"}, request_json=LIFECYCLE_REQUEST,
                                result_json=LIFECYCLE_RESULT)["state"] == "REJECTED"


# ---------------------------------------------------------------- .plan result reading

KEY = bytes(range(32))


def write_result(tmp_path, data, *, synthetic=False, status="completed", plan_sha=None, key=KEY, vehicle="rover1"):
    result = {"schema": "safeflight.sitl-result", "schema_version": 1, "run_id": "fixture-run-1",
              "group_id": "g", "synthetic": synthetic, "created_at": "2026-11-25T10:00:00Z", "producer": {},
              "vehicle": {"vehicle_id": vehicle, "autopilot": "ArduPilot", "vehicle": "ArduRover"},
              "mission": {"source_plan_name": "rover.plan",
                          "source_plan_sha256": plan_sha or hashlib.sha256(data).hexdigest(),
                          "executed_plan_sha256": hashlib.sha256(data).hexdigest(), "transformed": False,
                          "transformations": []},
              "environment": {"container_id": "fixture-container"},
              "execution": {"status": status, "started_at": "a", "finished_at": "b"},
              "verdict": {"result": "pass", "reasons": []},
              "criteria": [{"id": c, "result": "pass"} for c in rpe.MANDATORY_CRITERIA],
              "metrics": {}, "evidence": []}
    (tmp_path / "result.json").write_text(json.dumps(result))
    digest = hashlib.sha256((tmp_path / "result.json").read_bytes()).hexdigest()
    msg = f"{rs.RECEIPT_DOMAIN}\nfixture-run-1\n{digest}\n".encode()
    receipt = {"schema": "safeflight.sitl-receipt", "schema_version": 1, "algorithm": "HMAC-SHA256",
               "run_id": "fixture-run-1", "result_sha256": digest,
               "hmac_sha256": hmac.new(key, msg, hashlib.sha256).hexdigest()}
    (tmp_path / "result.receipt.json").write_text(json.dumps(receipt))
    return tmp_path / "result.json", tmp_path / "result.receipt.json"


def test_authenticated_plan_result_becomes_real_sitl_observation(tmp_path):
    data = plan_bytes([one_metre_north()])
    req = bound_request(data)
    out = rpe.read_plan_result(*write_result(tmp_path, data), key=KEY, req=req, task_id="T-rover")
    assert out["status"] == "ACCEPTED" and out["reasons"] == []
    obs = out["observation"]
    assert obs["data_kind"] == "REAL_SITL" and obs["execution_status"] == "COMPLETED" and obs["physical_effect"]


@pytest.mark.parametrize("change,reason", [({"synthetic": True}, "RESULT_SYNTHETIC"),
                                           ({"plan_sha": "0" * 64}, "RESULT_FOR_ANOTHER_PLAN"),
                                           ({"key": b"k" * 32}, "RECEIPT_HMAC_INVALID"),
                                           ({"vehicle": "rover2"}, "RESULT_FOR_ANOTHER_VEHICLE")])
def test_unbindable_plan_results_are_refused(tmp_path, change, reason):
    data = plan_bytes([one_metre_north()])
    out = rpe.read_plan_result(*write_result(tmp_path, data, **change), key=KEY, req=bound_request(data),
                               task_id="T-rover")
    assert out["status"] == "REJECTED" and reason in out["reasons"] and out["observation"] is None


def test_tampered_result_bytes_fail_receipt(tmp_path):
    data = plan_bytes([one_metre_north()])
    res, rec = write_result(tmp_path, data)
    res.write_text(res.read_text().replace('"completed"', '"failed"'))
    out = rpe.read_plan_result(res, rec, key=KEY, req=bound_request(data), task_id="T")
    assert "RECEIPT_FOR_OTHER_BYTES" in out["reasons"]


# ---------------------------------------------------------------- multiagent state

VEHICLE = {"vehicle_id": "rover1", "vehicle_class": "ArduRover", "task_id": "T-rover", "mandatory": True,
           "plan": {"path": "plans/rover.plan", "sha256": "x"}}


def test_first_metre_success_does_not_complete_the_plan_task():
    data = plan_bytes([one_metre_north()])
    admission = rc.check_request(request(data), data)
    fm = rpe.read_first_metre(first_metre_report(), request_json=LIFECYCLE_REQUEST, result_json=LIFECYCLE_RESULT)
    vr = rpe.vehicle_state(VEHICLE, validation="VALID", approval={"approval_id": "a"}, admission=admission,
                           safety=rpe.safety_check(request(data), data), first_metre=fm)
    assert vr["execution"]["state"] == "BLOCKED" and vr["execution"]["confirmed"] is False
    assert vr["controller_readiness"]["state"] == "MEASURED_SUCCESS"
    assert rs.global_status([vr], planning_status="PLANNED") == "EXECUTION_BLOCKED"


def test_authentic_plan_result_completes_the_task(tmp_path):
    data = plan_bytes([one_metre_north()])
    req = bound_request(data)
    obs = rpe.read_plan_result(*write_result(tmp_path, data), key=KEY, req=req, task_id="T-rover")["observation"]
    vr = rpe.vehicle_state(VEHICLE, validation="VALID", approval={"approval_id": "a"},
                           admission=rc.check_request(req, data), observation=obs)
    assert vr["execution"]["state"] == "COMPLETED" and vr["execution"]["data_kind"] == "REAL_SITL"
    assert rs.global_status([vr], planning_status="PLANNED") == "COMPLETED"


def _controller_contract(source: Path) -> dict:
    """LIMITS keywords and CONTRACT literal entries of the controller, read from its source (never imported)."""
    import ast
    found = {}
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name == "LIMITS" and isinstance(node.value, ast.Call):
                found.update({k.arg: ast.literal_eval(k.value) for k in node.value.keywords})
            elif name == "CONTRACT" and isinstance(node.value, ast.Dict):
                for key, value in zip(node.value.keys, node.value.values):
                    try:
                        found[ast.literal_eval(key)] = ast.literal_eval(value)
                    except ValueError:
                        pass  # 'limits': asdict(LIMITS) is covered by the LIMITS keywords
    return found


def test_pinned_envelope_matches_controller_contract():
    """The envelope the supervisor checks against must equal the limits the controller declares.

    Compares the contract values, not the file bytes (decision D7: source files are no longer pinned byte to byte).
    If this fails the controller changed its contract: re-read it, never auto-update the envelope."""
    contract = _controller_contract(ROOT / rpe.CONTROLLER_ENVELOPE["source"])
    for key in ("max_forward_mps", "distance_m", "longitudinal_tolerance_m", "lateral_abort_m",
                "absolute_abort_m", "stopped_linear_mps", "stopped_dwell_s"):
        assert contract[key] == rpe.CONTROLLER_ENVELOPE[key], key


# ---------------------------------------------------------------- combined motion START report (25/11)

def combined(**over):
    rep = first_metre_report()
    rep.update(status="SUCCESS", phase="CONTROL_RETURNED", guid_timeout_restored=True,
               socket_admission={"status": "SAME_PROCESS_XRCE_AND_FDM_CANDIDATE", "owner": {"pid": 81}})
    rep.update(over)
    return rep


def test_combined_report_success_needs_restoration_and_socket_admission():
    out = rpe.read_first_metre(combined(), request_json=LIFECYCLE_REQUEST, result_json=LIFECYCLE_RESULT)
    assert out["state"] == "MEASURED_SUCCESS" and out["socket_owner_pid"] == 81


@pytest.mark.parametrize("over,reason", [({"guid_timeout_restored": False}, "GUID_TIMEOUT_RESTORATION_NOT_PROVEN"),
                                         ({"socket_admission": {"status": "X"}}, "SOCKET_ADMISSION_NOT_PROVEN")])
def test_combined_report_without_guarantees_is_rejected(over, reason):
    out = rpe.read_first_metre(combined(**over), request_json=LIFECYCLE_REQUEST, result_json=LIFECYCLE_RESULT)
    assert out["state"] == "REJECTED" and reason in out["reasons"]


def test_not_started_combined_report_is_incomplete_not_failure():
    out = rpe.read_first_metre({"status": "NOT_STARTED_GUID_RESTORED", "phase": "GUID_TIMEOUT_HELD_AT_2",
                                "error": "socket provenance missing"},
                               request_json=LIFECYCLE_REQUEST, result_json=LIFECYCLE_RESULT)
    assert out["state"] == "INCOMPLETE" and out["reasons"][0].startswith("CONTROL_NOT_STARTED")


# ---------------------------------------------------------------- rover_readiness MCP tool (read-only)

def _session(tmp_path, monkeypatch, *, control=True, state="FINISHED", trial=None):
    from mission_control.adapters.hermes import mcp_server
    sid = "45127bdf-2e63-4a13-b2e4-b03ae2587e2a"
    root = tmp_path / "missions/generated/simulation_lifecycle" / sid
    root.mkdir(parents=True)
    scope = {**LIFECYCLE_REQUEST["scope"], "owner_id": sid}
    if control:
        scope["control_contract"] = {}
    identity = copy.deepcopy(LIFECYCLE_RESULT["identity"])
    (root / "operation.json").write_text(json.dumps({"state": state, "outcome": "CLOSED_INCOMPLETE",
                                                     "scope": scope, "identity": identity}))
    if trial is not None:
        (root / "trial-result.json").write_text(json.dumps(trial))
    monkeypatch.setenv("TFG_ROVER_CONTROLLER_ROOT", str(tmp_path))
    return mcp_server, sid


def test_rover_readiness_reads_a_closed_combined_session(tmp_path, monkeypatch):
    mcp, sid = _session(tmp_path, monkeypatch, trial=combined())
    out = mcp.rover_readiness(sid)
    assert out["state"] == "MEASURED_SUCCESS" and out["counts_as_plan_execution"] is False
    assert out["movement_authorized"] is False and out["socket_owner_pid"] == 81


@pytest.mark.parametrize("kw,state", [({"control": False}, "NOT_A_MOTION_SESSION"),
                                      ({"state": "UNCONFIRMED", "trial": {}}, "NOT_EXECUTED_OR_NOT_CLOSED"),
                                      ({}, "NOT_EXECUTED_OR_NOT_CLOSED")])
def test_rover_readiness_never_invents_a_result(tmp_path, monkeypatch, kw, state):
    mcp, sid = _session(tmp_path, monkeypatch, **kw)
    assert mcp.rover_readiness(sid)["state"] == state


def test_rover_readiness_rejects_non_uuid():
    from mission_control.adapters.hermes import mcp_server
    with pytest.raises(ValueError):
        mcp_server.rover_readiness("../../etc")


# ---------------------------------------------------------------- .plan route evidence (25/11)

FIXTURE = ROOT / "tests/fixtures/route_report_offline_model.json"


def _route_inputs(**report_over):
    fx = json.loads(FIXTURE.read_text())
    scope = {**LIFECYCLE_REQUEST["scope"], "control_contract": {}, "route_contract": fx["route_contract"]}
    report = copy.deepcopy(fx["report"]); report.update(report_over)
    return report, {"scope": scope}, fx["plan"].encode()


def test_route_report_counts_as_plan_execution_only_when_everything_holds():
    report, req, plan = _route_inputs()
    out = rpe.read_route_execution(report, request_json=req, result_json=LIFECYCLE_RESULT, plan_bytes=plan)
    assert out["state"] == "PLAN_MISSION_COMPLETED" and out["counts_as_plan_execution"] is True, out["reasons"]
    assert [l["reached"] for l in out["legs"]] == [True, True, True] and out["transformed"] is True
    assert {c["id"]: c["result"] for c in out["safeflight_criteria"]}["mission_readback_match"] == "not_applicable"


@pytest.mark.parametrize("over,reason", [({"guid_timeout_restored": False}, "guid_timeout_restored"),
                                         ({"finalization": {"status": "UNCONFIRMED"}}, "disarmed"),
                                         ({"socket_admission": {"status": "X"}}, "socket_admission")])
def test_route_report_failures_never_count(over, reason):
    report, req, plan = _route_inputs(**over)
    out = rpe.read_route_execution(report, request_json=req, result_json=LIFECYCLE_RESULT, plan_bytes=plan)
    assert out["state"] == "MEASURED_FAILURE" and not out["counts_as_plan_execution"]
    assert f"CHECK_FAILED: {reason}" in out["reasons"]


def test_route_report_with_a_missing_leg_is_not_a_completed_mission():
    report, req, plan = _route_inputs()
    report["legs"] = report["legs"][:2]
    out = rpe.read_route_execution(report, request_json=req, result_json=LIFECYCLE_RESULT, plan_bytes=plan)
    assert out["state"] == "MEASURED_FAILURE" and not out["legs"][2]["reached"]


def test_route_report_for_another_plan_is_rejected():
    report, req, plan = _route_inputs()
    out = rpe.read_route_execution(report, request_json=req, result_json=LIFECYCLE_RESULT, plan_bytes=plan + b" ")
    assert out["state"] == "REJECTED" and out["reasons"] == ["PLAN_BYTES_DIFFER"]


def test_one_metre_report_is_never_a_route():
    out = rpe.read_route_execution(first_metre_report(), request_json=LIFECYCLE_REQUEST, result_json=LIFECYCLE_RESULT)
    assert out["state"] == "REJECTED" and out["reasons"] == ["NOT_A_ROUTE_REPORT"]
