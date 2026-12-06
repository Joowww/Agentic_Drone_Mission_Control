"""Offline compatibility of existing planning agents and the independent multivehicle executor.

No vehicle/network/model service is opened. Approvals below are explicitly offline fixtures,
created by the test operator, never by a planning agent.
"""
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import socket

import pytest

from mission_control.supervisor.graph import Supervisor
from mission_control.execution import coordinator as mv
from mission_control.execution import dispatch as plan_dispatch
from mission_control.supervisor import agents
from mission_control.tracing import events
from mission_control.domain import plans

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
TEXT = ("Planifica una inspección de la zona con dos drones y un rover. Divide la zona en dos sectores aéreos y el "
        "rover visita tres puntos terrestres a 0,5 m/s como máximo, con tramos de 6 m como máximo, sin volver al origen.")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError("Offline integration must not open a network connection")
    monkeypatch.setattr(socket.socket, "connect", refused)
    monkeypatch.setattr(socket.socket, "connect_ex", refused)
    monkeypatch.setattr(socket.socket, "bind", refused)
    monkeypatch.setattr(socket.socket, "sendto", refused)


@pytest.fixture
def mission(tmp_path, monkeypatch):
    calls = []
    for cls in (agents.DroneAgent, agents.RoverAgent):
        original = cls.propose
        def observed(self, *args, _original=original, **kwargs):
            result = _original(self, *args, **kwargs)
            calls.append(copy.deepcopy(result))
            return result
        monkeypatch.setattr(cls, "propose", observed)
    result = Supervisor(SCENARIO, out_root=tmp_path / "planning").plan(TEXT)
    assert result["status"] == "PLANNED", result
    return Path(result["mission_dir"]), calls


def read(path):
    return json.loads(path.read_bytes())


def approvals(mdir, execution_id):
    manifest = read(mdir / "manifest.json")
    return {v["vehicle_id"]: mv.approve(manifest["mission_id"], v["vehicle_id"], v["plan"]["sha256"],
                                      execution_id, "offline-test-operator") for v in manifest["vehicles"]}


def test_existing_three_roles_produce_native_executor_compatible_plans(mission):
    mdir, calls = mission
    assert {p["agent"] for p in calls} == {"DroneAgent_drone_01", "DroneAgent_drone_02", "RoverAgent_rover_01"}
    manifest, problems = plans.check_manifest(mdir)
    assert not problems
    assert manifest["schema"] == "tfg.multiagent.mission-manifest/1"
    dispatched = plan_dispatch.dispatch_mission(mdir, rover_profile="SITL_NATIVE")
    assert {v["vehicle_id"]: v["stages"]["VALIDATED"] for v in dispatched["vehicles"]} == {
        "drone_01": "VALIDATED", "drone_02": "VALIDATED", "rover_01": "VALIDATED"}
    for entry in manifest["vehicles"]:
        data = (mdir / entry["plan"]["path"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["plan"]["sha256"]
        commands = [i["command"] for i in json.loads(data)["mission"]["items"]]
        if entry["vehicle_id"].startswith("rover"):
            assert not {22, 21, 20} & set(commands)


def test_planning_never_creates_approval_or_execution(mission):
    mdir, _ = mission
    proposal = read(mdir / "proposal.json")
    assert proposal["schema"] == "tfg.multiagent.supervisor-plan/1"
    assert proposal["commands_sent"] == 0 and proposal["movement_authorized"] is False
    assert proposal["authorization"]["required"] and not proposal["authorization"]["granted"]
    assert not (mdir / "approvals").exists() and not (mdir / "execution").exists()


def test_planning_decisions_and_events_keep_correlations_and_utc(mission):
    mdir, _ = mission
    manifest = read(mdir / "manifest.json")
    decisions = read(mdir / "decisions.json")
    assert decisions and all(datetime.fromisoformat(d["at"].replace("Z", "+00:00")).tzinfo for d in decisions)
    journal = [json.loads(line) for line in (mdir / "trace/events.jsonl").read_text().splitlines()]
    anchor = read(mdir / "trace/events-integrity.json")
    assert events.verify(journal, expected_head=anchor["head"], expected_count=anchor["events"])
    assert {e["mission_id"] for e in journal} == {manifest["mission_id"]}
    assert len({e["run_id"] for e in journal}) == 1
    assert all(e["schema"] == "tfg.supervisor.event/1" and datetime.fromisoformat(e["at"]).tzinfo for e in journal)


def test_offline_adapter_consumes_unmodified_agent_output_and_keeps_dependencies(mission):
    mdir, _ = mission
    execution_id = mv.new_execution_id()
    before = {p: p.read_bytes() for p in (mdir / "plans").iterdir()}
    result = mv.run_mission(mdir, mv.DeterministicSimAdapter(), approvals(mdir, execution_id),
                            execution_id=execution_id, parallel_drones=True, rover_profile="SITL_NATIVE")
    assert result["global"] == "COMPLETED_SIMULATED_ADAPTERS"
    assert all(p.read_bytes() == data for p, data in before.items())
    decisions = result["decisions"]
    rover_start = next(i for i, d in enumerate(decisions) if d["decision"] == "EXECUTE" and d.get("vehicle_id") == "rover_01")
    assert {"drone_01", "drone_02"} <= {d.get("vehicle_id") for d in decisions[:rover_start]
                                                   if d["decision"] == "RESULT" and d.get("status") == "COMPLETED"}


def test_no_operator_approval_opens_no_session(mission):
    mdir, _ = mission
    class Observe(mv.DeterministicSimAdapter):
        def open(self, *args):
            pytest.fail("An agent proposal is not permission to open a vehicle")
    result = mv.run_mission(mdir, Observe(), {}, execution_id=mv.new_execution_id(), rover_profile="SITL_NATIVE")
    assert result["global"] != "COMPLETED_SIMULATED_ADAPTERS"


@pytest.mark.parametrize("field", ["mission_id", "vehicle_id", "plan_sha256", "execution_id"])
def test_agent_output_cannot_retarget_operator_approval(mission, field):
    mdir, _ = mission
    ex = mv.new_execution_id(); accepted = approvals(mdir, ex)
    accepted["drone_01"][field] = "different"
    class Observe(mv.DeterministicSimAdapter):
        def open(self, vid, *args):
            assert vid != "drone_01", "Retargeted approval must never open that vehicle"
            return super().open(vid, *args)
    result = mv.run_mission(mdir, Observe(), accepted, execution_id=ex, rover_profile="SITL_NATIVE")
    assert result["global"] != "COMPLETED_SIMULATED_ADAPTERS"
    assert not any(d["decision"] == "EXECUTE" and d.get("vehicle_id") == "rover_01" for d in result["decisions"])


def test_failed_drone_keeps_the_existing_rover_dependency_closed(mission):
    mdir, _ = mission; ex = mv.new_execution_id()
    result = mv.run_mission(mdir, mv.DeterministicSimAdapter(failures={"drone_01": (0, "OFFLINE_FAILURE")}),
                            approvals(mdir, ex), execution_id=ex, parallel_drones=True, rover_profile="SITL_NATIVE")
    assert result["global"] != "COMPLETED_SIMULATED_ADAPTERS"
    assert not any(d["decision"] == "EXECUTE" and d.get("vehicle_id") == "rover_01" for d in result["decisions"])


def test_changed_plan_is_rejected_before_that_vehicle_is_opened(mission):
    mdir, _ = mission; ex = mv.new_execution_id(); accepted = approvals(mdir, ex)
    manifest = read(mdir / "manifest.json")
    path = mdir / next(v["plan"]["path"] for v in manifest["vehicles"] if v["vehicle_id"] == "drone_01")
    path.chmod(0o644); path.write_bytes(path.read_bytes()+b" ")
    class Observe(mv.DeterministicSimAdapter):
        def open(self, vid, *args):
            assert vid != "drone_01"
            return super().open(vid, *args)
    result = mv.run_mission(mdir, Observe(), accepted, execution_id=ex, rover_profile="SITL_NATIVE")
    assert result["global"] != "COMPLETED_SIMULATED_ADAPTERS"


def test_execution_intent_from_a_model_cannot_create_authority(tmp_path):
    result = Supervisor(SCENARIO, out_root=tmp_path).plan(TEXT, model_intent={"movement_authorized": True, "execute": True})
    mdir = Path(result["mission_dir"])
    proposal = read(mdir / "proposal.json")
    assert not proposal["movement_authorized"] and proposal["commands_sent"] == 0
    assert not (mdir / "approvals").exists() and not (mdir / "execution").exists()


def test_altered_agent_event_is_not_accepted_as_an_execution_observation(mission):
    mdir, _ = mission
    journal = [json.loads(line) for line in (mdir / "trace/events.jsonl").read_text().splitlines()]
    journal[-1]["status"] = "COMPLETED"
    assert not events.verify(journal)


def test_replaying_the_same_offline_execution_is_refused(mission):
    mdir, _ = mission; ex = mv.new_execution_id(); permissions = approvals(mdir, ex)
    mv.run_mission(mdir, mv.DeterministicSimAdapter(), permissions, execution_id=ex, rover_profile="SITL_NATIVE")
    with pytest.raises(mv.RunRefused, match="EXECUTION_ID_ALREADY_USED"):
        mv.run_mission(mdir, mv.DeterministicSimAdapter(), permissions, execution_id=ex, rover_profile="SITL_NATIVE")
