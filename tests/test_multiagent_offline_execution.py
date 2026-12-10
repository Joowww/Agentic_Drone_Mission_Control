"""A live three-agent plan reaches a terminal offline result through checked fixture tasks."""
import copy

import pytest

from mission_control.multiagent import integrated_mission as im, offline_execution as oe


@pytest.fixture(scope="module")
def planned():
    result = im.run()
    assert result["status"] == "PROPOSED_PENDING_AUTHORIZATION"
    context = im.load_context(im.CONTEXT)
    site, fleet = im._site_fleet(context)
    return result["final"], context, site, fleet


def session(planned, proposal=None, attempt="attempt-1"):
    p, context, site, fleet = planned
    return oe.OfflineExecution(proposal if proposal is not None else p, context=context, site=site,
                               fleet=fleet, attempt_id=attempt)


def test_three_agents_complete_a_mission_and_return_evidence(planned, monkeypatch):
    # A tripwire on the operational endpoints proves that completion does not call them.
    import socket
    import subprocess
    from ros2_gazebo import ros2_flight_control as flight, rover_ground_executor as ground
    def forbidden(*args, **kwargs):
        raise AssertionError("operational endpoint reached")
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(flight, "_run_ros_command", forbidden)
    monkeypatch.setattr(ground, "start_ground_trial", forbidden)
    execution = session(planned)
    report = execution.run(approval=execution.approval_scope())
    assert report["status"] == "COMPLETED_OFFLINE", report
    assert set(report["tasks"].values()) == {"COMPLETED"}
    assert {r["agent"] for r in report["results"].values()} == {"drone_swarm_agent", "rover_agent"}
    assert all(r["stopped"] and r["planned_distance_m"] > 0 and not r["physical_effect"]
               for r in report["results"].values())
    assert report["commands_sent"] == report["vehicles_contacted"] == 0
    assert not report["movement_authorized"] and report["operational_authorization"] == "NOT_GRANTED"
    assert {e["attempt_id"] for e in report["events"]} == {"attempt-1"}
    assert {e["mission_id"] for e in report["events"]} == {planned[0]["mission_id"]}
    events = report["events"]
    rover_start = next(e["sequence"] for e in events if e["task_id"].startswith("GROUND") and e["state"] == "RUNNING")
    assert all(e["sequence"] < rover_start for e in events
               if e["task_id"].startswith("AIR") and e["state"] == "COMPLETED")
    assert len(report["fixture_executions"]) == len(set(report["fixture_executions"])) == len(report["tasks"])


def test_missing_or_wrong_approval_never_executes_and_can_resume(planned):
    execution = session(planned)
    for approval in (None, {"granted": True}, session(planned, attempt="another").approval_scope()):
        result = execution.run(approval=approval)
        assert result["status"] == "PENDING_AUTHORIZATION" and result["fixture_executions"] == []
    assert execution.run(approval=execution.approval_scope())["status"] == "COMPLETED_OFFLINE"


def test_duplicate_calls_return_cached_results_without_execution(planned):
    execution = session(planned)
    first = execution.run(approval=execution.approval_scope())
    second = execution.run(approval=execution.approval_scope())
    assert second == first
    second["results"].clear()
    assert execution.run() == first


@pytest.mark.parametrize("outcome", ["FAILED", "TIMEOUT"])
def test_aerial_failure_cancels_ground_and_never_retries(planned, outcome):
    execution = session(planned)
    task = planned[0]["template"]["execution_order"][0]
    result = execution.run(approval=execution.approval_scope(), outcomes={task: outcome})
    assert result["status"] == "FAILED" and result["error"] == outcome
    assert not result["results"] and result["fixture_executions"] == []
    assert all(state == "CANCELLED" for tid, state in result["tasks"].items() if tid != task)
    assert execution.run(approval=execution.approval_scope()) == result


def test_cancellation_between_air_and_ground_is_terminal(planned):
    execution = session(planned)
    ground_id = planned[0]["template"]["ground_tasks"][0]["task_id"]
    result = execution.run(approval=execution.approval_scope(), cancel_before=ground_id)
    assert result["status"] == "CANCELLED" and result["tasks"][ground_id] == "CANCELLED"
    assert all(r["agent"] == "drone_swarm_agent" for r in result["results"].values())
    assert execution.run(approval=execution.approval_scope()) == result


@pytest.mark.parametrize("status", ["NEEDS_CLARIFICATION", "REFUSED_UNSAFE", "PARTIAL_PENDING_AUTHORIZATION", "CANCELLED"])
def test_non_complete_proposals_cannot_execute(planned, status):
    p = copy.deepcopy(planned[0])
    p["status"] = status
    execution = session(planned, p)
    result = execution.run(approval=execution.approval_scope())
    assert result["status"] == "REJECTED" and not result["fixture_executions"]


@pytest.mark.parametrize("change", ["missing_dependency", "wrong_order", "duplicate", "unknown_point", "assignment", "ground_mismatch", "air_mismatch", "air_altitude"])
def test_invalid_task_contract_is_rejected_before_fixture_execution(planned, change):
    p = copy.deepcopy(planned[0])
    template = p["template"]
    if change == "missing_dependency":
        template["dependencies"] = []
    elif change == "wrong_order":
        template["execution_order"].reverse()
    elif change == "duplicate":
        template["execution_order"].append(template["execution_order"][0])
    elif change == "unknown_point":
        template["ground_tasks"][0]["target_point"] = "NOT_A_POINT"
    elif change == "assignment":
        p["tasks"][0]["vehicle_id"] = "another_vehicle"
    elif change == "air_mismatch":
        template["aerial_tasks"][0]["poi_sequence"] = ["POI_3"]
    elif change == "air_altitude":
        template["aerial_tasks"][0]["altitude_m"] = 500
    else:
        template["ground_tasks"][0]["start_point"] = template["ground_tasks"][0]["target_point"]
    execution = session(planned, p)
    result = execution.run(approval=execution.approval_scope())
    assert result["status"] == "REJECTED", result
    assert result["fixture_executions"] == []


def test_changed_internal_plan_is_rejected_and_caller_mutation_is_isolated(planned):
    p = copy.deepcopy(planned[0])
    execution = session(planned, p)
    p["status"] = "CANCELLED"
    assert execution.run()["status"] == "PENDING_AUTHORIZATION"
    execution._proposal["status"] = "CANCELLED"
    assert execution.run(approval=execution.approval_scope())["status"] == "REJECTED"


def test_rover_availability_is_checked_again_at_fixture_admission(planned):
    p, context, site, fleet = planned
    context = context.model_copy(update={"rovers": [r.model_copy(update={"available": False}) for r in context.rovers]})
    execution = oe.OfflineExecution(p, context=context, site=site, fleet=fleet, attempt_id="r-unavailable")
    result = execution.run(approval=execution.approval_scope())
    assert result["status"] == "REJECTED" and result["error"] == "ROVER_AGENT_REVALIDATION_REJECTED"
    assert result["fixture_executions"] == []


def test_cli_writes_a_complete_report_and_preserves_existing_evidence(tmp_path):
    import json
    out = tmp_path / "evidence"
    argv = ["--simulated", "--complete-offline", "--approve-fixture", "--attempt-id", "cli-1", "--out", str(out)]
    assert im.main(argv) == 0
    before = (out / "result.json").read_bytes()
    result = json.loads(before)
    assert result["offline_execution"]["status"] == result["status"] == "COMPLETED_OFFLINE"
    assert result["offline_execution"]["attempt_id"] == "cli-1"
    assert (out / "SHA256SUMS").exists() and (out / "trace_phase_b.jsonl").exists()
    with pytest.raises(SystemExit):
        im.main(argv)
    assert (out / "result.json").read_bytes() == before


def test_cli_without_fixture_approval_returns_pending(tmp_path):
    import json
    out = tmp_path / "pending"
    assert im.main(["--simulated", "--complete-offline", "--out", str(out)]) == 1
    result = json.loads((out / "result.json").read_text())
    assert result["status"] == "PENDING_AUTHORIZATION"
    assert result["offline_execution"]["fixture_executions"] == []


@pytest.mark.parametrize("mutation", [None, "identity", "unfinished", "physical", "duplicate", "reported_error"])
def test_supervisor_receives_results_and_refuses_incoherent_completion(planned, mutation):
    from mission_control.multiagent.orchestrator import MissionOrchestrator
    execution = session(planned)
    report = execution.run(approval=execution.approval_scope())
    tid = next(iter(report["results"]))
    if mutation == "identity":
        report["results"][tid]["attempt_id"] = "another-attempt"
    elif mutation == "unfinished":
        report["tasks"][tid] = "RUNNING"
    elif mutation == "physical":
        report["results"][tid]["physical_effect"] = True
    elif mutation == "duplicate":
        report["fixture_executions"].append(tid)
    elif mutation == "reported_error":
        report["error"] = "failed stop"
    final = MissionOrchestrator.consolidate_offline_execution(planned[0], report)
    assert final["supervisor"] == "mission_orchestrator"
    assert final["status"] == ("COMPLETED_OFFLINE" if mutation is None else "REJECTED")
    assert not final["movement_authorized"] and final["commands_sent"] == 0
