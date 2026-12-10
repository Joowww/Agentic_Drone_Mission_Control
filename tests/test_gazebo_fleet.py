"""N drones and M rovers in Gazebo: launch fleet order and fleet_<N>d_<M>r profiles. Offline only."""
import ast
from enum import Enum
from pathlib import Path

import pytest

from mission_control.execution.sitl_fleet import sitl_fleet
from ros2_gazebo.simulation_profiles import (MAX_FLEET, TWO_DRONES, TWO_DRONES_NO_CAMERA,
                                             UnknownSimulationProfile, get_profile)

ROOT = Path(__file__).resolve().parents[1]
LAUNCH = ROOT / "gazebo/ros2_gazebo/sim/launch/tfg_demo_2drones.launch.py"
NAMES = {"select_drone_count", "select_rover_count", "fleet", "dds_udp_port", "require_matching_dds_port"}
CONSTANTS = {"MAX_FLEET", "DRONE_COUNT_ARGUMENT", "DEFAULT_DRONE_COUNT", "DRONE_COUNTS", "ROVER_COUNT_ARGUMENT",
             "DEFAULT_ROVER_COUNT", "ROVER_COUNTS", "DRONE_SPACING_M", "ROVER_ROW_Y", "DDS_AGENT_PORT"}


@pytest.fixture(scope="module")
def ns():
    tree = ast.parse(LAUNCH.read_text())
    keep = [n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name in NAMES
            or isinstance(n, ast.ClassDef) and n.name == "Vehicle"
            or isinstance(n, ast.Assign) and any(getattr(t, "id", None) in CONSTANTS for t in n.targets)]
    namespace = {"Enum": Enum}
    exec(compile(ast.Module(keep, []), str(LAUNCH), "exec"), namespace)
    return namespace


def test_default_fleet_keeps_the_original_two_drones(ns):
    robots = ns["fleet"](2, 0)
    assert [(r["name"], r["instance"], r["sysid"], r["position"][:2]) for r in robots] == [
        ("drone1", 0, 1, ["-2.0", "0.0"]), ("drone2", 1, 2, ["2.0", "0.0"])]


def test_rovers_follow_the_drones_and_rover1_keeps_its_spawn(ns):
    robots = ns["fleet"](3, 2)
    assert [(r["name"], r["model"].name, r["instance"], r["sysid"]) for r in robots] == [
        ("drone1", "IRIS", 0, 1), ("drone2", "IRIS", 1, 2), ("drone3", "IRIS", 2, 3),
        ("rover1", "WILD_THUMPER", 3, 4), ("rover2", "WILD_THUMPER", 4, 5)]
    assert robots[3]["position"][:2] == ["0.0", "-3.0"]
    assert len({tuple(r["position"][:2]) for r in robots}) == len(robots)


def test_rover_count_limits(ns):
    select = ns["select_rover_count"]
    assert select({}, 2) == 0 and select({"rover_count": "2"}, 4) == 2
    for bad, drones in (("64", 1), ("62", 2), ("-1", 1), ("01", 1), ("", 1)):
        with pytest.raises(ValueError, match="rover_count"):
            select({"rover_count": bad}, drones)


def test_rover_dds_port_must_match_the_single_agent(ns):
    ns["require_matching_dds_port"](["DDS_UDP_PORT 2019\n", "FOO 1\n"])
    with pytest.raises(RuntimeError, match="Rover DDS mismatch"):
        ns["require_matching_dds_port"](["DDS_UDP_PORT 2029\n"])


@pytest.mark.parametrize("drones,rovers", [(1, 0), (2, 1), (4, 2), (6, 3), (40, 23)])
def test_fleet_profile_matches_the_native_sitl_identity(drones, rovers):
    profile = get_profile(f"fleet_{drones}d_{rovers}r")
    native = sitl_fleet([v.vehicle_id for v in profile.vehicles])
    for index, vehicle in enumerate(profile.vehicles):
        row = native[vehicle.vehicle_id]
        assert row["instance"] == index and vehicle.interface == f"v{row['sysid']}"
        assert vehicle.robot_name == row["namespace"]
        assert row["endpoint"] == f"tcp:{profile.sitl_ports_awaited_before_start[index]}"
        assert vehicle.sitl_executable == ("arducopter" if row["vehicle_class"] == "ArduCopter" else "ardurover")
    assert profile.fixed_launch_arguments == (*TWO_DRONES_NO_CAMERA.fixed_launch_arguments,
                                              f"drone_count:={drones}", f"rover_count:={rovers}")
    assert "iris_variant:=iris_no_camera" in profile.fixed_launch_arguments
    assert profile.launch_file == TWO_DRONES.launch_file and profile.world == "runway"
    counts = dict(profile.expected_process_counts)
    assert counts["arducopter"] == drones and counts.get("ardurover", 0) == rovers


@pytest.mark.parametrize("name", ["fleet_0d_1r", "fleet_1d_63r", "fleet_64d_0r", "fleet_01d_0r",
                                  "fleet_2d", "fleet_2d_1r ", "fleet_-1d_0r"])
def test_invalid_fleet_names_are_refused(name):
    with pytest.raises(UnknownSimulationProfile):
        get_profile(name)
    assert MAX_FLEET == 63


def test_named_profiles_are_unchanged():
    assert get_profile("two_drones_no_camera").fixed_launch_arguments == ("rviz:=false", "iris_variant:=iris_no_camera")
    assert get_profile("two_drones").vehicles == TWO_DRONES.vehicles
