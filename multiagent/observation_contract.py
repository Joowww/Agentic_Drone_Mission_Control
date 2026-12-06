"""Observation contract ``tfg.observation/2``: what a drone camera (Gazebo today, a physical camera later) must deliver
before the supervisor may act on a red/yellow card, and the admission that refuses everything else.

The contract claims nothing about the vehicles: no physical camera and no indoor localization is assumed to exist.
A source is accepted only when the admission policy lists it (offline: TEST_FIXTURE; a Gazebo profile would add
GAZEBO_SIM; PHYSICAL_CAMERA needs ``accredited=True`` provenance AND a declared frame transform).

Fields: mission_id, attempt_id, drone_id, stamp_utc (+ how it was obtained), detection_type, color, confidence (+ its
kind), position {x, y, z, frame_id}, uncertainty_m, provenance {source_kind, device, detector, ...}, valid_for_s
(expiry), evidence {detector_score_kind, image_sha256, frame_ref}.

Admission codes (all failures are reported, in this order):
  SCHEMA_INVALID, OTHER_MISSION, OTHER_ATTEMPT, UNKNOWN_DRONE, SOURCE_NOT_ACCEPTED, SOURCE_NOT_ACCREDITED,
  EVIDENCE_MISSING, UNSUPPORTED_DETECTION, AMBIGUOUS_COLOR, LOW_CONFIDENCE, FUTURE_STAMP, EXPIRED, NO_COORDINATES,
  COORDINATES_WITHOUT_FRAME, FRAME_NOT_TRANSFORMABLE, UNCERTAINTY_MISSING, UNCERTAINTY_INCOMPATIBLE,
  NO_DECLARED_POINT, AMBIGUOUS_LOCATION, OUTSIDE_OPERATING_AREA, DUPLICATE
Rover availability is decided at hand-off (multiagent.handoff: ROVER_UNAVAILABLE).

Gazebo mapping (future, not wired): stamp from the bridge's reception on the host (``stamp_source =
HOST_UTC_AT_RECEPTION``), never the ROS header's SIM_TIME as if it were UTC; position from a declared camera->site
transform; image_sha256 of the frame the detector used.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

SCHEMA = "tfg.observation/2"
COLORS = ("red", "yellow")
DETECTION_TYPES = ("colored_card",)
SOURCE_KINDS = ("TEST_FIXTURE", "GAZEBO_SIM", "PHYSICAL_CAMERA")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False, populate_by_name=True)


class Position(_Strict):
    x_m: float
    y_m: float
    z_m: float = 0.0
    frame_id: str | None = None


class Provenance(_Strict):
    source_kind: Literal["TEST_FIXTURE", "GAZEBO_SIM", "PHYSICAL_CAMERA"]
    device: str = Field(min_length=1)
    detector: str = Field(min_length=1)
    detector_version: str | None = None
    accredited: bool = False


class Evidence(_Strict):
    detector_score_kind: Literal["CALIBRATED_PROBABILITY", "HEURISTIC_QUALITY", "UNSPECIFIED"]
    image_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    frame_ref: str | None = None


class ObservationV2(_Strict):
    schema_: Literal["tfg.observation/2"] = Field(SCHEMA, alias="schema")
    observation_id: str = Field(min_length=1, max_length=80)
    mission_id: str = Field(min_length=1)
    attempt_id: str = Field(min_length=1)
    drone_id: str = Field(min_length=1)
    stamp_utc: datetime
    stamp_source: Literal["SENSOR_UTC", "HOST_UTC_AT_RECEPTION", "TEST_FIXTURE"]
    detection_type: str
    color: str
    confidence: float = Field(ge=0, le=1)
    position: Position | None = None
    uncertainty_m: float | None = Field(None, ge=0)
    provenance: Provenance
    valid_for_s: float = Field(gt=0, le=3600)
    evidence: Evidence

    @field_validator("stamp_utc")
    @classmethod
    def _aware(cls, v):
        if v.tzinfo is None:
            raise ValueError("stamp_utc must carry a timezone")
        return v

    def digest(self) -> str:
        """Content identity (everything but the observation id): the same report re-sent under a new id is a duplicate."""
        body = self.model_dump(mode="json", by_alias=True)
        body.pop("observation_id")
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class FrameTransform:
    """A DECLARED 2-D rigid transform frame -> site frame (rotation about z, then translation), with its provenance."""
    yaw_rad: float
    dx_m: float
    dy_m: float
    provenance: str

    def apply(self, x, y):
        c, s = math.cos(self.yaw_rad), math.sin(self.yaw_rad)
        return c * x - s * y + self.dx_m, s * x + c * y + self.dy_m


@dataclass
class AdmissionPolicy:
    accepted_sources: tuple = ("TEST_FIXTURE",)
    min_confidence: float = 0.8
    min_heuristic_quality: float = 0.5
    max_uncertainty_m: float = 0.5
    poi_match_m: float = 1.0
    max_future_skew_s: float = 1.0
    max_age_s: float = 30.0


@dataclass
class AdmissionContext:
    mission_id: str
    attempt_id: str
    drones: frozenset
    site_frame: str
    points: dict                       # declared POIs: id -> (x, y) in the site frame
    transforms: dict = field(default_factory=dict)   # frame_id -> FrameTransform (declared only)
    inside_area: object = None         # callable (x, y) -> bool, or None (not checked)
    policy: AdmissionPolicy = field(default_factory=AdmissionPolicy)
    seen_ids: set = field(default_factory=set)
    seen_digests: set = field(default_factory=set)


@dataclass
class Admission:
    status: str                        # ACCEPTED | REJECTED
    reasons: list
    observation_id: str | None
    target: dict | None = None
    observation: ObservationV2 | None = None

    def to_dict(self):
        return {"status": self.status, "reasons": self.reasons, "observation_id": self.observation_id,
                "target": self.target}


def admit(raw: dict, ctx: AdmissionContext, *, now: datetime) -> Admission:
    try:
        obs = ObservationV2.model_validate(raw)
    except ValidationError as exc:
        return Admission("REJECTED", [f"SCHEMA_INVALID: {'; '.join(e['loc'][0].__str__() + ' ' + e['type'] for e in exc.errors()[:4])}"],
                         (raw or {}).get("observation_id") if isinstance(raw, dict) else None)
    p, r = ctx.policy, []
    if obs.mission_id != ctx.mission_id:
        r.append(f"OTHER_MISSION: {obs.mission_id}")
    if obs.attempt_id != ctx.attempt_id:
        r.append(f"OTHER_ATTEMPT: {obs.attempt_id}")
    if obs.drone_id not in ctx.drones:
        r.append(f"UNKNOWN_DRONE: {obs.drone_id} not in this attempt")
    if obs.provenance.source_kind not in p.accepted_sources:
        r.append(f"SOURCE_NOT_ACCEPTED: {obs.provenance.source_kind} (policy accepts {list(p.accepted_sources)})")
    if obs.provenance.source_kind == "PHYSICAL_CAMERA" and not obs.provenance.accredited:
        r.append("SOURCE_NOT_ACCREDITED: a physical camera needs accredited provenance")
    if obs.provenance.source_kind != "TEST_FIXTURE" and obs.evidence.image_sha256 is None:
        r.append("EVIDENCE_MISSING: image_sha256 of the frame the detector used")
    if obs.detection_type not in DETECTION_TYPES:
        r.append(f"UNSUPPORTED_DETECTION: {obs.detection_type}")
    if obs.color not in COLORS:
        r.append(f"AMBIGUOUS_COLOR: {obs.color!r} is not one of {list(COLORS)}")
    threshold = p.min_heuristic_quality if obs.evidence.detector_score_kind == "HEURISTIC_QUALITY" else p.min_confidence
    if obs.confidence < threshold:
        r.append(f"LOW_CONFIDENCE: {obs.confidence} < {threshold} ({obs.evidence.detector_score_kind})")
    age = (now - obs.stamp_utc).total_seconds()
    if age < -p.max_future_skew_s:
        r.append(f"FUTURE_STAMP: {-age:.1f} s ahead")
    if age > min(obs.valid_for_s, p.max_age_s):
        r.append(f"EXPIRED: {age:.1f} s old, valid {min(obs.valid_for_s, p.max_age_s):.0f} s")
    target = None
    if obs.position is None:
        r.append("NO_COORDINATES")
    elif not obs.position.frame_id:
        r.append("COORDINATES_WITHOUT_FRAME")
    else:
        xy = None
        if obs.position.frame_id == ctx.site_frame:
            xy = (obs.position.x_m, obs.position.y_m)
        elif obs.position.frame_id in ctx.transforms:
            xy = ctx.transforms[obs.position.frame_id].apply(obs.position.x_m, obs.position.y_m)
        else:
            r.append(f"FRAME_NOT_TRANSFORMABLE: no declared transform {obs.position.frame_id} -> {ctx.site_frame}")
        if obs.uncertainty_m is None:
            r.append("UNCERTAINTY_MISSING")
        elif obs.uncertainty_m > p.max_uncertainty_m:
            r.append(f"UNCERTAINTY_INCOMPATIBLE: {obs.uncertainty_m} m > {p.max_uncertainty_m} m")
        if xy is not None:
            reach = p.poi_match_m + (obs.uncertainty_m or 0.0)
            near = sorted((math.dist(xy, q), pid) for pid, q in ctx.points.items() if math.dist(xy, q) <= reach)
            if not near:
                nearest = min(((math.dist(xy, q), pid) for pid, q in ctx.points.items()), default=(None, None))
                r.append(f"NO_DECLARED_POINT: nearest {nearest[1]} at {nearest[0]:.2f} m > {reach:.2f} m"
                         if nearest[1] else "NO_DECLARED_POINT")
            elif len(near) > 1:
                r.append(f"AMBIGUOUS_LOCATION: {[pid for _, pid in near]} within {reach:.2f} m")
            if ctx.inside_area is not None and not ctx.inside_area(*xy):
                r.append("OUTSIDE_OPERATING_AREA")
            target = {"frame": ctx.site_frame, "x_m": round(xy[0], 3), "y_m": round(xy[1], 3),
                      "matched_point": near[0][1] if len(near) == 1 else None, "uncertainty_m": obs.uncertainty_m,
                      "color": obs.color, "via_transform": obs.position.frame_id != ctx.site_frame}
    digest = obs.digest()
    if obs.observation_id in ctx.seen_ids or digest in ctx.seen_digests:
        r.append("DUPLICATE: already received" + (" (same id)" if obs.observation_id in ctx.seen_ids else " (same content)"))
    ctx.seen_ids.add(obs.observation_id)
    ctx.seen_digests.add(digest)
    return Admission("REJECTED" if r else "ACCEPTED", r, obs.observation_id, target if not r else None, obs)


def context_from_site(site, context, *, mission_id: str, attempt_id: str, drones, policy: AdmissionPolicy | None = None,
                      transforms: dict | None = None) -> AdmissionContext:
    """From the TFG's declared site (POIs, operating perimeter) and operating context."""
    from mission_control.domain.geometry import INSIDE, point_location
    poly = site.operation_perimeter.polygon if getattr(site, "operation_perimeter", None) is not None else None
    return AdmissionContext(
        mission_id=mission_id, attempt_id=attempt_id, drones=frozenset(drones), site_frame=site.local_frame.frame_id,
        points={p.point_id: (p.x_m, p.y_m) for p in site.points if p.kind == "poi"}, transforms=transforms or {},
        inside_area=(lambda x, y: point_location((x, y), poly) == INSIDE) if poly else None,
        policy=policy or AdmissionPolicy())


def fixture(*, mission_id: str, attempt_id: str, drone_id: str, site, poi: str, now: datetime, color="red",
            offset_m=(0.0, 0.0), age_s=2.0, **override) -> dict:
    """A TEST FIXTURE observation at a declared POI (no camera saw anything); labelled as such."""
    p = site.point(poi)
    stamp = now - timedelta(seconds=age_s)
    obs = {"schema": SCHEMA, "observation_id": f"fx-{drone_id}-{poi}-{color}", "mission_id": mission_id,
           "attempt_id": attempt_id, "drone_id": drone_id, "stamp_utc": stamp.isoformat(), "stamp_source": "TEST_FIXTURE",
           "detection_type": "colored_card", "color": color, "confidence": 0.93,
           "position": {"x_m": p.x_m + offset_m[0], "y_m": p.y_m + offset_m[1], "z_m": 0.0,
                        "frame_id": site.local_frame.frame_id},
           "uncertainty_m": 0.15,
           "provenance": {"source_kind": "TEST_FIXTURE", "device": "multiagent.observation_contract.fixture",
                          "detector": "none (fixture)"},
           "valid_for_s": 30.0, "evidence": {"detector_score_kind": "UNSPECIFIED"}}
    obs.update(override)
    return obs
