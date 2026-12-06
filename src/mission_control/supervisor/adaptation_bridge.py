"""Bridge between the observation contract and the adaptation engine, in both directions. No second engine.

  tfg.mission-observation/1  --to_execution_event-->  tfg.execution-observation/1  --MissionAdaptation.process-->
  engine journal, versions, candidate conversations  --cycle_timeline-->  tfg.mission-observation/1 timeline

Explicit, versioned mapping (BRIDGE_SCHEMA):
  * Per-vehicle task state travels as VEHICLE_STATE records whose payload profile is ``task-snapshot/1`` (fields of the
    engine's Observation) or as VEHICLE_AVAILABILITY records. Other records are not engine input.
  * Provenance is never upgraded: all LIVE_MAVLINK -> REAL/REAL_SITL (the offline engine then requires intervention);
    all REPLAY_RECORDED_SITL -> REPLAY/REAL_SITL and all REPLAY_RECORDED_SIMULATED -> REPLAY/SIMULATED_ADAPTER, both with
    an explicit replay_at; any SYNTHETIC field -> SYNTHETIC/SYNTHETIC (an event is as weak as its weakest field).
    LIVE mixed with anything else, recorded SITL mixed with simulated, and OFFLINE_REAL_CODE are refused.
  * Only HOST_UTC records are admitted: a HOST_MONOTONIC time is never turned into observed_at.
  * Every field keeps the provenance and event_id of the record it came from (bridge metadata).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path

from mission_control.execution import coordinator as mv
from mission_control.observation import mission_observation as mo
from mission_control.domain import plans
from mission_control.supervisor.adaptation import MissionAdaptation, Observation

BRIDGE_SCHEMA = "tfg.observation-bridge/1"
PROFILE = "task-snapshot/1"
FIELDS = tuple(k for k in Observation.model_fields if k not in ("vehicle_id", "task_id", "plan_sha256", "observed_at"))
FINAL_ACTIONS = {"NEW_VERSION_PENDING_REVIEW", "REJECT_INFEASIBLE", "REJECT_ALTERNATIVE", "INTERVENTION_REQUIRED",
                 "STOP_PREPARATION", "CONTINUE_MONITORING", "WAIT_FOR_DEPENDENCY"}


def _load(p):
    return json.loads(Path(p).read_bytes())


def task_snapshot(*, provenance, utc, clock_source, mission_id, execution_id, manifest_sha256, vehicle_id, task_id,
                  plan_sha256, sequence, fields: dict, derived: dict | None = None, source=None, plan_version=1,
                  evidence: dict | None = None) -> dict:
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise ValueError(f"not engine observation fields: {sorted(unknown)}")
    return mo.make("VEHICLE_STATE", provenance=provenance, clock=mo.utc_clock(utc, clock_source), mission_id=mission_id,
                   execution_id=execution_id, vehicle_id=vehicle_id, task_id=task_id, plan_sha256=plan_sha256,
                   manifest_sha256=manifest_sha256, plan_version=plan_version, sequence=sequence, source=source,
                   payload={"profile": PROFILE, **fields, "derived": derived or {},
                            **({"observer": evidence} if evidence is not None else {})})


def snapshots_from_recorded_run(run_dir: Path, mission_dir: Path, *, seq, root: Path) -> list[dict]:
    """Task state of each vehicle the recorded run closed, read from run.json and its trace. Derived fields say how."""
    run = _load(Path(run_dir) / "run.json")
    man = _load(Path(mission_dir) / "manifest.json")
    provenance = "REPLAY_RECORDED_SITL" if run["data_kind"] == "REAL_SITL" else "REPLAY_RECORDED_SIMULATED"
    out = []
    for v in man["vehicles"]:
        vid = v["vehicle_id"]
        rec = run["vehicles"].get(vid) or {}
        if rec.get("status") not in ("COMPLETED", "FAILED"):
            continue
        res = rec.get("result") or {}
        trace = Path(run_dir) / f"{vid}.trace.jsonl"
        last = json.loads(trace.read_text().splitlines()[-1]) if trace.exists() and trace.read_text().strip() else None
        home = json.loads((Path(mission_dir) / v["plan"]["path"]).read_bytes())["mission"]["plannedHomePosition"]
        dist = None
        if last and "lat" in last:
            dist = math.hypot((last["lat"] - home[0]) * 111320.0,
                              (last["lon"] - home[1]) * 111320.0 * math.cos(math.radians(home[0])))
        at = next(d["at"] for d in run["decisions"] if d["decision"] == "RESULT" and d.get("vehicle_id") == vid)
        fields = {"task_state": rec["status"], "armed": res.get("final_armed"),
                  "on_ground": None if not last else (last.get("alt", 0.0) or 0.0) < 0.5,
                  "at_declared_start": None if dist is None else dist < 2.0,
                  "completion_result": {"events": [e for e in res.get("events", []) if e.get("type") == "STEP"],
                                        "final_armed": res.get("final_armed")}}
        out.append(task_snapshot(provenance=provenance, utc=at, clock_source="COORDINATOR_DECISION",
                                 mission_id=man["mission_id"], execution_id=run["execution_id"],
                                 manifest_sha256=man["manifest_sha256"], vehicle_id=vid, task_id=v["task_id"],
                                 plan_sha256=v["plan"]["sha256"], sequence=seq(), fields=fields,
                                 derived={"on_ground": "last trace sample altitude < 0.5 m",
                                          "at_declared_start": f"last trace sample {dist:.2f} m from the plan home (< 2 m)" if dist is not None else None,
                                          "armed": "result.final_armed"},
                                 source={"path": str((Path(run_dir) / "run.json").relative_to(root)) if root in Path(run_dir).parents else str(run_dir),
                                         "sha256": plans.sha256_file(Path(run_dir) / "run.json")}))
    return out


# ------------------------------------------------------------------------------- observation -> engine input
def to_execution_event(records: list[dict], *, event_id: str, sequence: int) -> tuple[dict, dict]:
    if not records:
        raise ValueError("NO_OBSERVATIONS")
    for r in records:
        problems = mo.validate(r)
        if problems:
            raise ValueError(f"INVALID_OBSERVATION {r.get('event_id')}: {problems}")
        if r["clock"]["domain"] != "HOST_UTC":
            raise ValueError("NO_UTC_FROM_MONOTONIC: a HOST_MONOTONIC time is never used as observed_at")
        if not (r["kind"] == "VEHICLE_AVAILABILITY" or (r["kind"] == "VEHICLE_STATE" and r["payload"].get("profile") == PROFILE)):
            raise ValueError(f"NOT_ENGINE_INPUT: {r['kind']} {r['payload'].get('profile')}")
    ids = {(r["mission_id"], r["execution_id"], r["manifest_sha256"]) for r in records}
    if len(ids) != 1 or None in next(iter(ids)):
        raise ValueError(f"MIXED_OR_MISSING_IDENTITIES: {sorted(map(str, ids))}")
    prov = {r["provenance"] for r in records}
    if "OFFLINE_REAL_CODE" in prov:
        raise ValueError("PLANNING_OUTPUT_IS_NOT_AN_OBSERVATION")
    if "LIVE_MAVLINK" in prov:
        if prov != {"LIVE_MAVLINK"}:
            raise ValueError("LIVE_MIXED_WITH_NON_LIVE")
        kind = ("REAL", "REAL_SITL")
    elif "SYNTHETIC" in prov:
        kind = ("SYNTHETIC", "SYNTHETIC")
    elif prov == {"REPLAY_RECORDED_SITL"}:
        kind = ("REPLAY", "REAL_SITL")
    elif prov == {"REPLAY_RECORDED_SIMULATED"}:
        kind = ("REPLAY", "SIMULATED_ADAPTER")
    else:
        raise ValueError(f"MIXED_REPLAY_ORIGINS: {sorted(prov)}")
    mission_id, execution_id, manifest_sha256 = next(iter(ids))
    vehicles, field_provenance = {}, {}
    for r in sorted(records, key=lambda r: datetime.fromisoformat(r["clock"]["utc"])):
        vid = r["vehicle_id"]
        v = vehicles.setdefault(vid, {"vehicle_id": vid, "task_id": r["task_id"], "plan_sha256": r["plan_sha256"],
                                      "observed_at": r["clock"]["utc"]})
        if (v["task_id"], v["plan_sha256"]) != (r["task_id"], r["plan_sha256"]):
            raise ValueError(f"VEHICLE_TASK_MISMATCH {vid}")
        v["observed_at"] = r["clock"]["utc"]                       # latest record of this vehicle
        fields = ({k: x for k, x in r["payload"].items() if k in FIELDS} if r["kind"] == "VEHICLE_STATE"
                  else {k: r["payload"][k] for k in ("available", "battery_percent", "link") if k in r["payload"]})
        for k, x in fields.items():
            if k in v and v[k] != x:
                raise ValueError(f"CONFLICTING_FIELD {vid}.{k}")
            v[k] = x
            field_provenance[f"{vid}.{k}"] = {"provenance": r["provenance"], "event_id": r["event_id"]}
    event = {"schema_version": "tfg.execution-observation/1", "event_id": event_id, "sequence": sequence,
             "mission_id": mission_id, "manifest_sha256": manifest_sha256, "execution_id": execution_id,
             "source_kind": kind[0], "origin_kind": kind[1], "observations": list(vehicles.values())}
    replay_at = max((r["clock"]["utc"] for r in records), key=datetime.fromisoformat) if kind[0] == "REPLAY" else None
    meta = {"schema": BRIDGE_SCHEMA, "input_event_ids": [r["event_id"] for r in records],
            "input_provenance": sorted(prov), "engine_source_kind": kind[0], "engine_origin_kind": kind[1],
            "replay_at": replay_at, "field_provenance": field_provenance,
            "rule": "weakest provenance wins; live is never mixed; replay keeps an explicit replay_at"}
    return event, meta


def run_cycle(out: Path, mission_dir: Path, scenario_path: Path, records: list[dict], *, event_id: str,
              strategy: str = "HIERARCHICAL", now=None) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    event, meta = to_execution_event(records, event_id=event_id, sequence=1)
    (out / "input-observations.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
    plans.write_json(out / "engine-event.json", event)
    plans.write_json(out / "bridge.json", meta)
    cycle = MissionAdaptation.create(out / "session", mission_dir, scenario_path, execution_id=event["execution_id"],
                                     strategy=strategy)
    try:
        result = cycle.process(out / "engine-event.json", now=now, replay_at=meta["replay_at"])
        cycle.export()
    finally:
        cycle.close()
    plans.write_json(out / "engine-result.json", result)
    return result


# ------------------------------------------------------------------------------- engine output -> timeline
def cycle_timeline(out: Path, *, scenario: dict, approvals: dict | None = None) -> dict:
    """Timeline of what the engine REALLY did: its input records, journal, candidate conversations, versions, the
    persistent supersession and the fate of previous approvals."""
    out = Path(out)
    session = out / "session"
    records = [json.loads(l) for l in (out / "input-observations.jsonl").read_text().splitlines()]
    journal = _load(session / "decisions.json")
    result = _load(out / "engine-result.json")
    state = _load(session / "state.json")
    pairs = [(r["clock"]["utc"], r) for r in records]
    last_input = max(records, key=lambda r: datetime.fromisoformat(r["clock"]["utc"]))
    v1 = _load(session / "versions/v0001/mission/manifest.json")
    ids = dict(mission_id=v1["mission_id"], execution_id=state["execution_id"])
    src = lambda p: {"path": str(Path(p).relative_to(out)), "sha256": plans.sha256_file(p)}
    previous = last_input["event_id"]
    for n in journal:
        common = dict(provenance="OFFLINE_REAL_CODE", clock=mo.utc_clock(n["at"], "SUPERVISION_RECORD"), sequence=0,
                      plan_version=1, manifest_sha256=v1["manifest_sha256"], source=src(session / "decisions.json"), **ids)
        d, agent = n["detail"], n["agent"]
        if n["decision"] == "OBSERVATION_RECEIVED":
            e = mo.make("DELIVERY", recipient=agent, caused_by=last_input["event_id"], payload={
                "channel": "MissionAdaptation.process (tfg.execution-observation/1)", "recommendation": "RECEIVED",
                "engine_source_kind": d.get("source_kind"), "input_sha256": d.get("input_sha256")}, **common)
        elif n["decision"] == "EVENT_CLASSIFIED":
            e = mo.make("MISSION_STATE", caused_by=previous, payload={"analysis_by": agent, "labels": d["labels"],
                        "pending_tasks": d["pending_tasks"]}, **common)
        elif agent != "SupervisorAgent":
            e = mo.make("DELIVERY", recipient=agent, caused_by=previous, vehicle_id=agent.split("_", 1)[1],
                        payload={"channel": "specialist check", "recommendation": n["decision"],
                                 **{k: x for k, x in d.items() if k in ("missing", "status", "order", "findings")}}, **common)
        elif n["decision"] == "PENDING_TASKS_DELEGATED":
            e = mo.make("REVISION_PROPOSAL", caused_by=previous, payload={
                "proposed_by": agent, "change": "delegate only the pending objectives to the available specialists",
                "mode": d.get("mode"), "pending_air": d.get("pending_air"), "pending_ground": d.get("pending_ground"),
                "decision_kind": "DETERMINISTIC_RULES" if d.get("mode") == "HEURISTIC" else d.get("mode")}, **common)
        elif n["decision"] in FINAL_ACTIONS:
            new = n["decision"] == "NEW_VERSION_PENDING_REVIEW"
            e = mo.make("REVISION_DECISION", caused_by=previous, authorization_required=True if new else None,
                        payload={"accepted": new, "status": n["decision"], "reason": d.get("reason"),
                                 "validators": ["Supervisor / specialist domain validators", "residual coverage and pending dependencies",
                                                "manifest and file checks", "multi_vehicle.supersede (persistent)"]},
                        **{**common, "plan_version": state["version"], "manifest_sha256": state["manifest_sha256"]})
        else:
            e = mo.make("MISSION_STATE", caused_by=previous, payload={"by": agent, "decision": n["decision"], **d}, **common)
        pairs.append((n["at"], e))
        previous = e["event_id"]
    # specialist proposals and validations of the candidate planning (real conversations of the engine's planner)
    for msgs in sorted((session / "candidates").glob("*/attempt_*/*/agents/messages.jsonl")):
        for m in (json.loads(l) for l in msgs.read_text().splitlines()):
            if m["type"] not in ("PLAN_PROPOSAL", "REPLAN_PROPOSAL", "VALIDATION_RESPONSE", "SUPERVISOR_DECISION", "MODEL_PROPOSAL"):
                continue
            p = m["payload"]
            kind = "REVISION_PROPOSAL" if m["type"] in ("PLAN_PROPOSAL", "REPLAN_PROPOSAL", "MODEL_PROPOSAL") else "REVISION_DECISION"
            payload = ({"proposed_by": m["sender"], "message_type": m["type"], "task": m["task_id"], "status": p.get("status"), "points": p.get("points"),
                        "reasons": p.get("reasons") or p.get("findings"), "decision_kind": m.get("decision_kind"),
                        "candidate_mission": m["mission_id"]} if kind == "REVISION_PROPOSAL" else
                       {"accepted": p.get("decision", p.get("global_validation")) in ("ACCEPT_PLAN_PENDING_AUTHORIZATION", "PASS"),
                        "status": p.get("decision") or p.get("global_validation"), "by": m["sender"], "task": m["task_id"],
                        "validators": [p.get("validator") or "Supervisor decision"], "candidate_mission": m["mission_id"]})
            pairs.append((m["timestamp"], mo.make(kind, provenance="OFFLINE_REAL_CODE",
                          clock=mo.utc_clock(m["timestamp"], "AGENT_MESSAGE"), mission_id=m["mission_id"],
                          execution_id=state["execution_id"], vehicle_id=m.get("vehicle_id"), task_id=m["task_id"],
                          plan_sha256=m.get("plan_sha256"), sequence=0, payload=payload, source=src(msgs))))
    from mission_control.observation.adapter import plan_versions, Sequencer, _renumber
    # v1 is placed when it was created (before the observations); its supersession status is read from the persistent
    # registry AFTER the cycle and says so in the payload
    manifests = [(session / "versions/v0001/mission/manifest.json", v1["created_at"])]
    if state["version"] > 1:
        manifests.append((session / state["mission"] / "manifest.json", journal[-1]["at"]))
    for e in plan_versions(manifests, seq=Sequencer(), root=out, runs_root=session / "offline-runs",
                           provenance="OFFLINE_REAL_CODE"):
        pairs.append((e["clock"]["utc"], e))
    refusals = {}
    if approvals:
        for vid, rec in approvals.items():
            v = next(x for x in v1["vehicles"] if x["vehicle_id"] == vid)
            refusals[vid] = {b: mv.check_approval(rec, mission_id=v1["mission_id"], vehicle_id=vid, plan_sha256=v["plan"]["sha256"],
                                                  execution_id=state["execution_id"], manifest=v1, backend=b,
                                                  superseded=mv.superseded(session / "offline-runs", v1))
                             for b in ("SIMULATED_ADAPTER", "REAL_SITL")}
    end = journal[-1]["at"]
    pairs.append((end, mo.make("OUTCOME", provenance="OFFLINE_REAL_CODE", clock=mo.utc_clock(end, "SUPERVISION_RECORD"),
                  sequence=0, plan_version=state["version"], manifest_sha256=state["manifest_sha256"],
                  authorization_required=True if result["action"] == "NEW_VERSION_PENDING_REVIEW" else None,
                  payload={"global": result["action"], "reason": result["reason"], "completion_confirmed": False,
                           "completed_tasks_preserved": sorted(_load(session / f"versions/v{state['version']:04d}/lineage.json")["completed_tasks"]
                                                               if state["version"] > 1 else state.get("completion") or {}),
                           "previous_approvals": refusals, "commands_sent": result["commands_sent"],
                           "metrics": result.get("metrics")},
                  source=src(out / "engine-result.json"), **ids)))
    events = _renumber(pairs, Sequencer())
    return mo.write_timeline(out / "timeline.jsonl", events, scenario=scenario)
