"""Hermes capture adapter, LangGraph node instrumentation and cross-attempt lineage (real recorded data + real graph)."""
import json

import pytest

from tests.obs_helpers import H, event, ident
from observability.obs import hermes_adapter, langgraph_adapter, lineage, otel
from observability.obs.contract import Category, DataDomain
from pathlib import Path
SNAPSHOT = Path(__file__).resolve().parents[1]

CAPTURE = SNAPSHOT / "evaluation/observability/agri_planning_h1_nous_2026_10_24/capture/hermes-events-2026-10-24.jsonl"


@pytest.fixture(scope="module")
def hermes_events():
    return hermes_adapter.to_events(hermes_adapter.load(CAPTURE), mission_id="m", attempt_id="a",
                                    data_domain=DataDomain.REAL_RUN_RECORDED)


def test_hermes_llm_calls_are_measured_spans_and_tool_calls_point_events(hermes_events):
    llm = [e for e in hermes_events if e.name == "hermes:llm_call"]
    tools = [e for e in hermes_events if e.name.startswith("hermes:tool:")]
    assert len(llm) == 3 and len(tools) == 4
    assert all(e.duration_s and e.duration_clock == "HOST_UTC_DIFFERENCE" for e in llm)
    assert llm[0].duration_s == pytest.approx(29.696, abs=0.01)                 # started/ended epochs of the capture
    assert all(e.duration_s is None and e.attributes["hermes_reported_duration_ms"] for e in tools)
    assert all(e.attributes["usage_kind"] == "SERVICE_REPORTED_NOT_COST" for e in llm)
    assert {e.identity.agent_id for e in hermes_events} == {"hermes"}


def test_hermes_tool_calls_never_become_spans_with_invented_starts(hermes_events):
    proj = otel.project(hermes_events, service_version="t")
    for s in proj["spans"]:
        if s["name"].startswith("planning:hermes:tool:"):
            assert s["end_ns"] == s["start_ns"] and s["attributes"]["tfg.duration.measured"] is False


def test_unknown_capture_schema_is_refused():
    with pytest.raises(ValueError, match="unsupported Hermes capture schema"):
        hermes_adapter.to_events([{"schema": "tfg.hermes.capture/2", "event_type": "llm_call"}], mission_id="m",
                                 attempt_id="a")


def test_langgraph_nodes_become_decisions_of_the_node_that_ran():
    from mission_control.interactive.waypoint_graph import waypoint_mission_graph
    from mission_control.domain.mission import MissionDefinition
    mission = MissionDefinition.model_validate_json((SNAPSHOT / "evaluation/observability/agri_site_fleet_export_2026_10_27/packages/a_historical_h2_sitl/missions/H2_drone_01.drone_01.mission.json").read_text())
    final, events = langgraph_adapter.traced_invoke(waypoint_mission_graph, {"mission": mission}, mission_id="m",
                                                    attempt_id="a", graph_name="wmg")
    assert [e.identity.agent_id for e in events] == ["langgraph:evaluate_waypoint_mission", "langgraph:waypoint_final_report"]
    assert all(e.category == Category.DECISION and e.duration_s is not None for e in events)
    assert final["mission_status"] == "FEASIBLE"
    windy = mission.model_copy(update={"environment": mission.environment.model_copy(update={"wind_speed_kmh": 45})})
    final, events = langgraph_adapter.traced_invoke(waypoint_mission_graph, {"mission": windy}, mission_id="m",
                                                    attempt_id="b", graph_name="wmg")
    nodes = [e.identity.agent_id for e in events]
    assert "langgraph:waypoint_replanner" in nodes                              # the replanner really ran
    rejected = [e for e in events if e.status.value == "REJECTED"]
    assert rejected and rejected[0].reason


def test_lineage_joins_only_on_the_same_verified_plan(tmp_path):
    from observability.obs.contract import Evidence
    good = Evidence(path="p", sha256=H, role="r", verified=True)
    a = [event("x", identity=ident(attempt_id="a1", plan_sha256=H), evidence=(good,))]
    b = [event("y", identity=ident(attempt_id="a2", plan_sha256=H), evidence=(good,))]
    assert lineage.lineage({"a1": a, "a2": b})["m1"]["join_verified"] is True
    other = "b" * 64
    c = [event("z", identity=ident(attempt_id="a3", plan_sha256=other))]
    joined = lineage.lineage({"a1": a, "a3": c})["m1"]
    assert joined["join_verified"] is False and joined["joined_by"].startswith("mission_id only")
    unverified = [event("w", identity=ident(attempt_id="a4", plan_sha256=H))]
    assert lineage.lineage({"a1": a, "a4": unverified})["m1"]["join_verified"] is False

