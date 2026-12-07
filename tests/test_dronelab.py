"""DroneLab tooling: site from two corner readings, plans that fit the cage, and the rehome backup (offline)."""
import json
import math

import pytest

from mission_control.safety import swarm_plan_check as spc
from mission_control.scenarios import dronelab as dl

A = (41.0, 2.0, 20.0)   # test coordinates, not the real DroneLab


def corner_b(bearing_deg, length=72.0, origin=A):
    b = math.radians(bearing_deg)
    return (origin[0] + length * math.cos(b) / dl.M_PER_DEG,
            origin[1] + length * math.sin(b) / (dl.M_PER_DEG * math.cos(math.radians(origin[0]))), 20.0)


def write(tmp_path, site, name="site.json"):
    path = tmp_path / name
    path.write_text(json.dumps(site))
    return path


@pytest.mark.parametrize("bearing", [0.0, 30.0, 135.0, 290.0])
def test_plans_from_a_drone_reading_pass_every_check_but_the_unverified_site(tmp_path, bearing):
    site, notes = dl.build_site(A, corner_b(bearing), source="drone")
    assert notes == [] and site["status"] == "MEASURED_UNVERIFIED"
    assert site["local_frame"]["y_axis_bearing_deg"] == pytest.approx(bearing, abs=0.01)
    plans = []
    for d in dl.SECTORS:
        p = tmp_path / f"{d}.plan"
        p.write_text(json.dumps(dl.build_plan(site, d)))
        plans.append(p)
    rep = spc.run(plans, site=site, cage=dl.CAGE)
    bad = [c for c in rep["checks"] if c["status"] != "PASS"]
    assert [c["check"] for c in bad] == ["emplazamiento medido"] and rep["verdict"] == "REVIEW_REQUIRED"


def test_satellite_readings_carry_a_larger_uncertainty_and_left_side_swaps_the_corners():
    site, _ = dl.build_site(A, corner_b(0.0), source="satellite")
    assert site["geo_reference"]["uncertainty_m"] == 5.0
    left, _ = dl.build_site(A, corner_b(0.0), source="drone", side="left")
    assert left["geo_reference"]["latitude"] == pytest.approx(corner_b(0.0)[0])   # origin moved to B
    assert left["local_frame"]["y_axis_bearing_deg"] == pytest.approx(180.0, abs=0.01)


def test_corners_that_do_not_match_the_cage_length_are_reported():
    _, notes = dl.build_site(A, corner_b(0.0, length=50.0), source="drone")
    assert notes and "50.0 m" in notes[0]


def test_each_plan_carries_its_own_inclusion_geofence():
    site, _ = dl.build_site(A, corner_b(45.0), source="drone")
    plan = dl.build_plan(site, "drone_1")
    fence = plan["geoFence"]["polygons"]
    assert len(fence) == 1 and fence[0]["inclusion"] is True and len(fence[0]["polygon"]) == 4
    assert plan["mission"]["plannedHomePosition"][2] == 20.0


def test_rehome_keeps_the_mission_shape_and_moves_it_onto_the_real_home(tmp_path):
    site, _ = dl.build_site(A, corner_b(0.0), source="drone")
    plan = dl.build_plan(site, "drone_1")
    moved = dl.rehome(plan, (41.5, 2.5, 30.0))
    assert moved["mission"]["plannedHomePosition"] == [41.5, 2.5, 30.0]

    def legs(p):
        r = spc.route(spc.read_plan(write(tmp_path, p, "x.plan")))
        h = p["mission"]["plannedHomePosition"]
        pts = [spc._local(h, lat, lon) for lat, lon, _ in r]
        return [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    assert legs(moved) == pytest.approx(legs(plan), abs=0.05)
    rotated = dl.rehome(plan, (41.5, 2.5), rotate_deg=90)
    assert legs(rotated) == pytest.approx(legs(plan), abs=0.05)
    assert plan["mission"]["plannedHomePosition"][0] == pytest.approx(A[0], abs=1e-3)   # the input is not modified
