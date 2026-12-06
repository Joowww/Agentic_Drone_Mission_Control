"""Observation contract tfg.observation/2 and the rover hand-off: every rejection named, nothing authorized."""
from datetime import timedelta
import math

import pytest

from multiagent import capabilities as C, handoff, integrated_mission as im, observation_contract as OC
from mission_control.planning.agents import perception

M, A = "mission-obs", "attempt-obs"
AERIAL = [{"task_id": "AIR_drone_02", "vehicle_id": "drone_02", "poi_sequence": ["POI_3"]}]


@pytest.fixture
def world():
    ctx = im.load_context(im.CONTEXT)
    site, fleet = im._site_fleet(ctx)
    return ctx, site, fleet, perception.utc_now()


def _ctx(world, **kw):
    ctx, site, fleet, _ = world
    return OC.context_from_site(site, ctx, mission_id=M, attempt_id=A, drones={"drone_01", "drone_02"}, **kw)


def _obs(world, **kw):
    _, site, _, now = world
    return OC.fixture(mission_id=M, attempt_id=A, drone_id="drone_02", site=site, poi="POI_3", now=now, **kw)


def _codes(adm):
    return [r.split(":")[0] for r in adm.reasons]


@pytest.mark.parametrize("color", ["red", "yellow"])
def test_a_valid_fixture_is_admitted_with_its_target(world, color):
    adm = OC.admit(_obs(world, color=color), _ctx(world), now=world[3])
    assert adm.status == "ACCEPTED" and adm.target["matched_point"] == "POI_3" and adm.target["color"] == color


@pytest.mark.parametrize("change,code", [
    (lambda o, s: o.update(mission_id="other"), "OTHER_MISSION"),
    (lambda o, s: o.update(attempt_id="other"), "OTHER_ATTEMPT"),
    (lambda o, s: o.update(drone_id="drone_99"), "UNKNOWN_DRONE"),
    (lambda o, s: o.update(color="blue"), "AMBIGUOUS_COLOR"),
    (lambda o, s: o.update(color="red/yellow"), "AMBIGUOUS_COLOR"),
    (lambda o, s: o.update(detection_type="person"), "UNSUPPORTED_DETECTION"),
    (lambda o, s: o.update(confidence=0.4), "LOW_CONFIDENCE"),
    (lambda o, s: o.update(position=None), "NO_COORDINATES"),
    (lambda o, s: o["position"].update(frame_id=None), "COORDINATES_WITHOUT_FRAME"),
    (lambda o, s: o["position"].update(frame_id="cam_down_optical"), "FRAME_NOT_TRANSFORMABLE"),
    (lambda o, s: o.update(uncertainty_m=None), "UNCERTAINTY_MISSING"),
    (lambda o, s: o.update(uncertainty_m=2.0), "UNCERTAINTY_INCOMPATIBLE"),
    (lambda o, s: o["position"].update(x_m=o["position"]["x_m"] + 3.0), "NO_DECLARED_POINT"),
    (lambda o, s: o["provenance"].update(source_kind="GAZEBO_SIM"), "SOURCE_NOT_ACCEPTED"),
    (lambda o, s: o["provenance"].update(source_kind="PHYSICAL_CAMERA"), "SOURCE_NOT_ACCREDITED"),
    (lambda o, s: o["provenance"].update(source_kind="PHYSICAL_CAMERA"), "EVIDENCE_MISSING"),
    (lambda o, s: o.update(extra_field=1), "SCHEMA_INVALID"),
])
def test_each_rejection_is_named(world, change, code):
    raw = _obs(world)
    raw["position"] = dict(raw["position"])
    raw["provenance"] = dict(raw["provenance"])
    change(raw, world[1])
    adm = OC.admit(raw, _ctx(world), now=world[3])
    assert adm.status == "REJECTED" and code in _codes(adm), adm.reasons
    assert adm.target is None


def test_expired_and_future_stamps(world):
    now = world[3]
    assert "EXPIRED" in _codes(OC.admit(_obs(world, age_s=60), _ctx(world), now=now))
    assert "FUTURE_STAMP" in _codes(OC.admit(_obs(world, age_s=-10), _ctx(world), now=now))


def test_ambiguous_location_between_two_declared_points(world):
    ctx = _ctx(world)
    ctx.points = {"P_a": (0.0, 0.0), "P_b": (1.2, 0.0)}
    raw = _obs(world)
    raw["position"] = {"x_m": 0.6, "y_m": 0.0, "z_m": 0.0, "frame_id": ctx.site_frame}
    assert "AMBIGUOUS_LOCATION" in _codes(OC.admit(raw, ctx, now=world[3]))


def test_duplicates_by_id_and_by_content(world):
    ctx = _ctx(world)
    first = _obs(world)
    assert OC.admit(first, ctx, now=world[3]).status == "ACCEPTED"
    assert "DUPLICATE" in _codes(OC.admit(first, ctx, now=world[3]))
    renamed = {**first, "observation_id": "same-report-new-id"}
    assert "DUPLICATE" in _codes(OC.admit(renamed, ctx, now=world[3]))


def test_declared_transform_makes_a_camera_frame_usable(world):
    _, site, _, now = world
    p = site.point("POI_3")
    tf = OC.FrameTransform(yaw_rad=math.pi / 2, dx_m=p.x_m, dy_m=p.y_m, provenance="declared in this test")
    ctx = _ctx(world, transforms={"cam_local": tf})
    raw = _obs(world)
    raw["position"] = {"x_m": 0.0, "y_m": 0.0, "z_m": 0.0, "frame_id": "cam_local"}
    adm = OC.admit(raw, ctx, now=now)
    assert adm.status == "ACCEPTED" and adm.target["via_transform"] and adm.target["matched_point"] == "POI_3"


def test_a_gazebo_profile_accepts_gazebo_only_with_frame_evidence(world):
    ctx = _ctx(world, policy=OC.AdmissionPolicy(accepted_sources=("GAZEBO_SIM",)))
    raw = _obs(world)
    raw["provenance"] = {**raw["provenance"], "source_kind": "GAZEBO_SIM", "detector": "colour_threshold"}
    raw["stamp_source"] = "HOST_UTC_AT_RECEPTION"
    assert _codes(OC.admit(raw, ctx, now=world[3])) == ["EVIDENCE_MISSING"]
    raw = {**raw, "observation_id": "g2", "evidence": {"detector_score_kind": "HEURISTIC_QUALITY", "image_sha256": "a" * 64}}
    assert OC.admit(raw, ctx, now=world[3]).status == "ACCEPTED"


# ------------------------------------------------------------------ hand-off

def _gate():
    g = C.CapabilityGate()
    g.open_attempt(M, A, vehicles={"drone_02", "rover_01"})
    return g, g.issue("supervisor", "sup", M, A), g.issue("rover_agent", "rov", M, A)


def test_handoff_proposes_and_never_grants(world):
    ctx, site, fleet, now = world
    g, sup, rov = _gate()
    adm = OC.admit(_obs(world), _ctx(world), now=now)
    out = handoff.plan_handoff(adm, site=site, context=ctx, fleet=fleet, attempt_vehicles={"drone_02", "rover_01"},
                               aerial_tasks=AERIAL, gate=g, supervisor=sup, rover_agent=rov)
    assert out["status"] == "PROPOSED_PENDING_AUTHORIZATION" and out["authorization"]["granted"] is False
    assert out["executable_now"] is False and out["proposal"]["after_task"] == "AIR_drone_02"
    assert [e["tool"] for e in g.audit] == ["select_rover", "validate_ground_target", "check_dependency",
                                            "propose_navigation", "request_authorization"]
    assert all(e["verdict"] == C.ALLOW for e in g.audit) and g.verify_audit()


@pytest.mark.parametrize("case,expect", [
    ("unavailable", "ROVER_UNAVAILABLE"), ("not_in_attempt", "NO_ROVER_IN_ATTEMPT"),
    ("no_drone_task", "NO_DRONE_TASK_AT_TARGET"), ("rejected_obs", "OBSERVATION_NOT_ADMITTED"),
    ("swapped_sessions", "CAPABILITY_DENIED:IMPERSONATION")])
def test_handoff_rejections(world, case, expect):
    ctx, site, fleet, now = world
    g, sup, rov = _gate()
    obs = _obs(world, uncertainty_m=2.0) if case == "rejected_obs" else _obs(world)
    adm = OC.admit(obs, _ctx(world), now=now)
    kw = dict(site=site, context=ctx, fleet=fleet, attempt_vehicles={"drone_02", "rover_01"}, aerial_tasks=AERIAL,
              gate=g, supervisor=sup, rover_agent=rov)
    if case == "unavailable":
        kw["availability"] = {"rover_01": False}
    if case == "not_in_attempt":
        kw["attempt_vehicles"] = {"drone_02"}
    if case == "no_drone_task":
        kw["aerial_tasks"] = [{"task_id": "AIR_drone_01", "vehicle_id": "drone_01", "poi_sequence": ["POI_1"]}]
    if case == "swapped_sessions":
        kw["supervisor"], kw["rover_agent"] = rov, sup
    out = handoff.plan_handoff(adm, **kw)
    assert out["status"] == "REJECTED" and any(r.startswith(expect) for r in out["reasons"]), out["reasons"]
    assert out["authorization"]["granted"] is False and out["executable_now"] is False
