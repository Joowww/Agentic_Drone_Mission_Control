"""REAL_SITL adapter: executes a supervisor .plan on an ArduPilot SITL autopilot over MAVLink (pymavlink).

Same interface as multi_vehicle.DeterministicSimAdapter (open / execute / close), so the coordinator, approvals,
router and dependency rules are unchanged. Every claim in the result comes from the autopilot's own messages.

Safety (refused before any command, see ``open``):
  * the endpoint must be a loopback TCP port (the SITL runs in an isolated container, --network none);
  * the heartbeat must come from the bound SYSID with the expected vehicle type (copter 2, ground rover 10);
  * SITL provenance from the link: AUTOPILOT_VERSION board/vendor/product/uid = 0, SIM_SPEEDUP parameter present,
    MAV_SYSID (SYSID_THISMAV before ArduPilot 4.7) equal to the binding;
  * the autopilot's own pre-arm check (SYS_STATUS) must be healthy. Nothing is ever forced or bypassed.
Every command goes through ``Router.send`` (target SYSID check) and is addressed to the bound SYSID.

Completion is declared only from observations: each waypoint reached within the tolerance and within the plan's
speed limit, and for a copter the landing at the plan's landing point and DISARM observed; for a rover the stop, HOLD
and DISARM observed. An autopilot failsafe (RTL/LAND/HOLD by itself) is reported and never overridden.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import threading
import time

COPTER_MODES = {"STABILIZE": 0, "GUIDED": 4, "LOITER": 5, "RTL": 6, "LAND": 9, "BRAKE": 17, "SMART_RTL": 21}
ROVER_MODES = {"MANUAL": 0, "HOLD": 4, "AUTO": 10, "RTL": 11, "SMART_RTL": 12, "GUIDED": 15}
# Modes an autopilot failsafe switches to by itself. The supervisor never overrides them.
COPTER_FAILSAFE_MODES = {6, 9, 21}
ROVER_FAILSAFE_MODES = {4, 11, 12}
MAV_TYPE = {"ArduCopter": 2, "ArduRover": 10}
PREARM_BIT = 0x10000000
GCS_SYSID, GCS_COMPID = 255, 190


class AdapterRefused(PermissionError):
    pass


def _dist(lat1, lon1, lat2, lon2):
    return math.hypot((lat2 - lat1) * 111319.5, (lon2 - lon1) * 111319.5 * math.cos(math.radians(lat1)))


class _Vehicle:
    """One MAVLink connection, its reader thread, its GCS heartbeat thread and its observation log."""

    def __init__(self, vid, binding, out_dir: Path, mavutil):
        host_port = binding["endpoint"].split(":", 1)[1] if binding["endpoint"].startswith("tcp:") else None
        host, port = (("127.0.0.1", host_port) if host_port and ":" not in host_port else host_port.rsplit(":", 1)) \
            if host_port else (None, None)
        if host not in ("127.0.0.1", "localhost") or port is None:
            raise AdapterRefused(f"{vid}: endpoint {binding['endpoint']} is not a loopback TCP port")
        self.vid, self.binding, self.mavutil = vid, binding, mavutil
        self.mav = mavutil.mavlink_connection(f"tcp:127.0.0.1:{port}", source_system=GCS_SYSID,
                                              source_component=GCS_COMPID, autoreconnect=False)
        out_dir.mkdir(parents=True, exist_ok=True)
        self.mav.setup_logfile(str(out_dir / f"{vid}.tlog"))
        self.events = open(out_dir / f"{vid}.events.jsonl", "w")
        self.lock = threading.Lock()
        self.t0 = time.monotonic()
        self.hb = None
        self.last_hb = 0.0
        self.sys_status = None
        self.pos = None
        self.trace = []
        self.acks = []
        self.params = {}
        self.version = None
        self.home = None
        self.gps_fix = None
        self.ekf_flags = None
        self.texts = []
        self.modes = []
        self.running = True
        self.send_heartbeat = True
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.beater = threading.Thread(target=self._beat, daemon=True)
        self.beater.start()

    def log(self, kind, **data):
        rec = {"t": round(time.monotonic() - self.t0, 3), "vehicle_id": self.vid, "event": kind, **data}
        with self.lock:
            self.events.write(json.dumps(rec, default=str) + "\n")
            self.events.flush()
        return rec

    def _read(self):
        sysid = self.binding["sysid"]
        while self.running:
            try:
                m = self.mav.recv_match(blocking=True, timeout=0.5)
            except Exception as exc:
                self.log("READ_ERROR", error=str(exc))
                break
            if m is None or m.get_srcSystem() != sysid:
                continue
            ty = m.get_type()
            now = time.monotonic()
            if ty == "HEARTBEAT" and m.get_srcComponent() == 1:
                prev = self.hb
                self.hb, self.last_hb = m, now
                if prev is None or prev.custom_mode != m.custom_mode or (prev.base_mode & 128) != (m.base_mode & 128):
                    self.modes.append(self.log("MODE", custom_mode=m.custom_mode, armed=bool(m.base_mode & 128)))
            elif ty == "SYS_STATUS":
                self.sys_status = m
            elif ty == "GLOBAL_POSITION_INT":
                self.pos = m
                if m.lat == 0 and m.lon == 0:
                    continue        # no position yet (before the GPS fix): not a sample of the route
                self.trace.append({"t": round(now - self.t0, 3), "lat": m.lat / 1e7, "lon": m.lon / 1e7,
                                   "alt": m.relative_alt / 1000.0, "speed": math.hypot(m.vx, m.vy) / 100.0,
                                   "mode": self.hb.custom_mode if self.hb else None,
                                   "armed": bool(self.hb.base_mode & 128) if self.hb else None})
            elif ty == "COMMAND_ACK":
                self.acks.append(self.log("ACK", command=m.command, result=m.result))
            elif ty == "PARAM_VALUE":
                self.params[m.param_id.rstrip("\x00") if isinstance(m.param_id, str) else m.param_id] = m.param_value
            elif ty == "AUTOPILOT_VERSION":
                self.version = m
            elif ty == "EKF_STATUS_REPORT":
                self.ekf_flags = m.flags
            elif ty == "HOME_POSITION":
                self.home = m
            elif ty == "GPS_RAW_INT":
                self.gps_fix = m.fix_type
            elif ty == "STATUSTEXT":
                self.texts.append(self.log("STATUSTEXT", text=m.text))

    def _beat(self):
        n = 0
        while self.running:
            try:
                if self.send_heartbeat:
                    self.mav.mav.heartbeat_send(6, 8, 0, 0, 4)   # MAV_TYPE_GCS, MAV_AUTOPILOT_INVALID
                if n % 5 == 0:
                    # read-only telemetry request (all streams, 5 Hz): with no other GCS nothing is streamed otherwise
                    self.mav.mav.request_data_stream_send(self.binding["sysid"], 1, 0, 5, 1)
            except Exception:
                pass
            n += 1
            time.sleep(1.0)

    # ------------------------------------------------------------------ helpers
    def wait(self, pred, timeout, period=0.1):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred():
                return True
            if time.monotonic() - self.last_hb > 3.0 and self.last_hb:
                raise AdapterRefused(f"{self.vid}: LINK_LOST (no heartbeat for 3 s)")
            time.sleep(period)
        return False

    def armed(self):
        return bool(self.hb and self.hb.base_mode & 128)

    def mode(self):
        return self.hb.custom_mode if self.hb else None

    def command(self, router, command, *params, label=""):
        params = list(params) + [0] * (7 - len(params))
        router.send(self.vid, {"target_sysid": self.binding["sysid"], "command": label or str(command), "params": params})
        sent = time.monotonic()
        n_before = len(self.acks)
        self.mav.mav.command_long_send(self.binding["sysid"], 1, command, 0, *params)
        self.log("COMMAND", command=command, label=label, params=params)
        ok = self.wait(lambda: any(a["command"] == command for a in self.acks[n_before:]), 5)
        ack = next((a for a in self.acks[n_before:] if a["command"] == command), None)
        latency = round(ack["t"] - (sent - self.t0), 3) if ack else None
        return ok and ack["result"] == 0, ack, latency

    def close(self):
        self.running = False
        try:
            self.reader.join(timeout=2)
            self.beater.join(timeout=2)
            self.mav.close()
        finally:
            self.events.close()


# Measured horizontal speed may exceed the commanded limit briefly (controller overshoot, GPS noise): tolerated up to
# 20 % + 0.2 m/s. Anything above fails the vehicle with SPEED_LIMIT_EXCEEDED.
SPEED_MARGIN, SPEED_SLACK_MPS = 1.2, 0.2


class MavlinkSitlAdapter:
    data_kind = "REAL_SITL"

    def __init__(self, out_dir: Path, *, takeoff_timeout_s=40, arrival_m=(1.0, 0.6), prearm_timeout_s=120,
                 param_timeout_s=10, landing_tolerance_m=2.0, hooks: dict | None = None):
        os.environ.setdefault("MAVLINK20", "1")   # ArduPilot speaks MAVLink 2 (AUTOPILOT_VERSION, extensions)
        from pymavlink import mavutil
        self.mavutil, self.out_dir = mavutil, Path(out_dir)
        self.takeoff_timeout_s, self.prearm_timeout_s = takeoff_timeout_s, prearm_timeout_s
        self.param_timeout_s, self.landing_tolerance_m = param_timeout_s, landing_tolerance_m
        self.arrival_copter_m, self.arrival_rover_m = arrival_m
        self.vehicles: dict[str, _Vehicle] = {}
        self.hooks = dict(hooks or {})   # {vehicle_id: callable(vehicle, step_index)} test-only fault injection

    # ------------------------------------------------------------------ open
    def open(self, vid, binding, execution_id):
        v = _Vehicle(vid, binding, self.out_dir / execution_id, self.mavutil)
        self.vehicles[vid] = v
        try:
            if not v.wait(lambda: v.hb is not None, 20):
                raise AdapterRefused(f"{vid}: no heartbeat from SYSID {binding['sysid']}")
            expected = MAV_TYPE[binding["vehicle_class"]]
            if v.hb.type != expected or v.hb.autopilot != 3:
                raise AdapterRefused(f"{vid}: heartbeat type {v.hb.type}/autopilot {v.hb.autopilot}, expected {expected}/3")
            mav = self.mavutil.mavlink
            last_request = [0.0]

            def provenance_ready():
                # read-only requests, repeated every 2 s (an autopilot that is still booting ignores early ones)
                if time.monotonic() - last_request[0] > 2.0:
                    if v.version is None:
                        v.mav.mav.command_long_send(binding["sysid"], 1, mav.MAV_CMD_REQUEST_MESSAGE, 0,
                                                    mav.MAVLINK_MSG_ID_AUTOPILOT_VERSION, 0, 0, 0, 0, 0, 0)
                    for name in ("SIM_SPEEDUP", "MAV_SYSID", "SYSID_THISMAV", "FS_GCS_ENABLE"):
                        if name not in v.params:
                            v.mav.mav.param_request_read_send(binding["sysid"], 1, name.encode(), -1)
                    last_request[0] = time.monotonic()
                return (v.version is not None and {"SIM_SPEEDUP", "FS_GCS_ENABLE"} <= set(v.params)
                        and bool({"MAV_SYSID", "SYSID_THISMAV"} & set(v.params)))
            if not v.wait(provenance_ready, 45, 0.2):
                raise AdapterRefused(f"{vid}: SITL provenance incomplete (AUTOPILOT_VERSION/SIM_SPEEDUP/MAV_SYSID)")
            ids = (v.version.board_version, v.version.vendor_id, v.version.product_id, v.version.uid)
            sysid_param = v.params.get("MAV_SYSID", v.params.get("SYSID_THISMAV"))   # MAV_SYSID since ArduPilot 4.7
            if any(ids) or int(sysid_param) != binding["sysid"]:
                raise AdapterRefused(f"{vid}: not the bound SITL autopilot (ids {ids}, MAV_SYSID {sysid_param})")
            last_home = [0.0]

            def ready_to_arm():
                # the autopilot's own readiness: pre-arm bit, 3D GPS fix and a home position (AHRS refuses to arm
                # with "waiting for home" otherwise). HOME_POSITION is requested read-only every 2 s.
                if v.home is None and time.monotonic() - last_home[0] > 2.0:
                    v.mav.mav.command_long_send(binding["sysid"], 1, mav.MAV_CMD_REQUEST_MESSAGE, 0,
                                                mav.MAVLINK_MSG_ID_HOME_POSITION, 0, 0, 0, 0, 0, 0)
                    last_home[0] = time.monotonic()
                ekf_ok = v.ekf_flags is not None and bool(v.ekf_flags & 0x10) and not (v.ekf_flags & 0x400)
                return (v.sys_status is not None and bool(v.sys_status.onboard_control_sensors_health & PREARM_BIT)
                        and (v.gps_fix or 0) >= 3 and v.home is not None and ekf_ok)   # 0x10 POS_HORIZ_ABS, 0x400 UNINITIALIZED
            if not v.wait(ready_to_arm, self.prearm_timeout_s, 0.5):
                raise AdapterRefused(f"{vid}: autopilot not ready to arm (pre-arm/GPS/home)")
            v.log("ADMITTED", sysid=binding["sysid"], type=v.hb.type, board=ids, sim_speedup=v.params["SIM_SPEEDUP"],
                  gps_fix=v.gps_fix, home=[v.home.latitude / 1e7, v.home.longitude / 1e7],
                  fs_gcs_enable=v.params.get("FS_GCS_ENABLE"))
        except Exception:
            v.close()
            raise
        return {"vehicle_id": vid, "sysid": binding["sysid"]}

    # --------------------------------------------------------------- execute
    def execute(self, vid, binding, plan_bytes, router):
        from multiagent.supervisor.multi_vehicle import plan_route
        v = self.vehicles[vid]
        rover = binding["vehicle_class"] == "ArduRover"
        modes = ROVER_MODES if rover else COPTER_MODES
        failsafe_modes = ROVER_FAILSAFE_MODES if rover else COPTER_FAILSAFE_MODES
        route = plan_route(plan_bytes)
        mav = self.mavutil.mavlink
        steps_out, latencies, t_start = [], [], time.monotonic()

        def fail(reason):
            v.log("FAILURE", reason=reason)
            recovery = None
            link_alive = time.monotonic() - v.last_hb < 3.0
            if v.armed() and link_alive and v.mode() in failsafe_modes:
                # The autopilot is already in its own failsafe/safe mode (e.g. GCS failsafe -> RTL): never override
                # it; only observe until it disarms.
                recovery = {"action": "NONE_AUTOPILOT_FAILSAFE_ACTIVE", "mode": v.mode(),
                            "disarmed": v.wait(lambda: not v.armed(), 150, 0.5), "final_mode": v.mode()}
            elif v.armed() and link_alive:
                # Leave the vehicle in a safe state on its own autopilot: copter LAND, rover HOLD + DISARM.
                try:
                    if rover:
                        set_mode("HOLD")
                        v.command(router, mav.MAV_CMD_COMPONENT_ARM_DISARM, 0, label="DISARM")
                    else:
                        set_mode("LAND")
                    recovery = {"action": "HOLD+DISARM" if rover else "LAND",
                                "disarmed": v.wait(lambda: not v.armed(), 90, 0.5)}
                except Exception as exc:
                    recovery = {"action": "FAILED", "error": str(exc)}
                v.log("RECOVERY", **recovery)
            out = self._result(v, "FAILED", steps_out, latencies, t_start, failure=reason)
            out["recovery"] = recovery
            return out

        def autopilot_speed_limits():
            # rover: WP_SPEED, m/s (0 would mean "use CRUISE_SPEED", the throttle calibration speed: then CRUISE_SPEED
            # is the limit). copter: WP_SPD in m/s (ArduPilot >= 4.7), or WPNAV_SPEED in cm/s on older firmware.
            names = ("WP_SPEED", "CRUISE_SPEED") if rover else ("WP_SPD", "WPNAV_SPEED")
            scale = {"WPNAV_SPEED": 0.01}
            done = (lambda: all(n in v.params for n in names)) if rover else \
                (lambda: any(n in v.params for n in names))
            deadline = time.monotonic() + self.param_timeout_s
            while time.monotonic() < deadline and not done():
                for n in names:
                    if n not in v.params:
                        v.mav.mav.param_request_read_send(binding["sysid"], 1, n.encode(), -1)
                time.sleep(1.0)
            out = {n: round(v.params[n] * scale.get(n, 1.0), 3) for n in names if n in v.params}
            if rover:
                out = {"WP_SPEED": out.get("WP_SPEED")} if out.get("WP_SPEED") else {"CRUISE_SPEED": out.get("CRUISE_SPEED")}
            return out

        def set_mode(name):
            ok, ack, lat = v.command(router, mav.MAV_CMD_DO_SET_MODE, 1, modes[name], label=f"MODE:{name}")
            latencies.append({"command": f"MODE:{name}", "latency_s": lat})
            return ok and v.wait(lambda: v.mode() == modes[name], 10)

        def goto(i, lat_t, lon_t, alt_t, label="WAYPOINT"):
            """Fly/drive to a position target (re-sent every 0.5 s) until within tolerance. Returns (record, failure)."""
            tol = self.arrival_rover_m if rover else self.arrival_copter_m
            d0 = _dist(v.pos.lat / 1e7, v.pos.lon / 1e7, lat_t, lon_t)
            timeout = 30 + 4 * d0 / max(route["speed"], 0.05)
            best, end, last_send = 1e9, time.monotonic() + timeout, 0.0
            leg_t0 = round(time.monotonic() - v.t0, 3)
            speed_ceiling = round(route["speed"] * SPEED_MARGIN + SPEED_SLACK_MPS, 2)
            failure = None
            while time.monotonic() < end:
                if time.monotonic() - last_send > 0.5:
                    router.send(vid, {"target_sysid": binding["sysid"], "command": "POSITION",
                                      "lat": lat_t, "lon": lon_t, "alt": alt_t})
                    v.mav.mav.set_position_target_global_int_send(
                        0, binding["sysid"], 1, mav.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT, 0b0000111111111000,
                        int(lat_t * 1e7), int(lon_t * 1e7), alt_t, 0, 0, 0, 0, 0, 0, 0, 0)
                    last_send = time.monotonic()
                d = _dist(v.pos.lat / 1e7, v.pos.lon / 1e7, lat_t, lon_t)
                best = min(best, d)
                if d <= tol and (rover or abs(v.pos.relative_alt / 1000.0 - alt_t) <= 0.5):
                    break
                if time.monotonic() - v.last_hb > 3.0:
                    failure = "LINK_LOST"
                    break
                if v.mode() != modes["GUIDED"]:
                    failure = f"AUTOPILOT_LEFT_GUIDED: mode {v.mode()} ({[t['text'] for t in v.texts[-2:]]})"
                    break
                time.sleep(0.1)
            reached = best <= tol
            leg = [s for s in v.trace if s["t"] >= leg_t0]
            leg_vmax = round(max((s["speed"] for s in leg), default=0.0), 2)
            rec = {"step": i + 1, "kind": label, "target": [lat_t, lon_t, alt_t], "closest_m": round(best, 3),
                   "tolerance_m": tol, "reached": reached, "max_speed_mps": leg_vmax,
                   "speed_limit_mps": route["speed"], "t": round(time.monotonic() - v.t0, 2)}
            v.log(label, index=i + 1, closest_m=round(best, 3), reached=reached)
            if failure is None and not reached:
                failure = f"{label.lower().replace('_', ' ')} {i + 1} not reached (closest {best:.2f} m)"
            if failure is None and leg_vmax > speed_ceiling:
                failure = f"SPEED_LIMIT_EXCEEDED: leg {i + 1} {leg_vmax} m/s > {speed_ceiling} m/s"
            return rec, failure

        try:
            # The plan's cruise speed is a validated limit: the autopilot's own configured speed must not exceed it
            # (read-only parameter check before arming; nothing is written to the autopilot here).
            limits = autopilot_speed_limits()
            v.log("SPEED_LIMITS", plan_mps=route["speed"], autopilot=limits)
            if not limits or any(x is None or x > route["speed"] + 1e-3 for x in limits.values()):
                return fail(f"AUTOPILOT_SPEED_ABOVE_PLAN: plan {route['speed']} m/s, autopilot {limits}")
            if not set_mode("GUIDED"):
                return fail("GUIDED not confirmed")
            if route["speed"]:
                ok, ack, l = v.command(router, mav.MAV_CMD_DO_CHANGE_SPEED, 1, route["speed"], -1, label="SPEED")
                latencies.append({"command": "SPEED", "latency_s": l, "accepted": ok})
            refusals = []
            for attempt in range(3):
                # The autopilot runs its own arming checks; a transient refusal (e.g. "Need Position Estimate"
                # while the EKF settles) is retried at most 3 times in 30 s. Nothing is forced or bypassed.
                ok, ack, lat = v.command(router, mav.MAV_CMD_COMPONENT_ARM_DISARM, 1, label="ARM")
                latencies.append({"command": "ARM", "latency_s": lat})
                if ok and v.wait(v.armed, 10):
                    break
                refusals.append({"attempt": attempt + 1, "ack": ack and ack["result"],
                                 "autopilot": [t["text"] for t in v.texts[-3:]]})
                v.log("ARM_REFUSED", **refusals[-1])
                time.sleep(10)
            else:
                return fail(f"ARM refused by the autopilot 3 times: {refusals}")
            for i, (kind, lat_t, lon_t, alt_t) in enumerate(route["steps"]):
                hook = self.hooks.get(vid)
                if hook:
                    hook(v, i)
                if kind == "TAKEOFF":
                    ok, ack, l = v.command(router, mav.MAV_CMD_NAV_TAKEOFF, 0, 0, 0, 0, 0, 0, alt_t, label="TAKEOFF")
                    latencies.append({"command": "TAKEOFF", "latency_s": l})
                    reached = ok and v.wait(lambda: v.pos and v.pos.relative_alt / 1000.0 >= 0.95 * alt_t,
                                            self.takeoff_timeout_s)
                    steps_out.append({"step": i + 1, "kind": kind, "target_alt_m": alt_t, "reached": reached,
                                      "alt_m": v.pos.relative_alt / 1000.0 if v.pos else None})
                    if not reached:
                        return fail("TAKEOFF altitude not reached")
                elif kind == "WAYPOINT":
                    rec, failure = goto(i, lat_t, lon_t, alt_t)
                    steps_out.append(rec)
                    if failure:
                        return fail(failure)
                elif kind in ("LAND", "RTL"):
                    landing = {}
                    if kind == "LAND" and v.pos is not None:
                        # NAV_LAND with coordinates: fly there at the current altitude first, then land (as AUTO
                        # does). The landing point is part of the plan, not wherever the last waypoint ended.
                        cruise_alt = v.pos.relative_alt / 1000.0
                        if _dist(v.pos.lat / 1e7, v.pos.lon / 1e7, lat_t, lon_t) > self.arrival_copter_m:
                            rec, failure = goto(i, lat_t, lon_t, cruise_alt, label="LAND_APPROACH")
                            steps_out.append(rec)
                            if failure:
                                return fail(failure)
                    if not set_mode(kind):
                        return fail(f"{kind} not confirmed")
                    disarmed = v.wait(lambda: not v.armed(), 120, 0.5)
                    if v.pos is not None:
                        landing = {"landed_at": [v.pos.lat / 1e7, v.pos.lon / 1e7],
                                   "landing_error_m": round(_dist(v.pos.lat / 1e7, v.pos.lon / 1e7, lat_t, lon_t), 3)}
                    steps_out.append({"step": i + 1, "kind": kind, "disarmed": disarmed, "target": [lat_t, lon_t, 0.0],
                                      "alt_m": v.pos.relative_alt / 1000.0 if v.pos else None, **landing})
                    if not disarmed:
                        return fail(f"{kind}: DISARM not observed")
                    if kind == "LAND" and landing.get("landing_error_m", 0) > self.landing_tolerance_m:
                        return fail(f"LANDED_AWAY_FROM_PLAN: {landing['landing_error_m']} m > "
                                    f"{self.landing_tolerance_m} m")
            if rover:
                stopped = v.wait(lambda: v.pos and math.hypot(v.pos.vx, v.pos.vy) < 5, 15)  # < 5 cm/s
                set_mode("HOLD")
                ok, ack, l = v.command(router, mav.MAV_CMD_COMPONENT_ARM_DISARM, 0, label="DISARM")
                latencies.append({"command": "DISARM", "latency_s": l})
                disarmed = v.wait(lambda: not v.armed(), 10)
                steps_out.append({"step": "end", "kind": "HOLD+DISARM", "stopped": stopped, "disarmed": disarmed})
                if not (stopped and disarmed):
                    return fail("rover stop/DISARM not observed")
            elif v.armed():
                return fail("copter still armed at the end of the plan")
            return self._result(v, "COMPLETED", steps_out, latencies, t_start)
        except AdapterRefused as exc:
            return fail(str(exc))
        except Exception as exc:                    # any unexpected error still leaves the vehicle in a safe state
            return fail(f"ADAPTER_ERROR: {type(exc).__name__}: {exc}")

    def _result(self, v, status, steps, latencies, t_start, failure=None):
        trace = v.trace
        path = sum(_dist(a["lat"], a["lon"], b["lat"], b["lon"]) for a, b in zip(trace, trace[1:]))
        from multiagent.supervisor import plan_dispatch as pd
        for s in trace:
            s["x"], s["y"] = pd.to_gazebo(s["lat"], s["lon"])
        return {"status": status, "failure": failure, "steps": steps, "command_latency": latencies,
                "trace": trace, "events": [m for m in v.modes] + v.texts[-20:],
                "path_m": round(path, 1), "duration_s": round(time.monotonic() - t_start, 1),
                "max_alt_m": round(max((s["alt"] for s in trace), default=0.0), 2),
                "max_speed_mps": round(max((s["speed"] for s in trace), default=0.0), 2),
                "final_armed": v.armed(), "final_mode": v.mode()}

    def close(self, vid):
        v = self.vehicles.get(vid)
        if v is None:
            return {"vehicle_id": vid, "released": False}
        v.close()
        return {"vehicle_id": vid, "released": not v.reader.is_alive() and not v.beater.is_alive()}
