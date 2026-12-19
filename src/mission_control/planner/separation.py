"""Separation between the vehicles of a planner mission, by lines and by times.

By lines: two routes that come closer than the minimum anywhere, whenever each vehicle passes there.
Only a warning: the vehicles may pass at different moments.

By times: where every vehicle is, second by second, from the timeline of ``mission.py``; a conflict is two
vehicles closer than MIN_HORIZONTAL_M and MIN_VERTICAL_M at the same moment. This one blocks the export,
and the planner looks for the smallest start delay of one vehicle that clears it.

The same limits as SafeFlight Desktop's crossing check. Planned times only, not a guarantee of the flight.
"""
from __future__ import annotations

import bisect
import itertools
import math

from mission_control.domain.geometry import segment_distance
from mission_control.planner import mission as pm

MIN_HORIZONTAL_M = 5.0
MIN_VERTICAL_M = 3.0
STEP_S = 0.5
DELAY_STEP_S = 10.0
MAX_DELAY_S = 600.0


def _position(times, t):
    """(x, y, alt) at time t; None before the start (on its pad, motors off) or after landing."""
    if t < times[0][0] or t > times[-1][0]:
        return None
    i = max(1, bisect.bisect_left([p[0] for p in times], t))
    (t0, *a), (t1, *b) = times[i - 1], times[i]
    f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
    return tuple(u + (v - u) * f for u, v in zip(a, b))


def _close(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1]) < MIN_HORIZONTAL_M and abs(a[2] - b[2]) < MIN_VERTICAL_M


def first_conflict(times_a, times_b):
    """First moment both are airborne or driving and too close: {t, distance_m, point}, or None."""
    start, end = max(times_a[0][0], times_b[0][0]), min(times_a[-1][0], times_b[-1][0])
    t = start
    while t <= end:
        a, b = _position(times_a, t), _position(times_b, t)
        if a and b and (a[2] > 0 or b[2] > 0) and _close(a, b):
            return {"t": round(t, 1), "distance_m": round(math.hypot(a[0] - b[0], a[1] - b[1]), 1),
                    "point": [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]}
        t += STEP_S
    return None


def lines_cross(points_a, points_b):
    """Closest approach of the two routes in plan, ignoring time and the pads (first and last legs)."""
    best = None
    for p, q in zip(points_a[1:-1], points_a[2:-1]):
        for r, s in zip(points_b[1:-1], points_b[2:-1]):
            if abs(p[2] - r[2]) >= MIN_VERTICAL_M and abs(q[2] - s[2]) >= MIN_VERTICAL_M:
                continue
            d = segment_distance(p[:2], q[:2], r[:2], s[:2])
            if d < MIN_HORIZONTAL_M and (best is None or d < best):
                best = d
    return None if best is None else round(best, 1)


def check(mission):
    """{"conflicts": [...], "crossings": [...], "suggestion": {...} | None}; ids are the vehicles' ids."""
    pm.validate(mission)
    vehicles = mission["vehicles"]
    routes = {v["id"]: pm.route(mission, v) for v in vehicles}
    times = {v["id"]: pm.timeline(v, routes[v["id"]]) for v in vehicles}
    conflicts, crossings = [], []
    for a, b in itertools.combinations(routes, 2):
        hit = first_conflict(times[a], times[b])
        if hit:
            conflicts.append({"a": a, "b": b, **hit})
        near = lines_cross(routes[a], routes[b])
        if near is not None:
            crossings.append({"a": a, "b": b, "distance_m": near})
    return {"conflicts": conflicts, "crossings": crossings,
            "suggestion": suggest_delay(mission, conflicts[0]) if conflicts else None}


def suggest_delay(mission, conflict):
    """Smallest extra start delay of the second vehicle of a conflict that clears every conflict it has."""
    vehicles = {v["id"]: v for v in mission["vehicles"]}
    moved = dict(vehicles[conflict["b"]])
    others = [v for k, v in vehicles.items() if k != moved["id"]]
    base = float(moved.get("start_delay_s") or 0)
    points = pm.route(mission, moved)
    other_times = [pm.timeline(v, pm.route(mission, v)) for v in others]
    extra = DELAY_STEP_S
    while base + extra <= MAX_DELAY_S:
        moved["start_delay_s"] = base + extra
        mine = pm.timeline(moved, points)
        if not any(first_conflict(mine, theirs) for theirs in other_times):
            return {"vehicle": moved["id"], "start_delay_s": base + extra, "extra_s": extra}
        extra += DELAY_STEP_S
    return None
