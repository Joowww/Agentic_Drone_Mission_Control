"""Reproducible trajectory report of a recorded SITL run (UAVbook method, Beard & McLain), from the sealed dataset.

    python -B -m observability.obs.trajectory_report --dataset <pilot_v0_2_1> --execution <id> --run <id> --out <dir>

Consolidates, from REAL recorded SITL data only (no synthetic sample is added): lateral (cross-track) error, altitude,
trajectory, timing against the kinematic bound, waypoint tracking (independent reproduction of the executor's arrival
errors), final error and the event timeline. Every metric states its coverage; what the sampling cannot resolve is
declared not identifiable. Writes report.json and report.md; refuses to overwrite.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import statistics

from observability.obs import telemetry, uav_metrics


def build(dataset: Path, execution: str, run: str) -> dict:
    data = telemetry.load_run(dataset, execution, run)
    norm = telemetry.normalize(data)
    events = sorted(data["events"], key=lambda e: e["index"])
    metrics = uav_metrics.mission_metrics(norm, executor_events=events)
    pos = norm["positions"]
    cruise_up = [p["up_m"] for p in pos if any(t["operation"] in ("navigate", "return_home") and
                                               t["t_s"] <= p["t_s"] for t in norm["targets"])
                 and p["t_s"] < next(t["t_s"] for t in norm["targets"] if t["operation"] == "land")]
    path_lower_bound = sum(math.dist((a["north_m"], a["east_m"], a["up_m"]), (b["north_m"], b["east_m"], b["up_m"]))
                           for a, b in zip(pos, pos[1:]))
    takeoff = next(e for e in events if e["event"] == "TAKEOFF_REACHED")
    landed = next(e for e in events if e["event"] == "LANDED")
    final = (landed.get("measured_by_executor") or {})
    report = {
        "schema": "tfg.obs.trajectory-report/1", "data_domain": "SITL_RECORDED", "execution_id": execution, "run_id": run,
        "vehicle_id": norm["vehicle_id"], "frame": "local north/east/up around the executor's simulation home",
        "time_axis": "HOST_UTC midpoint of each read interval (median uncertainty "
                     f"{metrics['coverage']['median_time_uncertainty_s']:.2f} s); ROS stamps not mixed in",
        "coverage": metrics["coverage"],
        "lateral_error": metrics["cross_track"],
        "altitude": {"commanded_m": sorted({t["up_m"] for t in norm["targets"] if t["operation"] != "land"}),
                     "takeoff_reached_error_m": (takeoff.get("computed_by_executor") or {}).get("altitude_error_m"),
                     "cruise_reads": len(cruise_up),
                     "cruise_mean_m": statistics.mean(cruise_up) if cruise_up else None,
                     "cruise_min_max_m": [min(cruise_up), max(cruise_up)] if cruise_up else None,
                     "takeoff_step": metrics["takeoff_step"]},
        "trajectory": {"sampled_path_3d_m_lower_bound": round(path_lower_bound, 3),
                       "planned_offsets_m": norm["planned_local"], "commanded_targets": norm["targets"]},
        "timing": metrics["segments"],
        "waypoint_tracking": metrics["arrival_errors"],
        "final_error": {"return_home_horizontal_error_m": next((x["horizontal_error_m"] for x in metrics["arrival_errors"]
                                                               if x["event"] == "RETURN_HOME_REACHED"), None),
                        "landed": {k: final.get(k) for k in ("armed", "flying")}},
        "events": [{"t_s": e["t_s"], "code": e["event_code"]} for e in norm["events"]],
        "limits": ["sparse reads (median gap ~9 s, max ~80 s): no continuous trajectory, no dynamics identification",
                   "velocity, battery and attitude angles were not recorded",
                   "segment windows include executor confirmations/waits: upper bounds, not flight times",
                   "SITL (simulation), not a physical flight"]}
    return report


def markdown(r: dict) -> str:
    lat, alt = r["lateral_error"], r["altitude"]
    rows = "\n".join(f"| {w['event']} | {w['horizontal_error_m']:.3f} | {w['executor_horizontal_error_m']:.3f} | "
                     f"{w['difference_m']:.5f} |" for w in r["waypoint_tracking"])
    seg = "\n".join(f"| {s['operation']} → {s['to_target']} | {s['length_m']:.2f} | {s['command_to_next_command_s']:.1f} |"
                    for s in r["timing"])
    return (f"# Trajectory report (UAVbook method) — {r['run_id']} ({r['data_domain']})\n\n"
            f"Frame: {r['frame']}. Time: {r['time_axis']}.\n\n"
            f"| Metric | Value |\n|---|---|\n"
            f"| Cross-track RMSE / max (m) | {lat['rmse_m']:.3f} / {lat['max_m']:.3f} |\n"
            f"| Commanded altitude (m) | {alt['commanded_m']} |\n"
            f"| Takeoff reached error (m, executor) | {alt['takeoff_reached_error_m']} |\n"
            f"| Cruise altitude mean, range (m) | {alt['cruise_mean_m']:.2f}, {alt['cruise_min_max_m']} |\n"
            f"| Takeoff step identifiable | {alt['takeoff_step']['identifiable']} |\n"
            f"| Sampled 3D path, lower bound (m) | {r['trajectory']['sampled_path_3d_m_lower_bound']} |\n"
            f"| Return-home horizontal error (m) | {r['final_error']['return_home_horizontal_error_m']} |\n\n"
            f"## Waypoint tracking (independent reproduction)\n\n| Event | Ours (m) | Executor (m) | Difference (m) |\n"
            f"|---|---|---|---|\n{rows}\n\n## Segment windows (upper bounds)\n\n| Segment | Length (m) | Command→next "
            f"command (s) |\n|---|---|---|\n{seg}\n\n## Limits\n\n" + "\n".join(f"- {x}" for x in r["limits"]) + "\n")


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--dataset", type=Path, required=True)
    p.add_argument("--execution", required=True)
    p.add_argument("--run", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        raise SystemExit("--out must be new or empty")
    a.out.mkdir(parents=True, exist_ok=True)
    r = build(a.dataset, a.execution, a.run)
    (a.out / "report.json").write_text(json.dumps(r, indent=1) + "\n")
    (a.out / "report.md").write_text(markdown(r))
    print(markdown(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
