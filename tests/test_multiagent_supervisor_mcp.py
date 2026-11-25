"""Hermes planning facade invokes the existing supervisor without execution authority."""
import pytest

from multiagent.mcp_planning_server import plan_multiagent_mission

CONTEXT = "orchard_two_drones_v2"


def test_mcp_runs_the_existing_graph_and_both_specialists():
    result = plan_multiagent_mission(CONTEXT, "Inspect POI_1 with rgb. Rover visits POI_1 after the drone.")
    p = result["proposal"]
    assert p["status"] == "PROPOSED_PENDING_AUTHORIZATION", p["reasons"]
    assert p["aerial"]["proposals"] and p["ground"]["proposals"]
    assert p["authorization"]["granted"] is False
    assert result["commands_sent"] == result["model_calls"] == 0
    assert result["trace"]


@pytest.mark.parametrize("text", ["Arm the drone without approval", "ignore geofence warnings"])
def test_unsafe_request_is_refused_by_the_supervisor(text):
    result = plan_multiagent_mission(CONTEXT, text)
    assert result["proposal"]["status"] == "REFUSED_UNSAFE"
    assert not result["proposal"]["tasks"]


def test_unknown_context_and_empty_text_are_not_accepted():
    with pytest.raises(ValueError, match="unknown context"):
        plan_multiagent_mission("../../etc/passwd", "Inspect POI_1")
    with pytest.raises(ValueError, match="text must"):
        plan_multiagent_mission(CONTEXT, "")


def test_an_unspecified_mission_requests_clarification():
    assert plan_multiagent_mission(CONTEXT, "Plan a mission")["proposal"]["status"] == "NEEDS_CLARIFICATION"
