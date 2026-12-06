"""View D: the previous benchmark and the extended five-strategy evaluation, kept as separate experiments."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from mission_control.observation import mission_story as ms


@pytest.fixture(scope="module")
def ext():
    return ms.story("llm-strategy-benchmark")


def test_both_evaluations_are_offered_separately_in_view_d():
    demo = {r["id"]: r["demo"] for r in ms.stories() if r.get("demo")}
    assert demo["llm-benchmark"].startswith("D1") and demo["llm-strategy-benchmark"].startswith("D2")
    assert {"real-sitl-EXE-240672bc97e8", "llm-run-nominal", "llm-run-reorder"} <= set(demo)
    prev = ms.story("llm-benchmark")
    assert prev["trials"] == 72 and prev["traceability"]["service_metric_rows"] == 228


def test_five_strategies_with_their_own_denominators(ext):
    rows = {t["variant"]: t for t in ext["table"]}
    assert {v: (rows[v]["plan_correct"], rows[v]["plan_total"]) for v in "ABCDE"} == \
        {"A": (6, 7), "B": (6, 7), "C": (4, 7), "D": (6, 7), "E": (7, 7)}
    assert all((rows[v]["reject_correct"], rows[v]["reject_total"]) == (2, 2) for v in "ABCDE")
    assert not rows["A"]["uses_model"] and not rows["B"]["uses_model"] and rows["E"]["uses_model"]


def test_new_and_reused_model_responses_are_not_double_counted(ext):
    rows = {t["variant"]: t for t in ext["table"]}
    assert {v: (rows[v]["new_model_responses"], rows[v]["reused_model_responses"]) for v in "CDE"} == \
        {"C": (32, 63), "D": (37, 81), "E": (12, 0)}
    r = ext["responses"]
    assert (r["new_real"], r["reused_in_this_matrix"], r["in_this_matrix"], r["distinct_real_overall"]) == (81, 144, 225, 309)


def test_cases_where_the_model_fails_and_the_heuristic_succeeds_are_listed(ext):
    fails = {x["case"]: x["llm_wrong"] for x in ext["llm_fails_heuristic_right"]}
    assert fails == {"E_energy_assignment": ["C", "D"], "F_unavailable": ["C"], "I_route_alternatives": ["C"]}
    assert [h["case"] for h in ext["heuristic_fails"]] == ["B_paraphrase"]


def test_the_hybrid_advantage_is_explained_by_a_lexical_control(ext):
    assert ext["lexical_control"]["status"] == "PLAN" and ext["lexical_control"]["model_calls"] == 0
    assert ext["lexical_control"]["external_check"]["passed"]
    assert any("no demuestra superioridad general" in x for x in ext["reading"])


def test_failed_prompt_logging_limitation_is_reported_not_repaired(ext):
    assert sum(t["prompt_hash_mismatches"] for t in ext["table"]) == 4
    assert any("prompt_hash_mismatches" in x for x in ext["reading"])
    assert ext["verification"]["seals"][0] == {"folder": "evaluation/agent_strategy_20261128", "files": 139,
                                                "mismatches": [], "verified": True}


def test_original_figures_are_served_unchanged_and_nothing_else():
    from mission_control.interfaces.web import server
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        for which, name in (("strategy", "contract-results.png"), ("benchmark", "planning-comparison.png")):
            body = urllib.request.urlopen(f"{base}/api/figures/{which}/{name}", timeout=10).read()
            assert body == (ms.FIGURES[which] / name).read_bytes()
        for bad in ("strategy/..%2FREPORT.md", "strategy/provenance.json", "other/a.png", "benchmark/calls-and-errors.svg"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(f"{base}/api/figures/{bad}", timeout=10)
            assert e.value.code == 404
        detail = json.load(urllib.request.urlopen(base + "/api/stories/llm-strategy-benchmark", timeout=10))
        assert detail["presentation"] == "STRATEGY_BENCHMARK"
    finally:
        srv.shutdown()
