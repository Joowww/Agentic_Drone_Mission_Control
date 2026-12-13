"""Live telemetry for the monitor, read from the .tlog files the SITL executor writes while it flies.

A .tlog is a sequence of records: an 8-byte big-endian timestamp (µs) followed by one MAVLink v1 or v2 frame.
Only two messages are decoded: GLOBAL_POSITION_INT (position, height above home, ground speed) and HEARTBEAT
(armed flag). Reading is incremental: each file is parsed from where the previous call stopped. Read-only.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path

GCS_SYSID = 255
MSG_HEARTBEAT, MSG_POSITION = 0, 33
SAMPLE_S = 0.5          # one position sample every half second of autopilot time


class TlogReader:
    def __init__(self, path: Path):
        self.path = path
        self.offset = 0
        self.samples: list[dict] = []
        self.armed: bool | None = None
        self.was_armed = False
        self.last_t: float | None = None

    def update(self) -> None:
        try:
            with self.path.open("rb") as f:
                f.seek(self.offset)
                data = f.read()
        except OSError:
            return
        i, n = 0, len(data)
        while i + 8 < n:
            if data[i + 8] not in (0xFD, 0xFE):      # not a record start: resynchronise byte by byte
                i += 1
                continue
            frame = _frame(data, i + 8)
            if frame is None:                         # frame still being written: read it next time
                break
            size, sysid, msgid, payload = frame
            if sysid != GCS_SYSID:
                self._message(msgid, payload)
            i += 8 + size
        self.offset += i

    def _message(self, msgid: int, payload: bytes) -> None:
        if msgid == MSG_HEARTBEAT:
            p = payload.ljust(9, b"\0")
            if p[4] == 6:                             # a ground station's heartbeat, not the vehicle's
                return
            self.armed = bool(p[6] & 0x80)
            self.was_armed = self.was_armed or self.armed
        elif msgid == MSG_POSITION:
            p = payload.ljust(28, b"\0")
            boot_ms, lat, lon, _alt, rel, vx, vy, _vz, _hdg = struct.unpack("<IiiiihhhH", p)
            if lat == 0 and lon == 0:                 # no GPS fix yet: not a position
                return
            t = boot_ms / 1000
            if self.last_t is not None and t - self.last_t < SAMPLE_S:
                return
            self.last_t = t
            self.samples.append({"t": round(t, 1), "lat": lat / 1e7, "lon": lon / 1e7, "alt": round(rel / 1000, 2),
                                 "speed": round(math.hypot(vx, vy) / 100, 2)})


def _frame(data: bytes, j: int):
    """(size, sysid, msgid, payload) of the MAVLink frame at j, or None if there is no whole frame there."""
    if j + 8 > len(data):
        return None
    magic = data[j]
    if magic == 0xFE:                                    # v1: magic len seq sys comp msgid payload crc2
        ln = data[j + 1]
        size = 6 + ln + 2
        if j + size > len(data):
            return None
        return size, data[j + 3], data[j + 5], data[j + 6:j + 6 + ln]
    if magic == 0xFD:                                    # v2: magic len incompat compat seq sys comp msgid3 payload crc2 [sig13]
        ln, incompat = data[j + 1], data[j + 2]
        size = 10 + ln + 2 + (13 if incompat & 1 else 0)
        if j + size > len(data):
            return None
        msgid = data[j + 7] | data[j + 8] << 8 | data[j + 9] << 16
        return size, data[j + 5], msgid, data[j + 10:j + 10 + ln]
    return None


class Telemetry:
    """Per-execution readers, kept between calls so each poll only parses what is new."""

    def __init__(self, root: Path):
        self.root = root
        self.readers: dict[Path, TlogReader] = {}

    def view(self, execution_id: str) -> dict:
        d = self.root / execution_id
        vehicles = {}
        for tlog in sorted(d.glob("*.tlog")) if d.is_dir() else []:
            r = self.readers.setdefault(tlog, TlogReader(tlog))
            r.update()
            vid = tlog.stem
            final = _load(d / f"{vid}.completion.json").get("final_state") or {}
            vehicles[vid] = {"armed": r.armed, "was_armed": r.was_armed, "landed": bool(final.get("on_ground")),
                             "samples": r.samples}
        return {"execution_id": execution_id, "vehicles": vehicles}


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
