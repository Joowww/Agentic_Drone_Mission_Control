"""Experimental operating-area decision for the direct Hermes path (tools/operating_area.py).

Reproduces the finding (validate_mission approves a 1 km waypoint) and checks that the area is never invented:
declared sites only; synthetic or pending sites never give an accredited scope.
"""
import json
from pathlib import Path

import pytest

from inputs.qgroundcontrol_adapter import load_qgroundcontrol_plan
from models.mission_definition import MissionDefinition
from models.qgc_import import QGroundControlImportContext
from models.site import Exclusion, Site
from tools.hermes_mission_validation import validate_mission
from tools.operating_area import operating_area_decision, validate_mission_in_area

ROOT = Path(__file__).resolve().parents[1]
IC = QGroundControlImportContext(battery_percent=90, battery_consumption_percent_per_minute=1.0, wind_speed_kmh=0,
                                 wind_direction_from_deg=0, minimum_battery_reserve_percent=20, maximum_wind_speed_kmh=30,
                                 maximum_altitude_m=50)


def site(name="synthetic_orchard_v2"):
    return Site.model_validate_json((ROOT / f"missions/sites/{name}.site.json").read_text())


@pytest.fixture
def mission():
    return load_qgroundcontrol_plan(str(ROOT / "multiagent/fixtures/plans/red_target_aerial.plan"), IC).mission


def far(m, metres=1000):
    wps = list(m.route.waypoints)
    wps[0] = wps[0].model_copy(update={"latitude": wps[0].latitude + metres / 111320})
    return m.model_copy(update={"route": m.route.model_copy(update={"waypoints": wps})})


def test_reproduction_hermes_direct_approves_a_waypoint_1km_away(mission):
    result = validate_mission(far(mission))                     # the unchanged direct path
    assert (result["mission_status"], result["execution_status"]) == ("FEASIBLE", "APPROVED")


def test_with_a_declared_area_the_1km_waypoint_is_blocked(mission):
    result = validate_mission_in_area(far(mission), site(), require_accredited=False)
    area = result["operating_area"]
    assert result["execution_status"] == "BLOCKED" and area["status"] == "OUTSIDE_DECLARED_AREA"
    assert [o["point"] for o in area["outside"]] == [far(mission).route.waypoints[0].waypoint_id]
    assert area["legs_outside"] and area["reason"] in result["failure_reasons"]


def test_inside_a_synthetic_site_is_not_an_accredited_scope(mission):
    relaxed = operating_area_decision(mission, site(), require_accredited=False)
    strict = operating_area_decision(mission, site(), require_accredited=True)
    assert relaxed["status"] == strict["status"] == "INSIDE_UNACCREDITED_AREA"
    assert relaxed["accredited"] is False and relaxed["blocked"] is False
    assert strict["blocked"] is True and "scope not accredited" in strict["reason"]


@pytest.mark.parametrize("which", ["no_site", "template_without_polygon"])
def test_no_declared_area_is_an_explicit_not_accredited_decision(mission, which):
    s = None if which == "no_site" else site("dronelab.template")
    relaxed = validate_mission_in_area(mission, s, require_accredited=False)
    strict = validate_mission_in_area(mission, s, require_accredited=True)
    assert relaxed["operating_area"]["status"] == "OPERATING_AREA_NOT_DECLARED"
    assert relaxed["execution_status"] == "APPROVED"                 # reported, never silently "inside"
    assert strict["execution_status"] == "BLOCKED" and "scope not accredited" in strict["operating_area"]["reason"]


def test_unmeasured_orientation_is_not_a_declared_area(mission):
    s = site()
    s = s.model_copy(update={"local_frame": s.local_frame.model_copy(update={"y_axis_bearing_deg": None})})
    assert operating_area_decision(mission, s, require_accredited=False)["status"] == "OPERATING_AREA_NOT_DECLARED"


H2_EXPORT = ROOT / "evaluation/observability/agri_site_fleet_export_2026_10_27/packages/a_historical_h2_sitl/missions/H2_drone_01.drone_01.mission.json"
H2_DECLARED = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control_Datasets/pilot/raw/seq-6628bc51-e232-45f5-901e-f5fdeb05c6f4/"
                   "agri_demo_h2_2026_10_24/child_1_2f7db1f6/mission.json")


def test_h2_mapped_onto_the_sitl_origin_is_inside_the_synthetic_site_but_not_accredited():
    """The exported H2 package holds the mission MAPPED onto the SITL origin (the coordinates the executor commanded):
    inside the synthetic site's perimeter, yet never an accredited scope."""
    m = MissionDefinition.model_validate_json(H2_EXPORT.read_text())
    area = operating_area_decision(m, site(), require_accredited=True)
    assert area["status"] == "INSIDE_UNACCREDITED_AREA" and area["blocked"] is True


@pytest.mark.skipif(not H2_DECLARED.is_file(), reason="sealed telemetry dataset not available on this host")
def test_h2_as_declared_in_real_world_coordinates_has_no_declared_area():
    """The mission as DECLARED (41.275, 1.987) lies outside every declared site (all synthetic, at the SITL origin)."""
    m = MissionDefinition.model_validate_json(H2_DECLARED.read_text())
    area = operating_area_decision(m, site(), require_accredited=False)
    assert area["status"] == "OUTSIDE_DECLARED_AREA" and area["outside"][0]["point"] == "home"


def test_accredited_branch_with_a_constructed_verified_site(mission):
    """SYNTHETIC CONSTRUCT: no VERIFIED_DECLARED site exists in the repository; the branch is exercised by copying the
    synthetic orchard and marking it verified IN THIS TEST ONLY."""
    s = site()
    verified = s.model_copy(update={
        "status": "VERIFIED_DECLARED",
        "operation_perimeter": s.operation_perimeter.model_copy(update={"verification": "VERIFIED_DECLARED"}),
        "geo_reference": s.geo_reference.model_copy(update={"verification": "VERIFIED_DECLARED"}),
        "local_frame": s.local_frame.model_copy(update={"orientation_verification": "VERIFIED_DECLARED"})})
    area = operating_area_decision(mission, verified, require_accredited=True)
    assert area["status"] == "INSIDE_ACCREDITED_AREA" and area["accredited"] and not area["blocked"]


def test_an_air_exclusion_crossed_by_a_leg_blocks(mission):
    s = site()
    from planning.site_geometry import geo_to_local
    g = s.geo_reference
    x, y = geo_to_local(mission.route.waypoints[0].latitude, mission.route.waypoints[0].longitude,
                        origin_latitude=g.latitude, origin_longitude=g.longitude,
                        y_axis_bearing_deg=s.local_frame.y_axis_bearing_deg)
    box = [(x - 1, y - 1), (x + 1, y - 1), (x + 1, y + 1), (x - 1, y + 1)]
    s = s.model_copy(update={"exclusions": [*s.exclusions, Exclusion(zone_id="test_no_fly", kind="no_fly",
                                                                      applies_to=["air"], polygon=box,
                                                                      verification="SYNTHETIC")]})
    area = operating_area_decision(mission, s, require_accredited=False)
    assert area["status"] == "OUTSIDE_DECLARED_AREA" and area["exclusions_crossed"][0]["exclusion"] == "test_no_fly"


def test_the_area_check_never_relaxes_a_blocked_validation(mission):
    windy = mission.model_copy(update={"environment": mission.environment.model_copy(update={"wind_speed_kmh": 45})})
    result = validate_mission_in_area(windy, site(), require_accredited=False)
    assert result["execution_status"] == "BLOCKED" and result["operating_area"]["status"] == "INSIDE_UNACCREDITED_AREA"


def test_cli_returns_nonzero_when_blocked(tmp_path, mission, capsys):
    from tools.operating_area import main
    path = tmp_path / "far.json"
    path.write_text(far(mission).model_dump_json())
    assert main(["--mission", str(path), "--site", str(ROOT / "missions/sites/synthetic_orchard_v2.site.json")]) == 2
    assert json.loads(capsys.readouterr().out)["operating_area"]["status"] == "OUTSIDE_DECLARED_AREA"
