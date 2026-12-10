"""QGroundControl .plan -> local Gazebo route for the demo rover. Pure, no I/O except reading the plan bytes.

Added 25/11/2026 for the first multi-waypoint GUIDED sequence. The accredited odometry frame of the demo IS the
Gazebo world frame (x east, y north): the session's motion binding checks gz model pose against /rover1/odometry
(0.05 m) and the rover spawns at world (0, -3). The world origin comes from runway.sdf <spherical_coordinates>
(heading 0). A .plan item is accepted only if the current controller can execute it under the approved one-metre
envelope; nothing is rewritten (speeds, altitudes, frames, extra items -> rejected).

This is NOT an ArduPilot AUTO mission upload: waypoints become sequential GUIDED goals of the existing
RoverControlCore. Results must therefore declare the executed artifact as transformed.
"""
from __future__ import annotations

import hashlib
import json
import math

from mission_control.persistence.artifact_store import fingerprint

SCHEMA = 'tfg.rover.plan-route/1'
# runway.sdf (ardupilot_gz_gazebo/worlds) <spherical_coordinates>: latitude, longitude, heading 0.
WORLD_ORIGIN = {'latitude_deg': -35.3632621, 'longitude_deg': 149.1652374, 'heading_deg': 0.0,
                'source': 'ardupilot_gz_gazebo/worlds/runway.sdf spherical_coordinates'}
EARTH_RADIUS_M = 6371008.8
NAV_WAYPOINT, DO_CHANGE_SPEED = 16, 178
FRAME_GLOBAL_RELATIVE_ALT, FRAME_MISSION = 3, 2
# Approved one-metre envelope (ros2_gazebo.rover_demo_control.CONTRACT), applied PER LEG; not widened here.
MAX_SPEED_MPS = 0.10
MAX_LEG_M = 1.0
MIN_LEG_M = 0.30          # > 2 x arrival tolerance, so consecutive goals are distinguishable
ARRIVAL_TOLERANCE_M = 0.15
START_TOLERANCE_M = 0.15
MAX_WAYPOINTS = 5


class PlanRouteError(ValueError):
    pass


def to_local(lat, lon, origin=WORLD_ORIGIN):
    """WGS84 -> Gazebo world ENU (metres). Local tangent approximation: < 1 mm error over the tens of metres used."""
    lat0, lon0 = math.radians(origin['latitude_deg']), math.radians(origin['longitude_deg'])
    x = (math.radians(lon) - lon0) * EARTH_RADIUS_M * math.cos(lat0)
    y = (math.radians(lat) - lat0) * EARTH_RADIUS_M
    return x, y


def to_geo(x, y, origin=WORLD_ORIGIN):
    lat0 = math.radians(origin['latitude_deg'])
    lat = origin['latitude_deg'] + math.degrees(y / EARTH_RADIUS_M)
    lon = origin['longitude_deg'] + math.degrees(x / (EARTH_RADIUS_M * math.cos(lat0)))
    return lat, lon


def _finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def plan_to_route(plan_bytes: bytes, *, start_xy, max_speed_mps=MAX_SPEED_MPS):
    """Validate a .plan against the controller and build the route from the ACCREDITED start (x, y)."""
    reasons = []
    try:
        doc = json.loads(plan_bytes)
        mission = doc['mission']
        items = mission['items']
    except (ValueError, KeyError, TypeError):
        raise PlanRouteError('PLAN_UNREADABLE') from None
    if doc.get('fileType') != 'Plan' or (mission.get('firmwareType'), mission.get('vehicleType')) != (3, 10):
        reasons.append('NOT_AN_ARDUROVER_PLAN')
    if (doc.get('geoFence') or {}).get('polygons') or (doc.get('geoFence') or {}).get('circles') \
            or (doc.get('rallyPoints') or {}).get('points'):
        reasons.append('GEOFENCE_OR_RALLY_NOT_SUPPORTED')
    cruise = mission.get('cruiseSpeed')
    if not _finite(cruise) or not 0 < cruise <= max_speed_mps + 1e-9:
        reasons.append(f'CRUISE_SPEED_NOT_WITHIN_LIMIT: {cruise}')
    waypoints, speed_set = [], None
    for i, it in enumerate(items):
        if not isinstance(it, dict) or it.get('type') != 'SimpleItem':
            reasons.append(f'ITEM_TYPE_UNSUPPORTED: {i}'); continue
        cmd, frame, p = it.get('command'), it.get('frame'), it.get('params')
        if not isinstance(p, list) or len(p) != 7:
            reasons.append(f'ITEM_PARAMS_INVALID: {i}'); continue
        if it.get('autoContinue') is not True:
            reasons.append(f'AUTOCONTINUE_REQUIRED: {i}')
        if cmd == DO_CHANGE_SPEED:
            if frame != FRAME_MISSION or p[0] not in (0, 1) or not _finite(p[1]) or not 0 < p[1] <= max_speed_mps + 1e-9 \
                    or any(v not in (0, None, -1) for v in p[2:]):
                reasons.append(f'SPEED_CHANGE_NOT_WITHIN_LIMIT: {i} {p[1]}')
            elif waypoints:
                reasons.append(f'SPEED_CHANGE_AFTER_FIRST_WAYPOINT: {i}')
            else:
                speed_set = float(p[1])
        elif cmd == NAV_WAYPOINT:
            if frame != FRAME_GLOBAL_RELATIVE_ALT:
                reasons.append(f'WAYPOINT_FRAME_UNSUPPORTED: {i} frame {frame}'); continue
            if not (p[0] in (0, None) and p[1] in (0, None) and p[2] in (0, None)):
                reasons.append(f'WAYPOINT_HOLD_OR_RADIUS_UNSUPPORTED: {i}')
            if p[6] not in (0, 0.0):
                reasons.append(f'WAYPOINT_ALTITUDE_NOT_ZERO: {i}')
            if not (_finite(p[4]) and _finite(p[5]) and -90 <= p[4] <= 90 and -180 <= p[5] <= 180):
                reasons.append(f'WAYPOINT_POSITION_INVALID: {i}'); continue
            x, y = to_local(p[4], p[5])
            waypoints.append({'item_index': i, 'latitude_deg': p[4], 'longitude_deg': p[5], 'x_m': x, 'y_m': y})
        else:
            reasons.append(f'COMMAND_UNSUPPORTED: {i} {cmd}')
    if speed_set is None:
        reasons.append('EXPLICIT_DO_CHANGE_SPEED_REQUIRED')
    if not 1 <= len(waypoints) <= MAX_WAYPOINTS:
        reasons.append(f'WAYPOINT_COUNT_OUT_OF_RANGE: {len(waypoints)}')
    home = mission.get('plannedHomePosition')
    sx, sy = float(start_xy[0]), float(start_xy[1])
    if not (isinstance(home, list) and len(home) >= 2 and _finite(home[0]) and _finite(home[1])):
        reasons.append('PLANNED_HOME_MISSING')
    else:
        hx, hy = to_local(home[0], home[1])
        if math.hypot(hx - sx, hy - sy) > START_TOLERANCE_M:
            reasons.append(f'PLANNED_HOME_NOT_THE_ACCREDITED_START: {math.hypot(hx - sx, hy - sy):.3f} m')
    legs, prev = [], (sx, sy)
    for n, wp in enumerate(waypoints):
        length = math.hypot(wp['x_m'] - prev[0], wp['y_m'] - prev[1])
        if not MIN_LEG_M <= length <= MAX_LEG_M + 1e-6:
            reasons.append(f'LEG_LENGTH_OUT_OF_ENVELOPE: leg {n + 1} {length:.3f} m')
        legs.append({'leg': n + 1, 'from_xy': list(prev), 'to_xy': [wp['x_m'], wp['y_m']], 'length_m': length,
                     'bearing_rad': math.atan2(wp['y_m'] - prev[1], wp['x_m'] - prev[0])})
        prev = (wp['x_m'], wp['y_m'])
    if reasons:
        raise PlanRouteError('; '.join(reasons))
    for n, wp in enumerate(waypoints):
        # Final heading at a waypoint: the NEXT leg's bearing (pivot in place, then a straight leg); last: own leg.
        wp['yaw_rad'] = legs[n + 1]['bearing_rad'] if n + 1 < len(legs) else legs[n]['bearing_rad']
        wp['final'] = n + 1 == len(waypoints)
    turns = [abs(math.atan2(math.sin(b['bearing_rad'] - a['bearing_rad']), math.cos(b['bearing_rad'] - a['bearing_rad'])))
             for a, b in zip(legs, legs[1:])]
    route = {'schema': SCHEMA, 'plan_sha256': hashlib.sha256(plan_bytes).hexdigest(), 'origin': WORLD_ORIGIN,
             'frame': 'odom == Gazebo world ENU (session motion binding)', 'start_xy': [sx, sy],
             'speed_mps': speed_set, 'waypoints': waypoints, 'legs': legs, 'turns_rad': turns,
             'total_m': sum(l['length_m'] for l in legs), 'executed_as': 'SEQUENTIAL_GUIDED_GOALS_NOT_AUTO_MISSION',
             'transformed': True}
    route['route_sha256'] = fingerprint({k: v for k, v in route.items()})
    return route


def control_budget_s(route, *, max_forward_mps, max_yaw_rate_rad_s, rtf, dwell_intermediate_s, dwell_final_s,
                     stop_dwell_s=3.0, per_leg_overhead_s=6.0, fixed_overhead_s=20.0):
    """Wall-clock estimate of the control phase from the MEASURED rtf (never assumed >= 1)."""
    if not 0 < rtf <= 1.5:
        raise PlanRouteError('Measured RTF required for the route budget')
    sim = sum(l['length_m'] / max_forward_mps for l in route['legs'])
    sim += sum(t / max_yaw_rate_rad_s for t in route['turns_rad'])
    sim += dwell_intermediate_s * (len(route['legs']) - 1) + dwell_final_s + stop_dwell_s
    return sim / rtf + per_leg_overhead_s * len(route['legs']) + fixed_overhead_s


def synthetic_plan(start_xy, waypoints_xy, *, speed_mps=0.10):
    """A QGC .plan (lat/lon from the accredited world origin) for an explicit local route. Offline artifact only."""
    home = to_geo(*start_xy)
    items = [{'type': 'SimpleItem', 'command': DO_CHANGE_SPEED, 'frame': FRAME_MISSION, 'doJumpId': 1,
              'params': [1, speed_mps, -1, 0, 0, 0, 0], 'autoContinue': True}]
    for n, (x, y) in enumerate(waypoints_xy):
        lat, lon = to_geo(x, y)
        items.append({'type': 'SimpleItem', 'command': NAV_WAYPOINT, 'frame': FRAME_GLOBAL_RELATIVE_ALT,
                      'doJumpId': n + 2, 'params': [0, 0, 0, None, lat, lon, 0], 'autoContinue': True})
    doc = {'fileType': 'Plan', 'version': 1, 'groundStation': 'QGroundControl',
           'mission': {'cruiseSpeed': speed_mps, 'firmwareType': 3, 'vehicleType': 10, 'hoverSpeed': speed_mps,
                       'globalPlanAltitudeMode': 1, 'plannedHomePosition': [home[0], home[1], 0.0], 'version': 2,
                       'items': items},
           'geoFence': {'circles': [], 'polygons': [], 'version': 2}, 'rallyPoints': {'points': [], 'version': 2}}
    return (json.dumps(doc, indent=2) + '\n').encode()


def leg_timeout_s(route, *, max_forward_mps, max_yaw_rate_rad_s, rtf, dwell_s=3.0, overhead_sim_s=4.0, cap_s=60.0):
    """Per-leg goal timeout: the slowest leg (length + pivot at its waypoint + dwell) at the minimum RTF, capped by
    the existing navigation maximum (rover_demo_control.LIMITS.max_duration_s). Raises if it does not fit."""
    worst = 0.0
    for n, leg in enumerate(route['legs']):
        turn = route['turns_rad'][n] if n < len(route['turns_rad']) else 0.0
        sim = leg['length_m'] / max_forward_mps + turn / max_yaw_rate_rad_s + dwell_s + overhead_sim_s
        worst = max(worst, sim / rtf + 6.0)
    if worst > cap_s:
        raise PlanRouteError(f'Leg needs {worst:.1f} s > navigation cap {cap_s} s at RTF {rtf}')
    return round(worst, 1)
