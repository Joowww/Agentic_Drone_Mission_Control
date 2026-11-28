"""Observation-based admission of one vehicle to an operational (REAL_SITL) execution.

The REAL_SITL adapter builds this record from its LIVE MAVLink link during admission and refuses the vehicle unless
``check`` returns []. The same check is what any offline preparation must pass before calling an execution
"admitted": without a live record (no SITL running), with a replayed or historical record, or with a stale one, the
answer is a refusal, never an assumption.

Required, all observed on the bound link of this process:
  identity     heartbeat from the bound SYSID, MAV_TYPE of the vehicle class, ArduPilot autopilot (3), MAV_SYSID param
  provenance   SITL: AUTOPILOT_VERSION board/vendor/product/uid all zero and SIM_SPEEDUP present; data_kind REAL_SITL
  state        disarmed; pre-arm healthy; GPS fix >= 3D; HOME_POSITION known; EKF horizontal position valid
  safety       FS_GCS_ENABLE read (reported as observed, never changed by the supervisor)
  currency     last heartbeat younger than MAX_HEARTBEAT_AGE_S on this process' monotonic clock, same execution ID
"""
from __future__ import annotations

SCHEMA = "tfg.multiagent.admission-observation/1"
LIVE_SOURCE = "LIVE_MAVLINK_BOUND_LINK"
MAX_HEARTBEAT_AGE_S = 3.0
MAV_TYPE = {"ArduCopter": 2, "ArduRover": 10}


def observation(vehicle_id: str, binding: dict, vehicle, *, execution_id: str, observed_monotonic: float) -> dict:
    """Build the record from a live adapter vehicle (sitl_mavlink_adapter._Vehicle). Read-only."""
    version = vehicle.version
    ids = [version.board_version, version.vendor_id, version.product_id, version.uid] if version is not None else None
    params = vehicle.params
    ekf = vehicle.ekf_flags
    return {"schema": SCHEMA, "source": LIVE_SOURCE, "data_kind": "REAL_SITL", "vehicle_id": vehicle_id,
            "execution_id": execution_id, "binding_sysid": binding["sysid"], "vehicle_class": binding["vehicle_class"],
            "heartbeat_sysid": vehicle.hb.get_srcSystem() if vehicle.hb is not None else None,
            "mav_type": vehicle.hb.type if vehicle.hb is not None else None,
            "autopilot": vehicle.hb.autopilot if vehicle.hb is not None else None,
            "param_sysid": params.get("MAV_SYSID", params.get("SYSID_THISMAV")),
            "board_ids": ids, "sim_speedup": params.get("SIM_SPEEDUP"), "fs_gcs_enable": params.get("FS_GCS_ENABLE"),
            "armed": vehicle.armed() if vehicle.hb is not None else None,
            "prearm_healthy": bool(vehicle.sys_status is not None
                                   and vehicle.sys_status.onboard_control_sensors_health & 0x10000000),
            "gps_fix": vehicle.gps_fix, "home_known": vehicle.home is not None,
            "ekf_position_ok": ekf is not None and bool(ekf & 0x10) and not (ekf & 0x400),
            "last_heartbeat_monotonic": vehicle.last_hb, "observed_monotonic": observed_monotonic}


def check(obs, *, vehicle_id: str, binding: dict, execution_id: str, now_monotonic: float) -> list[str]:
    """[] only for a live, current, bound, disarmed, ready SITL vehicle observed in this execution."""
    if not isinstance(obs, dict) or obs.get("schema") != SCHEMA:
        return ["NO_ADMISSION_OBSERVATION"]
    reasons = []
    if obs.get("source") != LIVE_SOURCE or obs.get("data_kind") != "REAL_SITL":
        reasons.append(f"NOT_A_LIVE_OBSERVATION: {obs.get('source')}/{obs.get('data_kind')}")
    if obs.get("vehicle_id") != vehicle_id or obs.get("execution_id") != execution_id:
        reasons.append("OBSERVATION_BELONGS_TO_ANOTHER_VEHICLE_OR_EXECUTION")
    if not (obs.get("binding_sysid") == obs.get("heartbeat_sysid") == binding["sysid"]
            and obs.get("param_sysid") is not None and int(obs["param_sysid"]) == binding["sysid"]):
        reasons.append("SYSID_MISMATCH")
    if obs.get("vehicle_class") != binding["vehicle_class"] or obs.get("mav_type") != MAV_TYPE.get(binding["vehicle_class"]) \
            or obs.get("autopilot") != 3:
        reasons.append("VEHICLE_TYPE_MISMATCH")
    if obs.get("board_ids") != [0, 0, 0, 0] or obs.get("sim_speedup") is None:
        reasons.append("NOT_SITL_PROVENANCE")
    if obs.get("armed") is not False:
        reasons.append("NOT_DISARMED")
    if not (obs.get("prearm_healthy") and (obs.get("gps_fix") or 0) >= 3 and obs.get("home_known")
            and obs.get("ekf_position_ok")):
        reasons.append("NOT_READY: pre-arm / GPS / home / EKF")
    if obs.get("fs_gcs_enable") is None:
        reasons.append("FAILSAFE_STATE_UNKNOWN: FS_GCS_ENABLE not read")
    hb, seen = obs.get("last_heartbeat_monotonic"), obs.get("observed_monotonic")
    if not isinstance(hb, (int, float)) or not isinstance(seen, (int, float)) or not 0 <= now_monotonic - hb <= MAX_HEARTBEAT_AGE_S \
            or not 0 <= now_monotonic - seen <= MAX_HEARTBEAT_AGE_S:
        reasons.append("STALE_OR_FOREIGN_CLOCK_OBSERVATION")
    return reasons


def from_recorded_event(event: dict, *, vehicle_id: str, execution_id: str) -> dict:
    """What a replay can offer: the ADMITTED line of a recorded events.jsonl. Kept as RECORDED so it can never pass."""
    return {"schema": SCHEMA, "source": "RECORDED_EVENTS_JSONL", "data_kind": "RECORDED_SITL", "vehicle_id": vehicle_id,
            "execution_id": execution_id, "binding_sysid": event.get("sysid"), "heartbeat_sysid": event.get("sysid"),
            "param_sysid": event.get("sysid"), "board_ids": event.get("board"), "sim_speedup": event.get("sim_speedup"),
            "fs_gcs_enable": event.get("fs_gcs_enable"), "gps_fix": event.get("gps_fix"), "home_known": bool(event.get("home")),
            "recorded_t": event.get("t")}
