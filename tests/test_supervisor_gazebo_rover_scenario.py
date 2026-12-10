"""Rover-only scenario of the Gazebo demo area: the supervisor plans inside the accredited controller envelope.

Offline and deterministic (no model call). Operator-stated ground limits only tighten the declared ones; a stated
value above them is a clarification. The executor-side conversion check runs only where gazebo/ros2_gazebo/rover_plan_route.py
exists (the controller branch), so this file also passes on the supervisor branch alone.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mission_control.execution import dispatch as pd
from mission_control.supervisor.graph import Supervisor

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "multiagent/fixtures/supervisor/gazebo_rover_demo.scenario.json"
TEXT = ("Planifica una misión terrestre con un rover. Visita tres puntos terrestres a 0,1 m/s como máximo, "
        "con tramos de 1 m como máximo, sin volver al origen.")


def _plan(tmp_path, text):
    return Supervisor(SCENARIO, out_root=tmp_path).plan(text)


def test_rover_only_plan_is_inside_the_envelope_and_validated(tmp_path):
    out = _plan(tmp_path, TEXT)
    assert out["status"] == "PLANNED", out["reasons"]
    mission = Path(out["mission_dir"])
    plan = json.loads((mission / "plans/rover.plan").read_bytes())
    items = plan["mission"]["items"]
    assert items[0]["command"] == 178 and items[0]["params"][1] == 0.1
    assert [i["command"] for i in items[1:]] == [16, 16, 16]          # three waypoints, no return, no RTL
    assert plan["mission"]["cruiseSpeed"] == 0.1
    rover = pd.dispatch_mission(mission)["vehicles"][0]
    assert rover["stages"]["VALIDATED"] == "VALIDATED" and rover["stages"]["LOADED_AUTO"] == "NOT_AVAILABLE"
    assert rover["execution"]["strategy"] == "ROVER_GUIDED_ROUTE"


def test_executor_accepts_the_plan_bytes_unchanged(tmp_path):
    route_mod = pytest.importorskip("ros2_gazebo.rover_plan_route")
    out = _plan(tmp_path, TEXT)
    data = (Path(out["mission_dir"]) / "plans/rover.plan").read_bytes()
    route = route_mod.plan_to_route(data, start_xy=(0.0, -3.0))
    assert route["executed_as"] == "SEQUENTIAL_GUIDED_GOALS_NOT_AUTO_MISSION" and route["transformed"] is True
    assert len(route["waypoints"]) == 3 and all(0.3 <= leg["length_m"] <= 1.0 for leg in route["legs"])
    declared = [(0.0, -2.2), (0.8, -2.2), (0.8, -1.4)]
    for wp, (x, y) in zip(route["waypoints"], declared):
        assert abs(wp["x_m"] - x) < 0.01 and abs(wp["y_m"] - y) < 0.01   # geo round trip of the declared points


def test_stated_speed_above_the_envelope_asks_for_clarification(tmp_path):
    out = _plan(tmp_path, "Usa solo el rover. Visita tres puntos terrestres a 1 m/s, sin volver al origen.")
    assert out["status"] == "NEEDS_CLARIFICATION"
    assert any("STATED_GROUND_LIMIT_ABOVE_DECLARED: speed" in r for r in out["reasons"])


def test_return_to_start_is_rejected_by_the_leg_limit_not_widened(tmp_path):
    out = _plan(tmp_path, "Usa solo el rover. Visita tres puntos terrestres y regresa al origen.")
    assert out["status"] == "INFEASIBLE"
    assert any("LEG_TOO_LONG" in r for r in out["reasons"])


def test_a_tighter_stated_limit_is_applied(tmp_path):
    out = _plan(tmp_path, "Usa solo el rover. Visita tres puntos terrestres con tramos de 0,5 m como máximo, sin volver.")
    assert out["status"] == "INFEASIBLE" and any("> 0.5 m" in r for r in out["reasons"])
    slow = _plan(tmp_path, "Usa solo el rover. Visita tres puntos terrestres a 0,05 m/s, sin volver al origen.")
    assert slow["status"] == "PLANNED"
    plan = json.loads((Path(slow["mission_dir"]) / "plans/rover.plan").read_bytes())
    assert plan["mission"]["items"][0]["params"][1] == 0.05
