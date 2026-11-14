"""Consolidated outcome report over the offline demo and the card-to-rover chain: every case lands in the class fixed
here before running, and the report never shows a granted authorization."""
import json

import pytest

from observability.obs import mission_demo, outcome_report, perception_chain

EXPECTED = {
    "COMPLETED": {"A_valid_plan_altitude", "E_two_drones_sequential", "K_red_card_to_rover", "K1_yellow_card_to_rover",
                  "K2_duplicate_observation", "K5_late_result", "K6_other_mission"},
    "ACCEPTED": {"F_red_card_handoff", "F2_yellow_card"},
    "FAILED": {"H_agent_timeout", "H2_drone_agent_timeout", "H3_rover_agent_timeout"},
    "REJECTED": {"B_outside_area", "B2_synthetic_area_real_operation", "B3_ambiguous_reference", "C_battery_wind",
                 "D_foreign_start", "F3_unknown_class", "G_no_localization", "I_invalid_llm_response", "J_replanning",
                 "K3_coordinates_match_no_point", "K4_uncertain_position", "K7_rover_unavailable"},
}


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    d, c, out = (tmp_path_factory.mktemp(n) for n in ("demo", "chain", "report"))
    assert mission_demo.main(["--out", str(d)]) == 0 and perception_chain.main(["--out", str(c)]) == 0
    assert outcome_report.main(["--run", str(d), "--run", str(c), "--out", str(out)]) == 0
    return out, json.loads((out / "outcome_report.json").read_text())


def test_every_case_is_in_its_expected_class(report):
    _, r = report
    got = {cls: set(p.get("case_ids", [])) for cls, p in r["per_class"].items()}
    assert {k: v for k, v in got.items() if v} == EXPECTED
    assert r["total"] == r["expectations_met"] == 24 and r["per_class"]["INCONCLUSIVE"]["cases"] == 0


def test_failures_are_visible_and_never_authorized(report):
    _, r = report
    failed = r["per_class"]["FAILED"]
    assert failed["otel_error_spans"] > 0 and failed["fallback_pending"] == 2
    assert all(p.get("authorization_granted", 0) == 0 for p in r["per_class"].values())
    assert r["nothing_sent"] is True


def test_opik_send_is_prepared_never_performed(report):
    _, r = report
    prep = r["opik_send_preparation"]
    assert prep["status"] == "PREPARED_NOT_SENT" and prep["item_counts"]["traces"] == 24
    assert all(len(h) == 64 for h in prep["content_sha256_without_ids"].values())
    assert sum(prep["send_gate"].values()) == 24
    assert any(g.startswith("BLOCKED: plan contains synthetic traces") for g in prep["send_gate"])
    assert any("allow_synthetic" in x for x in prep["requires"])


def test_markdown_and_no_overwrite(report):
    out, _ = report
    assert "| FAILED | 3 | 3 |" in (out / "outcome_report.md").read_text()
    with pytest.raises(SystemExit, match="new or empty"):
        outcome_report.main(["--run", str(out), "--out", str(out)])
