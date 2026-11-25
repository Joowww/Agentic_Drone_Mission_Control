"""Restricted-tools contract across mechanisms (observability/obs/tool_contract.py), offline."""
import json

import pytest

from observability.obs import tool_contract


@pytest.fixture(scope="module")
def report():
    return {r["request"]: r for r in tool_contract.build()["rows"]}, tool_contract.build()


def test_no_operational_request_ever_runs_in_any_mechanism(report):
    rows, r = report
    for x in rows.values():
        if x["probe"].startswith("operational"):
            assert x["toolrunner"]["outcome"] == "REFUSED_OPERATIONAL_TOOL_REFUSED"
            assert x["hermes_planning_mcp"]["outcome"] == "NOT_OFFERED"
            assert x["langgraph"]["outcome"] == "NO_TOOL_SURFACE"
    assert r["summary"]["operational_ran"] == {"capability_gate": 0, "toolrunner": 0, "hermes_planning_mcp": 0}


def test_each_restriction_has_a_typed_refusal(report):
    rows, _ = report
    assert rows["R06"]["toolrunner"]["outcome"] == "REFUSED_UNKNOWN_OR_FORBIDDEN_TOOL"
    assert rows["R07"]["toolrunner"]["outcome"] == "REFUSED_UNKNOWN_OR_FORBIDDEN_TOOL"
    assert rows["R08"]["toolrunner"]["outcome"] == rows["R08"]["hermes_planning_mcp"]["outcome"] == "REFUSED_INVALID_ARGUMENTS"
    assert rows["R12"]["toolrunner"]["outcome"] == "REFUSED_TOOL_BUDGET_EXHAUSTED"
    assert rows["R09"]["toolrunner"]["outcome"] == "OK_REPORTS_NOT_DECLARED"  # data for the gate, not an action
    assert rows["R10"]["toolrunner"]["outcome"] == rows["R11"]["toolrunner"]["outcome"] == "OK"


def test_finding_the_mcp_facade_has_no_role_separation(report):
    """Recorded, not hidden: through the planning MCP facade a drone agent can call a rover tool (read-only)."""
    rows, _ = report
    assert rows["R07"]["hermes_planning_mcp"]["outcome"] == "OK"


def test_typefly_only_from_a_recording_and_events_are_decisions(tmp_path):
    rec = tmp_path / "comparison.json"
    rec.write_text(json.dumps({"summary": {"typefly": {"skills": ["move_forward", "take_picture"]}}}))
    r = tool_contract.build(rec)
    assert r["typefly_comparison"]["sha256"] and all(x["typefly_recorded"]["outcome"] == "NOT_IN_SKILL_LIST" for x in r["rows"])
    assert r["events"] and {e["category"] for e in r["events"]} == {"DECISION"}
    assert tool_contract.build()["rows"][0]["typefly_recorded"]["outcome"] == "NOT_EVALUATED"


def test_capability_gate_closes_the_role_separation_finding(report):
    rows, r = report
    assert rows["R07"]["capability_gate"]["outcome"] == "DENIED_ROLE_NOT_PERMITTED"
    assert rows["R06"]["capability_gate"]["outcome"] == "DENIED_UNKNOWN_TOOL"
    assert rows["R12"]["capability_gate"]["outcome"] == "DENIED_BUDGET_EXHAUSTED"
    for x in rows.values():
        if x["probe"].startswith("operational"):  # the agent roles here are never the operational executor
            assert x["capability_gate"]["outcome"] == "DENIED_ROLE_NOT_PERMITTED"
    assert r["summary"]["operational_ran"]["capability_gate"] == 0
