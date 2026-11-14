"""Consolidated UAVbook-method metrics over EVERY recorded run of the sealed telemetry dataset (no new flight).

    python -B -m observability.obs.trajectory_batch --dataset <pilot_v0_2_1> --out <new dir>

For each execution of the dataset: the runs that have timed commands and position reads get the reproducible
trajectory report (observability.obs.trajectory_report, unchanged); executions with events only are listed as
NO_TRAJECTORY with what they do contain. The pooled cross-track RMSE uses every navigation read of every run; nothing
is interpolated, estimated or filled in. Historical per-run reports are recomputed, never edited.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from observability.obs import telemetry, trajectory_report, uav_metrics


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()] if path.exists() else []


def build(dataset: Path) -> dict:
    runs, empty = [], []
    for ex in sorted(p for p in (Path(dataset) / "normalized").iterdir() if p.is_dir()):
        meta = json.loads((ex / "execution.json").read_text())
        commands = _jsonl(ex / "commands.jsonl")
        run_ids = sorted({c.get("run_id") for c in commands if c.get("run_id")})
        if not run_ids:
            empty.append({"execution_id": ex.name, "family_id": meta.get("family_id"),
                          "execution_kind": meta.get("execution_kind"), "data_domain": meta.get("data_domain"),
                          "status": "NO_TRAJECTORY", "contains": {"events": len(_jsonl(ex / "events.jsonl")),
                                                                   "commands": 0, "samples": len(_jsonl(ex / "samples.jsonl"))}})
            continue
        for run in run_ids:
            rep = trajectory_report.build(Path(dataset), ex.name, run)
            norm = telemetry.normalize(telemetry.load_run(Path(dataset), ex.name, run))
            nav = [r for r in norm["tracking"]
                   if norm["targets"][int(r["target_index"])]["operation"] in ("navigate", "return_home")]
            runs.append({"execution_id": ex.name, "run_id": run, "family_id": meta.get("family_id"),
                         "data_domain": rep["data_domain"], "vehicle_id": rep["vehicle_id"],
                         "position_reads": rep["coverage"]["position_reads"],
                         "median_gap_s": round(rep["coverage"]["median_gap_s"], 3),
                         "max_gap_s": round(rep["coverage"]["max_gap_s"], 3),
                         "nav_reads": len(nav), "cross_track_rmse_m": rep["lateral_error"]["rmse_m"],
                         "cross_track_max_m": rep["lateral_error"]["max_m"],
                         "commanded_altitude_m": rep["altitude"]["commanded_m"],
                         "cruise_mean_m": rep["altitude"]["cruise_mean_m"], "cruise_min_max_m": rep["altitude"]["cruise_min_max_m"],
                         "takeoff_step_identifiable": rep["altitude"]["takeoff_step"]["identifiable"],
                         "arrival_errors_m": [round(w["horizontal_error_m"], 4) for w in rep["waypoint_tracking"]],
                         "arrival_reproduction_max_diff_m": max((w["difference_m"] for w in rep["waypoint_tracking"]
                                                                 if w["difference_m"] is not None), default=None),
                         "path_3d_lower_bound_m": rep["trajectory"]["sampled_path_3d_m_lower_bound"],
                         "landed": rep["final_error"]["landed"], "_nav_cross_track": [r["cross_track_m"] for r in nav]})
    pooled = [x for r in runs for x in r.pop("_nav_cross_track")]
    return {"schema": "tfg.obs.trajectory-batch/1", "dataset": str(dataset), "method": "UAVbook (Beard & McLain) ch.10 "
            "cross-track; step response only where identifiable", "runs": runs, "executions_without_trajectory": empty,
            "pooled": {"runs": len(runs), "nav_reads": len(pooled), "cross_track_rmse_m": uav_metrics.rmse(pooled),
                       "cross_track_max_m": max(pooled, default=None)},
            "limits": ["sparse reads: no continuous trajectory, no dynamics identification",
                       "velocity, battery and attitude angles were not recorded",
                       "SITL (simulation), not a physical flight",
                       "two runs of one mission family: not a statistical sample"]}


def markdown(r: dict) -> str:
    lines = ["# Consolidated trajectory metrics (UAVbook method, recorded SITL only)", "",
             "| Execution | Run | Reads | Median gap (s) | Nav reads | Cross-track RMSE / max (m) | Cruise mean (m) "
             "| Commanded (m) | Arrival errors (m) | Reproduction max diff (m) | Take-off step |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for x in r["runs"]:
        lines.append(f"| {x['execution_id'][:12]} | {x['run_id'][:8]} | {x['position_reads']} | {x['median_gap_s']} | "
                     f"{x['nav_reads']} | {x['cross_track_rmse_m']:.3f} / {x['cross_track_max_m']:.3f} | "
                     f"{x['cruise_mean_m']:.3f} | {x['commanded_altitude_m']} | {x['arrival_errors_m']} | "
                     f"{x['arrival_reproduction_max_diff_m']:.6f} | "
                     f"{'identifiable' if x['takeoff_step_identifiable'] else 'NOT identifiable'} |")
    p = r["pooled"]
    lines += ["", f"Pooled over {p['runs']} runs, {p['nav_reads']} navigation reads: cross-track RMSE "
                  f"{p['cross_track_rmse_m']:.3f} m, max {p['cross_track_max_m']:.3f} m.", "",
              "Executions without a trajectory (events only, nothing filled in):", ""]
    lines += [f"- {e['execution_id']} ({e['family_id']}, {e['execution_kind']}): {e['contains']}"
              for e in r["executions_without_trajectory"]]
    lines += ["", "Limits:", *[f"- {x}" for x in r["limits"]], ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        raise SystemExit("--out must be new or empty")
    a.out.mkdir(parents=True, exist_ok=True)
    r = build(a.dataset)
    (a.out / "trajectory_batch.json").write_text(json.dumps(r, indent=1, sort_keys=True) + "\n")
    (a.out / "trajectory_batch.md").write_text(markdown(r))
    print(markdown(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
