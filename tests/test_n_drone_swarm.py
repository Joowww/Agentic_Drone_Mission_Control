"""N drones: identity rule, binding, reading the request, scenario generator, planning, SafeFlight's six-drone limit."""
import json

import pytest

from mission_control.adapters.safeflight import mission as sf
from mission_control.domain.scenario import parse_intent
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
