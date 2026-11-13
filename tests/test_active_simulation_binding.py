"""J4: readiness and execution bound to the simulation the lifecycle actually started.

Offline only. Lifecycle records live in a temporary state root and are read by the
real protected readers of tools.simulation_lifecycle; the container execution and
process inventory are explicit doubles. Nothing starts, stops, signals or flies.
"""
import ast
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import graph.virtual_preflight_graph as graph
import tools.mission_execution_gate as gate
from tools import active_simulation as active
from tools import hermes_mcp_server as server
from tools import simulation_lifecycle as real_lifecycle
from tools import simulation_status as status
from tools.simulation_profiles import get_profile
from tests.active_simulation_fakes import bound

ROOT = Path(__file__).resolve().parents[1]
OWNER = "11111111-1111-4111-8111-111111111111"
OLD_OWNER = "22222222-2222-4222-8222-222222222222"
STOP_OWNER = "33333333-3333-4333-8333-333333333333"
BOOT = "906c6588-2e95-46f8-b23c-f05e3a1ba946"
EXECUTION = {"persistent_identity": {"engine_id": "e", "container_id": "c" * 64, "image_id": "sha256:i",
                                     "name": "/tfg-ardupilot-gazebo", "created_at": "2026-10-02T07:28:34Z"},
             "container_started_at": "2026-11-12T10:12:55.752265398Z", "container_boot_id": BOOT}
STARTED, FINISHED = "2026-11-12T17:53:38+00:00", "2026-11-12T17:53:56+00:00"
STATE_MTIME = real_lifecycle._wall("2026-11-12T17:53:45+00:00")


def record(owner=OWNER, action="start", state="FINISHED", profile="one_drone_no_camera", started=STARTED,
           finished=FINISHED, execution=EXECUTION, boot=BOOT, **extra):
    return {"kind": "SIMULATION_LIFECYCLE", "owner_id": owner, "state": state, "action": action, "gui": False,
            "profile": profile, "scope": "SIMULATION_INFRASTRUCTURE_ONLY", "movement_authorized": False,
            "process": {"pid": 1, "start_ticks": 1, "boot_id": boot}, "started_at": started,
            "finished_at": finished, "environment_execution": copy.deepcopy(execution), **extra}


def inventory(profile="one_drone_no_camera", *, root_pid=100, root_ticks=5000, tag=None, extra=(), drop=()):
    p = get_profile(profile)
    argv = ["/usr/bin/python3", "/opt/ros/humble/bin/ros2", "launch", p.launch_package, p.launch_file,
            *p.fixed_launch_arguments, "gui:=false"]
    rows = [{"pid": root_pid, "ppid": 1, "start_ticks": root_ticks, "argv": argv, "profile_tag": tag or profile}]
    for n, v in enumerate(p.vehicles):
        sysid = int(v.interface[1:])
        rows.append({"pid": 200 + n, "ppid": root_pid, "start_ticks": 5100 + n, "profile_tag": tag or profile,
                     "argv": [v.sitl_executable, "--model", "json", "--instance", str(sysid - 1),
                              "--sysid", str(sysid)]})
        rows.append({"pid": 300 + n, "ppid": root_pid, "start_ticks": 5200 + n, "profile_tag": tag or profile,
                     "argv": ["/root/ardu_ws/install/ros_gz_bridge/lib/ros_gz_bridge/parameter_bridge",
                              "--ros-args", "-r", f"__ns:=/{v.robot_name}", "--params-file", "/tmp/p"]})
    agent = {"pid": 400, "ppid": root_pid, "start_ticks": 5300, "profile_tag": tag or profile,
             "argv": ["/root/ardu_ws/install/micro_ros_agent/lib/micro_ros_agent/micro_ros_agent", "udp4",
                      "--port", "2019"]}
    rows.append(agent)
    rows = [r for r in rows if r["pid"] not in drop] + list(extra)
    return {"boot_id": BOOT, "owned": rows, "ambiguous": [], "agents": [dict(agent)] if 400 not in drop else [],
            "state_files": {active.LAUNCH_STATE: json.dumps({"project": active.PROJECT,
                                                             "identities": [[root_pid, root_ticks]]})},
            "launch_state_mtime": STATE_MTIME, "container_init_ticks": 10, "pid_file": str(root_pid)}


class World:
    """Temporary lifecycle records + doubled execution/inventory/sessions/locks."""

    def __init__(self, tmp_path):
        self.lock_root = tmp_path / "state" / "vehicle_locks"
        self.lock_root.mkdir(parents=True)
        self.ops = tmp_path / "state" / "simulation_lifecycle"
        self.ops.mkdir()
        self.execution = copy.deepcopy(EXECUTION)
        self.inv = inventory()
        self.sessions = {"passive_open": [], "diagnostic": {"state": "CLOSED"}}
        self.barrier = None
        self.inventory_calls = 0

    def write(self, value):
        (self.ops / value["owner_id"]).mkdir(exist_ok=True)
        (self.ops / value["owner_id"] / "operation.json").write_text(json.dumps(value))

    def resolve(self):
        def sessions():
            if isinstance(self.sessions, Exception):
                raise self.sessions
            return self.sessions

        def inventory_reader(container_id):
            self.inventory_calls += 1
            assert container_id == self.execution["persistent_identity"]["container_id"]
            if isinstance(self.inv, Exception):
                raise self.inv
            return self.inv

        def inspect():
            if isinstance(self.execution, Exception):
                raise self.execution
            return copy.deepcopy(self.execution)

        lifecycle = SimpleNamespace(
            _list_protected_dir=real_lifecycle._list_protected_dir,
            _read_protected_record=real_lifecycle._read_protected_record,
            _wall=real_lifecycle._wall, launch_argv_matches=real_lifecycle.launch_argv_matches,
            protected_session_state=sessions, read_container_inventory=inventory_reader)
        locks = SimpleNamespace(LOCK_ROOT=self.lock_root, infrastructure_restriction=lambda: self.barrier)
        return active.resolve_active_simulation(lifecycle=lifecycle, locks=locks, inspect_execution=inspect)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    w.write(record())
    return w


# ---------------------------------------------------------------- binding

def test_valid_start_binds_owner_profile_execution_launch_and_vehicles(world):
    b = world.resolve()
    assert b["status"] == "BOUND" and b["bound"] and b["reasons"] == []
    assert b["owner_id"] == OWNER and b["profile"] == "one_drone_no_camera" and b["gui"] is False
    assert b["environment_execution"] == EXECUTION
    assert b["launch_root"] == {"pid": 100, "start_ticks": 5000}
    assert [(v["vehicle_id"], v["interface"], v["robot_name"], v["sysid"], v["instance"]) for v in b["vehicles"]] \
        == [("drone_01", "v1", "drone1", 1, 0)]
    assert b["movement_authorized"] is False


def test_two_drone_profile_binds_both_vehicles(world):
    world.write(record(profile="two_drones_no_camera"))
    world.inv = inventory("two_drones_no_camera")
    b = world.resolve()
    assert b["status"] == "BOUND" and [v["vehicle_id"] for v in b["vehicles"]] == ["drone_01", "drone_02"]
    assert [v["sysid"] for v in b["vehicles"]] == [1, 2]


def test_no_start_recorded_is_blocked(tmp_path):
    w = World(tmp_path)
    b = w.resolve()
    assert b["status"] == "BLOCKED" and "No lifecycle START" in b["reasons"][0]


def test_stop_after_start_is_blocked_and_never_inspects(world):
    world.write(record(owner=STOP_OWNER, action="stop", started="2026-11-12T17:56:11+00:00",
                       finished="2026-11-12T17:56:24+00:00"))
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "stop" in b["reasons"][0] and STOP_OWNER in b["reasons"][0]
    assert world.inventory_calls == 0


def test_old_owner_is_not_bound_when_a_newer_start_exists(world):
    world.write(record(owner=OLD_OWNER, started="2026-11-12T16:36:39+00:00", finished="2026-11-12T16:37:15+00:00"))
    b = world.resolve()
    assert b["status"] == "BOUND" and b["owner_id"] == OWNER  # the newest START, never an older one


@pytest.mark.parametrize("state", ["UNCONFIRMED", "STARTED", "FAILED"])
def test_unconfirmed_or_unfinished_latest_start_is_blocked(world, state):
    world.write(record(state=state))
    b = world.resolve()
    assert b["status"] == "BLOCKED" and state in b["reasons"][0]


def test_lifecycle_operation_in_progress_is_blocked(world):
    world.barrier = {"owner_id": STOP_OWNER, "action": "stop"}
    b = world.resolve()
    assert b["status"] == "BLOCKED" and STOP_OWNER in b["reasons"][0]


@pytest.mark.parametrize("sessions,expected", [
    ({"passive_open": [{"session_id": "x"}], "diagnostic": None}, "BLOCKED"),
    ({"passive_open": [], "diagnostic": {"state": "STARTED"}}, "BLOCKED"),
    ({"passive_open": [], "diagnostic": {"state": "UNCONFIRMED"}}, "BLOCKED"),
    ({"passive_open": [], "diagnostic": None}, "BOUND"),
])
def test_open_or_uncertain_protected_sessions_block(world, sessions, expected):
    world.sessions = sessions
    assert world.resolve()["status"] == expected


def test_unknown_session_state_is_unknown(world):
    world.sessions = real_lifecycle._unknown("passive session registry", "unreadable")
    b = world.resolve()
    assert b["status"] == "UNKNOWN" and not b["bound"]


def test_corrupt_lifecycle_record_is_unknown(world):
    (world.ops / OWNER / "operation.json").write_text("{not json")
    assert world.resolve()["status"] == "UNKNOWN"


def test_record_in_another_owner_directory_is_unknown(world):
    (world.ops / OLD_OWNER).mkdir()
    (world.ops / OLD_OWNER / "operation.json").write_text(json.dumps(record()))  # claims OWNER
    assert world.resolve()["status"] == "UNKNOWN"


def test_unknown_profile_in_the_record_is_blocked(world):
    world.write(record(profile="two_drones_with_extra_lidar"))
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "Unknown simulation profile" in b["reasons"][0]


def test_other_container_execution_is_blocked(world):
    world.execution["container_started_at"] = "2026-11-12T19:00:00Z"  # container restarted after the START
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "another container execution" in b["reasons"][0]


def test_other_container_identity_is_blocked(world):
    world.execution["persistent_identity"]["container_id"] = "d" * 64
    assert world.resolve()["status"] == "BLOCKED"


def test_host_boot_change_is_blocked(world):
    world.write(record(boot="eb037bb3-ab16-436b-bfca-4845d67aa793"))
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "another host boot" in b["reasons"][0]


def test_execution_read_failure_is_unknown(world):
    world.execution = RuntimeError("docker inspect failed")
    assert world.resolve()["status"] == "UNKNOWN"


def test_inventory_failure_is_unknown(world):
    world.inv = real_lifecycle.locks.VehicleBusy("Container inventory failed; not absence")
    assert world.resolve()["status"] == "UNKNOWN"


def test_inventory_from_another_boot_is_blocked(world):
    world.inv["boot_id"] = "another-boot"
    assert world.resolve()["status"] == "BLOCKED"


def test_reused_pid_is_blocked(world):
    world.inv["owned"][0]["start_ticks"] = 9999  # same PID, another process
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "PID reused" in b["reasons"][0]


def test_launch_predating_the_container_execution_is_blocked(world):
    world.inv["container_init_ticks"] = 6000
    assert world.resolve()["status"] == "BLOCKED"


def test_pid_file_mismatch_is_blocked(world):
    world.inv["pid_file"] = "101"
    assert world.resolve()["status"] == "BLOCKED"


def test_tfg_sim_profile_mismatch_is_blocked(world):
    world.inv["owned"][0]["profile_tag"] = "two_drones"
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "TFG_SIM_PROFILE" in b["reasons"][0]


def test_child_process_with_another_profile_tag_is_blocked(world):
    world.inv["owned"][1]["profile_tag"] = "two_drones"
    assert world.resolve()["status"] == "BLOCKED"


def test_launch_argv_of_another_profile_is_blocked(world):
    world.write(record(profile="two_drones_no_camera"))
    world.inv = inventory("two_drones_nocam_lean_bridge", tag="two_drones_no_camera")
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "argv" in b["reasons"][0]


def test_second_launch_root_is_blocked(world):
    other = dict(world.inv["owned"][0], pid=900, ppid=1, start_ticks=7000)
    world.inv["owned"].append(other)
    b = world.resolve()
    assert b["status"] == "BLOCKED" and "outside the recorded launch tree: [900]" in b["reasons"][0]


def test_recorded_launch_state_with_two_identities_is_blocked(world):
    world.inv["state_files"][active.LAUNCH_STATE] = json.dumps(
        {"project": active.PROJECT, "identities": [[100, 5000], [900, 7000]]})
    assert world.resolve()["status"] == "BLOCKED"


def test_ambiguous_processes_are_blocked(world):
    world.inv["ambiguous"] = [{"pid": 5, "argv": ["gz", "sim"]}]
    assert world.resolve()["status"] == "BLOCKED"


def test_launch_state_written_outside_the_start_window_is_blocked(world):
    world.inv["launch_state_mtime"] = real_lifecycle._wall("2026-11-12T16:00:00+00:00")
    assert world.resolve()["status"] == "BLOCKED"


def test_a_second_drone_on_a_one_drone_profile_is_blocked(world):
    extra = [{"pid": 201, "ppid": 100, "start_ticks": 5101, "profile_tag": "one_drone_no_camera",
              "argv": ["arducopter", "--instance", "1", "--sysid", "2"]}]
    b_world = world
    b_world.inv = inventory(extra=extra)
    b = b_world.resolve()
    assert b["status"] == "BLOCKED" and "SITL processes" in b["reasons"][0]


def test_missing_sitl_or_wrong_sysid_is_blocked(world):
    world.inv = inventory(drop=(200,))
    assert world.resolve()["status"] == "BLOCKED"
    world.inv = inventory()
    world.inv["owned"][1]["argv"] = ["arducopter", "--instance", "0", "--sysid", "2"]
    assert world.resolve()["status"] == "BLOCKED"


def test_foreign_bridge_namespace_is_blocked(world):
    world.inv["owned"].append({"pid": 301, "ppid": 100, "start_ticks": 5201, "profile_tag": "one_drone_no_camera",
                               "argv": ["parameter_bridge", "--ros-args", "-r", "__ns:=/drone2"]})
    assert world.resolve()["status"] == "BLOCKED"


# ---------------------------------------------------------------- readiness

def test_bound_readiness_uses_the_bound_profile_and_rechecks(world):
    calls = []

    def readiness(*, profile):
        calls.append(profile)
        return {"profile": profile, "ready": True, "status": "READY", "movement_authorized": False}

    result = status.check_bound_simulation_ready(resolver=world.resolve, readiness=readiness)
    assert calls == ["one_drone_no_camera"]
    assert result["ready"] is True and result["binding"]["owner_id"] == OWNER
    assert result["movement_authorized"] is False


def test_bound_readiness_is_blocked_without_binding(world):
    world.write(record(owner=STOP_OWNER, action="stop", started="2026-11-12T18:00:00+00:00",
                       finished="2026-11-12T18:00:10+00:00"))
    readiness = pytest.fail  # must never run
    result = status.check_bound_simulation_ready(resolver=world.resolve, readiness=lambda **_: readiness("ran"))
    assert result["ready"] is False and result["stage"] == "ACTIVE_SIMULATION"


def test_owner_change_during_readiness_voids_the_result(world):
    def readiness(*, profile):
        world.write(record(owner=OLD_OWNER, started="2026-11-12T17:54:30+00:00", finished="2026-11-12T17:54:50+00:00"))
        world.inv = inventory(root_pid=150, root_ticks=6000)
        world.inv["launch_state_mtime"] = real_lifecycle._wall("2026-11-12T17:54:40+00:00")
        return {"profile": profile, "ready": True}

    result = status.check_bound_simulation_ready(resolver=world.resolve, readiness=readiness)
    assert result["ready"] is False and "changed during the readiness" in result["message"]


def test_readiness_for_another_profile_is_rejected(world):
    result = status.check_bound_simulation_ready(
        resolver=world.resolve, readiness=lambda *, profile: {"profile": "two_drones", "ready": True})
    assert result["ready"] is False and result["stage"] == "SIMULATION_READINESS"


def test_readiness_backend_failure_is_not_ready(world):
    result = status.check_bound_simulation_ready(
        resolver=world.resolve,
        readiness=lambda *, profile: {"profile": profile, "ready": False, "status": "ERROR", "timed_out": True})
    assert result["ready"] is False and result["binding"]["status"] == "BOUND"


def test_expected_simulation_scope_rejects_another_simulation(world):
    other = bound(profile="one_drone_no_camera", vehicles=(("drone_01", "v1", "drone1"),), owner=OLD_OWNER)
    with active.expected_simulation(other):
        result = status.check_bound_simulation_ready(
            resolver=world.resolve, readiness=lambda *, profile: pytest.fail("readiness must not run"))
    assert result["ready"] is False and "not the one this operation was bound to" in result["message"]


def test_expected_simulation_requires_a_bound_value():
    with pytest.raises(ValueError):
        with active.expected_simulation({"status": "BLOCKED"}):
            pass
    assert active.expected_simulation_binding() is None


# ---------------------------------------------------------------- gate

def _approved(monkeypatch, vehicle_id):
    monkeypatch.setattr(gate, "load_mission_json",
                        lambda path: SimpleNamespace(vehicle=SimpleNamespace(vehicle_id=vehicle_id)))
    monkeypatch.setattr(gate, "validate_mission_file", lambda path, export_qgc=False: {
        "mission_id": "m", "mission_status": "FEASIBLE", "execution_status": "APPROVED", "errors": []})


def _bound_ready(binding):
    return lambda: {"profile": binding["profile"], "ready": True, "status": "READY", "binding": binding,
                    "movement_authorized": False}


def test_gate_blocks_drone_02_on_the_one_drone_profile(monkeypatch):
    _approved(monkeypatch, "drone_02")
    one = bound(profile="one_drone_no_camera", vehicles=(("drone_01", "v1", "drone1"),))
    monkeypatch.setattr(gate, "check_bound_simulation_ready", _bound_ready(one))
    result = gate.check_mission_execution_ready("m.json")
    assert result["execution_authorized"] is False and result["stage"] == "VEHICLE_NOT_IN_ACTIVE_PROFILE"


def test_gate_accepts_drone_01_and_reports_the_bound_owner(monkeypatch):
    _approved(monkeypatch, "drone_01")
    one = bound(profile="one_drone_no_camera", vehicles=(("drone_01", "v1", "drone1"),), owner=OWNER)
    monkeypatch.setattr(gate, "check_bound_simulation_ready", _bound_ready(one))
    result = gate.check_mission_execution_ready("m.json")
    assert result["execution_authorized"] is True
    assert result["simulation_owner_id"] == OWNER and result["simulation_profile"] == "one_drone_no_camera"
    assert result["vehicle_id"] == "drone_01" and result["simulated_vehicle"] == "v1"


def test_gate_without_binding_is_blocked(monkeypatch):
    _approved(monkeypatch, "drone_01")
    monkeypatch.setattr(gate, "check_bound_simulation_ready", lambda: {
        "ready": False, "status": "BLOCKED", "stage": "ACTIVE_SIMULATION", "binding": {"status": "UNKNOWN"}})
    result = gate.check_mission_execution_ready("m.json")
    assert result["execution_authorized"] is False and result["stage"] == "ACTIVE_SIMULATION"


def test_gate_does_not_trust_a_ready_result_with_a_forged_binding(monkeypatch):
    _approved(monkeypatch, "drone_01")
    forged = {"status": "BLOCKED", "profile": "two_drones", "vehicles": [{"vehicle_id": "drone_01", "interface": "v1"}]}
    monkeypatch.setattr(gate, "check_bound_simulation_ready", lambda: {"ready": True, "binding": forged})
    assert gate.check_mission_execution_ready("m.json")["stage"] == "VEHICLE_NOT_IN_ACTIVE_PROFILE"


# ---------------------------------------------------------------- graph: recheck before effects

def _execute_state(tmp_path, binding):
    snapshot = tmp_path / "mission.json"
    snapshot.write_text("{}")
    return {"snapshot_path": str(snapshot), "mission_sha256": hashlib.sha256(b"{}").hexdigest(),
            "report_path": str(tmp_path / "report.json"), "status": "RUNNING", "simulation_binding": binding,
            "vehicle_selection": {"vehicle_id": "drone_01", "simulated_vehicle": "v1"}, "transitions": []}


def test_owner_change_between_readiness_and_execution_never_calls_the_executor(tmp_path, monkeypatch):
    checked = bound(owner=OWNER)
    monkeypatch.setattr(graph, "resolve_active_simulation", lambda: bound(owner=OLD_OWNER))
    monkeypatch.setattr(graph, "execute_approved_mission", lambda *a, **k: pytest.fail("executor must not run"))
    update = graph.execute_node(_execute_state(tmp_path, checked))
    assert update["status"] == "BLOCKED" and "no longer the one checked" in update["reasons"][0]


def test_stop_between_readiness_and_execution_never_calls_the_executor(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "resolve_active_simulation",
                        lambda: {"status": "BLOCKED", "reasons": ["Latest lifecycle operation is a stop"]})
    monkeypatch.setattr(graph, "execute_approved_mission", lambda *a, **k: pytest.fail("executor must not run"))
    update = graph.execute_node(_execute_state(tmp_path, bound()))
    assert update["status"] == "BLOCKED" and "stop" in " ".join(update["reasons"])


def test_execution_runs_inside_the_expected_simulation_scope(tmp_path, monkeypatch):
    checked = bound(owner=OWNER)
    seen = []
    monkeypatch.setattr(graph, "resolve_active_simulation", lambda: copy.deepcopy(checked))
    monkeypatch.setattr(graph, "execute_approved_mission",
                        lambda *a, **k: seen.append(active.expected_simulation_binding()) or {"success": True})
    graph.execute_node(_execute_state(tmp_path, checked))
    assert seen and active.same_simulation(seen[0], checked)
    assert active.expected_simulation_binding() is None  # scope closed after the call


def test_readiness_node_blocks_a_vehicle_outside_the_bound_profile(monkeypatch):
    one = bound(profile="one_drone_no_camera", vehicles=(("drone_01", "v1", "drone1"),))
    monkeypatch.setattr(graph, "check_bound_simulation_ready", _bound_ready(one))
    update = graph.readiness_node({"status": "RUNNING", "transitions": [],
                                   "vehicle_selection": {"vehicle_id": "drone_02", "simulated_vehicle": "v2"}})
    assert update["status"] == "BLOCKED" and "not a vehicle of the running profile" in update["reasons"][0]


# ---------------------------------------------------------------- H2, MCP, no implicit movement

def test_h2_second_child_requires_the_first_childs_binding():
    source = (ROOT / "tools/preflight_sequence_worker.py").read_text()
    assert 'previous["report"].get("simulation_binding")' in source
    assert "binding_identity(pinned_simulation) is None" in source
    assert "with expected_simulation(pinned_simulation):" in source


def test_mcp_readiness_tool_reports_the_bound_simulation(monkeypatch):
    # The MCP server (pinned by an executed planning case) is unchanged: its tool calls the
    # profile-less readiness, which since J4 is the readiness of the bound START.
    assert server.check_simulation_backend is status.check_simulation_ready
    seen = []
    monkeypatch.setattr(active, "resolve_active_simulation",
                        lambda: seen.append("resolved") or {"status": "BLOCKED", "reasons": ["no START in force"]})
    result = server.check_simulation_ready()
    assert seen == ["resolved"] and result["ready"] is False and result["stage"] == "ACTIVE_SIMULATION"
    assert result["movement_authorized"] is False and "profile" not in result


def test_bound_ready_approved_never_flies_by_itself(world, monkeypatch):
    # Resolution, bound readiness and the gate never call the executor or any flight command.
    monkeypatch.setattr(graph, "execute_approved_mission", lambda *a, **k: pytest.fail("no flight"))
    b = world.resolve()
    r = status.check_bound_simulation_ready(resolver=world.resolve,
                                            readiness=lambda *, profile: {"profile": profile, "ready": True})
    assert b["movement_authorized"] is False and r["movement_authorized"] is False
    assert "execute" not in json.dumps(sorted(b)) and "authoriz" not in " ".join(k for k in r if k != "movement_authorized")


def test_no_mission_path_calls_readiness_without_a_profile():
    offenders = []
    for path in [*ROOT.glob("tools/*.py"), *ROOT.glob("graph/*.py"), *ROOT.glob("multiagent/**/*.py")]:
        for node in ast.walk(ast.parse(path.read_text())):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None))
                    == "check_simulation_ready" and not node.args and not node.keywords):
                offenders.append(str(path.relative_to(ROOT)))
    # The only profile-less call is the MCP tool function itself, which delegates to the bound check.
    assert offenders == []


def test_graph_and_gate_no_longer_import_the_profile_less_readiness():
    for path in ("graph/virtual_preflight_graph.py", "tools/mission_execution_gate.py"):
        tree = ast.parse((ROOT / path).read_text())
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        assert "check_simulation_ready" not in names and "check_bound_simulation_ready" in names, path
