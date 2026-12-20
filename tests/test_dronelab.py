"""DroneLab tooling: site from corner readings, plans derived from the site, Joel's confirmation, rehome (offline)."""
import json
import math

import pytest

from mission_control.domain.site import Site
from mission_control.safety import site_validation as sv
from mission_control.safety import swarm_plan_check as spc
from mission_control.scenarios import dronelab as dl

A = (41.0, 2.0, 20.0)   # test coordinates, not the real DroneLab


def offset(origin, bearing_deg, dist):
    b = math.radians(bearing_deg)
    return (origin[0] + dist * math.cos(b) / dl.M_PER_DEG,
            origin[1] + dist * math.sin(b) / (dl.M_PER_DEG * math.cos(math.radians(origin[0]))), 20.0)


def rectangle(bearing, length, width, origin=A):
    """Corners A, B, C, D of a test cage: A->B along the long side, the cage on the right."""
    b = offset(origin, bearing, length)
    c = offset(b, bearing + 90, width)
    d = offset(origin, bearing + 90, width)
    return [origin, b, c, d]


def plans_for(tmp_path, site):
    paths = []
    for d in dl.DRONES:
        p = tmp_path / f"{d}.plan"
        p.write_text(json.dumps(dl.build_plan(site, d)))
        paths.append(p)
    return paths


@pytest.mark.parametrize("bearing", [0.0, 30.0, 135.0, 290.0])
@pytest.mark.parametrize("size", [(72.0, 33.0), (80.0, 40.0)])   # both published sizes; neither is assumed
def test_four_corners_give_a_site_whose_plans_pass_every_check_but_the_unconfirmed_site(tmp_path, bearing, size):
    site, notes = dl.build_site(rectangle(bearing, *size), source="drone", net_height_m=15.0)
    assert notes == [] and site["status"] == "MEASURED_UNVERIFIED"
    assert site["local_frame"]["y_axis_bearing_deg"] == pytest.approx(bearing, abs=0.01)
    assert f"{size[1]:.1f} x {size[0]:.1f} m medidos" in site["name"]
    assert sv.validate_site(Site.model_validate(site))["errors"] == []
    rep = spc.run(plans_for(tmp_path, site), site=site)
    bad = [c for c in rep["checks"] if c["status"] != "PASS"]
    assert [c["check"] for c in bad] == ["emplazamiento medido"] and rep["verdict"] == "REVIEW_REQUIRED"


def test_corners_given_from_the_left_are_reordered_so_the_cage_lies_on_plus_x():
    a, b, c, d = rectangle(10.0, 72.0, 33.0)
    site, notes = dl.build_site([b, a, d, c], source="drone", net_height_m=15.0)
    assert notes == [] and min(x for x, _ in site["operation_perimeter"]["polygon"]) > -0.5


def test_a_skewed_or_misnamed_cage_is_reported():
    a, b, c, d = rectangle(0.0, 72.0, 33.0)
    _, notes = dl.build_site([a, b, offset(c, 0.0, 9.0), d], source="drone", net_height_m=15.0)
    assert any("difieren" in n for n in notes)
    _, notes = dl.build_site([a, d, c, b], source="drone", net_height_m=15.0)   # A->B along the short side
    assert any("lado largo" in n for n in notes)


def test_two_corners_need_a_declared_width_and_say_so():
    a, b, _, _ = rectangle(0.0, 72.0, 33.0)
    with pytest.raises(ValueError):
        dl.build_site([a, b], source="drone", net_height_m=15.0)
    site, notes = dl.build_site([a, b], source="satellite", net_height_m=15.0, width_m=33.0)
    assert site["geo_reference"]["uncertainty_m"] == 5.0 and any("declarada" in n for n in notes)


def test_the_ceiling_is_the_lower_of_the_net_and_the_lab_limit_and_missing_height_is_reported():
    corners = rectangle(0.0, 72.0, 33.0)
    site, _ = dl.build_site(corners, source="drone", net_height_m=15.0, lab_max_altitude_m=10.0)
    assert site["vertical_limits"]["max_altitude_m"] == 10.0
    site, notes = dl.build_site(corners, source="drone")
    assert site["vertical_limits"]["max_altitude_m"] is None and any("altura de la red" in n for n in notes)


def test_readings_file_builds_the_site_and_flags_weak_fixes():
    corners = rectangle(20.0, 72.0, 33.0)
    doc = json.loads(dl.ROOT.joinpath("missions/sites/dronelab.readings.template.json").read_text())
    with pytest.raises(ValueError):                      # the template itself is not a measurement
        dl.site_from_readings(doc)
    for c, (lat, lon, amsl) in zip(doc["corners"], corners):
        c.update(latitude=lat, longitude=lon, amsl_m=amsl, fix_type="3D", satellites=14, hdop=0.8)
    doc.update(net_height_m=15.0, measured_by="test", measured_on="2026-12-08")
    doc["corners"][2].update(satellites=5, hdop=2.4)
    site, notes = dl.site_from_readings(doc)
    assert site["provenance"]["measured_on"] == "2026-12-08"
    assert notes == ["esquina C: lectura débil (5 satélites, HDOP 2.4); repetirla"]


def test_each_plan_carries_its_own_geofence_inside_its_half():
    site, _ = dl.build_site(rectangle(45.0, 80.0, 40.0), source="drone", net_height_m=15.0)
    lay = dl.layout(site)
    assert lay["sectors"]["drone_1"][1][0] < lay["sectors"]["drone_2"][0][0]
    plan = dl.build_plan(site, "drone_1")
    fence = plan["geoFence"]["polygons"]
    assert len(fence) == 1 and fence[0]["inclusion"] is True and len(fence[0]["polygon"]) == 4
    assert plan["mission"]["plannedHomePosition"][2] == 20.0


def test_confirm_is_explicit_records_who_and_makes_the_site_check_pass(tmp_path):
    site, _ = dl.build_site(rectangle(0.0, 72.0, 33.0), source="drone", net_height_m=15.0)
    raw = json.dumps(site).encode()
    done = dl.confirm(site, by="Joel Moreno", site_bytes=raw, on="2026-12-08")
    assert done["status"] == "VERIFIED_DECLARED" and done["version"] == site["version"] + 1
    assert done["provenance"]["declared_by"] == "Joel Moreno" and len(done["provenance"]["declared_from_sha256"]) == 64
    assert "MEASURED_UNVERIFIED" not in json.dumps(done)
    assert sv.validate_site(Site.model_validate(done))["errors"] == []
    rep = spc.run(plans_for(tmp_path, done), site=done)
    assert rep["verdict"] == "CHECKS_PASSED"
    with pytest.raises(ValueError):
        dl.confirm(done, by="Joel Moreno", site_bytes=raw)          # only once, from MEASURED_UNVERIFIED
    unsigned = dict(done, provenance={**done["provenance"], "declared_by": None})
    assert any("declared_by" in e for e in sv.validate_site(Site.model_validate(unsigned))["errors"])
    assert [c["status"] for c in spc.run(plans_for(tmp_path, unsigned), site=unsigned)["checks"]
            if c["check"] == "emplazamiento medido"] == ["FAIL"]
    assert dl.main(["confirm", "--site", str(tmp_path / "x"), "--by", "J", "--out", str(tmp_path / "y")]) == 2


def test_confirm_refuses_an_incomplete_site():
    site, _ = dl.build_site(rectangle(0.0, 72.0, 33.0), source="drone")       # no net height
    with pytest.raises(ValueError, match="ceiling"):
        dl.confirm(site, by="Joel Moreno", site_bytes=b"")


def test_rehome_keeps_the_mission_shape_and_moves_it_onto_the_real_home(tmp_path):
    site, _ = dl.build_site(rectangle(0.0, 72.0, 33.0), source="drone", net_height_m=15.0)
    plan = dl.build_plan(site, "drone_1")
    moved = dl.rehome(plan, (41.5, 2.5, 30.0))
    assert moved["mission"]["plannedHomePosition"] == [41.5, 2.5, 30.0]

    def legs(p):
        path = tmp_path / "x.plan"
        path.write_text(json.dumps(p))
        r = spc.route(spc.read_plan(path))
        h = p["mission"]["plannedHomePosition"]
        pts = [spc._local(h, lat, lon) for lat, lon, _ in r]
        return [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    assert legs(moved) == pytest.approx(legs(plan), abs=0.05)
    rotated = dl.rehome(plan, (41.5, 2.5), rotate_deg=90)
    assert legs(rotated) == pytest.approx(legs(plan), abs=0.05)
    assert plan["mission"]["plannedHomePosition"][0] == pytest.approx(A[0], abs=1e-3)   # the input is not modified


def test_a_drone_only_site_declares_no_rover_area_and_validates_complete():
    site, _ = dl.build_site(rectangle(30.0, 72.0, 33.0), source="drone", net_height_m=15.0)
    assert site["rover_drivable_area"] is None
    assert site["vertical_reference"]["vertical_datum"] == "as reported by the autopilot"
    sat, _ = dl.build_site(rectangle(30.0, 72.0, 33.0), source="satellite", net_height_m=15.0)
    assert sat["vertical_reference"]["vertical_datum"].startswith("map terrain elevation")
    assert sv.validate_site(Site.model_validate(site))["status"] == "VALID"


def test_the_supervisor_scenario_plans_one_half_per_drone_and_keeps_the_site_status(tmp_path):
    from mission_control.supervisor.graph import Supervisor
    site, _ = dl.build_site(rectangle(73.5, 75.0, 34.4), source="satellite", net_height_m=15.0)
    files = dl.supervisor_scenario(site, tmp_path)
    for name, doc in files.items():
        (tmp_path / name).write_text(json.dumps(doc))
    scenario = files["dronelab.scenario.json"]
    assert scenario["provenance"] == "MEASURED_UNVERIFIED" and "NOT fit for a real flight" in scenario["description"]
    assert files["dronelab.context.json"]["rovers"] == [] and scenario["parcel"]["ground_visit_points"] == []
    out = Supervisor(tmp_path / "dronelab.scenario.json", out_root=tmp_path / "runs").plan(
        "Planifica una inspección de la zona con dos drones. Divide la zona en dos sectores aéreos.")
    assert out["status"] == "PLANNED", out["reasons"]
    plans = sorted((tmp_path / "runs").rglob("*.plan"))
    assert [p.name for p in plans] == ["drone_1.plan", "drone_2.plan"]
    rep = spc.run(plans, site=site)
    warned = {c["check"] for c in rep["checks"] if c["status"] != "PASS"}
    # each drone's .plan carries its sector fence; the site stays unverified: nothing else may fail
    assert warned == {"emplazamiento medido"}
    from mission_control.domain.geometry import OUTSIDE, edges, geo_to_local, point_location, segment_distance
    ref = dict(origin_latitude=site["geo_reference"]["latitude"], origin_longitude=site["geo_reference"]["longitude"],
               y_axis_bearing_deg=site["local_frame"]["y_axis_bearing_deg"])
    perimeter = [tuple(p) for p in site["operation_perimeter"]["polygon"]]
    for plan in plans:
        fence = json.loads(plan.read_bytes())["geoFence"]["polygons"]
        assert len(fence) == 1 and fence[0]["inclusion"] is True
        corners = [geo_to_local(lat, lon, **ref) for lat, lon in fence[0]["polygon"]]
        # the fence never reaches beyond the cage (1 cm for the lat/lon rounding)
        assert all(point_location(c, perimeter) != OUTSIDE
                   or min(segment_distance(c, c, a, b) for a, b in edges(perimeter)) < 0.01 for c in corners)
    assert rep["verdict"] == "REVIEW_REQUIRED"


def test_the_scenario_refuses_an_altitude_too_close_to_the_net(tmp_path):
    site, _ = dl.build_site(rectangle(0.0, 72.0, 33.0), source="drone", net_height_m=10.0)
    with pytest.raises(ValueError, match="ceiling"):
        dl.supervisor_scenario(site, tmp_path, alt_m=8.0)
