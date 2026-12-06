"""Versioned contract ``tfg.mission-observation/1``: what was observed or decided while a mission runs, and where
it came from. A record DESCRIBES; it never decides, authorizes or commands (commands_sent 0, execution_authorized false).

Kinds
  MISSION_STATE         coordinator decision or state (RUN_START, EXECUTE, RESULT, RUN_END, ...)
  VEHICLE_STATE         autopilot state observed on MAVLink (mode, armed, landed state)
  VEHICLE_AVAILABILITY  a vehicle becomes (un)available, with the reason as observed or declared
  EXECUTION_PROBLEM     failure, refusal, link loss, timeout or blocked dependency of one vehicle
  DELIVERY              an observation delivered to a specialist through the supervisor, with its recorded answer
  REVISION_PROPOSAL     a proposal to change the plan (who proposed it, against which plan version)
  REVISION_DECISION     validation and acceptance or rejection of a proposal
  PLAN_VERSION          a manifest version: mission, manifest and plan hashes, superseded version, authorization need
  OUTCOME               the final state of the scenario, with the evidence it rests on

Provenance (never upgraded; maps onto tfg.obs.event/1 data domains)
  LIVE_MAVLINK                 read now from a live MAVLink link                  -> SITL_LIVE
  REPLAY_RECORDED_SITL         re-read from sealed REAL_SITL evidence             -> SITL_RECORDED
  REPLAY_RECORDED_SIMULATED    re-read from a recorded deterministic-adapter run  -> OFFLINE_REAL_CODE
  OFFLINE_REAL_CODE            produced now by the real planning code, offline    -> OFFLINE_REAL_CODE
  SYNTHETIC                    declared by a test or demo scenario                -> SYNTHETIC_FIXTURE

Clock (one domain per record, as in tfg.obs.event/1)
  HOST_UTC         utc (timezone-aware) from a wall-clock source: tlog receipt time, coordinator decision, agent message,
                   approval record, or the host clock at a live read
  HOST_MONOTONIC   t_s seconds on one adapter's monotonic clock (events.jsonl / trace); NEVER converted to UTC, because
                   that axis diverges from the wall clock under load on WSL2 (see docs/contracts/mission-observation-v1.md)
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json

SCHEMA = "tfg.mission-observation/1"
KINDS = ("MISSION_STATE", "VEHICLE_STATE", "VEHICLE_AVAILABILITY", "EXECUTION_PROBLEM", "DELIVERY",
         "REVISION_PROPOSAL", "REVISION_DECISION", "PLAN_VERSION", "OUTCOME")
PROVENANCE = {"LIVE_MAVLINK": "SITL_LIVE", "REPLAY_RECORDED_SITL": "SITL_RECORDED",
              "REPLAY_RECORDED_SIMULATED": "OFFLINE_REAL_CODE", "OFFLINE_REAL_CODE": "OFFLINE_REAL_CODE",
              "SYNTHETIC": "SYNTHETIC_FIXTURE"}
CLOCK_SOURCES = ("TLOG_RECEIPT", "COORDINATOR_DECISION", "AGENT_MESSAGE", "APPROVAL_RECORD", "SUPERVISION_RECORD",
                 "HOST_CLOCK_AT_READ", "DECLARED_SCENARIO", "ADAPTER_MONOTONIC")


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                                     allow_nan=False, default=str).encode()).hexdigest()


def utc_clock(utc: str, source: str) -> dict:
    return {"domain": "HOST_UTC", "utc": utc, "source": source}


def monotonic_clock(t_s: float, source: str = "ADAPTER_MONOTONIC") -> dict:
    return {"domain": "HOST_MONOTONIC", "t_s": t_s, "source": source}


def make(kind: str, *, provenance: str, clock: dict, mission_id: str | None, sequence: int, payload: dict,
         execution_id: str | None = None, vehicle_id: str | None = None, task_id: str | None = None,
         plan_sha256: str | None = None, manifest_sha256: str | None = None, plan_version: int | None = None,
         recipient: str | None = None, caused_by: str | None = None, authorization_required: bool | None = None,
         source: dict | None = None) -> dict:
    body = {"schema": SCHEMA, "kind": kind, "provenance": provenance, "data_domain": PROVENANCE.get(provenance),
            "clock": clock, "sequence": sequence, "mission_id": mission_id, "execution_id": execution_id,
            "vehicle_id": vehicle_id, "task_id": task_id, "plan_sha256": plan_sha256, "manifest_sha256": manifest_sha256,
            "plan_version": plan_version, "recipient": recipient, "caused_by": caused_by,
            "authorization_required": authorization_required, "payload": payload, "source": source,
            "commands_sent": 0, "execution_authorized": False}
    body["event_id"] = _digest(body)
    problems = validate(body)
    if problems:
        raise ValueError(f"invalid observation: {problems}")
    return body


def validate(event) -> list[str]:
    """[] for a well-formed record. Structure and honesty rules only; it never judges the mission."""
    if not isinstance(event, dict) or event.get("schema") != SCHEMA:
        return ["NOT_A_MISSION_OBSERVATION"]
    problems = []
    if event.get("kind") not in KINDS:
        problems.append(f"KIND: {event.get('kind')!r}")
    if event.get("provenance") not in PROVENANCE or event.get("data_domain") != PROVENANCE.get(event.get("provenance")):
        problems.append("PROVENANCE")
    clock = event.get("clock") or {}
    if clock.get("source") not in CLOCK_SOURCES:
        problems.append("CLOCK_SOURCE")
    if clock.get("domain") == "HOST_UTC":
        try:
            if datetime.fromisoformat(str(clock.get("utc"))).tzinfo is None:
                problems.append("CLOCK_UTC_WITHOUT_ZONE")
        except ValueError:
            problems.append("CLOCK_UTC_INVALID")
        if "t_s" in clock or clock.get("source") == "ADAPTER_MONOTONIC":
            problems.append("CLOCK_MIXES_DOMAINS")
    elif clock.get("domain") == "HOST_MONOTONIC":
        if "utc" in clock or not isinstance(clock.get("t_s"), (int, float)):
            problems.append("CLOCK_MONOTONIC_WITH_UTC_OR_WITHOUT_T")
    else:
        problems.append("CLOCK_DOMAIN")
    if event.get("provenance") == "LIVE_MAVLINK" and clock.get("domain") != "HOST_UTC":
        problems.append("LIVE_OBSERVATION_WITHOUT_WALL_CLOCK")
    if event.get("commands_sent") != 0 or event.get("execution_authorized") is not False:
        problems.append("OBSERVATION_CARRIES_AUTHORITY")
    payload = event.get("payload") or {}
    if event.get("provenance") == "SYNTHETIC" and payload.get("completion_confirmed") is True:
        problems.append("SYNTHETIC_COMPLETION_CLAIM")
    if event.get("kind") == "PLAN_VERSION" and (event.get("plan_version") is None or not event.get("manifest_sha256")):
        problems.append("PLAN_VERSION_IDENTITY")
    body = {k: v for k, v in event.items() if k != "event_id"}
    if event.get("event_id") != _digest(body):
        problems.append("EVENT_ID")
    return problems


def write_timeline(path, events: list[dict], *, scenario: dict) -> dict:
    """timeline.jsonl (one record per line, in sequence order) + its summary. Refuses an existing file."""
    from pathlib import Path
    path = Path(path)
    if path.exists():
        raise FileExistsError(path)
    bad = {e.get("event_id"): validate(e) for e in events if validate(e)}
    if bad:
        raise ValueError(f"invalid observations: {bad}")
    seqs = [e["sequence"] for e in events]
    if seqs != sorted(seqs) or len(set(seqs)) != len(seqs):
        raise ValueError("sequence must be strictly increasing")
    path.write_text("".join(json.dumps(e, sort_keys=True, ensure_ascii=False) + "\n" for e in events))
    summary = {"schema": SCHEMA + "#timeline", "scenario": scenario, "events": len(events),
               "kinds": {k: sum(e["kind"] == k for e in events) for k in KINDS},
               "provenance": sorted({e["provenance"] for e in events}),
               "timeline_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    (path.parent / "timeline-summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    return summary
