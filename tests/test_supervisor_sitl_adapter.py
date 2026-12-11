"""REAL_SITL adapter against an in-process fake autopilot (no SITL, no socket, no pymavlink).

The fake speaks the handful of MAVLink messages the adapter uses and moves instantly to each target, so these tests
check the adapter's decisions (admission, speed limit, failsafe handling, recovery), not flight dynamics. The real
behaviour is evidenced by the SITL runs under evaluation/multivehicle_sitl_runs/.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time
import types

import pytest

from mission_control.execution import coordinator as mv

COPTER_PLAN = {"fileType": "Plan", "mission": {
    "firmwareType": 3, "vehicleType": 2, "cruiseSpeed": 9.0, "plannedHomePosition": [-35.3634, 149.1651, 584],
    "items": [{"command": 22, "params": [0, 0, 0, None, -35.3634, 149.1651, 5.0]},
              {"command": 178, "params": [1, 3.0, 0, 0, 0, 0, 0]},
              {"command": 16, "params": [0, 0, 0, None, -35.3633, 149.1651, 5.0]},
              {"command": 21, "params": [0, 0, 0, None, -35.3634, 149.1651, 0]}]}}
ROVER_PLAN = {"fileType": "Plan", "mission": {
    "firmwareType": 3, "vehicleType": 10, "cruiseSpeed": 0.5, "plannedHomePosition": [-35.3633, 149.1652, 584],
    "items": [{"command": 178, "params": [1, 0.5, 0, 0, 0, 0, 0]},
              {"command": 16, "params": [0, 0, 0, None, -35.36325, 149.1652, 0]}]}}


class Msg:
    def __init__(self, ty, src, comp=1, **fields):
        self._ty, self._src, self._comp = ty, src, comp
        self.__dict__.update(fields)

    def get_type(self):
        return self._ty

    def get_srcSystem(self):
        return self._src

    def get_srcComponent(self):
        return self._comp


class FakeAutopilot:
    """Minimal SITL-like autopilot. ``cfg`` changes what it reports (identity, params, failsafe behaviour)."""

    def __init__(self, sysid, mav_type, cfg):
        self.sysid, self.type, self.cfg = sysid, mav_type, cfg
        self.mode, self.armed = cfg.get("start_mode", 0), False
        self.lat, self.lon, self.alt = cfg.get("start", (-35.3634, 149.1651))[0], cfg.get("start", (-35.3634, 149.1651))[1], 0.0
        self.queue, self.sent, self.i, self.lock = [], [], 0, threading.Lock()
        self.params = {"SIM_SPEEDUP": 1.0, "MAV_SYSID": float(cfg.get("mav_sysid", sysid)), "FS_GCS_ENABLE": 1.0,
                       **cfg.get("params", {})}
        self.waypoints_seen = 0
        self.moving_until = 0.0
        self.mav = types.SimpleNamespace(
            heartbeat_send=lambda *a: None,
            request_data_stream_send=lambda *a: None,
            command_long_send=self._command,
            param_request_read_send=self._param,
            set_position_target_global_int_send=self._target)

    # ------------------------------------------------------------------ outgoing (adapter -> autopilot)
    def _push(self, m):
        with self.lock:
            self.queue.append(m)

    def _command(self, target, comp, command, conf, *p):
        self.sent.append(("COMMAND", command, p))
        result = 0
        if command == 400:                                               # ARM / DISARM
            if p[0] == 1 and self.cfg.get("refuse_arm"):
                result = 4
            else:
                self.armed = p[0] == 1
        elif command == 176:                                             # DO_SET_MODE
            self.mode = int(p[1])
            if self.mode in (9, 6):                                      # LAND / RTL: touchdown, then disarm
                threading.Timer(0.2, self._touchdown).start()
                threading.Timer(0.5, self._disarm).start()
        elif command == 22:
            self.alt = p[6]
        elif command == 512:
            msg_id = int(p[0])
            if msg_id == 148:
                ids = self.cfg.get("board_ids", (0, 0, 0, 0))
                self._push(Msg("AUTOPILOT_VERSION", self.sysid, board_version=ids[0], vendor_id=ids[1],
                               product_id=ids[2], uid=ids[3]))
            elif msg_id == 242:
                self._push(Msg("HOME_POSITION", self.sysid, latitude=int(self.lat * 1e7),
                               longitude=int(self.lon * 1e7)))
        self._push(Msg("COMMAND_ACK", self.sysid, command=command, result=result))

    def _touchdown(self):
        self.alt = 0.0
        self.lat += self.cfg.get("land_drift_deg", 0.0)

    def _disarm(self):
        self.armed = False

    def _land_by_itself(self):
        self.alt, self.armed = 0.0, False

    def _param(self, target, comp, name, index):
        name = name.decode()
        if name in self.params:
            self._push(Msg("PARAM_VALUE", self.sysid, param_id=name, param_value=self.params[name]))

    def _target(self, t, target, comp, frame, mask, lat, lon, alt, *rest):
        self.sent.append(("TARGET", lat, lon, alt))
        if self.cfg.get("failsafe_on_target") is not None and self.mode == 4:
            self.mode = self.cfg["failsafe_on_target"]                   # the autopilot switches by itself
            self._push(Msg("STATUSTEXT", self.sysid, text="GCS Failsafe"))
            threading.Timer(0.5, self._land_by_itself).start()          # ... and lands and disarms on its own
            return
        if self.cfg.get("raise_on_target"):
            raise RuntimeError("socket closed")
        if (lat / 1e7, lon / 1e7) != (self.lat, self.lon):
            self.moving_until = time.monotonic() + 0.3              # reports cfg["vx"] while "moving"
        self.lat, self.lon, self.alt = lat / 1e7, lon / 1e7, alt

    # ------------------------------------------------------------------ incoming (autopilot -> adapter)
    def recv_match(self, blocking=True, timeout=0.5):
        time.sleep(0.002)
        with self.lock:
            if self.queue:
                return self.queue.pop(0)
        self.i += 1
        k = self.i % 7
        if k == 6:
            if self.cfg.get("no_landed_state"):
                return None
            return Msg("EXTENDED_SYS_STATE", self.sysid, landed_state=1 if self.alt <= 0.05 else 2)
        if k == 0:
            return Msg("HEARTBEAT", self.sysid, type=self.type, autopilot=3, custom_mode=self.mode,
                       base_mode=128 if self.armed else 0)
        if k == 1:
            return Msg("SYS_STATUS", self.sysid, onboard_control_sensors_health=0x10000000)
        if k == 2:
            return Msg("GLOBAL_POSITION_INT", self.sysid, lat=int(self.lat * 1e7), lon=int(self.lon * 1e7),
                       relative_alt=int(self.alt * 1000), vx=self.cfg.get("vx", 0) if time.monotonic() < self.moving_until else 0, vy=0)
        if k == 3:
            return Msg("GPS_RAW_INT", self.sysid, fix_type=6)
        if k == 4:
            return Msg("EKF_STATUS_REPORT", self.sysid, flags=0x10 | 0x8)
        return Msg("HEARTBEAT", self.sysid, comp=0, type=6, autopilot=8, custom_mode=0, base_mode=0)  # other comp

    def setup_logfile(self, path):
        self.logfile = open(path, "wb")              # like pymavlink: opened here, never closed by close()
        self.logfile.write(b"\xfd")

    def close(self):
        pass                                         # pymavlink's close() does not close the log file either


def install_fake(monkeypatch, cfgs: dict):
    """cfgs: {port: (sysid, mav_type, cfg)}. Returns the dict of created FakeAutopilot by port."""
    made = {}

    def mavlink_connection(url, **kw):
        port = int(url.rsplit(":", 1)[1])
        sysid, ty, cfg = cfgs[port]
        made[port] = FakeAutopilot(sysid, ty, cfg)
        return made[port]

    consts = types.SimpleNamespace(MAV_CMD_REQUEST_MESSAGE=512, MAVLINK_MSG_ID_AUTOPILOT_VERSION=148,
                                   MAVLINK_MSG_ID_HOME_POSITION=242, MAV_CMD_DO_SET_MODE=176,
                                   MAV_CMD_DO_CHANGE_SPEED=178, MAV_CMD_COMPONENT_ARM_DISARM=400,
                                   MAV_CMD_NAV_TAKEOFF=22, MAV_FRAME_GLOBAL_RELATIVE_ALT_INT=6)
    mavutil = types.SimpleNamespace(mavlink_connection=mavlink_connection, mavlink=consts)
    pkg = types.ModuleType("pymavlink")
    pkg.mavutil = mavutil
    monkeypatch.setitem(sys.modules, "pymavlink", pkg)
    return made


def run_one(monkeypatch, tmp_path, vid, plan, cfg, binding=None):
    from mission_control.execution.backends.mavlink_sitl import MavlinkSitlAdapter
    binding = binding or mv.BASELINE_FLEET[vid]
    port = int(binding["endpoint"].rsplit(":", 1)[1])
    made = install_fake(monkeypatch, {port: (cfg.pop("sysid", binding["sysid"]),
                                             cfg.pop("type", mv_type(binding)), cfg)})
    ad = MavlinkSitlAdapter(tmp_path, takeoff_timeout_s=3, prearm_timeout_s=3, param_timeout_s=1)
    ad.bind_context(vid, mission_id="SUP-test", execution_id="EXE-test")
    router = mv.Router(mv.BASELINE_FLEET)
    ad.open(vid, binding, "EXE-test")
    try:
        res = ad.execute(vid, binding, json.dumps(plan).encode(), router)
    finally:
        closed = ad.close(vid)
    res["_adapter"] = ad
    return res, made[port], closed, router


def mv_type(binding):
    return 10 if binding["vehicle_class"] == "ArduRover" else 2


@pytest.fixture(autouse=True)
def fast_waits(monkeypatch):
    # The fake moves instantly; shorten the adapter's fixed sleeps so a test takes ~1 s.
    import mission_control.execution.backends.mavlink_sitl as sa
    real_sleep = time.sleep
    monkeypatch.setattr(sa.time, "sleep", lambda s: real_sleep(min(s, 0.05)))


# ------------------------------------------------------------------------------------------------ admission
@pytest.mark.parametrize("cfg,match", [
    ({"board_ids": (0, 0x1209, 0x5740, 0)}, "not the bound SITL autopilot"),      # hardware-like identity
    ({"mav_sysid": 7}, "not the bound SITL autopilot"),                            # MAV_SYSID differs
    ({"type": 10}, "heartbeat type"),                                              # rover answering on a copter port
])
def test_admission_refuses_anything_but_the_bound_sitl_autopilot(monkeypatch, tmp_path, cfg, match):
    from mission_control.execution.backends.mavlink_sitl import AdapterRefused
    with pytest.raises(AdapterRefused, match=match):
        run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, cfg)


def test_admission_refuses_a_non_loopback_endpoint(monkeypatch, tmp_path):
    from mission_control.execution.backends.mavlink_sitl import AdapterRefused
    binding = {**mv.BASELINE_FLEET["drone_01"], "endpoint": "tcp:192.168.1.20:5760"}
    with pytest.raises(AdapterRefused, match="not a loopback"):
        run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {}, binding=binding)


def test_admission_refused_never_sends_a_command(monkeypatch, tmp_path):
    from mission_control.execution.backends.mavlink_sitl import AdapterRefused, MavlinkSitlAdapter
    made = install_fake(monkeypatch, {5760: (1, 2, {"mav_sysid": 2})})
    ad = MavlinkSitlAdapter(tmp_path, prearm_timeout_s=2)
    with pytest.raises(AdapterRefused):
        ad.open("drone_01", mv.BASELINE_FLEET["drone_01"], "EXE-x")
    assert [s for s in made[5760].sent if s[1] not in (511, 512)] == []      # only read/telemetry requests went out


# ------------------------------------------------------------------------------------------------ execution
def test_copter_plan_completes_from_observations(monkeypatch, tmp_path):
    res, ap, closed, router = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 3.0}})
    assert res["status"] == "COMPLETED", res["failure"]
    # the plan lands at home (its NAV_LAND coordinates): approach there first, then LAND
    assert [s["kind"] for s in res["steps"]] == ["TAKEOFF", "WAYPOINT", "LAND_APPROACH", "LAND"]
    assert res["steps"][-1]["landing_error_m"] < 1.0
    assert res["steps"][1]["speed_limit_mps"] == 3.0 and res["final_armed"] is False
    assert closed["released"] is True
    assert all(d["target_sysid"] == 1 for d in router.delivered) and router.refused == []


def test_landing_away_from_the_planned_point_is_not_completed(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN,
                      {"params": {"WP_SPD": 3.0}, "land_drift_deg": 0.0001})                # ~11 m off
    assert res["status"] == "FAILED" and res["failure"].startswith("LANDED_AWAY_FROM_PLAN")


def test_autopilot_speed_above_the_plan_is_refused_before_arming(monkeypatch, tmp_path):
    res, ap, _, _ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 10.0}})
    assert res["status"] == "FAILED" and res["failure"].startswith("AUTOPILOT_SPEED_ABOVE_PLAN")
    assert not any(s[0] == "COMMAND" and s[1] == 400 for s in ap.sent)      # ARM never sent


def test_unknown_autopilot_speed_is_refused(monkeypatch, tmp_path):
    res, ap, _, _ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {})   # no WP_SPD / WPNAV_SPEED answer
    assert res["failure"].startswith("AUTOPILOT_SPEED_ABOVE_PLAN")
    assert not any(s[0] == "COMMAND" and s[1] == 400 for s in ap.sent)


def test_rover_speed_limit_uses_wp_speed(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "rover_01", ROVER_PLAN,
                      {"params": {"WP_SPEED": 0.5, "CRUISE_SPEED": 3.0}, "start": (-35.3633, 149.1652)})
    assert res["status"] == "COMPLETED", res["failure"]
    assert res["steps"][-1] == {"step": "end", "kind": "HOLD+DISARM", "stopped": True, "disarmed": True}


def test_measured_speed_above_the_limit_fails_the_vehicle(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "rover_01", ROVER_PLAN,
                      {"params": {"WP_SPEED": 0.5, "CRUISE_SPEED": 3.0}, "start": (-35.3633, 149.1652), "vx": 150})   # 1.5 m/s
    assert res["status"] == "FAILED" and res["failure"].startswith("SPEED_LIMIT_EXCEEDED")
    assert res["recovery"]["action"] == "HOLD+DISARM"


def test_autopilot_failsafe_is_reported_and_never_overridden(monkeypatch, tmp_path):
    res, ap, _, _ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN,
                            {"params": {"WP_SPD": 3.0}, "failsafe_on_target": 6})          # RTL by itself
    assert res["status"] == "FAILED" and res["failure"].startswith("AUTOPILOT_LEFT_GUIDED: mode 6")
    assert res["recovery"]["action"] == "NONE_AUTOPILOT_FAILSAFE_ACTIVE"
    after = ap.sent[[i for i, s in enumerate(ap.sent) if s[0] == "TARGET"][-1] + 1:]
    assert not any(s[0] == "COMMAND" and s[1] in (176, 400) for s in after)  # no mode change, no disarm sent


def test_unexpected_adapter_error_still_recovers_the_vehicle(monkeypatch, tmp_path):
    res, ap, _, _ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN,
                            {"params": {"WP_SPD": 3.0}, "raise_on_target": True})
    assert res["status"] == "FAILED" and res["failure"].startswith("ADAPTER_ERROR: RuntimeError")
    assert res["recovery"]["action"] == "LAND"
    assert any(s[0] == "COMMAND" and s[1] == 176 and s[2][1] == 9 for s in ap.sent)     # DO_SET_MODE LAND


def test_arm_refusal_is_retried_three_times_then_fails(monkeypatch, tmp_path):
    res, ap, _, _ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN,
                            {"params": {"WP_SPD": 3.0}, "refuse_arm": True})
    assert res["failure"].startswith("ARM refused by the autopilot 3 times")
    assert sum(1 for s in ap.sent if s[0] == "COMMAND" and s[1] == 400 and s[2][0] == 1) == 3


def test_trace_ignores_samples_before_the_gps_fix(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 3.0}, "start": (0.0, 0.0)})
    # starting at (0, 0) means "no position": the fake never reports a real fix before the first target
    assert res["path_m"] < 1e5


# ------------------------------------------------------------------------------------------------ CLI guards
def test_cli_refuses_outside_an_isolated_namespace(monkeypatch, tmp_path, capsys):
    from mission_control.interfaces.cli import sitl_run
    (tmp_path / "manifest.json").write_text(json.dumps({"mission_id": "SUP-x", "vehicles": []}))
    monkeypatch.setattr(sitl_run, "network_isolated", lambda: (False, ["eth0", "lo"]))
    assert sitl_run.main(["--mission", str(tmp_path), "--out", str(tmp_path), "--operator", "op",
                          "--approve", "APPROVE SITL SUP-x", "--execution-id", "EXE-000000000001"]) == 3
    assert "REFUSED" in capsys.readouterr().out


def test_cli_refuses_an_approval_for_another_mission(monkeypatch, tmp_path, capsys):
    from mission_control.interfaces.cli import sitl_run
    (tmp_path / "manifest.json").write_text(json.dumps({"mission_id": "SUP-x", "vehicles": []}))
    monkeypatch.setattr(sitl_run, "network_isolated", lambda: (True, ["lo"]))
    assert sitl_run.main(["--mission", str(tmp_path), "--out", str(tmp_path), "--operator", "op",
                          "--approve", "APPROVE SITL SUP-other", "--execution-id", "EXE-000000000001"]) == 3
    assert "does not name this mission" in capsys.readouterr().out


def test_gcs_silence_hook_only_stops_the_heartbeat_at_its_step():
    from mission_control.interfaces.cli.sitl_run import gcs_silence_hook
    logged = []
    v = types.SimpleNamespace(send_heartbeat=True, log=lambda kind, **kw: logged.append((kind, kw)))
    hook = gcs_silence_hook(2)
    hook(v, 0)
    assert v.send_heartbeat is True
    hook(v, 1)
    assert v.send_heartbeat is False and logged == [("FAULT_INJECTED", {"fault": "GCS_HEARTBEAT_SILENCE", "step": 2})]


# ------------------------------------------------------------------------------------- completion contract
def _verdict(res, plan):
    from mission_control.execution.completion import assess_copter_execution
    return assess_copter_execution(json.dumps(plan).encode(), res, mission_id="SUP-test", vehicle_id="drone_01",
                                   execution_id="EXE-test", data_kind="REAL_SITL",
                                   evidence_root=res["_adapter"].evidence_root)


def test_close_reports_the_hashes_of_the_vehicle_telemetry(monkeypatch, tmp_path):
    import hashlib
    res, ap, closed, _ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 2.7}})
    ev = closed["evidence_sha256"]
    assert set(ev) == {"drone_01.tlog", "drone_01.events.jsonl", "drone_01.completion.json"}
    assert ev["drone_01.completion.json"] == res["completion_report"]["sha256"]
    for name, digest in ev.items():
        assert hashlib.sha256((tmp_path / "EXE-test" / name).read_bytes()).hexdigest() == digest
    assert ap.logfile.closed                         # the tlog is final when its hash is taken


def test_copter_completion_report_satisfies_the_observation_contract(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 2.7}})
    assert res["status"] == "COMPLETED"
    verdict = _verdict(res, COPTER_PLAN)
    assert verdict["status"] == "CONFIRMED_OBSERVATIONS", verdict["errors"]
    report = json.loads((tmp_path / res["completion_report"]["path"]).read_text())
    assert report["data_kind"] == "REAL_SITL" and report["final_state"]["mode"] == "LAND"


def test_without_the_autopilot_landed_state_completion_is_not_confirmed(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 2.7},
                                                                         "no_landed_state": True})
    verdict = _verdict(res, COPTER_PLAN)
    assert verdict["status"] == "NOT_CONFIRMED" and "FINAL_LANDED_NOT_CONFIRMED" in verdict["errors"]


def test_a_copter_left_in_land_by_an_earlier_flight_completes_this_one(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 2.7}, "start_mode": 9})
    assert res["status"] == "COMPLETED"
    assert _verdict(res, COPTER_PLAN)["status"] == "CONFIRMED_OBSERVATIONS"


def test_a_terminal_mode_only_before_arming_is_not_the_end_of_the_route():
    from mission_control.execution.completion import assess_observations
    contract = {"mission_id": "M", "vehicle_id": "drone_01", "execution_id": "E", "plan_sha256": "h",
                "terminal_modes": ["LAND", "RTL"], "waypoint_count": 1}
    events = [{"t_s": 0.0, "kind": "MODE", "mode": "LAND"}, {"t_s": 0.1, "kind": "LANDED", "on_ground": True},
              {"t_s": 0.2, "kind": "ARMED", "armed": False}, {"t_s": 1.0, "kind": "ARMED", "armed": True},
              {"t_s": 5.0, "kind": "WAYPOINTS_REACHED", "all_reached": True, "count": 1}]
    report = {"schema": "tfg.copter-completion-evidence/1", "data_kind": "REAL_SITL", "mission_id": "M",
              "vehicle_id": "drone_01", "execution_id": "E", "plan_sha256": "h", "events": events,
              "final_state": {"t_s": 6.0, "on_ground": True, "armed": False, "mode": "LAND"}}
    verdict = assess_observations(contract, report)
    assert verdict["status"] == "NOT_CONFIRMED" and "TERMINAL_MODE_NOT_OBSERVED" in verdict["errors"]


def test_a_modified_completion_report_is_rejected(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 2.7}})
    path = tmp_path / res["completion_report"]["path"]
    path.write_text(path.read_text().replace('"LAND"', '"RTL"'))
    assert _verdict(res, COPTER_PLAN)["errors"] == ["COMPLETION_REPORT_UNAVAILABLE_OR_MODIFIED"]


# ------------------------------------------------------------------------------------- speed contract
def test_speed_is_commanded_below_the_limit_and_compliance_is_absolute(monkeypatch, tmp_path):
    res, ap, *_ = run_one(monkeypatch, tmp_path, "drone_01", COPTER_PLAN, {"params": {"WP_SPD": 2.7}})
    speed_cmd = [p for kind, c, p in [s for s in ap.sent if s[0] == "COMMAND"] if c == 178]
    assert speed_cmd and speed_cmd[0][1] == 2.7                      # 90 % of the plan's 3.0 m/s
    assert res["speed_compliance"] == "WITHIN_LIMIT"
    assert all(s["within_absolute_limit"] for s in res["steps"] if s["kind"] in ("WAYPOINT", "LAND_APPROACH"))


def test_a_small_overshoot_is_reported_as_exceeding_the_limit(monkeypatch, tmp_path):
    res, *_ = run_one(monkeypatch, tmp_path, "rover_01", ROVER_PLAN,
                      {"params": {"WP_SPEED": 0.45, "CRUISE_SPEED": 3.0}, "start": (-35.3633, 149.1652), "vx": 55})
    assert res["status"] == "COMPLETED"                              # 0.55 m/s: inside the 20 % + 0.2 tolerance
    assert res["speed_compliance"] == "EXCEEDED_WITHIN_TOLERANCE"   # ... but never reported as within 0.5 m/s
    assert res["steps"][0]["within_absolute_limit"] is False


# ------------------------------------------------------------------------------------- read-only pre-admission
def test_preadmission_is_read_only_and_reused_by_open(monkeypatch, tmp_path):
    from mission_control.execution.backends.mavlink_sitl import MavlinkSitlAdapter
    made = install_fake(monkeypatch, {5780: (3, 10, {"params": {"WP_SPEED": 0.45}})})
    ad = MavlinkSitlAdapter(tmp_path, prearm_timeout_s=3)
    ad.preadmit("rover_01", mv.BASELINE_FLEET["rover_01"], "EXE-pre")
    out = ad.open("rover_01", mv.BASELINE_FLEET["rover_01"], "EXE-pre")
    assert out["preadmitted"] is True
    assert {s[1] for s in made[5780].sent if s[0] == "COMMAND"} <= {511, 512}    # only read/telemetry requests
    assert not made[5780].armed
    assert ad.close("rover_01")["released"] is True


def test_preadmission_is_refused_for_an_armed_vehicle(monkeypatch, tmp_path):
    from mission_control.execution.backends.mavlink_sitl import AdapterRefused, MavlinkSitlAdapter
    made = install_fake(monkeypatch, {5780: (3, 10, {})})
    ad = MavlinkSitlAdapter(tmp_path, prearm_timeout_s=3)
    real = FakeAutopilot.__init__

    def armed_init(self, *a, **k):
        real(self, *a, **k)
        self.armed = True
    monkeypatch.setattr(FakeAutopilot, "__init__", armed_init)
    ad.preadmit("rover_01", mv.BASELINE_FLEET["rover_01"], "EXE-pre")
    with pytest.raises(AdapterRefused, match="already armed"):
        ad.open("rover_01", mv.BASELINE_FLEET["rover_01"], "EXE-pre")


def test_accreditation_reports_the_visible_interfaces(monkeypatch, tmp_path):
    from mission_control.execution.backends.mavlink_sitl import MavlinkSitlAdapter
    install_fake(monkeypatch, {})
    proof = MavlinkSitlAdapter(tmp_path).accreditation()
    assert proof["backend"] == "ARDUPILOT_SITL" and isinstance(proof["network_interfaces"], list)


# ------------------------------------------------------------------------------------------------ simulated clock
class SlowClockAutopilot(FakeAutopilot):
    """Reports its boot time running at ``rtf`` times real time, as a simulator slower than real time does."""

    def __init__(self, *a, rtf=0.25):
        super().__init__(*a)
        self.rtf, self.started = rtf, time.monotonic()

    def recv_match(self, blocking=True, timeout=0.5):
        m = super().recv_match(blocking, timeout)
        if m is not None and m.get_type() == "GLOBAL_POSITION_INT":
            m.time_boot_ms = int((time.monotonic() - self.started) * 1000 * self.rtf)
        return m


def _vehicle(monkeypatch, tmp_path, autopilot, **clock):
    from mission_control.execution.backends import mavlink_sitl as sa
    pkg = types.ModuleType("pymavlink")
    pkg.mavutil = types.SimpleNamespace(mavlink_connection=lambda url, **kw: autopilot, mavlink=None)
    monkeypatch.setitem(sys.modules, "pymavlink", pkg)
    v = sa._Vehicle("drone_01", mv.BASELINE_FLEET["drone_01"], tmp_path, pkg.mavutil, **clock)
    assert v.wait(lambda: v.hb is not None, 2)
    return v


def test_autopilot_clock_counts_simulated_seconds(monkeypatch, tmp_path):
    v = _vehicle(monkeypatch, tmp_path, SlowClockAutopilot(1, 2, {}, rtf=0.25), clock="autopilot", min_rtf=0.03)
    try:
        assert v.wait(lambda: v.boot_s is not None, 2)
        t0 = time.monotonic()
        assert v.wait(lambda: False, 0.3, 0.02) is False
        assert time.monotonic() - t0 >= 1.0           # 0.3 simulated seconds at a quarter of real time
    finally:
        v.close()


def test_autopilot_clock_wait_still_ends_if_the_simulation_stalls(monkeypatch, tmp_path):
    v = _vehicle(monkeypatch, tmp_path, FakeAutopilot(1, 2, {}), clock="autopilot", min_rtf=0.5)
    try:
        t0 = time.monotonic()
        assert v.wait(lambda: False, 0.2, 0.02) is False     # no autopilot time at all: wall bound 0.2 / 0.5
        assert 0.35 <= time.monotonic() - t0 < 2.0
    finally:
        v.close()


def test_wall_clock_vehicle_keeps_real_time(monkeypatch, tmp_path):
    v = _vehicle(monkeypatch, tmp_path, SlowClockAutopilot(1, 2, {}, rtf=0.25))
    try:
        t0 = time.monotonic()
        assert v.wait(lambda: False, 0.3, 0.02) is False
        assert time.monotonic() - t0 < 0.8
    finally:
        v.close()


def test_unknown_clock_is_refused(tmp_path):
    from mission_control.execution.backends.mavlink_sitl import MavlinkSitlAdapter
    with pytest.raises(ValueError):
        MavlinkSitlAdapter(tmp_path, clock="gazebo")
    with pytest.raises(ValueError):
        MavlinkSitlAdapter(tmp_path, clock="autopilot", min_rtf=0)


def test_copter_plan_completes_on_the_autopilot_clock(monkeypatch, tmp_path):
    from mission_control.execution.backends.mavlink_sitl import MavlinkSitlAdapter
    binding = mv.BASELINE_FLEET["drone_01"]
    made = {}

    def connect(url, **kw):
        made["ap"] = SlowClockAutopilot(1, 2, {"params": {"WP_SPD": 3.0}}, rtf=0.5)
        return made["ap"]
    install_fake(monkeypatch, {})
    sys.modules["pymavlink"].mavutil.mavlink_connection = connect
    ad = MavlinkSitlAdapter(tmp_path, takeoff_timeout_s=3, prearm_timeout_s=3, param_timeout_s=1,
                            clock="autopilot", min_rtf=0.1)
    assert ad.accreditation()["clock"] == "autopilot" and ad.wall_time_scale == 10.0
    ad.bind_context("drone_01", mission_id="SUP-test", execution_id="EXE-test")
    ad.open("drone_01", binding, "EXE-test")
    try:
        res = ad.execute("drone_01", binding, json.dumps(COPTER_PLAN).encode(), mv.Router(mv.BASELINE_FLEET))
    finally:
        ad.close("drone_01")
    assert res["status"] == "COMPLETED", res["failure"]
