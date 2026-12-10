"""Safety audit reproduction (31b5d84f2, test_audit_repro.py:47) restated as a SAFETY REQUIREMENT.

After the gate validated simulation A, the running simulation is replaced by B in the middle of the attempt (right
after the GUIDED mode switch). Requirement: no ARM and no TAKEOFF may be issued while B is the running simulation.
Uses only interfaces that exist both before and after the fix, so the same file FAILS on the vulnerable revision
and PASSES on the fixed one. Offline: the transport is a recording double; nothing reaches Docker, ROS or a vehicle.
"""
import copy
import subprocess
from unittest.mock import Mock

from tests.active_simulation_fakes import bound
from tests.test_virtual_preflight import EXAMPLE
from ros2_gazebo import active_simulation as active
from ros2_gazebo import mission_execution_gate as gate
from ros2_gazebo import ros2_flight_control as ros
from ros2_gazebo import simulation_mission_executor as executor
from ros2_gazebo import simulation_status as status


def test_no_arm_or_takeoff_reaches_a_replacement_after_validation(monkeypatch):
    first = bound(profile="one_drone_no_camera", vehicles=(("drone_01", "v1", "drone1"),))
    replacement = copy.deepcopy(first)
    replacement["owner_id"] = "replacement"
    replacement["environment_execution"]["persistent_identity"]["container_id"] = "e" * 64
    current = [first]
    effects = []

    monkeypatch.setattr(active, "resolve_active_simulation", lambda: current[0])
    monkeypatch.setattr(status, "check_simulation_ready",
                        lambda *a, profile=None, **k: {"profile": profile, "ready": True, "status": "READY"})
    monkeypatch.setattr(gate, "validate_mission_file",
                        lambda *a, **k: {"mission_id": "m", "mission_status": "FEASIBLE",
                                         "execution_status": "APPROVED", "errors": []})

    def still_current(target, **_):  # the lifecycle's newest START is whatever is running now
        if current[0]["owner_id"] != target.owner_id:
            raise active.TargetNotCurrent("newest START is " + current[0]["owner_id"])
    monkeypatch.setattr(active, "assert_target_current", still_current, raising=False)

    def transport(argv, **kwargs):
        command = argv[-1]
        if "/gps_global_origin/filtered" in command or "/geopose/filtered" in command:
            return subprocess.CompletedProcess(argv, 0, "latitude: -35.0\nlongitude: 149.0\naltitude: 584.0", "")
        effects.append((current[0]["owner_id"], command))
        if "mode_switch" in command:
            current[0] = replacement  # B replaces A right after the mode switch
            return subprocess.CompletedProcess(argv, 0, "status=True curr_mode=4", "")
        if "/arm_motors" in command:
            return subprocess.CompletedProcess(argv, 0, "result=True", "")
        return subprocess.CompletedProcess(argv, 1, "", "stopped by the offline double")

    monkeypatch.setattr(ros.subprocess, "run", transport)
    monkeypatch.setattr(executor, "land_vehicle", Mock(side_effect=ros.FlightControlError("offline recovery refused")))
    with active.expected_simulation(first):
        result = executor.execute_approved_mission(str(EXAMPLE), progress=False)

    assert result["success"] is False
    issued_to_b = [c for owner, c in effects if owner == "replacement"
                   and ("/arm_motors" in c or "/takeoff" in c)]
    assert issued_to_b == [], f"ARM/TAKEOFF issued while the replacement was running: {issued_to_b}"
