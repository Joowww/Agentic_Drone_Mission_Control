"""Rebuild the record of a multi-vehicle run whose supervisor died (run.partial.json without run.json).

    python -m mission_control.execution.sitl_recover <run_dir> [--telemetry <dir>] [--observer <vehicle>=<dir> ...]

Writes <run_dir>/run.recovered.json. Never writes run.json and never fabricates an outcome:
  * a vehicle the coordinator had already closed keeps its recorded result;
  * a vehicle that was executing becomes INTERRUPTED, with the last state its own autopilot reported in
    <telemetry>/<vehicle>.events.jsonl (mode, armed, last STATUSTEXT, last waypoint) and when it was reported;
  * passive observer records (sitl_observe) taken after the crash are attached as later observations, with their
    hashes; they describe what the autopilot did by itself (e.g. a failsafe RTL) and never turn into COMPLETED;
  * a planned vehicle the coordinator never reached is NOT_STARTED;
  * the global state is INTERRUPTED_SUPERVISOR_LOST.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

SCHEMA = "tfg.multiagent.multi-vehicle-run-recovered/1"
CLOSED = {"COMPLETED", "FAILED", "REFUSED", "BLOCKED_DEPENDENCY", "INCOMPLETE", "TIMEOUT", "CANCELLED",
          "COMMUNICATION_LOST"}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            rows.append({"event": "UNREADABLE_LINE"})          # a line cut by the crash: counted, never guessed
    return rows


def last_observed(events: list[dict]) -> dict:
    modes = [e for e in events if e.get("event") == "MODE"]
    texts = [e for e in events if e.get("event") == "STATUSTEXT"]
    wps = [e for e in events if e.get("event") in ("WAYPOINT", "LAND_APPROACH")]
    return {"t": events[-1].get("t") if events else None,
            "mode": modes[-1].get("custom_mode") if modes else None,
            "armed": modes[-1].get("armed") if modes else None,
            "mode_observed_at_t": modes[-1].get("t") if modes else None,
            "last_statustext": texts[-1].get("text") if texts else None,
            "last_waypoint": wps[-1] if wps else None,
            "unreadable_lines": sum(1 for e in events if e.get("event") == "UNREADABLE_LINE")}


def recover(run_dir: Path, telemetry: Path | None = None, observers: dict | None = None) -> dict:
    run_dir = Path(run_dir)
    if (run_dir / "run.json").exists():
        raise SystemExit(f"{run_dir} has run.json: the run ended normally, nothing to recover")
    partial_path = run_dir / "run.partial.json"
    if not partial_path.exists():
        raise SystemExit(f"{run_dir} has no run.partial.json: no recorded decisions to recover from")
    partial = json.loads(partial_path.read_bytes())
    telemetry = Path(telemetry) if telemetry else run_dir.parent.parent / "telemetry" / partial["execution_id"]
    vehicles, sources = {}, {"run.partial.json": _sha(partial_path)}
    for vid, rec in partial["vehicles"].items():
        out = dict(rec)
        ev = telemetry / f"{vid}.events.jsonl"
        if rec.get("status") in CLOSED:
            out["recovery"] = "RECORDED_BY_COORDINATOR"
        else:
            out["status_at_interruption"] = rec.get("status")
            out["status"] = "INTERRUPTED"
            out["recovery"] = "LAST_AUTOPILOT_OBSERVATION" if ev.exists() else "NO_OBSERVATION_AVAILABLE"
        if ev.exists():
            out["last_observed"] = last_observed(_jsonl(ev))
            sources[f"telemetry/{ev.name}"] = _sha(ev)
        obs = (observers or {}).get(vid)
        if obs:
            f = Path(obs) / "observer.jsonl"
            rows = _jsonl(f)
            modes = [r for r in rows if r.get("event") == "MODE"]
            out["after_interruption"] = {
                "source": "passive observer (no heartbeat, no command)", "path": str(f), "sha256": _sha(f),
                "modes": [(r["t"], r["custom_mode"], r["armed"]) for r in modes],
                "statustext": [r["text"] for r in rows if r.get("event") == "STATUSTEXT"][-10:],
                "final": modes[-1] if modes else None}
        vehicles[vid] = out
    preadmitted = {d.get("vehicle_id") for d in partial["decisions"] if d.get("decision") == "PREADMISSION_STARTED"}
    for vid in partial.get("planned_vehicles", []):
        if vid in vehicles:
            continue
        out = {"vehicle_id": vid, "status": "NOT_STARTED", "recovery": "NEVER_REACHED_BY_COORDINATOR",
               "read_only_preadmission_started": vid in preadmitted}
        ev = telemetry / f"{vid}.events.jsonl"
        if ev.exists():                       # a pre-admitted vehicle: its link was open, read-only
            out["last_observed"] = last_observed(_jsonl(ev))
            sources[f"telemetry/{ev.name}"] = _sha(ev)
        vehicles[vid] = out
    record = {"schema": SCHEMA, "global": "INTERRUPTED_SUPERVISOR_LOST", "execution_id": partial["execution_id"],
              "mission_id": partial["mission_id"], "data_kind": partial.get("data_kind"),
              "execution_backend": partial.get("execution_backend"),
              "last_decision": partial["decisions"][-1] if partial["decisions"] else None,
              "decisions": partial["decisions"], "vehicles": vehicles, "sources_sha256": sources,
              "note": "Reconstructed after the supervisor stopped. Not a completion record: vehicles that were "
                      "executing are INTERRUPTED whatever their autopilot did afterwards."}
    (run_dir / "run.recovered.json").write_text(json.dumps(record, indent=2, default=str) + "\n")
    return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--telemetry")
    ap.add_argument("--observer", action="append", default=[], metavar="VEHICLE=DIR")
    args = ap.parse_args(argv)
    observers = dict(o.split("=", 1) for o in args.observer)
    rec = recover(Path(args.run_dir), args.telemetry and Path(args.telemetry), observers)
    print(json.dumps({"global": rec["global"], "vehicles": {k: v["status"] for k, v in rec["vehicles"].items()}},
                     indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
