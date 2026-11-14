"""P2. OpenTelemetry projection of tfg.obs events: OTLP/JSON file export (no collector, no network).

Mapping (one trace per mission attempt):

* trace_id = first 16 bytes of sha256("tfg.obs.trace|<mission_id>|<attempt_id>"); span_id = first 8 bytes of
  sha256("tfg.obs.span|<event_id>"). They are OpenTelemetry ids derived from TFG identities, NOT J4 identifiers:
  START and owner travel as separate attributes copied from the J4 reference.
* An event becomes a span when its clock is HOST_UTC (OTLP times are unix nanoseconds). Its end is start +
  duration_s when the duration was measured; otherwise the span is a zero-length point and
  ``tfg.duration.measured`` is false.
* TELEMETRY_OBSERVED events with a parent become span *events* of that parent span (the idiomatic OTel form for
  point observations); without a parent they stay zero-length spans.
* An event in another clock domain (ROS header stamp, simulated time, monotonic) is NOT converted: it is listed in
  ``unmapped`` with reason CLOCK_DOMAIN_NOT_UNIX, so the projection never invents a correspondence between clocks.
* Status: OK -> STATUS_CODE_OK; ERROR/FAILED -> STATUS_CODE_ERROR with the reason; REJECTED/INCONCLUSIVE ->
  STATUS_CODE_UNSET plus ``tfg.status`` (a deliberate refusal is not an instrumentation error).

The OTLP/JSON encoding follows the OTLP protobuf JSON mapping (lowercase hex ids, uint64 as decimal strings,
enum as integer). tests/sdk/test_otel_sdk_parity.py rebuilds the same spans with opentelemetry-sdk 1.45.1 and
compares ids, parents, names, times, attributes, status and events.
"""
from __future__ import annotations

import hashlib
import json

from observability.obs.contract import Category, ObsEvent, Status

SCOPE = {"name": "observability.obs.otel", "version": "1"}
SPAN_KIND_INTERNAL = 1
STATUS_UNSET, STATUS_OK, STATUS_ERROR = 0, 1, 2


def trace_id(mission_id: str, attempt_id: str) -> str:
    return hashlib.sha256(f"tfg.obs.trace|{mission_id}|{attempt_id}".encode()).hexdigest()[:32]


def span_id(event_id: str) -> str:
    return hashlib.sha256(f"tfg.obs.span|{event_id}".encode()).hexdigest()[:16]


def _ns(event: ObsEvent) -> int:
    t = event.time.utc
    return int(t.timestamp()) * 1_000_000_000 + t.microsecond * 1000


def attributes(event: ObsEvent) -> dict:
    """Flat OTel attributes (str, bool, int, float or homogeneous lists). Identities stay separate keys."""
    i = event.identity
    out = {"tfg.event.id": event.event_id, "tfg.category": event.category.value, "tfg.status": event.status.value,
           "tfg.mission.id": i.mission_id, "tfg.attempt.id": i.attempt_id,
           "tfg.data_domain": event.provenance.data_domain.value, "tfg.producer": event.provenance.producer,
           "tfg.clock.domain": event.time.domain, "tfg.duration.measured": event.duration_s is not None}
    optional = {"tfg.agent.id": i.agent_id, "tfg.vehicle.id": i.vehicle_id, "tfg.plan.sha256": i.plan_sha256,
                "tfg.reason": event.reason, "tfg.source_ref": event.provenance.source_ref,
                "tfg.clock.uncertainty_s": event.time.uncertainty_s, "tfg.duration.clock": event.duration_clock}
    if i.j4 is not None:
        optional.update({"tfg.j4.owner_id": i.j4.owner_id, "tfg.j4.start_finished_at": i.j4.start_finished_at,
                         "tfg.j4.start_started_at": i.j4.start_started_at, "tfg.j4.source": i.j4.source,
                         "tfg.j4.source_sha256": i.j4.source_sha256})
    out.update({k: v for k, v in optional.items() if v is not None})
    if event.evidence:
        out["tfg.evidence.sha256"] = [e.sha256 for e in event.evidence]
        out["tfg.evidence.verified"] = [e.verified for e in event.evidence]
    for e in event.evaluation:
        out[f"tfg.eval.{e.metric}.verdict"] = e.verdict
        if isinstance(e.value, (bool, int, float, str)):
            out[f"tfg.eval.{e.metric}.value"] = e.value
    for k, v in event.attributes.items():
        if isinstance(v, (str, bool, int, float)):
            out[f"tfg.attr.{k}"] = v
        elif v is not None:
            out[f"tfg.attr.{k}"] = json.dumps(v, sort_keys=True, default=str)
    if event.output is not None and event.category == Category.TELEMETRY_OBSERVED:
        for k, v in (event.output or {}).items():
            if isinstance(v, (bool, int, float, str)):
                out[f"tfg.value.{k}"] = v
    return out


def _any_value(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    if isinstance(v, (list, tuple)):
        return {"arrayValue": {"values": [_any_value(x) for x in v]}}
    return {"stringValue": str(v)}


def _kv(attrs: dict) -> list:
    return [{"key": k, "value": _any_value(v)} for k, v in sorted(attrs.items())]


def _status(event: ObsEvent) -> dict:
    if event.status == Status.OK:
        return {"code": STATUS_OK}
    if event.status in (Status.ERROR, Status.FAILED):
        return {"code": STATUS_ERROR, "message": event.reason or event.status.value}
    return {"code": STATUS_UNSET}


def project(events: list[ObsEvent], *, service_version: str) -> dict:
    """Return {"spans": [...internal span dicts...], "unmapped": [...]} (internal, encoder-independent form)."""
    spans, unmapped, by_event = [], [], {}
    for event in events:
        if event.time.domain != "HOST_UTC":
            unmapped.append({"event_id": event.event_id, "reason": "CLOCK_DOMAIN_NOT_UNIX",
                             "clock_domain": event.time.domain})
            continue
        parent = by_event.get(event.parent_event_id)
        if event.category == Category.TELEMETRY_OBSERVED and parent is not None:
            parent["events"].append({"name": event.name, "time_ns": _ns(event), "attributes": attributes(event)})
            continue
        start = _ns(event)
        end = start + int(round((event.duration_s or 0.0) * 1e9))
        span = {"trace_id": trace_id(event.identity.mission_id, event.identity.attempt_id),
                "span_id": span_id(event.event_id),
                "parent_span_id": parent["span_id"] if parent else None,
                "name": f"{event.category.value.lower()}:{event.name}", "kind": SPAN_KIND_INTERNAL,
                "start_ns": start, "end_ns": end, "attributes": attributes(event), "status": _status(event),
                "events": []}
        if event.parent_event_id is not None and parent is None:
            span["attributes"]["tfg.parent.unresolved_event_id"] = event.parent_event_id
        spans.append(span)
        by_event[event.event_id] = span
    return {"spans": spans, "unmapped": unmapped, "service_version": service_version}


def to_otlp_json(projection: dict, *, resource: dict | None = None) -> dict:
    """OTLP/JSON ExportTraceServiceRequest body (writable as .json, ingestible by an OTel collector file receiver)."""
    res = {"service.name": "tfg-agentic-drone-mission-control", "service.version": projection["service_version"],
           "tfg.contract": "tfg.obs.event/1", **(resource or {})}
    spans = []
    for s in projection["spans"]:
        item = {"traceId": s["trace_id"], "spanId": s["span_id"], "name": s["name"], "kind": s["kind"],
                "startTimeUnixNano": str(s["start_ns"]), "endTimeUnixNano": str(s["end_ns"]),
                "attributes": _kv(s["attributes"]), "status": s["status"],
                "events": [{"timeUnixNano": str(e["time_ns"]), "name": e["name"], "attributes": _kv(e["attributes"])}
                           for e in s["events"]]}
        if s["parent_span_id"]:
            item["parentSpanId"] = s["parent_span_id"]
        spans.append(item)
    return {"resourceSpans": [{"resource": {"attributes": _kv(res)},
                               "scopeSpans": [{"scope": SCOPE, "spans": spans}]}]}
