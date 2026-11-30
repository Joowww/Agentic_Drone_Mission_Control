"""Paced replay of the sealed three-vehicle REAL_SITL flight EXE-240672bc97e8 into SafeFlight's observation.json
(multiagent.supervisor.observation_replay). Offline: recorded files only; nothing is started, connected or sent."""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import shutil
import socket
import struct

import pytest

from multiagent.supervisor import live_observation as lo
from multiagent.supervisor import observation_replay as orp
from multiagent.supervisor import safeflight_exchange as sx
from multiagent.supervisor import safeflight_mission as sm
from multiagent.supervisor.observation_adapter import Sequencer
from tests import test_safeflight_mission_snapshot as base

ROOT = Path(__file__).resolve().parents[1]
MISSION, FLIGHT, RUN = base.MISSION, base.FLIGHT, base.RUN
EXE = "EXE-240672bc97e8"
TEL = FLIGHT / "telemetry"
ORIGIN = 1_800_003_600.0                                       # fixed replay origin (2027-01-15T09:00:00Z)
RESULT = {"drone_01": "2026-11-28T14:44:35.934619+00:00", "drone_02": "2026-11-28T14:44:39.938162+00:00",
          "rover_01": "2026-11-28T14:45:20.580572+00:00"}


def ts(v):
    return sm._when(v).timestamp()


class FakeClock:
    """A stop event whose waits advance a fake wall clock: pacing is checked without sleeping."""

    def __init__(self, t0=ORIGIN, stop_after=None):
        self.now, self.waits, self.stop_after, self._set = t0, [], stop_after, False

    def __call__(self):
        return self.now

    def wait(self, dt):
        self.waits.append(dt)
        self.now += dt
        if self.stop_after is not None and len(self.waits) >= self.stop_after:
            self._set = True
        return self._set

    def is_set(self):
        return self._set

    def set(self):
        self._set = True


def player(**kw):
    kw.setdefault("speed", 1.0)
    kw.setdefault("interval", 1.0)
    return orp.Player(MISSION, RUN, TEL, **kw)


@pytest.fixture(scope="module")
def full_event_run():
    """Every tick of the whole recording on the event clock, at one view per event second."""
    p = player(clock_mode="event", speed=0)
    return [(t, p.view_at(t, replay_origin=None)) for t in p.ticks()]


# ---------------------------------------------------------------------------------------------- recording
def test_the_real_recording_is_verified_before_replay():
    rec = orp.verify_recording(MISSION, RUN, TEL)
    assert rec["execution_id"] == EXE and len(rec["checks"]) == 36
    v = rec["vehicles"]
    assert {k: (x["binding"]["sysid"], x["binding"]["vehicle_class"]) for k, x in v.items()} == {
        "drone_01": (1, "ArduCopter"), "drone_02": (2, "ArduCopter"), "rover_01": (3, "ArduRover")}
    assert len({x["sha256"] for x in v.values()}) == 3                                 # three independent tlogs
    run = json.loads((RUN / "run.json").read_bytes())
    assert all(x["sha256"] == run["vehicles"][k]["evidence_sha256"][f"{k}.tlog"] for k, x in v.items())
    assert v["rover_01"]["last"] > v["drone_02"]["last"] > v["drone_01"]["last"]


def _copy_flight(tmp_path) -> Path:
    dst = tmp_path / "flight"
    shutil.copytree(FLIGHT, dst)
    return dst


def _reseal(flight: Path, rel: str, data: bytes, *, run_evidence: bool = True):
    """Rewrite one sealed file and make every seal consistent again (what a careful forger would do)."""
    (flight / rel).write_bytes(data)

    def seal(rel_):
        sums = flight / "SHA256SUMS"
        digest = hashlib.sha256((flight / rel_).read_bytes()).hexdigest()
        lines = [f"{digest}  ./{rel_}" if ln.endswith(f"  ./{rel_}") else ln for ln in sums.read_text().splitlines()]
        sums.write_text("\n".join(lines) + "\n")
        return digest
    digest = seal(rel)
    if run_evidence and rel.endswith(".tlog"):
        run_rel = str((RUN / "run.json").relative_to(FLIGHT))
        run = json.loads((flight / run_rel).read_bytes())
        name = Path(rel).name
        run["vehicles"][name.split(".")[0]]["evidence_sha256"][name] = digest
        (flight / run_rel).write_text(json.dumps(run))
        seal(run_rel)


def _verify(flight):
    return orp.verify_recording(MISSION, flight / RUN.relative_to(FLIGHT), flight / "telemetry")


def _tlog(flight, vid):
    return flight / "telemetry" / EXE / f"{vid}.tlog"


def _records(path):
    return list(lo.tlog_records(path.read_bytes()))


def _write_tlog(records):
    return b"".join(struct.pack(">Q", round(w * 1e6)) + f for w, f in records)


def test_an_altered_tlog_is_refused(tmp_path):
    flight = _copy_flight(tmp_path)
    p = _tlog(flight, "drone_02")
    data = bytearray(p.read_bytes())
    data[5000] ^= 1
    p.write_bytes(bytes(data))
    with pytest.raises(orp.RecordingRefused, match="drone_02:TLOG_SEALED.*SEAL_MISMATCH"):
        _verify(flight)


def test_a_resealed_tlog_must_still_match_the_run_record(tmp_path):
    flight = _copy_flight(tmp_path)
    rel = str(_tlog(flight, "drone_01").relative_to(flight))
    _reseal(flight, rel, _write_tlog(_records(_tlog(flight, "drone_01"))[:-50]), run_evidence=False)
    with pytest.raises(orp.RecordingRefused, match="drone_01:TLOG_MATCHES_RUN"):
        _verify(flight)


def test_an_unsealed_run_record_is_refused(tmp_path):
    flight = _copy_flight(tmp_path)
    run = flight / RUN.relative_to(FLIGHT) / "run.json"
    run.write_bytes(run.read_bytes().replace(b'"COMPLETED"', b'"COMPLETED" ', 1))
    with pytest.raises(orp.RecordingRefused, match="RUN_NOT_SEALED"):
        _verify(flight)


def test_corrupted_frames_are_refused_even_when_resealed(tmp_path):
    flight = _copy_flight(tmp_path)
    recs = _records(_tlog(flight, "rover_01"))
    i = next(k for k, (_w, f) in enumerate(recs) if lo.split_frames(f)[0][0]["msgid"] == 33)  # GLOBAL_POSITION_INT
    w, f = recs[i]
    recs[i] = (w, f[:12] + bytes([f[12] ^ 0xFF]) + f[13:])                     # payload byte, CRC left as it was
    _reseal(flight, str(_tlog(flight, "rover_01").relative_to(flight)), _write_tlog(recs))
    with pytest.raises(orp.RecordingRefused, match="rover_01:CRC_VALID"):
        _verify(flight)


def test_an_unknown_vehicle_is_refused(tmp_path):
    flight = _copy_flight(tmp_path)
    recs = _records(_tlog(flight, "drone_01"))
    w = recs[0][0]
    msgid, payload = lo.payload_for("HEARTBEAT", mav_type=2)
    recs.insert(1, (w, lo.encode(msgid, payload, sysid=7)))                    # a valid frame from SYSID 7
    _reseal(flight, str(_tlog(flight, "drone_01").relative_to(flight)), _write_tlog(recs))
    with pytest.raises(orp.RecordingRefused, match=r"drone_01:NO_UNKNOWN_AUTOPILOT: SYSID \[7\]"):
        _verify(flight)
    flight2 = _copy_flight(tmp_path / "b")
    shutil.copy(_tlog(flight2, "drone_01"), flight2 / "telemetry" / EXE / "drone_09.tlog")
    with pytest.raises(orp.RecordingRefused, match="NO_UNBOUND_RECORDING.*drone_09.tlog"):
        _verify(flight2)


def test_inconsistent_recordings_are_refused(tmp_path):
    flight = _copy_flight(tmp_path)
    recs = [(w + 3600.0, f) for w, f in _records(_tlog(flight, "drone_02"))]  # an hour after the run
    _reseal(flight, str(_tlog(flight, "drone_02").relative_to(flight)), _write_tlog(recs))
    with pytest.raises(orp.RecordingRefused, match="drone_02:RECORDING_INSIDE_RUN"):
        _verify(flight)
    flight2 = _copy_flight(tmp_path / "b")
    rover = _records(_tlog(flight2, "rover_01"))
    _reseal(flight2, str(_tlog(flight2, "drone_01").relative_to(flight2)),     # a rover stream bound as drone_01
            _write_tlog([(w, f[:5] + b"\x01" + f[6:]) for w, f in rover]))
    with pytest.raises(orp.RecordingRefused, match="drone_01:"):
        _verify(flight2)


# ------------------------------------------------------------------------------------------------ replay
def test_three_vehicles_are_observed_independently(full_event_run):
    first = full_event_run[0][1]["observation"]["vehicles"]
    assert [e["vehicle_id"] for e in first] == ["rover_01"]          # at the first instant only the rover has a frame
    for _t, view in full_event_run[1:]:
        ext = view["observation"]
        assert [e["vehicle_id"] for e in ext["vehicles"]] == ["drone_01", "drone_02", "rover_01"]
        assert [v["vehicle_id"] for v in view["vehicles"]] == ["drone_01", "drone_02", "rover"]
        assert [e["sysid"] for e in ext["vehicles"]] == [1, 2, 3]
    for _t, view in full_event_run:
        ext = view["observation"]
        assert all(e["component"] == 1 and e["provenance"] == "REPLAY_RECORDED_SITL" for e in ext["vehicles"])
        assert ext["source_class"] == "REPLAY" and ext["live"] is False and ext["commands_sent"] == 0
    mid = dict(full_event_run)[min(t for t, _ in full_event_run if t >= ts("2026-11-28T14:44:05+00:00"))]
    pos = [v["position"] for v in mid["vehicles"]]
    assert pos[0] != pos[1] and pos[0]["lon"] < pos[1]["lon"]                          # two separate drones flying
    assert [v["armed"] for v in mid["vehicles"]] == [True, True, False]


def test_views_are_in_time_order_and_on_their_ticks(full_event_run):
    times = [t for t, _ in full_event_run]
    assert all(b - a == pytest.approx(1.0, abs=2e-6) for a, b in zip(times, times[1:-1]))
    stamps = [ts(v["timestamp"]) for _t, v in full_event_run]
    assert stamps == sorted(stamps) and len(set(stamps)) == len(stamps)
    for t, v in full_event_run:
        assert abs(ts(v["timestamp"]) - t) < 2e-6
        assert all(ts(x["timestamp"]) <= t + 1e-6 for x in v["vehicles"])         # never ahead of the instant


def test_the_replay_is_deterministic(full_event_run):
    p = player(clock_mode="event", speed=0)
    again = [p.view_at(t, replay_origin=None) for t in p.ticks()]
    strip = lambda v: json.dumps({**v, "observation": {**v["observation"], "vehicles": [  # noqa: E731
        {k: x for k, x in e.items() if not k.endswith("event_id")} for e in v["observation"]["vehicles"]]}},
        sort_keys=True)
    assert [strip(v) for v in again] == [strip(v) for _t, v in full_event_run]
    a, b = (player(speed=2.0, interval=0.5) for _ in range(2))
    ta = a.ticks()
    assert ta == b.ticks() and len(ta) == len(set(ta))
    va = [strip(a.view_at(t, replay_origin=ORIGIN)) for t in ta[::20]]
    vb = [strip(b.view_at(t, replay_origin=ORIGIN)) for t in ta[::20]]
    assert va == vb


def test_the_paced_driver_matches_the_one_instant_replay():
    p = player(clock_mode="event", speed=0)
    for at in ("2026-11-28T14:43:30+00:00", "2026-11-28T14:44:10+00:00", "2026-11-28T14:45:00+00:00"):
        one = lo.replay_execution(MISSION, RUN, TEL, at_utc=at, seq=Sequencer())
        many = p.observe_at(ts(at))
        fields = lambda rs: {(r["vehicle_id"], r["payload"].get("profile")): r["payload"]["observer"]["fields"]  # noqa: E731
                             for r in rs}
        assert fields(many["records"]) == fields(one["records"])
        assert {k: v["class"] for k, v in many["status"].items()} == {k: v["class"] for k, v in one["status"].items()}


def test_tasks_complete_only_from_the_coordinator_result(full_event_run):
    seen = {}
    for t, v in full_event_run:
        for e in v["observation"]["vehicles"]:
            st = e["task_state"]
            seen.setdefault(e["vehicle_id"], []).append(st["value"])
            if st["value"] == "COMPLETED":
                assert t >= ts(RESULT[e["vehicle_id"]])
                assert st["class"] == "DERIVED" and st["rule"] == "trusted completion report confirmed"
    for d in ("drone_01", "drone_02"):
        states = [s for s in seen[d] if s != "UNKNOWN"]
        assert states[0] == "NOT_STARTED" and "RUNNING" in states and states[-1] == "COMPLETED"
        assert states.index("COMPLETED") > states.index("RUNNING")
    assert "COMPLETED" not in seen["rover_01"] and "RUNNING" in seen["rover_01"]   # no trusted report recorded


def test_a_landing_or_a_disarm_is_not_a_completion():
    p = player(clock_mode="event", speed=0)
    t = ts(RESULT["drone_01"]) - 0.5                                           # landed and disarmed, no RESULT yet
    view = p.view_at(t, replay_origin=None)
    d1 = view["vehicles"][0]
    assert d1["armed"] is False and d1["state"] != "COMPLETED"
    e = view["observation"]["vehicles"][0]
    assert e["landed_state"] == "ON_GROUND"


def test_agl_stays_unknown_in_the_whole_recording(full_event_run):
    for _t, v in full_event_run:
        for e in v["observation"]["vehicles"]:
            assert e["altitudes"]["agl_m"] is None and e["field_classes"]["altitude_agl_m"] == "UNKNOWN"
            assert e["altitudes"]["agl_source"].startswith("NO_TERRAIN_DATA_OR_DOWNWARD_RANGEFINDER")
    flying = [e for _t, v in full_event_run for e in v["observation"]["vehicles"]
              if e["vehicle_id"] == "drone_01" and (e["altitudes"]["relative_home_m"] or 0) > 4]
    assert flying and all(e["altitudes"]["msl_m"] > 580 for e in flying)       # MSL and relative are reported apart


def test_accredited_fields_are_published_only_when_observed(full_event_run):
    published = set()
    for _t, v in full_event_run:
        for item, e in zip(v["vehicles"], v["observation"]["vehicles"]):
            fc = e["field_classes"]
            for key, field in (("position", "position"), ("armed", "armed"), ("relative_altitude_m",
                                                                                "altitude_relative_home_m"),
                               ("horizontal_speed_mps", "velocity_mps")):
                assert (item[key] is not None) == (fc[field] == "OBSERVED"), (key, fc[field])
            for key in ("attitude_deg", "heading_deg", "battery_percent", "landed_state"):
                assert (e[key] is not None) == (fc[key] == "OBSERVED"), key
                if e[key] is not None:
                    published.add(key)
    assert published == {"attitude_deg", "heading_deg", "battery_percent", "landed_state"}


def test_data_loss_in_one_vehicle_does_not_touch_the_others(tmp_path):
    flight = _copy_flight(tmp_path)
    recs = _records(_tlog(flight, "drone_02"))
    gap_from, gap_to = ts("2026-11-28T14:44:00+00:00"), ts("2026-11-28T14:44:10+00:00")
    _reseal(flight, str(_tlog(flight, "drone_02").relative_to(flight)),
            _write_tlog([(w, f) for w, f in recs if not gap_from <= w < gap_to]))
    run_dir = flight / RUN.relative_to(FLIGHT)
    cut = orp.Player(MISSION, run_dir, flight / "telemetry", speed=0, interval=1.0, clock_mode="event")
    ref = player(clock_mode="event", speed=0)
    t = ts("2026-11-28T14:44:08+00:00")
    a, b = cut.view_at(t, replay_origin=None), ref.view_at(t, replay_origin=None)
    assert a["vehicles"][1]["position"] is None and "position: STALE" in a["vehicles"][1]["errors"]
    assert b["vehicles"][1]["position"] is not None
    assert a["vehicles"][0] == b["vehicles"][0] and a["vehicles"][2] == b["vehicles"][2]
    assert a["observation"]["vehicles"][1]["link"]["heartbeat_age_s"] > lo.MAX_FIELD_AGE_S
    after = cut.view_at(ts("2026-11-28T14:44:12+00:00"), replay_origin=None)
    assert after["vehicles"][1]["position"] is not None                        # back once frames arrive again
    assert after["observation"]["vehicles"][1]["link"]["heartbeat_losses"] >= 1


# ------------------------------------------------------------------------------------- publication clock
def test_replay_clock_keeps_every_original_instant():
    p = player(speed=0.5, interval=2.0)
    assert p.step == 1.0
    t = p.event_origin + 60.0
    v = p.view_at(t, replay_origin=ORIGIN)
    c = v["observation"]["replay_clock"]
    assert ts(v["timestamp"]) == pytest.approx(ORIGIN + 60.0 / 0.5, abs=2e-6)
    assert ts(c["event_utc"]) == pytest.approx(t, abs=2e-6) and c["event_utc"].startswith("2026-11-28")
    for item, e in zip(v["vehicles"], v["observation"]["vehicles"]):
        ev = ts(c["vehicles_event_utc"][e["vehicle_id"]])
        assert ts(item["timestamp"]) == pytest.approx(ORIGIN + (ev - p.event_origin) / 0.5, abs=2e-6)
    assert lo.check_replay_clock(v) == c
    lo.read_view(v)


@pytest.mark.parametrize("edit, why", [
    (lambda v: v["vehicles"][0].update(timestamp=v["timestamp"]), "drone_01 timestamp"),
    (lambda v: v.update(timestamp="2027-01-15T09:30:00+00:00"), "view timestamp"),
    (lambda v: v["observation"]["replay_clock"].update(speed=0), "speed"),
    (lambda v: v["observation"]["replay_clock"]["vehicles_event_utc"].pop("rover_01"), "exactly"),
    (lambda v: v["observation"].update(source_class="LIVE", live=True), "LIVE|PROVENANCE"),
])
def test_an_inconsistent_replay_clock_is_rejected(edit, why):
    v = player().view_at(player().event_origin + 30.0, replay_origin=ORIGIN)
    edit(v)
    with pytest.raises(lo.NotObservable, match=why):
        lo.read_view(v)


def test_only_a_replay_can_be_rebased():
    p = player(clock_mode="event", speed=0)
    v = p.view_at(p.event_origin + 30, replay_origin=None)
    v["observation"]["source_class"] = "SYNTHETIC"
    with pytest.raises(lo.NotObservable, match="REPLAY_CLOCK_ONLY_FOR_REPLAY"):
        lo.rebase_view(v, event_origin=0, replay_origin=ORIGIN, speed=1)


@pytest.mark.parametrize("kw", [dict(interval=0.1), dict(interval=5.0), dict(speed=0, clock_mode="replay"),
                                dict(speed=-1), dict(speed=1000), dict(start_offset=500.0)])
def test_unsafe_pacing_is_refused(kw):
    with pytest.raises(ValueError):
        player(**kw)


# ------------------------------------------------------------------------------------------ publication
def test_paced_publication_on_schedule_and_read_by_the_reference_consumer(tmp_path):
    p = player(speed=2.0, interval=0.5, start_offset=40.0, end_offset=60.0)
    clock = FakeClock()
    published, consumer = [], None
    from types import SimpleNamespace
    from tests.contract_fixtures import safeflight_supervisor_adapter_v2 as consumer_mod
    consumer = consumer_mod.SupervisorFleetAdapter(SimpleNamespace(vehicles={"drone_01": None, "drone_02": None}),
                                                   clock=clock)

    def seen(t, view, res):
        doc = lo.parse_view((tmp_path / "observation.json").read_bytes())
        assert res["status"] == "PUBLISHED" and doc["timestamp"] == view["timestamp"]
        assert ts(doc["timestamp"]) <= clock.now + 1e-6                     # never ahead of the publication
        consumer.ingest(doc)
        for key in ("drone_01", "drone_02", "rover"):
            x = consumer.external_view(key)
            assert x["authenticated_live_telemetry"] is False
            if x["position"] is not None:
                assert x["stale"] is False
        published.append((clock.now, doc))
    r = orp.play(p, tmp_path, stop=clock, clock=clock, on_publish=seen)
    assert r["status"] == "FINISHED" and r["published"] == len(p.ticks()) == 21 and r["commands_sent"] == 0
    walls = [w for w, _ in published]
    assert all(b - a == pytest.approx(0.5, abs=1e-5) for a, b in zip(walls, walls[1:]))
    assert published[0][1]["observation"]["replay_clock"]["event_utc"] == lo._utc(p.event_origin)
    assert {d["run_id"] for _w, d in published} == {r["session_run_id"]}
    assert sorted(x.name for x in tmp_path.iterdir()) == ["observation.json"]


def test_a_stop_ends_cleanly_without_partial_files(tmp_path):
    p = player(speed=1.0, interval=1.0)
    clock = FakeClock(stop_after=5)
    r = orp.play(p, tmp_path, stop=clock, clock=clock)
    assert r["status"] == "STOPPED" and r["published"] == 5
    assert sorted(x.name for x in tmp_path.iterdir()) == ["observation.json"]
    lo.parse_view((tmp_path / "observation.json").read_bytes())


def test_current_json_stays_the_independent_mission_document(tmp_path):
    shutil.copy(ROOT / "tests/contract_fixtures/safeflight_mission_v1/exchange/completed/current.json",
                tmp_path / "current.json")
    before = (tmp_path / "current.json").read_bytes()
    p = player(clock_mode="event", speed=0, start_offset=30.0, end_offset=40.0)
    orp.play(p, tmp_path)
    assert (tmp_path / "current.json").read_bytes() == before
    with pytest.raises(sx.ExchangeRejected):
        sx.parse((tmp_path / "observation.json").read_bytes())
    with pytest.raises(lo.NotObservable):
        lo.parse_view(before)


def test_the_mission_document_is_published_once_and_verified(tmp_path):
    mission = sm.export(MISSION, execution_id=EXE, approvals=FLIGHT / "approvals", run_dir=RUN, telemetry=TEL / EXE)
    p = player(clock_mode="event", speed=0, start_offset=30.0, end_offset=33.0)
    r = orp.play(p, tmp_path, mission_snapshot=mission)
    assert r["mission_document"]["status"] == "PUBLISHED"
    doc, _ = sx.read_current(tmp_path)
    assert doc["exchange"]["content"] == "HISTORICAL_RECORD" and doc["mission"]["state"] == "COMPLETED"


def test_an_older_replay_never_replaces_a_newer_view(tmp_path):
    p = player(clock_mode="event", speed=0, start_offset=50.0, end_offset=55.0)
    orp.play(p, tmp_path)
    newest = (tmp_path / "observation.json").read_bytes()
    again = player(clock_mode="event", speed=0, start_offset=10.0, end_offset=20.0)
    r = orp.play(again, tmp_path)
    assert r["status"] == "REFUSED_OLDER_THAN_PUBLISHED" and r["published"] == 0
    assert (tmp_path / "observation.json").read_bytes() == newest


def test_a_corrupt_previous_file_is_replaced_by_a_valid_view(tmp_path):
    (tmp_path / "observation.json").write_bytes(b'{"schema": "safeflight.supervisor-view/2", "vehic')
    p = player(clock_mode="event", speed=0, start_offset=30.0, end_offset=32.0)
    r = orp.play(p, tmp_path)
    assert r["status"] == "FINISHED" and r["published"] == 3
    lo.parse_view((tmp_path / "observation.json").read_bytes())


def test_the_published_file_respects_size_and_permissions(tmp_path):
    p = player(clock_mode="event", speed=0, start_offset=60.0, end_offset=61.0)
    orp.play(p, tmp_path)
    f = tmp_path / "observation.json"
    assert f.stat().st_size < sx.MAX_BYTES and (f.stat().st_mode & 0o777) == 0o600
    orp.play(player(clock_mode="event", speed=0, start_offset=62.0, end_offset=63.0), tmp_path, access="everyone")
    assert (f.stat().st_mode & 0o777) == 0o644


# --------------------------------------------------------------------------------------- no command path
def test_the_replay_module_has_no_path_to_a_vehicle_or_an_authorization():
    src = (ROOT / "multiagent/supervisor/observation_replay.py").read_text()
    tree = ast.parse(src)
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {(n.module or "") + ":" + a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                 for a in n.names}
    joined = " ".join(sorted(imported))
    for banned in ("socket", "mavutil", "pymavlink", "sitl_mavlink_adapter", "multi_vehicle", "plan_hold",
                   "operator_auth", "run_mission", "executor", "subprocess"):
        assert banned not in joined, banned
    calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not calls & {"send", "sendto", "sendall", "write_message", "mav", "connect", "arducopter_arm"}


def test_a_replay_opens_no_socket(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a replay must not open a socket")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    r = orp.play(player(clock_mode="event", speed=0, start_offset=40.0, end_offset=50.0), tmp_path)
    assert r["status"] == "FINISHED" and r["commands_sent"] == 0


# ---------------------------------------------------------------------------------------------------- CLI
def test_cli_verify_and_play(tmp_path, capsys):
    common = ["--flight", str(FLIGHT), "--execution", EXE, "--mission", str(MISSION)]
    assert orp.main(["verify", *common]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "VERIFIED"
    ex = tmp_path / "ex"
    ex.mkdir()
    report = tmp_path / "report.json"
    assert orp.main(["play", *common, "--exchange-dir", str(ex), "--clock", "event", "--speed", "0",
                     "--from", "90", "--to", "100", "--with-mission", "--report", str(report)]) == 0
    r = json.loads(report.read_text())
    assert r["status"] == "FINISHED" and r["mission_document"]["status"] == "PUBLISHED"
    assert sorted(x.name for x in ex.iterdir()) == ["current.json", "observation.json"]
    with pytest.raises(SystemExit, match="never overwritten"):
        orp.main(["play", *common, "--exchange-dir", str(ex), "--report", str(report)])
    assert orp.main(["play", *common, "--exchange-dir", str(ex), "--interval", "9"]) == 2


def test_inspect_reports_both_files_as_safeflight_reads_them(tmp_path):
    mission = sm.export(MISSION, execution_id=EXE, approvals=FLIGHT / "approvals", run_dir=RUN, telemetry=TEL / EXE)
    clock = FakeClock()
    orp.play(player(speed=1.0, interval=1.0, start_offset=50.0, end_offset=52.0), tmp_path, stop=clock, clock=clock,
             mission_snapshot=mission)
    before = sorted((x.name, x.read_bytes()) for x in tmp_path.iterdir())
    r = orp.inspect(tmp_path, now=clock.now + 1.0)
    assert r["status"] == "OK" and r["leftover_temporary_files"] == [] and r["directory_writable_by_others"] is False
    cur, obs = r["files"]["current.json"], r["files"]["observation.json"]
    assert cur["content"] == "HISTORICAL_RECORD" and cur["mode"] == "0o600"
    assert obs["content"] == "REPLAY_OBSERVATION" and obs["live"] is False and obs["source_class"] == "REPLAY"
    assert obs["shown_as_stale_by_safeflight"] is False and obs["event_utc"].startswith("2026-11-28T14:44:01")
    assert orp.inspect(tmp_path, now=clock.now + 30)["files"]["observation.json"]["shown_as_stale_by_safeflight"]
    assert sorted((x.name, x.read_bytes()) for x in tmp_path.iterdir()) == before
    (tmp_path / "observation.json").write_bytes((tmp_path / "observation.json").read_bytes().replace(b"REPLAY_OBS", b"LIVE_OBS"))
    bad = orp.inspect(tmp_path)
    assert bad["status"] == "REJECTED" and "EXCHANGE_LABELS" in bad["files"]["observation.json"]["reason"]
    assert orp.main(["inspect", "--exchange-dir", str(tmp_path)]) == 1


# ------------------------------------------------------------------- the two documents side by side
FIXTURES = ROOT / "tests/contract_fixtures/safeflight_observation_v1"
CURRENT_DONE = ROOT / "tests/contract_fixtures/safeflight_mission_v1/exchange/completed/current.json"


def _pair(name):
    d = FIXTURES / "paired" / name
    return (sx.parse((d / "current.json").read_bytes())[0], lo.parse_view((d / "observation.json").read_bytes()),
            json.loads((d / "relation.json").read_bytes()))


def test_the_committed_pairs_relate_as_declared():
    index = json.loads((FIXTURES / "index.json").read_bytes())["pairs"]
    for key, expect in index.items():
        cur, obs, relation = _pair(key.split("/", 1)[1])
        assert orp.relate(cur, obs) == relation
        assert relation["status"] == expect["status"]
        assert {k: v["relation"] for k, v in relation["vehicles"].items()} == expect["relations"]
        assert obs["observation"]["source_class"] == "REPLAY" and obs["observation"]["live"] is False
        assert obs["observation"]["authority"] == "NONE" and obs["exchange"]["live_telemetry"] is False
        assert cur["exchange"]["content"] == "HISTORICAL_RECORD" and cur["mission"]["state"] == "COMPLETED"


def test_the_record_may_complete_the_rover_while_the_observation_does_not():
    cur, obs, relation = _pair("end_of_replay")
    assert [v["state"] for v in cur["vehicles"]] == ["COMPLETED"] * 3
    rover = relation["vehicles"]["rover_01"]
    assert rover["observation"]["state"] == "UNKNOWN" and rover["relation"] == "RECORD_ONLY"
    assert any("ROVER_COMPLETION_FROM_RUN_RECORD" in b for b in rover["mission_record"]["basis"])
    assert all(relation["vehicles"][d]["relation"] == "AGREE" for d in ("drone_01", "drone_02"))
    for vid, r in relation["vehicles"].items():                                   # joined by identity, not by name
        assert r["sysid"] == {"drone_01": 1, "drone_02": 2, "rover_01": 3}[vid]


def test_the_observation_never_completes_the_rover_at_any_instant(full_event_run):
    for _t, v in full_event_run:
        rover = next(e for e in v["observation"]["vehicles"] if e["vehicle_id"] == "rover_01")
        assert rover["task_state"]["value"] != "COMPLETED"


@pytest.mark.parametrize("edit, status, relation", [
    (lambda c, o: c["mission"]["vehicles"][0].update(state="RUNNING"), "INCONSISTENT", "CONTRADICTION"),
    (lambda c, o: o["observation"]["vehicles"][0].update(sysid=9), "INCONSISTENT", "IDENTITY_MISMATCH"),
    (lambda c, o: o["vehicles"][0]["plan"].update(sha256="0" * 64), "INCONSISTENT", "IDENTITY_MISMATCH"),
])
def test_real_disagreements_are_reported(edit, status, relation):
    cur, obs, _ = _pair("end_of_replay")
    edit(cur, obs)
    r = orp.relate(cur, obs)
    assert r["status"] == status and r["vehicles"]["drone_01"]["relation"] == relation


def test_documents_of_different_executions_are_never_joined():
    cur, obs, _ = _pair("end_of_replay")
    obs["observation"]["execution_id"] = "EXE-000000000000"
    r = orp.relate(cur, obs)
    assert r["status"] == "UNRELATED" and r["vehicles"] == {}


def test_inspect_relates_the_two_published_files(tmp_path):
    mission = sm.export(MISSION, execution_id=EXE, approvals=FLIGHT / "approvals", run_dir=RUN, telemetry=TEL / EXE)
    clock = FakeClock()
    p = player(speed=4.0, interval=1.0)
    orp.play(p, tmp_path, stop=clock, clock=clock, mission_snapshot=mission)
    r = orp.inspect(tmp_path, now=clock.now)
    assert r["status"] == "OK" and r["relation"]["status"] == "RELATED"
    assert {k: v["relation"] for k, v in r["relation"]["vehicles"].items()} == {
        "drone_01": "AGREE", "drone_02": "AGREE", "rover_01": "RECORD_ONLY"}


def test_a_current_publication_date_never_makes_a_replay_live(tmp_path):
    """The replay clock puts today's date on the view; class, flag, labels and provenance stay REPLAY."""
    clock = FakeClock(t0=__import__("time").time())
    orp.play(player(speed=1.0, interval=1.0, start_offset=50.0, end_offset=53.0), tmp_path, stop=clock, clock=clock)
    doc = lo.parse_view((tmp_path / "observation.json").read_bytes())
    assert abs(ts(doc["timestamp"]) - clock.now) < 5
    ext = doc["observation"]
    assert ext["source_class"] == "REPLAY" and ext["live"] is False and doc["exchange"]["live_telemetry"] is False
    assert doc["exchange"]["content"] == "REPLAY_OBSERVATION"
    assert all(e["provenance"] == "REPLAY_RECORDED_SITL" for e in ext["vehicles"])
    assert ext["replay_clock"]["event_utc"].startswith("2026-11-28")
    forged = json.loads(json.dumps(doc))
    forged["observation"].update(source_class="LIVE", live=True)
    with pytest.raises(lo.NotObservable):
        lo.read_view(forged)
