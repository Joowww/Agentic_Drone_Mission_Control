"""How high the ground and what stands on it are under each drone route, from the ICGC.

Two layers of the ICGC territorial elevations service (WMS, GetFeatureInfo), both from the
2021-2023 LiDAR flight at 1 m:

- the terrain model: height of the ground above sea level;
- the height model: how tall buildings and trees are above that ground.

The routes are sampled every few metres. Heights in a .plan are relative to where the drone
takes off, so a hill under the route brings the ground closer and a valley takes it away.
Data only covers Catalonia; elsewhere the check says it has none. It is a warning, not a
guarantee: what was built or grew after the LiDAR flight, cranes and wires are not in it.
"""

from __future__ import annotations

import json
import math
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from mission_control.planner import mission as pm

WMS = "https://geoserveis.icgc.cat/servei/catalunya/elevacions-territorial/wms"
TERRAIN = "model-elevacions-terreny-catalunya-lidar-1m-2021-2023"
HEIGHTS = "model-alcaries-catalunya-lidar-1m-2021-2023"
SOURCE = "ICGC, LiDAR 2021-2023 (1 m)"
STEP_M = 5.0
MAX_SAMPLES = 600  # longer missions are sampled more sparsely
CLEARANCE_M = 5.0  # wanted between the drone and the top of what is under it
MAX_AGL_M = 120.0  # EU open category, above the closest point of the ground
TIMEOUT_S = 8.0
WORKERS = 8

_cache: dict[tuple[str, float, float], float | None] = {}


def icgc_value(layer: str, lat: float, lon: float) -> float | None:
    """The layer's value at a point, or None where it has no data."""
    key = (layer, round(lat, 5), round(lon, 5))
    if key in _cache:
        return _cache[key]
    d = 0.0002
    query = urllib.parse.urlencode({
        "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetFeatureInfo", "LAYERS": layer,
        "QUERY_LAYERS": layer, "STYLES": "", "CRS": "EPSG:4326",
        "BBOX": f"{lat - d},{lon - d},{lat + d},{lon + d}", "WIDTH": 41, "HEIGHT": 41,
        "I": 20, "J": 20, "INFO_FORMAT": "application/json",
    })
    with urllib.request.urlopen(f"{WMS}?{query}", timeout=TIMEOUT_S) as reply:
        data = json.loads(reply.read().decode("utf-8"))
    value = None
    for feature in data.get("features", []):
        for name, raw in feature.get("properties", {}).items():
            if name in ("x", "y"):
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value) or value < -1000:
                value = None  # no data
    _cache[key] = value
    return value


def samples(mission, vehicle, step_m=STEP_M):
    """(lat, lon, alt) along the route while flying, every step_m. The drone climbs over its
    take-off spot and then flies level to the first point; it lands over its home or the
    last point, so the vertical legs are left out."""
    points = pm.route(mission, vehicle)
    found = []
    for (x0, y0, z0), (x1, y1, z1) in zip(points, points[1:], strict=False):
        if z1 <= 0:
            continue  # landing
        if z0 <= 0:
            z0 = z1  # after the take-off, level at the first point's height
        parts = max(1, math.ceil(math.hypot(x1 - x0, y1 - y0) / step_m))
        for i in range(parts + 1):
            f = i / parts
            x, y = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
            found.append((*pm._geo(mission, x, y), z0 + (z1 - z0) * f))
    return found


def home_of(vehicle):
    return float(vehicle["home"][0]), float(vehicle["home"][1])


def check(mission, value=icgc_value) -> dict:
    """Per drone: the lowest pass over what stands under it, the height that keeps
    CLEARANCE_M everywhere and the highest point above the ground."""
    pm.validate(mission)
    drones = [v for v in mission["vehicles"] if v["kind"] == "drone"]
    if not drones:
        return {"ok": True, "source": SOURCE, "drones": {}}
    routes = {v["id"]: samples(mission, v) for v in drones}
    total = sum(len(r) for r in routes.values())
    if total > MAX_SAMPLES:
        step = STEP_M * total / MAX_SAMPLES
        routes = {v["id"]: samples(mission, v, step) for v in drones}
    wanted = set()
    for vehicle in drones:
        wanted.add((TERRAIN, *home_of(vehicle)))
        for lat, lon, _ in routes[vehicle["id"]]:
            wanted.update({(TERRAIN, lat, lon), (HEIGHTS, lat, lon)})
    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            values = dict(zip(wanted, pool.map(lambda w: value(*w), wanted), strict=True))
    except OSError as exc:
        return {"ok": False, "error": f"sin conexión con el ICGC: {exc}"}
    out = {}
    for vehicle in drones:
        ground_home = values[(TERRAIN, *home_of(vehicle))]
        if ground_home is None:
            out[vehicle["id"]] = {"data": False}
            continue
        worst = None
        need = 0.0
        top_agl = 0.0
        for lat, lon, alt in routes[vehicle["id"]]:
            ground, height = values[(TERRAIN, lat, lon)], values[(HEIGHTS, lat, lon)]
            if ground is None:
                continue
            top = ground + max(height or 0.0, 0.0) - ground_home  # relative to the take-off
            clearance = alt - top
            if worst is None or clearance < worst[0]:
                worst = (clearance, lat, lon, max(height or 0.0, 0.0))
            need = max(need, top + CLEARANCE_M)
            top_agl = max(top_agl, alt + ground_home - ground)
        if worst is None:
            out[vehicle["id"]] = {"data": False}
            continue
        planned = max(alt for _, _, alt in routes[vehicle["id"]])
        out[vehicle["id"]] = {
            "data": True,
            "lowest_clearance_m": round(worst[0], 1),
            "at": [round(worst[1], 7), round(worst[2], 7)],
            "obstacle_m": round(worst[3], 1),
            "safe_alt_m": math.ceil(need),
            "max_agl_m": round(top_agl, 1),
            "planned_max_m": planned,
            "low": worst[0] < CLEARANCE_M,
            "too_high": top_agl > MAX_AGL_M,
        }
    return {"ok": True, "source": SOURCE, "clearance_m": CLEARANCE_M, "max_agl_m": MAX_AGL_M,
            "drones": out}
