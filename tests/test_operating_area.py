"""Spatial validation contract tfg.operating-area-decision/2 (tools/operating_area.py) and the authorized-area registry.

Reproduces the finding (validate_mission approves a far waypoint), distinguishes area kinds (accredited, unverified,
synthetic, template, absent) and point locations (inside, boundary, outside, beyond the linear model), and checks that
no area is invented and that a synthetic site never authorizes a real operation.
"""
import json
from pathlib import Path

import pytest

from mission_control.adapters.qgc.plan_import import load_qgroundcontrol_plan
from mission_control.domain.mission import MissionDefinition
from mission_control.adapters.qgc.import_context import QGroundControlImportContext
from mission_control.domain.site import Exclusion, Site
from mission_control.domain.geometry import local_to_geo
from mission_control.safety.mission_validation import validate_mission
from tools.operating_area import from_multiagent, operating_area_decision, validate_mission_in_area
from tools.operating_area_registry import Registry

ROOT = Path(__file__).resolve().parents[1]
IC = QGroundControlImportContext(battery_percent=90, battery_consumption_percent_per_minute=1.0, wind_speed_kmh=0,
                                 wind_direction_from_deg=0, minimum_battery_reserve_percent=20, maximum_wind_speed_kmh=30,
                                 maximum_altitude_m=50)
H2_EXPORT = ROOT / "evaluation/observability/agri_site_fleet_export_2026_10_27/packages/a_historical_h2_sitl/missions/H2_drone_01.drone_01.mission.json"
H2_DECLARED = ROOT / "simulation/ros2_gazebo/results/agri_demo_h2_2026_10_24/child_1_2f7db1f6/mission.json"


def site(name="synthetic_orchard_v2"):
    return Site.model_validate_json((ROOT / f"missions/sites/{name}.site.json").read_text())


@pytest.fixture
def mission():
    return load_qgroundcontrol_plan(str(ROOT / "multiagent/fixtures/plans/red_target_aerial.plan"), IC).mission


def shifted(m, metres):
    wps = list(m.route.waypoints)
    wps[0] = wps[0].model_copy(update={"latitude": wps[0].latitude + metres / 111320})
    return m.model_copy(update={"route": m.route.model_copy(update={"waypoints": wps})})


def at_local(m, s, x, y):
    g = s.geo_reference
    lat, lon = local_to_geo(x, y, origin_latitude=g.latitude, origin_longitude=g.longitude,
                            y_axis_bearing_deg=s.local_frame.y_axis_bearing_deg)
    wps = list(m.route.waypoints)
    wps[0] = wps[0].model_copy(update={"latitude": lat, "longitude": lon})
    return m.model_copy(update={"route": m.route.model_copy(update={"waypoints": wps})})


def verified_copy(s):
    """SYNTHETIC CONSTRUCT for tests only: the orchard site marked VERIFIED_DECLARED (no such site exists)."""
    return s.model_copy(update={
        "status": "VERIFIED_DECLARED",
        "operation_perimeter": s.operation_perimeter.model_copy(update={"verification": "VERIFIED_DECLARED"}),
        "geo_reference": s.geo_reference.model_copy(update={"verification": "VERIFIED_DECLARED"}),
        "local_frame": s.local_frame.model_copy(update={"orientation_verification": "VERIFIED_DECLARED"})})


# ------------------------------------------------------------------ finding and point locations

def test_reproduction_hermes_direct_approves_a_far_waypoint(mission):
    result = validate_mission(shifted(mission, 1000))
    assert (result["mission_status"], result["execution_status"]) == ("FEASIBLE", "APPROVED")


def test_outside_the_perimeter_but_inside_the_model_is_outside(mission):
    result = validate_mission_in_area(shifted(mission, 300), site(), require_accredited=False)
    area = result["operating_area"]
    assert result["execution_status"] == "BLOCKED" and area["status"] == "OUTSIDE_DECLARED_AREA"
    assert [p["location"] for p in area["points"] if p["point"] != "home"][0] == "OUTSIDE"


def test_beyond_the_linear_model_is_an_ambiguous_reference(mission):
    area = operating_area_decision(shifted(mission, 5000), site(), require_accredited=False)
    assert area["status"] == "AMBIGUOUS_SPATIAL_REFERENCE" and area["blocked"]
    assert any(p["location"] == "BEYOND_MODEL" for p in area["points"])


@pytest.mark.parametrize("vertex_or_edge", ["vertex", "edge"])
def test_a_point_on_the_perimeter_blocks_without_inventing_a_margin(mission, vertex_or_edge):
    s = site()
    (x0, y0), (x1, y1) = s.operation_perimeter.polygon[0], s.operation_perimeter.polygon[1]
    x, y = (x0, y0) if vertex_or_edge == "vertex" else ((x0 + x1) / 2, (y0 + y1) / 2)
    area = operating_area_decision(at_local(mission, s, x, y), s, require_accredited=False)
    assert area["status"] == "ON_BOUNDARY_OF_DECLARED_AREA" and area["blocked"]


def test_an_air_exclusion_crossed_by_a_leg_blocks(mission):
    s = site()
    from mission_control.domain.geometry import geo_to_local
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


# ------------------------------------------------------------------ area kinds

def test_inside_a_synthetic_site_never_authorizes_a_real_operation(mission):
    relaxed = operating_area_decision(mission, site(), require_accredited=False)
    strict = operating_area_decision(mission, site(), require_accredited=True)
    assert relaxed["area_kind"] == strict["area_kind"] == "SYNTHETIC"
    assert relaxed["status"] == "INSIDE_UNACCREDITED_AREA" and relaxed["accredited"] is False
    assert strict["blocked"] is True and "scope not accredited" in strict["reason"]


@pytest.mark.parametrize("which, kind", [("none", "ABSENT"), ("dronelab.template", "TEMPLATE")])
def test_absent_or_template_area_is_not_declared(mission, which, kind):
    s = None if which == "none" else site(which)
    relaxed = validate_mission_in_area(mission, s, require_accredited=False)
    strict = validate_mission_in_area(mission, s, require_accredited=True)
    assert relaxed["operating_area"]["area_kind"] == kind
    assert relaxed["operating_area"]["status"] == "OPERATING_AREA_NOT_DECLARED"
    assert relaxed["execution_status"] == "APPROVED"           # reported, never silently "inside"
    assert strict["execution_status"] == "BLOCKED"


def test_unmeasured_orientation_is_a_template_area(mission):
    s = site()
    s = s.model_copy(update={"local_frame": s.local_frame.model_copy(update={"y_axis_bearing_deg": None})})
    assert operating_area_decision(mission, s, require_accredited=False)["area_kind"] == "TEMPLATE"


def test_verified_statuses_without_registration_are_not_accredited(mission):
    area = operating_area_decision(mission, verified_copy(site()), require_accredited=True)
    assert area["area_kind"] == "UNVERIFIED" and area["blocked"]


def test_the_never_relaxing_rule(mission):
    windy = mission.model_copy(update={"environment": mission.environment.model_copy(update={"wind_speed_kmh": 45})})
    result = validate_mission_in_area(windy, site(), require_accredited=False)
    assert result["execution_status"] == "BLOCKED"


# ------------------------------------------------------------------ H2 (real mission): mapped vs declared

def test_h2_mapped_onto_the_sitl_origin_is_inside_the_synthetic_site_but_not_accredited():
    m = MissionDefinition.model_validate_json(H2_EXPORT.read_text())
    area = operating_area_decision(m, site(), require_accredited=True)
    assert area["status"] == "INSIDE_UNACCREDITED_AREA" and area["blocked"] is True


def test_h2_as_declared_in_real_world_coordinates_is_ambiguous_against_the_sitl_site():
    m = MissionDefinition.model_validate_json(H2_DECLARED.read_text())
    area = operating_area_decision(m, site(), require_accredited=False)
    assert area["status"] == "AMBIGUOUS_SPATIAL_REFERENCE"


# ------------------------------------------------------------------ registry of authorized areas

@pytest.fixture
def registered(tmp_path):
    """A registered area built from the SYNTHETIC CONSTRUCT above, in a temporary registry (never the repository's)."""
    site_file = tmp_path / "verified_construct.site.json"
    site_file.write_text(verified_copy(site()).model_dump_json(by_alias=True))
    evidence = tmp_path / "survey.pdf"
    evidence.write_bytes(b"synthetic survey for the test")
    registry = Registry(root=tmp_path / "registry")
    record = registry.register(site_file, declared_by="test", source="test construct", evidence=[evidence])
    return registry, Site.model_validate_json(site_file.read_text()), evidence, record


def test_a_registered_verified_area_is_accredited(mission, registered):
    registry, s, _, record = registered
    area = operating_area_decision(mission, s, require_accredited=True, registry=registry)
    assert area["status"] == "INSIDE_ACCREDITED_AREA" and area["area_kind"] == "ACCREDITED" and not area["blocked"]
    assert set(record) >= {"site_sha256", "evidence", "declared_by", "source"} and "polygon" not in record


def test_changed_evidence_revokes_the_accreditation(mission, registered):
    registry, s, evidence, _ = registered
    evidence.write_bytes(b"tampered")
    assert registry.verify(s)["valid"] is False
    assert operating_area_decision(mission, s, require_accredited=True, registry=registry)["area_kind"] == "UNVERIFIED"


def test_registration_requires_verified_site_and_evidence(tmp_path):
    registry = Registry(root=tmp_path / "registry")
    with pytest.raises(ValueError, match="site status SYNTHETIC"):
        registry.register(ROOT / "missions/sites/synthetic_orchard_v2.site.json", declared_by="x", source="y",
                          evidence=[ROOT / "README.md"])
    construct = tmp_path / "v.site.json"
    construct.write_text(verified_copy(site()).model_dump_json(by_alias=True))
    with pytest.raises(ValueError, match="evidence"):
        registry.register(construct, declared_by="x", source="y", evidence=[])


def test_a_site_version_is_registered_once(registered, tmp_path):
    registry, s, evidence, _ = registered
    with pytest.raises(FileExistsError):
        registry.register(Path(registry.verify(s)["record"]["site_path"]), declared_by="again", source="again",
                          evidence=[evidence])


def test_no_repository_site_is_accredited_today(mission):
    for path in sorted((ROOT / "missions/sites").glob("*.site.json")):
        s = Site.model_validate_json(path.read_text())
        area = operating_area_decision(mission, s, require_accredited=True, registry=Registry())
        assert area["area_kind"] != "ACCREDITED" and area["blocked"], path.name


# ------------------------------------------------------------------ coherent vocabulary with the multi-agent path

def test_multiagent_path_maps_to_the_same_vocabulary():
    assert from_multiagent({"status": "NEEDS_CLARIFICATION",
                            "reasons": ["A2: COORDINATES_NOT_A_DECLARED_SITE_POINT: ..."]})["status"] == "OUTSIDE_DECLARED_AREA"
    assert from_multiagent(None, "point 5000, 0 m ... beyond the 1000 m local linear model")["status"] == \
        "AMBIGUOUS_SPATIAL_REFERENCE"
    ok = from_multiagent({"status": "PROPOSED_PENDING_AUTHORIZATION", "reasons": []})
    assert ok["status"] == "INSIDE_UNACCREDITED_AREA" and ok["accredited"] is False and ok["blocked_for_real_operation"]


def test_cli_returns_nonzero_when_blocked(tmp_path, mission, capsys):
    from tools.operating_area import main
    path = tmp_path / "far.json"
    path.write_text(shifted(mission, 300).model_dump_json())
    assert main(["--mission", str(path), "--site", str(ROOT / "missions/sites/synthetic_orchard_v2.site.json")]) == 2
    assert json.loads(capsys.readouterr().out)["operating_area"]["status"] == "OUTSIDE_DECLARED_AREA"
