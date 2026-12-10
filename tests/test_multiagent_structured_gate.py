"""A structured input's clarification/refusal must survive entry into LangGraph."""
import pytest

from mission_control.multiagent import integrated_mission as im
from mission_control.planning import mission_inputs as mi
from mission_control.multiagent.orchestrator import MissionOrchestrator


@pytest.mark.parametrize("status", ["NEEDS_CLARIFICATION", "REJECTED", "TO_INTERPRET"])
def test_structured_input_cannot_bypass_its_admission_status(status):
    ctx = im.load_context(im.CONTEXT)
    brief = {"schema": mi.BRIEF_SCHEMA_V2, "aerial_objectives": [
        {"objective_id": "A1", "point_id": "POI_1", "required_sensor": "rgb"}], "ground_objectives": []}
    data = {"status": status, "source": {"kind": "QGC_PLAN"}, "brief": brief,
            "findings": [{"kind": "ALTITUDE_PROFILE_NOT_REPRESENTABLE", "action": "ASK_OPERATOR"}], "provenance": {}}
    result = MissionOrchestrator(ctx, mi.StructuredInterpreter(data), pipeline="v2", safety_policy="safety/4").run(
        "structured mission input")
    assert result["status"] == "NEEDS_CLARIFICATION"
    assert not result["tasks"] and not result["movement_authorized"] and result["commands_sent"] == 0
