"""Operating-area decision for the DIRECT Hermes validation path (experimental, not wired into Hermes or J4).

Finding (2026-11-14): ``tools.hermes_mission_validation.validate_mission`` approves a waypoint 1 km away because it has
no notion of a site; only the multi-agent path checks the site. This module adds that check WITHOUT changing
validate_mission, the importer (D1/D2), the Hermes MCP server or J4:

* The area is never invented. It comes only from a declared ``tfg.site/1`` (models.site.Site): its operation_perimeter
  polygon, geo_reference and local_frame.y_axis_bearing_deg. Missing any of them -> OPERATING_AREA_NOT_DECLARED.
* Geometry reuses planning.site_geometry (the executor's linear model, point_location, segment_within).
* Accreditation is separate from containment: only a site whose status, perimeter, geo reference and orientation are
  all VERIFIED_DECLARED gives an ACCREDITED area. SYNTHETIC or pending sites still BLOCK a mission outside them, but
  "inside" them is not an accredited scope.
* ``require_accredited``: when the mission requires that guarantee, anything short of INSIDE_ACCREDITED_AREA blocks it
  with an explicit "scope not accredited" decision. Without it, the decision is still reported, never hidden.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from models.mission_definition import MissionDefinition
from models.site import Site
from planning.site_geometry import INSIDE, OUTSIDE, geo_to_local, point_location, segment_within

SCHEMA = "tfg.operating-area-decision/1"
VERIFIED = "VERIFIED_DECLARED"


def _declared(site: Site | None) -> str | None:
    if site is None:
        return "no site given"
    if not site.operation_perimeter.polygon:
        return f"site {site.site_id}: operation_perimeter has no polygon"
    geo = site.geo_reference
    if geo is None or geo.latitude is None or geo.longitude is None:
        return f"site {site.site_id}: no geo_reference for the local origin"
    if site.local_frame.y_axis_bearing_deg is None:
        return f"site {site.site_id}: local frame orientation (y_axis_bearing_deg) not measured"
    return None


def _accredited(site: Site) -> bool:
    return (site.status == VERIFIED and site.operation_perimeter.verification == VERIFIED
            and site.geo_reference.verification == VERIFIED and site.local_frame.orientation_verification == VERIFIED)


def operating_area_decision(mission: MissionDefinition, site: Site | None, *, require_accredited: bool) -> dict:
    missing = _declared(site)
    if missing is not None:
        return {"schema": SCHEMA, "status": "OPERATING_AREA_NOT_DECLARED", "accredited": False,
                "blocked": require_accredited, "site_id": getattr(site, "site_id", None),
                "reason": f"scope not accredited: {missing}; the mission cannot be shown inside an authorized area",
                "outside": [], "legs_outside": [], "exclusions_crossed": []}
    geo, bearing = site.geo_reference, site.local_frame.y_axis_bearing_deg
    polygon = [tuple(p) for p in site.operation_perimeter.polygon]
    local = lambda lat, lon: geo_to_local(lat, lon, origin_latitude=geo.latitude, origin_longitude=geo.longitude,  # noqa: E731
                                          y_axis_bearing_deg=bearing)
    points = []
    if mission.route.home is not None:
        points.append(("home", local(mission.route.home.latitude, mission.route.home.longitude)))
    points += [(w.waypoint_id, local(w.latitude, w.longitude)) for w in mission.route.waypoints]
    path = list(points)
    if mission.route.return_to_home and mission.route.home is not None:
        path.append(("home", points[0][1]))
    outside = [{"point": name, "local_m": [round(c, 2) for c in xy]} for name, xy in points
               if point_location(xy, polygon) == OUTSIDE]
    legs_outside = [f"{a[0]}->{b[0]}" for a, b in zip(path, path[1:]) if segment_within(a[1], b[1], polygon) == OUTSIDE]
    crossed = []
    for exclusion in site.exclusions:
        if "air" not in exclusion.applies_to or not exclusion.polygon:
            continue
        zone = [tuple(p) for p in exclusion.polygon]
        for a, b in zip(path, path[1:]):
            if segment_within(a[1], b[1], zone) != OUTSIDE or point_location(a[1], zone) == INSIDE:
                crossed.append({"exclusion": exclusion.zone_id, "kind": exclusion.kind, "leg": f"{a[0]}->{b[0]}"})
    accredited = _accredited(site)
    if outside or legs_outside or crossed:
        status, blocked = "OUTSIDE_DECLARED_AREA", True
        reason = (f"outside the declared operation perimeter of {site.site_id}: points {[o['point'] for o in outside]}, "
                  f"legs {legs_outside}, air exclusions {[c['exclusion'] for c in crossed]}")
    elif accredited:
        status, blocked, reason = "INSIDE_ACCREDITED_AREA", False, f"inside the verified perimeter of {site.site_id}"
    else:
        status, blocked = "INSIDE_UNACCREDITED_AREA", require_accredited
        reason = (f"inside the declared perimeter of {site.site_id}, but the site is {site.status} "
                  f"(perimeter {site.operation_perimeter.verification}): scope not accredited")
    return {"schema": SCHEMA, "status": status, "accredited": accredited and status == "INSIDE_ACCREDITED_AREA",
            "blocked": blocked, "site_id": site.site_id, "site_status": site.status, "reason": reason,
            "outside": outside, "legs_outside": legs_outside, "exclusions_crossed": crossed,
            "geometry": "planning.site_geometry (executor linear model, ENU_ROTATED local frame)"}


def validate_mission_in_area(mission: MissionDefinition, site: Site | None, *, require_accredited: bool) -> dict:
    """validate_mission unchanged, plus the area decision. An area block can only make the result stricter."""
    from tools.hermes_mission_validation import validate_mission
    result = dict(validate_mission(mission))
    area = operating_area_decision(mission, site, require_accredited=require_accredited)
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
    mission = MissionDefinition.model_validate_json(args.mission.read_text(encoding="utf-8"))
    site = Site.model_validate_json(args.site.read_text(encoding="utf-8")) if args.site else None
    result = validate_mission_in_area(mission, site, require_accredited=args.require_accredited)
    print(json.dumps({k: result[k] for k in ("mission_status", "execution_status", "failure_reasons", "operating_area")},
                     indent=1, default=str))
    return 0 if result["execution_status"] == "APPROVED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
