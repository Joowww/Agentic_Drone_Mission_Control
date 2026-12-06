"""Read-only adapter: recorded runs, live MAVLink vehicle state and declared scenarios -> tfg.mission-observation/1,
and delivery of an observation to the EXISTING supervisor channel (Supervisor.review_agent_result).

It never decides for the supervisor: it converts, labels provenance and clock, and delivers. Replanning logic is not
here (it belongs to the supervisor and its specialists); the adapter only records what they answered.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

from mission_control.observation import mission_observation as mo
from mission_control.observation.mission_story import tlog_series

PROBLEM_STATUSES = {"FAILED", "REFUSED", "TIMEOUT", "COMMUNICATION_LOST", "BLOCKED_DEPENDENCY", "INCOMPLETE",
                    "CANCELLED", "INTERRUPTED"}
COPTER_MODES = {0: "STABILIZE", 4: "GUIDED", 5: "LOITER", 6: "RTL", 9: "LAND"}
ROVER_MODES = {0: "MANUAL", 4: "HOLD", 10: "AUTO", 11: "RTL", 15: "GUIDED", 16: "INITIALISING"}
# provenance of an observation -> source_data_kind accepted by Supervisor.review_agent_result
DELIVERY_KIND = {"REPLAY_RECORDED_SITL": "RECORDED_SITL", "REPLAY_RECORDED_SIMULATED": "SIMULATED_ADAPTER",
                 "SYNTHETIC": "DECLARED"}
OBSERVED_STATUS = {"FAILED": "FAILED", "COMMUNICATION_LOST": "LINK_LOST", "TIMEOUT": "TIMEOUT"}


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _src(path: Path, root: Path) -> dict:
    return {"path": str(Path(path).relative_to(root)) if root in Path(path).parents else str(path), "sha256": _sha(path)}


class Sequencer:
    def __init__(self, start: int = 1):
        self.n = start - 1

    def __call__(self) -> int:
        self.n += 1
        return self.n


# ------------------------------------------------------------------------------------------------ recorded runs
def recorded_run(run_dir: Path, *, seq: Sequencer, root: Path, telemetry: Path | None = None,
                 plan_version: int | None = None, manifest_sha256: str | None = None) -> list[dict]:
    """Coordinator decisions (UTC) and, when a tlog exists, MAVLink transitions (tlog receipt UTC) of a recorded run."""
    run_dir = Path(run_dir)
    run = json.loads((run_dir / "run.json").read_bytes())
    provenance = "REPLAY_RECORDED_SITL" if run.get("data_kind") == "REAL_SITL" else "REPLAY_RECORDED_SIMULATED"
    src = _src(run_dir / "run.json", root)
    events = []
    for d in run["decisions"]:
        vid = d.get("vehicle_id")
        rec = run["vehicles"].get(vid) or {}
        status = d.get("status")
        kind = "EXECUTION_PROBLEM" if (d["decision"] in ("APPROVAL_REFUSED", "ROVER_NOT_RELEASED", "ADMISSION_REFUSED")
                                       or (d["decision"] == "RESULT" and status in PROBLEM_STATUSES)) else "MISSION_STATE"
        payload = {"decision": d["decision"], "status": status, "failure": d.get("failure"),
                   "problems": d.get("problems"), "drones": d.get("drones")}
        events.append((d["at"], mo.make(kind, provenance=provenance, clock=mo.utc_clock(d["at"], "COORDINATOR_DECISION"),
                       mission_id=run["mission_id"], execution_id=run["execution_id"], vehicle_id=vid,
                       plan_sha256=rec.get("plan_sha256"), plan_version=plan_version, manifest_sha256=manifest_sha256,
                       sequence=0, payload={k: v for k, v in payload.items() if v is not None}, source=src)))
    if telemetry and Path(telemetry).exists():
        for vid, rec in run["vehicles"].items():
            tlog = Path(telemetry) / f"{vid}.tlog"
            if not tlog.exists():
                continue
            names = ROVER_MODES if rec["binding"]["vehicle_class"] == "ArduRover" else COPTER_MODES
            series = tlog_series(tlog, rec["binding"]["sysid"])
            for t in series["transitions"]:
                events.append((t["utc"], mo.make("VEHICLE_STATE", provenance=provenance,
                               clock=mo.utc_clock(t["utc"], "TLOG_RECEIPT"), mission_id=run["mission_id"],
                               execution_id=run["execution_id"], vehicle_id=vid, plan_sha256=rec.get("plan_sha256"),
                               plan_version=plan_version, manifest_sha256=manifest_sha256, sequence=0,
                               payload={"mode": names.get(t["custom_mode"], t["custom_mode"]), "armed": t["armed"]},
                               source=_src(tlog, root))))
            for t in series["landed"]:
                if t["landed_state"] != "UNDEFINED":
                    events.append((t["utc"], mo.make("VEHICLE_STATE", provenance=provenance,
                                   clock=mo.utc_clock(t["utc"], "TLOG_RECEIPT"), mission_id=run["mission_id"],
                                   execution_id=run["execution_id"], vehicle_id=vid, plan_sha256=rec.get("plan_sha256"),
                                   plan_version=plan_version, manifest_sha256=manifest_sha256, sequence=0,
                                   payload={"landed_state": t["landed_state"]}, source=_src(tlog, root))))
    return _renumber(events, seq)


def _renumber(pairs, seq: Sequencer) -> list[dict]:
    """Order by UTC (stable for equal instants), assign sequence numbers and recompute ids, rewriting caused_by
    links to the new ids so causal references survive the renumbering."""
    out, ids = [], {}
    for _, e in sorted(pairs, key=lambda p: datetime.fromisoformat(p[0])):
        old = e["event_id"]
        e = {k: v for k, v in e.items() if k != "event_id"}
        if e.get("caused_by") in ids:
            e["caused_by"] = ids[e["caused_by"]]
        e["sequence"] = seq()
        e["event_id"] = mo._digest(e)
        ids[old] = e["event_id"]
        out.append(e)
    return out


def resequence(events: list[dict], seq: Sequencer) -> list[dict]:
    """Keep order, assign the next sequence numbers (ids are recomputed; content unchanged)."""
    return _renumber([(e["clock"].get("utc") or "1970-01-01T00:00:00+00:00", e) for e in events], seq)


# -------------------------------------------------------------------------------------------------- live MAVLink
def live_vehicle(vehicle_id: str, binding: dict, vehicle, *, mission_id: str, execution_id: str, plan_sha256: str | None,
                 sequence: int, now_monotonic: float | None = None, stale_after_s: float = 3.0) -> list[dict]:
    """State of one vehicle read NOW from a live adapter vehicle (sitl_mavlink_adapter._Vehicle). Reads attributes
    only. Wall time is taken here; the link age uses the adapter's own monotonic clock on both sides."""
    now_m = time.monotonic() if now_monotonic is None else now_monotonic
    utc = datetime.now(timezone.utc).isoformat()
    hb = vehicle.hb
    names = ROVER_MODES if binding["vehicle_class"] == "ArduRover" else COPTER_MODES
    age = None if not vehicle.last_hb else round(now_m - vehicle.last_hb, 3)
    state = {"mode": names.get(hb.custom_mode, hb.custom_mode) if hb else None,
             "armed": bool(hb.base_mode & 128) if hb else None, "heartbeat_sysid": hb.get_srcSystem() if hb else None,
             "link_age_s": age}
    events = [mo.make("VEHICLE_STATE", provenance="LIVE_MAVLINK", clock=mo.utc_clock(utc, "HOST_CLOCK_AT_READ"),
                      mission_id=mission_id, execution_id=execution_id, vehicle_id=vehicle_id, plan_sha256=plan_sha256,
                      sequence=sequence, payload=state)]
    if hb is None or age is None or age > stale_after_s or state["heartbeat_sysid"] != binding["sysid"]:
        reason = ("NO_HEARTBEAT" if hb is None else "SYSID_MISMATCH" if state["heartbeat_sysid"] != binding["sysid"]
                  else f"LINK_STALE {age} s")
        events.append(mo.make("VEHICLE_AVAILABILITY", provenance="LIVE_MAVLINK",
                              clock=mo.utc_clock(utc, "HOST_CLOCK_AT_READ"), mission_id=mission_id,
                              execution_id=execution_id, vehicle_id=vehicle_id, plan_sha256=plan_sha256,
                              sequence=sequence + 1, payload={"available": False, "reason": reason}))
    return events


# ------------------------------------------------------------------------------------------------------ delivery
def deliver(supervisor, observation: dict, *, task_id: str, out: Path, seq: Sequencer) -> dict:
    """Hand an EXECUTION_PROBLEM / VEHICLE_AVAILABILITY observation to the existing supervisor channel and record its
    answer as a DELIVERY observation. The answer is the specialist's; this function adds nothing to it."""
    if observation["kind"] not in ("EXECUTION_PROBLEM", "VEHICLE_AVAILABILITY"):
        raise ValueError("only problems and availability changes are delivered")
    kind = DELIVERY_KIND.get(observation["provenance"])
    if kind is None:
        raise PermissionError(f"{observation['provenance']}: the supervisor channel accepts "
                              f"{sorted(DELIVERY_KIND.values())}; live delivery is an integration point (contract §5)")
    p = observation["payload"]
    status = OBSERVED_STATUS.get(p.get("status"), "ABORTED") if observation["kind"] == "EXECUTION_PROBLEM" else "ABORTED"
    result = {"status": status, "observation_id": observation["event_id"], "observation_kind": observation["kind"],
              "observed": p, "execution_id": observation["execution_id"]}
    answer = supervisor.review_agent_result(mission_id=observation["mission_id"], vehicle_id=observation["vehicle_id"],
                                            task_id=task_id, execution_id=observation["execution_id"],
                                            plan_sha256=observation["plan_sha256"], result=result,
                                            source_data_kind=kind, out=out)
    record = json.loads((Path(out) / "result.json").read_bytes())
    return mo.make("DELIVERY", provenance=observation["provenance"],
                   clock=mo.utc_clock(datetime.now(timezone.utc).isoformat(), "SUPERVISION_RECORD"),
                   mission_id=observation["mission_id"], execution_id=observation["execution_id"],
                   vehicle_id=observation["vehicle_id"], task_id=task_id, plan_sha256=observation["plan_sha256"],
                   recipient=f"{'RoverAgent' if observation['vehicle_id'].startswith('rover') else 'DroneAgent'}_{observation['vehicle_id']}",
                   caused_by=observation["event_id"], sequence=seq(),
                   payload={"channel": "Supervisor.review_agent_result", "source_data_kind": kind,
                            "recommendation": answer["recommendation"], "completion_confirmed": False,
                            "observation_run_id": record["observation_run_id"]},
                   source={"path": str(Path(out) / "result.json"), "sha256": _sha(Path(out) / "result.json")})


# ------------------------------------------------------------------------------------------------ plan versions
def plan_versions(manifests: list[tuple[Path, str]], *, seq: Sequencer, root: Path, runs_root: Path | None = None,
                  provenance: str) -> list[dict]:
    """PLAN_VERSION history of successive manifests [(manifest_path, utc_when_known)], oldest first. A version is
    superseded only if a supersession record says so; a new version always needs its own authorization."""
    from mission_control.execution.coordinator import superseded
    out = []
    for n, (path, utc) in enumerate(manifests, start=1):
        man = json.loads(Path(path).read_bytes())
        record = superseded(runs_root, man) if runs_root else None
        proposal = Path(path).parent / "proposal.json"
        tasks = {}
        if proposal.exists():
            plan = json.loads(proposal.read_bytes()).get("plan") or {}
            for t in plan.get("aerial_tasks", []):
                tasks[t["vehicle_id"]] = {"task_id": t.get("task_id"), "points": t.get("poi_sequence")}
            g = plan.get("ground_task") or {}
            if g.get("vehicle_id"):
                tasks[g["vehicle_id"]] = {"task_id": g.get("task_id"), "points": g.get("point_sequence") or g.get("points")}
        out.append(mo.make("PLAN_VERSION", provenance=provenance, clock=mo.utc_clock(utc, "SUPERVISION_RECORD"),
                           mission_id=man["mission_id"], manifest_sha256=man["manifest_sha256"], plan_version=n,
                           sequence=seq(), authorization_required=True,
                           payload={"vehicles": {v["vehicle_id"]: v["plan"]["sha256"] for v in man["vehicles"]},
                                    "tasks": tasks,
                                    "dependencies": man.get("dependencies", []),
                                    "superseded_by": record and record.get("superseded_by_mission_id"),
                                    "supersession_read_from": "persistent registry, read when this timeline was built" if runs_root else None,
                                    "supersession_reason": record and record.get("reason"),
                                    "previous_approvals_valid": False if n > 1 else None},
                           source=_src(Path(path), root)))
    return out


# ------------------------------------------------------------------------------------------------- clock report
def clock_report(telemetry: Path, run: dict) -> dict:
    """Recorded evidence of the WSL2 clock behaviour: pair each events.jsonl MODE (adapter monotonic) with the same
    HEARTBEAT transition in the tlog (wall-clock receipt) and report the offset drift. Read-only."""
    out = {}
    for vid, rec in run["vehicles"].items():
        tlog, ev = Path(telemetry) / f"{vid}.tlog", Path(telemetry) / f"{vid}.events.jsonl"
        if not (tlog.exists() and ev.exists()):
            continue
        modes = [json.loads(l) for l in ev.read_text().splitlines() if json.loads(l)["event"] == "MODE"]
        trans = list(tlog_series(tlog, rec["binding"]["sysid"])["transitions"])
        pairs = []
        for m in modes:
            hit = next((t for t in trans if t["custom_mode"] == m["custom_mode"] and t["armed"] == m["armed"]), None)
            if hit:
                trans.remove(hit)
                pairs.append((m["t"], datetime.fromisoformat(hit["utc"]).timestamp()))
        if len(pairs) >= 2:
            (t0, w0), (t1, w1) = pairs[0], pairs[-1]
            out[vid] = {"pairs": len(pairs), "adapter_span_s": round(t1 - t0, 3), "wall_span_s": round(w1 - w0, 3),
                        "divergence_s": round((t1 - t0) - (w1 - w0), 3),
                        "rate_ratio": round((t1 - t0) / (w1 - w0), 5) if w1 > w0 else None}
    return {"method": "same MODE transition seen as adapter event (monotonic) and tlog HEARTBEAT (wall receipt)",
            "vehicles": out,
            "rule": "UTC placement uses only wall-clock sources; adapter 't' is kept as HOST_MONOTONIC and never converted"}
