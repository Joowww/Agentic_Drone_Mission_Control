"""End-to-end adaptation scenarios: observation contract -> bridge -> MissionAdaptation (real engine) -> timeline.

    python -m multiagent.supervisor.adaptation_scenarios --out DIR

Every scenario plans with the real Supervisor, EXECUTES drone_01's task with the deterministic adapter (simulated
kinematics, not SITL; the coordinator records the result) and reads that result back as REPLAY_RECORDED_SIMULATED.
What is not observed by anything is declared, and labelled SYNTHETIC: availability, battery, link, the position of
vehicles that did not move. The engine event is therefore SYNTHETIC (weakest provenance wins). No MAVLink, no SITL,
no model call, no approval beyond offline TEST_FIXTURE records used to prove revocation.

  nominal               drone_01 done, everything else available     -> CONTINUE_MONITORING (no new plan)
  A drone-unavailable   drone_01 done, drone_02 declared unavailable -> pending tasks only, new version, v1 superseded
  B no-viable-option    as A, drone_01 declared at its battery reserve -> alternatives rejected, no version, no commands
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from mission_control.execution import coordinator as mv
from mission_control.supervisor import adaptation_bridge as ab
from mission_control.interfaces.cli.preparation_demo import (
    SCENARIO,
    fixture_records,
    planning_bundle,
)
from mission_control.observation.adapter import Sequencer

CASES = {
    "nominal": {"title": "Misión nominal: drone_01 completado y el resto disponible", "battery_01": 80.0, "drone_02_available": True},
    "A-drone-unavailable": {"title": "A · drone_02 deja de estar disponible tras completar drone_01", "battery_01": 80.0,
                            "drone_02_available": False},
    "B-no-viable-option": {"title": "B · drone_02 no disponible y drone_01 en su reserva de batería", "battery_01": 20.0,
                           "drone_02_available": False},
}


def build(out: Path, case: str) -> dict:
    spec = CASES[case]
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    planning_bundle(out / "plan")
    mission = out / "plan/mission"
    man = json.loads((mission / "manifest.json").read_bytes())
    # 1) drone_01 really executes its task on the deterministic adapter (only drone_01 has an offline approval)
    ex = mv.new_execution_id()
    approvals = fixture_records(man, ex, datetime.now(timezone.utc))
    run = mv.run_mission(mission, mv.DeterministicSimAdapter(), {"drone_01": approvals["drone_01"]}, execution_id=ex,
                         out_root=out / "execution", rover_profile="SITL_NATIVE")
    seq = Sequencer()
    records = ab.snapshots_from_recorded_run(Path(run["run_dir"]), mission, seq=seq, root=out)
    # 2) what nothing observed is declared (SYNTHETIC), per vehicle, with the same identities
    now = datetime.now(timezone.utc).isoformat()
    by = {v["vehicle_id"]: v for v in man["vehicles"]}

    def declare(vid, **fields):
        return ab.task_snapshot(provenance="SYNTHETIC", utc=now, clock_source="DECLARED_SCENARIO", mission_id=man["mission_id"],
                                execution_id=ex, manifest_sha256=man["manifest_sha256"], vehicle_id=vid,
                                task_id=by[vid]["task_id"], plan_sha256=by[vid]["plan"]["sha256"], sequence=seq(), fields=fields)
    records += [declare("drone_01", available=True, link="CONNECTED", battery_percent=spec["battery_01"]),
                declare("drone_02", task_state="NOT_STARTED", available=spec["drone_02_available"], link="CONNECTED",
                        battery_percent=80.0, on_ground=True, armed=False, at_declared_start=True),
                declare("rover_01", task_state="NOT_STARTED", available=True, link="CONNECTED", battery_percent=80.0,
                        on_ground=True, armed=False, at_declared_start=True)]
    # 3) the real engine, through the bridge
    result = ab.run_cycle(out / "cycle", mission, SCENARIO, records, event_id=case.replace("-", "_"))
    summary = ab.cycle_timeline(out / "cycle", approvals=approvals, scenario={
        "id": "adapt-" + case, "mode": "SYNTHETIC", "source_kind": "OFFLINE_REAL_CODE + REPLAY_RECORDED_SIMULATED + SYNTHETIC",
        "title": spec["title"], "engine": "MissionAdaptation (HIERARCHICAL)", "case": case})
    return {"case": case, "action": result["action"], "reason": result["reason"], "version": result["version"],
            "timeline": summary}


def build_all(out: Path) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    return {c: build(out / c, c) for c in CASES}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    res = build_all(args.out)
    print(json.dumps({k: {x: v[x] for x in ("action", "reason", "version")} | {"events": v["timeline"]["events"]}
                      for k, v in res.items()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
