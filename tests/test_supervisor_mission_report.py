"""Mission report from REAL files (session-h01 mission, rover sessions); offline and read-only."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mission_control.observation import mission_report as mr

H01 = Path("/home/joelm/tfg-supervisor-runs/out/SUP-20261124T215735Z-9c3e8ce770")
LIFE = Path("/home/joelm/TFG/Agentic_Drone_Mission_Control/missions/generated/simulation_lifecycle")
HOST = Path("/home/joelm/TFG/rover_demo_evidence/20261124/host-transcripts")


def rover(sid):
    host = HOST / sid
    return {"rover_01": {"operation": LIFE / sid / "operation.json",
                         "trial": LIFE / sid / "trial-result.json" if (LIFE / sid / "trial-result.json").exists() else None,
                         "control": host / "control-report.json" if (host / "control-report.json").exists() else None,
                         "guid": host / "guid-timeout-result.json"}}


@pytest.mark.skipif(not (H01 / "manifest.json").exists(), reason="session-h01 absent")
def test_planned_mission_report_never_claims_execution():
    rep = mr.build_report(H01)
    assert rep["global"] == "PLANNED" and rep["ai"]["provider"] == "eetac" and rep["langgraph_steps"] == 31
    assert all("execution" not in v for v in rep["vehicles"])
    assert "no se ha ejecutado" in rep["summary_es"] and "sintético" in rep["summary_es"]
    assert "del rover fue rechazado" in rep["summary_es"]
    assert json.loads(json.dumps(rep))["schema"] == mr.SCHEMA


@pytest.mark.skipif(not (LIFE / "5e62b0de-67ca-4d44-bf5f-f3ccd6773595").exists(), reason="first metre absent")
def test_first_metre_session_is_completed_but_not_a_plan_execution():
    rep = mr.build_report(vehicle_sources=rover("5e62b0de-67ca-4d44-bf5f-f3ccd6773595"), mission_id="m", scenario="s")
    ex = rep["vehicles"][0]["execution"]
    assert rep["global"] == "COMPLETED" and ex["counts_as_plan_execution"] is False and not ex["safety_events"]
    assert ex["metrics"]["battery"] == "NOT_RECORDED" and ex["metrics"]["max_speed_mps"] <= 0.10


@pytest.mark.skipif(not (HOST / "fe03b239-7b22-48a0-b531-c0bf22e308fb").exists(), reason="route session absent")
def test_route_incident_is_incomplete_with_its_real_numbers():
    rep = mr.build_report(vehicle_sources=rover("fe03b239-7b22-48a0-b531-c0bf22e308fb"), mission_id="m", scenario="s")
    ex = rep["vehicles"][0]["execution"]
    assert rep["global"] == "INCOMPLETE" and ex["metrics"]["waypoints_reached"] == 3
    assert round(ex["metrics"]["distance_m"], 3) == 2.758 and "GUID_TIMEOUT_RESTORATION_NOT_VERIFIED" in ex["safety_events"]
    assert ex["counts_as_plan_execution"] is False and "3 de 3 puntos" in rep["summary_es"]
    assert "| rover_01 | ArduRover | VALIDATED | INCOMPLETE | 3/3 |" in mr.markdown(rep)


def test_missing_report_is_never_completed(tmp_path):
    op = tmp_path / "operation.json"; op.write_text(json.dumps({"state": "FINISHED", "scope": {"owner_id": "x"}}))
    ex = mr.rover_execution({"operation": op})
    assert ex["state"] == "APPROVED" and ex["reasons"] == ["NO_EXECUTION_REPORT"]
