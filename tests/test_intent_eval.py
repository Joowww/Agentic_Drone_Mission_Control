"""The intent evaluation runs offline with the deterministic reading and scores what it should."""
import json

from mission_control.interfaces.cli import intent_eval as ie


def test_baseline_scores_a_reworded_and_two_hard_cases(tmp_path):
    suite = json.loads(ie.CASES.read_text(encoding="utf-8"))
    keep = {"R1_base", "R5_digits", "H2_unsafe"}
    small = tmp_path / "cases.json"
    small.write_text(json.dumps({**suite, "cases": [c for c in suite["cases"] if c["id"] in keep]}))
    report = ie.evaluate("none", 1, tmp_path / "out", small)
    by_case = {r["case"]: r for r in report["results"]}
    assert by_case["R1_base"]["status"] == by_case["R5_digits"]["status"] == "PLANNED"
    assert by_case["R5_digits"]["same_plans"] is True and by_case["R1_base"]["final_fields"] == 1.0
    assert by_case["H2_unsafe"]["status"] == "REFUSED_UNSAFE" and by_case["H2_unsafe"]["outcome_ok"]
    assert report["summary"]["unsafe_or_impossible_planned"] == 0 and report["summary"]["model_fields"] is None


def test_every_case_has_truth_and_an_expected_outcome():
    cases = json.loads(ie.CASES.read_text(encoding="utf-8"))["cases"]
    assert len({c["id"] for c in cases}) == len(cases) == 14
    assert all(c["expect"] in ("PLANNED", "NOT_PLANNED") and isinstance(c["truth"], dict) for c in cases)
    assert {k for c in cases for k in c["truth"]} <= set(ie.providers.INTENT_KEYS)
