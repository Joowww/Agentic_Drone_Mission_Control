"""Operating-area decision (spatial validation contract tfg.operating-area-decision/2), offline and not wired into
Hermes or J4.

The area is never invented: it comes only from a declared ``tfg.site/1`` (mission_control.domain.site.Site). The decision states
separately WHAT KIND of area it is and WHERE the mission lies:

  area_kind        ACCREDITED  site, perimeter, geo reference and orientation VERIFIED_DECLARED **and** a valid
                               registration (tools.operating_area_registry: provenance + hashes of the site and its
                               evidence) -- the only kind that can back a real operation
                   UNVERIFIED  measured or declared but not verified/registered
                   SYNTHETIC   site status SYNTHETIC
                   TEMPLATE    TEMPLATE_PENDING_MEASUREMENT or no polygon/geo reference/orientation
                   ABSENT      no site
  status           INSIDE_ACCREDITED_AREA | INSIDE_UNACCREDITED_AREA | ON_BOUNDARY_OF_DECLARED_AREA |
                   OUTSIDE_DECLARED_AREA | AMBIGUOUS_SPATIAL_REFERENCE | OPERATING_AREA_NOT_DECLARED
  points           per point INSIDE / BOUNDARY / OUTSIDE / BEYOND_MODEL (local linear model, MAX_RADIUS_M)

Blocking: OUTSIDE, ON_BOUNDARY (no margin is invented), AMBIGUOUS (coordinates beyond the linear model's radius cannot
be placed reliably) and air exclusions always block. ``require_accredited`` blocks everything short of
INSIDE_ACCREDITED_AREA with an explicit "scope not accredited". A synthetic site never authorizes a real operation.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from mission_control.domain.mission import MissionDefinition
from mission_control.domain.site import Site
from mission_control.domain.geometry import BOUNDARY, INSIDE, MAX_RADIUS_M, OUTSIDE, geo_to_local, point_location, segment_within

SCHEMA = "tfg.operating-area-decision/2"
VERIFIED = "VERIFIED_DECLARED"


def area_kind(site: Site | None, registration_ok: bool) -> str:
    if site is None:
        return "ABSENT"
    if (not site.operation_perimeter.polygon or site.geo_reference is None or site.geo_reference.latitude is None
            or site.geo_reference.longitude is None or site.local_frame.y_axis_bearing_deg is None
            or site.status == "TEMPLATE_PENDING_MEASUREMENT"):
        return "TEMPLATE"
    if site.status == "SYNTHETIC":
        return "SYNTHETIC"
    verified = (site.status == VERIFIED and site.operation_perimeter.verification == VERIFIED
                and site.geo_reference.verification == VERIFIED and site.local_frame.orientation_verification == VERIFIED)
    return "ACCREDITED" if verified and registration_ok else "UNVERIFIED"


def _decision(status, kind, blocked, reason, site, **extra):
    return {"schema": SCHEMA, "status": status, "area_kind": kind, "accredited": status == "INSIDE_ACCREDITED_AREA",
            "blocked": blocked, "site_id": getattr(site, "site_id", None), "site_status": getattr(site, "status", None),
            "reason": reason, "points": extra.get("points", []), "legs_outside": extra.get("legs_outside", []),
            "exclusions_crossed": extra.get("exclusions_crossed", []),
            "geometry": f"mission_control.domain.geometry (executor linear model, valid to {MAX_RADIUS_M:.0f} m)"}


def operating_area_decision(mission: MissionDefinition, site: Site | None, *, require_accredited: bool,
                            registry=None) -> dict:
    registration_ok = bool(site is not None and registry is not None and registry.verify(site)["valid"])
    kind = area_kind(site, registration_ok)
    if kind in ("ABSENT", "TEMPLATE"):
        missing = "no site given" if site is None else f"site {site.site_id} has no usable perimeter/geo reference/orientation"
        return _decision("OPERATING_AREA_NOT_DECLARED", kind, require_accredited,
                         f"scope not accredited: {missing}; the mission cannot be shown inside an authorized area", site)
    geo, bearing = site.geo_reference, site.local_frame.y_axis_bearing_deg
    polygon = [tuple(p) for p in site.operation_perimeter.polygon]
    pts = []
    if mission.route.home is not None:
        pts.append(("home", mission.route.home.latitude, mission.route.home.longitude))
    pts += [(w.waypoint_id, w.latitude, w.longitude) for w in mission.route.waypoints]
    local = [(n, geo_to_local(la, lo, origin_latitude=geo.latitude, origin_longitude=geo.longitude,
                              y_axis_bearing_deg=bearing)) for n, la, lo in pts]
    points = []
    for name, xy in local:
        where = "BEYOND_MODEL" if math.hypot(*xy) > MAX_RADIUS_M else point_location(xy, polygon)
        points.append({"point": name, "location": where, "local_m": [round(c, 2) for c in xy]})
    if any(p["location"] == "BEYOND_MODEL" for p in points):
        far = [p["point"] for p in points if p["location"] == "BEYOND_MODEL"]
        return _decision("AMBIGUOUS_SPATIAL_REFERENCE", kind, True,
                         f"points {far} lie beyond the {MAX_RADIUS_M:.0f} m local linear model of {site.site_id}: their "
                         "position relative to the declared area cannot be established", site, points=points)
    path = list(local)
    if mission.route.return_to_home and mission.route.home is not None:
        path.append(local[0])
    legs_outside = [f"{a[0]}->{b[0]}" for a, b in zip(path, path[1:]) if segment_within(a[1], b[1], polygon) == OUTSIDE]
    crossed = []
    for exclusion in site.exclusions:
        if "air" in exclusion.applies_to and exclusion.polygon:
            zone = [tuple(p) for p in exclusion.polygon]
            crossed += [{"exclusion": exclusion.zone_id, "kind": exclusion.kind, "leg": f"{a[0]}->{b[0]}"}
                        for a, b in zip(path, path[1:])
                        if segment_within(a[1], b[1], zone) != OUTSIDE or point_location(a[1], zone) == INSIDE]
    extra = {"points": points, "legs_outside": legs_outside, "exclusions_crossed": crossed}
    if any(p["location"] == OUTSIDE for p in points) or legs_outside or crossed:
        return _decision("OUTSIDE_DECLARED_AREA", kind, True,
                         f"outside the declared perimeter of {site.site_id}: points "
                         f"{[p['point'] for p in points if p['location'] == OUTSIDE]}, legs {legs_outside}, air exclusions "
                         f"{[c['exclusion'] for c in crossed]}", site, **extra)
    if any(p["location"] == BOUNDARY for p in points):
        return _decision("ON_BOUNDARY_OF_DECLARED_AREA", kind, True,
                         f"points {[p['point'] for p in points if p['location'] == BOUNDARY]} lie on the perimeter of "
                         f"{site.site_id}; no margin is assumed", site, **extra)
    if kind == "ACCREDITED":
        return _decision("INSIDE_ACCREDITED_AREA", kind, False, f"inside the registered, verified area {site.site_id}",
                         site, **extra)
    return _decision("INSIDE_UNACCREDITED_AREA", kind, require_accredited,
                     f"inside the declared perimeter of {site.site_id}, but the area is {kind}: scope not accredited",
                     site, **extra)


def from_multiagent(proposal: dict | None, error: str | None = None) -> dict:
    """Same vocabulary for the multi-agent path. Different capability: it requires DECLARED site points (the direct path
    accepts any point inside the perimeter) and the repository's multi-agent sites are all SYNTHETIC."""
    if error and "local linear model" in error:
        status = "AMBIGUOUS_SPATIAL_REFERENCE"
    elif proposal and any("COORDINATES_NOT_A_DECLARED_SITE_POINT" in r for r in proposal.get("reasons", [])):
        status = "OUTSIDE_DECLARED_AREA"
    elif proposal and proposal.get("status") == "PROPOSED_PENDING_AUTHORIZATION":
        status = "INSIDE_UNACCREDITED_AREA"
    else:
        status = "OPERATING_AREA_NOT_DECLARED"
    return {"schema": SCHEMA, "path": "multiagent", "status": status, "area_kind": "SYNTHETIC",
            "accredited": False, "blocked_for_real_operation": True, "capability": "declared site points only"}


def validate_mission_in_area(mission: MissionDefinition, site: Site | None, *, require_accredited: bool,
                             registry=None) -> dict:
    """validate_mission unchanged, plus the area decision. An area block can only make the result stricter."""
    from mission_control.safety.mission_validation import validate_mission
    result = dict(validate_mission(mission))
    area = operating_area_decision(mission, site, require_accredited=require_accredited, registry=registry)
    result["operating_area"] = area
    if area["blocked"]:
        result["execution_status"] = "BLOCKED"
        result["failure_reasons"] = [*(result.get("failure_reasons") or []), area["reason"]]
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Hermes direct validation plus operating-area decision (read-only)")
    parser.add_argument("--mission", type=Path, required=True)
    parser.add_argument("--site", type=Path)
    parser.add_argument("--require-accredited", action="store_true")
    args = parser.parse_args(argv)
    from tools.operating_area_registry import Registry
    mission = MissionDefinition.model_validate_json(args.mission.read_text(encoding="utf-8"))
    site = Site.model_validate_json(args.site.read_text(encoding="utf-8")) if args.site else None
    result = validate_mission_in_area(mission, site, require_accredited=args.require_accredited, registry=Registry())
    print(json.dumps({k: result[k] for k in ("mission_status", "execution_status", "failure_reasons", "operating_area")},
                     indent=1, default=str))
    return 0 if result["execution_status"] == "APPROVED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
