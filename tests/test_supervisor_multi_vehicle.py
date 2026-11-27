"""2 ArduCopter + 1 ArduRover under one supervision (deterministic adapters; no simulator, no socket)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from multiagent.supervisor import multi_vehicle as mv
from multiagent.supervisor.graph import Supervisor

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "multiagent/fixtures/supervisor/gazebo_joint_demo.scenario.json"
TEXT = ("Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el "
        "rover visita tres puntos terrestres a 0,1 m/s como máximo, con tramos de 1 m como máximo, sin volver al origen.")


@pytest.fixture(scope="module")
def mission(tmp_path_factory):
    out = Supervisor(SCENARIO, out_root=tmp_path_factory.mktemp("joint")).plan(TEXT)
    assert out["status"] == "PLANNED", out["reasons"]
    return Path(out["mission_dir"])


def approvals(mission, execution_id, **override):
    man = json.loads((mission / "manifest.json").read_bytes())
    out = {v["vehicle_id"]: mv.approve(man["mission_id"], v["vehicle_id"], v["plan"]["sha256"], execution_id, "op")
           for v in man["vehicles"]}
    out.update(override)
    return out


def test_three_vehicles_complete_with_simulated_adapters_never_plain_completed(mission, tmp_path):
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(), approvals(mission, ex), execution_id=ex, out_root=tmp_path)
    assert r["global"] == "COMPLETED_SIMULATED_ADAPTERS"
    assert {k: v["status"] for k, v in r["vehicles"].items()} == {
        "drone_01": "COMPLETED", "drone_02": "COMPLETED", "rover_01": "COMPLETED"}
    assert [d["vehicle_id"] for d in r["decisions"] if d["decision"] == "EXECUTE"] == ["drone_01", "drone_02", "rover_01"]
    assert {v["binding"]["sysid"] for v in r["vehicles"].values()} == {1, 2, 3}
    run_dir = Path(r["run_dir"])
    assert json.loads((run_dir / "run.json").read_text())["global"] == r["global"]
    assert set(r["files_sha256"]) == {"drone_01.trace.jsonl", "drone_02.trace.jsonl", "rover_01.trace.jsonl"}


def test_commands_never_reach_another_vehicle():
    router = mv.Router({k: v for k, v in mv.BASELINE_FLEET.items()})
    router.send("drone_01", {"target_sysid": 1, "command": "WAYPOINT"})
    for vid, wrong in (("drone_01", 2), ("drone_02", 3), ("rover_01", 1), ("drone_03", 4)):
        with pytest.raises(mv.RunRefused, match="WRONG_VEHICLE"):
            router.send(vid, {"target_sysid": wrong, "command": "WAYPOINT"})
    assert len(router.delivered) == 1 and len(router.refused) == 4


def test_adapter_sending_to_the_wrong_sysid_fails_only_that_vehicle(mission):
    class Misrouting(mv.DeterministicSimAdapter):
        def execute(self, vehicle_id, binding, plan_bytes, router):
            if vehicle_id == "drone_02":
                router.send(vehicle_id, {"target_sysid": 1, "command": "ARM"})   # addressed to drone_01
            return super().execute(vehicle_id, binding, plan_bytes, router)
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, Misrouting(), approvals(mission, ex), execution_id=ex)
    assert r["vehicles"]["drone_02"]["status"] == "FAILED" and "WRONG_VEHICLE" in r["vehicles"]["drone_02"]["result"]["failure"]
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"         # a failure authorises nothing else
    assert r["global"] == "FAILED"


@pytest.mark.parametrize("field,value", [("vehicle_id", "drone_02"), ("plan_sha256", "0" * 64),
                                         ("execution_id", "EXE-other"), ("mission_id", "SUP-other")])
def test_approval_is_bound_to_mission_vehicle_plan_and_execution(mission, field, value):
    ex = mv.new_execution_id()
    ap = approvals(mission, ex)
    ap["drone_01"] = {**ap["drone_01"], field: value}
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(), ap, execution_id=ex)
    assert r["vehicles"]["drone_01"]["status"] == "REFUSED"
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"
    assert r["global"] != "COMPLETED_SIMULATED_ADAPTERS"


def test_missing_approval_refuses_only_that_vehicle_and_blocks_the_rover(mission):
    ex = mv.new_execution_id()
    ap = approvals(mission, ex)
    ap.pop("drone_02")
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(), ap, execution_id=ex)
    assert r["vehicles"]["drone_01"]["status"] == "COMPLETED"
    assert r["vehicles"]["drone_02"]["status"] == "REFUSED"
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"


def test_drone_failure_never_releases_the_rover(mission):
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(failures={"drone_01": (2, "LINK_LOST")}),
                       approvals(mission, ex), execution_id=ex)
    assert r["vehicles"]["drone_01"]["status"] == "FAILED"
    assert r["vehicles"]["drone_02"]["status"] == "COMPLETED"                 # independent task still runs
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"
    assert any(d["decision"] == "ROVER_NOT_RELEASED" for d in r["decisions"])
    assert r["global"] == "FAILED"


def test_rover_failure_keeps_the_drone_results(mission):
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(failures={"rover_01": (1, "STOP_NOT_OBSERVED")}),
                       approvals(mission, ex), execution_id=ex)
    assert [r["vehicles"][v]["status"] for v in ("drone_01", "drone_02", "rover_01")] == ["COMPLETED", "COMPLETED", "FAILED"]
    assert r["global"] == "FAILED"


def test_unreleased_session_makes_the_run_close_unverified(mission):
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, mv.DeterministicSimAdapter(leak={"drone_02"}), approvals(mission, ex), execution_id=ex)
    assert r["vehicles"]["drone_02"]["released"] is False and r["global"] == "CLOSE_UNVERIFIED"


def test_execution_id_is_single_use(mission):
    ex = mv.new_execution_id()
    mv.run_mission(mission, mv.DeterministicSimAdapter(), approvals(mission, ex), execution_id=ex)
    with pytest.raises(mv.RunRefused, match="EXECUTION_ID_ALREADY_USED"):
        mv.run_mission(mission, mv.DeterministicSimAdapter(), approvals(mission, ex), execution_id=ex)


def test_modified_plan_is_refused(mission, tmp_path):
    import shutil
    copy = tmp_path / mission.name
    shutil.copytree(mission, copy)
    p = copy / "plans/drone_2.plan"
    p.chmod(0o644)
    p.write_bytes(p.read_bytes().replace(b'"cruiseSpeed"', b'"cruiseSpeed" ', 1))
    ex = mv.new_execution_id()
    r = mv.run_mission(copy, mv.DeterministicSimAdapter(), approvals(mission, ex), execution_id=ex)
    assert r["vehicles"]["drone_02"]["status"] == "REFUSED"
    assert r["vehicles"]["rover_01"]["status"] == "BLOCKED_DEPENDENCY"


def test_real_sitl_label_without_observations_cannot_complete(mission):
    class FakeRealLabel(mv.DeterministicSimAdapter):
        data_kind = "REAL_SITL"     # A label is not evidence of LAND/RTL and DISARM.
    ex = mv.new_execution_id()
    r = mv.run_mission(mission, FakeRealLabel(), approvals(mission, ex), execution_id=ex)
    assert r["global"] == "INCOMPLETE"
    assert r["vehicles"]["drone_01"]["result"]["completion"]["status"]=="NOT_CONFIRMED"
    ex = mv.new_execution_id()
    assert mv.run_mission(mission, mv.DeterministicSimAdapter(), approvals(mission, ex),
                          execution_id=ex)["global"] == "COMPLETED_SIMULATED_ADAPTERS"
