"""P2: OpenTelemetry spans (OTLP/JSON) and the Opik dry-run built with the TFG exporter primitives."""
import json

import pytest

from tests.obs_helpers import H, J4, event, ident, verified_evidence
from observability.obs import opik_projection, otel
from observability.obs.contract import Category, Clock, DataDomain, Evaluation, Status


def _attempt():
    root = event("plan", category=Category.PLANNING, identity=ident(plan_sha256=H, j4=J4))
    dec = event("decide", category=Category.DECISION, t=1, parent_event_id=root.event_id,
                identity=ident(agent_id="mission_orchestrator", j4=J4), duration_s=0.5, duration_clock="PERF_COUNTER_THIS_PROCESS")
    exe = event("exec", category=Category.EXECUTION, t=2, parent_event_id=dec.event_id,
                identity=ident(vehicle_id="drone_01", j4=J4), duration_s=3.0, duration_clock="HOST_MONOTONIC")
    tel = event("read", category=Category.TELEMETRY_OBSERVED, t=3, parent_event_id=exe.event_id,
                identity=ident(vehicle_id="drone_01", j4=J4), output={"altitude_m": 5.0, "armed": True})
    sim = event("simread", category=Category.TELEMETRY_OBSERVED, parent_event_id=exe.event_id,
                identity=ident(vehicle_id="drone_01", j4=J4), output={"x": 1.0}, time=Clock(domain="SIM_TIME", ns=7))
    rej = event("gate", category=Category.DECISION, status=Status.REJECTED, t=4, parent_event_id=root.event_id,
                identity=ident(agent_id="validator", j4=J4), reason="wind above limit")
    err = event("fail", category=Category.ERROR, status=Status.ERROR, t=5, parent_event_id=exe.event_id,
                identity=ident(j4=J4), reason="transport timeout")
    res = event("result", category=Category.RESULT_ACCREDITED, t=6, parent_event_id=exe.event_id,
                identity=ident(vehicle_id="drone_01", j4=J4), domain=DataDomain.OFFLINE_REAL_CODE,
                evidence=(verified_evidence(),), attributes={"accreditation_scope": "EVIDENCE_INTEGRITY"},
                evaluation=(Evaluation(evaluator="t", metric="reached", value=True, verdict="PASS"),
                            Evaluation(evaluator="t", metric="verdict_only", value="PASS", verdict="PASS")))
    return [root, dec, exe, tel, sim, rej, err, res]


def test_otel_ids_are_deterministic_and_separate_from_j4():
    events = _attempt()
    proj = otel.project(events, service_version="test")
    tid = otel.trace_id("m1", "a1")
    assert {s["trace_id"] for s in proj["spans"]} == {tid} and len(tid) == 32 and int(tid, 16)
    assert proj == otel.project(events, service_version="test")
    dec = next(s for s in proj["spans"] if s["name"] == "decision:decide")
    assert dec["attributes"]["tfg.j4.owner_id"] == "owner-1"
    assert dec["attributes"]["tfg.j4.start_finished_at"] == J4.start_finished_at
    assert "owner-1" not in tid and dec["span_id"] == otel.span_id(events[1].event_id)


def test_otel_hierarchy_point_telemetry_and_clock_separation():
    proj = otel.project(_attempt(), service_version="test")
    by_name = {s["name"]: s for s in proj["spans"]}
    assert by_name["decision:decide"]["parent_span_id"] == by_name["planning:plan"]["span_id"]
    exe = by_name["execution:exec"]
    assert exe["end_ns"] - exe["start_ns"] == 3_000_000_000
    assert [e["name"] for e in exe["events"]] == ["read"]               # telemetry -> span event
    assert exe["events"][0]["attributes"]["tfg.value.altitude_m"] == 5.0
    assert proj["unmapped"] == [{"event_id": _attempt()[4].event_id, "reason": "CLOCK_DOMAIN_NOT_UNIX",
                                 "clock_domain": "SIM_TIME"}]
    assert by_name["planning:plan"]["attributes"]["tfg.duration.measured"] is False


def _classic(v):
    if isinstance(v, (str, bool, int, float)):
        return True
    return isinstance(v, list) and v != [] and all(isinstance(x, type(v[0])) and _classic(x) for x in v) \
        and not isinstance(v[0], list)


def test_attributes_use_only_classic_otel_types():
    """opentelemetry-sdk 1.45.1 also accepts dicts, mixed lists and None (AnyValue); exporters and backends
    vary in support, so the projection restricts itself to primitives and homogeneous primitive lists."""
    proj = otel.project(_attempt(), service_version="t")
    for s in proj["spans"]:
        for attrs in [s["attributes"], *[e["attributes"] for e in s["events"]]]:
            assert all(v is not None and _classic(v) for v in attrs.values()), attrs


def test_otel_status_mapping_distinguishes_refusal_from_error():
    by_name = {s["name"]: s for s in otel.project(_attempt(), service_version="t")["spans"]}
    assert by_name["decision:gate"]["status"] == {"code": otel.STATUS_UNSET}
    assert by_name["decision:gate"]["attributes"]["tfg.status"] == "REJECTED"
    assert by_name["error:fail"]["status"] == {"code": otel.STATUS_ERROR, "message": "transport timeout"}
    assert by_name["decision:decide"]["status"] == {"code": otel.STATUS_OK}


def test_otlp_json_follows_the_protobuf_json_mapping():
    body = otel.to_otlp_json(otel.project(_attempt(), service_version="t"))
    spans = body["resourceSpans"][0]["scopeSpans"][0]["spans"]
    s = spans[1]
    assert isinstance(s["startTimeUnixNano"], str) and s["startTimeUnixNano"].isdigit()
    assert len(s["traceId"]) == 32 and len(s["spanId"]) == 16 and s["kind"] == 1
    kv = {a["key"]: a["value"] for a in s["attributes"]}
    assert kv["tfg.mission.id"] == {"stringValue": "m1"} and kv["tfg.duration.measured"] == {"boolValue": True}
    json.dumps(body)


def test_opik_trace_joins_otel_and_keeps_identities():
    plan, scores = opik_projection.build([e for e in _attempt()])
    trace = plan.traces[0]
    meta = trace["metadata"]
    assert meta["tfg_otel_trace_id"] == otel.trace_id("m1", "a1")
    assert meta["tfg_j4_owner_id"] == "owner-1" and meta["tfg_j4_start_finished_at"] == J4.start_finished_at
    assert meta["tfg_agents"] == ["mission_orchestrator", "validator"] and meta["tfg_vehicles"] == ["drone_01"]
    assert all(s["metadata"]["tfg_otel_span_id"] for s in plan.spans)
    exe = next(s for s in plan.spans if s["name"] == "execution:exec")
    # both samples (HOST_UTC and SIM_TIME) are counted in the parent; neither becomes an Opik span of its own
    assert exe["type"] == "tool" and exe["metadata"]["tfg_telemetry_samples"] == 2
    assert not any(s["name"].startswith("telemetry_observed") for s in plan.spans)
    err = next(s for s in plan.spans if s["name"] == "error:fail")
    assert err["error_info"]["message"] == "transport timeout"


def test_only_numeric_or_boolean_evaluations_become_feedback_scores():
    _, scores = opik_projection.build(_attempt())
    assert [(s["name"], s["value"]) for s in scores] == [("reached", 1.0)]


def test_the_send_gate_blocks_fixture_traces_and_nothing_is_sent():
    fixture = [event("plan", attributes={"input_kind": "TFG_FIXTURE"})]
    dry = opik_projection.dry_run(fixture)
    assert dry["status"] == "DRY_RUN_NOT_SENT" and dry["send_gate"].startswith("BLOCKED")
    real = opik_projection.dry_run([event("plan")])
    assert real["send_gate"] == "OPEN_PENDING_AUTHORIZATION" and real["trace_kinds"] == ["tfg_offline_real_code"]


def test_one_plan_per_attempt():
    plan, _ = opik_projection.build([event("a"), event("b", identity=ident(attempt_id="a2"))])
    assert plan.errors == ["events of more than one attempt: build one plan per attempt"]


def test_no_unix_time_no_opik_trace():
    plan, _ = opik_projection.build([event("s", time=Clock(domain="SIM_TIME", ns=1))])
    assert plan.errors and not plan.traces


def test_opik_ids_are_stable_and_destination_specific():
    a, _ = opik_projection.build(_attempt())
    b, _ = opik_projection.build(_attempt())
    c, _ = opik_projection.build(_attempt(), project="other-project")
    assert a.traces[0]["id"] == b.traces[0]["id"] != c.traces[0]["id"]
    assert a.traces[0]["id"][14] == "7"                                    # UUIDv7 layout from the TFG exporter
