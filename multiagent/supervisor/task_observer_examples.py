"""Example observer output, reproducible offline:

    python -m multiagent.supervisor.task_observer_examples --out DIR

  replay/    REPLAY_RECORDED_SITL snapshots of the sealed flight EXE-240672bc97e8 at four instants, and what the
             adaptation engine answered to the first three in ONE session (copied mission, new session under DIR)
  fixtures/  SYNTHETIC snapshots from hand-built MAVLink frames: incomplete, stale link, foreign SYSID on the link
  fault/     REPLAY_RECORDED_SITL snapshots of the sealed controlled fault EXE-f94c6caa37fc (GCS heartbeat silence on
             drone_01 -> autopilot GCS failsafe -> RTL) before, during and after, and the engine's answer during it
  v1/        V1 continuity (tfg.v1-continuity/1) at every instant above

No MAVLink is sent, nothing is authorized; live snapshots are produced only in tests (they need a link).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from multiagent.supervisor import plan_continuity as pc
from mission_control.supervisor import adaptation_bridge as ab
from mission_control.observation import task_observer as to
from mission_control.supervisor.adaptation import MissionAdaptation

ROOT = Path(__file__).resolve().parents[2]
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
FAULT = ROOT / "evaluation/multivehicle_sitl_runs"
FAULT_MISSION = FAULT / "missions/SUP-20261127T190007Z-6ce40de7ee"
FAULT_INSTANTS = {"1-before": "2026-11-27T19:25:00+00:00", "2-failsafe": "2026-11-27T19:25:10+00:00",
                  "3-landed": "2026-11-27T19:25:53+00:00"}
PROPOSAL = ROOT / "evaluation/first_agent_sitl_review_20261128/proposal"
MISSION, SCENARIO = PROPOSAL / "real-sitl-mission", PROPOSAL / "scenarios/sitl_joint_native_v1.json"
INSTANTS = {"1-idle": "2026-11-28T14:43:30+00:00", "2-flying": "2026-11-28T14:44:20+00:00",
            "3-drone_01-result": "2026-11-28T14:44:36+00:00", "4-rover-result": "2026-11-28T14:45:20.580572+00:00"}


def _w(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def build(out: Path) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    run_dir = next((FLIGHT / "runs").glob("*__EXE-240672bc97e8"))
    run = json.loads((run_dir / "run.json").read_bytes())
    man = json.loads((MISSION / "manifest.json").read_bytes())
    n = [0]

    def seq():
        n[0] += 1
        return n[0]
    summary = {"replay": {}, "fixtures": {}, "v1": {}}
    session = MissionAdaptation.create(out / "replay/engine-session", MISSION, SCENARIO, execution_id=run["execution_id"])
    try:
        for i, (name, at) in enumerate(INSTANTS.items(), start=1):
            records = to.recorded_execution(MISSION, run_dir, FLIGHT / "telemetry", at_utc=at, seq=seq)
            (out / "replay").mkdir(exist_ok=True)
            (out / f"replay/{name}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
            event, meta = ab.to_execution_event(records, event_id=f"replay_{i}", sequence=i)
            problems = to.input_problems(records)
            if problems:
                answer = {"action": "INTERVENTION_REQUIRED", "reason": "INCOMPLETE_OR_STALE_OBSERVATION",
                          "problems": problems, "engine_called": False}
            else:
                _w(out / f"replay/{name}.engine-event.json", event)
                answer = session.process(out / f"replay/{name}.engine-event.json", replay_at=meta["replay_at"]) | {"engine_called": True}
            _w(out / f"replay/{name}.engine-result.json", answer)
            v1 = pc.assess_v1(event, man, reserve_percent=20.0, proposal_result=answer)
            _w(out / f"v1/sitl-{name}.json", v1)
            summary["replay"][name] = {"tasks": {r["vehicle_id"]: r["payload"]["task_state"] for r in records},
                                       "engine": [answer["action"], answer["reason"]], "v1": v1["case"]}
            summary["v1"][f"sitl-{name}"] = v1["case"]
        _w(out / "replay/engine-journal.json", session.export())
    finally:
        session.close()
    fault_run = next((FAULT / "runs").glob("*__EXE-f94c6caa37fc"))
    fault_man = json.loads((FAULT_MISSION / "manifest.json").read_bytes())
    scenario = ROOT / json.loads((FAULT_MISSION / "request.json").read_bytes())["scenario_path"]
    summary["fault"] = {}
    for name, at in FAULT_INSTANTS.items():
        records = to.recorded_execution(FAULT_MISSION, fault_run, FAULT / "telemetry", at_utc=at, seq=seq,
                                        vehicles=["drone_01", "drone_02"])
        (out / "fault").mkdir(exist_ok=True)
        (out / f"fault/{name}.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
        event, _ = ab.to_execution_event(records, event_id=f"fault_{name[0]}", sequence=1)
        answer = None
        if name == "2-failsafe":
            answer = to.observe_and_adapt(out / f"fault/{name}.cycle", FAULT_MISSION, scenario, records, event_id="gcs_failsafe")
        v1 = pc.assess_v1(event, fault_man, reserve_percent=20.0, proposal_result=answer)
        _w(out / f"v1/fault-{name}.json", v1)
        summary["fault"][name] = {"tasks": {r["vehicle_id"]: r["payload"]["task_state"] for r in records},
                                  "drone_01_available": records[0]["payload"].get("available"),
                                  "engine": answer and [answer["action"], answer["reason"]], "v1": v1["case"]}
        summary["v1"][f"fault-{name}"] = v1["case"]
    ctx = to.task_context(MISSION, "drone_01", execution_id=run["execution_id"], binding=run["vehicles"]["drone_01"]["binding"])
    t0 = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc).timestamp()
    home = ctx["home"]

    def frames(sysid=1, extra=()):
        msgs = []
        for k in range(4):
            t = t0 + k * 0.5
            msgs += [(t, sysid, "HEARTBEAT", {"custom_mode": 0}), (t, sysid, "SYS_STATUS", {"battery_remaining": 88}),
                     (t, sysid, "GLOBAL_POSITION_INT", {"lat": home[0], "lon": home[1]}),
                     (t, sysid, "EXTENDED_SYS_STATE", {"landed_state": 1})]
        return sorted(msgs + list(extra), key=lambda m: m[0])
    specs = {"complete": (frames(), 1.6), "incomplete-heartbeat-only":
             ([(t0 + k * 0.5, 1, "HEARTBEAT", {"custom_mode": 0}) for k in range(4)], 1.6),
             "stale-link": (frames(), 6.5), "foreign-sysid": (frames(extra=[(t0 + 0.2, 7, "HEARTBEAT", {"custom_mode": 4})]), 1.6)}
    (out / "fixtures").mkdir()
    for name, (msgs, dt) in specs.items():
        tl = to.write_fixture_tlog(out / f"fixtures/{name}.tlog", msgs)
        r = to.fixture(ctx, tl, at_utc=datetime.fromtimestamp(t0 + dt, timezone.utc).isoformat(), sequence=1)
        _w(out / f"fixtures/{name}.snapshot.json", r)
        summary["fixtures"][name] = {k: (v["class"], v["value"]) for k, v in r["payload"]["observer"]["fields"].items()
                                     if k in ("link", "available", "armed", "battery_percent", "task_state")}
    _w(out / "summary.json", summary)
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    print(json.dumps(build(ap.parse_args(argv).out), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
