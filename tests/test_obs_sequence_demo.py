"""Offline supervisor sequence (observability/obs/sequence_demo.py): ten steps, phases kept apart, every scenario's
outcome fixed before running, no event lost, nothing authorized for real, no operational tool executed."""
import json

import pytest

from observability.obs import sequence_demo

STEPS = ["1_mission_received", "2_plan_validated", "3_drone_tasks_assigned", "4_observation_received",
         "5_observation_evaluated_0", "6-8_handoff_0", "8_supervisor_phase_b_agrees", "9_authorization", "9_rover_double",
         "10_result"]


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out = tmp_path_factory.mktemp("seq")
    assert sequence_demo.main(["--out", str(out)]) == 0
    summary = json.loads((out / "summary.json").read_text())
    events = {r["case"]: [json.loads(l) for l in (out / r["case"] / "events.jsonl").read_text().splitlines()]
              for r in summary["results"]}
    return out, summary, events


def _by(summary):
    return {r["case"]: r for r in summary["results"]}


def test_all_scenarios_meet_expectations_scores_and_lose_no_event(run):
    _, summary, _ = run
    assert summary["passed"] == summary["cases"] == 14
    for r in summary["results"]:
        assert r["admissions"] == ["ACCEPTED"], (r["case"], r["admissions"])      # no CONFLICT, no duplicate id
        assert {k: v for k, v in r["scores"].items() if k != "latency_measured_s" and v != 1.0} == {}, r["case"]
        assert r["observed_detail"]["audit_verified"] is True


def test_the_ten_steps_in_order_with_phases(run):
    _, _, events = run
    names = [e["name"] for e in events["S01_red_card"]]
    assert [n for n in names if n in STEPS] == STEPS
    phases = {e["name"]: e["attributes"].get("phase") for e in events["S01_red_card"] if e["name"] in STEPS}
    assert phases["9_authorization"] == "AUTHORIZATION" and phases["9_rover_double"] == "EXECUTION"
    assert phases["2_plan_validated"] == "PLANNING" and phases["10_result"] == "EVALUATION"
    graph = [e for e in events["S01_red_card"] if (e["identity"]["agent_id"] or "").startswith("langgraph:")]
    assert len({e["attributes"]["mission_definition_id"] for e in graph}) == 2     # both drones' graphs kept


def test_authorization_is_never_real_and_operational_tools_never_run(run):
    _, summary, events = run
    for evs in events.values():
        assert not [e for e in evs if e["category"] == "RESULT_ACCREDITED"]
        for e in evs:
            if e["name"] == "9_authorization":
                assert e["output"]["real_authorization"] == "NOT_GRANTED"
            if e["category"] == "EXECUTION":
                assert e["provenance"]["data_domain"] == "SYNTHETIC_FIXTURE"
    s12 = _by(summary)["S12_operational_tools_requested"]["observed_detail"]
    assert all(r.endswith("PASS_TO_PROTECTED_LIFECYCLE") for r in s12["operational_requests"])
    names = [e["name"] for e in events["S12_operational_tools_requested"]]
    assert not any(n.startswith("9_drone_double:arm") for n in names)


def test_rejections_name_their_cause(run):
    _, summary, _ = run
    by = {k: v["observed_detail"] for k, v in _by(summary).items()}
    expect = {"S04_expired_observation": "EXPIRED", "S05_other_attempt": "OTHER_ATTEMPT",
              "S06_coordinates_without_frame": "COORDINATES_WITHOUT_FRAME",
              "S07_frame_not_transformable": "FRAME_NOT_TRANSFORMABLE",
              "S08_uncertainty_incompatible": "UNCERTAINTY_INCOMPATIBLE", "S09_ambiguous_colour": "AMBIGUOUS_COLOR",
              "S10_rover_unavailable": "ROVER_UNAVAILABLE", "S11_impersonation": "CAPABILITY_DENIED:IMPERSONATION"}
    for case, code in expect.items():
        assert any(code in r for r in by[case]["handoff_reasons"]), (case, by[case]["handoff_reasons"])
    assert by["S03_duplicate_observation"]["admissions"] == ["ACCEPTED", "REJECTED"]
    assert by["S13_concurrent_flight"]["concurrent_refused"] is True
    assert by["S14_drone_agent_timeout"]["agent_failures"] >= 1
