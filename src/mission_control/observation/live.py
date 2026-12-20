"""Read-only MAVLink observation of SITL vehicles: link layer, provenance and vehicle telemetry for the EXISTING
accredited observer (task_observer, ``tfg.task-observation/1``) and contract (``tfg.mission-observation/1``).

What this module adds, and only this:
  * sources whose class the CODE fixes, never the caller:
      UdpListener   LIVE       frames received now on a UDP socket this process bound (receive-only, never sends)
      TlogReplay    REPLAY     a pymavlink tlog listed with its hash in a sealed SHA256SUMS; UNKNOWN when not sealed
      SyntheticFeed SYNTHETIC  frames built by tests and examples (encode())
    A LIVE source is downgraded to UNKNOWN for a vehicle whose own clock contradicts a live link (its boot time,
    from SYSTEM_TIME, is in the future or more than MAX_BOOT_AGE_S in the past: an old recording replayed into the
    socket), or whose heartbeat age disagrees between the monotonic and wall receipt clocks.
  * a link layer per (SYSID, component): CRC check, duplicates, sequence gaps, out-of-order and delayed messages,
    reboots (time_boot_ms going back), heartbeat losses, position jumps and unbound SYSIDs. Only frames of the bound
    SYSID and its autopilot component (1) describe the vehicle; other components and SYSIDs are counted, never mixed.
  * ``vehicle-telemetry/1``: position, attitude, heading, velocity, GPS and each altitude separately (AMSL, relative
    to home, AGL). AGL is OBSERVED only from a terrain report with loaded data or a downward rangefinder; a relative
    or GPS altitude is never converted into AGL.
  * task records: the accredited ``task_observer.snapshot`` itself (task-snapshot/1), fed with this link's frames.
    A task is COMPLETED only through the trusted completion contract, never because the vehicle landed or disarmed.
  * an optional SafeFlight view (``tfg.safeflight-observation/1`` inside ``safeflight.supervisor-view/2``) published as
    ``<exchange dir>/observation.json``, separate from the historical ``current.json`` and unreadable as one.

Boundaries (tested): no socket send, no MAVLink encoder on a link, no pymavlink connection, no approval, hold,
mission or executor call; every record carries ``commands_sent: 0`` and ``execution_authorized: false``; the
adaptation bridge accepts only task snapshots; ``observation_adapter.deliver`` still refuses LIVE_MAVLINK.
"""
from __future__ import annotations

import argparse
from collections import deque
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import struct
import sys
import time

from mission_control.observation import mission_observation as mo
from mission_control.observation.safeflight import exchange as sx
from mission_control.observation.safeflight import mission as sm
from mission_control.observation import task_observer as to
from mission_control.observation.adapter import COPTER_MODES, ROVER_MODES

SCHEMA = "tfg.link-observation/1"
PROFILE = "vehicle-telemetry/1"
VIEW_EXTENSION = "tfg.safeflight-observation/1"
VIEW_EXCHANGE = "tfg.safeflight-observation-exchange/1"
OBSERVATION_FILE = "observation.json"
CLASSES = ("LIVE", "REPLAY", "SYNTHETIC", "UNKNOWN")
PROVENANCE = {"LIVE": "LIVE_MAVLINK", "REPLAY": "REPLAY_RECORDED_SITL", "SYNTHETIC": "SYNTHETIC"}   # UNKNOWN: none
MAX_FIELD_AGE_S = to.MAX_FIELD_AGE_S
MAX_BOOT_AGE_S = 24 * 3600.0
MAX_FUTURE_S = 5.0
MAX_SPEED_MPS = 60.0
REBOOT_BACKSTEP_S = 2.0
REORDER_WINDOW = 16                                 # a sequence number at most this far behind is a late frame
AUTOPILOT_COMPONENT = 1
DOWNWARD = 25                                       # MAV_SENSOR_ROTATION_PITCH_270
# message id -> (CRC_EXTRA, name) of what is decoded; other ids are counted, not trusted (no CRC_EXTRA known here)
MESSAGES = {0: (50, "HEARTBEAT"), 1: (124, "SYS_STATUS"), 2: (137, "SYSTEM_TIME"), 24: (24, "GPS_RAW_INT"),
            30: (39, "ATTITUDE"), 33: (104, "GLOBAL_POSITION_INT"), 132: (85, "DISTANCE_SENSOR"),
            136: (1, "TERRAIN_REPORT"), 242: (104, "HOME_POSITION"), 245: (130, "EXTENDED_SYS_STATE"),
            253: (83, "STATUSTEXT")}
VIEW_MODES = {"GUIDED", "LAND", "RTL", "AUTO", "LOITER", "STABILIZE"}     # what the SafeFlight view accepts
TASK_STATES = ("NOT_STARTED", "RUNNING", "COMPLETED", "UNKNOWN")


class NotObservable(to.NotObservable):
    pass


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------------------------- MAVLink framing
def x25(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        t = b ^ (crc & 0xFF)
        t = (t ^ (t << 4)) & 0xFF
        crc = ((crc >> 8) ^ (t << 8) ^ (t << 3) ^ (t >> 4)) & 0xFFFF
    return crc


def split_frames(buf: bytes) -> tuple[list[dict], int]:
    """MAVLink 1/2 frames of a datagram or tlog record: [{sysid, compid, seq, msgid, payload, raw, crc_ok}] and the
    number of bytes that were not a frame. crc_ok is None for a message this module does not decode."""
    frames, i, junk = [], 0, 0
    while i < len(buf):
        if buf[i] == 0xFD and i + 12 <= len(buf):
            n, incompat = buf[i + 1], buf[i + 2]
            end = i + 12 + n + (13 if incompat & 1 else 0)
            if end > len(buf):
                junk += len(buf) - i
                break
            seq, sysid, compid = buf[i + 4], buf[i + 5], buf[i + 6]
            msgid = buf[i + 7] | buf[i + 8] << 8 | buf[i + 9] << 16
            header, payload = buf[i + 1:i + 10], buf[i + 10:i + 10 + n]
            crc = struct.unpack("<H", buf[i + 10 + n:i + 12 + n])[0]
        elif buf[i] == 0xFE and i + 8 <= len(buf):
            n = buf[i + 1]
            end = i + 8 + n
            if end > len(buf):
                junk += len(buf) - i
                break
            seq, sysid, compid, msgid = buf[i + 2], buf[i + 3], buf[i + 4], buf[i + 5]
            header, payload = buf[i + 1:i + 6], buf[i + 6:i + 6 + n]
            crc = struct.unpack("<H", buf[i + 6 + n:i + 8 + n])[0]
        else:
            i += 1
            junk += 1
            continue
        extra = MESSAGES.get(msgid, (None,))[0]
        crc_ok = None if extra is None else x25(bytes([extra]), x25(header + payload)) == crc
        frames.append({"sysid": sysid, "compid": compid, "seq": seq, "msgid": msgid, "payload": bytes(payload),
                       "raw": bytes(buf[i:end]), "crc_ok": crc_ok})
        i = end
    return frames, junk


def encode(msgid: int, payload: bytes, *, sysid: int, compid: int = AUTOPILOT_COMPONENT, seq: int = 0) -> bytes:
    """One MAVLink 2 frame with a valid CRC, for SYNTHETIC feeds and tests. Never written to a link by this module."""
    header = bytes([len(payload), 0, 0, seq & 255, sysid, compid, msgid & 255, (msgid >> 8) & 255, msgid >> 16])
    crc = x25(bytes([MESSAGES[msgid][0]]), x25(header + payload))
    return b"\xfd" + header + payload + struct.pack("<H", crc)


def payload_for(kind: str, **v) -> tuple[int, bytes]:
    """(msgid, payload) of the messages decoded here, from readable values (tests, examples, fixtures)."""
    if kind == "HEARTBEAT":
        return 0, struct.pack("<IBBBBB", v.get("custom_mode", 0), v.get("mav_type", 2), v.get("autopilot", 3),
                              (128 if v.get("armed") else 0) | 1, v.get("system_status", 4), 3)
    if kind == "SYS_STATUS":
        return 1, struct.pack("<IIIHHhHHHHHHb", 0, 0, 0x10000000, 0, 12600, 0, 0, 0, 0, 0, 0, 0,
                              v.get("battery_remaining", -1))
    if kind == "SYSTEM_TIME":
        return 2, struct.pack("<QI", round(v["unix_s"] * 1e6), round(v["boot_s"] * 1000))
    if kind == "GPS_RAW_INT":
        return 24, struct.pack("<QiiiHHHHBB", 0, 0, 0, 0, 0, 0, 0, 0, v.get("fix_type", 3), v.get("satellites", 10))
    if kind == "ATTITUDE":
        return 30, struct.pack("<Iffffff", round(v["boot_s"] * 1000), math.radians(v.get("roll", 0.0)),
                               math.radians(v.get("pitch", 0.0)), math.radians(v.get("yaw", 0.0)), 0.0, 0.0, 0.0)
    if kind == "GLOBAL_POSITION_INT":
        return 33, struct.pack("<IiiiihhhH", round(v["boot_s"] * 1000), round(v["lat"] * 1e7), round(v["lon"] * 1e7),
                               round(v.get("alt_msl_m", 0.0) * 1000), round(v.get("rel_alt_m", 0.0) * 1000),
                               round(v.get("vn", 0.0) * 100), round(v.get("ve", 0.0) * 100),
                               round(-v.get("vup", 0.0) * 100), v.get("hdg_cdeg", 65535))
    if kind == "DISTANCE_SENSOR":
        return 132, struct.pack("<IHHHBBBB", round(v["boot_s"] * 1000), v.get("min_cm", 20), v.get("max_cm", 4000),
                                v["current_cm"], 0, 0, v.get("orientation", DOWNWARD), 0)
    if kind == "TERRAIN_REPORT":
        return 136, struct.pack("<iiffHHH", 0, 0, v.get("terrain_height", 0.0), v["current_height"],
                                v.get("spacing", 100), v.get("pending", 0), v.get("loaded", 504))
    if kind == "HOME_POSITION":
        return 242, struct.pack("<iii", round(v["lat"] * 1e7), round(v["lon"] * 1e7), 0) + bytes(40)
    if kind == "EXTENDED_SYS_STATE":
        return 245, struct.pack("<BB", 0, v["landed_state"])
    if kind == "STATUSTEXT":
        return 253, bytes([v.get("severity", 4)]) + v["text"].encode("ascii")[:50].ljust(50, b"\0")
    raise ValueError(kind)


def tlog_records(data: bytes):
    """(receipt wall time, frame bytes) of a pymavlink tlog (8-byte big-endian microseconds + one frame)."""
    i = 0
    while i + 8 < len(data):
        ts = struct.unpack(">Q", data[i:i + 8])[0] / 1e6
        j = i + 8
        if data[j] == 0xFD and j + 3 <= len(data):
            end = j + 12 + data[j + 1] + (13 if data[j + 2] & 1 else 0)
        elif data[j] == 0xFE:
            end = j + 8 + data[j + 1]
        else:
            i += 1
            continue
        yield ts, data[j:end]
        i = end


def tlog_bytes(records: list[tuple[float, bytes]]) -> bytes:
    return b"".join(struct.pack(">Q", round(ts * 1e6)) + frame for ts, frame in records)


# ---------------------------------------------------------------------------------------------------- sources
class SyntheticFeed:
    """Hand-built receptions [(wall, frame bytes)]: SYNTHETIC whatever the frames say."""
    source_class = "SYNTHETIC"

    def __init__(self, receptions: list[tuple[float, bytes]], *, name: str = "synthetic"):
        self.receptions, self.name = list(receptions), name
        self.reason = "frames built by a test or an example"

    def ref(self) -> dict:
        return {"path": self.name, "sha256": _sha_bytes(tlog_bytes(self.receptions))}

    def __iter__(self):
        for wall, frame in self.receptions:
            yield wall, None, frame


class TlogReplay:
    """A recorded tlog: REPLAY only when it is listed with its hash in a sealed SHA256SUMS, otherwise UNKNOWN."""

    def __init__(self, path: Path):
        self.path = Path(path)
        try:
            self.entry = to.sealed_entry(self.path)
            self.source_class, self.reason = "REPLAY", f"sealed in {self.entry['sealed_in']}"
        except to.NotObservable as exc:
            self.entry, self.source_class, self.reason = None, "UNKNOWN", str(exc)

    def ref(self) -> dict:
        return {"path": self.entry["path"] if self.entry else self.path.name, "sha256": to._sha(self.path)}

    def __iter__(self):
        for wall, frame in tlog_records(self.path.read_bytes()):
            yield wall, None, frame


class UdpListener:
    """Receive-only UDP endpoint (where SITL or MAVProxy sends MAVLink). It binds, receives and records; it has no
    send path and never answers. Receptions are stamped on arrival with the wall and the monotonic clock."""
    source_class = "LIVE"

    def __init__(self, host: str, port: int, *, record: Path | None = None):
        self.endpoint = f"udp:{host}:{port}"
        self.reason = f"received now on {self.endpoint}"
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))
        self.port = self.sock.getsockname()[1]
        self.endpoint = f"udp:{host}:{self.port}"
        self.record = Path(record) if record else None
        self._log = open(self.record, "xb") if self.record else None          # never overwrites a recording

    def ref(self) -> dict:
        if self._log:
            self._log.flush()
            return {"path": self.record.name, "sha256": to._sha(self.record), "endpoint": self.endpoint}
        return {"path": self.endpoint, "sha256": None, "endpoint": self.endpoint}

    def receive(self, timeout: float) -> list[tuple[float, float, bytes]]:
        """All datagrams that arrive within ``timeout`` seconds (at least one wait)."""
        out, deadline = [], time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return out
            self.sock.settimeout(left)
            try:
                data, _peer = self.sock.recvfrom(65535)
            except socket.timeout:
                return out
            wall, mono = round(time.time() * 1e6) / 1e6, time.monotonic()   # microseconds, as in the recording
            if self._log:
                for frame in split_frames(data)[0]:
                    self._log.write(struct.pack(">Q", round(wall * 1e6)) + frame["raw"])
            out.append((wall, mono, data))

    def close(self):
        self.sock.close()
        if self._log:
            self._log.close()


# ------------------------------------------------------------------------------------------------- link layer
def _boot_s(msgid: int, p: bytes) -> float | None:
    if msgid in (30, 33, 132):
        return struct.unpack("<I", p.ljust(4, b"\0")[:4])[0] / 1000.0
    if msgid == 2:
        return struct.unpack("<I", p.ljust(12, b"\0")[8:12])[0] / 1000.0
    return None


class _Stream:
    """One (SYSID, component) on one source."""

    def __init__(self):
        self.frames = self.accepted = self.duplicates = self.lost_estimate = self.crc_errors = 0
        self.out_of_order = self.delayed = self.unknown_messages = self.restarts = 0
        self.last_seq = None
        self.recent = deque(maxlen=64)


class _Vehicle:
    """What the bound autopilot (SYSID, component 1) has shown on this source. Frames of nothing else enter."""

    def __init__(self, vehicle_id: str, binding: dict):
        self.vehicle_id, self.binding = vehicle_id, dict(binding)
        self.latest: dict[int, tuple[float, float | None, bytes]] = {}     # msgid -> (wall, mono, payload)
        self.boot: dict[int, float] = {}
        self.first_arm = self.failsafe = None
        self.first = self.last = None
        self.frames = 0
        self.reboots = self.heartbeat_losses = 0
        self.max_heartbeat_gap_s = 0.0
        self.last_hb_wall = None
        self.mav_type_seen = None
        self.boot_epoch = None
        self.inconsistencies = deque(maxlen=20)
        self.position_jump = None

    def note(self, wall, text):
        self.inconsistencies.append({"utc": _utc(wall), "what": text})


class LinkObserver:
    """Demultiplexes one source into the bound vehicles. ``bindings``: {vehicle_id: {sysid, vehicle_class}}."""

    def __init__(self, bindings: dict, *, source_class: str, source_ref: dict, reason: str = ""):
        if source_class not in CLASSES:
            raise ValueError(source_class)
        sysids = [b["sysid"] for b in bindings.values()]
        if len(set(sysids)) != len(sysids):
            raise ValueError("TWO_VEHICLES_BOUND_TO_ONE_SYSID")
        self.source_class, self.source_ref, self.reason = source_class, dict(source_ref), reason
        self.vehicles = {vid: _Vehicle(vid, b) for vid, b in bindings.items()}
        self.by_sysid = {b["sysid"]: vid for vid, b in bindings.items()}
        self.streams: dict[tuple[int, int], _Stream] = {}
        self.foreign: dict[int, dict] = {}
        self.junk_bytes = 0

    # ------------------------------------------------------------------ ingestion
    def ingest(self, wall: float, mono: float | None, data: bytes) -> None:
        frames, junk = split_frames(data)
        self.junk_bytes += junk
        for f in frames:
            self._frame(wall, mono, f)

    def _frame(self, wall, mono, f):
        key = (f["sysid"], f["compid"])
        st = self.streams.setdefault(key, _Stream())
        st.frames += 1
        if f["crc_ok"] is False:
            st.crc_errors += 1
            return
        if f["raw"] in st.recent:
            st.duplicates += 1                                   # same bytes (same seq) seen again: one message
            return
        st.recent.append(f["raw"])
        if st.last_seq is not None:
            step = (f["seq"] - st.last_seq) % 256
            if step == 0 or step >= 256 - REORDER_WINDOW:
                st.out_of_order += 1                             # just behind the last accepted one: late, not used
                return
            if step > 128:
                st.restarts += 1                                 # far behind: the sender restarted its sequence
            else:
                st.lost_estimate += step - 1
        st.last_seq = f["seq"]
        if f["crc_ok"] is None:
            st.unknown_messages += 1
            return
        vid = self.by_sysid.get(f["sysid"])
        if vid is None:
            entry = self.foreign.setdefault(f["sysid"], {"frames": 0, "autopilot_heartbeat": False})
            entry["frames"] += 1
            if f["msgid"] == 0 and len(f["payload"]) >= 6 and f["payload"][5] == 3:
                entry["autopilot_heartbeat"] = True
            return
        if f["compid"] != AUTOPILOT_COMPONENT:
            return                                               # camera, gimbal, companion: counted, not the vehicle
        st.accepted += 1
        self._vehicle(self.vehicles[vid], wall, mono, f["msgid"], f["payload"], st)

    def _vehicle(self, v: _Vehicle, wall, mono, msgid, p, st):
        boot = _boot_s(msgid, p)
        if boot is not None and msgid in v.boot:
            back = v.boot[msgid] - boot
            if back > REBOOT_BACKSTEP_S:
                v.reboots += 1
                v.note(wall, f"REBOOT: {MESSAGES[msgid][1]}.time_boot_ms went back {back:.1f} s; earlier values cleared")
                v.latest = {k: x for k, x in v.latest.items() if x[0] >= wall}     # keep what arrived with this frame
                v.boot.clear()
                v.position_jump = None
            elif back > 0:
                st.delayed += 1                                  # older than what is already held: not used
                return
        if boot is not None:
            v.boot[msgid] = boot
        if msgid == 0:
            custom_mode, mav_type, autopilot, base_mode = struct.unpack("<IBBB", p.ljust(9, b"\0")[:7])
            if autopilot != 3:
                v.note(wall, f"NON_AUTOPILOT_HEARTBEAT autopilot={autopilot} on the autopilot component")
                return
            if v.mav_type_seen is not None and mav_type != v.mav_type_seen:
                v.note(wall, f"VEHICLE_TYPE_CHANGED {v.mav_type_seen} -> {mav_type}")
            v.mav_type_seen = mav_type
            if v.last_hb_wall is not None:
                gap = wall - v.last_hb_wall
                v.max_heartbeat_gap_s = max(v.max_heartbeat_gap_s, round(gap, 3))
                if gap > MAX_FIELD_AGE_S:
                    v.heartbeat_losses += 1
                    v.note(wall, f"HEARTBEAT_GAP {gap:.1f} s")
            v.last_hb_wall = wall
            if base_mode & 128 and v.first_arm is None:
                v.first_arm = (wall, mono, p)
        elif msgid == 33:
            _tb, lat, lon = struct.unpack("<Iii", p.ljust(12, b"\0")[:12])
            if not (-90e7 <= lat <= 90e7 and -180e7 <= lon <= 180e7):
                v.note(wall, "POSITION_OUT_OF_RANGE")
                return
            prev = v.latest.get(33)
            if prev and (lat or lon):
                _ptb, plat, plon = struct.unpack("<Iii", prev[2].ljust(12, b"\0")[:12])
                dt = boot - _boot_s(33, prev[2])
                if (plat or plon) and dt > 0:
                    speed = to._dist_m(lat / 1e7, lon / 1e7, plat / 1e7, plon / 1e7) / dt
                    if speed > MAX_SPEED_MPS:
                        v.position_jump = {"utc": _utc(wall), "speed_mps": round(speed, 1)}
                        v.note(wall, f"POSITION_JUMP {speed:.0f} m/s > {MAX_SPEED_MPS} m/s")
                    else:
                        v.position_jump = None
        elif msgid == 2:
            unix, boot_ms = struct.unpack("<QI", p.ljust(12, b"\0")[:12])
            if unix:
                v.boot_epoch = {"boot_epoch_utc": _utc(unix / 1e6 - boot_ms / 1000.0), "boot_epoch": unix / 1e6 - boot_ms / 1000.0,
                                "unix": unix / 1e6, "received": wall}
        elif msgid == 253:
            text = p[1:51].split(b"\0")[0].decode("ascii", errors="replace")
            if "failsafe" in text.lower():
                v.failsafe = (wall, mono, p)
        v.latest[msgid] = (wall, mono, p)
        v.frames += 1
        v.first = wall if v.first is None else v.first
        v.last = wall

    # ------------------------------------------------------------------ classification
    def vehicle_class(self, vid: str, *, now: float, now_mono: float | None) -> tuple[str, list[str], dict | None]:
        """(class, reasons, live_check) for one vehicle: the source class, downgraded to UNKNOWN when the vehicle's
        own data contradicts it."""
        v, reasons, check = self.vehicles[vid], [], None
        cls = self.source_class
        if cls == "UNKNOWN":
            return "UNKNOWN", [self.reason], None
        if cls == "LIVE":
            be = v.boot_epoch
            if be is not None:
                if be["boot_epoch"] > be["received"] + MAX_FUTURE_S or be["unix"] > be["received"] + MAX_FUTURE_S:
                    reasons.append("VEHICLE_CLOCK_IN_THE_FUTURE")
                elif be["received"] - be["boot_epoch"] > MAX_BOOT_AGE_S:
                    reasons.append(f"VEHICLE_BOOTED_{(be['received'] - be['boot_epoch']) / 3600:.0f}_H_BEFORE_RECEIPT: "
                                   "old content on a live socket (possible replay)")
            hb = v.latest.get(0)
            if hb is not None and now_mono is not None and hb[1] is not None:
                wall_age, mono_age = now - hb[0], now_mono - hb[1]
                check = {"wall_age_s": round(wall_age, 3), "monotonic_age_s": round(mono_age, 3),
                         "vehicle_clock": "SYSTEM_TIME boot epoch " + (be["boot_epoch_utc"] if be else "NOT_AVAILABLE (no GPS time yet)"),
                         "rule": "heartbeat age agrees on the wall and monotonic receipt clocks; vehicle boot time is recent"}
                if abs(wall_age - mono_age) > to.LIVE_CLOCK_SLACK_S + to.LIVE_CLOCK_RATE * max(mono_age, 0):
                    reasons.append(f"RECEIPT_CLOCKS_DISAGREE wall {wall_age:.1f} s, monotonic {mono_age:.1f} s")
        if reasons:
            return "UNKNOWN", reasons, check
        return cls, [], check

    def frame_summary(self, vid: str, *, until: float) -> dict:
        """The accredited observer's frame summary (task_observer.read_frames) from this vehicle's latest values,
        its first armed heartbeat and its last failsafe report, plus autopilots of unbound SYSIDs on this source."""
        v = self.vehicles[vid]
        sysid = v.binding["sysid"]
        frames = sorted([(w, sysid, m, p) for m, (w, _mo, p) in v.latest.items()] +
                        ([(v.failsafe[0], sysid, 253, v.failsafe[2])] if v.failsafe else []), key=lambda f: f[0])
        s = to.read_frames(frames, sysid, until=until)
        s["frames"], s["first"], s["last"] = v.frames, v.first, v.last
        # arm history survives reboots and value expiry: armed once on this link means "not NOT_STARTED"
        s["arm_observed_at"] = v.first_arm[0] if v.first_arm and v.first_arm[0] <= until else None
        s["foreign_autopilots"] |= {sid for sid, e in self.foreign.items() if e["autopilot_heartbeat"]}
        if v.position_jump is not None:
            s.pop("position", None)                              # an implausible position is not given as observed
        return s

    def link_report(self, vid: str, *, now: float) -> dict:
        v = self.vehicles[vid]
        st = self.streams.get((v.binding["sysid"], AUTOPILOT_COMPONENT)) or _Stream()
        comps = {str(c): s.frames for (sid, c), s in sorted(self.streams.items())
                 if sid == v.binding["sysid"] and c != AUTOPILOT_COMPONENT}
        hb = v.latest.get(0)
        return {"sysid": v.binding["sysid"], "component": AUTOPILOT_COMPONENT, "source": self.source_ref,
                "frames": st.frames, "accepted": st.accepted, "duplicates": st.duplicates,
                "lost_estimate": st.lost_estimate, "crc_errors": st.crc_errors, "out_of_order": st.out_of_order,
                "delayed_dropped": st.delayed, "unknown_messages": st.unknown_messages,
                "sequence_restarts": st.restarts, "reboots": v.reboots,
                "heartbeat_age_s": round(now - hb[0], 3) if hb else None, "heartbeat_losses": v.heartbeat_losses,
                "max_heartbeat_gap_s": v.max_heartbeat_gap_s, "inconsistencies": list(v.inconsistencies),
                "other_components": comps, "unbound_sysids": {str(k): e for k, e in sorted(self.foreign.items())},
                "junk_bytes": self.junk_bytes}


# --------------------------------------------------------------------------------------------- vehicle fields
def telemetry_fields(observer: LinkObserver, vid: str, *, now: float) -> dict:
    """Classified telemetry of one vehicle at wall time ``now`` (same classes and freshness as task_observer)."""
    v = observer.vehicles[vid]
    F = to._field

    def fresh(msgid):
        m = v.latest.get(msgid)
        return m if m and 0 <= now - m[0] <= MAX_FIELD_AGE_S else None

    def stale(msgid):
        return "STALE" if v.latest.get(msgid) else "NOT_RECEIVED"

    f = {}
    hb = fresh(0)
    names = ROVER_MODES if v.binding["vehicle_class"] == "ArduRover" else COPTER_MODES
    if hb:
        custom_mode, _t, _a, base_mode, status = struct.unpack("<IBBBB", hb[2].ljust(9, b"\0")[:8])
        f["mode"] = F("OBSERVED", names.get(custom_mode, custom_mode), message="HEARTBEAT", t=hb[0], now=now)
        f["armed"] = F("OBSERVED", bool(base_mode & 128), message="HEARTBEAT", t=hb[0], now=now)
        f["system_status"] = F("OBSERVED", status, message="HEARTBEAT.system_status", t=hb[0], now=now)
    else:
        for k in ("mode", "armed", "system_status"):
            f[k] = F("UNKNOWN", reason=stale(0))
    pos = fresh(33)
    if pos and v.position_jump is None:
        _tb, lat, lon, alt, rel, vx, vy, vz, hdg = struct.unpack("<IiiiihhhH", pos[2].ljust(28, b"\0")[:28])
        if lat or lon:
            f["position"] = F("OBSERVED", {"lat": lat / 1e7, "lon": lon / 1e7}, message="GLOBAL_POSITION_INT", t=pos[0], now=now)
        else:
            f["position"] = F("UNKNOWN", reason="NO_FIX (lat and lon are 0)")
        f["altitude_msl_m"] = F("OBSERVED", alt / 1000.0, message="GLOBAL_POSITION_INT.alt (AMSL, autopilot estimate)",
                                t=pos[0], now=now)
        f["altitude_relative_home_m"] = F("OBSERVED", rel / 1000.0, message="GLOBAL_POSITION_INT.relative_alt "
                                          "(above the autopilot home, NOT above ground)", t=pos[0], now=now)
        f["velocity_mps"] = F("OBSERVED", {"north": vx / 100.0, "east": vy / 100.0, "up": -vz / 100.0,
                                           "horizontal": round(math.hypot(vx, vy) / 100.0, 3)},
                              message="GLOBAL_POSITION_INT.vx/vy/vz", t=pos[0], now=now)
        f["heading_deg"] = (F("OBSERVED", hdg / 100.0, message="GLOBAL_POSITION_INT.hdg", t=pos[0], now=now)
                            if hdg != 65535 else F("UNKNOWN", reason="HEADING_NOT_REPORTED"))
    else:
        why = (f"POSITION_JUMP at {v.position_jump['utc']} ({v.position_jump['speed_mps']} m/s)"
               if v.position_jump else stale(33))
        for k in ("position", "altitude_msl_m", "altitude_relative_home_m", "velocity_mps", "heading_deg"):
            f[k] = F("UNKNOWN", reason=why)
    # AGL: only a terrain report with loaded data, or a downward rangefinder. Never from relative or GPS altitude.
    terr, rng = fresh(136), fresh(132)
    agl = None
    if terr:
        _la, _lo, th, cur, spacing, pending, loaded = struct.unpack("<iiffHHH", terr[2].ljust(22, b"\0")[:22])
        if spacing and loaded and not pending:
            agl = F("OBSERVED", round(cur, 3), message="TERRAIN_REPORT.current_height (autopilot terrain database)",
                    t=terr[0], now=now)
    if agl is None and rng:
        _tb, dmin, dmax, cur, _ty, _id, orient = struct.unpack("<IHHHBBB", rng[2].ljust(13, b"\0")[:13])
        if orient == DOWNWARD and dmin <= cur <= dmax:
            agl = F("OBSERVED", cur / 100.0, message="DISTANCE_SENSOR (downward rangefinder)", t=rng[0], now=now)
    f["altitude_agl_m"] = agl or F("UNKNOWN", reason="NO_TERRAIN_DATA_OR_DOWNWARD_RANGEFINDER: relative and GPS "
                                                      "altitudes are not converted into height above ground")
    att = fresh(30)
    if att:
        _tb, roll, pitch, yaw = struct.unpack("<Ifff", att[2].ljust(16, b"\0")[:16])
        f["attitude_deg"] = F("OBSERVED", {"roll": round(math.degrees(roll), 3), "pitch": round(math.degrees(pitch), 3),
                                           "yaw": round(math.degrees(yaw), 3)}, message="ATTITUDE", t=att[0], now=now)
    else:
        f["attitude_deg"] = F("UNKNOWN", reason=stale(30))
    gps = fresh(24)
    if gps:
        q = gps[2].ljust(30, b"\0")
        f["gps"] = F("OBSERVED", {"fix_type": q[28], "satellites_visible": q[29]}, message="GPS_RAW_INT", t=gps[0], now=now)
    else:
        f["gps"] = F("UNKNOWN", reason=stale(24))
    ld = fresh(245)
    f["landed_state"] = (F("OBSERVED", to.LANDED_NAME.get(ld[2].ljust(2, b"\0")[1]), message="EXTENDED_SYS_STATE",
                           t=ld[0], now=now) if ld else F("UNKNOWN", reason=stale(245)))
    ss = fresh(1)
    batt = struct.unpack("<b", ss[2].ljust(31, b"\0")[30:31])[0] if ss else None
    f["battery_percent"] = (F("OBSERVED", float(batt), message="SYS_STATUS.battery_remaining", t=ss[0], now=now)
                            if ss and 0 <= batt <= 100 else F("UNKNOWN", reason="BATTERY_NOT_REPORTED" if ss else stale(1)))
    return f


# --------------------------------------------------------------------------------------------- observations
def observe(observer: LinkObserver, *, now: float, now_mono: float | None = None, sequence, contexts: dict | None = None,
            completion: dict | None = None, recording_ended: bool = False) -> dict:
    """Records of every bound vehicle at wall time ``now``.

    Returns {"records": [...], "status": {vid: {...}}}: for each vehicle with an accreditable class, a
    ``vehicle-telemetry/1`` record and, when its task context is given, the accredited task snapshot. A vehicle whose
    class is UNKNOWN produces no record: only its status, with the reasons."""
    records, status = [], {}
    for vid, v in observer.vehicles.items():
        cls, reasons, check = observer.vehicle_class(vid, now=now, now_mono=now_mono)
        link = observer.link_report(vid, now=now)
        status[vid] = {"class": cls, "reasons": reasons, "frames": v.frames, "link": link}
        if cls == "UNKNOWN":
            continue
        if v.frames == 0:
            status[vid]["reasons"] = ["NO_FRAMES_FROM_BOUND_SYSID"]
            continue
        provenance = PROVENANCE[cls]
        fields = telemetry_fields(observer, vid, now=now)
        used = [datetime.fromisoformat(x["received_utc"]).timestamp() for x in fields.values()
                if x["class"] == "OBSERVED" and "received_utc" in x]
        observed_at = min(used) if used else v.last
        ctx = (contexts or {}).get(vid)
        evidence = {"schema": SCHEMA, "source_class": cls, "source_reason": observer.reason, "fields": fields,
                    "link": link, "live_check": check, "instant_utc": _utc(now), "max_field_age_s": MAX_FIELD_AGE_S,
                    "observed_at_rule": "oldest receipt among the observed values" if used else "newest frame",
                    "commands_sent": 0, "execution_authorized": False}
        records.append(mo.make("VEHICLE_STATE", provenance=provenance, clock=mo.utc_clock(_utc(observed_at), "TLOG_RECEIPT"),
                               mission_id=ctx and ctx["mission_id"], execution_id=ctx and ctx["execution_id"],
                               vehicle_id=vid, task_id=ctx and ctx["task_id"], plan_sha256=ctx and ctx["plan_sha256"],
                               manifest_sha256=ctx and ctx["manifest_sha256"], plan_version=ctx and ctx["plan_version"],
                               sequence=sequence(), source=observer.source_ref,
                               payload={"profile": PROFILE, "observer": evidence}))
        if ctx is not None:
            if ctx["binding"]["sysid"] != v.binding["sysid"]:
                raise ValueError(f"{vid}: task context bound to SYSID {ctx['binding']['sysid']}, link to {v.binding['sysid']}")
            s = observer.frame_summary(vid, until=now)
            s["recording_ended"] = recording_ended and cls == "REPLAY"
            records.append(to.snapshot(ctx, s, now=now, provenance=provenance, source=observer.source_ref,
                                       sequence=sequence(), completion_evidence=(completion or {}).get(vid),
                                       live_check=check if cls == "LIVE" else None))
    return {"records": records, "status": status}


def replay_execution(mission_dir: Path, run_dir: Path, telemetry_root: Path, *, at_utc: str, seq) -> dict:
    """The sealed tlogs of a recorded REAL_SITL execution through this link layer, at one instant: one source per
    vehicle tlog, the run's own bindings, the accredited task contexts and completion evidence."""
    run = json.loads((Path(run_dir) / "run.json").read_bytes())
    man = json.loads((Path(mission_dir) / "manifest.json").read_bytes())
    t = datetime.fromisoformat(at_utc).timestamp()
    out = {"records": [], "status": {}}
    for entry in man["vehicles"]:
        vid = entry["vehicle_id"]
        binding = run["vehicles"][vid]["binding"]
        src = TlogReplay(Path(telemetry_root) / run["execution_id"] / f"{vid}.tlog")
        obs = LinkObserver({vid: binding}, source_class=src.source_class, source_ref=src.ref(), reason=src.reason)
        last = None
        for wall, mono, frame in src:
            if wall > t:
                break
            obs.ingest(wall, mono, frame)
            last = wall
        if last is None:
            raise NotObservable(f"CUT_BEFORE_RECORDING {vid}")
        ctx = to.task_context(mission_dir, vid, execution_id=run["execution_id"], binding=binding)
        comp = to.recorded_completion(run_dir, telemetry_root, vid)
        ended = t > max(w for w, _m, _f in src) + MAX_FIELD_AGE_S
        r = observe(obs, now=t, sequence=seq, contexts={vid: ctx}, completion={vid: comp} if comp else None,
                    recording_ended=ended)
        out["records"] += r["records"]
        out["status"].update(r["status"])
    return out


# ------------------------------------------------------------------------------------------ SafeFlight view
def safeflight_view(records: list[dict], *, session_id: str, aliases: dict | None = None,
                    as_of: float | None = None) -> dict:
    """``safeflight.supervisor-view/2`` with the ``tfg.safeflight-observation/1`` extension, from this module's
    records. Never a ``mission`` extension: an observation is not the historical execution record.

    The view timestamp is the newest observed field, or ``as_of`` (the observation instant) when given; it is
    never earlier than the data it carries."""
    aliases = sm.DEFAULT_ALIASES if aliases is None else aliases
    telemetry = {r["vehicle_id"]: r for r in records if r["payload"].get("profile") == PROFILE}
    tasks = {r["vehicle_id"]: r for r in records if to.is_snapshot(r)}
    if not telemetry:
        raise NotObservable("NO_ACCREDITABLE_OBSERVATION")
    classes = {r["payload"]["observer"]["source_class"] for r in telemetry.values()}
    if len(classes) != 1:
        raise NotObservable(f"MIXED_SOURCE_CLASSES {sorted(classes)}: one view, one class")
    cls = classes.pop()
    vehicles, ext_vehicles, newest = [], [], 0.0
    for vid, r in sorted(telemetry.items()):
        f = r["payload"]["observer"]["fields"]
        task = tasks.get(vid)
        tf = task["payload"]["observer"]["fields"] if task else None
        state = tf["task_state"]["value"] if tf and tf["task_state"]["class"] != "UNKNOWN" else "UNKNOWN"
        obs_times = [datetime.fromisoformat(x["received_utc"]).timestamp() for x in f.values()
                     if x["class"] == "OBSERVED" and "received_utc" in x]
        stamp = max(obs_times) if obs_times else datetime.fromisoformat(r["clock"]["utc"]).timestamp()
        newest = max(newest, stamp)
        val = lambda k: f[k]["value"] if f[k]["class"] == "OBSERVED" else None   # noqa: E731
        mode = val("mode")
        item = {"vehicle_id": aliases.get(vid, vid), "state": state, "timestamp": _utc(stamp),
                "position": val("position"), "trajectory": [],
                "mode": mode if mode in VIEW_MODES else ("UNKNOWN" if f["mode"]["class"] == "OBSERVED" else None),
                "armed": val("armed"), "relative_altitude_m": val("altitude_relative_home_m"),
                "horizontal_speed_mps": (val("velocity_mps") or {}).get("horizontal"),
                "vertical_up_mps": (val("velocity_mps") or {}).get("up"),
                "errors": [f"{k}: {x['reason']}" for k, x in sorted(f.items()) if x["class"] == "UNKNOWN"][:100]}
        if task:
            item["plan"] = {"id": f"{task['mission_id']}/{task['vehicle_id']}", "sha256": task["plan_sha256"]}
        vehicles.append(item)
        link = r["payload"]["observer"]["link"]
        ext_vehicles.append({"vehicle_id": vid, "view_id": aliases.get(vid, vid), "sysid": link["sysid"],
                             "component": link["component"], "provenance": r["provenance"],
                             "data_domain": r["data_domain"], "observation_event_id": r["event_id"],
                             "task_event_id": task and task["event_id"],
                             "task_state": {"value": state, "class": tf["task_state"]["class"] if tf else "UNKNOWN",
                                            "rule": tf["task_state"].get("rule") if tf else "NO_TASK_CONTEXT"},
                             "field_classes": {k: x["class"] for k, x in sorted(f.items())},
                             "altitudes": {"msl_m": val("altitude_msl_m"),
                                           "relative_home_m": val("altitude_relative_home_m"),
                                           "agl_m": val("altitude_agl_m"),
                                           "agl_source": f["altitude_agl_m"].get("message") or f["altitude_agl_m"].get("reason")},
                             "attitude_deg": val("attitude_deg"), "heading_deg": val("heading_deg"),
                             "battery_percent": val("battery_percent"), "landed_state": val("landed_state"),
                             "link": {k: link[k] for k in ("heartbeat_age_s", "heartbeat_losses", "duplicates",
                                                           "lost_estimate", "crc_errors", "reboots", "delayed_dropped")}})
    first = next(iter(telemetry.values()))
    if as_of is not None:
        if as_of < newest:
            raise NotObservable(f"AS_OF_BEFORE_DATA {_utc(as_of)} < {_utc(newest)}")
        newest = as_of
    return {"schema": "safeflight.supervisor-view/2", "run_id": f"OBS-{session_id}", "timestamp": _utc(newest),
            "vehicles": vehicles,
            "observation": {"schema": VIEW_EXTENSION, "source_class": cls, "live": cls == "LIVE",
                            "mission_id": first["mission_id"], "execution_id": first["execution_id"],
                            "is_execution_record": False, "authority": "NONE", "commands_sent": 0,
                            "execution_authorized": False, "vehicles": ext_vehicles}}


VIEW_KEYS = {"schema", "run_id", "timestamp", "vehicles", "observation"}
EXT_KEYS = {"schema", "source_class", "live", "mission_id", "execution_id", "is_execution_record", "authority",
            "commands_sent", "execution_authorized", "vehicles"}
OBS_EXCHANGE_KEYS = {"schema", "content_sha256", "content", "live_telemetry", "authority"}
CONTENT = {"LIVE": "LIVE_OBSERVATION", "REPLAY": "REPLAY_OBSERVATION", "SYNTHETIC": "SYNTHETIC_OBSERVATION"}


def read_view(doc: dict) -> dict:
    """Strict reader of an observation view (what SafeFlight must check besides its own adapter rules)."""
    def bad(why):
        raise NotObservable(f"OBSERVATION_VIEW_REJECTED: {why}")
    if not isinstance(doc, dict) or doc.get("schema") != "safeflight.supervisor-view/2":
        bad("VIEW_SCHEMA")
    if "mission" in doc:
        bad("CARRIES_A_MISSION_RECORD: an observation is never the historical execution")
    if set(doc) - {"exchange"} != VIEW_KEYS:
        bad(f"VIEW_FIELDS {sorted((set(doc) - {'exchange'}) ^ VIEW_KEYS)}")
    ext = doc["observation"]
    if not isinstance(ext, dict) or ext.get("schema") != VIEW_EXTENSION:
        bad("EXTENSION_SCHEMA")
    if set(ext) - {"replay_clock"} != EXT_KEYS:
        bad(f"EXTENSION_FIELDS {sorted((set(ext) - {'replay_clock'}) ^ EXT_KEYS)}")
    if ext["source_class"] not in CONTENT:
        bad(f"SOURCE_CLASS {ext['source_class']!r} (UNKNOWN is never published)")
    if ext["live"] is not (ext["source_class"] == "LIVE"):
        bad("LIVE_FLAG")
    if ext["authority"] != "NONE" or ext["commands_sent"] != 0 or ext["execution_authorized"] is not False \
            or ext["is_execution_record"] is not False:
        bad("CLAIMS_AUTHORITY_OR_EXECUTION")
    if not doc["run_id"].startswith("OBS-"):
        bad("RUN_ID_NOT_AN_OBSERVATION_SESSION")
    if len(ext["vehicles"]) != len(doc["vehicles"]):
        bad("VEHICLE_COUNT")
    for item, e in zip(doc["vehicles"], ext["vehicles"]):
        if item["vehicle_id"] != e["view_id"]:
            bad("VEHICLE_ORDER")
        if item["state"] not in TASK_STATES or item["state"] != e["task_state"]["value"]:
            bad(f"STATE {item['state']!r}")
        if item["state"] == "COMPLETED" and (ext["source_class"] == "SYNTHETIC" or e["task_state"]["class"] != "DERIVED"
                                             or e["task_event_id"] is None):
            bad("COMPLETED_WITHOUT_THE_COMPLETION_CONTRACT")
        if e["provenance"] != PROVENANCE[ext["source_class"]]:
            bad("PROVENANCE")
        if e["altitudes"]["agl_m"] is not None and e["field_classes"].get("altitude_agl_m") != "OBSERVED":
            bad("AGL_NOT_OBSERVED")
    if "replay_clock" in ext:
        try:
            check_replay_clock(doc)
        except (KeyError, TypeError, ValueError) as exc:
            bad(f"REPLAY_CLOCK {type(exc).__name__}: {str(exc)[:120]}")
    return {"source_class": ext["source_class"], "run_id": doc["run_id"], "timestamp": doc["timestamp"],
            "vehicles": {e["vehicle_id"]: e["task_state"]["value"] for e in ext["vehicles"]}}


# ------------------------------------------------------------------------------- replay publication clock
REPLAY_CLOCK = "tfg.replay-clock/1"
MAX_REPLAY_SPEED = 100.0


def _ts(value: str) -> float:
    return sm._when(value).timestamp()


def replay_time(event_ts: float, *, event_origin: float, replay_origin: float, speed: float) -> float:
    """Publication instant of an event instant: replay_origin + (event - event_origin) / speed, in microseconds."""
    return round((replay_origin + (event_ts - event_origin) / speed) * 1e6) / 1e6


def rebase_view(view: dict, *, event_origin: float, replay_origin: float, speed: float) -> dict:
    """The same REPLAY view on the publication clock of a paced replay, so that a reader that judges freshness with
    its own wall clock sees it as current while it is being replayed. Every original event instant is kept in the
    ``replay_clock`` block and a reader can recompute each publication instant from it (``check_replay_clock``)."""
    ext = view["observation"]
    if ext["source_class"] != "REPLAY":
        raise NotObservable("REPLAY_CLOCK_ONLY_FOR_REPLAY: live and synthetic views keep their own instants")
    if not (0 < speed <= MAX_REPLAY_SPEED):
        raise NotObservable(f"REPLAY_SPEED {speed}")
    out = copy.deepcopy(view)
    at = lambda v: _utc(replay_time(_ts(v), event_origin=event_origin, replay_origin=replay_origin, speed=speed))  # noqa: E731
    events = {}
    for item, e in zip(out["vehicles"], out["observation"]["vehicles"]):
        events[e["vehicle_id"]] = item["timestamp"]
        item["timestamp"] = at(item["timestamp"])
    out["observation"]["replay_clock"] = {
        "schema": REPLAY_CLOCK, "publication_clock": "REPLAY_SCHEDULE", "speed": speed,
        "event_origin_utc": _utc(event_origin), "replay_origin_utc": _utc(replay_origin),
        "event_utc": view["timestamp"], "vehicles_event_utc": events,
        "meaning": "timestamps are publication instants of a replay; the *_event_utc values are when it happened"}
    out["timestamp"] = at(view["timestamp"])
    return out


def check_replay_clock(doc: dict) -> dict:
    """A rebased view must let its reader recover every original instant and recompute every publication instant."""
    ext = doc["observation"]
    c = ext["replay_clock"]
    if ext["source_class"] != "REPLAY":
        raise ValueError("only a REPLAY view is rebased")
    keys = {"schema", "publication_clock", "speed", "event_origin_utc", "replay_origin_utc", "event_utc",
            "vehicles_event_utc", "meaning"}
    if set(c) != keys or c["schema"] != REPLAY_CLOCK or c["publication_clock"] != "REPLAY_SCHEDULE":
        raise ValueError("fields or schema")
    speed = c["speed"]
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 < speed <= MAX_REPLAY_SPEED:
        raise ValueError("speed")
    eo, ro = _ts(c["event_origin_utc"]), _ts(c["replay_origin_utc"])
    when = lambda v: replay_time(_ts(v), event_origin=eo, replay_origin=ro, speed=speed)  # noqa: E731
    if abs(when(c["event_utc"]) - _ts(doc["timestamp"])) > 2e-6:
        raise ValueError("view timestamp is not the replay instant of event_utc")
    ids = [e["vehicle_id"] for e in ext["vehicles"]]
    if sorted(c["vehicles_event_utc"]) != sorted(ids):
        raise ValueError("vehicles_event_utc does not name exactly the observed vehicles")
    for item, vid in zip(doc["vehicles"], ids):
        ev = c["vehicles_event_utc"][vid]
        if _ts(ev) > _ts(c["event_utc"]) + 1e-6 or _ts(ev) < eo - MAX_FIELD_AGE_S:
            raise ValueError(f"{vid} event instant outside the replayed window")
        if abs(when(ev) - _ts(item["timestamp"])) > 2e-6:
            raise ValueError(f"{vid} timestamp is not the replay instant of its event")
    return c


def seal_view(view: dict) -> dict:
    read_view(view)
    doc = copy.deepcopy({k: v for k, v in view.items() if k != "exchange"})
    cls = doc["observation"]["source_class"]
    doc["exchange"] = {"schema": VIEW_EXCHANGE, "content_sha256": _sha_bytes(sx.canonical(doc)),
                       "content": CONTENT[cls], "live_telemetry": cls == "LIVE", "authority": "NONE"}
    return doc


def parse_view(data: bytes) -> dict:
    """Reader of observation.json: integrity block, then read_view. A current.json document is refused here, and an
    observation document is refused by safeflight_exchange.parse: the two files cannot be confused."""
    if len(data) > sx.MAX_BYTES:
        raise NotObservable("FILE_TOO_LARGE")
    try:
        doc = json.loads(data.decode("utf-8"), parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    except (UnicodeDecodeError, ValueError) as exc:
        raise NotObservable(f"NOT_COMPLETE_JSON: {str(exc)[:120]}") from None
    ex = doc.get("exchange") if isinstance(doc, dict) else None
    if not isinstance(ex, dict) or ex.get("schema") != VIEW_EXCHANGE or set(ex) != OBS_EXCHANGE_KEYS:
        raise NotObservable("OBSERVATION_EXCHANGE_SCHEMA")
    if _sha_bytes(sx.canonical(doc)) != ex["content_sha256"]:
        raise NotObservable("CONTENT_HASH_MISMATCH")
    view = read_view(doc)
    cls = view["source_class"]
    if ex["content"] != CONTENT[cls] or ex["live_telemetry"] is not (cls == "LIVE") or ex["authority"] != "NONE":
        raise NotObservable("EXCHANGE_LABELS")
    return doc


def publish_view(directory, view: dict, *, access: str | None = None) -> dict:
    """``<exchange dir>/observation.json``, with the same atomic replacement and access rules as current.json."""
    directory = sx.exchange_dir(directory)
    mode = sx.file_mode(access)
    doc = seal_view(view)
    data = sx.document_bytes(doc)
    path = directory / OBSERVATION_FILE
    if path.exists():
        try:
            prev = parse_view(path.read_bytes())
        except NotObservable:
            prev = None
        if prev is not None and sm._when(doc["timestamp"]) <= sm._when(prev["timestamp"]):
            if prev["exchange"]["content_sha256"] == doc["exchange"]["content_sha256"]:
                return {"status": "UNCHANGED", "path": str(path)}
            raise NotObservable(f"OLDER_THAN_PUBLISHED: {doc['timestamp']} <= {prev['timestamp']}")
    sx._replace_atomically(directory, data, mode, name=OBSERVATION_FILE, validate=parse_view)
    return {"status": "PUBLISHED", "path": str(path), "content": doc["exchange"]["content"],
            "timestamp": doc["timestamp"], "content_sha256": doc["exchange"]["content_sha256"],
            "file_sha256": _sha_bytes(data), "bytes": len(data), **sx._mode_report(path, mode)}


# -------------------------------------------------------------------------------------------------------- CLI
def _bindings(values: list[str]) -> dict:
    """vehicle_id=SYSID:VehicleClass"""
    out = {}
    for v in values:
        vid, _, rest = v.partition("=")
        sysid, _, cls = rest.partition(":")
        if not vid or not sysid.isdigit() or cls not in ("ArduCopter", "ArduRover"):
            raise SystemExit(f"--bind {v!r}: expected vehicle_id=SYSID:ArduCopter|ArduRover")
        out[vid] = {"sysid": int(sysid), "vehicle_class": cls}
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m mission_control.observation.live")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="observe a sealed REAL_SITL execution through the link layer at one instant")
    rp.add_argument("--mission", required=True)
    rp.add_argument("--run", required=True)
    rp.add_argument("--telemetry", required=True)
    rp.add_argument("--at", required=True, help="UTC instant of the cut (ISO 8601 with zone)")
    rp.add_argument("--out", required=True, help="new directory for timeline.jsonl")
    rp.add_argument("--exchange-dir")
    rp.add_argument("--file-access", choices=sorted(sx.FILE_ACCESS))
    ls = sub.add_parser("listen", help="receive MAVLink on a UDP port (receive-only) and observe for a while")
    ls.add_argument("--udp", required=True, help="HOST:PORT to bind (where SITL/MAVProxy sends; e.g. 127.0.0.1:14560)")
    ls.add_argument("--bind", action="append", required=True, help="vehicle_id=SYSID:ArduCopter|ArduRover")
    ls.add_argument("--mission")
    ls.add_argument("--execution")
    ls.add_argument("--duration", type=float, default=10.0)
    ls.add_argument("--interval", type=float, default=1.0)
    ls.add_argument("--out", required=True, help="new directory: recording.tlog, timeline.jsonl, status.json")
    ls.add_argument("--exchange-dir")
    ls.add_argument("--file-access", choices=sorted(sx.FILE_ACCESS))
    a = p.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=False)
    seq = to_sequencer()
    if a.cmd == "replay":
        r = replay_execution(Path(a.mission), Path(a.run), Path(a.telemetry), at_utc=a.at, seq=seq)
        session = f"REPLAY-{json.loads((Path(a.run) / 'run.json').read_bytes())['execution_id']}"
    else:
        host, _, port = a.udp.rpartition(":")
        bindings = _bindings(a.bind)
        contexts = None
        if a.mission:
            if not a.execution:
                raise SystemExit("--mission needs --execution")
            contexts = {vid: to.task_context(Path(a.mission), vid, execution_id=a.execution, binding=b)
                        for vid, b in bindings.items()}
        r = listen(host, int(port), bindings, duration=a.duration, interval=a.interval, record=out / "recording.tlog",
                   contexts=contexts, seq=seq, exchange_dir=a.exchange_dir, access=a.file_access)
    summary = mo.write_timeline(out / "timeline.jsonl", r["records"], scenario={"command": a.cmd}) if r["records"] else None
    (out / "status.json").write_text(json.dumps(r["status"], indent=2, sort_keys=True) + "\n")
    published = None
    if a.cmd == "replay" and a.exchange_dir and r["records"]:
        published = publish_view(a.exchange_dir, safeflight_view(r["records"], session_id=session), access=a.file_access)
    print(json.dumps({"records": len(r["records"]), "timeline": summary and summary["timeline_sha256"],
                      "classes": {k: v["class"] for k, v in r["status"].items()},
                      "published": published or r.get("published")}, indent=2))
    return 0


def to_sequencer():
    from mission_control.observation.adapter import Sequencer
    return Sequencer()


def listen(host: str, port: int, bindings: dict, *, duration: float, interval: float, record: Path, seq,
           contexts: dict | None = None, exchange_dir=None, access: str | None = None, on_ready=None) -> dict:
    """Receive for ``duration`` seconds; every ``interval`` take one observation of every vehicle (and publish the
    view when an exchange directory is given). Receive-only: the socket is never written."""
    src = UdpListener(host, port, record=record)
    if on_ready:
        on_ready(src.port)
    obs = LinkObserver(bindings, source_class=src.source_class, source_ref=src.ref(), reason=src.reason)
    records, status, published, skipped = [], {}, None, []
    session = f"LIVE-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}"
    end = time.monotonic() + duration
    try:
        while time.monotonic() < end:
            for wall, mono, data in src.receive(min(interval, max(0.0, end - time.monotonic()))):
                obs.ingest(wall, mono, data)
            obs.source_ref = src.ref()
            r = observe(obs, now=time.time(), now_mono=time.monotonic(), sequence=seq, contexts=contexts)
            records += r["records"]
            status = r["status"]
            if exchange_dir and r["records"]:
                try:
                    published = publish_view(exchange_dir, safeflight_view(r["records"], session_id=session), access=access)
                except NotObservable as exc:          # no newer frame since the last publication, mixed classes...
                    skipped.append(str(exc)[:200])
    finally:
        src.close()
    return {"records": records, "status": status, "published": published, "not_published": skipped}


if __name__ == "__main__":
    sys.exit(main())
