"""P2. Opik projection of tfg.obs events, built with the TFG exporter's own primitives. DRY RUN: never sends.

Reused unchanged from src/mission_control/tracing/export/opik.py (snapshot 0c0c54a30): ``make_destination``,
``deterministic_uuid7`` (UUIDv7 layout, per-destination ids), ``OpikPlan``, ``batch_bodies``, ``body_bytes`` and
``check_export_allowed`` (the gate: synthetic or unknown provenance need explicit consent). Sending stays in the
existing ``opik_export.send`` (HTTPS POST with durable record and uncertain state), which needs an API key, a
destination and Joel's authorization; this adapter never calls it and never reads credentials.

Mapping, one Opik trace per mission attempt:

* trace: start/end from HOST_UTC events; input = first PLANNING input; output = final result; metadata carries the
  separate identities (mission, attempt, vehicles, agents, plan hash, J4 owner and START as two fields), the OTel
  trace id (join key with the OTLP export), counts per category, evidence list and evaluations.
* span: one per non-telemetry HOST_UTC event (type ``tool`` for EXECUTION, ``general`` otherwise), with the OTel span
  id in metadata; telemetry samples are summarised in their parent's metadata (not one span per sample).
* feedback scores: only evaluations with a numeric or boolean value become scores (PASS/FAIL/INCONCLUSIVE verdict
  strings are never turned into numbers); body of PUT /v1/private/traces/feedback-scores, UNVERIFIED unless
  tests/sdk/test_opik_sdk_models.py validated it against the pinned SDK models.
"""
from __future__ import annotations

from collections import Counter

from observability.obs.contract import Category, DataDomain, ObsEvent
from observability.obs import otel
SOURCE_COMMIT = "IN_TREE"

from mission_control.tracing.export import opik

FEEDBACK_PATH = "/v1/private/traces/feedback-scores"
KIND_BY_DOMAIN = {DataDomain.SYNTHETIC_FIXTURE: "synthetic_fixture", DataDomain.OFFLINE_REAL_CODE: "tfg_offline_real_code",
                  DataDomain.SITL_RECORDED: "tfg_sitl_recorded", DataDomain.SITL_LIVE: "tfg_sitl_live",
                  DataDomain.REAL_RUN_RECORDED: "tfg_real_run_recorded"}
WEAKEST = [DataDomain.SYNTHETIC_FIXTURE, DataDomain.OFFLINE_REAL_CODE, DataDomain.REAL_RUN_RECORDED,
           DataDomain.SITL_RECORDED, DataDomain.SITL_LIVE]


def trace_kind(events) -> str:
    """The weakest provenance in the attempt decides the trace kind (a fixture input makes the whole trace a fixture:
    real TFG code run on a fixture .plan is still fixture data for the send gate)."""
    domains = {e.provenance.data_domain for e in events}
    if any(str(e.attributes.get("input_kind", "")).startswith(("TFG_FIXTURE", "SYNTHETIC")) for e in events):
        domains.add(DataDomain.SYNTHETIC_FIXTURE)
    return KIND_BY_DOMAIN[next(d for d in WEAKEST if d in domains)]


def _score_value(e):
    if isinstance(e.value, bool):
        return float(e.value)
    if isinstance(e.value, (int, float)):
        return float(e.value)
    return None


def build(events: list[ObsEvent], *, project: str = "tfg-observability-experimental", workspace: str | None = None):
    plan = opik.OpikPlan(destination=opik.make_destination(project, workspace), events=len(events))
    timed = [e for e in events if e.time.domain == "HOST_UTC"]
    if not timed:
        plan.errors.append("no HOST_UTC event: an Opik trace needs unix times")
        return plan, []
    first = events[0].identity
    if any((e.identity.mission_id, e.identity.attempt_id) != (first.mission_id, first.attempt_id) for e in events):
        plan.errors.append("events of more than one attempt: build one plan per attempt")
        return plan, []
    key = plan.destination["key"]
    start = min(e.time.utc for e in timed)
    end = max(e.time.utc.timestamp() + (e.duration_s or 0.0) for e in timed)
    from datetime import datetime, timezone
    end_dt = datetime.fromtimestamp(end, timezone.utc)
    scope = f"tfg.obs|{first.mission_id}|{first.attempt_id}"
    trace_uuid = opik.deterministic_uuid7(key, scope, start)
    kind = trace_kind(events)
    planning = next((e for e in events if e.category == Category.PLANNING), None)
    results = [e for e in events if e.category in (Category.RESULT_ACCREDITED, Category.RESULT_INFERRED,
                                                   Category.INCONCLUSIVE)]
    final = results[-1] if results else None
    j4 = next((e.identity.j4 for e in events if e.identity.j4 is not None), None)
    metadata = {
        "tfg_contract": "tfg.obs.event/1", "tfg_source_commit": SOURCE_COMMIT,
        "tfg_mission_id": first.mission_id, "tfg_attempt_id": first.attempt_id,
        "tfg_vehicles": sorted({e.identity.vehicle_id for e in events if e.identity.vehicle_id}),
        "tfg_agents": sorted({e.identity.agent_id for e in events if e.identity.agent_id}),
        "tfg_plan_sha256": sorted({e.identity.plan_sha256 for e in events if e.identity.plan_sha256}),
        "tfg_j4_owner_id": j4.owner_id if j4 else None, "tfg_j4_start_finished_at": j4.start_finished_at if j4 else None,
        "tfg_j4_source": j4.source if j4 else "NOT_AVAILABLE",
        "tfg_data_kind": kind, "tfg_otel_trace_id": otel.trace_id(first.mission_id, first.attempt_id),
        "tfg_categories": dict(Counter(e.category.value for e in events)),
        "tfg_evidence": [{"path": ev.path, "sha256": ev.sha256, "verified": ev.verified, "role": ev.role}
                         for e in events for ev in e.evidence],
        "tfg_evaluation": [{"event_id": e.event_id, **x.model_dump(mode="json")} for e in events for x in e.evaluation],
        "tfg_final": {"category": final.category.value, "status": final.status.value, "reason": final.reason}
        if final else None,
        "tfg_send_status": "DRY_RUN_NOT_SENT", "tfg_payload_verification": opik.PAYLOAD_VERIFICATION[:120],
    }
    plan.traces.append({"id": trace_uuid, "project_name": project, "name": f"tfg-mission:{first.mission_id}",
                        "start_time": opik._iso(start), "end_time": opik._iso(end_dt),
                        "input": planning.input if planning else None,
                        "output": final.output if final else None, "metadata": metadata,
                        "tags": ["tfg-obs", f"kind:{kind}", f"attempt:{first.attempt_id}"]})
    plan.trace_kinds[trace_uuid] = kind
    plan.id_scopes[trace_uuid] = scope
    ids, telemetry = {}, Counter()
    span_parents = {e.event_id for e in timed if e.category != Category.TELEMETRY_OBSERVED}
    for e in events:   # every telemetry sample with a span parent is summarised there (any clock domain)
        if e.category == Category.TELEMETRY_OBSERVED and e.parent_event_id in span_parents:
            telemetry[e.parent_event_id] += 1
    for e in timed:
        if e.category == Category.TELEMETRY_OBSERVED and e.parent_event_id in span_parents:
            continue
        span_scope = f"tfg.obs.span|{e.event_id}"
        sid = opik.deterministic_uuid7(key, span_scope, e.time.utc)
        ids[e.event_id] = sid
        plan.id_scopes[sid] = span_scope
        span_end = datetime.fromtimestamp(e.time.utc.timestamp() + (e.duration_s or 0.0), timezone.utc)
        span = {"id": sid, "trace_id": trace_uuid, "project_name": project,
                "type": "tool" if e.category == Category.EXECUTION else "general",
                "name": f"{e.category.value.lower()}:{e.name}", "start_time": opik._iso(e.time.utc),
                "end_time": opik._iso(span_end), "input": e.input, "output": e.output,
                "metadata": {"tfg_event_id": e.event_id, "tfg_category": e.category.value, "tfg_status": e.status.value,
                             "tfg_agent_id": e.identity.agent_id, "tfg_vehicle_id": e.identity.vehicle_id,
                             "tfg_reason": e.reason, "tfg_duration_measured": e.duration_s is not None,
                             "tfg_duration_clock": e.duration_clock, "tfg_clock_uncertainty_s": e.time.uncertainty_s,
                             "tfg_data_domain": e.provenance.data_domain.value, "tfg_source_ref": e.provenance.source_ref,
                             "tfg_otel_span_id": otel.span_id(e.event_id),
                             "tfg_evidence_sha256": [x.sha256 for x in e.evidence]},
                "tags": ["tfg-obs", f"kind:{kind}"]}
        if e.parent_event_id in ids:
            span["parent_span_id"] = ids[e.parent_event_id]
        if e.status.value in ("ERROR", "FAILED"):
            span["error_info"] = {"exception_type": e.status.value, "message": (e.reason or "")[:500],
                                  "traceback": "not captured"}
        plan.spans.append(span)
    for s in plan.spans:
        n = telemetry.get(s["metadata"]["tfg_event_id"])
        if n:
            s["metadata"]["tfg_telemetry_samples"] = n
    scores = []
    for e in events:
        for x in e.evaluation:
            value = _score_value(x)
            if value is not None:
                scores.append({"id": trace_uuid, "project_name": project, "name": x.metric, "value": value,
                               "reason": (x.reason or x.verdict)[:500], "source": "sdk"})
    return plan, scores


def dry_run(events: list[ObsEvent], **kw) -> dict:
    plan, scores = build(events, **kw)
    try:
        opik.check_export_allowed(plan)
        gate = "OPEN_PENDING_AUTHORIZATION"
    except opik.ExportError as exc:
        gate = f"BLOCKED: {exc}"
    return {"status": "DRY_RUN_NOT_SENT", "destination": plan.destination, "errors": plan.errors,
            "trace_kinds": sorted(set(plan.trace_kinds.values())), "send_gate": gate,
            "bodies": {"traces": opik.batch_bodies("traces", plan.traces),
                       "spans": opik.batch_bodies("spans", plan.spans),
                       "feedback_scores": [{"scores": scores}] if scores else []},
            "paths": {**opik.BATCH_PATHS, "feedback_scores": FEEDBACK_PATH},
            "send": "not performed: mission_control.tracing.export.opik.send with its gate, after explicit authorization"}
