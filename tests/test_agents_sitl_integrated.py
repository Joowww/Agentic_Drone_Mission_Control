"""End-to-end: request -> Supervisor -> DroneAgent x2 / RoverAgent -> validation -> authorization -> executor ->
results -> specialists -> replanning. No SITL, MAVLink or network; REPLAY reads authentic recorded evidence."""
import json
from pathlib import Path

import pytest

from mission_control.execution import coordinator as mv
from mission_control.interfaces.cli import agents_sitl


def stage(doc, name, index=-1):
    return [s for s in doc["stages"] if s["stage"] == name][index]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    root = tmp_path_factory.mktemp("integrated")
    cases = {("OFFLINE_VALIDATION", "nominal"), ("SIMULATED_ADAPTERS", "nominal"), ("SIMULATED_ADAPTERS", "route-fault"),
             ("SIMULATED_ADAPTERS", "execution-fault"), ("REPLAY", "nominal"), ("REAL_SITL", "nominal")}
    return {c: agents_sitl.run(root / f"{c[0]}-{c[1]}", *c) for c in cases} | {"root": root}


def test_three_roles_plan_and_validate_without_authorizing(runs):
    doc = runs[("OFFLINE_VALIDATION", "nominal")]
    p = stage(doc, "planning")
    assert {"SupervisorAgent", "DroneAgent_drone_01", "DroneAgent_drone_02", "RoverAgent_rover_01"} <= set(p["agents"])
    assert p["messages"]["TASK_DELEGATED"] >= 3 and p["messages"]["PLAN_PROPOSAL"] >= 3
    v = stage(doc, "validation")
    assert v["status"] == "REVALIDATED_PENDING_TEST_APPROVAL" and v["meaning"] == "PLAN_VALIDATED_NOT_AUTHORIZED"
    c = v["executor_contract"]
    assert c["contract_ok"] and c["dispatch_global"] == "ALL_VALIDATED_NOT_EXECUTED"
    assert {k: x["sysid"] for k, x in c["vehicles"].items()} == {"drone_01": 1, "drone_02": 2, "rover_01": 3}
    assert c["dependencies"] and all(d["condition"] == "COMPLETED" for d in c["dependencies"])
    assert doc["status"] == "VALIDATED_NOT_AUTHORIZED" and doc["execution_started"] is False
    assert not (runs["root"] / "OFFLINE_VALIDATION-nominal" / "runs").exists()


def test_simulated_execution_returns_to_the_specialists_without_certifying_completion(runs):
    doc = runs[("SIMULATED_ADAPTERS", "nominal")]
    assert stage(doc, "authorization")["valid_only_for"] == "SIMULATED_ADAPTER backend"
    e = stage(doc, "execution")
    assert e["global_"] == "COMPLETED_SIMULATED_ADAPTERS" and "not SITL" in e["backend"]
    f = stage(doc, "feedback")
    assert f["source_data_kind"] == "SIMULATED_ADAPTER"
    assert {v["specialist_task_id"] for v in f["vehicles"].values()} == {"AIR_SECTOR_A", "AIR_SECTOR_B", "GROUND_rover_01"}
    assert all(v["recommendation"] == "REQUIRE_COMPLETION_EVIDENCE" and v["completion_confirmed_by_agent"] is False
               for v in f["vehicles"].values())
    assert doc["status"] != "COMPLETED"


def test_route_fault_specialist_revision_supersedes_and_invalidates_the_old_authorization(runs):
    doc = runs[("SIMULATED_ADAPTERS", "route-fault")]
    revised = stage(doc, "planning")
    assert revised["revision_requests"] and revised["revision_requests"][0]["payload"]["ordering"] == "MIN_MAX_LEG"
    assert any(p["type"] == "REPLAN_PROPOSAL" and p["from"] == "RoverAgent_rover_01" for p in revised["proposals"])
    sup = stage(doc, "supersession")
    assert sup["record"]["reason"] == "REPLANNED_AFTER_ROUTE_FAULT"
    stale = stage(doc, "stale_authorization")
    assert stale["old_mission_run"] != "COMPLETED_SIMULATED_ADAPTERS"
    assert all(p[0].startswith("MANIFEST_SUPERSEDED") for p in stale["old_mission_refusals"])
    assert all("MANIFEST_SHA256_MISMATCH" in p for p in stale["old_approvals_on_new_mission"].values())
    out = runs["root"] / "SIMULATED_ADAPTERS-route-fault"
    record = json.loads((out / sup["persistent_path"]).read_bytes())          # durable, on disk
    assert record["superseded_by_mission_id"] == doc["mission_id"]
    assert stage(doc, "execution")["global_"] == "COMPLETED_SIMULATED_ADAPTERS"   # only the NEW mission ran


def test_execution_fault_feedback_blocks_dependents_and_replans_without_the_lost_drone(runs):
    doc = runs[("SIMULATED_ADAPTERS", "execution-fault")]
    e = stage(doc, "execution")
    assert e["vehicles"]["drone_02"]["status"] == "FAILED" and e["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"
    f = stage(doc, "feedback")["vehicles"]
    assert f["drone_02"]["recommendation"] == "BLOCK_DEPENDENTS" and f["drone_02"]["observed_as"] == "FAILED"
    assert stage(doc, "replan_request")["affected"] == ["drone_02"]
    replanned = stage(doc, "revalidation")["executor_contract"]
    assert set(replanned["vehicles"]) == {"drone_01", "rover_01"} and replanned["contract_ok"]
    s = stage(doc, "supersession")
    assert s["old_approvals_after_supersession"] != "COMPLETED_SIMULATED_ADAPTERS"
    assert all(p[0].startswith("MANIFEST_SUPERSEDED") for p in s["refusals"])
    assert doc["status"] == "REPLANNED_PENDING_NEW_AUTHORIZATION"
    out = runs["root"] / "SIMULATED_ADAPTERS-execution-fault"
    assert (out / e["run_dir"] / "run.json").exists()                       # the failed run is preserved


def test_replay_is_bound_by_plan_hash_verified_and_never_a_new_execution(runs):
    doc = runs[("REPLAY", "nominal")]
    b = stage(doc, "replay_binding")
    assert b["recorded_execution_id"] == "EXE-d068372b60b9" and all(b["plans_byte_identical"].values())
    v = stage(doc, "replay_verification")
    assert v["verified"] and v["failed"] == []
    f = stage(doc, "feedback")
    assert f["source_data_kind"] == "RECORDED_SITL" and f["execution_id"] == "EXE-d068372b60b9"
    assert doc["status"] == "REPLAYED_RECORDED_REAL_SITL" and doc["new_execution"] is False
    assert doc["execution_started"] is False


def test_real_sitl_preparation_requires_operator_records_and_live_admission(runs):
    doc = runs[("REAL_SITL", "nominal")]
    op = stage(doc, "operational_preparation")
    assert all("--mode OPERATIONAL" in c and op["execution_id"] in c for c in op["approval_commands"])
    assert op["admission_without_live_sitl"] == {v: ["NO_ADMISSION_OBSERVATION"] for v in ("drone_01", "drone_02", "rover_01")}
    assert doc["status"] == "NOT_ADMITTED_NO_LIVE_OBSERVATIONS" and doc["commands_sent"] == 0
    assert not (runs["root"] / "REAL_SITL-nominal" / "real-sitl-mission" / "approvals").exists()


def test_every_report_hashes_its_evidence(runs):
    for key, doc in runs.items():
        if key == "root":
            continue
        out = runs["root"] / f"{key[0]}-{key[1]}"
        import hashlib
        for name, digest in doc["evidence_sha256"].items():
            assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
        assert doc["commands_sent_by_agents"] == 0 and doc["inference"] == "DETERMINISTIC_AND_HEURISTIC_AGENTS_NO_LLM"


def test_execution_fault_is_only_offered_with_the_deterministic_adapter(tmp_path):
    with pytest.raises(ValueError):
        agents_sitl.run(tmp_path / "x", "REAL_SITL", "execution-fault")
