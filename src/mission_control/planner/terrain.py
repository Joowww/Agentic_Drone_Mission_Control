"""How high the ground and what stands on it are under each drone route.

In Catalonia, two layers of the ICGC territorial elevations service (WMS, GetFeatureInfo),
both from the 2021-2023 LiDAR flight at 1 m:

- the terrain model: height of the ground above sea level;
- the height model: how tall buildings and trees are above that ground.

Elsewhere in Spain, the ground only, from the IGN digital terrain model at 5 m (WCS
GetCoverage); buildings and trees are then not checked, and the result says so. Outside
Spain the check says it has no data.

The routes are sampled every few metres. Heights in a .plan are relative to where the drone
takes off, so a hill under the route brings the ground closer and a valley takes it away.
It is a warning, not a guarantee: what was built or grew after the data was taken, cranes
and wires are not in it.
"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from mission_control.planner import mission as pm

WMS = "https://geoserveis.icgc.cat/servei/catalunya/elevacions-territorial/wms"
TERRAIN = "model-elevacions-terreny-catalunya-lidar-1m-2021-2023"
HEIGHTS = "model-alcaries-catalunya-lidar-1m-2021-2023"
SOURCE = "ICGC, LiDAR 2021-2023 (1 m)"
WCS = "https://servicios.idee.es/wcs-inspire/mdt"
IGN_TERRAIN = "Elevacion4258_5"
IGN_SOURCE = "IGN, MDT05 (5 m), solo el suelo"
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


def ign_value(lat: float, lon: float) -> float | None:
    """Ground height above sea level from the IGN terrain model, or None outside Spain."""
    key = (IGN_TERRAIN, round(lat, 5), round(lon, 5))
    if key in _cache:
        return _cache[key]
    d = 0.00005  # one 5 m cell each side: smaller boxes come back as a single meaningless cell
    query = urllib.parse.urlencode({
        "service": "WCS", "version": "2.0.1", "request": "GetCoverage", "CoverageId": IGN_TERRAIN,
        "format": "ArcGrid",
    }) + f"&subset=Lat({lat - d:.7f},{lat + d:.7f})&subset=Long({lon - d:.7f},{lon + d:.7f})"
    try:
        with urllib.request.urlopen(f"{WCS}?{query}", timeout=TIMEOUT_S) as reply:
            text = reply.read().decode("latin-1")
    except urllib.error.HTTPError:
        text = ""  # outside the coverage the service answers with an error
    _cache[key] = value = grid_mean(text)
    return value


def grid_mean(text: str) -> float | None:
    """Mean of the cells of an ArcGrid (ASCII) answer, without the no-data ones."""
    header, cells = {}, []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].lower() in ("ncols", "nrows", "xllcorner", "yllcorner",
                                                       "cellsize", "nodata_value"):
            header[parts[0].lower()] = float(parts[1])
        elif header.get("cellsize") is not None and parts:
            try:
                cells += [float(x) for x in parts]
            except ValueError:
                break  # the end of the multipart answer
    nodata = header.get("nodata_value")
    good = [c for c in cells if math.isfinite(c) and c != nodata and c > -1000]
    return round(sum(good) / len(good), 2) if good else None


def fetch(layer: str, lat: float, lon: float) -> float | None:
    return ign_value(lat, lon) if layer == IGN_TERRAIN else icgc_value(layer, lat, lon)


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


def check(mission, value=fetch) -> dict:
    """Per drone: the lowest pass over what stands under it, the height that keeps
    CLEARANCE_M everywhere and the highest point above the ground. ``value(layer, lat, lon)``."""
    pm.validate(mission)
    drones = [v for v in mission["vehicles"] if v["kind"] == "drone"]
    if not drones:
        return {"ok": True, "source": SOURCE, "drones": {}}
    routes = {v["id"]: samples(mission, v) for v in drones}
    total = sum(len(r) for r in routes.values())
    if total > MAX_SAMPLES:
        step = STEP_M * total / MAX_SAMPLES
        routes = {v["id"]: samples(mission, v, step) for v in drones}
    try:
        icgc = {v["id"]: value(TERRAIN, *home_of(v)) is not None for v in drones}
    except OSError as exc:
        return {"ok": False, "error": f"sin conexión con el ICGC: {exc}"}
    layers = {v["id"]: (TERRAIN, HEIGHTS) if icgc[v["id"]] else (IGN_TERRAIN,) for v in drones}
    wanted = set()
    for vehicle in drones:
        ground_layer = layers[vehicle["id"]][0]
        wanted.add((ground_layer, *home_of(vehicle)))
        for lat, lon, _ in routes[vehicle["id"]]:
            wanted.update((layer, lat, lon) for layer in layers[vehicle["id"]])
    try:
        with ThreadPoolExecutor(WORKERS) as pool:
            values = dict(zip(wanted, pool.map(lambda w: value(*w), wanted), strict=True))
    except OSError as exc:
        service = "el IGN" if any(w[0] == IGN_TERRAIN for w in wanted) else "el ICGC"
        return {"ok": False, "error": f"sin conexión con {service}: {exc}"}
    out = {}
    for vehicle in drones:
        ground_layer = layers[vehicle["id"]][0]
        obstacles = ground_layer == TERRAIN
        ground_home = values[(ground_layer, *home_of(vehicle))]
        if ground_home is None:
            out[vehicle["id"]] = {"data": False}
            continue
        worst = None
        need = 0.0
        top_agl = 0.0
        for lat, lon, alt in routes[vehicle["id"]]:
            ground = values[(ground_layer, lat, lon)]
            height = values[(HEIGHTS, lat, lon)] if obstacles else 0.0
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
            "source": SOURCE if obstacles else IGN_SOURCE,
            "obstacles": obstacles,
            "lowest_clearance_m": round(worst[0], 1),
            "at": [round(worst[1], 7), round(worst[2], 7)],
            "obstacle_m": round(worst[3], 1),
            "safe_alt_m": math.ceil(need),
            "max_agl_m": round(top_agl, 1),
            "planned_max_m": planned,
            "low": worst[0] < CLEARANCE_M,
            "too_high": top_agl > MAX_AGL_M,
        }
    used = sorted({d["source"] for d in out.values() if d.get("data")}) or [SOURCE]
    return {"ok": True, "source": " · ".join(used), "clearance_m": CLEARANCE_M, "max_agl_m": MAX_AGL_M,
            "drones": out}
