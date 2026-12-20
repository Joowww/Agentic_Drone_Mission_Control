"""One QGroundControl ``.plan`` per vehicle of a planner mission.

Drones use the items of the project's ArduCopter profile (``adapters.qgc.plan_export``): take-off to the
first height, the ground speed, the waypoints, and LAND at home (or at the last point when it does not
return). Every item is checked with that profile's independent verifier before it is written. Rovers go
through ``adapters.qgc.rover_plan_export`` unchanged.

A drone's ``.plan`` also carries the mission's emergency landing points as QGroundControl rally points, at the
drone's highest planned height so that flying to one never takes it lower than the mission did. Rovers get none.

``home_amsl_m`` is the ground height of the place above sea level when known; the planner does not look it
up, and 0 is written unless the mission gives it.
"""
from __future__ import annotations

import json

from mission_control.adapters.qgc import plan_export as qgc
from mission_control.adapters.qgc.rover_plan_export import build_rover_plan
from mission_control.planner import mission as pm


def drone_plan(mission, vehicle):
    route = pm.geo_route(mission, vehicle)
    airborne = [p for p in route[1:] if p[2] > 0]
    if not airborne:
        raise ValueError(f"{vehicle['id']}: nothing to fly")
    ll = lambda v: round(v, qgc.LATLON_DECIMALS)  # noqa: E731
    alt = lambda v: round(v, qgc.ALT_DECIMALS)  # noqa: E731
    home = route[0]
    items = [qgc._item(qgc.MAV_CMD_NAV_TAKEOFF, 1, qgc.MAV_FRAME_GLOBAL_RELATIVE_ALT,
                       [0, 0, 0, None, ll(home[0]), ll(home[1]), alt(airborne[0][2])], alt(airborne[0][2]))]
    speed = round(float(vehicle["speed_mps"]), qgc.SPEED_DECIMALS)
    items.append(qgc._item(qgc.MAV_CMD_DO_CHANGE_SPEED, 2, qgc.MAV_FRAME_MISSION,
                           [qgc.SPEED_TYPE_GROUND, speed, 0, 0, 0, 0, 0]))
    for lat, lon, height in airborne:
        items.append(qgc._item(qgc.MAV_CMD_NAV_WAYPOINT, len(items) + 1, qgc.MAV_FRAME_GLOBAL_RELATIVE_ALT,
                               [0, 0, 0, None, ll(lat), ll(lon), alt(height)], alt(height)))
    land = route[-1] if route[-1][2] == 0 else airborne[-1]
    if vehicle.get("return_home", True):
        items.pop()  # the last airborne point is above home: LAND goes there itself
    items.append(qgc._item(qgc.MAV_CMD_NAV_LAND, len(items) + 1, qgc.MAV_FRAME_GLOBAL_RELATIVE_ALT,
                           [0, 0, 0, None, ll(land[0]), ll(land[1]), 0], 0))
    problems = [p for item in items for p in qgc.check_mavlink_item(item)]
    if problems:
        raise ValueError(f"{vehicle['id']}: " + "; ".join(problems[:3]))
    return {"fileType": "Plan", "geoFence": {"circles": [], "polygons": [], "version": 2},
            "groundStation": "QGroundControl",
            "mission": {"cruiseSpeed": speed, "firmwareType": qgc.MAV_AUTOPILOT_ARDUPILOTMEGA,
                        "globalPlanAltitudeMode": qgc.ALTITUDE_MODE_RELATIVE, "hoverSpeed": speed, "items": items,
                        "plannedHomePosition": [ll(home[0]), ll(home[1]), alt(mission.get("home_amsl_m", 0.0))],
                        "vehicleType": qgc.MAV_TYPE_QUADROTOR, "version": 2},
            "rallyPoints": {"points": rally_points(mission, max(p[2] for p in airborne)), "version": 2},
            "version": 1}


def rally_points(mission, alt_m):
    """The mission's landing points as QGroundControl rally points ``[lat, lon, alt]``."""
    return [[round(lat, qgc.LATLON_DECIMALS), round(lon, qgc.LATLON_DECIMALS), round(alt_m, qgc.ALT_DECIMALS)]
            for lat, lon in pm.landing_points(mission)]


def rover_plan(mission, vehicle):
    points = [p for task in vehicle["tasks"] for p in task.get("points") or []]
    plan, _ = build_rover_plan(start=tuple(vehicle["home"]), speed_mps=float(vehicle["speed_mps"]),
                               waypoints=[{"waypoint_id": f"GP_{i + 1}", "latitude": p[0], "longitude": p[1]}
                                          for i, p in enumerate(points)],
                               planned_home_amsl_m=float(mission.get("home_amsl_m", 0.0)),
                               return_to_start=bool(vehicle.get("return_home", True)))
    return plan


def plans(mission):
    """{file name: .plan text} in the mission's vehicle order."""
    pm.validate(mission)
    out = {}
    for vehicle in mission["vehicles"]:
        plan = drone_plan(mission, vehicle) if vehicle["kind"] == "drone" else rover_plan(mission, vehicle)
        out[f"{vehicle['id']}.plan"] = json.dumps(plan, indent=2, ensure_ascii=False) + "\n"
    return out
