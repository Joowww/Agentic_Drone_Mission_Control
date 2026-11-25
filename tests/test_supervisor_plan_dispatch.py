"""Offline tests of per-vehicle .plan dispatch. Real session-h01 plans are read, never modified."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from multiagent.supervisor import plan_dispatch as pd

H01 = Path("/home/joelm/tfg-supervisor-runs/out/SUP-20261124T215735Z-9c3e8ce770")
ROUTE = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control/evaluation/rover_plan_route_first_20261125/route-3wp.plan")
need_h01 = pytest.mark.skipif(not (H01 / "manifest.json").exists(), reason="session-h01 mission absent")


@need_h01
def test_session_h01_drones_validated_rover_rejected_intact_and_nothing_executed():
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (H01 / "plans").glob("*.plan")}
    out = pd.dispatch_mission(H01)
    by = {v["vehicle_id"]: v for v in out["vehicles"]}
    assert by["drone_01"]["vehicle_class"] == by["drone_02"]["vehicle_class"] == "ArduCopter"
    assert by["drone_01"]["stages"]["VALIDATED"] == by["drone_02"]["stages"]["VALIDATED"] == "VALIDATED"
    assert by["drone_01"]["execution"]["strategy"] == "COPTER_GUIDED_SEQUENCE_H2"
    rover = by["rover_01"]
    assert rover["vehicle_class"] == "ArduRover" and rover["stages"]["VALIDATED"] == "REJECTED"
    assert any("EXCEEDS" in r for r in rover["reasons"]) and any("LEG_LONGER" in r for r in rover["reasons"])
    assert out["global"] == "PARTIALLY_VALIDATED_NOT_EXECUTED" and out["dispatchable"] == ["drone_01", "drone_02"]
    for v in out["vehicles"]:
        assert v["stages"]["LOADED_AUTO"] == "NOT_AVAILABLE" and v["stages"]["EXECUTED"] == "NOT_EXECUTED"
        assert v["stages"]["CONFIRMED"] == "NOT_CONFIRMED"
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (H01 / "plans").glob("*.plan")} == before


@need_h01
def test_drone_waypoints_map_to_gazebo_frame():
    out = pd.dispatch_plan(H01 / "plans/drone_1.plan", vehicle_id="drone_01")
    first = out["validation"]["waypoints"][0]
    assert first["command"] == 22 and first["relative_alt_m"] == 5.0
    assert first["gazebo_xy"] == [round(v, 3) for v in pd.to_gazebo(-35.36339675, 149.16490654)]


@pytest.mark.skipif(not ROUTE.exists(), reason="synthetic route absent")
def test_synthetic_three_waypoint_rover_plan_is_dispatchable_as_guided_route():
    out = pd.dispatch_plan(ROUTE, vehicle_id="rover_01", rover_distance_m=3.0)
    assert out["stages"]["VALIDATED"] == "VALIDATED", out["reasons"]
    assert [w["gazebo_xy"] for w in out["validation"]["waypoints"]] == [[0.0, -2.0], [1.0, -2.0], [1.0, -1.0]]
    assert out["execution"]["strategy"] == "ROVER_GUIDED_ROUTE" and out["stages"]["EXECUTED"] == "NOT_EXECUTED"


def _copter(tmp_path, mutate=None):
    items = [{"command": 22, "frame": 3, "params": [0, 0, 0, None, -35.3634, 149.1649, 5.0]},
             {"command": 178, "frame": 2, "params": [1, 3.0, 0, 0, 0, 0, 0]},
             {"command": 16, "frame": 3, "params": [0, 0, 0, None, -35.3632, 149.1654, 5.0]},
             {"command": 21, "frame": 3, "params": [0, 0, 0, None, -35.3634, 149.1649, 0]}]
    doc = {"fileType": "Plan", "mission": {"firmwareType": 3, "vehicleType": 2, "cruiseSpeed": 5.0, "items": items}}
    if mutate:
        mutate(doc)
    p = tmp_path / "d.plan"; p.write_text(json.dumps(doc)); return p


@pytest.mark.parametrize("mutate,reason", [
    (lambda d: d["mission"]["items"][2]["params"].__setitem__(6, 500), "ALTITUDE_OUT_OF_RANGE"),
    (lambda d: d["mission"]["items"][1]["params"].__setitem__(1, 40), "SPEED_OUT_OF_RANGE"),
    (lambda d: d["mission"]["items"].pop(0), "FIRST_ITEM_MUST_BE_TAKEOFF"),
    (lambda d: d["mission"]["items"].insert(2, {"command": 31, "frame": 3, "params": [0] * 7}), "COMMAND_FRAME_UNSUPPORTED"),
    (lambda d: d["mission"]["items"][3]["params"].__setitem__(6, 3), "LAND_ALTITUDE_NOT_ZERO"),
])
def test_copter_plan_outside_executor_is_rejected(tmp_path, mutate, reason):
    out = pd.dispatch_plan(_copter(tmp_path, mutate), vehicle_id="drone_01")
    assert out["stages"]["VALIDATED"] == "REJECTED" and any(r.startswith(reason) for r in out["reasons"])


def test_valid_copter_plan_and_hash_mismatch(tmp_path):
    p = _copter(tmp_path)
    assert pd.dispatch_plan(p, vehicle_id="drone_01")["stages"]["VALIDATED"] == "VALIDATED"
    out = pd.dispatch_plan(p, vehicle_id="drone_01", expected_sha256="0" * 64)
    assert out["stages"]["IMPORTED"] == "FAILED" and out["reasons"] == ["PLAN_SHA256_DIFFERS_FROM_MANIFEST"]


def test_unknown_vehicle_class(tmp_path):
    p = _copter(tmp_path, lambda d: d["mission"].update(vehicleType=1))
    assert pd.dispatch_plan(p, vehicle_id="x")["reasons"] == ["UNKNOWN_VEHICLE_CLASS"]
