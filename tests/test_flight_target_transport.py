"""J4 security regressions: a validation of simulation A can never command or credit simulation B.

Offline only. The ROS transport (`docker exec` via subprocess) is a recording double that models containers by ID
and evaluates the in-container guard against a synthetic process table; the guard itself is also executed with the
real bash against this host's /proc. No ROS, Docker, simulator or vehicle is involved.
"""
import copy
import hashlib
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import graph.virtual_preflight_graph as graph
from tests.active_simulation_fakes import bound
from tests.test_active_simulation_binding import World, inventory, record
from tools import active_simulation as active
from tools import ros2_flight_control as ros
from tools import simulation_mission_executor as executor

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "missions/examples/simulation_navigation_smoke.json"
OWNER_A = "00000000-0000-4000-8000-0000000000aa"
OWNER_B = "00000000-0000-4000-8000-0000000000bb"


def binding_a():
    return bound(profile="one_drone_no_camera", vehicles=(("drone_01", "v1", "drone1"),), owner=OWNER_A)


def binding_b():
    b = bound(profile="one_drone_no_camera", vehicles=(("drone_01", "v1", "drone1"),), owner=OWNER_B,
              launch_pid=9999)
    b["environment_execution"]["persistent_identity"]["container_id"] = "b" * 64
    b["vehicles"][0].update(sitl_pid=9100, sitl_start_ticks=9200)
    return b


class Docker:
    """Recording transport double. Containers exist by ID; the guard script is evaluated against `procs`.
    `received[container_id]` lists ROS commands that actually reached a container (guard passed)."""

    def __init__(self, live):
        self.live = live  # the binding whose container/launch is currently running
        self.calls, self.received = [], {}
        self.on_command = None

    def procs(self):
        b = self.live
        sitl = b["vehicles"][0]
        return b["environment_execution"]["persistent_identity"]["container_id"], \
            b["environment_execution"]["container_boot_id"], \
            {b["launch_root"]["pid"]: (b["launch_root"]["start_ticks"], "ros2 launch"),
             sitl["sitl_pid"]: (sitl["sitl_start_ticks"], f"arducopter --instance 0 --sysid {sitl['sysid']}")}

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        assert argv[:2] == ["docker", "exec"] and argv[3:5] == ["bash", "-lc"]
        container, script = argv[2], argv[5]
        live_id, boot, procs = self.procs()
        if container != live_id:
            return subprocess.CompletedProcess(argv, 1, "", f"Error: No such container: {container}")
        if f'= "{boot}" ]' not in script:
            return subprocess.CompletedProcess(argv, active.GUARD_EXIT, "", "")
        for pid, ticks in re.findall(r"/proc/(\d+)/stat .*?\"\$\{20\}\" = \"(\d+)\"", script):
            if procs.get(int(pid), (None,))[0] != int(ticks):
                return subprocess.CompletedProcess(argv, active.GUARD_EXIT, "", "")
        sysid = re.search(r'--sysid (\d+)\(', script)
        sitl_pid = int(re.search(r"/proc/(\d+)/cmdline", script).group(1))
        if sitl_pid not in procs or f"--sysid {sysid.group(1)}" not in procs[sitl_pid][1]:
            return subprocess.CompletedProcess(argv, active.GUARD_EXIT, "", "")
        command = script.strip().splitlines()[-1]
        self.received.setdefault(container, []).append(command)
        if self.on_command:
            self.on_command(command)
        if "/gps_global_origin/filtered" in command or "/geopose/filtered" in command:
            return subprocess.CompletedProcess(argv, 0, "latitude: -35.0\nlongitude: 149.0\naltitude: 584.0", "")
        if "mode_switch" in command:
            return subprocess.CompletedProcess(argv, 0, "status=True curr_mode=4", "")
        if "arm_motors" in command:
            return subprocess.CompletedProcess(argv, 0, "result=True", "")
        return subprocess.CompletedProcess(argv, 1, "", "stopped by the offline double")


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(binding=binding_a())
    docker = Docker(state.binding)
    monkeypatch.setattr(ros.subprocess, "run", docker)

    def still_current(target, **_):  # host-side check follows the lifecycle "newest START" of this world
        if state.binding["owner_id"] != target.owner_id:
            raise active.TargetNotCurrent(f"newest START is {state.binding['owner_id']}")
    monkeypatch.setattr(active, "assert_target_current", still_current)
    monkeypatch.setattr(ros, "assert_execution_authority", lambda vehicle: None)

    def replace_with_b():
        state.binding = binding_b()
        docker.live = state.binding
    state.docker, state.replace_with_b = docker, replace_with_b
    return state


def target_a():
    return active.flight_target(binding_a(), "drone_01", "v1")


def effects(docker):
    return [c for cs in docker.received.values() for c in cs
            if any(k in c for k in ("mode_switch", "arm_motors", "takeoff", "cmd_gps_pose"))]


# ------------------------------------------------------------------------- transport acceptance criteria

def test_1_valid_start_a_commands_reach_only_container_a_behind_the_guard(world):
    with active.flight_target_scope(target_a()):
        ros.arm_vehicle(vehicle="v1")
    container_a = binding_a()["environment_execution"]["persistent_identity"]["container_id"]
    assert list(world.docker.received) == [container_a]
    assert all(argv[2] == container_a for argv in world.docker.calls)  # exec by container ID, never by name
    assert all(active.target_guard_script(target_a()) in argv[5] for argv in world.docker.calls)


def test_2_destination_replaced_by_b_receives_zero_commands(world):
    world.replace_with_b()
    with active.flight_target_scope(target_a()), pytest.raises(ros.FlightControlError):
        ros.arm_vehicle(vehicle="v1")
    assert world.docker.received == {} and effects(world.docker) == []


def test_3_launch_replaced_after_readiness_in_the_same_container_sends_nothing(world):
    replaced = binding_a()
    replaced["launch_root"]["start_ticks"] += 1  # same pid, another process
    world.docker.live = replaced
    with active.flight_target_scope(target_a()), pytest.raises(ros.FlightControlError, match="no longer present"):
        ros.arm_vehicle(vehicle="v1")
    assert world.docker.received == {}


def test_3b_sitl_process_replaced_sends_nothing(world):
    replaced = binding_a()
    replaced["vehicles"][0]["sitl_start_ticks"] += 5
    world.docker.live = replaced
    with active.flight_target_scope(target_a()), pytest.raises(ros.FlightControlError):
        ros.takeoff_vehicle(5.0, vehicle="v1")
    assert world.docker.received == {}


def test_4_owner_change_before_arming_sends_zero_commands(world):
    world.binding = binding_b()  # a newer START is recorded (lifecycle), container unchanged
    with active.flight_target_scope(target_a()), pytest.raises(ros.FlightControlError, match="no longer running"):
        ros.arm_vehicle(vehicle="v1")
    assert world.docker.calls == []


def test_5_owner_change_between_arm_and_takeoff_stops_the_takeoff(world):
    with active.flight_target_scope(target_a()):
        ros.arm_vehicle(vehicle="v1")
        world.replace_with_b()
        with pytest.raises(ros.FlightControlError):
            ros.takeoff_vehicle(5.0, vehicle="v1")
    assert [c for c in effects(world.docker) if "takeoff" in c] == []
    assert len([c for c in effects(world.docker) if "arm_motors" in c]) == 1


def test_6_stop_after_validation_sends_no_new_command(world, monkeypatch):
    def stopped(target, **_):
        raise active.TargetNotCurrent("Newest lifecycle operation is stop")
    monkeypatch.setattr(active, "assert_target_current", stopped)
    with active.flight_target_scope(target_a()), pytest.raises(ros.FlightControlError, match="stop"):
        ros.switch_vehicle_mode(4, vehicle="v1")
    assert world.docker.calls == []


def test_7_container_replaced_with_the_same_name_is_unreachable(world):
    world.replace_with_b()
    world.binding = binding_a()  # even if the lifecycle record still looked like A
    with active.flight_target_scope(target_a()), pytest.raises(ros.FlightControlError, match="No such container"):
        ros.get_vehicle_status(vehicle="v1")
    assert world.docker.received == {}


def test_8_absent_or_ambiguous_destination_sends_nothing(world):
    with pytest.raises(ros.FlightControlError, match="No bound flight target"):
        ros.arm_vehicle(vehicle="v1")
    with active.flight_target_scope(target_a()):
        with pytest.raises(ros.FlightControlError, match="not the authorized v1"):
            ros.arm_vehicle(vehicle="v2")
        with pytest.raises(ros.FlightControlError, match="not the authorized v1"):
            ros._run_ros_command("ros2 service call /ap/v1/arm_motors x; ros2 service call /ap/v2/arm_motors x")
    assert world.docker.calls == []
    with pytest.raises(active.TargetNotCurrent):
        active.flight_target(binding_a(), "drone_02", "v2")
    with pytest.raises(active.TargetNotCurrent):
        active.flight_target({"status": "UNKNOWN"}, "drone_01", "v1")


def test_8b_a_second_target_cannot_replace_the_active_one():
    other = active.flight_target(binding_b(), "drone_01", "v1")
    with active.flight_target_scope(target_a()):
        with pytest.raises(active.TargetNotCurrent, match="already active"):
            with active.flight_target_scope(other):
                pass
        assert active.current_flight_target() == target_a()
    assert active.current_flight_target() is None
    with pytest.raises(Exception):
        target_a().owner_id = OWNER_B  # frozen


# ------------------------------------------------------------------------- crediting results (9, 10)

def _execute_state(tmp_path, binding):
    snapshot = tmp_path / "mission.json"
    snapshot.write_text("{}")
    return {"run_id": "fixture-attempt", "snapshot_path": str(snapshot), "mission_sha256": hashlib.sha256(b"{}").hexdigest(),
            "report_path": str(tmp_path / "report.json"), "status": "RUNNING", "simulation_binding": binding,
            "vehicle_selection": {"vehicle_id": "drone_01", "simulated_vehicle": "v1"}, "transitions": []}


def test_9_a_result_from_b_never_completes_a(tmp_path, monkeypatch):
    a = binding_a()
    monkeypatch.setattr(graph, "resolve_active_simulation", lambda: copy.deepcopy(a))
    monkeypatch.setattr(graph, "assert_target_current", lambda t, **_: None)
    from_b = active.flight_target(binding_b(), "drone_01", "v1").as_dict()
    monkeypatch.setattr(graph, "execute_approved_mission",
                        lambda *x, **k: {"success": True, "status": "COMPLETED", "flight_target": from_b})
    update = graph.execute_node(_execute_state(tmp_path, a))
    assert update["status"] == "ERROR" and "not attributable" in update["reasons"][0]
    monkeypatch.setattr(graph, "execute_approved_mission", lambda *x, **k: {"success": True, "status": "COMPLETED"})
    assert graph.execute_node(_execute_state(tmp_path, a))["status"] == "ERROR"  # unstamped success


def test_10_late_result_of_the_previous_start_is_not_credited(tmp_path, monkeypatch):
    a = binding_a()
    monkeypatch.setattr(graph, "resolve_active_simulation", lambda: copy.deepcopy(a))

    def superseded(target, **_):
        raise active.TargetNotCurrent("newest START is " + OWNER_B)
    monkeypatch.setattr(graph, "assert_target_current", superseded)
    stamp = active.flight_target(a, "drone_01", "v1").as_dict()
    monkeypatch.setattr(graph, "execute_approved_mission", lambda path, **k: {
        "success": True, "status": "COMPLETED", "flight_target": stamp,
        "flight_attempt": {"run_id": "fixture-attempt", "mission_sha256": hashlib.sha256(b"{}").hexdigest()},
        "vehicle": "v1", "vehicle_id": "drone_01"})
    update = graph.execute_node(_execute_state(tmp_path, a))
    assert update["status"] == "ERROR" and "changed before the result was credited" in update["reasons"][0]


# ------------------------------------------------------------------------- Codex reproduction, as a requirement

def test_codex_exact_effect_never_follows_a_replacement_through_the_real_executor(world, monkeypatch):
    """Codex /tmp/tfg-j4-audit.TBA7Do/tests/test_audit_repro.py:47, inverted into the safety requirement:
    after a gate validated A, a replacement B appearing mid-attempt receives no ARM/TAKEOFF."""
    import tools.mission_execution_gate as gate
    a = binding_a()
    monkeypatch.setattr(executor, "check_mission_execution_ready", lambda p: {
        "execution_authorized": True, "mission_id": "m", "simulation": {"ready": True, "binding": a}})
    monkeypatch.setattr(executor, "land_vehicle", Mock(side_effect=ros.FlightControlError("offline recovery refused")))

    def on_command(command):
        if "mode_switch" in command:
            world.replace_with_b()
    world.docker.on_command = on_command
    result = executor.execute_approved_mission(str(EXAMPLE), progress=False)
    assert result["success"] is False
    b_container = binding_b()["environment_execution"]["persistent_identity"]["container_id"]
    assert world.docker.received.get(b_container) is None  # zero commands of any kind reached B
    assert [c for c in effects(world.docker) if "arm_motors" in c or "takeoff" in c] == []
    assert result["flight_target"]["owner_id"] == OWNER_A


def test_codex_h2_new_owner_still_blocks_the_second_child():
    source = (ROOT / "tools/preflight_sequence_worker.py").read_text()
    assert "with expected_simulation(pinned_simulation):" in source


from tests.test_preflight_sequences import run as run_sequence, start as start_sequence, system  # noqa: E402,F401


def test_h2_owner_change_during_the_first_flight_credits_nothing_and_never_flies_the_second(system, monkeypatch):
    """Codex's H2 reproduction: the running START changes while child 1 flies. Child 1 must NOT be credited
    (stricter than the audit expected) and child 2 must not fly."""
    from tools import preflight_sequences as seq
    from tools import simulation_status as status
    first = bound()
    other = copy.deepcopy(first)
    other["owner_id"] = OWNER_B
    resolver = lambda: other if system.order else first  # noqa: E731
    readiness = Mock(return_value={"profile": first["profile"], "ready": True})
    monkeypatch.setattr(graph, "resolve_active_simulation", resolver)
    monkeypatch.setattr(graph, "check_bound_simulation_ready",
                        lambda: status.check_bound_simulation_ready(resolver=resolver, readiness=readiness))
    admission = start_sequence(system)
    assert not run_sequence(system, admission)
    from tools.vehicle_execution_lock import restriction, sequence_restriction
    assert restriction("v1")["state"] == sequence_restriction()["state"] == "UNCONFIRMED"
    result = seq.get_preflight_sequence(sequence_id=admission["sequence_id"], detail=True)
    assert system.order == ["v1"]  # only the first child ever reached a (doubled) executor
    assert result["result_status"] != "PASSED"
    assert result["children"][0]["result_status"] == "ERROR"
    assert result["children"][1]["state"] == "NOT_STARTED"


# ------------------------------------------------------------------------- false BOUND (Codex) as requirements

def test_duplicate_bridge_is_never_bound(tmp_path):
    w = World(tmp_path)
    w.write(record())
    bridge = copy.deepcopy([r for r in w.inv["owned"] if "parameter_bridge" in r["argv"][0]][0])
    bridge["pid"] += 1000
    w.inv["owned"].append(bridge)
    assert w.resolve()["status"] == "BLOCKED"


def test_duplicate_dds_agent_inside_the_launch_is_never_bound(tmp_path):
    """Codex's duplicate-row reproduction applied to the agent row (the last owned row of the fixture)."""
    w = World(tmp_path)
    w.write(record())
    agent = copy.deepcopy(w.inv["owned"][-1])
    assert agent["argv"][0].endswith("micro_ros_agent")
    agent["pid"] += 1000
    w.inv["owned"].append(agent)
    assert w.resolve()["status"] == "BLOCKED"


def test_orphan_sitl_outside_the_launch_is_never_bound(tmp_path):
    w = World(tmp_path)
    w.write(record())
    row = w.inv["owned"][1]
    row["ppid"], row["start_ticks"], row["profile_tag"] = 1, 4500, None
    assert w.resolve()["status"] in {"BLOCKED", "UNKNOWN"}


def test_operation_directory_without_record_is_unknown(tmp_path):
    w = World(tmp_path)
    w.write(record())
    (w.ops / "new-operation-with-no-record").mkdir()
    assert w.resolve()["status"] == "UNKNOWN"


def test_start_without_gui_flag_is_unknown(tmp_path):
    w = World(tmp_path)
    row = record()
    del row["gui"]
    w.write(row)
    assert w.resolve()["status"] == "UNKNOWN"


def test_unreadable_process_profile_is_unknown(tmp_path):
    w = World(tmp_path)
    w.write(record())
    w.inv["owned"][2]["profile_tag"] = None
    assert w.resolve()["status"] == "UNKNOWN"


def test_child_older_than_the_launch_is_blocked(tmp_path):
    w = World(tmp_path)
    w.write(record())
    w.inv["owned"][1]["start_ticks"] = 10
    assert w.resolve()["status"] == "BLOCKED"


@pytest.mark.parametrize("agents", [None, [], "two"])
def test_dds_agent_missing_unreported_or_duplicated_is_not_bound(tmp_path, agents):
    w = World(tmp_path)
    w.write(record())
    if agents is None:
        del w.inv["agents"]
    elif agents == "two":
        w.inv["agents"] = w.inv["agents"] * 2
    else:
        w.inv["agents"] = []
    assert w.resolve()["status"] in {"BLOCKED", "UNKNOWN"}


def _resolve_with(w, *, inspect_execution, inventory_reader, list_records=None):
    from tools import simulation_lifecycle as real
    lifecycle = SimpleNamespace(_list_protected_dir=list_records or real._list_protected_dir,
                                _read_protected_record=real._read_protected_record, _wall=real._wall,
                                launch_argv_matches=real.launch_argv_matches,
                                protected_session_state=lambda: w.sessions,
                                read_container_inventory=inventory_reader)
    locks = SimpleNamespace(LOCK_ROOT=w.lock_root, infrastructure_restriction=lambda: None)
    return active.resolve_active_simulation(lifecycle=lifecycle, locks=locks, inspect_execution=inspect_execution)


def test_evidence_from_different_instants_is_unknown(tmp_path):
    w = World(tmp_path)
    w.write(record())
    first = copy.deepcopy(record()["environment_execution"])
    reads = [first, dict(copy.deepcopy(first), container_started_at="2026-11-13T00:00:00Z")]  # restarted meanwhile
    b = _resolve_with(w, inspect_execution=lambda: reads.pop(0), inventory_reader=lambda cid: w.inv)
    assert b["status"] == "UNKNOWN" and "changed during the observation" in b["reasons"][0]


def test_lifecycle_record_written_during_the_observation_is_unknown(tmp_path):
    w = World(tmp_path)
    w.write(record())
    original = w.inv

    def reader_side_effect():
        w.write(record(owner="44444444-4444-4444-8444-444444444444", action="stop",
                       started="2026-11-12T17:56:00+00:00", finished="2026-11-12T17:56:10+00:00"))
        return original
    b = _resolve_with(w, inspect_execution=lambda: copy.deepcopy(w.execution),
                      inventory_reader=lambda cid: reader_side_effect())
    assert b["status"] == "UNKNOWN" and "history changed" in b["reasons"][0]


@pytest.mark.parametrize("action,state", [("stop", "UNCONFIRMED"), ("stop", "FINISHED"),
                                             ("start", "FINISHED"), ("start", "UNCONFIRMED")])
@pytest.mark.parametrize("reverse", [False, True])
def test_latest_timestamp_tie_is_refused_by_resolver_and_transport(tmp_path, action, state, reverse):
    w = World(tmp_path)
    first = record()
    second = record(owner=OWNER_B, action=action, state=state)
    w.write(first)
    w.write(second)
    records = [first, second]
    if reverse:
        records.reverse()
    from tools import simulation_lifecycle as lifecycle
    def list_records(*args):
        return [r["owner_id"] for r in records]

    fake = SimpleNamespace(_wall=lifecycle._wall, _list_protected_dir=list_records,
                           _read_protected_record=lifecycle._read_protected_record)
    locks = SimpleNamespace(LOCK_ROOT=w.lock_root, infrastructure_restriction=lambda: None)
    result = _resolve_with(w, inspect_execution=lambda: w.execution, inventory_reader=lambda _: w.inv,
                           list_records=list_records)
    assert result["status"] == "UNKNOWN" and "tied start time" in result["reasons"][0]
    with pytest.raises(active.TargetNotCurrent, match="tied start time"):
        active.assert_target_current(target_a(), lifecycle=fake, locks=locks)


def test_changed_record_set_with_same_latest_and_count_is_unknown(tmp_path):
    w = World(tmp_path)
    w.write(record())
    old = record(owner=OWNER_B, action="stop", started="2026-11-12T17:50:00+00:00")
    w.write(old)

    def replace_old_record(_):
        path = w.ops / OWNER_B / "operation.json"
        path.unlink()
        path.parent.rmdir()
        w.write({**old, "owner_id": "77777777-7777-4777-8777-777777777777"})
        return w.inv

    result = _resolve_with(w, inspect_execution=lambda: w.execution, inventory_reader=replace_old_record)
    assert result["status"] == "UNKNOWN" and "history changed" in result["reasons"][0]


@pytest.mark.parametrize("change", ["missing", "target", "attempt", "mission", "vehicle", "other_start", "cancelled"])
def test_unattributed_or_cancelled_result_does_not_close(tmp_path, monkeypatch, change):
    from tools.vehicle_execution_lock import safe_preflight_exit
    binding = binding_a()
    state = _execute_state(tmp_path, binding)
    target = target_a().as_dict()
    attempt = {"run_id": state["run_id"], "mission_sha256": state["mission_sha256"]}
    raw = {"success": True, "status": "COMPLETED", "vehicle": "v1", "vehicle_id": "drone_01",
           "flight_target": target, "flight_attempt": attempt,
           "events": [{"event": "LANDED", "landed": True, "armed": False, "flying": False}]}
    if change == "missing":
        raw.pop("flight_target")
    elif change in {"target", "other_start"}:
        raw["flight_target"] = {**target, "sitl_ticks": 0} if change == "target" else (
            active.flight_target(binding_b(), "drone_01", "v1").as_dict())
    elif change in {"attempt", "mission"}:
        key = "run_id" if change == "attempt" else "mission_sha256"
        raw["flight_attempt"] = {**attempt, key: "another"}
    elif change == "vehicle":
        raw["vehicle_id"] = "drone_02"
    monkeypatch.setattr(graph, "resolve_active_simulation", lambda: binding)
    monkeypatch.setattr(graph, "execute_approved_mission", lambda *a, **k: raw)
    monkeypatch.setattr(graph, "assert_target_current", Mock(
        side_effect=active.TargetNotCurrent("attempt invalidated")) if change == "cancelled" else Mock())
    update = graph.execute_node(state)
    assert update["status"] == "ERROR"
    report = {**state, **update, "report_persisted": True}
    assert not safe_preflight_exit(report, selection=state["vehicle_selection"], **attempt)


@pytest.mark.parametrize("status", ["FAILED", "CANCELLED"])
@pytest.mark.parametrize("valid", [True, False])
def test_recovered_result_requires_bound_start_and_attempt(tmp_path, monkeypatch, valid, status):
    from tools.vehicle_execution_lock import safe_preflight_exit
    binding = binding_a()
    state = _execute_state(tmp_path, binding)
    attempt = {"run_id": state["run_id"], "mission_sha256": state["mission_sha256"]}
    raw = {"success": False, "status": status, "vehicle": "v1", "vehicle_id": "drone_01",
           "flight_target": target_a().as_dict() if valid else active.flight_target(binding_b(), "drone_01", "v1").as_dict(),
           "flight_attempt": attempt,
           "recovery": {"landing_completed": True, "landing": {"landed": True, "armed": False, "flying": False}}}
    monkeypatch.setattr(graph, "resolve_active_simulation", lambda: binding)
    monkeypatch.setattr(graph, "assert_target_current", Mock())
    monkeypatch.setattr(graph, "execute_approved_mission", lambda *a, **k: raw)
    update = graph.execute_node(state)
    assert update.get("status") == (None if valid else "ERROR")
    report = {**state, "status": "FAILED", **update, "report_persisted": True}
    assert safe_preflight_exit(report, selection=state["vehicle_selection"], **attempt) is valid


def test_direct_closure_refuses_start_replaced_after_apparent_landing(world, monkeypatch):
    from tools import vehicle_execution_lock as locks
    from tests.active_simulation_fakes import authorized_gate
    monkeypatch.setattr(executor, "check_mission_execution_ready", lambda _: authorized_gate(binding_a()))
    def fake_execution(*args, **kwargs):
        world.replace_with_b()
        return {"status": "COMPLETED", "success": True, "vehicle": "v1", "vehicle_id": "drone_01",
                "events": [{"event": "LANDED", "landed": True, "armed": False, "flying": False}]}
    monkeypatch.setattr(executor, "_execute_authorized_mission", fake_execution)
    raw = executor.execute_approved_mission(str(EXAMPLE), progress=False)
    assert raw["status"] == "ERROR" and raw["stage"] == "FLIGHT_ATTRIBUTION"
    assert locks.restriction("v1")["state"] == "UNCONFIRMED"




@pytest.mark.parametrize("stamp", ["missing", "other_start", "other_vehicle", "valid"])
def test_direct_reservation_requires_attributed_closure(world, stamp):
    from tools import vehicle_execution_lock as locks

    @locks.serialized_execution
    def execute(path, *, vehicle, progress):
        locks.bind_execution_target(target_a())
        result = {"status": "COMPLETED", "success": True, "vehicle": vehicle,
                  "vehicle_id": "drone_02" if stamp == "other_vehicle" else "drone_01",
                  "flight_attempt": locks.flight_attempt_identity(path),
                  "events": [{"event": "LANDED", "landed": True, "armed": False, "flying": False}]}
        if stamp != "missing":
            binding = binding_b() if stamp == "other_start" else binding_a()
            result["flight_target"] = active.flight_target(binding, "drone_01", vehicle).as_dict()
        return result

    result = execute(EXAMPLE, progress=False)
    if stamp == "valid":
        assert result["status"] == "COMPLETED" and locks.restriction() is None
    else:
        assert result["status"] == "ERROR"
        assert locks.restriction("v1")["state"] == "UNCONFIRMED"


@pytest.mark.parametrize("stale", [False, True])
def test_sync_preflight_waits_for_graph_credit_before_release(world, monkeypatch, tmp_path, stale):
    from tools import vehicle_execution_lock as locks, virtual_preflight
    from tests.active_simulation_fakes import authorized_gate, install

    install(monkeypatch, graph, lambda: {"ready": True}, binding_a())
    monkeypatch.setattr(virtual_preflight, "PREFLIGHT_ROOT", tmp_path)
    monkeypatch.setattr(executor, "check_mission_execution_ready", lambda _: authorized_gate(binding_a()))
    monkeypatch.setattr(executor, "_execute_authorized_mission", lambda *a, **kw: {
        "success": True, "status": "COMPLETED", "vehicle": "v1", "vehicle_id": "drone_01",
        "events": [{"event": "LANDED", "landed": True, "armed": False, "flying": False}],
    })

    def stale_after_executor(_):
        assert locks.restriction("v1")["state"] == "EXECUTING"
        if stale:
            raise active.TargetNotCurrent("START superseded before graph accepted result")

    monkeypatch.setattr(graph, "assert_target_current", stale_after_executor)
    report = virtual_preflight.run_virtual_preflight(str(EXAMPLE))
    assert report["report_persisted"] is True
    if stale:
        assert report["status"] == "ERROR"
        assert locks.restriction("v1")["state"] == "UNCONFIRMED"
    else:
        assert report["status"] == "FAILED"  # the fixture supplies closure, not a complete mission
        assert locks.restriction() is None


def test_verified_refusal_before_any_effect_can_release(monkeypatch):
    from tools import vehicle_execution_lock as locks
    monkeypatch.setattr(executor, "check_mission_execution_ready", lambda _: {"execution_authorized": True})
    raw = executor.execute_approved_mission(str(EXAMPLE), progress=False)
    assert raw["status"] == "BLOCKED" and raw["stage"] == "FLIGHT_TARGET"
    assert raw["control_attempts"] == []
    assert locks.restriction() is None


# ------------------------------------------------------------------------- the real guard, real bash, real /proc

def _ticks(pid):
    stat = Path(f"/proc/{pid}/stat").read_text()
    return int(stat[stat.rindex(")") + 2:].split()[19])


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs Linux /proc")
def test_guard_script_with_real_bash_and_proc():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--instance", "0", "--sysid", "3"])
    try:
        time.sleep(0.2)
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        base = dict(owner_id=OWNER_A, profile="p", container_id="c", container_started_at="s", boot_id=boot,
                    launch_root_pid=proc.pid, launch_root_ticks=_ticks(proc.pid), vehicle_id="drone_01",
                    interface="v3", sysid=3, sitl_pid=proc.pid, sitl_ticks=_ticks(proc.pid))

        def run(**changes):
            script = active.target_guard_script(active.FlightTarget(**{**base, **changes}))
            return subprocess.run(["bash", "-c", script + "\necho GUARD_PASSED"], capture_output=True, text=True)
        ok = run()
        assert ok.returncode == 0 and ok.stdout.strip() == "GUARD_PASSED"
        for changes in ({"launch_root_ticks": base["launch_root_ticks"] + 1}, {"sitl_ticks": 1},
                        {"sysid": 1}, {"boot_id": "other-boot"}, {"sitl_pid": 999999}, {"launch_root_pid": 999998}):
            refused = run(**changes)
            assert refused.returncode == active.GUARD_EXIT and "GUARD_PASSED" not in refused.stdout, changes
    finally:
        proc.kill()
        proc.wait()
