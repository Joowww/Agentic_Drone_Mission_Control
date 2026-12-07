"""DroneLab (EETAC): from two corner readings to a two-drone mission that fits the netted cage (offline).

    mission-control dronelab site  --corner-a LAT,LON[,AMSL] --corner-b LAT,LON[,AMSL] --source drone|satellite \
                                   [--side right|left] --out dronelab.site.json
    mission-control dronelab plans --site dronelab.site.json --out DIR [--speed 2.0] [--alt 5]
    mission-control dronelab rehome --plan drone_1.plan --home LAT,LON[,AMSL] [--rotate-deg D] --out new.plan

The cage is 33 x 72 x 15 m (TFG "Control de múltiples drones en el DEE", 2024). Corners A and B are the two ends of
ONE LONG SIDE; ``--side`` says on which hand the cage lies when you look from A to B.

  A (primary)   read A and B with the drone itself (SafeFlight/QGroundControl position): ~1-2 m.
  B (backup)    read A and B on a satellite map: ~2-5 m, recorded as a larger uncertainty.
  C (backup)    ``rehome``: move an existing plan onto the drone's real take-off point read at the field
                (translation, plus a rotation if the cage axis is known). No site file needed.

The site is written as MEASURED_UNVERIFIED: a reading is not a verification, and ``plan-check`` keeps it a warning.
The layout gives each drone its own half of the cage along the 72 m side and its own inclusion geofence in the
``.plan`` (one geofence per drone, as in the DroneLab tools). Nothing is sent to any vehicle.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from datetime import date
from pathlib import Path

from mission_control.domain.geometry import geo_to_local, local_to_geo

CAGE = (33.0, 72.0, 15.0)          # width (x), length (y), height, metres
ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / "missions/sites/dronelab.template.site.json"
UNCERTAINTY = {"drone": 2.0, "satellite": 5.0}
M_PER_DEG = 111_320.0
# Two sectors along the long side, 2 m apart; routes stay >= 3 m inside their sector and >= 3 m from the net.
SECTORS = {"drone_1": [[3.0, 3.0], [15.5, 3.0], [15.5, 69.0], [3.0, 69.0]],
           "drone_2": [[17.5, 3.0], [30.0, 3.0], [30.0, 69.0], [17.5, 69.0]]}
TAKEOFF = {"drone_1": (9.0, 6.0), "drone_2": (24.0, 6.0)}
ROUTES = {"drone_1": [(6.0, 20.0), (6.0, 50.0), (12.0, 50.0), (12.0, 20.0)],
          "drone_2": [(21.0, 20.0), (21.0, 50.0), (27.0, 50.0), (27.0, 20.0)]}


def _point(text):
    vals = [float(v) for v in text.split(",")]
    if len(vals) not in (2, 3):
        raise argparse.ArgumentTypeError("expected LAT,LON or LAT,LON,AMSL")
    return tuple(vals)


def _east_north(origin, lat, lon):
    return ((lon - origin[1]) * M_PER_DEG * math.cos(math.radians(origin[0])), (lat - origin[0]) * M_PER_DEG)


def build_site(a, b, *, source: str, side: str = "right", measured_by: str | None = None) -> tuple[dict, list[str]]:
    """Site with origin at the corner from which the cage lies to the RIGHT of +y (x = width, y = length)."""
    if side == "left":   # the cage is on the right when looking from B to A
        a, b = b, a
    east, north = _east_north(a, b[0], b[1])
    length = math.hypot(east, north)
    bearing = math.degrees(math.atan2(east, north)) % 360
    notes = []
    if abs(length - CAGE[1]) > max(3.0, 2 * UNCERTAINTY[source]):
        notes.append(f"A-B mide {length:.1f} m y el lado largo del recinto 72 m: revisar las lecturas")
    site = json.loads(TEMPLATE.read_text())
    unc = UNCERTAINTY[source]
    how = "posición del dron en cada esquina (SafeFlight/QGroundControl)" if source == "drone" else \
        "esquinas marcadas en un mapa por satélite"
    site.update(name="DroneLab EETAC (recinto con red de 33 x 72 x 15 m)", status="MEASURED_UNVERIFIED")
    site["provenance"] = {"kind": "MEASURED", "source": how, "measured_by": measured_by,
                          "measured_on": date.today().isoformat(), "method": "two corners of one long side",
                          "notes": "; ".join(notes) or None}
    site["local_frame"].update(y_axis_bearing_deg=round(bearing, 3), orientation_verification="MEASURED_UNVERIFIED",
                               orientation_source=how)
    site["geo_reference"].update(latitude=a[0], longitude=a[1], source=how, uncertainty_m=unc,
                                 verification="MEASURED_UNVERIFIED")
    amsl = [p[2] for p in (a, b) if len(p) == 3]
    site["vertical_reference"].update(origin_ground_amsl_m=round(sum(amsl) / len(amsl), 2) if amsl else None,
                                      vertical_datum="as reported by the autopilot" if amsl else None,
                                      terrain="DECLARED_FLAT", source=how if amsl else None,
                                      uncertainty_m=unc if amsl else None,
                                      verification="MEASURED_UNVERIFIED" if amsl else "PENDING_MEASUREMENT")
    site["vertical_limits"] = {"max_altitude_m": CAGE[2], "reference": "above_site_origin_ground",
                               "source": "TFG Control de múltiples drones en el DEE (2024)"}
    w, l = CAGE[0], CAGE[1]
    site["operation_perimeter"].update(polygon=[[0, 0], [w, 0], [w, l], [0, l]], verification="MEASURED_UNVERIFIED",
                                       uncertainty_m=unc, description="red del recinto (33 x 72 m)")
    site["exclusions"] = []
    site["takeoff_landing_zones"] = [{"zone_id": "PAD_1", "polygon": [[3, 3], [30, 3], [30, 10], [3, 10]],
                                      "verification": "MEASURED_UNVERIFIED", "uncertainty_m": unc,
                                      "description": "franja de despegue propuesta junto al lado corto de A: confirmar en el laboratorio"}]
    pts = {"ORIGIN": (0.0, 0.0), "TAKEOFF_A": TAKEOFF["drone_1"], "TAKEOFF_B": TAKEOFF["drone_2"]}
    site["points"] = [dict(p, x_m=pts[p["point_id"]][0], y_m=pts[p["point_id"]][1], verification="MEASURED_UNVERIFIED",
                           uncertainty_m=unc) for p in site["points"] if p["point_id"] in pts]
    site["rover_start_zones"], site["rover_drivable_area"]["polygon"] = [], None
    return site, notes


def _geo(site, x, y):
    return local_to_geo(x, y, origin_latitude=site["geo_reference"]["latitude"],
                        origin_longitude=site["geo_reference"]["longitude"],
                        y_axis_bearing_deg=site["local_frame"]["y_axis_bearing_deg"])


def _item(seq, command, frame, params):
    return {"type": "SimpleItem", "autoContinue": True, "command": command, "doJumpId": seq, "frame": frame,
            "params": params}


def build_plan(site: dict, drone: str, *, speed_mps: float = 2.0, alt_m: float = 5.0) -> dict:
    hx, hy = TAKEOFF[drone]
    hlat, hlon = _geo(site, hx, hy)
    amsl = site["vertical_reference"]["origin_ground_amsl_m"]
    r = lambda v: round(v, 8)  # noqa: E731
    items = [_item(1, 22, 3, [0, 0, 0, None, r(hlat), r(hlon), alt_m]),
             _item(2, 178, 2, [1, speed_mps, -1, 0, 0, 0, 0])]
    for x, y in ROUTES[drone]:
        lat, lon = _geo(site, x, y)
        items.append(_item(len(items) + 1, 16, 3, [0, 0, 0, None, r(lat), r(lon), alt_m]))
    items.append(_item(len(items) + 1, 21, 3, [0, 0, 0, None, r(hlat), r(hlon), 0]))
    fence = [[r(a) for a in _geo(site, x, y)] for x, y in SECTORS[drone]]
    return {"fileType": "Plan", "version": 1, "groundStation": "QGroundControl",
            "mission": {"version": 2, "firmwareType": 3, "vehicleType": 2, "cruiseSpeed": speed_mps,
                        "hoverSpeed": speed_mps, "plannedHomePosition": [r(hlat), r(hlon), amsl if amsl is not None else 0],
                        "items": items},
            "geoFence": {"version": 2, "circles": [], "polygons": [{"inclusion": True, "version": 1, "polygon": fence}]},
            "rallyPoints": {"version": 2, "points": []}}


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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mission-control dronelab", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("site", help="site file from two corner readings (A: drone, B: satellite)")
    s.add_argument("--corner-a", type=_point, required=True)
    s.add_argument("--corner-b", type=_point, required=True)
    s.add_argument("--source", choices=sorted(UNCERTAINTY), required=True)
    s.add_argument("--side", choices=("right", "left"), default="right")
    s.add_argument("--measured-by")
    s.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("plans", help="two-drone mission inside the cage, one geofence per drone")
    p.add_argument("--site", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--speed", type=float, default=2.0)
    p.add_argument("--alt", type=float, default=5.0)
    r = sub.add_parser("rehome", help="backup C: move a plan onto the real take-off point")
    r.add_argument("--plan", type=Path, required=True)
    r.add_argument("--home", type=_point, required=True)
    r.add_argument("--rotate-deg", type=float, default=0.0)
    r.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "site":
        site, notes = build_site(a.corner_a, a.corner_b, source=a.source, side=a.side, measured_by=a.measured_by)
        a.out.write_text(json.dumps(site, indent=2, ensure_ascii=False) + "\n")
        print(f"{a.out}: eje largo a {site['local_frame']['y_axis_bearing_deg']:.1f}° del norte" +
              "".join(f"\nAVISO: {n}" for n in notes))
        return 3 if notes else 0
    if a.cmd == "plans":
        site = json.loads(a.site.read_text())
        a.out.mkdir(parents=True, exist_ok=True)
        for drone in SECTORS:
            path = a.out / f"{drone}.plan"
            path.write_text(json.dumps(build_plan(site, drone, speed_mps=a.speed, alt_m=a.alt), indent=2) + "\n")
            print(path)
        print(f"comprobar: mission-control plan-check {a.out}/drone_1.plan {a.out}/drone_2.plan --site {a.site}")
        return 0
    a.out.write_text(json.dumps(rehome(json.loads(a.plan.read_text()), a.home, rotate_deg=a.rotate_deg), indent=2) + "\n")
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
