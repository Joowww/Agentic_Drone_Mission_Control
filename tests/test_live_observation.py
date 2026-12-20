"""Read-only MAVLink observation (mission_control.observation.live): link layer, provenance, telemetry fields,
reuse of the accredited task observer, SafeFlight observation view and the boundaries that keep it from commanding."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import socket
import threading
import time

import pytest

from mission_control.supervisor import adaptation_bridge
from mission_control.observation import adapter as observation_adapter
from mission_control.observation import live as lo
from mission_control.observation.safeflight import exchange as sx
from mission_control.observation import task_observer as to
from mission_control.observation.mission_story import tlog_frames
from mission_control.observation.adapter import Sequencer
from tests import test_safeflight_mission_snapshot as base

ROOT = Path(__file__).resolve().parents[1]
MISSION, FLIGHT, RUN = base.MISSION, base.FLIGHT, base.RUN
TELEMETRY = FLIGHT / "telemetry"
EXE = "EXE-240672bc97e8"
D1 = {"sysid": 1, "vehicle_class": "ArduCopter"}
D2 = {"sysid": 2, "vehicle_class": "ArduCopter"}
T0 = 1_800_000_000.0                                   # synthetic wall times (2027-01-15)


class Emitter:
    """Builds MAVLink 2 receptions with per-(SYSID, component) sequence numbers."""

    def __init__(self):
        self.seq = {}

    def __call__(self, t, kind, sysid=1, compid=1, seq=None, **v):
        n = self.seq.get((sysid, compid), 0) if seq is None else seq
        self.seq[(sysid, compid)] = n + 1
        msgid, p = lo.payload_for(kind, **v)
        return t, lo.encode(msgid, p, sysid=sysid, compid=compid, seq=n)


def state(e, t, *, sysid=1, boot, lat=-35.36339685, lon=149.16507217, rel=0.0, armed=False, landed=1, mav_type=2,
          custom_mode=4, unix=None):
    out = [e(t, "HEARTBEAT", sysid, armed=armed, mav_type=mav_type, custom_mode=custom_mode),
           e(t, "GLOBAL_POSITION_INT", sysid, boot_s=boot, lat=lat, lon=lon, alt_msl_m=584.0 + rel, rel_alt_m=rel,
             vn=1.0, ve=0.0, vup=0.5 if armed else 0.0, hdg_cdeg=9000),
           e(t, "ATTITUDE", sysid, boot_s=boot, roll=1.0, pitch=-2.0, yaw=90.0),
           e(t, "SYS_STATUS", sysid, battery_remaining=87),
           e(t, "GPS_RAW_INT", sysid, fix_type=3, satellites=12),
           e(t, "EXTENDED_SYS_STATE", sysid, landed_state=landed)]
    if unix is not None:
        out.append(e(t, "SYSTEM_TIME", sysid, unix_s=unix, boot_s=boot))
    return out


def observe(receptions, bindings, *, now, cls="SYNTHETIC", contexts=None, now_mono=None, monos=None):
    feed = lo.SyntheticFeed(receptions)
    obs = lo.LinkObserver(bindings, source_class=cls, source_ref=feed.ref(), reason=feed.reason)
    for i, (wall, _m, frame) in enumerate(feed):
        obs.ingest(wall, monos[i] if monos else None, frame)
    return obs, lo.observe(obs, now=now, now_mono=now_mono, sequence=Sequencer(), contexts=contexts)


def ctx(vid="drone_01", binding=D1, exe="EXE-0123456789ab"):
    return to.task_context(MISSION, vid, execution_id=exe, binding=binding)


def by(records, vid, profile):
    return next(r for r in records if r["vehicle_id"] == vid and r["payload"]["profile"] == profile)


TEL, TASK = lo.PROFILE, adaptation_bridge.PROFILE


# ------------------------------------------------------------------ framing

def test_frames_round_trip_and_crc_is_checked():
    msgid, p = lo.payload_for("HEARTBEAT", armed=True, custom_mode=4)
    frame = lo.encode(msgid, p, sysid=3, compid=1, seq=9)
    (f,), junk = lo.split_frames(b"xx" + frame)
    assert (f["sysid"], f["compid"], f["seq"], f["msgid"], f["crc_ok"], junk) == (3, 1, 9, 0, True, 2)
    broken = bytearray(frame)
    broken[12] ^= 0xFF
    assert lo.split_frames(bytes(broken))[0][0]["crc_ok"] is False


def test_real_sitl_tlog_frames_all_pass_the_crc():
    data = (TELEMETRY / EXE / "drone_01.tlog").read_bytes()
    checked = [f for _t, raw in lo.tlog_records(data) for f in lo.split_frames(raw)[0] if f["crc_ok"] is not None]
    assert len(checked) > 3000 and all(f["crc_ok"] for f in checked)


# ------------------------------------------------------------------ replay of the sealed REAL_SITL flight

@pytest.mark.parametrize("at", ["2026-11-28T14:43:30+00:00", "2026-11-28T14:44:10+00:00", "2026-11-28T14:44:50+00:00"])
def test_replay_reuses_the_accredited_observer(at):
    """The task snapshot is task_observer's own: same classified fields as task_observer.recorded at the instant."""
    r = lo.replay_execution(MISSION, RUN, TELEMETRY, at_utc=at, seq=Sequencer())
    ref = {x["vehicle_id"]: x for x in to.recorded_execution(MISSION, RUN, TELEMETRY, at_utc=at, seq=Sequencer())}
    assert {v["class"] for v in r["status"].values()} == {"REPLAY"}
    for vid in ("drone_01", "drone_02", "rover_01"):
        task = by(r["records"], vid, TASK)
        assert task["provenance"] == "REPLAY_RECORDED_SITL" and to.is_snapshot(task)
        assert task["payload"]["observer"]["fields"] == ref[vid]["payload"]["observer"]["fields"]
        assert task["clock"] == ref[vid]["clock"]


def test_replay_telemetry_of_a_flying_drone():
    r = lo.replay_execution(MISSION, RUN, TELEMETRY, at_utc="2026-11-28T14:44:10+00:00", seq=Sequencer())
    f = by(r["records"], "drone_01", TEL)["payload"]["observer"]["fields"]
    assert f["mode"]["value"] == "GUIDED" and f["armed"]["value"] is True
    assert f["attitude_deg"]["class"] == "OBSERVED" and set(f["attitude_deg"]["value"]) == {"roll", "pitch", "yaw"}
    # altitudes stay separate; the SITL terrain report has no data, so there is no AGL
    assert f["altitude_msl_m"]["value"] > 500 and 0 < f["altitude_relative_home_m"]["value"] < 50
    assert f["altitude_agl_m"]["class"] == "UNKNOWN" and "not converted" in f["altitude_agl_m"]["reason"]
    link = by(r["records"], "drone_01", TEL)["payload"]["observer"]["link"]
    assert link["crc_errors"] == link["duplicates"] == link["lost_estimate"] == 0 and link["heartbeat_losses"] == 0


def test_landing_does_not_complete_a_task():
    """Between drone_01 disarming on the ground and the coordinator's RESULT, the task is UNKNOWN, not COMPLETED."""
    from datetime import datetime, timezone
    run = json.loads((RUN / "run.json").read_bytes())
    result_at = next(datetime.fromisoformat(d["at"]).timestamp() for d in run["decisions"]
                     if d["decision"] == "RESULT" and d["vehicle_id"] == "drone_01")
    armed_seen, disarm = False, None
    for ts, sid, msgid, p in tlog_frames(TELEMETRY / EXE / "drone_01.tlog"):
        if sid == 1 and msgid == 0 and p[5:6] == b"\x03":
            armed = bool(p[6] & 128)
            armed_seen |= armed
            if armed_seen and not armed:
                disarm = ts
                break
    assert disarm is not None and disarm + 0.5 < result_at
    at = datetime.fromtimestamp(disarm + 0.5, timezone.utc).isoformat()
    r = lo.replay_execution(MISSION, RUN, TELEMETRY, at_utc=at, seq=Sequencer())
    task = by(r["records"], "drone_01", TASK)["payload"]["observer"]["fields"]
    assert task["armed"]["value"] is False and task["task_state"]["value"] == "UNKNOWN"
    assert "not inferred as completed" in task["task_state"]["reason"]


def test_unsealed_or_altered_recordings_are_unknown(tmp_path):
    copy = tmp_path / "drone_01.tlog"
    copy.write_bytes((TELEMETRY / EXE / "drone_01.tlog").read_bytes())
    src = lo.TlogReplay(copy)
    assert src.source_class == "UNKNOWN" and "NOT_SEALED" in src.reason
    obs = lo.LinkObserver({"drone_01": D1}, source_class=src.source_class, source_ref=src.ref(), reason=src.reason)
    for w, m, f in src:
        obs.ingest(w, m, f)
    r = lo.observe(obs, now=time.time(), sequence=Sequencer())
    assert r["records"] == [] and r["status"]["drone_01"]["class"] == "UNKNOWN"
    (tmp_path / "SHA256SUMS").write_text("0" * 64 + "  drone_01.tlog\n")
    assert "SEAL_MISMATCH" in lo.TlogReplay(copy).reason


# ------------------------------------------------------------------ link layer on synthetic frames

def test_synthetic_frames_are_synthetic():
    e = Emitter()
    _o, r = observe(state(e, T0, boot=10), {"drone_01": D1}, now=T0 + 1, contexts={"drone_01": ctx()})
    assert {x["provenance"] for x in r["records"]} == {"SYNTHETIC"}
    task = by(r["records"], "drone_01", TASK)["payload"]["observer"]["fields"]
    assert task["task_state"]["value"] == "NOT_STARTED"                    # on ground, at the plan home, never armed


def test_vehicles_components_and_sysids_are_never_mixed():
    e = Emitter()
    rx = (state(e, T0, sysid=1, boot=10, lat=-35.3634, lon=149.1650) +
          state(e, T0, sysid=2, boot=20, lat=-35.3634, lon=149.1654, armed=True, landed=2, rel=7.0) +
          [e(T0, "GLOBAL_POSITION_INT", 1, compid=100, boot_s=10, lat=10.0, lon=10.0),      # camera component
           e(T0, "HEARTBEAT", 255, compid=190, autopilot=8),                                 # ground station
           e(T0, "SYS_STATUS", 9, battery_remaining=5)])                                     # unbound, not autopilot
    obs, r = observe(rx, {"drone_01": D1, "drone_02": D2}, now=T0 + 0.5)
    f1 = by(r["records"], "drone_01", TEL)["payload"]["observer"]["fields"]
    f2 = by(r["records"], "drone_02", TEL)["payload"]["observer"]["fields"]
    assert f1["position"]["value"] == {"lat": -35.3634, "lon": 149.165} and f1["armed"]["value"] is False
    assert f2["position"]["value"]["lon"] == 149.1654 and f2["altitude_relative_home_m"]["value"] == 7.0
    link = r["status"]["drone_01"]["link"]
    assert link["other_components"] == {"100": 1}
    assert link["unbound_sysids"] == {"9": {"frames": 1, "autopilot_heartbeat": False},
                                      "255": {"frames": 1, "autopilot_heartbeat": False}}
    with pytest.raises(ValueError, match="TWO_VEHICLES"):
        lo.LinkObserver({"a": D1, "b": D1}, source_class="SYNTHETIC", source_ref={})


def test_an_unbound_autopilot_makes_the_task_identity_unknown():
    e = Emitter()
    rx = state(e, T0, boot=10) + [e(T0, "HEARTBEAT", 7)]
    _o, r = observe(rx, {"drone_01": D1}, now=T0 + 0.5, contexts={"drone_01": ctx()})
    task = by(r["records"], "drone_01", TASK)["payload"]["observer"]["fields"]
    assert task["identity"]["class"] == "UNKNOWN" and "FOREIGN_AUTOPILOT_SYSIDS [7]" in task["identity"]["reason"]
    assert task["task_state"]["value"] == "UNKNOWN"


def test_duplicates_gaps_late_frames_and_delays():
    e = Emitter()
    a = e(T0, "HEARTBEAT")
    rx = [a, a]                                                             # duplicated datagram
    e.seq[(1, 1)] = 5                                                       # 4 frames lost
    rx += [e(T0 + 0.1, "GLOBAL_POSITION_INT", boot_s=10.0, lat=-35.36, lon=149.16)]
    rx += [e(T0 + 0.2, "ATTITUDE", seq=3, boot_s=9.9)]                      # behind the last sequence: late
    rx += [e(T0 + 0.3, "GLOBAL_POSITION_INT", seq=6, boot_s=9.5, lat=-35.37, lon=149.17)]   # older boot time: delayed
    obs, r = observe(rx, {"drone_01": D1}, now=T0 + 0.5)
    link = r["status"]["drone_01"]["link"]
    assert (link["duplicates"], link["lost_estimate"], link["out_of_order"], link["delayed_dropped"]) == (1, 4, 1, 1)
    f = by(r["records"], "drone_01", TEL)["payload"]["observer"]["fields"]
    assert f["position"]["value"] == {"lat": -35.36, "lon": 149.16} and f["attitude_deg"]["class"] == "UNKNOWN"


def test_reboot_clears_values_but_keeps_the_arm_history():
    e = Emitter()
    rx = state(e, T0, boot=300, armed=True, landed=2) + state(e, T0 + 1, boot=2, armed=False, landed=1)
    _o, r = observe(rx, {"drone_01": D1}, now=T0 + 1.5, contexts={"drone_01": ctx()})
    assert r["status"]["drone_01"]["link"]["reboots"] == 1
    task = by(r["records"], "drone_01", TASK)["payload"]["observer"]["fields"]
    assert task["task_state"]["value"] == "UNKNOWN"                         # armed before the reboot: not NOT_STARTED


def test_heartbeat_loss_and_stale_values():
    e = Emitter()
    rx = state(e, T0, boot=10, armed=True, landed=2) + [e(T0 + 4.5, "HEARTBEAT", armed=True)]
    _o, r = observe(rx, {"drone_01": D1}, now=T0 + 9, contexts={"drone_01": ctx()})
    link = r["status"]["drone_01"]["link"]
    assert link["heartbeat_losses"] == 1 and link["max_heartbeat_gap_s"] == 4.5 and link["heartbeat_age_s"] == 4.5
    f = by(r["records"], "drone_01", TEL)["payload"]["observer"]["fields"]
    assert f["armed"]["class"] == "UNKNOWN" and f["position"]["reason"] == "STALE"
    task = by(r["records"], "drone_01", TASK)["payload"]["observer"]["fields"]
    assert task["link"]["value"] == "DISCONNECTED" and task["task_state"]["value"] == "UNKNOWN"


def test_a_position_jump_is_not_observed():
    e = Emitter()
    rx = state(e, T0, boot=10) + [e(T0 + 0.2, "GLOBAL_POSITION_INT", boot_s=10.2, lat=-35.0, lon=149.16507217)]
    _o, r = observe(rx, {"drone_01": D1}, now=T0 + 0.5, contexts={"drone_01": ctx()})
    f = by(r["records"], "drone_01", TEL)["payload"]["observer"]["fields"]
    assert f["position"]["class"] == "UNKNOWN" and "POSITION_JUMP" in f["position"]["reason"]
    assert by(r["records"], "drone_01", TASK)["payload"]["observer"]["fields"]["position"]["class"] == "UNKNOWN"


@pytest.mark.parametrize("extra, expect", [
    ([("TERRAIN_REPORT", {"current_height": 12.5})], ("OBSERVED", 12.5)),
    ([("TERRAIN_REPORT", {"current_height": 12.5, "pending": 3})], ("UNKNOWN", None)),
    ([("TERRAIN_REPORT", {"current_height": 0.0, "spacing": 0, "loaded": 0})], ("UNKNOWN", None)),
    ([("DISTANCE_SENSOR", {"boot_s": 10, "current_cm": 830})], ("OBSERVED", 8.3)),
    ([("DISTANCE_SENSOR", {"boot_s": 10, "current_cm": 830, "orientation": 0})], ("UNKNOWN", None)),
    ([], ("UNKNOWN", None)),
])
def test_agl_only_from_terrain_data_or_a_downward_rangefinder(extra, expect):
    e = Emitter()
    rx = state(e, T0, boot=10, rel=20.0, armed=True, landed=2) + [e(T0, k, **v) for k, v in extra]
    _o, r = observe(rx, {"drone_01": D1}, now=T0 + 0.5)
    f = by(r["records"], "drone_01", TEL)["payload"]["observer"]["fields"]
    assert (f["altitude_agl_m"]["class"], f["altitude_agl_m"]["value"]) == expect
    assert f["altitude_relative_home_m"]["value"] == 20.0                   # never copied into AGL


# ------------------------------------------------------------------ LIVE over a real socket (loopback, no SITL)

def _send(port, receptions, *, pace=0.0):
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for _t, frame in receptions:
            tx.sendto(frame, ("127.0.0.1", port))
            if pace:
                time.sleep(pace)
    finally:
        tx.close()


def test_live_reception_then_sealed_replay_of_its_recording(tmp_path):
    """The same frames: LIVE when received now on the socket, REPLAY when re-read from the sealed recording."""
    e = Emitter()
    now = time.time()
    rx = state(e, now, boot=60, armed=True, landed=2, rel=5.0, unix=now - 30)       # vehicle booted 90 s ago
    (tmp_path / "rec").mkdir()
    src = lo.UdpListener("127.0.0.1", 0, record=tmp_path / "rec" / "drone_01.tlog")
    try:
        threading.Thread(target=_send, args=(src.port, rx)).start()
        got = []
        while len(got) < len(rx):
            got += src.receive(2.0)
        obs = lo.LinkObserver({"drone_01": D1}, source_class=src.source_class, source_ref=src.ref(), reason=src.reason)
        for wall, mono, data in got:
            obs.ingest(wall, mono, data)
        live = lo.observe(obs, now=time.time(), now_mono=time.monotonic(), sequence=Sequencer(),
                          contexts={"drone_01": ctx()})
    finally:
        src.close()
    tel = by(live["records"], "drone_01", TEL)
    task = by(live["records"], "drone_01", TASK)
    assert tel["provenance"] == task["provenance"] == "LIVE_MAVLINK" and live["status"]["drone_01"]["class"] == "LIVE"
    check = tel["payload"]["observer"]["live_check"]
    assert check["wall_age_s"] < 3 and "boot epoch" in check["vehicle_clock"]
    assert task["payload"]["observer"]["live_check"] == check
    assert task["payload"]["observer"]["fields"]["task_state"]["value"] == "RUNNING"
    # seal the recording and replay it: same values, REPLAY class, no live check
    rec = tmp_path / "rec" / "drone_01.tlog"
    (tmp_path / "rec" / "SHA256SUMS").write_text(f"{to._sha(rec)}  drone_01.tlog\n")
    rep_src = lo.TlogReplay(rec)
    rep = lo.LinkObserver({"drone_01": D1}, source_class=rep_src.source_class, source_ref=rep_src.ref())
    for w, m, f in rep_src:
        rep.ingest(w, m, f)
    when = datetime_of(tel)
    replay = lo.observe(rep, now=when, sequence=Sequencer())
    rtel = by(replay["records"], "drone_01", TEL)
    assert rtel["provenance"] == "REPLAY_RECORDED_SITL" and rtel["payload"]["observer"]["live_check"] is None
    strip = lambda fs: {k: {kk: vv for kk, vv in v.items() if kk != "age_s"} for k, v in fs.items()}   # noqa: E731
    assert strip(rtel["payload"]["observer"]["fields"]) == strip(tel["payload"]["observer"]["fields"])


def datetime_of(record):
    from datetime import datetime
    return datetime.fromisoformat(record["payload"]["observer"]["instant_utc"]).timestamp()


def test_old_content_on_a_live_socket_is_unknown():
    e = Emitter()
    now = time.time()
    rx = state(e, now, boot=60, unix=now - 2 * 86400)                       # a recording from two days ago
    _o, r = observe(rx, {"drone_01": D1}, now=now + 0.2, cls="LIVE", now_mono=100.2, monos=[100.0] * len(rx))
    assert r["records"] == [] and r["status"]["drone_01"]["class"] == "UNKNOWN"
    assert "possible replay" in r["status"]["drone_01"]["reasons"][0]


def test_receipt_clocks_that_disagree_are_unknown():
    e = Emitter()
    rx = state(e, T0, boot=60)
    _o, r = observe(rx, {"drone_01": D1}, now=T0 + 0.2, cls="LIVE", now_mono=110.0, monos=[100.0] * len(rx))
    assert r["records"] == [] and "RECEIPT_CLOCKS_DISAGREE" in r["status"]["drone_01"]["reasons"][0]


def test_listen_receives_records_and_publishes(tmp_path):
    e = Emitter()
    (tmp_path / "x").mkdir()
    sent = threading.Event()

    def emit(port):
        def run():
            t = time.time()
            for k in range(6):
                _send(port, state(e, t, boot=60 + k * 0.3, armed=True, landed=2, rel=3.0))
                time.sleep(0.3)
            sent.set()
        threading.Thread(target=run, daemon=True).start()
    r = lo.listen("127.0.0.1", 0, {"drone_01": D1}, duration=2.5, interval=0.5, record=tmp_path / "rec.tlog",
                  seq=Sequencer(), exchange_dir=tmp_path / "x", on_ready=emit)
    assert sent.is_set() and r["status"]["drone_01"]["class"] == "LIVE"
    assert {x["provenance"] for x in r["records"]} == {"LIVE_MAVLINK"}
    assert r["published"]["status"] == "PUBLISHED" and r["published"]["content"] == "LIVE_OBSERVATION"
    doc = lo.parse_view((tmp_path / "x" / lo.OBSERVATION_FILE).read_bytes())
    assert doc["exchange"]["live_telemetry"] is True and doc["observation"]["live"] is True
    assert (tmp_path / "x" / lo.OBSERVATION_FILE).stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / "x" / sx.CURRENT).exists()
    assert len(list(lo.tlog_records((tmp_path / "rec.tlog").read_bytes()))) == 36


# ------------------------------------------------------------------ boundaries: an observation is never an order

def test_the_module_has_no_send_path():
    tree = ast.parse((ROOT / "src/mission_control/observation/live.py").read_text())
    calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not calls & {"send", "sendto", "sendall", "sendmsg", "mavlink_connection", "write_bytes_to_link"}
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not imported & {"multi_vehicle", "plan_hold", "operator_auth", "approval", "operator_console",
                           "sitl_mavlink_adapter", "mavutil"}
    assert not any(name.startswith("send") for name in dir(lo.UdpListener))


def test_records_carry_no_authority_and_only_task_snapshots_reach_the_engine():
    r = lo.replay_execution(MISSION, RUN, TELEMETRY, at_utc="2026-11-28T14:44:10+00:00", seq=Sequencer())
    assert all(x["commands_sent"] == 0 and x["execution_authorized"] is False for x in r["records"])
    with pytest.raises(ValueError):
        adaptation_bridge.to_execution_event([by(r["records"], "drone_01", TEL)], event_id="E", sequence=1)
    assert to.input_problems([by(r["records"], v, TASK) for v in ("drone_01", "drone_02", "rover_01")]) == []
    live = dict(by(r["records"], "drone_01", TASK), provenance="LIVE_MAVLINK", kind="VEHICLE_AVAILABILITY")
    with pytest.raises(PermissionError):
        observation_adapter.deliver(None, live, task_id="T", out=Path("unused"), seq=Sequencer())


# ------------------------------------------------------------------ SafeFlight observation view

def _replay_view(at="2026-11-28T14:44:10+00:00"):
    r = lo.replay_execution(MISSION, RUN, TELEMETRY, at_utc=at, seq=Sequencer())
    return lo.safeflight_view(r["records"], session_id=f"REPLAY-{EXE}")


def test_view_is_accepted_by_the_pinned_safeflight_consumer():
    view = _replay_view()
    a = base.adapter(view["timestamp"])
    a.ingest(view)
    d1, rover = a.external_view("drone_01"), a.external_view("rover")
    assert d1["state"] == "RUNNING" and d1["mode"] == "GUIDED" and d1["armed"] is True
    assert d1["position"]["lat"] < 0 and d1["authenticated_live_telemetry"] is False and d1["stale"] is False
    assert rover["state"] == "NOT_STARTED" and rover["mode"] == "UNKNOWN"          # MANUAL is not a view mode
    assert a.fleet.vehicles == {"drone_01": None, "drone_02": None}
    ext = {v["vehicle_id"]: v for v in view["observation"]["vehicles"]}
    assert ext["drone_01"]["altitudes"]["agl_m"] is None and ext["drone_01"]["sysid"] == 1
    assert view["observation"]["is_execution_record"] is False and "mission" not in view


def test_observation_file_and_current_file_cannot_be_confused(tmp_path):
    sx.publish(tmp_path, base.completed())
    before = (tmp_path / sx.CURRENT).read_bytes()
    out = lo.publish_view(tmp_path, _replay_view())
    assert out["status"] == "PUBLISHED" and out["content"] == "REPLAY_OBSERVATION"
    assert (tmp_path / sx.CURRENT).read_bytes() == before
    obs_bytes = (tmp_path / lo.OBSERVATION_FILE).read_bytes()
    assert lo.parse_view(obs_bytes)["exchange"]["live_telemetry"] is False
    with pytest.raises(sx.ExchangeRejected, match="EXCHANGE_SCHEMA_NOT_SUPPORTED"):
        sx.parse(obs_bytes)
    with pytest.raises(lo.NotObservable, match="OBSERVATION_EXCHANGE_SCHEMA"):
        lo.parse_view(before)
    with pytest.raises(lo.NotObservable, match="OLDER_THAN_PUBLISHED"):
        lo.publish_view(tmp_path, _replay_view("2026-11-28T14:43:30+00:00"))
    assert lo.publish_view(tmp_path, _replay_view())["status"] == "UNCHANGED"


@pytest.mark.parametrize("change, reason", [
    (lambda v: v.update(mission={"schema": "tfg.safeflight-mission/1"}), "CARRIES_A_MISSION_RECORD"),
    (lambda v: v["observation"].update(source_class="UNKNOWN"), "SOURCE_CLASS"),
    (lambda v: v["observation"].update(live=True), "LIVE_FLAG"),
    (lambda v: v["observation"].update(authority="START"), "CLAIMS_AUTHORITY"),
    (lambda v: v["observation"].update(is_execution_record=True), "CLAIMS_AUTHORITY_OR_EXECUTION"),
    (lambda v: v["vehicles"][0].update(state="APPROVED"), "STATE"),
    (lambda v: v.update(run_id="EXE-240672bc97e8"), "RUN_ID"),
])
def test_view_reader_rejects(change, reason):
    view = _replay_view()
    change(view)
    with pytest.raises(lo.NotObservable, match=reason):
        lo.read_view(view)


def test_synthetic_view_never_shows_completed():
    view = _replay_view("2026-11-28T14:44:50+00:00")
    assert {v["state"] for v in view["vehicles"]} >= {"COMPLETED"}             # replay: completion contract confirmed
    view["observation"]["source_class"] = "SYNTHETIC"
    for v in view["observation"]["vehicles"]:
        v["provenance"] = "SYNTHETIC"
    with pytest.raises(lo.NotObservable, match="COMPLETED_WITHOUT_THE_COMPLETION_CONTRACT"):
        lo.read_view(view)


def test_cli_replay_writes_a_timeline_and_publishes(tmp_path, capsys):
    (tmp_path / "x").mkdir()
    assert lo.main(["replay", "--mission", str(MISSION), "--run", str(RUN), "--telemetry", str(TELEMETRY),
                    "--at", "2026-11-28T14:44:10+00:00", "--out", str(tmp_path / "o"),
                    "--exchange-dir", str(tmp_path / "x")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["records"] == 6 and out["classes"] == {"drone_01": "REPLAY", "drone_02": "REPLAY", "rover_01": "REPLAY"}
    assert out["published"]["content"] == "REPLAY_OBSERVATION"
    lines = (tmp_path / "o" / "timeline.jsonl").read_text().splitlines()
    assert len(lines) == 6 and all(json.loads(x)["provenance"] == "REPLAY_RECORDED_SITL" for x in lines)


# ------------------------------------------------------------------ committed fixtures for the SafeFlight side

FIXTURES = ROOT / "tests/contract_fixtures/safeflight_observation_v1"


def test_committed_observation_fixtures():
    index = json.loads((FIXTURES / "index.json").read_bytes())
    for name, expect in index["fixtures"].items():
        data = (FIXTURES / name).read_bytes()
        if expect["reader"] == "ACCEPT":
            doc = lo.parse_view(data)
            assert doc["observation"]["source_class"] == expect["source_class"], name
            a = base.adapter(doc["timestamp"])
            a.ingest(doc)
        else:
            with pytest.raises((lo.NotObservable, sx.ExchangeRejected), match=expect["reason"]):
                lo.parse_view(data)
    from tests.contract_fixtures.build_safeflight_observation import build
    for name, data in build().items():
        assert (FIXTURES / name).read_bytes() == data, name
