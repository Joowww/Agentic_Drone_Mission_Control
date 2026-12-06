"""Re-verify a recorded multi-vehicle run from its files (read-only; nothing is executed or rewritten).

    python -m mission_control.execution.sitl_verify <run_dir> --mission <mission_dir> [--telemetry <dir>]

Checks, each reported separately:
  * the run record: run.json, or run.recovered.json (never upgraded to a completion);
  * trace files against run.json files_sha256;
  * telemetry files (tlog, events, completion report) against each vehicle's evidence_sha256, when recorded;
  * every file of this run sealed in the evidence folder's SHA256SUMS* files (at least one source of hashes);
  * plans: the mission's .plan bytes against the plan_sha256 the run executed;
  * copter completion: the recorded completion report is re-judged with the same contract the coordinator used
    (completion.assess_copter_execution), so a COMPLETED copter must still be CONFIRMED_OBSERVATIONS;
  * speed: a vehicle whose legs exceeded the absolute limit is never reported WITHIN_LIMIT.
Exit 0 only if every check passes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

from mission_control.execution.completion import assess_copter_execution


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(run_dir: Path, mission_dir: Path, telemetry: Path | None = None) -> dict:
    run_dir, mission_dir = Path(run_dir), Path(mission_dir)
    record = run_dir / "run.json" if (run_dir / "run.json").exists() else run_dir / "run.recovered.json"
    run = json.loads(record.read_bytes())
    telemetry = Path(telemetry) if telemetry else run_dir.parent.parent / "telemetry" / run["execution_id"]
    manifest = json.loads((mission_dir / "manifest.json").read_bytes())
    plans = {v["vehicle_id"]: mission_dir / v["plan"]["path"] for v in manifest["vehicles"]}
    checks = []

    def check(name, ok, detail=None):
        checks.append({"check": name, "ok": bool(ok), **({"detail": detail} if detail is not None else {})})

    check("record", True, record.name)
    check("mission", manifest["mission_id"] == run["mission_id"], manifest["mission_id"])
    for name, digest in (run.get("files_sha256") or {}).items():
        f = run_dir / name
        check(f"trace:{name}", f.exists() and _sha(f) == digest)
    for vid, rec in run["vehicles"].items():
        for name, digest in (rec.get("evidence_sha256") or {}).items():
            f = telemetry / name
            check(f"telemetry:{name}", f.exists() and _sha(f) == digest)
        if rec.get("plan_sha256") and vid in plans:
            check(f"plan:{vid}", _sha(plans[vid]) == rec["plan_sha256"])
        result = rec.get("result") or {}
        if rec.get("status") == "COMPLETED" and (rec.get("binding") or {}).get("vehicle_class") == "ArduCopter" \
                and run.get("data_kind") == "REAL_SITL":
            verdict = assess_copter_execution(plans[vid].read_bytes(), result, mission_id=run["mission_id"],
                                              vehicle_id=vid, execution_id=run["execution_id"],
                                              data_kind="REAL_SITL", evidence_root=telemetry.parent)
            check(f"completion:{vid}", verdict["status"] == "CONFIRMED_OBSERVATIONS", verdict["errors"])
        legs = [s for s in result.get("steps", []) if "within_absolute_limit" in s]
        if legs:
            exceeded = [s["step"] for s in legs if not s["within_absolute_limit"]]
            reported = result.get("speed_compliance")
            check(f"speed:{vid}", (reported == "WITHIN_LIMIT") == (not exceeded),
                  {"reported": reported, "legs_over_limit": exceeded})
    # seals of the evidence folder (SHA256SUMS*): every sealed file of this run and its telemetry must still match
    base = run_dir.parent.parent
    prefixes = (f"runs/{run_dir.name}/", f"telemetry/{run['execution_id']}/")
    sealed = 0
    for seal in sorted(base.glob("SHA256SUMS*")):
        for line in seal.read_text().splitlines():
            digest, name = line.split(maxsplit=1)
            name = name.removeprefix("./")
            if name.startswith(prefixes):
                sealed += 1
                f = base / name
                check(f"seal:{seal.name}:{name}", f.exists() and _sha(f) == digest)
    check("sealed_or_hashed", sealed > 0 or any(r.get("evidence_sha256") for r in run["vehicles"].values()),
          {"sealed_files": sealed})
    ok = all(c["ok"] for c in checks)
    return {"run": run_dir.name, "global": run["global"], "verified": ok, "checks": checks}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--mission", required=True)
    ap.add_argument("--telemetry")
    args = ap.parse_args(argv)
    out = verify(Path(args.run_dir), Path(args.mission), args.telemetry and Path(args.telemetry))
    print(json.dumps(out, indent=2))
    return 0 if out["verified"] else 1


if __name__ == "__main__":
    sys.exit(main())
