"""A series of SITL repetitions -> Opik plan: one trace per repetition, five steps, nothing sent."""
import json
from pathlib import Path

import pytest

from mission_control.tracing.export import opik_bridge as bridge
from mission_control.tracing.export import opik_sitl_series as series

AT = "2026-12-09T15:00:00+00:00"


def record(run_id, span_id, name, started, *, parent=None, kind="validation", agent="supervisor"):
    return {"schema": "tfg.multiagent.trace/1", "run_id": run_id, "mission_id": "SUP-X", "span_id": span_id,
            "parent_span_id": parent, "agent": agent, "kind": kind, "name": name, "status": "OK",
            "data_kind": "REAL_SITL", "started_utc": started, "ended_utc": started, "duration_s": 0.5,
            "duration_clock": "PERF_COUNTER_THIS_PROCESS", "input": {}, "output": {}, "model": None,
            "experiment": None}


def write_repetition(root: Path, mid="SUP-X", exe="EXE-000000000001"):
    mission = root / "missions" / mid
    (mission / "plans").mkdir(parents=True)
    (mission / "results").mkdir()
    (mission / "trace").mkdir()
    for name in ("drone_1.plan", "drone_2.plan", "rover.plan"):
        (mission / "plans" / name).write_text("{}")
    call = {"data_kind": "MODEL_OUTPUT", "status": "OK", "at": AT, "latency_s": 40.0, "provider": "ollama-local",
            "model": "qwen3-4b-instruct-64k", "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
    (mission / "request.json").write_text(json.dumps({"text": "Planifica una inspecció", "model_intent": {"a": 1},
                                                       "intent_provenance": {"status": "MODEL_INTENT",
                                                                             "records": [call]}}))
    (mission / "results" / "global_result.json").write_text(json.dumps({"global_status": "PLANNED"}))
    planning = [record("plan-run", "p1", "mission", "2026-12-09T15:00:41+00:00", kind="agent"),
                record("plan-run", "p2", "global_validation", "2026-12-09T15:00:41.2+00:00", parent="p1")]
    (mission / "trace" / "trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in planning))
    run_name = f"{mid}__{exe}"
    run = root / "runs" / run_name
    (run / "observability").mkdir(parents=True)
    execution = [record(exe, "e1", "RUN_START", "2026-12-09T15:02:00+00:00"),
                 record(exe, "e2", "EXECUTE", "2026-12-09T15:03:00+00:00")]
    (run / "observability" / "trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in execution))
    (run / "run.json").write_text(json.dumps({"vehicles": {v: {"status": "COMPLETED"} for v in series.VEHICLES}}))
    (root / "runs" / f"{run_name}.verify.json").write_text(json.dumps(
        {"global": "COMPLETED", "verified": True, "checks": [{"check": "record", "ok": True}]}))
    approvals = root / "approvals" / run_name / "approvals"
    approvals.mkdir(parents=True)
    for i, v in enumerate(series.VEHICLES):
        (approvals / f"{v}.approval.json").write_text(json.dumps(
            {"approved_at_utc": f"2026-12-09T15:01:0{i}+00:00", "plan_sha256": "a" * 64,
             "source": "OPERATOR_CLI", "statement": "delegada"}))
    table = root / "series.tsv"
    table.write_text(f"rep\tmission_id\texecution_id\n01\t{mid}\t{exe}\n02\t{mid}\t-\n")
    return table


def load(root, table):
    return [series.repetition(row, missions=root / "missions", runs=root / "runs", approvals=root / "approvals")
            for row in series.read_series(table)]


def test_one_trace_per_repetition_with_the_five_steps(tmp_path):
    reps = load(tmp_path, write_repetition(tmp_path))
    assert len(reps) == 1  # a row without an execution id never flew: left out
    plan = series.build_plan(reps, series="prova")
    assert not plan.errors and not bridge.egress_findings(plan)
    (trace,) = plan.traces
    assert trace["name"] == "Repetició 01" and trace["project_name"] == "TFG-Repeticions-SITL"
    assert trace["output"]["result"] == "COMPLETED" and trace["output"]["checks"] == "1/1"
    assert trace["metadata"]["tfg_import"] in bridge.VERIFIABLE_IMPORTS
    assert trace["metadata"]["tfg_approvals"] == "DELEGATED_BY_OPERATOR_FOR_THE_SERIES"
    names = [s["name"] for s in plan.spans]
    for step in ("1. Model: qwen3-4b-instruct-64k", "2. Planificació i validació", "3. Aprovacions de l'operador",
                 "4. Execució a ArduPilot SITL", "5. Reverificació independent"):
        assert step in names
    assert all(s["trace_id"] == trace["id"] for s in plan.spans)
    llm = next(s for s in plan.spans if s["type"] == "llm")
    assert llm["usage"] == {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    groups = {s["name"]: s["id"] for s in plan.spans}
    inner = {s["name"]: s.get("parent_span_id") for s in plan.spans}
    assert inner["supervisor:agent:mission"] == groups["2. Planificació i validació"]
    assert inner["supervisor:validation:global_validation"] == groups["supervisor:agent:mission"]
    assert inner["supervisor:validation:RUN_START"] == groups["4. Execució a ArduPilot SITL"]


def test_ids_are_deterministic_and_bound_to_the_project(tmp_path):
    reps = load(tmp_path, write_repetition(tmp_path))
    a = series.build_plan(reps, series="prova")
    b = series.build_plan(reps, series="prova")
    c = series.build_plan(reps, series="prova", project="altre-projecte")
    assert [t["id"] for t in a.traces] == [t["id"] for t in b.traces]
    assert a.traces[0]["id"] != c.traces[0]["id"]


def test_a_repetition_without_model_call_is_reported_not_sent(tmp_path):
    table = write_repetition(tmp_path)
    request = tmp_path / "missions/SUP-X/request.json"
    data = json.loads(request.read_text())
    data["intent_provenance"]["records"] = []
    request.write_text(json.dumps(data))
    plan = series.build_plan(load(tmp_path, table), series="prova")
    assert not plan.traces and plan.errors


def test_send_refuses_another_project_than_the_plan(tmp_path):
    plan = series.build_plan(load(tmp_path, write_repetition(tmp_path)), series="prova")
    with pytest.raises(bridge.ExportError, match="destination"):
        bridge.send_import(plan, authorized=True, record_path=tmp_path / "r.jsonl", root=tmp_path / "led",
                           max_traces=1, environ={})


def test_the_plan_passes_the_check_the_sender_runs_before_connecting(tmp_path):
    from mission_control.tracing.export import opik
    plan = series.build_plan(load(tmp_path, write_repetition(tmp_path)), series="prova")
    opik._check_payload_matches_destination(plan)  # adopted spans get span| scopes derived for this series
    ids = {s["id"] for s in plan.spans} | {plan.traces[0]["id"]}
    assert all(s.get("parent_span_id") in ids | {None} for s in plan.spans)
    assert sum("parent_span_id" not in s for s in plan.spans) == 5  # only the five steps hang from the trace
