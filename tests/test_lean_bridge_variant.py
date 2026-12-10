"""Optional reduced ROS-Gazebo bridge of tfg_demo_2drones.launch.py. Offline only.

The fixture is a byte copy of the iris_bridge.yaml installed in the simulation
container (pinned by hash). Pure helpers are compiled from the launch source.
"""
import ast
from dataclasses import fields
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest
import yaml

from ros2_gazebo.simulation_profiles import PROFILES, TWO_DRONES, get_profile

ROOT = Path(__file__).resolve().parents[1]
LAUNCH = ROOT / "gazebo/ros2_gazebo/sim/launch/tfg_demo_2drones.launch.py"
FIXTURES = ROOT / "tests/fixtures/iris_no_camera"
BRIDGE = FIXTURES / "iris_bridge.yaml"
BRIDGE_SHA256 = "8308bbc3c4e1b7f0ee5718f5fe873076077ef5a555e5b32e5bfdd70ec6ea4066"
DROPPED = {"joint_states", "imu", "camera/image", "camera/camera_info", "gpsfix"}
KEPT = ["clock", "odometry", "gz/tf", "gz/tf_static", "air_pressure", "magnetometer", "navsat", "battery"]
HELPERS = {"select_bridge_variant", "reduce_bridge_entries", "bridge_yaml", "write_reduced_bridge"}
CONSTANTS = {"BRIDGE_VARIANT_ARGUMENT", "DEFAULT_BRIDGE_VARIANT", "BRIDGE_VARIANTS", "REDUCED_BRIDGE_DROPS",
             "REDUCED_BRIDGE_KEEPS", "BRIDGE_ENTRY_KEYS"}


@pytest.fixture(scope="module")
def ns():
    tree = ast.parse(LAUNCH.read_text())
    keep = [n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name in HELPERS
            or isinstance(n, ast.Assign) and any(getattr(t, "id", None) in CONSTANTS for t in n.targets)]
    namespace = {"json": json, "Path": Path, "tempfile": tempfile}
    exec(compile(ast.Module(keep, []), str(LAUNCH), "exec"), namespace)
    assert HELPERS | CONSTANTS <= set(namespace)
    return namespace


def entries():
    return yaml.safe_load(BRIDGE.read_text())


def test_fixture_is_the_installed_bridge_configuration():
    assert hashlib.sha256(BRIDGE.read_bytes()).hexdigest() == BRIDGE_SHA256
    assert [e["ros_topic_name"] for e in entries()] == [
        "clock", "joint_states", "odometry", "gz/tf", "gz/tf_static", "camera/image", "camera/camera_info",
        "air_pressure", "imu", "magnetometer", "navsat", "gpsfix", "battery"]


def test_reduction_drops_exactly_the_authorized_entries_and_keeps_the_rest_verbatim(ns):
    original = entries()
    kept = ns["reduce_bridge_entries"](original)
    assert set(ns["REDUCED_BRIDGE_DROPS"]) == DROPPED
    assert [e["ros_topic_name"] for e in kept] == KEPT
    assert kept == [e for e in original if e["ros_topic_name"] not in DROPPED]
    by_name = {e["ros_topic_name"]: e for e in kept}
    assert by_name["clock"]["gz_topic_name"] == "/clock"
    assert by_name["odometry"]["gz_topic_name"] == "/model/{{ robot_name }}/odometry"
    assert by_name["navsat"]["gz_topic_name"].endswith("/sensor/navsat_sensor/navsat")
    assert all(e["direction"] == "GZ_TO_ROS" for e in kept)
    assert original == entries()  # input not mutated


def test_generated_yaml_round_trips_and_keeps_templates_on_one_line(ns):
    kept = ns["reduce_bridge_entries"](entries())
    text = ns["bridge_yaml"](kept)
    assert yaml.safe_load(text) == kept
    template_lines = [line for line in text.splitlines() if "{{" in line]
    assert template_lines and all("{{ robot_name }}" in l or "{{ world_name }}" in l for l in template_lines)
    # robot.launch.py replaces the templates as plain text; the result must still parse.
    rendered = text.replace("{{ world_name }}", "runway").replace("{{ robot_name }}", "drone2")
    topics = {e["ros_topic_name"]: e["gz_topic_name"] for e in yaml.safe_load(rendered)}
    assert topics["odometry"] == "/model/drone2/odometry" and "{{" not in rendered
    assert topics["navsat"] == "/world/runway/model/drone2/link/base_link/sensor/navsat_sensor/navsat"


@pytest.mark.parametrize("mutation", ["missing_drop", "missing_keep", "extra", "duplicate", "key", "direction",
                                      "type", "not_list"])
def test_unexpected_bridge_structure_fails_explicitly(ns, mutation):
    data = entries()
    if mutation == "missing_drop":
        data = [e for e in data if e["ros_topic_name"] != "imu"]
    elif mutation == "missing_keep":
        data = [e for e in data if e["ros_topic_name"] != "clock"]
    elif mutation == "extra":
        data.append({**data[0], "ros_topic_name": "air_speed"})
    elif mutation == "duplicate":
        data.append(dict(data[0]))
    elif mutation == "key":
        data[0]["lazy"] = True
    elif mutation == "direction":
        data[0]["direction"] = "ROS_TO_GZ"
    elif mutation == "type":
        data[0]["gz_topic_name"] = 5
    else:
        data = {"clock": data[0]}
    with pytest.raises(ValueError):
        ns["reduce_bridge_entries"](data)


def test_bridge_variant_selection(ns):
    select = ns["select_bridge_variant"]
    assert select({}, "iris_with_gimbal") == "full"
    assert select({}, "iris_no_camera") == "full"
    assert select({"bridge_variant": "full"}, "iris_with_gimbal") == "full"
    assert select({"bridge_variant": "reduced"}, "iris_no_camera") == "reduced"
    with pytest.raises(ValueError, match="requires iris_variant:=iris_no_camera"):
        select({"bridge_variant": "reduced"}, "iris_with_gimbal")
    for bad in ("", "lean", "REDUCED", "minimal"):
        with pytest.raises(ValueError, match="Unknown bridge_variant"):
            select({"bridge_variant": bad}, "iris_no_camera")


def test_write_reduced_bridge_reads_but_never_touches_the_installed_file(ns, tmp_path, monkeypatch):
    package = tmp_path / "ardupilot_gz_bringup"
    (package / "config").mkdir(parents=True)
    installed = package / "config" / "iris_bridge.yaml"
    installed.write_bytes(BRIDGE.read_bytes())
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    out = Path(ns["write_reduced_bridge"](str(package)))
    assert hashlib.sha256(installed.read_bytes()).hexdigest() == BRIDGE_SHA256
    assert out.parent == tmp_path and out.name.startswith("tfg_bridge_reduced_")
    assert [e["ros_topic_name"] for e in yaml.safe_load(out.read_text())] == KEPT


def test_imu_stays_available_to_ardupilot_inside_gazebo():
    """Only the ROS copy of the IMU is dropped; ArduPilotPlugin subscribes in Gazebo."""
    iris = (FIXTURES / "iris_with_gimbal.model.sdf").read_text()
    assert "<imuName>imu_link::imu_sensor</imuName>" in iris
    assert "imu_sensor" not in (LAUNCH.read_text().split("REDUCED_BRIDGE_DROPS")[1].split("\n")[0])


def test_lean_profile_differs_from_no_camera_only_in_the_bridge():
    lean, nocam = get_profile("two_drones_nocam_lean_bridge"), get_profile("two_drones_no_camera")
    assert nocam.fixed_launch_arguments == ("rviz:=false", "iris_variant:=iris_no_camera")
    assert lean.fixed_launch_arguments == (*nocam.fixed_launch_arguments, "bridge_variant:=reduced")
    for field in {f.name for f in fields(lean)} - {"name", "fixed_launch_arguments", "unverified_offline"}:
        assert getattr(lean, field) == getattr(nocam, field) == getattr(TWO_DRONES, field), field
    assert lean.unverified_offline[:-1] == nocam.unverified_offline
    assert lean.bindings == (("drone_01", "v1"), ("drone_02", "v2"))
    assert lean.sitl_ports_awaited_before_start == (5760, 5770)
    assert TWO_DRONES.fixed_launch_arguments == ("rviz:=false",)


def test_no_other_profile_selects_a_bridge_variant():
    for profile in PROFILES.values():
        uses = [a for a in profile.fixed_launch_arguments if a.startswith("bridge_variant:=")]
        assert uses == (["bridge_variant:=reduced"] if profile.name == "two_drones_nocam_lean_bridge" else [])
    for name in ("two_drones_rover", "rover_only"):
        assert get_profile(name).launch_file != LAUNCH.name


def test_lean_profile_cli_fields_match_two_drones():
    for field in ("launch-package", "launch-file", "ports-json", "status-topics", "prearm-services",
                  "process-check", "world"):
        out = {name: subprocess.run([sys.executable, "-m", "ros2_gazebo.simulation_profiles", "--profile", name, field],
                                    cwd=ROOT, capture_output=True, text=True, check=True).stdout
               for name in ("two_drones", "two_drones_nocam_lean_bridge")}
        assert out["two_drones"] == out["two_drones_nocam_lean_bridge"], field
