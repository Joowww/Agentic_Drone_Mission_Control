"""P3. Mission evidence -> normalization -> time series -> CSV for PlotJuggler (and the same rows for metrics).

Input: the TFG telemetry dataset (``tfg.mission-telemetry-dataset/0.2.1``, normalized JSONL of past SITL runs). The
dataset already separates clocks, frames and data classes; this module keeps those separations:

* Time axis: HOST_UTC of the executor host. A value was read during a CLI call [host_utc_start, host_utc_end]; the
  instant the autopilot produced it is unknown inside that interval, so each row uses the interval midpoint and
  carries ``t_unc_s`` = half-width. t = 0 is the start of this vehicle's first command (declared in the manifest).
* ROS header stamps (``ROS_HEADER_STAMP``) are a different clock with no recorded correspondence to host UTC: they
  go to a separate file with its own axis and are never merged into the HOST_UTC series.
* Frame: local north/east/up in metres around the SIMULATION home, i.e. the executor's own commanded return point
  (``return_home`` target), with the executor's linear model (mission_control.domain.mission_mapper, 111320 m/deg and
  cos(latitude)). Up = altitude AMSL minus the AMSL altitude of the first position read (on the ground, disarmed).
* Planned targets: the mission's declared waypoints mapped with the same TFG function; commanded targets: the exact
  arguments of each ``navigate``/``return_home`` command. Both are kept; their difference is a consistency check.
* Absent signals stay absent: velocity, battery and attitude angles are not in the source. A horizontal speed is
  *derived* from consecutive position reads and labelled as such.

All CSVs are fully numeric with no empty cell (so the CSV loader does not have to guess), first column ``t_s``.
"""
from __future__ import annotations

import csv
from datetime import datetime
import hashlib
import io
import json
import math
from pathlib import Path


from mission_control.domain.mission_mapper import METERS_PER_DEGREE_LATITUDE

EVENT_CODES = {"guided": 1, "arm": 2, "takeoff": 3, "navigate": 4, "return_home": 5, "land": 6,
               "SEQUENCE_ADMITTED": 10, "J4_START_FINISHED": 11, "J4_STOP_STARTED": 12, "EXECUTION_FINISHED": 13}


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def local_offset(home_lat, home_lon, lat, lon):
    """North/east metres of (lat, lon) from home, with the TFG executor's linear model."""
    north = (lat - home_lat) * METERS_PER_DEGREE_LATITUDE
    east = (lon - home_lon) * METERS_PER_DEGREE_LATITUDE * math.cos(math.radians(home_lat))
    return north, east


def load_run(dataset_dir: Path, execution_id: str, run_id: str) -> dict:
    base = Path(dataset_dir) / "normalized" / execution_id
    pick = lambda rows: [r for r in rows if r.get("run_id") == run_id]  # noqa: E731
    return {"execution": json.loads((base / "execution.json").read_text()),
            "samples": pick(_jsonl(base / "samples.jsonl")), "commands": pick(_jsonl(base / "commands.jsonl")),
            "events": pick(_jsonl(base / "events.jsonl")), "planned": pick(_jsonl(base / "planned.jsonl")),
            "base": base, "run_id": run_id, "execution_id": execution_id}


def _mid(time: dict) -> tuple[datetime, float]:
    a, b = _utc(time["host_utc_start"]), _utc(time["host_utc_end"])
    if b < a:
        raise ValueError("host_utc_end before host_utc_start")
    return a + (b - a) / 2, (b - a).total_seconds() / 2


def normalize(run: dict) -> dict:
    commands = sorted(run["commands"], key=lambda c: c["time"]["host_utc_start"])
    if not commands:
        raise ValueError("no timed command: cannot fix the time origin")
    vehicle = {r.get("vehicle_id") for r in run["samples"] + commands} - {None}
    if len(vehicle) != 1:
        raise ValueError(f"one vehicle per run expected, got {sorted(vehicle)}")
    t0 = _utc(commands[0]["time"]["host_utc_start"])
    rth = [c for c in commands if c["operation"] == "return_home"]
    if len(rth) != 1:
        raise ValueError("the simulation home is the executor's single return_home target; found "
                         f"{len(rth)} return_home commands")
    home_lat, home_lon = rth[0]["parameters"]["args"][0], rth[0]["parameters"]["args"][1]
    positions = sorted((s for s in run["samples"] if s["signal"] == "position" and s["values"]),
                       key=lambda s: s["time"]["host_utc_start"])
    if not positions:
        raise ValueError("no position read")
    home_alt = positions[0]["values"]["altitude_amsl_m"]
    status_rows = sorted((s for s in run["samples"] if s["signal"] == "status" and s["values"]),
                         key=lambda s: s["time"]["host_utc_start"])

    def rel(moment):
        return (moment - t0).total_seconds()

    targets = []   # (t_start_s, index, north, east, up, operation)
    for c in commands:
        op, args = c["operation"], c["parameters"]["args"]
        t = rel(_utc(c["time"]["host_utc_start"]))
        if op == "takeoff":
            targets.append((t, len(targets), 0.0, 0.0, float(args[0]), op))
        elif op in ("navigate", "return_home"):
            n, e = local_offset(home_lat, home_lon, args[0], args[1])
            targets.append((t, len(targets), n, e, float(args[2]), op))
        elif op == "land":
            targets.append((t, len(targets), targets[-1][2] if targets else 0.0,
                            targets[-1][3] if targets else 0.0, 0.0, op))

    pos_rows, track_rows = [], []
    for s in positions:
        mid, unc = _mid(s["time"])
        v = s["values"]
        n, e = local_offset(home_lat, home_lon, v["latitude"], v["longitude"])
        up = v["altitude_amsl_m"] - home_alt
        t = rel(mid)
        pos_rows.append({"t_s": t, "t_unc_s": unc, "north_m": n, "east_m": e, "up_m": up,
                         "alt_amsl_m": v["altitude_amsl_m"]})
        active = [x for x in targets if x[0] <= t]
        if active:
            tgt = active[-1]
            prev = active[-2] if len(active) > 1 else (None, None, 0.0, 0.0, 0.0, "ground")
            from observability.obs.uav_metrics import segment_errors
            seg = segment_errors((n, e, up), (prev[2], prev[3], prev[4]), (tgt[2], tgt[3], tgt[4]))
            track_rows.append({"t_s": t, "t_unc_s": unc, "target_index": tgt[1], "target_north_m": tgt[2],
                               "target_east_m": tgt[3], "target_up_m": tgt[4],
                               "dist_h_to_target_m": math.hypot(n - tgt[2], e - tgt[3]),
                               "dist_v_to_target_m": up - tgt[4], "cross_track_m": seg["cross_track_m"],
                               "along_track_frac": seg["along_track_frac"]})
    status = []
    for s in status_rows:
        mid, unc = _mid(s["time"])
        v = s["values"]
        status.append({"t_s": rel(mid), "t_unc_s": unc, "armed": int(bool(v["armed"])), "flying": int(bool(v["flying"])),
                       "mode": int(v["mode"]), "failsafe_active": int(bool(v["failsafe_active"])),
                       "external_control": int(bool(v["external_control"]))})
    ros_status = []
    stamps = [(s, s["time"].get("ros_header_stamp")) for s in status_rows]
    stamps = [(s, st) for s, st in stamps if st]
    if stamps:
        r0 = stamps[0][1]["sec"] + stamps[0][1]["nanosec"] / 1e9
        for s, st in stamps:
            v = s["values"]
            ros_status.append({"t_ros_s": st["sec"] + st["nanosec"] / 1e9 - r0, "armed": int(bool(v["armed"])),
                               "flying": int(bool(v["flying"])), "mode": int(v["mode"])})
    derived = []
    for a, b in zip(pos_rows, pos_rows[1:]):
        dt = b["t_s"] - a["t_s"]
        if dt > 0:
            derived.append({"t_s": (a["t_s"] + b["t_s"]) / 2, "dt_s": dt,
                            "speed_h_derived_mps": math.hypot(b["north_m"] - a["north_m"], b["east_m"] - a["east_m"]) / dt,
                            "t_unc_s": a["t_unc_s"] + b["t_unc_s"]})
    events = []
    for c in commands:
        a = _utc(c["time"]["host_utc_start"])
        b = _utc(c["time"]["host_utc_end"])
        events.append({"t_s": rel(a), "t_end_s": rel(b), "event_code": EVENT_CODES[c["operation"]],
                       "confirmed": int(bool(c.get("confirmed")))})
    planned = sorted(run["planned"], key=lambda p: p["order"])
    mission_home = planned[0]
    planned_local = []
    for p in planned[1:]:
        n, e = local_offset(mission_home["latitude"], mission_home["longitude"], p["latitude"], p["longitude"])
        planned_local.append({"order": p["order"], "north_m": n, "east_m": e, "up_m": p["altitude_m"]})
    return {"vehicle_id": vehicle.pop(), "t0_utc": t0.isoformat(), "home": {"lat": home_lat, "lon": home_lon,
            "alt_amsl_m": home_alt, "basis": "executor return_home target; altitude of first position read"},
            "targets": [{"t_s": t, "index": i, "north_m": n, "east_m": e, "up_m": u, "operation": op}
                        for t, i, n, e, u, op in targets],
            "planned_local": planned_local, "positions": pos_rows, "tracking": track_rows, "status": status,
            "status_ros_clock": ros_status, "derived_speed": derived, "events": events}


def to_csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0].keys()), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        if any(v is None or (isinstance(v, float) and not math.isfinite(v)) for v in row.values()):
            raise ValueError(f"non-numeric or missing cell in {row}")
        writer.writerow({k: (f"{v:.6f}" if isinstance(v, float) else v) for k, v in row.items()})
    return out.getvalue()


FILES = {"positions": "positions.csv", "tracking": "tracking.csv", "status": "status.csv",
         "status_ros_clock": "status_ros_clock.csv", "derived_speed": "derived_speed.csv", "events": "events.csv"}


def export(normalized: dict, out_dir: Path, *, provenance: dict) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for key, name in FILES.items():
        text = to_csv(normalized[key])
        if not text:
            continue
        (out_dir / name).write_text(text, encoding="utf-8")
        files[name] = {"sha256": hashlib.sha256(text.encode()).hexdigest(), "rows": len(normalized[key]),
                       "clock": "ROS_HEADER_STAMP (relative to first stamp; NOT host UTC)" if key == "status_ros_clock"
                       else "HOST_UTC midpoint of the read interval, seconds from t0",
                       "derived": key == "derived_speed"}
    manifest = {"schema": "tfg.obs.telemetry-series/1", "vehicle_id": normalized["vehicle_id"],
                "t0_utc": normalized["t0_utc"], "t0_basis": "host_utc_start of the vehicle's first command",
                "frame": "local north/east/up metres around the simulation home (executor return_home target); "
                         "up relative to the AMSL altitude of the first position read",
                "home": normalized["home"], "units": {"t_s": "s", "*_m": "m", "*_mps": "m/s", "mode": "ArduCopter mode number",
                                                     "armed/flying/failsafe_active/external_control": "0/1"},
                "event_codes": EVENT_CODES, "targets": normalized["targets"],
                "planned_local": normalized["planned_local"], "files": files,
                "absent_signals": ["velocity (not recorded; derived_speed.csv is computed from position reads)",
                                   "battery", "attitude angles (quaternion kept in the dataset, not converted)"],
                "provenance": provenance}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return manifest
