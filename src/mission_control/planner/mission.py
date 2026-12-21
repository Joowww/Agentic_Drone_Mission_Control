"""A planner mission and the route each vehicle flies from it.

Mission (``tfg.planner-mission/1``), plain JSON:

    {"name": ..., "place": {"name": ..., "lat": ..., "lon": ...}, "home_amsl_m": 0,
     "vehicles": [{"id": "drone_01", "kind": "drone", "home": [lat, lon], "speed_mps": 3,
                   "start_delay_s": 0, "return_home": true, "endurance_min": 15, "tasks": [...]},
                  {"id": "rover_01", "kind": "rover", "home": [lat, lon], "speed_mps": 0.5,
                   "tasks": [{"type": "ground", "points": [[lat, lon], ...]}]}],
     "landing": [[lat, lon], ...], "site": {"kind": "field", "ceiling_m": 60}}

``site`` says where it is flown and so how high: ``dronelab`` (the EETAC net, 10 m, the default when absent) or
``field`` with the ceiling the operator declares, at most MAX_ALT_M. SafeFlight Desktop has the same choice and
refuses a .plan above it; here going above it is a warning.

``landing`` holds the emergency landing points shared by every drone: where one can come down if its battery
runs low or it has to land away from home. They are optional; the planner only asks for them. Each one must lie
within LANDING_MAX_FROM_ROUTE_M of some drone route.

Drone tasks: ``goto`` (point, alt_m), ``inspect`` (pattern, center, width_m, length_m, rotation_deg,
alt_m, overlap), ``orbit`` (center, radius_m, alt_m) and ``corridor`` (start, end, width_m, alt_m,
overlap). Every task may carry a ``label``. Positions are WGS84; routes are worked out in a local frame
centred on the place (x east, y north), with the project's own conversion (``domain.geometry``).

Times are planning estimates: straight legs at the vehicle's speed, height changes at VERTICAL_SPEED_MPS,
and declared take-off and landing times. Turns, wind and acceleration are not modelled.
"""
from __future__ import annotations

import copy
import math

from mission_control.domain.geometry import geo_to_local, local_to_geo
from mission_control.planner import patterns

SCHEMA = "tfg.planner-mission/1"
KINDS = ("drone", "rover")
DRONE_TASKS = ("goto", "inspect", "orbit", "corridor")
MAX_ALT_M = 120.0  # EU open category
REAL_DRONE_MAX_ALT_M = 10.0  # DroneLab drone: fence ceiling
DRONELAB, FIELD = "dronelab", "field"
MAX_VEHICLES = 8
MAX_LANDING_POINTS = 8
LANDING_MAX_FROM_ROUTE_M = 1000.0  # how far a landing point may be from the nearest drone route
VERTICAL_SPEED_MPS = 1.5
TAKEOFF_S, LANDING_S = 10.0, 15.0
DEFAULT_OVERLAP = 0.6


def _local(mission, point):
    place = mission["place"]
    return geo_to_local(point[0], point[1], origin_latitude=place["lat"], origin_longitude=place["lon"],
                        y_axis_bearing_deg=0.0)


def _geo(mission, x, y):
    place = mission["place"]
    return local_to_geo(x, y, origin_latitude=place["lat"], origin_longitude=place["lon"], y_axis_bearing_deg=0.0)


def _number(task, key, low, high):
    value = task.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise ValueError(f"{task.get('type')}: {key} must be between {low} and {high}")
    return float(value)


def _point(value, what):
    if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value):
        raise ValueError(f"{what} must be [lat, lon]")
    return float(value[0]), float(value[1])


def task_points(mission, task):
    """Local (x, y, alt) points of one drone task, in flying order."""
    kind = task.get("type")
    if kind not in DRONE_TASKS:
        raise ValueError(f"unknown task {kind!r}")
    alt = _number(task, "alt_m", 1, MAX_ALT_M)
    if kind == "goto":
        x, y = _local(mission, _point(task.get("point"), "goto point"))
        return [(x, y, alt)]
    if kind == "orbit":
        cx, cy = _local(mission, _point(task.get("center"), "orbit center"))
        return [(x, y, alt) for x, y in patterns.orbit(cx, cy, _number(task, "radius_m", 2, 500))]
    overlap = task.get("overlap", DEFAULT_OVERLAP)
    spacing = patterns.pass_spacing(alt, overlap)
    width = _number(task, "width_m", 2, 2000)
    if kind == "corridor":
        start = _local(mission, _point(task.get("start"), "corridor start"))
        end = _local(mission, _point(task.get("end"), "corridor end"))
        return [(x, y, alt) for x, y in patterns.corridor(start, end, width, spacing)]
    pattern = patterns.AREA_PATTERNS.get(task.get("pattern"))
    if pattern is None:
        raise ValueError(f"unknown inspection pattern {task.get('pattern')!r}")
    cx, cy = _local(mission, _point(task.get("center"), "inspection center"))
    length = _number(task, "length_m", 2, 2000)
    rotation = _number(task, "rotation_deg", -360, 360) if "rotation_deg" in task else 0.0
    return [(x, y, alt) for x, y in pattern(cx, cy, width, length, rotation, spacing)]


def route(mission, vehicle):
    """Local (x, y, alt) of the whole route: home on the ground, the tasks, and home again if it returns.
    A rover's points are on the ground (alt 0)."""
    home = _local(mission, _point(vehicle.get("home"), f"{vehicle.get('id')} home"))
    points = [(home[0], home[1], 0.0)]
    for task in vehicle.get("tasks") or []:
        if vehicle["kind"] == "rover":
            if task.get("type") != "ground":
                raise ValueError(f"{vehicle['id']}: a rover only takes ground points")
            points += [(*_local(mission, _point(p, "ground point")), 0.0) for p in task.get("points") or []]
        else:
            points += task_points(mission, task)
    if vehicle.get("return_home", True) and len(points) > 1:
        last_alt = points[-1][2]
        points.append((home[0], home[1], last_alt))
        if vehicle["kind"] == "drone":
            points.append((home[0], home[1], 0.0))
    return points


def timeline(vehicle, points):
    """(t, x, y, alt) at every route point, from the mission start, waiting start_delay_s on the ground."""
    speed = float(vehicle.get("speed_mps") or 0)
    if speed <= 0:
        raise ValueError(f"{vehicle.get('id')}: speed must be positive")
    t = float(vehicle.get("start_delay_s") or 0)
    out = [(t, *points[0])]
    for (x0, y0, z0), (x1, y1, z1) in zip(points, points[1:]):
        horizontal = math.hypot(x1 - x0, y1 - y0) / speed
        vertical = abs(z1 - z0) / VERTICAL_SPEED_MPS
        if z0 == 0 and z1 > 0 and vehicle["kind"] == "drone":
            vertical = max(vertical, TAKEOFF_S)
        if z1 == 0 and z0 > 0:
            vertical = max(vertical, LANDING_S)
        t += max(horizontal, vertical)
        out.append((t, x1, y1, z1))
    return out


def summary(mission):
    """Per vehicle: route length, flight time, highest point and the warnings that do not block export."""
    validate(mission)
    result = {}
    for vehicle in mission["vehicles"]:
        points = route(mission, vehicle)
        times = timeline(vehicle, points)
        length = sum(math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:]))
        flight = times[-1][0] - times[0][0]
        top = max(p[2] for p in points)
        warnings = []
        kind, ceiling = site(mission)
        if vehicle["kind"] == "drone" and top > ceiling:
            warnings.append(f"sube a {top:g} m: el dron real del DroneLab solo vuela hasta {ceiling:g} m" if kind == DRONELAB
                            else f"sube a {top:g} m: más que el techo de {ceiling:g} m declarado para este sitio")
        endurance = vehicle.get("endurance_min")
        if vehicle["kind"] == "drone" and endurance and flight > endurance * 60:
            warnings.append(f"{flight / 60:.0f} min de vuelo: más que los {endurance:g} min declarados de batería")
        result[vehicle["id"]] = {"length_m": round(length, 1), "flight_s": round(flight), "max_alt_m": top,
                                 "waypoints": len(points), "warnings": warnings}
    return result


def site(mission):
    """(kind, ceiling in metres) of the place the mission is flown at."""
    raw = mission.get("site") or {"kind": DRONELAB}
    if not isinstance(raw, dict) or raw.get("kind") not in (DRONELAB, FIELD):
        raise ValueError("site must be dronelab or field")
    if raw["kind"] == DRONELAB:
        return DRONELAB, REAL_DRONE_MAX_ALT_M
    ceiling = raw.get("ceiling_m")
    if isinstance(ceiling, bool) or not isinstance(ceiling, (int, float)) or not 1 <= ceiling <= MAX_ALT_M:
        raise ValueError(f"el techo del sitio va de 1 a {MAX_ALT_M:g} m")
    return FIELD, float(ceiling)


def validate(mission):
    """Raises ValueError with the first problem; the mission is never repaired silently."""
    if mission.get("schema") not in (None, SCHEMA):
        raise ValueError("not a planner mission")
    site(mission)
    place = mission.get("place") or {}
    _point([place.get("lat"), place.get("lon")], "place")
    vehicles = mission.get("vehicles")
    if not isinstance(vehicles, list) or not 0 < len(vehicles) <= MAX_VEHICLES:
        raise ValueError(f"between 1 and {MAX_VEHICLES} vehicles")
    landing = mission.get("landing", [])
    if not isinstance(landing, list) or len(landing) > MAX_LANDING_POINTS:
        raise ValueError(f"at most {MAX_LANDING_POINTS} landing points")
    for point in landing:
        _point(point, "landing point")
    seen = set()
    for vehicle in vehicles:
        vid = vehicle.get("id")
        if not isinstance(vid, str) or not vid or vid in seen:
            raise ValueError(f"vehicle id {vid!r} missing or repeated")
        seen.add(vid)
        if vehicle.get("kind") not in KINDS:
            raise ValueError(f"{vid}: kind must be drone or rover")
        if not vehicle.get("tasks"):
            raise ValueError(f"{vid}: no tasks")
        delay = vehicle.get("start_delay_s", 0)
        if not isinstance(delay, (int, float)) or not 0 <= delay <= 3600:
            raise ValueError(f"{vid}: start delay between 0 and 3600 s")
        route(mission, vehicle)
    drones = [v for v in vehicles if v["kind"] == "drone"]
    for n, point in enumerate(landing, start=1):
        far = landing_distance_m(mission, point, drones)
        if far > LANDING_MAX_FROM_ROUTE_M:
            raise ValueError(f"el punto de aterrizaje H{n} está a {_meters(far)} de la ruta de los drones; "
                             f"el máximo es {_meters(LANDING_MAX_FROM_ROUTE_M)}")


def _meters(value):
    return f"{round(value / 1000, 1):g} km" if value >= 1000 else f"{value:.0f} m"


def _segment_distance(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    k = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return math.hypot(p[0] - a[0] - k * dx, p[1] - a[1] - k * dy)


def landing_distance_m(mission, point, drones):
    """Horizontal distance from a landing point to the nearest stretch of the given drones' routes (0 with none)."""
    p = _local(mission, _point(point, "landing point"))
    distances = []
    for drone in drones:
        points = route(mission, drone)
        legs = list(zip(points, points[1:])) or [(points[0], points[0])]
        distances += [_segment_distance(p, a, b) for a, b in legs]
    return min(distances, default=0.0)


def split_inspection(task, count):
    """One area cut across its width into `count` strips, one inspection task per drone."""
    if count < 1:
        raise ValueError("at least one drone")
    width = _number(task, "width_m", 2, 2000) / count
    rotation = math.radians(task.get("rotation_deg", 0.0))
    lat, lon = _point(task.get("center"), "inspection center")
    parts = []
    for i in range(count):
        offset = width * (i + 0.5) - width * count / 2
        east, north = offset * math.cos(rotation), -offset * math.sin(rotation)
        part = copy.deepcopy(task)
        part.update(width_m=width, center=[lat + north / 111320.0,
                                           lon + east / (111320.0 * math.cos(math.radians(lat)))])
        parts.append(part)
    return parts


def landing_points(mission):
    """The emergency landing points as (lat, lon)."""
    return [_point(p, "landing point") for p in mission.get("landing") or []]


def geo_route(mission, vehicle):
    """The route as (lat, lon, alt)."""
    return [(*_geo(mission, x, y), alt) for x, y, alt in route(mission, vehicle)]
