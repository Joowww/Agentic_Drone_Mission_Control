"""Optional camera-less Iris variant of tfg_demo_2drones.launch.py. Offline only.

The fixtures are byte copies of the files installed in the simulation container,
pinned by hash (the Iris model and iris/robot launch hashes are the reviewed
config hashes). Pure helpers are compiled from the launch source; ROS is absent.
"""
import ast
from dataclasses import fields
import hashlib
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from ros2_gazebo.simulation_profiles import ACTIVE_PROFILE, PROFILES, TWO_DRONES, UnknownSimulationProfile, get_profile

ROOT = Path(__file__).resolve().parents[1]
LAUNCH = ROOT / "gazebo/ros2_gazebo/sim/launch/tfg_demo_2drones.launch.py"
FIXTURES = ROOT / "tests/fixtures/iris_no_camera"
TREE = ast.parse(LAUNCH.read_text())

INSTALLED = "/root/ardu_ws/install/ardupilot_gazebo/share/ardupilot_gazebo"
GIMBAL_URI = f"file://{INSTALLED}/models/gimbal_small_3d"
VARIANT_URI = "file:///tmp/tfg_iris_no_camera_x/gimbal_small_3d"
PINNED = {
    # Reviewed config hashes of the container (present-resource scope).
    "iris_with_gimbal.model.sdf": "16ce12d9cd931efd55a1bda7553835b78b4618b649406be0d5659307a40fc7e5",
    "iris.launch.py.txt": "1e9a177b021d05fb76e988ccfcf678758b696bca0be9ea1790739546508615de",
    "robot.launch.py.txt": "7f7172b879db43ab72be70575d9469b1c5b29e5d905d1fb7846ba74c01d1d465",
    # Read from the container on 2026-11-11 (not part of the reviewed scope).
    "gimbal_small_3d.model.sdf": "00ab8902654da527017da22ad4dd7199b9a5ea8d681c80652bac0310e9c5cb94",
    "gimbal_small_3d.model.config": "2bd4eb64a7784dcd16373c01107d9b38d65624592dd41c9c7a3f0365c274e5b7",
}
HELPERS = {"select_iris_variant", "strip_camera_sensor", "no_camera_iris_sdf", "write_no_camera_gimbal"}
CONSTANTS = {"IRIS_VARIANT_ARGUMENT", "DEFAULT_IRIS_VARIANT", "IRIS_VARIANTS", "CAMERA_SENSOR",
             "CAMERA_MARKERS", "IRIS_FORWARDED_ARGUMENTS"}


def fixture(name):
    return (FIXTURES / name).read_text()


@pytest.fixture(scope="module")
def ns():
    namespace = {"re": re, "tempfile": tempfile, "Path": Path}
    keep = [n for n in TREE.body
            if isinstance(n, ast.FunctionDef) and n.name in HELPERS
            or isinstance(n, ast.Assign) and any(getattr(t, "id", None) in CONSTANTS for t in n.targets)]
    exec(compile(ast.Module(keep, []), str(LAUNCH), "exec"), namespace)
    assert HELPERS | CONSTANTS <= set(namespace)
    return namespace


def test_fixtures_are_the_installed_files():
    for name, digest in PINNED.items():
        assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == digest, name


def test_variant_selection_defaults_to_the_original_model(ns):
    select = ns["select_iris_variant"]
    assert select({}) == "iris_with_gimbal"
    assert select({"iris_variant": "iris_with_gimbal"}) == "iris_with_gimbal"
    assert select({"iris_variant": "iris_no_camera"}) == "iris_no_camera"
    for bad in ("", "no_camera", "IRIS_NO_CAMERA", "iris_lidar"):
        with pytest.raises(ValueError, match="Unknown iris_variant"):
            select({"iris_variant": bad})


def _xml(element):
    """Serialization without the trailing whitespace that follows the element."""
    tail, element.tail = element.tail, None
    try:
        return ET.tostring(element)
    finally:
        element.tail = tail


def _names(root, tag):
    return sorted(e.get("name") for e in root.iter(tag))


def test_strip_removes_only_the_camera_sensor_and_its_plugins(ns):
    original = fixture("gimbal_small_3d.model.sdf")
    stripped = ns["strip_camera_sensor"](original)
    before, after = ET.fromstring(original), ET.fromstring(stripped)
    assert [s.get("type") for s in before.iter("sensor")] == ["camera"]
    assert list(after.iter("sensor")) == []
    assert not any(m in stripped for m in ('type="camera"', "GstCameraPlugin", "CameraZoomPlugin", "5600"))
    # Links, joints, inertia, visuals and collisions (the dynamics) are unchanged.
    for tag in ("link", "joint", "visual", "collision"):
        assert _names(after, tag) == _names(before, tag), tag
    for tag in ("inertial", "axis", "limit", "dynamics"):
        assert [_xml(e) for e in after.iter(tag)] == [_xml(e) for e in before.iter(tag)], tag
    assert _names(after, "link") == ["gimbal_link", "pitch_link", "roll_link", "yaw_link"]
    assert _names(after, "joint") == ["pitch_joint", "roll_joint", "yaw_joint"]
    for link in ("gimbal_link", "yaw_link", "roll_link", "pitch_link"):
        b = next(l for l in before.iter("link") if l.get("name") == link)
        a = next(l for l in after.iter("link") if l.get("name") == link)
        for child in (c for c in b if c.tag != "sensor"):
            assert any(_xml(child) == _xml(x) for x in a), (link, child.tag)
    # The text outside the removed block is byte-identical.
    kept = original.splitlines()
    start = next(i for i, l in enumerate(kept) if 'type="camera"' in l)
    end = next(i for i, l in enumerate(kept) if i > start and "</sensor>" in l)
    assert stripped.splitlines() == kept[:start] + kept[end + 1:]


def test_strip_refuses_an_unexpected_sensor_count(ns):
    original = fixture("gimbal_small_3d.model.sdf")
    strip = ns["strip_camera_sensor"]
    no_camera = strip(original)
    with pytest.raises(ValueError, match="found 0"):
        strip(no_camera)
    block = re.search(r'\n[ \t]*<sensor name="camera".*?</sensor>', original, re.S).group(0)
    with pytest.raises(ValueError, match="found 2"):
        strip(original.replace(block, block + block))


def test_iris_variant_changes_only_the_gimbal_include_and_iris_launch_edits(ns):
    original = fixture("iris_with_gimbal.model.sdf")
    variant = ns["no_camera_iris_sdf"](original, GIMBAL_URI, VARIANT_URI, "drone2", "127.0.0.1")
    reference = original.replace("<name>iris</name>", "<name>drone2</name>")
    assert variant == reference.replace(f"<uri>{GIMBAL_URI}</uri>", f"<uri>{VARIANT_URI}</uri>")
    before, after = ET.fromstring(original), ET.fromstring(variant)
    assert [i.findtext("uri") for i in after.iter("include")] == [
        f"file://{INSTALLED}/models/iris_with_standoffs", VARIANT_URI]
    # ArduPilot plugin (lock-step, FDM port, motor and gimbal channels) is unchanged.
    plugin = lambda root: next(p for p in root.iter("plugin") if p.get("name") == "ArduPilotPlugin")
    assert _xml(plugin(after)) == _xml(plugin(before))
    ap = plugin(after)
    assert ap.findtext("lock_step") == "1" and ap.findtext("fdm_port_in") == "9002"
    assert sorted(int(c.get("channel")) for c in ap.iter("control")) == [0, 1, 2, 3, 8, 9, 10]
    assert [p.get("filename") for p in after.iter("plugin")] == [p.get("filename") for p in before.iter("plugin")]
    assert _names(after, "joint") == _names(before, "joint") == ["gimbal_joint"]


def test_iris_variant_refuses_a_different_gimbal_include(ns):
    original = fixture("iris_with_gimbal.model.sdf")
    with pytest.raises(ValueError, match="exactly one gimbal include"):
        ns["no_camera_iris_sdf"](original, "file:///elsewhere/gimbal_small_3d", VARIANT_URI, "drone1", "127.0.0.1")


def test_iris_launch_applies_the_same_two_substitutions():
    source = fixture("iris.launch.py.txt")
    calls = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)
             and getattr(n.func, "attr", None) == "replace" and getattr(n.func.value, "id", None) == "robot_desc"]
    literals = [ast.literal_eval(c.args[0]) for c in calls]
    assert literals == ["<name>iris</name>", "<fdm_addr>127.0.0.1</fdm_addr>"]
    assert '"iris_with_gimbal", "model.sdf"' in source


def _include_arguments(source, target):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "IncludeLaunchDescription" \
                and target in ast.unparse(node.args[0]):
            mapping = next(k.value.func.value for k in node.keywords if k.arg == "launch_arguments")
            return {ast.literal_eval(k) for k in mapping.keys}
    raise AssertionError(target)


def _declared(source):
    return {ast.literal_eval(n.args[0]) for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "DeclareLaunchArgument"}


def test_forwarded_arguments_match_iris_launch_and_robot_launch(ns):
    iris, robot = fixture("iris.launch.py.txt"), fixture("robot.launch.py.txt")
    forwarded = set(ns["IRIS_FORWARDED_ARGUMENTS"])
    assert len(forwarded) == len(ns["IRIS_FORWARDED_ARGUMENTS"])
    assert _include_arguments(iris, "robot.launch.py") == forwarded | {"sdf_file", "bridge_config_file", "command"}
    assert forwarded <= _declared(iris)  # defaults come from iris.launch.py itself
    assert forwarded | {"sdf_file", "bridge_config_file", "command"} <= _declared(robot)


def test_write_no_camera_gimbal_reads_but_never_touches_the_installed_model(ns, tmp_path, monkeypatch):
    package = tmp_path / "share" / "ardupilot_gazebo"
    model = package / "models" / "gimbal_small_3d"
    model.mkdir(parents=True)
    (model / "model.sdf").write_text(fixture("gimbal_small_3d.model.sdf"))
    (model / "model.config").write_text(fixture("gimbal_small_3d.model.config"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    before = {p.name: p.read_bytes() for p in model.iterdir()}
    source_uri, variant_uri = ns["write_no_camera_gimbal"](str(package))
    assert {p.name: p.read_bytes() for p in model.iterdir()} == before
    assert source_uri == f"file://{model}"
    target = Path(variant_uri.removeprefix("file://"))
    assert target.name == "gimbal_small_3d" and target.parent.parent == tmp_path / "tmp"
    assert (target / "model.config").read_text() == fixture("gimbal_small_3d.model.config")
    assert (target / "model.sdf").read_text() == ns["strip_camera_sensor"](fixture("gimbal_small_3d.model.sdf"))


def _launch_function():
    return next(n for n in ast.walk(TREE) if isinstance(n, ast.FunctionDef) and n.name == "generate_launch_actions")


def test_default_path_still_includes_iris_launch_with_the_same_arguments():
    body = ast.unparse(_launch_function())
    assert "IncludeLaunchDescription(drone_lds, launch_arguments=drone_launch_arguments.items())" in body
    assert "if gimbal is None:" in body
    assert "gimbal = write_no_camera_gimbal(pkg_ardupilot_gazebo)" in body
    assert "if variant == 'iris_no_camera':" in body
    # Identity of the two drones: names, instance/sysid formula, one DDS agent.
    robots = next(n for n in ast.walk(TREE) if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "robots")
    names = [ast.literal_eval(d.values[0]) for d in robots.value.elts]
    assert names == ["drone1", "drone2"]
    assert "sysid = i + 1" in body and "instance = i" in body
    assert "if instance > 0:" in body and "'use_dds_agent': 'False'" in body


def test_variant_argument_is_declared_with_the_original_default():
    declare = next(n for n in ast.walk(_launch_function()) if isinstance(n, ast.Call)
                   and getattr(n.func, "id", None) == "DeclareLaunchArgument"
                   and ast.unparse(n.args[0]) == "IRIS_VARIANT_ARGUMENT")
    keywords = {k.arg: ast.unparse(k.value) for k in declare.keywords}
    assert keywords["default_value"] == "DEFAULT_IRIS_VARIANT"
    assert keywords["choices"] == "list(IRIS_VARIANTS)"


def test_existing_profiles_keep_launching_the_original_model():
    for profile in PROFILES.values():
        if profile.name not in {"two_drones_no_camera", "two_drones_nocam_lean_bridge", "one_drone_no_camera"}:
            assert not any(a.startswith("iris_variant:=") for a in profile.fixed_launch_arguments), profile.name
    assert TWO_DRONES.fixed_launch_arguments == ("rviz:=false",)
    assert ACTIVE_PROFILE is TWO_DRONES and get_profile() is TWO_DRONES


def test_camera_less_profile_differs_from_two_drones_only_in_the_variant(ns):
    profile = get_profile("two_drones_no_camera")
    assert profile.fixed_launch_arguments == (*TWO_DRONES.fixed_launch_arguments, "iris_variant:=iris_no_camera")
    value = profile.fixed_launch_arguments[-1].split(":=", 1)[1]
    assert value in ns["IRIS_VARIANTS"] and value != ns["DEFAULT_IRIS_VARIANT"]
    same = {f.name for f in fields(profile)} - {"name", "fixed_launch_arguments", "unverified_offline"}
    for field in same:  # launch, world, vehicles (ids, v1/v2, namespaces), ports, process counts
        assert getattr(profile, field) == getattr(TWO_DRONES, field), field
    assert profile.unverified_offline[:-1] == TWO_DRONES.unverified_offline
    assert profile.bindings == (("drone_01", "v1"), ("drone_02", "v2"))
    assert profile.status_topics == ("/ap/v1/status", "/ap/v2/status")
    assert profile.sitl_ports_awaited_before_start == (5760, 5770)


@pytest.mark.parametrize("name", ["two_drones_nocamera", "TWO_DRONES_NO_CAMERA", "two_drones_no_camera ",
                                  "two_drones iris_variant:=iris_no_camera", "iris_no_camera", None])
def test_unknown_camera_less_profile_names_are_rejected(name):
    with pytest.raises(UnknownSimulationProfile):
        get_profile(name)


def test_profile_cli_emits_the_same_fields_except_nothing_else(tmp_path):
    for field in ("launch-package", "launch-file", "ports-json", "status-topics", "prearm-services",
                  "process-check", "world"):
        out = {name: subprocess.run([sys.executable, "-m", "ros2_gazebo.simulation_profiles", "--profile", name, field],
                                    cwd=ROOT, capture_output=True, text=True, check=True).stdout
               for name in ("two_drones", "two_drones_no_camera")}
        assert out["two_drones"] == out["two_drones_no_camera"], field
