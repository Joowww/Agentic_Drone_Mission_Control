"""Mission parameters of an already running SITL autopilot, written over MAVLink and read back.

The native SITL launcher (tools/multivehicle_sitl/start_sitl.sh) writes these values into each autopilot's defaults
file before boot. A simulator that launches its own autopilots (Gazebo) gets the same values here, before the
coordinator's admission:

    copter  WP_SPD       = SPEED_SETPOINT_FRACTION x the plan's speed limit (m/s, ArduPilot >= 4.7)
    rover   WP_SPEED     = same, m/s
    both    FS_GCS_ENABLE = 1 (the autopilot's own failsafe when the ground station stops talking)

Each value is confirmed by the autopilot's PARAM_VALUE; anything else refuses the vehicle. The adapter re-reads the
speed before arming and refuses the vehicle if it is above the plan, so a value written here can never raise it.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from mission_control.execution.backends.mavlink_sitl import GCS_COMPID, GCS_SYSID, SPEED_SETPOINT_FRACTION, AdapterRefused


def plan_speed_limit(plan: dict) -> float:
    """Effective speed limit of a QGC .plan: the last DO_CHANGE_SPEED (178) item, otherwise cruiseSpeed."""
    mission = plan["mission"]
    speed = float(mission.get("cruiseSpeed") or 1.0)
    for item in mission["items"]:
        if item.get("command") == 178 and item["params"][1] and item["params"][1] > 0:
            speed = float(item["params"][1])
    return speed


def mission_parameters(mission_dir: Path, fleet: dict) -> dict[str, dict[str, float]]:
    """{vehicle_id: {parameter: value}} for every vehicle of the mission."""
    manifest = json.loads((Path(mission_dir) / "manifest.json").read_bytes())
    out = {}
    for v in manifest["vehicles"]:
        vid = v["vehicle_id"]
        plan = json.loads((Path(mission_dir) / v["plan"]["path"]).read_bytes())
        setpoint = round(plan_speed_limit(plan) * SPEED_SETPOINT_FRACTION, 3)
        speed_name = "WP_SPEED" if fleet[vid]["vehicle_class"] == "ArduRover" else "WP_SPD"
        out[vid] = {speed_name: setpoint, "FS_GCS_ENABLE": 1.0}
    return out


def write_parameters(binding: dict, values: dict[str, float], *, timeout_s: float = 60.0) -> dict[str, float]:
    """Set each parameter and wait for the autopilot to report it back. Returns the confirmed values."""
    os.environ.setdefault("MAVLINK20", "1")
    from pymavlink import mavutil
    port = binding["endpoint"].removeprefix("tcp:")
    if not port.isdigit():
        raise AdapterRefused(f"endpoint {binding['endpoint']} is not a loopback TCP port")
    mav = mavutil.mavlink_connection(f"tcp:127.0.0.1:{port}", source_system=GCS_SYSID, source_component=GCS_COMPID,
                                     autoreconnect=False)
    try:
        if mav.wait_heartbeat(timeout=timeout_s) is None or mav.target_system != binding["sysid"]:
            raise AdapterRefused(f"no heartbeat from SYSID {binding['sysid']} on {binding['endpoint']}")
        confirmed, end, last = {}, time.monotonic() + timeout_s, 0.0
        while len(confirmed) < len(values) and time.monotonic() < end:
            if time.monotonic() - last > 3.0:
                for name, value in values.items():
                    if name not in confirmed:
                        mav.mav.param_set_send(binding["sysid"], 1, name.encode(), float(value),
                                               mavutil.mavlink.MAV_PARAM_TYPE_REAL32)
                last = time.monotonic()
            m = mav.recv_match(type="PARAM_VALUE", blocking=True, timeout=1.0)
            if m is None or m.get_srcSystem() != binding["sysid"]:
                continue
            name = m.param_id.rstrip("\x00")
            if name in values and abs(m.param_value - values[name]) < 1e-3:
                confirmed[name] = round(m.param_value, 3)
        missing = sorted(set(values) - set(confirmed))
        if missing:
            raise AdapterRefused(f"SYSID {binding['sysid']}: parameters not confirmed {missing}")
        return confirmed
    finally:
        mav.close()
