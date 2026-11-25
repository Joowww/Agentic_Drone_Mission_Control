"""Offline integrated mission demo (observability/obs/mission_demo.py): outcomes, labels, identities, exports.

The demo runs real TFG code offline with TEST-DOUBLE LLM responders and a SYNTHETIC kinematic executor; these tests
check that every event says so, that no J4 identity is invented and that nothing is accredited from synthetic data.
"""
import hashlib
import json
from pathlib import Path

import pytest

from observability.obs import mission_demo

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo")
    assert mission_demo.main(["--out", str(out)]) == 0
    summary = json.loads((out / "summary.json").read_text())
    events = {r["case"]: [json.loads(l) for l in (out / r["case"] / "events.jsonl").read_text().splitlines()]
              for r in summary["results"]}
    return out, summary, events


def test_every_case_meets_its_expectation_fixed_before_running(demo):
    _, summary, _ = demo
    assert summary["passed"] == summary["cases"] == len(mission_demo.CASES)
    assert all(r["scores"]["decision_correct"] == 1.0 and r["scores"]["idempotent_reimport"] == 1.0
               for r in summary["results"])


def test_llm_calls_are_labelled_test_doubles_never_real(demo):
    _, _, events = demo
    llm = [e for evs in events.values() for e in evs if e["name"].startswith("llm:")]
    assert llm and {e["attributes"]["execution_kind"] for e in llm} == {"TEST_DOUBLE_LLM_CALL"}


def test_executor_and_its_results_are_synthetic_and_never_accredited(demo):
    _, _, events = demo
    for evs in events.values():
        for e in evs:
            if e["name"] in ("executor_double", "double_position_final"):
                assert e["provenance"]["data_domain"] == "SYNTHETIC_FIXTURE"
            assert e["category"] != "RESULT_ACCREDITED"


def test_j4_identities_only_from_real_versioned_start_records(demo):
    _, _, events = demo
    refs = {json.dumps(e["identity"]["j4"], sort_keys=True) for evs in events.values() for e in evs if e["identity"]["j4"]}
    assert refs, "case D must carry the real START reference"
    for ref in map(json.loads, refs):
        path = ROOT / ref["source_path"]
        assert ref["source"] == "LIFECYCLE_RECORD" and hashlib.sha256(path.read_bytes()).hexdigest() == ref["source_sha256"]
        record = json.loads(path.read_text())
        assert (record["owner_id"], record["finished_at"]) == (ref["owner_id"], ref["start_finished_at"])
    assert all(not e["identity"]["j4"] for case, evs in events.items() if not case.startswith("D_") for e in evs)


def test_foreign_start_result_is_rejected_by_identity(demo):
    _, summary, events = demo
    d = next(r for r in summary["results"] if r["case"] == "D_foreign_start")
    assert d["observed_detail"]["foreign_admission"] == "REJECTED_IDENTITY"
    assert all(e["name"] != "foreign_start_result" for e in events["D_foreign_start"])


def test_d1_altitude_is_preserved_through_the_built_missions(demo):
    _, _, events = demo
    executed = [e for e in events["A_valid_plan_altitude"] if e["name"] == "executor_double"]
    assert executed and all(e["output"]["altitudes_m"] == [12.0] for e in executed)


def test_synthetic_area_never_authorizes_a_real_operation(demo):
    _, _, events = demo
    area = next(e for e in events["B2_synthetic_area_real_operation"] if e["name"] == "operating_area")
    assert area["output"]["status"] == "INSIDE_UNACCREDITED_AREA" and area["status"] == "REJECTED"
    outside = next(e for e in events["B_outside_area"] if e["name"] == "operating_area")
    assert outside["output"]["status"] == "OUTSIDE_DECLARED_AREA"
    ambiguous = next(e for e in events["B3_ambiguous_reference"] if e["name"] == "operating_area")
    assert ambiguous["output"]["status"] == "AMBIGUOUS_SPATIAL_REFERENCE"
    assert area["output"]["area_kind"] == "SYNTHETIC"


def test_two_drones_fly_sequentially_under_the_real_mutex(demo):
    _, _, events = demo
    evs = events["E_two_drones_sequential"]
    assert [e["status"] for e in evs if e["name"] == "concurrent_admission"] == ["REJECTED"]
    assert len([e for e in evs if e["name"] == "executor_double"]) == 2


def test_handoff_and_its_refusals(demo):
    _, summary, _ = demo
    by = {r["case"]: r["observed_detail"] for r in summary["results"]}
    assert by["F_red_card_handoff"]["handoff"] == by["F2_yellow_card"]["handoff"] == "ACCEPTED"
    assert by["F3_unknown_class"]["handoff"] == by["G_no_localization"]["handoff"] == "REFUSED"


@pytest.mark.parametrize("case,agent", [("H_agent_timeout", "mission_orchestrator"),
                                        ("H2_drone_agent_timeout", "drone_swarm_agent"),
                                        ("H3_rover_agent_timeout", "rover_agent")])
def test_agent_timeout_is_an_error_never_an_approval(demo, case, agent):
    out, summary, events = demo
    errors = [e for e in events[case] if e["category"] == "ERROR" and e["identity"]["agent_id"] == agent]
    assert errors and all(e["status"] == "ERROR" and "TimeoutError" in e["reason"] for e in errors)
    assert not any("propagated" in (e.get("reason") or "") for e in events[case])  # no exception escapes run()
    detail = next(r["observed_detail"] for r in summary["results"] if r["case"] == case)
    assert detail["authorization_granted"] is False and not detail["commands_sent"]
    assert detail["final_status"] == ("BLOCKED_INFRASTRUCTURE_ERROR" if case == "H_agent_timeout"
                                      else "PROPOSED_PENDING_AUTHORIZATION")
    otlp = json.loads((out / case / "otlp_traces.json").read_text())
    spans = otlp["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert any(s["status"].get("code") == 2 for s in spans)  # STATUS_CODE_ERROR in the OTLP projection
    opik = json.loads((out / case / "opik_evaluation.json").read_text())
    assert json.dumps(opik).count('"error_captured"') >= 1


def test_replanner_node_really_ran(demo):
    _, summary, events = demo
    assert any(e["identity"]["agent_id"] == "langgraph:waypoint_replanner" for e in events["J_replanning"])


def test_sim_time_never_lands_on_host_time_and_opik_gate_blocks_synthetic(demo):
    out, summary, _ = demo
    for r in summary["results"]:
        otlp = json.loads((out / r["case"] / "otlp_traces.json").read_text())
        spans = otlp["resourceSpans"][0]["scopeSpans"][0]["spans"]
        assert all(s["name"] != "telemetry_observed:double_position_final" for s in spans)
        if r["case"] != "D_foreign_start":
            assert r["opik_gate"].startswith("BLOCKED")
    assert next(r for r in summary["results"] if r["case"] == "A_valid_plan_altitude")["otel_unmapped"] > 0


def test_evaluation_artifacts_are_local_and_complete(demo):
    out, summary, _ = demo
    for r in summary["results"]:
        ev = json.loads((out / r["case"] / "opik_evaluation.json").read_text())
        assert ev["status"] == "LOCAL_ARTIFACT_NOT_SENT"
        item = ev["bodies"]["dataset_items"]["items"][0]
        exp = ev["bodies"]["experiment_items"]["experiment_items"][0]
        assert exp["dataset_item_id"] == item["id"] and exp["trace_id"] == ev["trace_id"] == item["trace_id"]
        assert all(isinstance(s["value"], float) for b in ev["bodies"]["feedback_scores"] for s in b["scores"])


def test_existing_evidence_is_never_overwritten(tmp_path):
    (tmp_path / "keep.txt").write_text("x")
    with pytest.raises(SystemExit, match="new or empty"):
        mission_demo.main(["--out", str(tmp_path)])


def test_no_event_is_lost_to_an_id_collision(demo):
    """Regression: two drone missions in case A shared LangGraph event ids and the ledger refused the second as CONFLICT."""
    _, summary, _ = demo
    assert all(r["admissions"] == ["ACCEPTED"] for r in summary["results"]), \
        {r["case"]: r["admissions"] for r in summary["results"] if r["admissions"] != ["ACCEPTED"]}
