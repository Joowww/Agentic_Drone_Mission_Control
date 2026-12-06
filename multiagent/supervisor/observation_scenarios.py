"""Offline scenarios rendered as tfg.mission-observation/1 timelines. No SITL, no MAVLink, no model calls.

    python -m multiagent.supervisor.observation_scenarios --out DIR

  replay-real-sitl        sealed REAL_SITL flight EXE-240672bc97e8: decisions + MAVLink transitions from the tlog,
                          one plan version, no revision; outcome backed by sitl_verify. Includes the clock report.
  replay-execution-fault  recorded deterministic-adapter run (agents_sitl_integration_20261128): drone_02 fails,
                          the rover stays blocked, the specialists' recorded answers, the supervisor's replanning,
                          plan version 2, persistent supersession and the refused retry of version 1.
  synthetic-availability  the real Supervisor plans now (offline); a DECLARED availability loss of drone_02 is
                          delivered through Supervisor.review_agent_result; the specialist's answer is recorded. No
                          replanning logic is connected yet: the timeline stops at the integration point (contract §5).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from mission_control.observation import mission_observation as mo
from mission_control.observation import adapter as oa

ROOT = Path(__file__).resolve().parents[2]
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
REVIEW = ROOT / "evaluation/first_agent_sitl_review_20261128"
FAULT = ROOT / "evaluation/agents_sitl_integration_20261128/SIMULATED_ADAPTERS-execution-fault"


def _load(p):
    return json.loads(Path(p).read_bytes())


def replay_real_sitl(out: Path) -> dict:
    seq = oa.Sequencer()
    mission = REVIEW / "proposal/real-sitl-mission"
    man = _load(mission / "manifest.json")
    run_dir = next((FLIGHT / "runs").glob("*__EXE-240672bc97e8"))
    run = _load(run_dir / "run.json")
    versions = oa.plan_versions([(mission / "manifest.json", man["created_at"])], seq=seq, root=ROOT,
                                provenance="REPLAY_RECORDED_SITL")
    events = versions + oa.recorded_run(run_dir, seq=seq, root=ROOT, telemetry=FLIGHT / "telemetry/EXE-240672bc97e8",
                                        plan_version=1, manifest_sha256=man["manifest_sha256"])
    verify = _load(FLIGHT / "verify-from-repository-copy.json")
    end = next(d["at"] for d in run["decisions"] if d["decision"] == "RUN_END")
    events.append(mo.make("OUTCOME", provenance="REPLAY_RECORDED_SITL", clock=mo.utc_clock(end, "COORDINATOR_DECISION"),
                          mission_id=run["mission_id"], execution_id=run["execution_id"], plan_version=1,
                          manifest_sha256=man["manifest_sha256"], sequence=seq(), authorization_required=False,
                          payload={"global": run["global"], "completion_confirmed": verify["verified"],
                                   "basis": f"sitl_verify {sum(c['ok'] for c in verify['checks'])}/{len(verify['checks'])}",
                                   "revisions": 0},
                          source=oa._src(FLIGHT / "verify-from-repository-copy.json", ROOT)))
    return _write(out, events, {"id": "replay-real-sitl", "mode": "REPLAY", "source_kind": "REAL_SITL",
                                "title": "Replay del vuelo REAL_SITL EXE-240672bc97e8 (sin replanificación)"},
                  clock=oa.clock_report(FLIGHT / "telemetry/EXE-240672bc97e8", run))


def replay_execution_fault(out: Path) -> dict:
    seq = oa.Sequencer()
    doc = _load(FAULT / "integrated-result.json")
    v1 = FAULT / "preparation/mission/manifest.json"
    v2 = FAULT / "plan-replanned/mission/manifest.json"
    m1, m2 = _load(v1), _load(v2)
    runs = sorted((FAULT / "runs").glob("SUP-*__EXE-*"))
    faulted = next(r for r in runs if doc["execution_id"] in r.name)
    retry = next(r for r in runs if r != faulted)
    pairs = []
    for e in oa.recorded_run(faulted, seq=oa.Sequencer(), root=ROOT, plan_version=1, manifest_sha256=m1["manifest_sha256"]):
        pairs.append((e["clock"]["utc"], e))
    problems = {e["vehicle_id"]: e for _, e in pairs if e["kind"] == "EXECUTION_PROBLEM"}
    for vid in ("drone_01", "drone_02", "rover_01"):
        res = FAULT / f"feedback-{vid}/result.json"
        msgs = [json.loads(l) for l in (FAULT / f"feedback-{vid}/messages.jsonl").read_text().splitlines()]
        r = _load(res)
        reply = next(m for m in msgs if m["type"] == "INDIVIDUAL_STATE")
        cause = problems.get(vid) or next(e for _, e in pairs if e["vehicle_id"] == vid and e["payload"].get("decision") == "RESULT")
        task = reply["task_id"]
        pairs.append((reply["timestamp"], mo.make("DELIVERY", provenance="REPLAY_RECORDED_SIMULATED",
                      clock=mo.utc_clock(reply["timestamp"], "AGENT_MESSAGE"), mission_id=r["mission_id"],
                      execution_id=r["execution_id"], vehicle_id=vid, task_id=task, plan_sha256=r["plan_sha256"],
                      plan_version=1, manifest_sha256=m1["manifest_sha256"], recipient=reply["sender"],
                      caused_by=cause["event_id"], sequence=0,
                      payload={"channel": "Supervisor.review_agent_result", "source_data_kind": r["source_data_kind"],
                               "recommendation": r["recommendation"]["recommendation"], "completion_confirmed": False},
                      source=oa._src(res, ROOT))))
    request = next(s for s in doc["stages"] if s["stage"] == "replan_request")
    # microsecond UTC of the replanning conversation (decisions.json and created_at only have second resolution)
    replanned_msgs = [json.loads(l) for l in (FAULT / "plan-replanned/mission/agents/messages.jsonl").read_text().splitlines()]
    replanned_first, replanned_last = replanned_msgs[0]["timestamp"], replanned_msgs[-1]["timestamp"]
    proposal = mo.make("REVISION_PROPOSAL", provenance="REPLAY_RECORDED_SIMULATED",
                       clock=mo.utc_clock(replanned_first, "AGENT_MESSAGE"), mission_id=m1["mission_id"],
                       plan_version=1, manifest_sha256=m1["manifest_sha256"], sequence=0,
                       caused_by=problems["drone_02"]["event_id"],
                       payload={"proposed_by": request["by"], "affected": request["affected"], "reason": request["reason"],
                                "change": "plan again with the affected vehicle declared unavailable (availability_overrides)",
                                "decision_kind": "DETERMINISTIC_RULES"},
                       source=oa._src(FAULT / "integrated-result.json", ROOT))
    reval = next(s for s in doc["stages"] if s["stage"] == "revalidation")
    decision = mo.make("REVISION_DECISION", provenance="REPLAY_RECORDED_SIMULATED",
                       clock=mo.utc_clock(replanned_last, "AGENT_MESSAGE"), mission_id=m2["mission_id"],
                       plan_version=2, manifest_sha256=m2["manifest_sha256"], sequence=0, caused_by=proposal["event_id"],
                       authorization_required=True,
                       payload={"accepted": reval["executor_contract"]["contract_ok"], "status": reval["status"],
                                "validators": ["Supervisor validators (planning)", "plan_dispatch SITL_NATIVE"],
                                "vehicles": sorted(reval["executor_contract"]["vehicles"])},
                       source=oa._src(FAULT / "integrated-result.json", ROOT))
    pairs += [(replanned_first, proposal), (replanned_last, decision)]
    v1_msgs = [json.loads(l) for l in (FAULT / "plan-1/mission/agents/messages.jsonl").read_text().splitlines()]
    for e in oa.plan_versions([(v1, v1_msgs[-1]["timestamp"]), (v2, replanned_last)], seq=oa.Sequencer(), root=ROOT,
                              runs_root=FAULT / "runs", provenance="REPLAY_RECORDED_SIMULATED"):
        pairs.append((e["clock"]["utc"], e))
    for e in oa.recorded_run(retry, seq=oa.Sequencer(), root=ROOT, plan_version=1, manifest_sha256=m1["manifest_sha256"]):
        pairs.append((e["clock"]["utc"], e))
    end = max((p[0] for p in pairs), key=datetime.fromisoformat)
    pairs.append((end, mo.make("OUTCOME", provenance="REPLAY_RECORDED_SIMULATED", clock=mo.utc_clock(end, "SUPERVISION_RECORD"),
                  mission_id=m2["mission_id"], plan_version=2, manifest_sha256=m2["manifest_sha256"], sequence=0,
                  authorization_required=True,
                  payload={"global": doc["status"], "completion_confirmed": False, "revisions": 1,
                           "note": "version 1 superseded persistently; version 2 validated and pending a NEW authorization"},
                  source=oa._src(FAULT / "integrated-result.json", ROOT))))
    events = oa._renumber(pairs, seq)
    return _write(out, events, {"id": "replay-execution-fault", "mode": "REPLAY", "source_kind": "SIMULATED_ADAPTERS",
                                "title": "Replay de un fallo de ejecución con replanificación (adaptador determinista, no SITL)"})


def synthetic_availability(out: Path) -> dict:
    from mission_control.interfaces.cli.preparation_demo import planning_bundle
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    session = {}
    result = planning_bundle(out / "plan", session=session)
    sup = session["supervisor"]
    mission = out / "plan/mission"
    man = _load(mission / "manifest.json")
    seq = oa.Sequencer()
    events = oa.plan_versions([(mission / "manifest.json", man["created_at"])], seq=seq, root=out, provenance="OFFLINE_REAL_CODE")
    d2 = next(v for v in man["vehicles"] if v["vehicle_id"] == "drone_02")
    task = next(m["task_id"] for m in sup.agent_exchange.messages
                if m["type"] == "VALIDATION_RESPONSE" and m.get("vehicle_id") == "drone_02")
    now = datetime.now(timezone.utc).isoformat()
    obs = mo.make("VEHICLE_AVAILABILITY", provenance="SYNTHETIC", clock=mo.utc_clock(now, "DECLARED_SCENARIO"),
                  mission_id=man["mission_id"], execution_id="EXE-0bs0de0000a1", vehicle_id="drone_02",
                  plan_sha256=d2["plan"]["sha256"], plan_version=1, manifest_sha256=man["manifest_sha256"], sequence=seq(),
                  payload={"available": False, "reason": "DECLARED: battery below reserve (scenario, not telemetry)"})
    delivery = oa.deliver(sup, obs, task_id=task, out=out / "delivery-drone_02", seq=seq)
    events += [obs, delivery,
               mo.make("OUTCOME", provenance="SYNTHETIC", clock=mo.utc_clock(datetime.now(timezone.utc).isoformat(), "DECLARED_SCENARIO"),
                       mission_id=man["mission_id"], plan_version=1, manifest_sha256=man["manifest_sha256"], sequence=seq(),
                       authorization_required=None,
                       payload={"global": "AWAITING_REPLANNING_LOGIC", "completion_confirmed": False, "revisions": 0,
                                "note": "integration point: the supervisor's dynamic replanning would emit REVISION_PROPOSAL, "
                                        "REVISION_DECISION and PLAN_VERSION here (docs/contracts/mission-observation-v1.md §5)"})]
    return _write(out, events, {"id": "synthetic-availability", "mode": "SYNTHETIC", "source_kind": "OFFLINE_REAL_CODE",
                                "title": "Disponibilidad sintética entregada al Supervisor real (punto de integración)"},
                  existing=True)


def _write(out: Path, events, scenario, *, clock=None, existing=False) -> dict:
    out = Path(out)
    if not existing:
        out.mkdir(parents=True, exist_ok=False)
    summary = mo.write_timeline(out / "timeline.jsonl", events, scenario=scenario)
    if clock:
        (out / "clock-report.json").write_text(json.dumps(clock, indent=2) + "\n")
    return summary


def build_all(out: Path) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    return {"replay-real-sitl": replay_real_sitl(out / "replay-real-sitl"),
            "replay-execution-fault": replay_execution_fault(out / "replay-execution-fault"),
            "synthetic-availability": synthetic_availability(out / "synthetic-availability")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    print(json.dumps({k: {"events": v["events"], "kinds": {x: n for x, n in v["kinds"].items() if n},
                          "provenance": v["provenance"]} for k, v in build_all(args.out).items()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
