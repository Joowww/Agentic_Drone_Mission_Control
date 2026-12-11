"""Mission parameters written to a running SITL autopilot (Gazebo): values from the plan, confirmed read-back."""
import json
import sys
import types

import pytest

from mission_control.execution.backends import sitl_parameters as sp
from mission_control.execution.backends.mavlink_sitl import AdapterRefused
from mission_control.execution.sitl_fleet import sitl_fleet

COPTER = {"mission": {"cruiseSpeed": 9.0, "items": [{"command": 22, "params": [0] * 7},
                                                      {"command": 178, "params": [1, 3.0, 0, 0, 0, 0, 0]}]}}
ROVER = {"mission": {"cruiseSpeed": 0.5, "items": [{"command": 16, "params": [0] * 7}]}}


def test_speed_limit_is_the_last_change_speed_or_the_cruise_speed():
    assert sp.plan_speed_limit(COPTER) == 3.0 and sp.plan_speed_limit(ROVER) == 0.5


def test_mission_parameters_follow_the_native_launcher(tmp_path):
    (tmp_path / "plans").mkdir()
    (tmp_path / "plans/drone_1.plan").write_text(json.dumps(COPTER))
    (tmp_path / "plans/rover.plan").write_text(json.dumps(ROVER))
    (tmp_path / "manifest.json").write_text(json.dumps({"vehicles": [
        {"vehicle_id": "drone_01", "plan": {"path": "plans/drone_1.plan"}},
        {"vehicle_id": "rover_01", "plan": {"path": "plans/rover.plan"}}]}))
    out = sp.mission_parameters(tmp_path, sitl_fleet(["drone_01", "rover_01"], 1))
    assert out == {"drone_01": {"WP_SPD": 2.7, "FS_GCS_ENABLE": 1.0},
                   "rover_01": {"WP_SPEED": 0.45, "FS_GCS_ENABLE": 1.0}}


class FakeLink:
    def __init__(self, sysid, accept=True):
        self.target_system, self.accept, self.sets, self.out = sysid, accept, [], []
        self.mav = types.SimpleNamespace(param_set_send=self._set)

    def _set(self, sysid, comp, name, value, kind):
        self.sets.append((name.decode(), value))
        stored = value if self.accept else value + 1
        self.out.append(types.SimpleNamespace(param_id=name.decode(), param_value=stored, get_srcSystem=lambda: sysid))

    def wait_heartbeat(self, timeout):
        return object()

    def recv_match(self, **kw):
        return self.out.pop(0) if self.out else None

    def close(self):
        pass


def _install(monkeypatch, link):
    pkg = types.ModuleType("pymavlink")
    pkg.mavutil = types.SimpleNamespace(mavlink_connection=lambda url, **kw: link,
                                        mavlink=types.SimpleNamespace(MAV_PARAM_TYPE_REAL32=9))
    monkeypatch.setitem(sys.modules, "pymavlink", pkg)


def test_parameters_are_confirmed_by_the_autopilot(monkeypatch):
    link = FakeLink(1)
    _install(monkeypatch, link)
    binding = sitl_fleet(["drone_01"], 1)["drone_01"]
    assert sp.write_parameters(binding, {"WP_SPD": 2.7, "FS_GCS_ENABLE": 1.0}) == {"WP_SPD": 2.7, "FS_GCS_ENABLE": 1.0}


def test_a_value_the_autopilot_does_not_keep_refuses_the_vehicle(monkeypatch):
    _install(monkeypatch, FakeLink(1, accept=False))
    binding = sitl_fleet(["drone_01"], 1)["drone_01"]
    with pytest.raises(AdapterRefused, match="not confirmed"):
        sp.write_parameters(binding, {"WP_SPD": 2.7}, timeout_s=2)


def test_another_autopilot_on_the_port_is_refused(monkeypatch):
    _install(monkeypatch, FakeLink(7))
    with pytest.raises(AdapterRefused, match="SYSID 1"):
        sp.write_parameters(sitl_fleet(["drone_01"], 1)["drone_01"], {"WP_SPD": 2.7}, timeout_s=2)
