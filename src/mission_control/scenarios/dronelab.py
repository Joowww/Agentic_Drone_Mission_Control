"""DroneLab (UPC, Castelldefels): from corner readings to a two-drone mission inside the netted cage (offline).

    mission-control dronelab site    --readings readings.json --out dronelab.site.json
    mission-control dronelab site    --corner-a LAT,LON[,AMSL] --corner-b ... [--corner-c ... --corner-d ...]
                                     --source drone|satellite --net-height H [--lab-max-alt M] [--width W] --out FILE
    mission-control dronelab plans   --site dronelab.site.json --out DIR [--speed 2.0] [--alt 5]
    mission-control dronelab confirm --site dronelab.site.json --by "NAME" --i-confirm-the-measurements --out FILE
    mission-control dronelab rehome  --plan drone_1.plan --home LAT,LON[,AMSL] [--rotate-deg D] --out new.plan
    mission-control dronelab scenario --site dronelab.site.json --out DIR   (supervisor scenario on that site)

The site file (``tfg.site/1``) is the ONLY place where the cage's position and size live: the plans, their
geofences and ``plan-check`` all derive from it. Nothing here assumes a cage size. Published figures disagree
(33 x 72 x 15 m in the 2024 TFG "Control de múltiples drones en el DEE"; 80 x 40 x 15 m in the press), so the
corners must be measured.

Corners. Four corners A, B, C, D in order around the net, A -> B along a LONG side: position, orientation and size
are all measured. Two corners A, B (one long side) are still accepted, but then the width is a declared value
(``--width``) and the site says so. ``--readings`` takes a ``tfg.site-readings/1`` file (template in
``missions/sites/dronelab.readings.template.json``): the raw readings, kept as evidence, from which the site is
generated; it also carries the GPS quality of every reading (fix type, satellites, HDOP), which is checked.

  A (primary)   read the corners with the drone itself, disarmed (SafeFlight/QGroundControl position): ~1-2 m.
  B (backup)    mark them on a satellite map: ~2-5 m, recorded as a larger uncertainty.
  C (backup)    ``rehome``: move an existing plan onto the drone's real take-off point (no site file needed).

Height. ``--net-height`` is the physical net; ``--lab-max-alt`` is the laboratory's own limit, when it has one. The
site keeps the lower one as ``vertical_limits.max_altitude_m``; the safety MARGIN below it is not a property of the
site but of the checks (``plan-check --margin``, default 3 m).

Status. A generated site is MEASURED_UNVERIFIED: a reading is not a verification. Only ``confirm``, run by Joel after
checking the corners on the map, turns it into VERIFIED_DECLARED and records who and when. Nothing in this module
runs ``confirm`` on its own, and nothing is sent to any vehicle.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
from datetime import date
from pathlib import Path

from mission_control.domain.geometry import geo_to_local, local_to_geo
from mission_control.domain.site import Site

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "missions/sites/dronelab.template.site.json"
READINGS_SCHEMA = "tfg.site-readings/1"
UNCERTAINTY = {"drone": 2.0, "satellite": 5.0}
M_PER_DEG = 111_320.0
DRONES = ("drone_1", "drone_2")
NET_CLEARANCE_M = 3.0       # sectors, routes and take-off strip stay this far inside the measured net
PLAN_FENCE_MARGIN_M = 5.0    # supervisor .plan: geofence this far around each drone's route, cut to the cage
SECTOR_GAP_M = 2.0          # gap between the two drones' sectors (each geofence ends 1 m from the middle line)
GOOD_FIX = {"3D", "DGPS", "RTK_FLOAT", "RTK_FIXED"}
MIN_SATELLITES, MAX_HDOP = 8, 1.5


def _point(text):
    vals = [float(v) for v in text.split(",")]
    if len(vals) not in (2, 3):
        raise argparse.ArgumentTypeError("expected LAT,LON or LAT,LON,AMSL")
    return tuple(vals)


def _east_north(origin, lat, lon):
    return ((lon - origin[1]) * M_PER_DEG * math.cos(math.radians(origin[0])), (lat - origin[0]) * M_PER_DEG)


def _frame(a, b):
    east, north = _east_north(a, b[0], b[1])
    return math.degrees(math.atan2(east, north)) % 360


def _local(a, bearing, p):
    return geo_to_local(p[0], p[1], origin_latitude=a[0], origin_longitude=a[1], y_axis_bearing_deg=bearing)


def reading_quality(corners: list[dict]) -> list[str]:
    """GPS quality of each raw reading: a weak fix is reported, never silently accepted."""
    notes = []
    for c in corners:
        fix, sats, hdop = c.get("fix_type"), c.get("satellites"), c.get("hdop")
        bad = []
        if fix is not None and str(fix).upper() not in GOOD_FIX:
            bad.append(f"fix {fix}")
        if isinstance(sats, int) and sats < MIN_SATELLITES:
            bad.append(f"{sats} satélites")
        if isinstance(hdop, (int, float)) and hdop > MAX_HDOP:
            bad.append(f"HDOP {hdop}")
        missing = [k for k in ("fix_type", "satellites", "hdop") if c.get(k) is None]
        if bad:
            notes.append(f"esquina {c.get('id')}: lectura débil ({', '.join(bad)}); repetirla")
        if missing:
            notes.append(f"esquina {c.get('id')}: falta {', '.join(missing)} (calidad no comprobada)")
    return notes


def build_site(corners, *, source: str, net_height_m: float | None = None, lab_max_altitude_m: float | None = None,
               width_m: float | None = None, side: str = "right", measured_by: str | None = None,
               measured_on: str | None = None, method_note: str | None = None) -> tuple[dict, list[str]]:
    """tfg.site/1 from 2 or 4 corner readings. Local frame: origin at a corner, +y along the first long side,
    the cage on +x. Returns (site, notes); notes are problems a person must look at."""
    corners = [tuple(c) for c in corners]
    notes = []
    if len(corners) == 4:
        a, b, c, d = corners
        bearing = _frame(a, b)
        if sum(_local(a, bearing, p)[0] for p in (c, d)) < 0:   # cage on the left of A->B: start from B instead
            a, b, c, d = b, a, d, c
            bearing = _frame(a, b)
        local = {k: _local(a, bearing, p) for k, p in zip("ABCD", (a, b, c, d))}
        sides = {k + n: math.dist(local[k], local[n]) for k, n in zip("ABCD", "BCDA")}
        if min(sides["AB"], sides["CD"]) < max(sides["BC"], sides["DA"]):
            notes.append("A–B no es el lado largo: nombrar las esquinas empezando por un lado largo")
        for s1, s2 in (("AB", "CD"), ("BC", "DA")):
            if abs(sides[s1] - sides[s2]) > 2 * UNCERTAINTY[source]:
                notes.append(f"los lados opuestos {s1} y {s2} difieren {abs(sides[s1] - sides[s2]):.1f} m: "
                             "revisar las lecturas")
        diag = (math.dist(local["A"], local["C"]), math.dist(local["B"], local["D"]))
        if abs(diag[0] - diag[1]) > 2 * UNCERTAINTY[source]:
            notes.append(f"las diagonales difieren {abs(diag[0] - diag[1]):.1f} m: el recinto no sale rectangular")
        polygon = [[round(x, 2), round(y, 2)] for x, y in (local["A"], local["D"], local["C"], local["B"])]
        size = f"{(sides['BC'] + sides['DA']) / 2:.1f} x {(sides['AB'] + sides['CD']) / 2:.1f} m medidos"
        method = "four corners"
    elif len(corners) == 2:
        if width_m is None:
            raise ValueError("with two corners the width is not measured: give --width (or read all four corners)")
        a, b = corners if side == "right" else corners[::-1]
        bearing = _frame(a, b)
        length = math.dist((0.0, 0.0), _local(a, bearing, b))
        polygon = [[0.0, 0.0], [width_m, 0.0], [width_m, round(length, 2)], [0.0, round(length, 2)]]
        size = f"{width_m:g} m de anchura declarada x {length:.1f} m medidos"
        method = "two corners of one long side; width declared, not measured"
        notes.append(f"anchura de {width_m:g} m declarada, no medida: leer las cuatro esquinas")
    else:
        raise ValueError("give 2 or 4 corners")
    if net_height_m is None:
        notes.append("falta la altura de la red: el techo queda sin definir y plan-check no puede comprobarlo")
    ceilings = [v for v in (net_height_m, lab_max_altitude_m) if v is not None]
    unc = UNCERTAINTY[source]
    how = "posición del dron en cada esquina (SafeFlight/QGroundControl)" if source == "drone" else \
        "esquinas marcadas en un mapa por satélite"
    site = json.loads(TEMPLATE.read_text())
    site.update(name=f"DroneLab UPC Castelldefels (recinto con red, {size})", status="MEASURED_UNVERIFIED")
    site["provenance"] = {"kind": "MEASURED", "source": how, "measured_by": measured_by,
                          "measured_on": measured_on or date.today().isoformat(),
                          "method": method + (f"; {method_note}" if method_note else ""),
                          "notes": "; ".join(notes) or None}
    site["local_frame"].update(y_axis_bearing_deg=round(bearing, 3), orientation_verification="MEASURED_UNVERIFIED",
                               orientation_source=how)
    site["geo_reference"].update(latitude=a[0], longitude=a[1], source=how, uncertainty_m=unc,
                                 verification="MEASURED_UNVERIFIED")
    amsl = [p[2] for p in corners if len(p) == 3]
    site["vertical_reference"].update(origin_ground_amsl_m=round(sum(amsl) / len(amsl), 2) if amsl else None,
                                      vertical_datum=("as reported by the autopilot" if source == "drone" else "map terrain elevation (orthometric)")
                                      if amsl else None,
                                      terrain="DECLARED_FLAT", source=how if amsl else None,
                                      uncertainty_m=unc if amsl else None,
                                      verification="MEASURED_UNVERIFIED" if amsl else "PENDING_MEASUREMENT")
    site["vertical_limits"] = {"max_altitude_m": min(ceilings) if ceilings else None,
                               "reference": "above_site_origin_ground",
                               "source": ", ".join(f"{k} {v:g} m" for k, v in (("red", net_height_m),
                                                                                ("límite del laboratorio", lab_max_altitude_m))
                                                   if v is not None) or None}
    site["operation_perimeter"].update(polygon=polygon, verification="MEASURED_UNVERIFIED", uncertainty_m=unc,
                                       description=f"red del recinto ({size})")
    # drones only: the rover is not part of the DroneLab scope, so the site declares no rover area at all
    site["exclusions"], site["rover_start_zones"], site["rover_drivable_area"] = [], [], None
    lay = layout(site)
    site["takeoff_landing_zones"] = [{"zone_id": "PAD_1", "polygon": lay["pad"], "verification": "MEASURED_UNVERIFIED",
                                      "uncertainty_m": unc,
                                      "description": "franja de despegue propuesta junto al lado corto de A: confirmar en el laboratorio"}]
    pts = {"ORIGIN": (0.0, 0.0), "TAKEOFF_A": lay["takeoff"]["drone_1"], "TAKEOFF_B": lay["takeoff"]["drone_2"]}
    site["points"] = [dict(p, x_m=pts[p["point_id"]][0], y_m=pts[p["point_id"]][1], verification="MEASURED_UNVERIFIED",
                           uncertainty_m=unc) for p in site["points"] if p["point_id"] in pts]
    Site.model_validate(site)
    return site, notes


def layout(site: dict) -> dict:
    """Sectors, take-off points, routes and the take-off strip, all derived from the site's measured perimeter.

    Uses the axis-aligned rectangle inside the perimeter (the inner sides of the four corners), split in two along
    the long axis: each drone gets one half, its own geofence, and a rectangular route 3 m inside its half."""
    poly = site["operation_perimeter"]["polygon"]
    if not poly or len(poly) != 4:
        raise ValueError("the site needs a four-vertex operation perimeter (measure the corners first)")
    xs, ys = sorted(p[0] for p in poly), sorted(p[1] for p in poly)
    x0, x1, y0, y1 = xs[1] + NET_CLEARANCE_M, xs[2] - NET_CLEARANCE_M, ys[1] + NET_CLEARANCE_M, ys[2] - NET_CLEARANCE_M
    mid = (x0 + x1) / 2
    halves = {"drone_1": (x0, mid - SECTOR_GAP_M / 2), "drone_2": (mid + SECTOR_GAP_M / 2, x1)}
    if min(b - a for a, b in halves.values()) < 2 * NET_CLEARANCE_M + 1 or y1 - y0 < 4 * NET_CLEARANCE_M:
        raise ValueError("the measured cage is too small for two sectors with their margins")
    r = lambda v: round(v, 2)  # noqa: E731
    sectors, takeoff, routes = {}, {}, {}
    ry0, ry1 = y0 + (y1 - y0) * 0.25, y0 + (y1 - y0) * 0.75
    for drone, (a, b) in halves.items():
        sectors[drone] = [[r(a), r(y0)], [r(b), r(y0)], [r(b), r(y1)], [r(a), r(y1)]]
        takeoff[drone] = (r((a + b) / 2), r(y0 + 3.0))
        ra, rb = a + NET_CLEARANCE_M, b - NET_CLEARANCE_M
        routes[drone] = [(r(ra), r(ry0)), (r(ra), r(ry1)), (r(rb), r(ry1)), (r(rb), r(ry0))]
    pad = [[r(x0), r(y0)], [r(x1), r(y0)], [r(x1), r(y0 + 7.0)], [r(x0), r(y0 + 7.0)]]
    return {"sectors": sectors, "takeoff": takeoff, "routes": routes, "pad": pad}


def _geo(site, x, y):
    return local_to_geo(x, y, origin_latitude=site["geo_reference"]["latitude"],
                        origin_longitude=site["geo_reference"]["longitude"],
                        y_axis_bearing_deg=site["local_frame"]["y_axis_bearing_deg"])


def _item(seq, command, frame, params):
    return {"type": "SimpleItem", "autoContinue": True, "command": command, "doJumpId": seq, "frame": frame,
            "params": params}


def build_plan(site: dict, drone: str, *, speed_mps: float = 2.0, alt_m: float = 5.0) -> dict:
    lay = layout(site)
    hx, hy = lay["takeoff"][drone]
    hlat, hlon = _geo(site, hx, hy)
    amsl = site["vertical_reference"]["origin_ground_amsl_m"]
    r = lambda v: round(v, 8)  # noqa: E731
    items = [_item(1, 22, 3, [0, 0, 0, None, r(hlat), r(hlon), alt_m]),
             _item(2, 178, 2, [1, speed_mps, -1, 0, 0, 0, 0])]
    for x, y in lay["routes"][drone]:
        lat, lon = _geo(site, x, y)
        items.append(_item(len(items) + 1, 16, 3, [0, 0, 0, None, r(lat), r(lon), alt_m]))
    items.append(_item(len(items) + 1, 21, 3, [0, 0, 0, None, r(hlat), r(hlon), 0]))
    fence = [[r(a) for a in _geo(site, x, y)] for x, y in lay["sectors"][drone]]
    return {"fileType": "Plan", "version": 1, "groundStation": "QGroundControl",
            "mission": {"version": 2, "firmwareType": 3, "vehicleType": 2, "cruiseSpeed": speed_mps,
                        "hoverSpeed": speed_mps, "plannedHomePosition": [r(hlat), r(hlon), amsl if amsl is not None else 0],
                        "items": items},
            "geoFence": {"version": 2, "circles": [], "polygons": [{"inclusion": True, "version": 1, "polygon": fence}]},
            "rallyPoints": {"version": 2, "points": []}}


def confirm(site: dict, *, by: str, site_bytes: bytes, on: str | None = None) -> dict:
    """MEASURED_UNVERIFIED -> VERIFIED_DECLARED: a person declares that the measured site is right.

    Refused when the site is not a complete measured site. Records who, when and the SHA-256 of the exact file that
    was checked; every MEASURED_UNVERIFIED field becomes VERIFIED_DECLARED (PENDING_MEASUREMENT ones stay)."""
    s = Site.model_validate(site)
    if s.status != "MEASURED_UNVERIFIED":
        raise ValueError(f"only a MEASURED_UNVERIFIED site can be confirmed (this one is {s.status})")
    missing = [k for k, v in {"geo_reference": s.geo_reference and s.geo_reference.latitude,
                              "orientation": s.local_frame.y_axis_bearing_deg,
                              "ceiling": s.vertical_limits.max_altitude_m,
                              "perimeter": s.operation_perimeter.polygon}.items() if v is None]
    if missing:
        raise ValueError(f"incomplete site, nothing to confirm: {', '.join(missing)}")
    if not by.strip():
        raise ValueError("--by must name the person who confirms")
    out = copy.deepcopy(site)

    def promote(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("verification", "orientation_verification") and v == "MEASURED_UNVERIFIED":
                    node[k] = "VERIFIED_DECLARED"
                else:
                    promote(v)
        elif isinstance(node, list):
            for v in node:
                promote(v)
    promote(out)
    out["status"] = "VERIFIED_DECLARED"
    out["version"] = site["version"] + 1
    out["provenance"].update(declared_by=by.strip(), declared_on=on or date.today().isoformat(),
                             declared_from_sha256=hashlib.sha256(site_bytes).hexdigest())
    Site.model_validate(out)
    return out


def rehome(plan: dict, home, *, rotate_deg: float = 0.0) -> dict:
    """Same mission, moved so that its planned home is ``home`` (and rotated about it). Offsets are kept in metres."""
    out = copy.deepcopy(plan)
    old = plan["mission"]["plannedHomePosition"]
    t = math.radians(rotate_deg)

    def move(lat, lon):
        e, n = _east_north(old, lat, lon)
        e, n = e * math.cos(t) + n * math.sin(t), -e * math.sin(t) + n * math.cos(t)   # clockwise rotation
        return round(home[0] + n / M_PER_DEG, 8), round(home[1] + e / (M_PER_DEG * math.cos(math.radians(home[0]))), 8)

    m = out["mission"]
    m["plannedHomePosition"] = [home[0], home[1], home[2] if len(home) == 3 else old[2]]
    for it in m["items"]:
        p = it.get("params") or []
        if len(p) == 7 and isinstance(p[4], (int, float)) and isinstance(p[5], (int, float)) and (p[4] or p[5]):
            p[4], p[5] = move(p[4], p[5])
    for poly in (out.get("geoFence") or {}).get("polygons") or []:
        poly["polygon"] = [list(move(lat, lon)) for lat, lon in poly["polygon"]]
    for c in (out.get("geoFence") or {}).get("circles") or []:
        c["circle"]["center"] = list(move(*c["circle"]["center"]))
    return out


FLEET_PATH = "multiagent/fixtures/swarm_fleet_v1.json"
SUPERVISOR_DRONES = {"drone_1": "drone_01", "drone_2": "drone_02"}


def _rel(path: Path) -> str:
    path = path.resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def supervisor_scenario(site: dict, out_dir: Path, *, alt_m: float = 5.0) -> dict[str, dict]:
    """Site with survey points, operating context and supervisor scenario for a two-drone DroneLab mission.

    The survey points are the corners of each drone's route from ``layout`` (four per half), so the supervisor's
    sector split (by x) gives each drone its own half. The site keeps its status: on a MEASURED_UNVERIFIED site
    ``plan-check`` keeps warning, and nothing here makes it fit for a real flight. Drone profiles and the
    separation policy are the SITL defaults (SYNTHETIC), not the laboratory's rules."""
    lay = layout(site)
    ceiling = site["vertical_limits"]["max_altitude_m"]
    if ceiling is not None and alt_m > ceiling - NET_CLEARANCE_M:
        raise ValueError(f"altitude {alt_m} m is above the net ceiling {ceiling} m minus the {NET_CLEARANCE_M} m margin")
    status = site["status"]
    unc = site["geo_reference"].get("uncertainty_m")
    out = copy.deepcopy(site)
    ids = {"drone_1": "TAKEOFF_A", "drone_2": "TAKEOFF_B"}
    points = [p for p in out["points"] if p["kind"] != "poi"]
    have = {p["point_id"] for p in points}
    for drone, tid in ids.items():
        if tid not in have:
            raise ValueError(f"the site has no {tid} take-off point (regenerate it with dronelab site)")
    survey = []
    for drone, tag in (("drone_1", "L"), ("drone_2", "R")):
        for i, (x, y) in enumerate(lay["routes"][drone], 1):
            pid = f"POI_{tag}{i}"
            survey.append(pid)
            points.append({"point_id": pid, "kind": "poi", "x_m": x, "y_m": y, "verification": status,
                           "uncertainty_m": unc, "description": f"route corner {i} of the {drone} half (layout)"})
    out["points"] = points
    site_path, ctx_path, sc_path = out_dir / "dronelab_supervisor.site.json", out_dir / "dronelab.context.json", \
        out_dir / "dronelab.scenario.json"
    profile = dict(battery_percent=100.0, consumption_percent_per_minute=1.0, cruise_speed_kmh=7.2,
                   max_wind_kmh=20.0, survey_speed_kmh=7.2, sensors=["rgb"], provenance="SYNTHETIC")
    context = {
        "schema": "tfg.multiagent.operating-context/1", "context_id": f"dronelab_{status.lower()}",
        "provenance": "SYNTHETIC", "site_path": _rel(site_path), "fleet_path": FLEET_PATH,
        "drones": [{"vehicle_id": SUPERVISOR_DRONES[d], "takeoff_point": ids[d], **profile} for d in ids],
        "rovers": [], "altitude_m": alt_m, "requested_speed_kmh": 7.2, "minimum_battery_reserve_percent": 30.0,
        "planning_margin_m": 0.5, "wind_speed_kmh": 0.0, "coordinate_match_tolerance_m": 0.05,
        "separation_policy": {"min_separation_m": 5.0, "position_uncertainty_m": 1.5, "vehicle_extent_m": 0.5,
                              "timing_uncertainty_s": 3.0, "timing_uncertainty_fraction": 0.2,
                              "takeoff_climb_s": 10.0, "landing_s": 15.0, "start_delay_step_s": 5.0,
                              "max_start_delay_s": 300.0, "max_mission_duration_s": 900.0,
                              "provenance": "SYNTHETIC"},
        "export_policy": "FLEET_PROFILE_REQUIRED", "plan_geofence_margin_m": PLAN_FENCE_MARGIN_M}
    scenario = {
        "schema": "tfg.multiagent.supervisor-scenario/1", "scenario_id": f"dronelab_{status.lower()}",
        "provenance": status,
        "description": (f"Two drones inside the DroneLab net, one half each. Site status {status}: "
                        + ("planning only, NOT fit for a real flight until the corners are read with the drone and "
                           "Joel confirms them. " if status != "VERIFIED_DECLARED" else "")
                        + "Drone profiles, speeds and separation are SITL defaults, not the laboratory's rules."),
        "context_path": _rel(ctx_path), "evidence_path": "multiagent/fixtures/supervisor/capability_evidence.json",
        "parcel": {"parcel_id": "DRONELAB_NET", "aerial_survey_points": survey, "ground_visit_points": []},
        "availability_overrides": {}}
    return {site_path.name: out, ctx_path.name: context, sc_path.name: scenario}


def site_from_readings(doc: dict) -> tuple[dict, list[str]]:
    if doc.get("schema") != READINGS_SCHEMA:
        raise ValueError(f"expected a {READINGS_SCHEMA} file")
    corners = doc.get("corners") or []
    if [c.get("id") for c in corners] not in (["A", "B"], ["A", "B", "C", "D"]):
        raise ValueError("corners must be A, B (one long side) or A, B, C, D in order around the net")
    if any(c.get(k) is None for c in corners for k in ("latitude", "longitude")):
        raise ValueError("every corner needs latitude and longitude (fill the template; never invent a value)")
    pts = [(c["latitude"], c["longitude"]) + ((c["amsl_m"],) if c.get("amsl_m") is not None else ()) for c in corners]
    site, notes = build_site(pts, source=doc.get("source") or "drone", net_height_m=doc.get("net_height_m"),
                             lab_max_altitude_m=doc.get("lab_max_altitude_m"), width_m=doc.get("declared_width_m"),
                             measured_by=doc.get("measured_by"), measured_on=doc.get("measured_on"),
                             method_note=f"readings with {doc.get('instrument') or 'unknown instrument'}")
    quality = reading_quality(corners)
    if quality:
        site["provenance"]["notes"] = "; ".join(filter(None, [site["provenance"]["notes"], *quality]))
    return site, notes + quality


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mission-control dronelab", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("site", help="site file from a readings file or from 2/4 corner readings")
    s.add_argument("--readings", type=Path, help=f"{READINGS_SCHEMA} file with the raw readings (preferred)")
    for k in "abcd":
        s.add_argument(f"--corner-{k}", type=_point)
    s.add_argument("--source", choices=sorted(UNCERTAINTY), default="drone")
    s.add_argument("--net-height", type=float, help="height of the net, metres")
    s.add_argument("--lab-max-alt", type=float, help="the laboratory's own altitude limit, if any")
    s.add_argument("--width", type=float, help="only with two corners: declared (not measured) width")
    s.add_argument("--side", choices=("right", "left"), default="right", help="only with two corners")
    s.add_argument("--measured-by")
    s.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("plans", help="two-drone mission inside the cage, one geofence per drone")
    p.add_argument("--site", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--speed", type=float, default=2.0)
    p.add_argument("--alt", type=float, default=5.0)
    c = sub.add_parser("confirm", help="declare a measured site correct (VERIFIED_DECLARED); run by Joel only")
    c.add_argument("--site", type=Path, required=True)
    c.add_argument("--by", required=True, help="name of the person who checked the corners")
    c.add_argument("--i-confirm-the-measurements", action="store_true", dest="confirmed")
    c.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("rehome", help="backup C: move a plan onto the real take-off point")
    r.add_argument("--plan", type=Path, required=True)
    r.add_argument("--home", type=_point, required=True)
    r.add_argument("--rotate-deg", type=float, default=0.0)
    r.add_argument("--out", type=Path, required=True)
    sc = sub.add_parser("scenario", help="supervisor scenario (site + context + scenario) on a site file")
    sc.add_argument("--site", type=Path, required=True)
    sc.add_argument("--out", type=Path, required=True)
    sc.add_argument("--alt", type=float, default=5.0)
    a = ap.parse_args(argv)
    if a.cmd == "site":
        if a.readings:
            site, notes = site_from_readings(json.loads(a.readings.read_text()))
        else:
            corners = [v for v in (a.corner_a, a.corner_b, a.corner_c, a.corner_d) if v is not None]
            site, notes = build_site(corners, source=a.source, net_height_m=a.net_height, lab_max_altitude_m=a.lab_max_alt,
                                     width_m=a.width, side=a.side, measured_by=a.measured_by)
        a.out.write_text(json.dumps(site, indent=2, ensure_ascii=False) + "\n")
        print(f"{a.out}: {site['name']}; eje largo a {site['local_frame']['y_axis_bearing_deg']:.1f}° del norte; "
              f"estado {site['status']}" + "".join(f"\nAVISO: {n}" for n in notes))
        return 3 if notes else 0
    if a.cmd == "plans":
        site = json.loads(a.site.read_text())
        a.out.mkdir(parents=True, exist_ok=True)
        for drone in DRONES:
            path = a.out / f"{drone}.plan"
            path.write_text(json.dumps(build_plan(site, drone, speed_mps=a.speed, alt_m=a.alt), indent=2) + "\n")
            print(path)
        print(f"comprobar: mission-control plan-check {a.out}/drone_1.plan {a.out}/drone_2.plan --site {a.site}")
        return 0
    if a.cmd == "confirm":
        if not a.confirmed:
            print("confirm needs --i-confirm-the-measurements: it declares that the corners and the height are right")
            return 2
        raw = a.site.read_bytes()
        out = confirm(json.loads(raw), by=a.by, site_bytes=raw)
        a.out.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
        print(f"{a.out}: VERIFIED_DECLARED por {out['provenance']['declared_by']} el {out['provenance']['declared_on']}")
        return 0
    if a.cmd == "scenario":
        a.out.mkdir(parents=True, exist_ok=True)
        files = supervisor_scenario(json.loads(a.site.read_text()), a.out, alt_m=a.alt)
        for name, doc in files.items():
            (a.out / name).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
            print(a.out / name)
        print(f"planificar: mission-control supervisor plan --scenario {a.out}/dronelab.scenario.json --out DIR "
              f"--text \"...\"")
        return 0
    a.out.write_text(json.dumps(rehome(json.loads(a.plan.read_text()), a.home, rotate_deg=a.rotate_deg), indent=2) + "\n")
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
