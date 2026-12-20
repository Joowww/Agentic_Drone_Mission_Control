"""N drones: identity rule, binding, reading the request, scenario generator, planning, SafeFlight's six-drone limit."""
import json

import pytest

from mission_control.observation.safeflight import mission as sf
from mission_control.planning.scenario import parse_intent
from mission_control.domain.vehicle_binding import VehicleSelectionError, resolve_vehicle
from mission_control.execution import coordinator
from mission_control.execution.sitl_fleet import launch_lines, sitl_fleet
from mission_control.safety import swarm_plan_check as pc
from mission_control.scenarios import swarm

TEXT = ("Revisa la zona amb {n} drons i que el rover visiti els tres punts terrestres a 0,5 m/s com a màxim, "
        "amb trams de 6 m com a màxim, sense tornar a l'origen.")


def test_identity_rule_keeps_the_2_plus_1_baseline():
    assert sitl_fleet(["rover_01", "drone_02", "drone_01"]) == coordinator.BASELINE_FLEET
    assert coordinator.BASELINE_FLEET["rover_01"] == {"vehicle_class": "ArduRover", "sysid": 3, "instance": 2,
                                                      "namespace": "rover1", "endpoint": "tcp:5780"}


def test_identity_rule_for_n_drones_puts_drones_first():
    fleet = sitl_fleet([f"drone_{i:02d}" for i in range(1, 9)] + ["rover_01"])
    assert fleet["drone_08"] == {"vehicle_class": "ArduCopter", "sysid": 8, "instance": 7, "namespace": "drone8",
                                 "endpoint": "tcp:5830"}
    assert fleet["rover_01"]["sysid"] == 9 and fleet["rover_01"]["endpoint"] == "tcp:5840"
    assert len({b["endpoint"] for b in fleet.values()}) == 9


@pytest.mark.parametrize("ids", [["drone_1"], ["plane_01"], ["drone_01", "drone_01"]])
def test_identity_rule_refuses_unknown_or_repeated_ids(ids):
    with pytest.raises(ValueError):
        sitl_fleet(ids)


def test_binding_for_any_drone():
    assert resolve_vehicle("drone_06").as_dict() == {"vehicle_id": "drone_06", "simulated_vehicle": "v6"}
    with pytest.raises(VehicleSelectionError):
        resolve_vehicle("rover_01")
    with pytest.raises(VehicleSelectionError):      # the Gazebo world only has v1 and v2
        resolve_vehicle("drone_03", "v3")


@pytest.mark.parametrize("text,n", [("amb sis drons", 6), ("con ocho drones", 8), ("with twelve drones", 12),
                                    ("amb 9 drons", 9), ("con dos drones", 2)])
def test_reading_the_number_of_drones(text, n):
    assert parse_intent(f"Revisa la zona {text}.").drones_requested == n


def test_catalan_request_is_read_completely():
    got = parse_intent(TEXT.format(n="sis")).model_dump(exclude_defaults=True)
    assert got == {"drones_requested": 6, "aerial_scope": "PARCEL", "ground_point_count": 3, "return_to_start": False,
                   "ground_speed_mps": 0.5, "ground_leg_max_m": 6.0}


def test_generator_changes_with_the_seed(tmp_path):
    a = swarm.build(4, seed=1, out_dir=tmp_path)
    b = swarm.build(4, seed=2, out_dir=tmp_path)
    site_a, site_b = a["swarm_4d_s1.site.json"], b["swarm_4d_s2.site.json"]
    poi = lambda s: [(p["x_m"], p["y_m"]) for p in s["points"] if p["kind"] == "poi"]
    assert poi(site_a) != poi(site_b)
    assert swarm.build(4, seed=1, out_dir=tmp_path) == a
    takeoff = [p for p in site_a["points"] if p["kind"] == "planned_takeoff"]
    assert len(takeoff) == 4 and all(p["verification"] == "SYNTHETIC" for p in site_a["points"])
    fleet = a["swarm_4d_s1.fleet.json"]
    assert [v["vehicle_id"] for v in fleet["vehicles"]] == ["drone_01", "drone_02", "drone_03", "drone_04", "rover_01"]


def test_gazebo_layout_puts_the_pads_where_the_fleet_profile_spawns_the_drones(tmp_path):
    import re
    from mission_control.paths import PROJECT_ROOT
    launch = (PROJECT_ROOT / "gazebo/ros2_gazebo/sim/launch/tfg_demo_2drones.launch.py").read_text()
    spacing = float(re.search(r"^DRONE_SPACING_M = ([0-9.]+)", launch, re.M).group(1))
    x0 = float(re.search(r'x = f"\{(-?[0-9.]+) \+ DRONE_SPACING_M \* k', launch).group(1))
    rover_y = float(re.search(r'^ROVER_ROW_Y = "(-?[0-9.]+)"', launch, re.M).group(1))
    site = swarm.build(4, seed=2, out_dir=tmp_path, layout="gazebo")["swarm_4d_s2_gazebo.site.json"]
    pts = {p["point_id"]: (p["x_m"], p["y_m"]) for p in site["points"]}
    assert [pts[f"TAKEOFF_{k + 1}"] for k in range(4)] == [(x0 + spacing * k, 0.0) for k in range(4)]
    assert pts["ROVER_START"] == (0.0, rover_y)
    ground = [xy for pid, xy in pts.items() if pid.startswith("GP_")]
    assert len(ground) == 3 and all(y <= swarm.GAZEBO_ROVER_MAX_Y_M for _, y in ground)


def test_gazebo_layout_plans_start_at_the_spawn_and_the_rover_waits_for_the_drones(tmp_path):
    src = tmp_path / "scenario"
    assert swarm.main(["--drones", "4", "--seed", "2", "--layout", "gazebo", "--out", str(src)]) == 0
    from mission_control.interfaces.cli import supervisor
    out = tmp_path / "missions"
    assert supervisor.main(["plan", "--scenario", str(src / "swarm_4d_s2_gazebo.scenario.json"), "--out", str(out),
                            "--text", TEXT.format(n=4)]) == 0
    (mission,) = [p for p in out.iterdir() if p.name.startswith("SUP-")]
    manifest = json.loads((mission / "manifest.json").read_text())
    homes = [json.loads((mission / v["plan"]["path"]).read_text())["mission"]["plannedHomePosition"]
             for v in manifest["vehicles"]]
    lat0, lon0 = -35.3632621, 149.1652374          # runway.sdf spherical_coordinates
    east = [round((h[1] - lon0) * 111319.49 * 0.81495, 1) for h in homes[:4]]
    assert east == [-2.0, 2.0, 6.0, 10.0] and all(abs(h[0] - lat0) < 1e-6 for h in homes[:4])
    after = {d["after"] for d in manifest["dependencies"] if d["task_id"] == "GROUND_rover_01"}
    assert after == {f"AIR_drone_0{k}" for k in range(1, 5)}


def _plan(tmp_path, n, seed=3):
    src = tmp_path / "scenario"
    assert swarm.main(["--drones", str(n), "--seed", str(seed), "--out", str(src)]) == 0
    from mission_control.interfaces.cli import supervisor
    out = tmp_path / "missions"
    rc = supervisor.main(["plan", "--scenario", str(src / f"swarm_{n}d_s{seed}.scenario.json"), "--out", str(out),
                          "--text", TEXT.format(n=n)])
    assert rc == 0
    (mission,) = [p for p in out.iterdir() if p.name.startswith("SUP-")]
    return mission


@pytest.mark.parametrize("n", [6, 8])
def test_n_drones_are_planned_with_their_own_sitl_identities(tmp_path, n):
    mission = _plan(tmp_path, n)
    manifest = json.loads((mission / "manifest.json").read_text())
    ids = [v["vehicle_id"] for v in manifest["vehicles"]]
    assert ids == [f"drone_{i:02d}" for i in range(1, n + 1)] + ["rover_01"]
    lines = launch_lines(mission)
    assert len(lines) == n + 1 and lines[-1].startswith(f"{n} rover_01 ArduRover ")
    assert (mission / "plans" / f"drone_{n}.plan").is_file()


def test_safeflight_shows_six_drones_and_refuses_more(tmp_path):
    six = _plan(tmp_path / "a", 6)
    snapshot = sf.export(six)
    assert sum(v["vehicle_id"].startswith("drone_") for v in snapshot["vehicles"]) == 6
    eight = _plan(tmp_path / "b", 8)
    with pytest.raises(sf.ExportRefused, match="SAFEFLIGHT_DRONE_LIMIT"):
        sf.export(eight)
    plans = [pc.read_plan(p) for p in sorted((eight / "plans").glob("drone_*.plan"))]
    limit = next(c for c in pc.check_swarm(plans, pc.DEFAULTS) if "SafeFlight" in c["check"])
    assert limit["status"] == "FAIL"


def test_second_serial_port_keeps_the_identity_and_moves_the_port():
    first, second = sitl_fleet(["drone_01", "drone_02", "rover_01"]), sitl_fleet(["drone_01", "drone_02", "rover_01"], 1)
    assert [b["endpoint"] for b in second.values()] == ["tcp:5762", "tcp:5772", "tcp:5782"]
    assert all({k: v for k, v in second[vid].items() if k != "endpoint"} ==
               {k: v for k, v in first[vid].items() if k != "endpoint"} for vid in first)
    with pytest.raises(ValueError):
        sitl_fleet(["drone_01"], 5)
