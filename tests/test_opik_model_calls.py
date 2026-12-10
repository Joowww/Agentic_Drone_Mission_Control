"""Planning runs -> Opik traces for model comparison (offline: nothing is sent)."""
import json

from mission_control.tracing.export import opik, opik_bridge as bridge
from mission_control.tracing.export import opik_model_calls as omc


def mission(tmp_path, name, *, provider="eetac", model="eetac-llm", latency=0.8, ok=True):
    d = tmp_path / name
    (d / "plans").mkdir(parents=True)
    (d / "results").mkdir()
    for p in ("drone_1.plan", "drone_2.plan", "rover.plan"):
        (d / "plans" / p).write_text(json.dumps({"fileType": "Plan", "p": p}))
    rec = {"schema": "tfg.multiagent.model-call/1", "provider": provider, "model": model, "response_model": model,
           "status": "OK" if ok else "ERROR", "data_kind": "MODEL_OUTPUT" if ok else None, "latency_s": latency,
           "at": "2026-12-07T17:50:04.969150+00:00", "usage": {"prompt_tokens": 142, "completion_tokens": 47},
           "prompt_sha256": "a" * 64, "response_sha256": "b" * 64, "purpose": "supervisor_intent", "http_status": 200}
    (d / "request.json").write_text(json.dumps({"text": "two drones and a rover",
                                                "intent_provenance": {"status": "MODEL_INTENT", "records": [rec]},
                                                "model_intent": {"drones_requested": 2}}))
    (d / "results/global_result.json").write_text(json.dumps({"global_status": "PLANNED_PENDING_APPROVAL"}))
    return d


def test_each_run_becomes_one_trace_with_a_native_llm_span(tmp_path):
    dirs = [mission(tmp_path, "SUP-A"), mission(tmp_path, "SUP-B", provider="ollama-local", model="qwen3", latency=5.5)]
    plan = omc.build_plan(dirs, experiment="exp-1")
    assert len(plan.traces) == len(plan.spans) == 2 and not plan.errors
    span = plan.spans[0]
    assert span["type"] == "llm" and span["model"] == "eetac-llm" and span["provider"] == "eetac"
    assert span["usage"] == {"prompt_tokens": 142, "completion_tokens": 47, "total_tokens": 189}
    assert span["end_time"] == "2026-12-07T17:50:05.769150Z"     # start + recorded latency
    assert set(plan.trace_kinds.values()) == {omc.KIND}
    assert {t["metadata"]["tfg_import"] for t in plan.traces} == {"MODEL_CALL_RECORD"}
    assert bridge.egress_findings(plan) == []
    opik.check_export_allowed(plan)                               # not synthetic, not unknown
    opik._check_payload_matches_destination(plan)                 # ids derive from the fixed destination
    s = omc.summary(plan)
    assert s["eetac/eetac-llm"]["n"] == 1 and s["ollama-local/qwen3"]["latency_mean_s"] == 5.5


def test_a_run_without_a_successful_model_call_is_reported_not_sent(tmp_path):
    plan = omc.build_plan([mission(tmp_path, "SUP-X", ok=False)], experiment="exp-1")
    assert plan.traces == [] and plan.errors and "SUP-X" in plan.errors[0]


def test_ids_are_deterministic(tmp_path):
    d = [mission(tmp_path, "SUP-A")]
    assert omc.build_plan(d, experiment="e").traces[0]["id"] == omc.build_plan(d, experiment="e").traces[0]["id"]
    assert omc.build_plan(d, experiment="e").traces[0]["id"] != omc.build_plan(d, experiment="f").traces[0]["id"]
