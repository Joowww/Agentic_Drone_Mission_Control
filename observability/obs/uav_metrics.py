"""P6. Trajectory metrics grounded on Beard & McLain, *Small Unmanned Aircraft* (UAVbook), used as a METHOD, not code.

What is taken from the book (no code copied; MAVSim is GPL and fixed-wing, see docs/UAVBOOK_METRICS.md):

* Straight-line path following (ch. 10): the error that matters is the component of the position error
  perpendicular to the commanded segment (cross-track), and progress is the projection along it; waypoint
  switching happens when the vehicle crosses the half-plane at the next waypoint, so "reached" is a geometric event.
* Altitude hold and the inner/outer loop separation (ch. 6): an altitude step response is characterised by rise time,
  overshoot and settling, which need a sampling interval well below the rise time to be identifiable.
* Kinematic guidance model (ch. 9): an idealised vehicle at constant commanded speed gives a lower bound for a segment
  time; the gap between that bound and SITL is a property of the full closed loop, not an error of the model.

Every metric reports its coverage and the reason it cannot be computed when the sampling does not allow it.
"""
from __future__ import annotations

import math
import statistics


def segment_errors(p, a, b) -> dict:
    """Cross-track (perpendicular, 3D) distance of p to the bounded segment a->b and the along-track fraction."""
    ab = [b[i] - a[i] for i in range(3)]
    ap = [p[i] - a[i] for i in range(3)]
    length2 = sum(x * x for x in ab)
    if length2 == 0:
        return {"cross_track_m": math.dist(p, a), "along_track_frac": 1.0, "degenerate": True}
    s = sum(ab[i] * ap[i] for i in range(3)) / length2
    clamped = min(1.0, max(0.0, s))
    closest = [a[i] + clamped * ab[i] for i in range(3)]
    return {"cross_track_m": math.dist(p, closest), "along_track_frac": s, "degenerate": False}


def rmse(values) -> float | None:
    values = list(values)
    return math.sqrt(sum(v * v for v in values) / len(values)) if values else None


def ideal_segment_time(length_m: float, speed_mps: float, accel_mps2: float | None = None) -> float:
    """Kinematic lower bound: constant speed, or a trapezoidal profile when an acceleration limit is declared."""
    if speed_mps <= 0:
        raise ValueError("speed must be positive")
    if accel_mps2 is None:
        return length_m / speed_mps
    d_acc = speed_mps ** 2 / accel_mps2          # accelerate + decelerate distance
    if length_m <= d_acc:
        return 2 * math.sqrt(length_m / accel_mps2)  # triangular profile
    return length_m / speed_mps + speed_mps / accel_mps2


def step_response(times, values, target, *, start_value=0.0) -> dict:
    """Rise time 10-90 %, overshoot and 2 % settling of a step, ONLY if the sampling can resolve them."""
    if len(times) < 3:
        return {"identifiable": False, "reason": f"{len(times)} samples: a step response needs many points"}
    dts = [b - a for a, b in zip(times, times[1:])]
    span = target - start_value
    lo, hi = start_value + 0.1 * span, start_value + 0.9 * span
    t10 = next((t for t, v in zip(times, values) if v >= lo), None)
    t90 = next((t for t, v in zip(times, values) if v >= hi), None)
    if t10 is None or t90 is None:
        return {"identifiable": False, "reason": "the series never crosses 10 % and 90 % of the step"}
    rise = t90 - t10
    if max(dts) >= rise / 2:
        return {"identifiable": False, "rise_time_upper_bound_s": rise, "max_sample_interval_s": max(dts),
                "reason": "sample interval not small against the rise time: rise/overshoot not identifiable"}
    overshoot = (max(values) - target) / span * 100 if span else 0.0
    band = 0.02 * abs(span)
    settle = next((t for i, t in enumerate(times) if all(abs(v - target) <= band for v in values[i:])), None)
    return {"identifiable": True, "rise_time_s": rise, "overshoot_pct": overshoot, "settling_time_2pct_s": settle}


def mission_metrics(normalized: dict, *, cruise_speed_mps: float | None = None, executor_events=None) -> dict:
    """Metrics of one normalized run (observability.obs.telemetry.normalize)."""
    pos, track, targets = normalized["positions"], normalized["tracking"], normalized["targets"]
    gaps = [b["t_s"] - a["t_s"] for a, b in zip(pos, pos[1:])]
    nav = [r for r in track if targets[int(r["target_index"])]["operation"] in ("navigate", "return_home")]
    out = {"coverage": {"position_reads": len(pos), "median_gap_s": statistics.median(gaps) if gaps else None,
                        "max_gap_s": max(gaps) if gaps else None,
                        "median_time_uncertainty_s": statistics.median([p["t_unc_s"] for p in pos]),
                        "reads_in_navigation_segments": len(nav)},
           "cross_track": {"rmse_m": rmse(r["cross_track_m"] for r in nav),
                           "max_m": max((r["cross_track_m"] for r in nav), default=None),
                           "basis": "perpendicular distance to the commanded segment (UAVbook ch.10), sparse reads"}}
    # takeoff: altitude step 0 -> target
    takeoff = next((t for t in targets if t["operation"] == "takeoff"), None)
    if takeoff:
        nxt = next((t["t_s"] for t in targets if t["t_s"] > takeoff["t_s"]), float("inf"))
        seg = [p for p in pos if takeoff["t_s"] <= p["t_s"] < nxt]
        out["takeoff_step"] = step_response([p["t_s"] for p in seg], [p["up_m"] for p in seg], takeoff["up_m"])
        out["takeoff_step"]["samples"] = len(seg)
    # segment timing against the kinematic bound
    segs = []
    for prev, cur, nxt in zip(targets, targets[1:], targets[2:] + [None]):
        if cur["operation"] not in ("navigate", "return_home"):
            continue
        length = math.dist((prev["north_m"], prev["east_m"], prev["up_m"]), (cur["north_m"], cur["east_m"], cur["up_m"]))
        window = (nxt["t_s"] if nxt else None)
        item = {"to_target": cur["index"], "operation": cur["operation"], "length_m": length,
                "command_to_next_command_s": window - cur["t_s"] if window is not None else None,
                "meaning": "upper bound of the segment time: includes the executor's confirmation and waits"}
        if cruise_speed_mps:
            item["ideal_constant_speed_s"] = ideal_segment_time(length, cruise_speed_mps)
            if item["command_to_next_command_s"]:
                item["ratio_measured_upper_bound_to_ideal"] = item["command_to_next_command_s"] / item["ideal_constant_speed_s"]
        segs.append(item)
    out["segments"] = segs
    # independent reproduction of the executor's arrival errors (its *_REACHED final positions vs commanded targets)
    if executor_events:
        home = normalized["home"]
        from observability.obs.telemetry import local_offset
        reproduced = []
        reached = [e for e in executor_events if e["event"] in ("WAYPOINT_REACHED", "RETURN_HOME_REACHED")]
        nav_targets = [t for t in targets if t["operation"] in ("navigate", "return_home")]
        for ev, tgt in zip(reached, nav_targets):
            fp = (ev.get("measured_by_executor") or {}).get("final_position")
            if not fp:
                continue
            n, e = local_offset(home["lat"], home["lon"], fp["latitude"], fp["longitude"])
            mine = math.hypot(n - tgt["north_m"], e - tgt["east_m"])
            theirs = (ev.get("computed_by_executor") or {}).get("horizontal_error_m")
            reproduced.append({"event": ev["event"], "target_index": tgt["index"], "horizontal_error_m": mine,
                               "executor_horizontal_error_m": theirs,
                               "difference_m": None if theirs is None else abs(mine - theirs)})
        out["arrival_errors"] = reproduced
    return out
