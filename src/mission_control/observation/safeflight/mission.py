"""Read-only mission snapshot for SafeFlight Desktop (extension ``tfg.safeflight-mission/1``).

The document IS a ``safeflight.supervisor-view/2`` snapshot, the schema SafeFlight's ``SupervisorFleetAdapter``
already ingests (``tfg.safeflight-projection/1``); no second protocol. It adds one versioned extension, ``mission``,
that the current consumer ignores and that a mission-aware consumer reads with ``read`` (the reference reader):
mission, execution, vehicle, SYSID, plan, plan version, accredited state, events and provenance.

Vehicle states, each only when its evidence exists:

  PLANNED    a valid manifest (hashes re-checked on disk) and its per-vehicle validation PASS;
  APPROVED   an operator approval (plan-approval/1 OPERATOR_CLI, or a signed
             tfg.operator-authorization/1 APPROVE_START) that the EXISTING start check
             (multi_vehicle.check_approval, REAL_SITL) accepts now, for this execution, and not yet consumed;
  ON_HOLD    an ACTIVE tfg.plan-hold/1 of this manifest and execution, verified by its reader;
  EXECUTING  a run record of this execution that declares the vehicle EXECUTING;
  COMPLETED  a REAL_SITL run record whose re-verification (sitl_verify) passes and that reports COMPLETED;
  FAILED     a re-verified run record reporting FAILED, REFUSED, BLOCKED_DEPENDENCY or CANCELLED;
  UNKNOWN    anything else (doubtful hold store, consumed approval without its run, unverified run, INCOMPLETE...).

Nothing here approves, starts, holds, releases or sends anything: ``execution_authorized`` is always false.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

from mission_control.domain import plans as pl
from mission_control.execution.sitl_fleet import sitl_fleet

VIEW_SCHEMA = "safeflight.supervisor-view/2"
SCHEMA = "tfg.safeflight-mission/1"
STATES = ("PLANNED", "APPROVED", "ON_HOLD", "EXECUTING", "COMPLETED", "FAILED", "UNKNOWN")
AUTHORIZATION = ("NONE", "NOT_EVALUATED", "UNSIGNED_RECORD", "NOT_VERIFIED", "VERIFIED", "CONSUMED",
                 "ACCEPTED_BY_RECORDED_RUN", "NOT_ACCEPTED_BY_RECORDED_RUN")
HOLD = ("NONE", "REQUESTED", "RELEASED", "ACTIVE", "INVALID", "NOT_EVALUATED")
RUN_FAILED = ("FAILED", "REFUSED", "BLOCKED_DEPENDENCY", "CANCELLED")
MAX_SAFEFLIGHT_DRONES = 6                     # SafeFlight shows at most six drones; the planner itself has no limit
DEFAULT_ALIASES = {"rover_01": "rover"}       # the consumer's explicit alias (tfg.safeflight-projection/1)
MISSION_ID = re.compile(r"SUP-\d{8}T\d{6}Z-[0-9a-f]{10}")
EXECUTION_ID = re.compile(r"EXE-[0-9a-f]{12}")
SHA256 = re.compile(r"[0-9a-f]{64}")


# Identifier of the run verifier in tfg.safeflight-mission/1. It was the module path when the contract and its
# fixtures (tests/contract_fixtures/safeflight_mission_v1) were fixed; the verifier is now
# mission_control.execution.sitl_verify, but the published identifier stays until the schema changes.
VERIFIER_ID = "multiagent.supervisor.sitl_verify"

class ExportRefused(ValueError):
    pass


class SnapshotRejected(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc(value: str) -> str:
    """Any ISO-8601 instant with a zone -> 'YYYY-MM-DDTHH:MM:SS[.ffffff]Z'. A naive time is refused, never assumed."""
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ExportRefused(f"TIME_WITHOUT_ZONE: {value!r}")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _plan_version(mission_dir: Path) -> int:
    """Adapted missions live at versions/v000N/mission (as run_mission derives it); a first plan is version 1."""
    m = re.fullmatch(r"v(\d{4})", mission_dir.parent.name) if mission_dir.name == "mission" else None
    return int(m.group(1)) if m and mission_dir.parent.parent.name == "versions" else 1


def _load_approvals(approvals) -> dict:
    if approvals is None:
        return {}
    if isinstance(approvals, dict):
        return dict(approvals)
    out = {}
    for f in sorted(Path(approvals).glob("*.approval.json")):
        out[f.name.removesuffix(".approval.json")] = json.loads(f.read_bytes())
    return out


def _approval_times(approval: dict) -> tuple[str | None, str | None, bool]:
    if approval.get("schema") == "tfg.operator-authorization/1":
        p = approval.get("payload") or {}
        return p.get("issued_at"), p.get("expires_at"), True
    return approval.get("approved_at_utc"), approval.get("expires_at_utc"), False


def _run_events(run_dir: Path, run: dict) -> tuple[list[dict], list[str]]:
    """Closing records of the run's hash-chained events, checked against the run record."""
    path = run_dir / "observability" / "events.jsonl"
    if not path.exists():
        return [], ["RUN_EVENTS_MISSING"]
    data = path.read_bytes()
    expected = (run.get("event_integrity") or {}).get("file_sha256")
    if expected is None or _sha(data) != expected:
        return [], ["RUN_EVENTS_DO_NOT_MATCH_RUN_RECORD"]
    events = []
    for line in data.decode().splitlines():
        e = json.loads(line)
        if e.get("event") == "validation.end":
            events.append({"at": _utc(e["at"]), "kind": e.get("name"), "vehicle_id": e.get("vehicle_id"),
                           "status": e.get("status"), "source": "RUN_EVENTS"})
    return events, []


def export(mission_dir, *, execution_id: str | None = None, approvals=None, runs_root=None, run_dir=None,
           telemetry=None, aliases: dict | None = None, now: datetime | None = None) -> dict:
    """One complete snapshot of a Supervisor mission directory. Read-only: it creates no file, claim or lock."""
    from mission_control.execution import coordinator as mv
    from mission_control.authorization import plan_hold
    mission_dir = Path(mission_dir)
    manifest, problems = pl.check_manifest(mission_dir)
    if manifest is None or problems:
        raise ExportRefused(f"MISSION_NOT_VERIFIABLE: {problems}")
    mission_id = manifest["mission_id"]
    plan_version = _plan_version(mission_dir)
    aliases = DEFAULT_ALIASES if aliases is None else dict(aliases)
    now = now or datetime.now(timezone.utc)
    events = [{"at": _utc(manifest["created_at"]), "kind": "MISSION_PLANNED", "vehicle_id": None,
               "status": "PLANNED", "source": "MANIFEST"}]

    run, verification = None, None
    if run_dir is not None:
        from mission_control.execution import sitl_verify
        run_dir = Path(run_dir)
        record = run_dir / "run.json" if (run_dir / "run.json").exists() else run_dir / "run.recovered.json"
        try:
            run = json.loads(record.read_bytes())
        except (OSError, ValueError) as exc:
            raise ExportRefused(f"RUN_RECORD_UNREADABLE: {exc}") from None
        if run.get("mission_id") != mission_id:
            raise ExportRefused(f"RUN_OF_ANOTHER_MISSION: {run.get('mission_id')}")
        if execution_id is not None and run.get("execution_id") != execution_id:
            raise ExportRefused(f"RUN_OF_ANOTHER_EXECUTION: {run.get('execution_id')}")
        execution_id = run["execution_id"]
        result = sitl_verify.verify(run_dir, mission_dir, telemetry)
        failed = [c["check"] for c in result["checks"] if not c["ok"]]
        run_events, event_problems = _run_events(run_dir, run)
        events += run_events
        verification = {"status": "VERIFIED" if result["verified"] and not event_problems else "NOT_VERIFIED",
                        "record": record.name, "checks": len(result["checks"]),
                        "failed_checks": failed + event_problems, "tool": VERIFIER_ID}
    if execution_id is not None and not EXECUTION_ID.fullmatch(execution_id):
        raise ExportRefused(f"EXECUTION_ID_FORMAT: {execution_id!r}")

    hold = {"status": "NOT_EVALUATED"}
    if execution_id is not None and runs_root is not None:
        h = plan_hold.state(Path(runs_root), manifest, execution_id, plan_version=plan_version)
        hold = {"status": h["status"], "problems": h["problems"], "authentication": h["authentication"]}
        if h["status"] == "ACTIVE":
            hold["at"] = _utc(h["hold"]["at"])
            events.append({"at": hold["at"], "kind": "HOLD_ACTIVE", "vehicle_id": None, "status": "ON_HOLD",
                           "source": "PLAN_HOLD"})
        for r in h["requests"]:
            events.append({"at": _utc(r["at"]), "kind": "HOLD_REQUESTED", "vehicle_id": None, "status": r.get("case"),
                           "source": "PLAN_HOLD"})

    records = _load_approvals(approvals)
    accepted = {e["vehicle_id"] for e in events if e["kind"] == "APPROVAL_ACCEPTED"}
    vehicles, view_vehicles, seen = [], [], set()
    drones = [v for v in manifest["vehicles"] if v.get("role") == "drone" or v["vehicle_id"].startswith("drone_")]
    if len(drones) > MAX_SAFEFLIGHT_DRONES:
        raise ExportRefused(f"SAFEFLIGHT_DRONE_LIMIT: {len(drones)} drones, SafeFlight shows at most {MAX_SAFEFLIGHT_DRONES}")
    try:
        fleet = sitl_fleet(v["vehicle_id"] for v in manifest["vehicles"])
    except ValueError:
        fleet = {}
    for entry in manifest["vehicles"]:
        vid = entry["vehicle_id"]
        external = aliases.get(vid, vid)
        if external in seen:
            raise ExportRefused("IDENTITY_ALIAS_COLLISION")
        seen.add(external)
        rec = (run or {}).get("vehicles", {}).get(vid)
        binding = (rec or {}).get("binding") or fleet.get(vid)
        if binding is None:
            raise ExportRefused(f"VEHICLE_WITHOUT_FLEET_BINDING: {vid}")
        plan = {"id": f"{mission_id}/{entry['plan']['path']}", "sha256": entry["plan"]["sha256"],
                "profile": entry["plan"].get("profile"), "path": entry["plan"]["path"]}
        state, basis, source_status = "UNKNOWN", [], None
        auth = {"status": "NONE", "signed": None, "issued_at": None, "valid_until": None, "problems": []}
        approval = records.get(vid)
        if approval is not None:
            issued, expires, signed = _approval_times(approval)
            auth.update(signed=signed, issued_at=_utc(issued) if issued else None,
                        valid_until=_utc(expires) if expires else None)
            if auth["issued_at"]:
                events.append({"at": auth["issued_at"], "kind": "APPROVAL_RECORDED", "vehicle_id": external,
                               "status": "SIGNED" if signed else "UNSIGNED", "source": "APPROVAL_RECORD"})
        if run is not None:
            auth["status"] = "ACCEPTED_BY_RECORDED_RUN" if vid in accepted else "NOT_ACCEPTED_BY_RECORDED_RUN"
            source_status = (rec or {}).get("status")
            if rec is None:
                basis.append("VEHICLE_NOT_IN_RUN_RECORD")
            elif verification["status"] != "VERIFIED":
                basis.append("RUN_NOT_VERIFIED")
            elif source_status == "COMPLETED" and run.get("data_kind") == "REAL_SITL":
                state = "COMPLETED"
                basis.append("REAL_SITL_RUN_REVERIFIED")
                if binding.get("vehicle_class") == "ArduCopter":
                    basis.append("COPTER_COMPLETION_CONTRACT_CONFIRMED")
                else:
                    basis.append("ROVER_COMPLETION_FROM_RUN_RECORD (no independent rover completion contract yet)")
            elif source_status == "COMPLETED":
                basis.append(f"COMPLETION_NOT_ACCREDITED_FOR_DATA_KIND {run.get('data_kind')}")
            elif source_status in RUN_FAILED:
                state = "FAILED"
                basis.append(f"RUN_RECORD_{source_status}")
            elif source_status == "EXECUTING":
                state = "EXECUTING"
                basis.append("RUN_RECORD_EXECUTING")
            else:
                basis.append(f"RUN_RECORD_{source_status}_IS_NOT_A_FINAL_STATE")
        elif hold["status"] == "ACTIVE":
            state = "ON_HOLD"
            basis.append("PLAN_HOLD_ACTIVE_VERIFIED")
        elif hold["status"] == "INVALID":
            basis.append("PLAN_HOLD_STORE_INVALID")
        elif entry.get("validation") != "PASS":
            basis.append(f"VALIDATION_{entry.get('validation')}")
        elif approval is None:
            state = "PLANNED"
            basis.append("MANIFEST_VALIDATED")
        elif execution_id is None:
            state, auth["status"] = "PLANNED", "NOT_EVALUATED"
            basis += ["MANIFEST_VALIDATED", "APPROVAL_NOT_EVALUATED_WITHOUT_EXECUTION_ID"]
        else:
            claim = None
            if runs_root is not None:
                claim = Path(runs_root) / ".approval-claims" / _sha(str(mv._approval_id(approval)).encode())
            if claim is not None and claim.exists():
                auth["status"] = "CONSUMED"
                basis.append("APPROVAL_CONSUMED_BY_A_START_WHOSE_RUN_WAS_NOT_PROVIDED")
            else:
                errors = mv.check_approval(approval, mission_id=mission_id, vehicle_id=vid,
                                           plan_sha256=entry["plan"]["sha256"], execution_id=execution_id,
                                           manifest=manifest, now=now, backend="REAL_SITL",
                                           plan_version=plan_version)
                if errors:
                    state = "PLANNED"
                    auth.update(status="NOT_VERIFIED" if auth["signed"] else "UNSIGNED_RECORD", problems=errors)
                    basis += ["MANIFEST_VALIDATED", "APPROVAL_NOT_ACCEPTED_BY_START_CHECK"]
                else:
                    state, auth["status"] = "APPROVED", "VERIFIED"
                    basis += ["MANIFEST_VALIDATED", "SIGNED_APPROVAL_ACCEPTED_BY_START_CHECK"]
                    if runs_root is None:
                        basis.append("ONE_START_CLAIM_NOT_CHECKED (no runs root given)")
        vehicles.append({"vehicle_id": external, "source_vehicle_id": vid, "role": entry["role"],
                         "vehicle_class": entry.get("vehicle_class"), "task_id": entry.get("task_id"),
                         "sysid": binding["sysid"], "sysid_source": "RUN_BINDING" if rec else "FLEET_DECLARATION",
                         "plan": plan, "state": state, "state_basis": basis, "source_status": source_status,
                         "authorization": auth})
    states = [v["state"] for v in vehicles]
    events.sort(key=lambda e: _when(e["at"]))
    stamp = events[-1]["at"]
    for v in vehicles:
        own = [e["at"] for e in events if e["vehicle_id"] in (v["vehicle_id"], v["source_vehicle_id"], None)]
        view_vehicles.append({"vehicle_id": v["vehicle_id"], "state": v["state"],
                              "plan": {"id": v["plan"]["id"], "sha256": v["plan"]["sha256"]},
                              "timestamp": max(own, key=_when), "position": None, "trajectory": [], "progress": None,
                              "relative_altitude_m": None, "horizontal_speed_mps": None, "vertical_up_mps": None,
                              "mode": None, "armed": None, "errors": [],
                              "provenance": {"schema": SCHEMA, "mission_id": mission_id,
                                             "source_vehicle_id": v["source_vehicle_id"], "sysid": v["sysid"],
                                             "read_only": True}})
    mission = {"schema": SCHEMA, "mission_id": mission_id, "scenario_id": manifest.get("scenario_id"),
               "manifest_sha256": manifest["manifest_sha256"], "plan_version": plan_version,
               "execution_id": execution_id, "state": aggregate(states),
               "data_kind": run.get("data_kind") if run else "PLANNING_ONLY",
               "planning_data_kind": manifest.get("data_kind"), "hold": hold, "run_verification": verification,
               "vehicles": vehicles, "dependencies": manifest.get("dependencies") or [], "events": events,
               "source": {"mission_dir": mission_dir.name,
                          "manifest_file_sha256": _sha((mission_dir / "manifest.json").read_bytes()),
                          "run": (run_dir.name if run_dir is not None else None)},
               "execution_authorized": False, "commands_sent": 0, "read_only": True}
    return {"schema": VIEW_SCHEMA, "run_id": execution_id or mission_id, "timestamp": stamp,
            "vehicles": view_vehicles, "mission": mission,
            "provenance": {"schema": "tfg.safeflight-projection/1", "mission_id": mission_id,
                           "execution_authorized": False, "commands_sent": 0,
                           "note": "mission state snapshot; no telemetry; see the 'mission' extension"}}


def aggregate(states) -> str:
    s = set(states)
    if not s:
        return "UNKNOWN"
    for dominant in ("FAILED", "UNKNOWN", "EXECUTING"):
        if dominant in s:
            return dominant
    if s == {"COMPLETED"}:
        return "COMPLETED"
    if "COMPLETED" in s:
        return "UNKNOWN"         # some vehicles done and others not started: no single mission state
    if "ON_HOLD" in s:
        return "ON_HOLD"
    return "APPROVED" if s == {"APPROVED"} else "PLANNED"


# ------------------------------------------------------------------------------------------- reference reader
MISSION_KEYS = {"schema", "mission_id", "scenario_id", "manifest_sha256", "plan_version", "execution_id", "state",
                "data_kind", "planning_data_kind", "hold", "run_verification", "vehicles", "dependencies", "events",
                "source", "execution_authorized", "commands_sent", "read_only"}
VEHICLE_KEYS = {"vehicle_id", "source_vehicle_id", "role", "vehicle_class", "task_id", "sysid", "sysid_source", "plan",
                "state", "state_basis", "source_status", "authorization"}
AUTH_KEYS = {"status", "signed", "issued_at", "valid_until", "problems"}


def read(snapshot: dict, *, now: datetime | None = None) -> dict:
    """Validate a snapshot the way a mission-aware consumer must; return a display view or raise SnapshotRejected.
    Strict: unknown versions, missing or extra fields and ambiguous authorization states are rejected."""
    def need(ok, reason):
        if not ok:
            raise SnapshotRejected(reason)
    need(isinstance(snapshot, dict) and snapshot.get("schema") == VIEW_SCHEMA, "VIEW_SCHEMA_NOT_SUPPORTED")
    m = snapshot.get("mission")
    need(isinstance(m, dict), "MISSION_EXTENSION_MISSING")
    need(m.get("schema") == SCHEMA, f"MISSION_SCHEMA_NOT_SUPPORTED: {m.get('schema')!r}")
    need(set(m) == MISSION_KEYS, f"MISSION_FIELDS: {sorted(set(m) ^ MISSION_KEYS)}")
    need(m["execution_authorized"] is False and m["commands_sent"] == 0 and m["read_only"] is True,
         "SNAPSHOT_CLAIMS_AUTHORITY")
    need(isinstance(m["mission_id"], str) and MISSION_ID.fullmatch(m["mission_id"]), "MISSION_ID_FORMAT")
    exe = m["execution_id"]
    need(exe is None or (isinstance(exe, str) and EXECUTION_ID.fullmatch(exe)), "EXECUTION_ID_FORMAT")
    need(snapshot.get("run_id") == (exe or m["mission_id"]), "RUN_ID_MISMATCH")
    need(isinstance(m["manifest_sha256"], str) and SHA256.fullmatch(m["manifest_sha256"]), "MANIFEST_HASH_FORMAT")
    need(type(m["plan_version"]) is int and m["plan_version"] >= 1, "PLAN_VERSION")
    need(m["state"] in STATES, f"MISSION_STATE: {m['state']!r}")
    need(isinstance(m["hold"], dict) and m["hold"].get("status") in HOLD, "HOLD_STATUS")
    need(isinstance(m["events"], list) and m["events"], "EVENTS_MISSING")
    try:
        times = [_when(e["at"]) for e in m["events"]]
        snap_time = _when(snapshot["timestamp"])
    except (KeyError, TypeError, ValueError):
        raise SnapshotRejected("EVENT_TIME_FORMAT") from None
    need(all(t.tzinfo is not None for t in times) and times == sorted(times), "EVENTS_NOT_ORDERED_UTC")
    need(snap_time == times[-1], "SNAPSHOT_TIME_IS_NOT_THE_LAST_EVIDENCE")
    view = {v.get("vehicle_id"): v for v in snapshot.get("vehicles") or []}
    need(isinstance(m["vehicles"], list) and m["vehicles"], "VEHICLES_MISSING")
    need(len(view) == len(snapshot["vehicles"]) == len(m["vehicles"]), "VEHICLE_LISTS_DIFFER")
    sysids = [v.get("sysid") for v in m["vehicles"]]
    need(len(set(sysids)) == len(sysids), "SYSID_REPEATED")
    run_state = m["run_verification"] is not None
    if run_state:
        need(exe is not None and m["run_verification"].get("status") in ("VERIFIED", "NOT_VERIFIED"),
             "RUN_VERIFICATION")
    out = []
    for v in m["vehicles"]:
        need(isinstance(v, dict) and set(v) == VEHICLE_KEYS, f"VEHICLE_FIELDS: {v.get('vehicle_id')}")
        w = view.get(v["vehicle_id"])
        need(w is not None, f"VEHICLE_NOT_IN_VIEW: {v['vehicle_id']}")
        need(type(v["sysid"]) is int and 1 <= v["sysid"] <= 255, f"SYSID: {v['vehicle_id']}")
        need(v["state"] in STATES and w.get("state") == v["state"], f"VEHICLE_STATE: {v['vehicle_id']}")
        plan = v["plan"]
        need(isinstance(plan, dict) and isinstance(plan.get("sha256"), str) and SHA256.fullmatch(plan["sha256"])
             and w.get("plan") == {"id": plan["id"], "sha256": plan["sha256"]}, f"PLAN_BINDING: {v['vehicle_id']}")
        a = v["authorization"]
        need(isinstance(a, dict) and set(a) == AUTH_KEYS and a["status"] in AUTHORIZATION,
             f"AUTHORIZATION_FIELDS: {v['vehicle_id']}")
        st = v["state"]
        # ambiguous combinations: no state may rest on evidence it does not carry
        if st == "APPROVED":
            need(a["status"] == "VERIFIED" and a["signed"] is True and exe is not None and not run_state
                 and m["hold"]["status"] != "ACTIVE" and a["valid_until"], f"AMBIGUOUS_APPROVAL: {v['vehicle_id']}")
        else:
            need(a["status"] != "VERIFIED", f"VERIFIED_AUTHORIZATION_WITHOUT_APPROVED_STATE: {v['vehicle_id']}")
        if st == "ON_HOLD":
            need(m["hold"]["status"] == "ACTIVE" and not run_state, f"AMBIGUOUS_HOLD: {v['vehicle_id']}")
        if st in ("EXECUTING", "COMPLETED", "FAILED"):
            need(run_state and m["run_verification"]["status"] == "VERIFIED", f"STATE_WITHOUT_RUN: {v['vehicle_id']}")
        if st == "COMPLETED":
            need(m["data_kind"] == "REAL_SITL", f"COMPLETION_DATA_KIND: {v['vehicle_id']}")
        if st == "PLANNED":
            need(not run_state and m["hold"]["status"] in ("NONE", "REQUESTED", "RELEASED", "NOT_EVALUATED"),
                 f"AMBIGUOUS_PLANNED: {v['vehicle_id']}")
        expired = bool(st == "APPROVED" and now is not None and _when(a["valid_until"]) <= now)
        out.append({"vehicle_id": v["vehicle_id"], "sysid": v["sysid"], "state": st, "plan_sha256": plan["sha256"],
                    "authorization": a["status"], "authorization_expired": expired})
    need(m["state"] == aggregate(v["state"] for v in m["vehicles"]), "MISSION_STATE_INCONSISTENT")
    return {"mission_id": m["mission_id"], "execution_id": exe, "plan_version": m["plan_version"],
            "state": m["state"], "data_kind": m["data_kind"], "vehicles": out, "events": len(m["events"]),
            "read_only": True}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m mission_control.observation.safeflight.mission")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="write one snapshot of a mission directory (read-only on the mission)")
    e.add_argument("--mission", required=True)
    e.add_argument("--execution")
    e.add_argument("--approvals", help="directory of <vehicle>.approval.json records")
    e.add_argument("--runs-root", help="where plan holds and one-start claims live (as run_mission's out_root)")
    e.add_argument("--run", help="a recorded run directory (run.json) of this mission")
    e.add_argument("--telemetry")
    e.add_argument("--out", required=True)
    r = sub.add_parser("read", help="validate a snapshot with the reference reader")
    r.add_argument("snapshot")
    args = p.parse_args(argv)
    if args.cmd == "export":
        try:
            snap = export(args.mission, execution_id=args.execution, approvals=args.approvals,
                          runs_root=args.runs_root, run_dir=args.run, telemetry=args.telemetry)
            read(snap)
        except (ExportRefused, SnapshotRejected) as exc:
            print(json.dumps({"status": "REFUSED", "reason": str(exc)}, indent=2))
            return 3
        from mission_control.observation.safeflight.view import write_atomic
        write_atomic(args.out, snap)
        print(json.dumps({"status": "WRITTEN", "path": args.out, "mission_state": snap["mission"]["state"],
                          "vehicles": {v["vehicle_id"]: v["state"] for v in snap["mission"]["vehicles"]}}, indent=2))
        return 0
    try:
        print(json.dumps(read(json.loads(Path(args.snapshot).read_bytes())), indent=2))
        return 0
    except (SnapshotRejected, ValueError) as exc:
        print(json.dumps({"status": "REJECTED", "reason": str(exc)}, indent=2))
        return 3


if __name__ == "__main__":
    sys.exit(main())
