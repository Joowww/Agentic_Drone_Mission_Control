import struct

from mission_control.interfaces.web.live import Telemetry, TlogReader


def v2(sysid, msgid, payload, signed=False):
    body = bytes([0xFD, len(payload), 1 if signed else 0, 0, 0, sysid, 1]) + msgid.to_bytes(3, "little") + payload
    return body + b"\0\0" + (b"\0" * 13 if signed else b"")


def v1(sysid, msgid, payload):
    return bytes([0xFE, len(payload), 0, sysid, 1, msgid]) + payload + b"\0\0"


def rec(frame, us=0):
    return struct.pack(">Q", us) + frame


def position(ms, lat, lon, rel_mm, vx=300, vy=400):
    return struct.pack("<IiiiihhhH", ms, int(lat * 1e7), int(lon * 1e7), 0, rel_mm, vx, vy, 0, 0)


def heartbeat(armed, mav_type=2):
    return struct.pack("<IBBBBB", 4, mav_type, 3, 0x80 if armed else 0, 4, 3)


def test_reads_positions_and_armed_state_incrementally(tmp_path):
    f = tmp_path / "drone_01.tlog"
    data = (rec(v2(1, 33, position(400, 0, 0, 0)))                      # before the GPS fix: not a position
            + rec(v2(1, 0, heartbeat(False))) + rec(v2(1, 33, position(1000, -35.1, 149.2, 0)))
            + b"\x00"                                                     # stray byte: resynchronised
            + rec(v2(1, 33, position(1200, -35.1, 149.2, 100)))           # < 0.5 s after the previous: skipped
            + rec(v1(1, 0, heartbeat(True))) + rec(v2(255, 0, heartbeat(False, 6)))   # GCS heartbeat ignored
            + rec(v2(1, 33, position(2000, -35.2, 149.3, 5000), signed=True)))
    tail = rec(v2(1, 33, position(3000, -35.3, 149.4, 4000)))
    f.write_bytes(data + tail[:15])                                       # last frame still being written
    r = TlogReader(f)
    r.update()
    assert [s["t"] for s in r.samples] == [1.0, 2.0]
    assert r.samples[1] == {"t": 2.0, "lat": -35.2, "lon": 149.3, "alt": 5.0, "speed": 5.0}
    assert r.armed is True and r.was_armed is True
    f.write_bytes(data + tail + rec(v2(1, 0, heartbeat(False))))
    r.update()
    assert [s["alt"] for s in r.samples] == [0.0, 5.0, 4.0]
    assert r.armed is False and r.was_armed is True


def test_view_lists_each_vehicle_and_its_landing(tmp_path):
    d = tmp_path / "EXE-0123456789ab"
    d.mkdir()
    (d / "drone_01.tlog").write_bytes(rec(v2(1, 33, position(1000, -35.1, 149.2, 0))))
    (d / "drone_01.completion.json").write_text('{"final_state": {"on_ground": true}}')
    (d / "rover_01.tlog").write_bytes(b"")
    view = Telemetry(tmp_path).view("EXE-0123456789ab")
    assert view["vehicles"]["drone_01"]["landed"] is True and len(view["vehicles"]["drone_01"]["samples"]) == 1
    assert view["vehicles"]["rover_01"] == {"armed": None, "was_armed": False, "landed": False, "samples": []}
    assert Telemetry(tmp_path).view("EXE-ffffffffffff")["vehicles"] == {}
