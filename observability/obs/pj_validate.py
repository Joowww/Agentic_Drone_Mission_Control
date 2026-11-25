"""Automated validation of a PlotJuggler export (CSV + manifest + layout) against its schema AND its source dataset.

    python -B -m observability.obs.pj_validate <export_dir> [<dataset_dir> <execution_id> <run_id>]

Every check is PASS/FAIL with its evidence. The result never claims PlotJuggler compatibility: ``plotjuggler_load`` is
always NOT_VERIFIED until the real program opens the files (no GUI here; downloading the binary was refused).
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

SCHEMA = {
    "positions.csv": ["t_s", "t_unc_s", "north_m", "east_m", "up_m", "alt_amsl_m"],
    "tracking.csv": ["t_s", "t_unc_s", "target_index", "target_north_m", "target_east_m", "target_up_m",
                     "dist_h_to_target_m", "dist_v_to_target_m", "cross_track_m", "along_track_frac"],
    "status.csv": ["t_s", "t_unc_s", "armed", "flying", "mode", "failsafe_active", "external_control"],
    "status_ros_clock.csv": ["t_ros_s", "armed", "flying", "mode"],
    "derived_speed.csv": ["t_s", "dt_s", "speed_h_derived_mps", "t_unc_s"],
    "events.csv": ["t_s", "t_end_s", "event_code", "confirmed"],
}
RANGES = {"up_m": (-5, 150), "t_unc_s": (0, 30), "armed": (0, 1), "flying": (0, 1), "failsafe_active": (0, 1),
          "external_control": (0, 1), "confirmed": (0, 1), "dist_h_to_target_m": (0, 5000), "cross_track_m": (0, 5000),
          "speed_h_derived_mps": (0, 50), "mode": (0, 30)}


def _rows(path):
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8"))))


def validate(export_dir, dataset=None) -> dict:
    d = Path(export_dir)
    checks = []
    add = lambda name, ok, detail="": checks.append({"check": name, "result": "PASS" if ok else "FAIL",  # noqa: E731
                                                     "detail": detail})
    manifest = json.loads((d / "manifest.json").read_text())
    add("manifest_declares_frame_t0_units", all(manifest.get(k) for k in ("frame", "t0_utc", "t0_basis", "units")))
    for name, columns in SCHEMA.items():
        path = d / name
        if name not in manifest["files"]:
            add(f"{name}:present", False, "not in manifest")
            continue
        add(f"{name}:sha256", hashlib.sha256(path.read_bytes()).hexdigest() == manifest["files"][name]["sha256"])
        rows = _rows(path)
        add(f"{name}:header", rows[0] == columns, f"{rows[0]}")
        cells = [c for r in rows[1:] for c in r]
        def _finite(cell):
            try:
                return cell != "" and math.isfinite(float(cell))
            except ValueError:
                return False
        numeric = all(_finite(c) for c in cells)
        add(f"{name}:numeric_no_empty", numeric)
        add(f"{name}:row_count", len(rows) - 1 == manifest["files"][name]["rows"])
        if numeric:
            times = [float(r[0]) for r in rows[1:]]
            add(f"{name}:time_nondecreasing", times == sorted(times))
            for i, col in enumerate(columns):
                if col in RANGES:
                    lo, hi = RANGES[col]
                    bad = [float(r[i]) for r in rows[1:] if not lo <= float(r[i]) <= hi]
                    add(f"{name}:{col}_in_range", not bad, f"{bad[:3]}")
        clock = manifest["files"][name]["clock"]
        add(f"{name}:clock_declared_and_separated",
            ("ROS_HEADER_STAMP" in clock) == (name == "status_ros_clock.csv") and ("t_s" not in rows[0]) ==
            (name == "status_ros_clock.csv"), clock)
    layouts = list(d.glob("*.pj4.xml"))
    if layouts:
        root = ET.parse(layouts[0]).getroot()
        add("layout:format", root.attrib.get("format") == "PlotJuggler" and root.attrib.get("pj4_version") == "4")
        missing = []
        for curve in root.iter("curve"):
            src, col = curve.attrib["topic"].split("/", 1)
            if f"{src}.csv" not in SCHEMA or col not in SCHEMA[f"{src}.csv"]:
                missing.append(curve.attrib["topic"])
        add("layout:curves_reference_exported_columns", not missing, f"{missing}")
    if dataset is not None:
        from observability.obs import telemetry
        run = telemetry.load_run(*dataset)
        n_pos = sum(1 for s in run["samples"] if s["signal"] == "position" and s["values"])
        n_status = sum(1 for s in run["samples"] if s["signal"] == "status" and s["values"])
        add("source:position_reads_match", n_pos == manifest["files"]["positions.csv"]["rows"], f"{n_pos}")
        add("source:status_reads_match", n_status == manifest["files"]["status.csv"]["rows"], f"{n_status}")
        norm = telemetry.normalize(run)
        first = _rows(d / "positions.csv")[1]
        try:
            same = all(abs(float(first[i]) - norm["positions"][0][k]) < 1e-5 for i, k in enumerate(SCHEMA["positions.csv"]))
        except (ValueError, IndexError):
            same = False                    # a corrupted cell is a failed check, never a crash of the validator
        add("source:first_position_recomputed", same)
        add("source:commanded_targets_match_manifest", norm["targets"] == manifest["targets"])
    failed = [c for c in checks if c["result"] == "FAIL"]
    return {"schema": "tfg.obs.plotjuggler-validation/1", "checks": checks, "passed": len(checks) - len(failed),
            "failed": len(failed), "content_and_schema": "PASS" if not failed else "FAIL",
            "plotjuggler_load": "NOT_VERIFIED (requires opening the files in PlotJuggler 4.1)"}


if __name__ == "__main__":
    args = sys.argv[1:]
    report = validate(args[0], tuple(args[1:4]) if len(args) == 4 else None)
    print(json.dumps(report, indent=1))
    raise SystemExit(0 if report["failed"] == 0 else 1)
