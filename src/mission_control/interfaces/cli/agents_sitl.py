"""One integrated flow: request -> Supervisor -> DroneAgent x2 / RoverAgent -> validation -> authorization -> executor
-> observed results -> Supervisor -> specialists -> (replanning) -> report.

    python -m mission_control.interfaces.cli.agents_sitl --out DIR --mode MODE [--scenario SCENARIO]

MODE (always written in the report; never upgraded):
  OFFLINE_VALIDATION   plan, revalidate and check the executor contract. No approval, no executor call.
  SIMULATED_ADAPTERS   + explicit TEST_FIXTURE approvals + the real coordinator over its deterministic adapter
                       (kinematic, not physics). Results go back to the specialists as SIMULATED_ADAPTER.
  REPLAY               + an authentic recorded REAL_SITL run whose plans are byte-identical to the plans the agents
                       produced; re-verified from its files, fed back as RECORDED_SITL. Not a new execution.
  REAL_SITL            prepares the operational step only: working mission copy, required operator approvals,
                       exact commands and the live admission requirements. Starts nothing; without live
                       observations the admission is refused.
SCENARIO:
  nominal          the joint mission as requested.
  route-fault      a ground point order makes a 7.07 m leg (> 6 m): the RoverAgent proposes MIN_MAX_LEG, the
                   Supervisor requests a revision, the revised mission supersedes the first one (persistent).
  execution-fault  SIMULATED_ADAPTERS with drone_02 losing its link at step 2: specialists receive the results,
                   the rover stays blocked, the Supervisor replans without drone_02 and supersedes the old mission.

Only existing components are composed: Supervisor/agents (graph, agents, agent_exchange), the offline preparation
(executor_preparation), the executor's dispatcher and coordinator (plan_dispatch, multi_vehicle), sitl_verify and
the specialists' observation channel (Supervisor.review_agent_result). Planning is deterministic/heuristic: no LLM.
"""
from __future__ import annotations
from mission_control.paths import PROJECT_ROOT

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil

from mission_control.execution import coordinator as mv
from mission_control.execution.sitl_fleet import mission_fleet
from mission_control.execution import dispatch as pd
from mission_control.authorization import admission
from mission_control.supervisor.executor_preparation import prepare
from mission_control.interfaces.cli.preparation_demo import (
    SCENARIO,
    TEXT,
    fixture_records,
    planning_bundle,
)
from mission_control.execution.sitl_verify import verify

ROOT = PROJECT_ROOT
MODES = ("OFFLINE_VALIDATION", "SIMULATED_ADAPTERS", "REPLAY", "REAL_SITL")
SCENARIOS = ("nominal", "route-fault", "execution-fault")
RECORDED = ROOT / "evaluation/multivehicle_sitl_runs"
RECORDED_RUN = RECORDED / "runs/SUP-20261127T190007Z-6ce40de7ee__EXE-d068372b60b9"
RECORDED_MISSION = RECORDED / "missions/SUP-20261127T190007Z-6ce40de7ee"
# executor status -> the specialists' observation vocabulary (agent_exchange.SpecialistMemory.observe)
OBSERVED = {"COMPLETED": "COMPLETED", "FAILED": "FAILED", "COMMUNICATION_LOST": "LINK_LOST", "TIMEOUT": "TIMEOUT"}


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _load(path: Path):
    return json.loads(Path(path).read_bytes())


def _save(path: Path, value) -> None:
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n")


class Report:
    def __init__(self, out, mode, scenario):
        self.out, self.doc = out, {"schema": "tfg.agents-sitl-integrated/1", "mode": mode, "scenario": scenario,
                                   "started_at": datetime.now(timezone.utc).isoformat(), "stages": [],
                                   "inference": "DETERMINISTIC_AND_HEURISTIC_AGENTS_NO_LLM",
                                   "commands_sent_by_agents": 0}

    def stage(self, name, **data):
        self.doc["stages"].append({"stage": name, **data})
        return data

    def finish(self, **data):
        self.doc.update(data)
        files = sorted(p for p in self.out.rglob("*") if p.is_file() and p.name != "integrated-result.json")
        self.doc["evidence_sha256"] = {str(p.relative_to(self.out)): _sha(p) for p in files}
        _save(self.out / "integrated-result.json", self.doc)
        return self.doc


# ---------------------------------------------------------------------------------------------- planning
def plan(out: Path, report: Report, scenario_path: Path, *, label: str, replan: bool = True):
    session = {}
    result = planning_bundle(out, scenario_path, replan=replan, session=session)
    sup = session["supervisor"]
    messages = list(sup.agent_exchange.messages) if sup.agent_exchange else []
    roles = sorted({m["sender"] for m in messages} | {m["recipient"] for m in messages})
    kinds = {}
    for m in messages:
        kinds[m["type"]] = kinds.get(m["type"], 0) + 1
    report.stage("planning", label=label, mission_id=result["mission_id"], status=result["status"],
                 reasons=result["reasons"], agents=roles, messages=kinds,
                 revision_requests=[{"task_id": m["task_id"], "payload": m["payload"]} for m in messages
                                    if m["type"] == "REVISION_REQUEST"],
                 proposals=[{"from": m["sender"], "task_id": m["task_id"], "revision": m["revision"],
                             "type": m["type"], "status": m["payload"].get("status")} for m in messages if m["type"] in ("PLAN_PROPOSAL", "REPLAN_PROPOSAL")])
    return sup, result


def executor_contract(mission: Path) -> dict:
    """What the executor will consume, checked with the executor's own dispatcher (SITL_NATIVE profile)."""
    man = _load(mission / "manifest.json")
    dispatch = pd.dispatch_mission(mission, rover_profile="SITL_NATIVE")
    by = {v["vehicle_id"]: v for v in dispatch["vehicles"]}
    fleet = mission_fleet(mission)
    vehicles = {}
    for v in man["vehicles"]:
        vid = v["vehicle_id"]
        raw = (mission / v["plan"]["path"]).read_bytes()
        route = mv.plan_route(raw)
        binding = fleet.get(vid)
        vehicles[vid] = {"vehicle_class": v["vehicle_class"], "task_id": v["task_id"],
                         "sysid": binding and binding["sysid"], "endpoint": binding and binding["endpoint"],
                         "fleet_identity_matches": bool(binding) and binding["vehicle_class"] == v["vehicle_class"],
                         "plan_sha256": v["plan"]["sha256"], "plan_sha256_on_disk": hashlib.sha256(raw).hexdigest(),
                         "speed_mps": route["speed"], "steps": [s[0] for s in route["steps"]],
                         "max_altitude_m": max((s[3] for s in route["steps"]), default=0.0),
                         "validated": by[vid]["stages"]["VALIDATED"]}
    ok = all(x["fleet_identity_matches"] and x["plan_sha256"] == x["plan_sha256_on_disk"]
             and x["validated"] == "VALIDATED" for x in vehicles.values())
    return {"mission_id": man["mission_id"], "manifest_sha256": man["manifest_sha256"],
            "dependencies": man.get("dependencies", []), "execution_order": man.get("execution_order"),
            "dispatch_global": dispatch["global"], "vehicles": vehicles, "contract_ok": ok}


# ---------------------------------------------------------------------------------------------- feedback
def feedback(sup, run: dict, *, mission_id: str, report: Report, out: Path, source: str, preparation: dict | None):
    """Executor results -> Supervisor -> each specialist (correlated by plan hash). Never a completion certificate."""
    tasks = {t["vehicle_id"]: t["agent_task_id"] for t in (preparation or {}).get("vehicles", [])}
    manifest = _load(sup.mission_dir / "manifest.json")
    rows = {}
    for vid, rec in run["vehicles"].items():
        entry = next(v for v in manifest["vehicles"] if v["vehicle_id"] == vid)
        executor_status = rec["status"]
        observed = OBSERVED.get(executor_status, "ABORTED")
        result = {"status": observed, "executor_status": executor_status,
                  "failure": (rec.get("result") or {}).get("failure"), "execution_id": run["execution_id"],
                  "executor_mission_id": run["mission_id"],
                  "completion": ((rec.get("result") or {}).get("completion") or {}).get("status")}
        task_id = tasks.get(vid) or entry["task_id"]
        rec_out = sup.review_agent_result(mission_id=mission_id, vehicle_id=vid, task_id=task_id,
                                          execution_id=run["execution_id"], plan_sha256=entry["plan"]["sha256"],
                                          result=result, source_data_kind=source, out=out / f"feedback-{vid}")
        rows[vid] = {"executor_status": executor_status, "observed_as": observed, "specialist_task_id": task_id,
                     "recommendation": rec_out["recommendation"], "completion_confirmed_by_agent": False}
    report.stage("feedback", source_data_kind=source, execution_id=run["execution_id"], vehicles=rows)
    return rows


# ---------------------------------------------------------------------------------------------- scenarios
def _scenario_file(out: Path, name: str, **change) -> Path:
    s = _load(SCENARIO)
    s["scenario_id"] = name
    for k, v in change.items():
        if k == "ground":
            s["parcel"]["ground_visit_points"] = v
        else:
            s[k] = v
    path = out / "scenarios" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _save(path, s)
    return path


def run(out: Path, mode: str, scenario: str = "nominal") -> dict:
    if mode not in MODES or scenario not in SCENARIOS:
        raise ValueError("unknown mode or scenario")
    if scenario == "execution-fault" and mode != "SIMULATED_ADAPTERS":
        raise ValueError("execution-fault injects a failure in the deterministic adapter: SIMULATED_ADAPTERS only")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    report = Report(out, mode, scenario)
    runs = out / "runs"                                   # also the persistent supersession registry of this demo
    execution_id = mv.new_execution_id()
    now = datetime.now(timezone.utc)
    report.stage("request", text=TEXT, source="operator text (fixed demo request)")

    # 1. planning of the requested mission (always the nominal joint mission first)
    sup, first = plan(out / "plan-1", report, _scenario_file(out, "sitl_joint_native_v1"), label="initial")
    source = out / "plan-1"
    if scenario == "route-fault":
        # The initial mission is validated and, in SIMULATED_ADAPTERS, approved. Then a declared change of the ground
        # point order arrives: the RoverAgent detects a 7.07 m leg (> 6 m), proposes MIN_MAX_LEG, the Supervisor
        # requests a revision and a NEW mission results. The first one is superseded persistently.
        first_man = _load(out / "plan-1/mission/manifest.json")
        if mode == "SIMULATED_ADAPTERS":
            first_approvals = fixture_records(first_man, execution_id, now)
            report.stage("authorization", label="initial", kind="TEST_FIXTURE (OFFLINE_TEST)",
                         mission_id=first_man["mission_id"], vehicles=sorted(first_approvals))
        sup, second = plan(out / "plan-2", report,
                           _scenario_file(out, "route_order_change_v1", ground=["GP_N3", "GP_N1", "GP_N2"]),
                           label="after declared ground-order change (specialist revision)", replan=True)
        source = out / "plan-2"
        second_man = _load(out / "plan-2/mission/manifest.json")
        record = mv.supersede(runs, first_man, new_manifest=second_man, reason="REPLANNED_AFTER_ROUTE_FAULT")
        report.stage("supersession", record=record, persistent_path=str(
            (runs / mv.SUPERSEDED_DIR / (first_man["manifest_sha256"] + ".json")).relative_to(out)),
            changed_plans=[v["vehicle_id"] for v in second_man["vehicles"] if v["plan"]["sha256"] != next(
                x["plan"]["sha256"] for x in first_man["vehicles"] if x["vehicle_id"] == v["vehicle_id"])])
        if mode == "SIMULATED_ADAPTERS":
            refused = mv.run_mission(out / "plan-1/mission", mv.DeterministicSimAdapter(), first_approvals,
                                     execution_id=execution_id, out_root=runs, rover_profile="SITL_NATIVE")
            on_new = {vid: mv.check_approval(rec, mission_id=second_man["mission_id"], vehicle_id=vid,
                                             plan_sha256=next(v["plan"]["sha256"] for v in second_man["vehicles"]
                                                              if v["vehicle_id"] == vid),
                                             execution_id=execution_id, manifest=second_man)
                      for vid, rec in first_approvals.items()}
            report.stage("stale_authorization", old_mission_run=refused["global"],
                         old_mission_refusals=[d["problems"] for d in refused["decisions"]
                                               if d["decision"] == "APPROVAL_REFUSED"],
                         old_approvals_on_new_mission=on_new)
            execution_id = mv.new_execution_id()          # the refused attempt consumed its execution ID
    mission_src = source / "mission"

    # 2. revalidation + executor contract (the plan is VALIDATED here; nothing is authorized yet)
    pending = prepare(source, out / "validation", execution_id=execution_id, now=now)
    contract = executor_contract(out / "validation" / "mission")
    report.stage("validation", status=pending["status"], meaning="PLAN_VALIDATED_NOT_AUTHORIZED",
                 executor_contract=contract)

    if mode == "OFFLINE_VALIDATION":
        return report.finish(status="VALIDATED_NOT_AUTHORIZED", execution_started=False, commands_sent=0,
                             mission_id=contract["mission_id"])

    if mode == "REAL_SITL":
        return _prepare_real_sitl(out, report, out / "validation" / "mission", contract)

    if mode == "REPLAY":
        return _replay(out, report, sup, contract, pending)

    # 3. SIMULATED_ADAPTERS: explicit test approvals (harness, outside agents), offline gate, real coordinator
    approvals = fixture_records(_load(mission_src / "manifest.json"), execution_id, now)
    prepared = prepare(source, out / "preparation", execution_id=execution_id, fixture_approvals=approvals, now=now)
    report.stage("authorization", kind="TEST_FIXTURE (OFFLINE_TEST)", status=prepared["status"],
                 valid_only_for="SIMULATED_ADAPTER backend", vehicles=sorted(approvals))
    failures = {"drone_02": (2, "LINK_LOST")} if scenario == "execution-fault" else {}
    executed = mv.run_mission(out / "preparation" / "mission", mv.DeterministicSimAdapter(failures=failures), approvals,
                              execution_id=execution_id, out_root=runs, parallel_drones=True,
                              rover_profile="SITL_NATIVE")
    report.stage("execution", backend="SIMULATED_ADAPTER (deterministic kinematics, not physics, not SITL)",
                 execution_id=execution_id, global_=executed["global"],
                 vehicles={k: {"status": v["status"], "failure": (v.get("result") or {}).get("failure")}
                           for k, v in executed["vehicles"].items()},
                 decisions=[d["decision"] for d in executed["decisions"]], run_dir=str(Path(executed["run_dir"]).relative_to(out)))
    rows = feedback(sup, executed, mission_id=_load(mission_src / "manifest.json")["mission_id"], report=report,
                    out=out, source="SIMULATED_ADAPTER", preparation=prepared)
    status = executed["global"]
    if any(r["recommendation"] == "BLOCK_DEPENDENTS" for r in rows.values()):
        failed = sorted(v for v, r in rows.items() if r["observed_as"] in ("FAILED", "LINK_LOST", "TIMEOUT"))
        changed = _scenario_file(out, "replan_without_" + "_".join(failed), availability_overrides={
            v: {"available": False, "reason": f"{rows[v]['executor_status']} observed in {execution_id}"} for v in failed})
        report.stage("replan_request", by="SupervisorAgent", affected=failed,
                     reason="specialist recommended BLOCK_DEPENDENTS", preserved_run=report.doc["stages"][-2]["run_dir"])
        sup2, again = plan(out / "plan-replanned", report, changed, label="after execution fault")
        new_man = _load(out / "plan-replanned/mission/manifest.json")
        record = mv.supersede(runs, _load(out / "preparation/mission/manifest.json"), new_manifest=new_man,
                              reason=f"REPLANNED_AFTER_EXECUTION_FAULT {execution_id}")
        retry = mv.run_mission(out / "preparation" / "mission", mv.DeterministicSimAdapter(), approvals,
                               execution_id=mv.new_execution_id(), out_root=runs, parallel_drones=True,
                               rover_profile="SITL_NATIVE")
        report.stage("supersession", record=record, old_approvals_after_supersession=retry["global"],
                     refusals=[d["problems"] for d in retry["decisions"] if d["decision"] == "APPROVAL_REFUSED"])
        report.stage("revalidation", mission_id=new_man["mission_id"], executor_contract=executor_contract(
            out / "plan-replanned/mission"), status="VALIDATED_PENDING_NEW_AUTHORIZATION")
        status = "REPLANNED_PENDING_NEW_AUTHORIZATION"
    return report.finish(status=status, execution_started=True, execution_backend="SIMULATED_ADAPTER",
                         mission_id=executed["mission_id"], execution_id=execution_id,
                         completion_basis="simulated adapter only: no SITL evidence, never a flight completion")


def _replay(out, report, sup, contract, pending):
    recorded = _load(RECORDED_RUN / "run.json")
    rec_man = _load(RECORDED_MISSION / "manifest.json")
    same = {vid: contract["vehicles"][vid]["plan_sha256"] == next(
        v["plan"]["sha256"] for v in rec_man["vehicles"] if v["vehicle_id"] == vid) for vid in contract["vehicles"]}
    report.stage("replay_binding", recorded_execution_id=recorded["execution_id"],
                 recorded_mission_id=recorded["mission_id"], plans_byte_identical=same,
                 note="the recorded mission was planned on 27/11; this session produced byte-identical plans")
    if not all(same.values()):
        return report.finish(status="REPLAY_NOT_BOUND", execution_started=False)
    check = verify(RECORDED_RUN, RECORDED_MISSION)
    report.stage("replay_verification", verified=check["verified"], recorded_global=check["global"],
                 checks=len(check["checks"]), failed=[c["check"] for c in check["checks"] if not c["ok"]])
    if not check["verified"]:
        return report.finish(status="REPLAY_EVIDENCE_NOT_VERIFIED", execution_started=False)
    feedback(sup, recorded, mission_id=contract["mission_id"], report=report, out=out, source="RECORDED_SITL",
             preparation=pending)
    events = sorted(p.name for p in (RECORDED / "telemetry" / recorded["execution_id"]).glob("*.events.jsonl"))
    report.stage("telemetry", source="recorded MAVLink events and tlogs", files=events)
    return report.finish(status="REPLAYED_RECORDED_REAL_SITL", execution_started=False, new_execution=False,
                         mission_id=contract["mission_id"],
                         replayed_execution_id=recorded["execution_id"], recorded_global=recorded["global"],
                         completion_basis="recorded REAL_SITL evidence re-verified (sitl_verify); no new flight")


def _prepare_real_sitl(out, report, mission, contract):
    execution_id = mv.new_execution_id()
    work = out / "real-sitl-mission"
    shutil.copytree(mission, work)
    man = _load(work / "manifest.json")
    # demo.sh copies the mission OUTSIDE the repository to $OUT/missions/<mission_id>__<execution_id>; the operator
    # records the approvals THERE (never in this folder, which is review evidence).
    target = f"${{OUT:-$HOME/tfg-multivehicle-demo-runs}}/missions/{man['mission_id']}__{execution_id}"
    approve = [f"PYTHONPATH=$ROOT:$ROOT/src:$ROOT/gazebo .venv/bin/python -m mission_control supervisor approve --mission {target} --vehicle {v['vehicle_id']} "
               f"--operator <OPERATOR> --session {execution_id} --mode OPERATIONAL --valid-minutes 30 "
               f"--session-minutes 60 --statement \"APPROVE SITL {man['mission_id']} {v['vehicle_id']}\""
               for v in man["vehicles"]]
    admission_now = {vid: admission.check(None, vehicle_id=vid, binding=mission_fleet(work)[vid],
                                          execution_id=execution_id, now_monotonic=0.0) for vid in contract["vehicles"]}
    report.stage("operational_preparation", execution_id=execution_id, mission_copy=str(work.relative_to(out)),
                 approvals_required="approval.OPERATIONAL records (OPERATOR_CLI) bound to this execution ID",
                 approval_commands=approve,
                 run_command=f"EXECUTION_ID={execution_id} tools/multivehicle_sitl/demo.sh {work} <OPERATOR>",
                 admission_requirements=admission.__doc__.split("Required, all observed")[1].strip(),
                 admission_without_live_sitl=admission_now)
    return report.finish(status="NOT_ADMITTED_NO_LIVE_OBSERVATIONS", execution_started=False, commands_sent=0,
                         mission_id=man["mission_id"], prepared_execution_id=execution_id)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--mode", choices=MODES, required=True)
    ap.add_argument("--scenario", choices=SCENARIOS, default="nominal")
    args = ap.parse_args(argv)
    doc = run(args.out, args.mode, args.scenario)
    summary = {k: doc.get(k) for k in ("mode", "scenario", "status", "mission_id", "execution_id",
                                       "replayed_execution_id", "prepared_execution_id")}
    summary["stages"] = [s["stage"] for s in doc["stages"]]
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
