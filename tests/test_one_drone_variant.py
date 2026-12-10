"""Optional single-drone run of tfg_demo_2drones.launch.py (drone_count). Offline only."""
import ast
from dataclasses import fields
from pathlib import Path
import subprocess
import sys

import pytest

from ros2_gazebo.simulation_profiles import PROFILES, TWO_DRONES, TWO_DRONES_NO_CAMERA, get_profile

ROOT = Path(__file__).resolve().parents[1]
LAUNCH = ROOT / "gazebo/ros2_gazebo/sim/launch/tfg_demo_2drones.launch.py"


@pytest.fixture(scope="module")
def ns():
    tree = ast.parse(LAUNCH.read_text())
    keep = [n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "select_drone_count"
            or isinstance(n, ast.Assign) and any(getattr(t, "id", None) in {
                "DRONE_COUNT_ARGUMENT", "DEFAULT_DRONE_COUNT", "DRONE_COUNTS", "MAX_FLEET"} for t in n.targets)]
    namespace = {}
    exec(compile(ast.Module(keep, []), str(LAUNCH), "exec"), namespace)
    return namespace


def test_drone_count_defaults_to_both_drones(ns):
    select = ns["select_drone_count"]
    assert select({}) == 2 and select({"drone_count": "2"}) == 2 and select({"drone_count": "1"}) == 1
    assert select({"drone_count": "3"}) == 3 and select({"drone_count": "63"}) == 63
    for bad in ("", "0", "64", "one", "01", " 1"):
        with pytest.raises(ValueError, match="Unknown drone_count"):
            select({"drone_count": bad})


def test_robot_identity_comes_from_the_fleet_order():
    body = ast.unparse(next(n for n in ast.walk(ast.parse(LAUNCH.read_text()))
                            if isinstance(n, ast.FunctionDef) and n.name == "generate_launch_actions"))
    assert "for robot in fleet(drone_count, rover_count):" in body
    assert "instance = robot['instance']" in body and "if instance > 0:" in body


def test_one_drone_profile_is_two_drones_no_camera_with_drone1_only():
    one = get_profile("one_drone_no_camera")
    assert one.fixed_launch_arguments == (*TWO_DRONES_NO_CAMERA.fixed_launch_arguments, "drone_count:=1")
    assert one.fixed_launch_arguments == ("rviz:=false", "iris_variant:=iris_no_camera", "drone_count:=1")
    assert one.vehicles == (TWO_DRONES.vehicles[0],)
    assert one.bindings == (("drone_01", "v1"),)
    assert one.vehicles[0].robot_name == "drone1" and one.vehicles[0].sitl_executable == "arducopter"
    assert one.status_topics == ("/ap/v1/status",) and one.prearm_services == ("/ap/v1/prearm_check",)
    assert one.sitl_ports_awaited_before_start == (5760,)
    assert one.expected_process_counts == (("arducopter", 1),)
    same = {f.name for f in fields(one)} - {"name", "fixed_launch_arguments", "vehicles",
                                            "sitl_ports_awaited_before_start", "expected_process_counts",
                                            "unverified_offline"}
    for field in same:  # launch package/file and world
        assert getattr(one, field) == getattr(TWO_DRONES_NO_CAMERA, field), field
    assert one.unverified_offline[:-1] == TWO_DRONES_NO_CAMERA.unverified_offline


def test_no_other_profile_changes_the_drone_count():
    for profile in PROFILES.values():
        uses = [a for a in profile.fixed_launch_arguments if a.startswith("drone_count:=")]
        assert uses == (["drone_count:=1"] if profile.name == "one_drone_no_camera" else []), profile.name


def test_one_drone_profile_cli_fields():
    def field(name):
        return subprocess.run([sys.executable, "-m", "ros2_gazebo.simulation_profiles", "--profile",
                               "one_drone_no_camera", name], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout
    assert field("launch-file") == "tfg_demo_2drones.launch.py\n"
    assert field("ports-json") == "[5760]\n"
    assert field("status-topics") == "/ap/v1/status\n"
    assert field("prearm-services") == "/ap/v1/prearm_check\n"
    assert field("process-check") == "arducopter 1\n"
    assert field("world") == "runway\n"
