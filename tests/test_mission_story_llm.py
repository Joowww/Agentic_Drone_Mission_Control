"""Viewer reader over recorded generative planning: only recorded calls, messages and decisions, correctly classed."""
import pytest

from mission_control.observation import mission_story as ms


def test_demo_selection_offers_the_four_academic_cases():
    demo = {r["id"]: r["demo"] for r in ms.stories() if r.get("demo")}
    assert sorted(v[0] for v in demo.values()) == ["A", "B", "C", "D", "D"]   # D1 previous, D2 extended
    assert demo["real-sitl-EXE-240672bc97e8"].startswith("A") and demo["llm-benchmark"].startswith("D")


def test_replanning_case_shows_which_agents_called_the_model_and_what_validators_did():
    s = ms.story("llm-run-reorder")
    assert s["planning_kind"] == "REAL_LLM_INFERENCE" and s["real_model_responses"] == 8
    assert s["providers"] == [{"provider": "ollama", "model": "qwen3-4b-instruct-64k:latest"}]
    assert s["calls_per_agent"] == {"SupervisorAgent": 1, "DroneAgent_drone_01": 2, "DroneAgent_drone_02": 2, "RoverAgent_rover_01": 3}
    rover = [o for o in s["model_outcomes"] if o["agent"] == "RoverAgent_rover_01"]
    assert rover[0]["model_proposal"]["action"] == "KEEP" and rover[0]["deterministic_result"]["status"] == "INFEASIBLE"
    assert rover[1]["model_proposal"] == {"action": "REORDER", "point_sequence": ["GP_N1", "GP_N2", "GP_N3"]}
    assert rover[1]["next_supervisor_step"]["decision"] == "REQUEST_INDEPENDENT_REVALIDATION"
    assert rover[2]["revision"] == 1 and rover[2]["deterministic_result"]["status"] == "PROPOSED_PENDING_AUTHORIZATION"
    assert [o["consumed_as_intent"] for o in s["model_outcomes"]].count(True) == 1
    assert all(c["response_hash_verified"] for c in s["calls"])
    classes = {m["class"] for m in s["messages"]}
    assert classes == {"REAL_LLM_INFERENCE", "HEURISTIC", "DETERMINISTIC_VALIDATION"}
    assert all(m["class"] == "DETERMINISTIC_VALIDATION" for m in s["messages"] if m["kind"] == "SUPERVISOR_DECISION")


@pytest.mark.parametrize("sid,kind", [("llm-run-provider_failure", "MODEL_INFERENCE_ERROR"),
                                      ("llm-run-invalid_reply", "SYNTHETIC_MODEL_FIXTURE")])
def test_controls_are_never_shown_as_real_inference(sid, kind):
    s = ms.story(sid)
    assert s["real_model_responses"] == 0 and s["planning_kind"] != "REAL_LLM_INFERENCE"
    assert "No es una salida del modelo" in s["banner"]
    assert all(c["data_kind"] != "MODEL_OUTPUT" for c in s["calls"])
    assert all(m["class"] != "REAL_LLM_INFERENCE" for m in s["messages"])


def test_benchmark_is_reported_as_measured_without_claiming_improvement():
    b = ms.story("llm-benchmark")
    t = b["traceability"]
    assert (t["service_metric_rows"], t["unique_call_ids"], t["per_variant"]) == (228, 228, {"C": 96, "D": 132})
    assert t["all_model_output"] and t["demo_calls_in_benchmark"] and t["demo_response_hashes_verified"]
    assert b["trials"] == 72
    rows = {r["variant"]: r for r in b["table"]}
    assert [rows[v]["tp"] for v in "ABCD"] == [9, 9, 3, 9] and all(rows[v]["tn"] == 9 for v in "ABCD")
    assert rows["D"]["median_total_s"] > 50 * rows["B"]["median_total_s"]
    assert any("no mejora" in x for x in b["reading"])
    assert b["verification"]["seals"][0]["verified"]


def test_the_sealed_benchmark_trials_are_listed_separately_from_this_candidates_run():
    ids = {r["id"] for r in ms.stories()}
    assert {"llm-trial-reorder", "llm-run-reorder"} <= ids
    assert ms.story("llm-trial-reorder")["origin"] == "ensayo del benchmark"
    assert ms.story("llm-run-reorder")["origin"] == "ejecución de integración"
