"""Is a set of QGroundControl ``.plan`` files fit to be flown together by REAL drones? (offline, read-only)

    mission-control plan-check drone_1.plan drone_2.plan [--site site.json] [--cage 33x72x15] [--json]

The SITL runs prove that the autopilots execute our plans; they do not prove that the same files are fit for a
real swarm. This check looks at what changes when the vehicles are real and share an airspace:

  per plan   QGC format, ArduCopter, home present, TAKEOFF first and LAND/RTL last, relative altitudes above the
             minimum, a speed command, and whether the plan carries a geofence;
  location   a plan georeferenced at the SITL default site (CMAC, Canberra) is not a plan for the DroneLab;
  site       with a measured ``tfg.site/1``: home inside a take-off zone, every point inside the perimeter with a
             margin, outside every air exclusion and under the ceiling (a template site is NOT_CHECKABLE);
  cage       with only the cage size (L x W x H): does the swarm's footprint fit, in some orientation, with the
             margin? This is a dimension check, never a containment proof;
  swarm      distinct homes far enough apart, minimum horizontal distance between the planned routes (spatial
             only: routes closer than the threshold must not be flown at the same time), and one altitude
             reference for all vehicles.

Every result is a named check (PASS / FAIL / WARN / NOT_CHECKABLE / REQUIRES_SEQUENCING), never a single "safe"
flag. Thresholds are explicit arguments; their defaults are proposals until DroneLab confirms them. Nothing is
sent to any vehicle.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from pathlib import Path

from mission_control.domain.geometry import INSIDE, point_location, segment_clearance, segment_distance, segment_within

M_PER_DEG = 111_320.0
NAV_WAYPOINT, NAV_RTL, NAV_LAND, NAV_TAKEOFF, DO_CHANGE_SPEED = 16, 20, 21, 22, 178
NAV_POSITION = {16, 17, 18, 19, 82}
FRAME_RELATIVE = {3, 6}
SITL_DEFAULT = (-35.363262, 149.165237)   # ArduPilot SITL default home (CMAC, Canberra)
DEFAULTS = {"min_flight_alt_m": 1.0,       # SafeFlight MIN_FLIGHT_ALT_M
            "margin_m": 3.0, "min_home_separation_m": 5.0, "min_route_separation_m": 5.0,
            "home_amsl_tolerance_m": 1.0}


def _check(scope, check, status, detail):
    return {"scope": scope, "check": check, "status": status, "detail": detail}


def _local(origin, lat, lon):
    """East/north metres from ``origin`` (the linear model the rest of the project uses within 1 km)."""
    return ((lon - origin[1]) * M_PER_DEG * math.cos(math.radians(origin[0])), (lat - origin[0]) * M_PER_DEG)


def read_plan(path: Path) -> dict:
    doc = json.loads(Path(path).read_bytes())
    mission = doc.get("mission") or {}
    home = mission.get("plannedHomePosition")
    items = [i for i in mission.get("items") or [] if i.get("type") == "SimpleItem"]
    return {"name": Path(path).name, "doc": doc, "mission": mission, "home": home, "items": items,
            "fence": doc.get("geoFence") or {}}


def route(plan) -> list[tuple[float, float, float]]:
    """(lat, lon, relative alt) of every positioned item, home first; TAKEOFF/LAND without position = in place."""
    home = plan["home"]
    pts = [(home[0], home[1], 0.0)]
    for it in plan["items"]:
        p = it.get("params") or [None] * 7
        lat, lon, alt = p[4], p[5], p[6]
        if it.get("command") in NAV_POSITION | {NAV_TAKEOFF, NAV_LAND}:
            if not lat and not lon:
                lat, lon = pts[-1][0], pts[-1][1]
            pts.append((lat, lon, 0.0 if it.get("command") == NAV_LAND else float(alt or 0.0)))
        elif it.get("command") == NAV_RTL:
            pts.append((home[0], home[1], 0.0))
    return pts


def check_plan(plan, cfg) -> list[dict]:
    n, out, m = plan["name"], [], plan["mission"]
    doc = plan["doc"]
    out.append(_check(n, "formato QGroundControl", "PASS" if doc.get("fileType") == "Plan" and m.get("items") else "FAIL",
                      f"fileType={doc.get('fileType')!r}, {len(m.get('items') or [])} ítems"))
    out.append(_check(n, "autopiloto ArduPilot multirrotor",
                      "PASS" if m.get("firmwareType") == 3 and m.get("vehicleType") in (2, 13, 14, 15) else "FAIL",
                      f"firmwareType={m.get('firmwareType')}, vehicleType={m.get('vehicleType')}"))
    home = plan["home"]
    ok_home = isinstance(home, list) and len(home) >= 3 and not (home[0] == 0 and home[1] == 0)
    out.append(_check(n, "home declarado", "PASS" if ok_home else "FAIL", f"plannedHomePosition={home}"))
    if not ok_home:
        return out
    nav = [i for i in plan["items"] if i.get("command", 999) < 100]
    out.append(_check(n, "empieza con TAKEOFF", "PASS" if nav and nav[0].get("command") == NAV_TAKEOFF else "FAIL",
                      "en AUTO un multirrotor en tierra solo despega con un TAKEOFF"))
    out.append(_check(n, "termina con LAND o RTL",
                      "PASS" if nav and nav[-1].get("command") in (NAV_LAND, NAV_RTL) else "FAIL",
                      "si no, el dron queda en vuelo al terminar la misión"))
    frames = {i.get("frame") for i in nav if i.get("command") in NAV_POSITION | {NAV_TAKEOFF}}
    out.append(_check(n, "altitudes relativas al home", "PASS" if frames <= FRAME_RELATIVE else "WARN",
                      f"frames {sorted(frames)}; con varios drones, una referencia relativa común evita depender "
                      "del AMSL de cada home"))
    alts = [float((i.get("params") or [0] * 7)[6] or 0) for i in nav if i.get("command") in NAV_POSITION | {NAV_TAKEOFF}]
    low = [a for a in alts if a < cfg["min_flight_alt_m"]]
    out.append(_check(n, f"altitud de vuelo ≥ {cfg['min_flight_alt_m']} m", "FAIL" if low else "PASS",
                      f"altitudes {sorted(set(alts))} m"))
    speeds = [(i.get("params") or [0, 0])[1] for i in plan["items"] if i.get("command") == DO_CHANGE_SPEED]
    out.append(_check(n, "velocidad fijada en la misión", "PASS" if speeds else "WARN",
                      f"DO_CHANGE_SPEED {speeds} m/s; cruiseSpeed del fichero {m.get('cruiseSpeed')} m/s (QGC solo lo "
                      "usa para estimar tiempos)" if speeds else "sin DO_CHANGE_SPEED: vuela a WPNAV_SPEED del autopiloto"))
    fence = plan["fence"]
    nf = len(fence.get("polygons") or []) + len(fence.get("circles") or [])
    out.append(_check(n, "geovalla en el .plan", "PASS" if nf else "WARN",
                      f"{nf} geovallas" if nf else "sin geovalla: la contención depende de los parámetros FENCE_* del "
                      "autopiloto y de la red del recinto; deben comprobarse en el dron antes del vuelo"))
    d = math.hypot(*_local(SITL_DEFAULT, home[0], home[1]))
    out.append(_check(n, "georreferenciado fuera del emplazamiento por defecto de SITL",
                      "FAIL" if d < 2000 else "PASS",
                      f"home a {d:.0f} m de CMAC (Canberra), la ubicación por defecto de ArduPilot SITL: hay que "
                      "regenerar el plan sobre el emplazamiento medido" if d < 2000 else f"home ({home[0]:.6f}, {home[1]:.6f})"))
    return out


def check_site(plans, site: dict, cfg) -> list[dict]:
    from mission_control.domain.geometry import geo_to_local
    from mission_control.domain.site import Site
    s = Site.model_validate(site)
    missing = [k for k, v in {"geo_reference.latitude": s.geo_reference and s.geo_reference.latitude,
                              "geo_reference.longitude": s.geo_reference and s.geo_reference.longitude,
                              "local_frame.y_axis_bearing_deg": s.local_frame.y_axis_bearing_deg,
                              "vertical_limits.max_altitude_m": s.vertical_limits.max_altitude_m,
                              "operation_perimeter.polygon": s.operation_perimeter.polygon}.items() if v is None]
    if missing:
        return [_check(s.site_id, "emplazamiento medido", "NOT_CHECKABLE",
                       f"estado {s.status}; faltan {', '.join(missing)}")]
    declared = s.status == "VERIFIED_DECLARED" and bool(s.provenance.declared_by and s.provenance.declared_on)
    out = [_check(s.site_id, "emplazamiento medido", "PASS" if declared else
                  "FAIL" if s.status == "VERIFIED_DECLARED" else "WARN",
                  f"estado {s.status}" + (f", confirmado por {s.provenance.declared_by} el {s.provenance.declared_on}"
                                          if declared else ", sin constancia de quién lo confirmó"
                                          if s.status == "VERIFIED_DECLARED" else ""))]
    ref = dict(origin_latitude=s.geo_reference.latitude, origin_longitude=s.geo_reference.longitude,
               y_axis_bearing_deg=s.local_frame.y_axis_bearing_deg)
    perim, ceiling = s.operation_perimeter.polygon, s.vertical_limits.max_altitude_m
    pads = [z.polygon for z in s.takeoff_landing_zones if z.polygon]
    air_ex = [z for z in s.exclusions if "air" in z.applies_to and z.polygon]
    for p in plans:
        pts = [(geo_to_local(lat, lon, **ref), alt) for lat, lon, alt in route(p)]
        home = pts[0][0]
        out.append(_check(p["name"], "home dentro de una zona de despegue",
                          "PASS" if any(point_location(home, z) == INSIDE for z in pads) else "FAIL" if pads else "NOT_CHECKABLE",
                          f"home local ({home[0]:.1f}, {home[1]:.1f}) m"))
        legs = list(zip(pts, pts[1:]))
        inside = all(segment_within(a[0], b[0], perim) == INSIDE for a, b in legs)
        edge = min(segment_distance(a[0], b[0], c, d) for a, b in legs
                   for c, d in zip(perim, perim[1:] + perim[:1])) if legs else float("inf")
        out.append(_check(p["name"], f"ruta dentro del perímetro con margen {cfg['margin_m']} m",
                          "PASS" if inside and edge >= cfg["margin_m"] else "FAIL",
                          f"distancia mínima al borde {edge:.2f} m"))
        for z in air_ex:
            clear = min((segment_clearance(a[0], b[0], z.polygon) for a, b in legs), default=float("inf"))
            out.append(_check(p["name"], f"fuera de la exclusión {z.zone_id}",
                              "PASS" if clear >= cfg["margin_m"] else "FAIL", f"holgura {clear:.2f} m"))
        top = max(a for _, a in pts)
        out.append(_check(p["name"], f"bajo el techo de {ceiling} m con margen",
                          "PASS" if top <= ceiling - cfg["margin_m"] else "FAIL", f"altura máxima {top} m"))
    return out


def check_cage(plans, cage: tuple[float, float, float], cfg) -> list[dict]:
    """Footprint of the whole swarm against an L x W x H cage, best orientation of a rectangle (dimension only)."""
    origin = plans[0]["home"]
    pts = [_local(origin, lat, lon) for p in plans for lat, lon, _ in route(p)]
    top = max(a for p in plans for *_, a in route(p))
    best = None
    for deg in range(0, 180):
        t = math.radians(deg)
        xs = [x * math.cos(t) + y * math.sin(t) for x, y in pts]
        ys = [-x * math.sin(t) + y * math.cos(t) for x, y in pts]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        slack = min(cage[0] - w, cage[1] - h)
        if best is None or slack > best[0]:
            best = (slack, deg, w, h)
    slack, deg, w, h = best
    m = cfg["margin_m"]
    return [_check("enjambre", f"huella cabe en el recinto {cage[0]:g}×{cage[1]:g} m con margen {m} m",
                   "PASS" if slack >= 2 * m else "FAIL",
                   f"huella {w:.1f}×{h:.1f} m (mejor orientación {deg}°); holgura por lado {slack / 2:.1f} m. Solo "
                   "dimensiones: la posición real se comprueba con el emplazamiento medido"),
            _check("enjambre", f"altura bajo {cage[2]:g} m con margen {m} m",
                   "PASS" if top <= cage[2] - m else "FAIL", f"altura máxima planificada {top} m")]


MAX_SAFEFLIGHT_DRONES = 6   # the ground station shows at most six drones; planning and SITL have no such limit


def check_swarm(plans, cfg) -> list[dict]:
    out = []
    if len(plans) < 2:
        return [_check("enjambre", "comprobaciones de enjambre", "NOT_CHECKABLE", "hace falta más de un plan")]
    out.append(_check("enjambre", f"como máximo {MAX_SAFEFLIGHT_DRONES} drones (límite de SafeFlight)",
                      "PASS" if len(plans) <= MAX_SAFEFLIGHT_DRONES else "FAIL", f"{len(plans)} planes de dron"))
    origin = plans[0]["home"]
    for a, b in itertools.combinations(plans, 2):
        pair = f"{a['name']} ↔ {b['name']}"
        d = math.dist(_local(origin, *a["home"][:2]), _local(origin, *b["home"][:2]))
        out.append(_check(pair, f"homes separados ≥ {cfg['min_home_separation_m']} m",
                          "PASS" if d >= cfg["min_home_separation_m"] else "FAIL", f"{d:.2f} m entre puntos de despegue"))
        ra = [_local(origin, lat, lon) for lat, lon, _ in route(a)]
        rb = [_local(origin, lat, lon) for lat, lon, _ in route(b)]
        md = min(segment_distance(p, q, r, s) for p, q in zip(ra, ra[1:]) for r, s in zip(rb, rb[1:]))
        out.append(_check(pair, f"rutas separadas ≥ {cfg['min_route_separation_m']} m (solo espacial)",
                          "PASS" if md >= cfg["min_route_separation_m"] else "REQUIRES_SEQUENCING",
                          f"distancia mínima entre rutas {md:.2f} m" + ("" if md >= cfg["min_route_separation_m"] else
                          ": no pueden volar a la vez sin una separación temporal o de altura demostrada")))
        dz = abs(a["home"][2] - b["home"][2])
        out.append(_check(pair, "misma referencia de altura", "PASS" if dz <= cfg["home_amsl_tolerance_m"] else "WARN",
                          f"diferencia de AMSL entre homes {dz:.2f} m"))
    return out


def verdict(checks) -> str:
    s = {c["status"] for c in checks}
    if "FAIL" in s:
        return "NOT_FIT_FOR_REAL_SWARM"
    if s & {"REQUIRES_SEQUENCING", "NOT_CHECKABLE", "WARN"}:
        return "REVIEW_REQUIRED"
    return "CHECKS_PASSED"   # the listed checks pass; this is not a flight authorization


def run(paths, *, site=None, cage=None, **overrides) -> dict:
    cfg = {**DEFAULTS, **{k: v for k, v in overrides.items() if v is not None}}
    plans = [read_plan(p) for p in paths]
    checks = [c for p in plans for c in check_plan(p, cfg)]
    usable = [p for p in plans if isinstance(p["home"], list) and len(p["home"]) >= 3]
    if site is not None:
        checks += check_site(usable, site, cfg)
    if cage is not None:
        checks += check_cage(usable, cage, cfg)
    checks += check_swarm(usable, cfg)
    return {"schema": "tfg.swarm-plan-check/1", "plans": [p["name"] for p in plans], "thresholds": cfg,
            "cage_m": cage, "site_id": (site or {}).get("site_id"), "checks": checks, "verdict": verdict(checks),
            "scope": "offline check of the planned files; not a flight authorization and not a physical proof"}


MARK = {"PASS": "✓", "FAIL": "✗", "WARN": "!", "NOT_CHECKABLE": "?", "REQUIRES_SEQUENCING": "⇄"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mission-control plan-check", description=__doc__.split("\n\n")[0])
    ap.add_argument("plans", nargs="+", type=Path)
    ap.add_argument("--site", type=Path, help="tfg.site/1 JSON (measured site)")
    ap.add_argument("--cage", help="cage size L x W x H in metres, e.g. 33x72x15")
    ap.add_argument("--margin", type=float, dest="margin_m")
    ap.add_argument("--min-home-separation", type=float, dest="min_home_separation_m")
    ap.add_argument("--min-route-separation", type=float, dest="min_route_separation_m")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    cage = tuple(float(x) for x in a.cage.lower().split("x")) if a.cage else None
    site = json.loads(a.site.read_text()) if a.site else None
    rep = run(a.plans, site=site, cage=cage, margin_m=a.margin_m, min_home_separation_m=a.min_home_separation_m,
              min_route_separation_m=a.min_route_separation_m)
    if a.json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        for c in rep["checks"]:
            print(f" {MARK.get(c['status'], ' ')} [{c['scope']}] {c['check']}: {c['status']} — {c['detail']}")
        print(f"\nVeredicto: {rep['verdict']} (comprobación offline de los ficheros; no autoriza ningún vuelo)")
    return {"CHECKS_PASSED": 0, "REVIEW_REQUIRED": 3}.get(rep["verdict"], 4)


if __name__ == "__main__":
    sys.exit(main())
