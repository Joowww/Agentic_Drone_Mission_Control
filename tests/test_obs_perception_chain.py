"""Card -> rover chain (observability/obs/perception_chain.py): expectations fixed before running, honest labels,
adversarial cases, and no authorization or actuation anywhere."""
import json

import pytest

from observability.obs import perception_chain


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    out = tmp_path_factory.mktemp("chain")
    assert perception_chain.main(["--out", str(out)]) == 0
    summary = json.loads((out / "summary.json").read_text())
    events = {r["case"]: [json.loads(l) for l in (out / r["case"] / "events.jsonl").read_text().splitlines()]
              for r in summary["results"]}
    return out, summary, events


def _by(summary):
    return {r["case"]: r for r in summary["results"]}


def test_every_case_meets_its_expectation_and_every_score_passes(chain):
    _, summary, _ = chain
    assert summary["passed"] == summary["cases"] == len(perception_chain.CASES) == 8
    for r in summary["results"]:
        assert {k: v for k, v in r["scores"].items() if k != "latency_measured_s" and v != 1.0} == {}, r["case"]


def test_nothing_is_authorized_sent_or_actuated(chain):
    _, summary, events = chain
    for r in summary["results"]:
        d = r["observed_detail"]
        assert d["authorization_granted"] is False and not d["commands_sent"]
        assert d["labels"]["actuation"].startswith("NONE") and d["labels"]["perception"].startswith("SYNTHETIC")
    for evs in events.values():
        assert not [e for e in evs if e["category"] == "RESULT_ACCREDITED"]
        for e in evs:
            if e["category"] in ("EXECUTION", "RESULT_INFERRED") or e["name"].startswith(("rover_double", "perception_")):
                assert e["provenance"]["data_domain"] == "SYNTHETIC_FIXTURE", e["name"]
        rover = [e for e in evs if e["name"] == "rover_task"]
        assert all(e["output"]["executable_now"] is False and "AUTHORIZATION_NOT_GRANTED" in e["output"]["handoff_blocked_by"]
                   for e in rover)


def test_the_full_chain_is_recorded_in_order_for_a_red_card(chain):
    _, _, events = chain
    names = [e["name"] for e in events["K_red_card_to_rover"]]
    steps = ["perception_observation", "observation_validation", "observation_attribution", "target_position",
             "supervisor_decision", "rover_task", "rover_executor_double", "rover_double_position_4", "rover_result"]
    assert [n for n in names if n in steps] == steps
    pos = next(e for e in events["K_red_card_to_rover"] if e["name"] == "target_position")
    assert pos["output"]["matched_poi"] == "POI_3" and pos["attributes"]["localization"].startswith("SIMULATED")
    assert any(e["name"].startswith("llm:") for e in events["K_red_card_to_rover"])  # the agents' spans are there


def test_adversarial_cases(chain):
    _, summary, events = chain
    by = _by(summary)
    assert by["K2_duplicate_observation"]["observed_detail"]["rover_tasks"] == 1
    assert by["K2_duplicate_observation"]["observed_detail"]["coordinator"].count("DUPLICATE") == 1
    for case in ("K3_coordinates_match_no_point", "K4_uncertain_position"):
        assert by[case]["observed_detail"]["gate"] == "REFUSED"
        assert not [e for e in events[case] if e["name"] in ("rover_task", "rover_executor_double")]
    assert by["K5_late_result"]["observed_detail"]["late_admission"] == "LATE"
    assert by["K6_other_mission"]["observed_detail"]["foreign_admission"] == "REJECTED_IDENTITY"
    assert "REFUSED" in by["K6_other_mission"]["observed_detail"]["coordinator"]  # rover_99 is not this mission's
    k7 = by["K7_rover_unavailable"]["observed_detail"]
    assert k7["status"] == "GROUND_TASK_BLOCKED_WAITING_FOR_ROVER_AVAILABILITY" and k7["rover_tasks"] == 0


def test_late_and_foreign_events_never_reach_the_exported_trace(chain):
    out, _, events = chain
    assert not [e for e in events["K5_late_result"] if "second executor report" in (e.get("reason") or "")]
    assert all(e["identity"]["mission_id"] == "chain-K6" for e in events["K6_other_mission"])


def test_refuses_to_overwrite_evidence(chain):
    out, _, _ = chain
    with pytest.raises(SystemExit, match="new or empty"):
        perception_chain.main(["--out", str(out)])
