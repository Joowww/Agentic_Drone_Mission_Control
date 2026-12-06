"""Hermes capture (tfg.hermes.capture/3) -> tfg.obs events. Same timing rules as src/mission_control/tracing/export/opik.py:

* llm_call with started/ended epochs (Hermes hook wall clock): a PLANNING event with that interval as its duration
  (clock HOST_UTC_DIFFERENCE), model/provider and service-reported usage in attributes. NOT a cost.
* tool_call: Hermes records the completion instant and a duration it reports, but not a start; it stays a POINT event
  at ``recorded_at_utc`` with ``hermes_reported_duration_ms`` as an attribute (never as a span duration).
* Hermes ids (run, session, turn, task, tool_call refs) are kept as attributes; the mission id and attempt id come from
  the caller (the capture itself does not name the mission: the link is the binding/plan hash).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

from observability.obs.contract import Category, Clock, DataDomain, Identity, ObsEvent, Provenance, Status, event_id_for

PRODUCER = "observability.obs.hermes_adapter@1"


def load(path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def to_events(rows: list[dict], *, mission_id: str, attempt_id: str, parent_event_id: str | None = None,
              plan_sha256: str | None = None, data_domain=DataDomain.SITL_RECORDED) -> list[ObsEvent]:
    out = []
    for r in rows:
        if r.get("schema") != "tfg.hermes.capture/3":
            raise ValueError(f"unsupported Hermes capture schema {r.get('schema')!r}")
        ident = Identity(mission_id=mission_id, attempt_id=attempt_id, agent_id="hermes", plan_sha256=plan_sha256)
        attrs = {k: r.get(k) for k in ("run_id", "session_ref", "turn_ref", "task_ref", "case_id") if r.get(k)}
        if r["event_type"] in ("llm_call", "llm_error"):
            start, end = r.get("started_at_epoch_s"), r.get("ended_at_epoch_s")
            measured = isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start
            when = datetime.fromtimestamp(start, timezone.utc) if measured else datetime.fromisoformat(r["recorded_at_utc"])
            usage = {k: v.get("value") for k, v in (r.get("usage") or {}).items() if isinstance(v, dict)}
            out.append(ObsEvent(
                event_id=event_id_for("hermes", r["event_id"]), identity=ident, category=Category.PLANNING,
                name=f"hermes:{r['event_type']}", status=Status.OK if r["event_type"] == "llm_call" else Status.ERROR,
                reason=None if r["event_type"] == "llm_call" else str(r.get("error_type")),
                time=Clock(domain="HOST_UTC", utc=when, note=r.get("timing_source")),
                duration_s=(end - start) if measured else None, duration_clock="HOST_UTC_DIFFERENCE" if measured else None,
                parent_event_id=parent_event_id,
                output={"finish_reason": r.get("finish_reason"), "requested_tools": r.get("requested_tool_names")},
                provenance=Provenance(data_domain=data_domain, producer=PRODUCER, source_ref=f"hermes:{r['event_id']}"),
                attributes={**attrs, "model": r.get("model"), "provider": r.get("provider"), "usage": usage,
                            "usage_kind": "SERVICE_REPORTED_NOT_COST", "timing_scope": r.get("timing_scope")}))
        elif r["event_type"] == "tool_call":
            out.append(ObsEvent(
                event_id=event_id_for("hermes", r["event_id"]), identity=ident, category=Category.PLANNING,
                name=f"hermes:tool:{r['tool_name']}", status=Status.OK if r.get("status") == "ok" else Status.ERROR,
                reason=None if r.get("status") == "ok" else str(r.get("error_type")),
                time=Clock(domain="HOST_UTC", utc=datetime.fromisoformat(r["recorded_at_utc"]),
                           note="completion instant recorded by Hermes; start unknown"),
                parent_event_id=parent_event_id,
                provenance=Provenance(data_domain=data_domain, producer=PRODUCER, source_ref=f"hermes:{r['event_id']}"),
                attributes={**attrs, "tool_call_ref": r.get("tool_call_ref"),
                            "hermes_reported_duration_ms": r.get("duration_ms_measured")}))
    return out
