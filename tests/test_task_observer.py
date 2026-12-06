"""Accredited task observer: sealed REAL_SITL telemetry (read-only), hand-built MAVLink frames and a fake adapter
vehicle. No MAVLink is sent, no SITL runs. Engine sessions are created only under tmp_path."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from multiagent.supervisor import plan_continuity as pc
from mission_control.supervisor import adaptation_bridge as ab
from mission_control.observation import mission_observation as mo
from mission_control.observation import task_observer as to
from mission_control.interfaces.cli.preparation_demo import SCENARIO, fixture_records
from mission_control.supervisor.adaptation import MissionAdaptation

ROOT = Path(__file__).resolve().parents[1]
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
PROPOSAL = ROOT / "evaluation/first_agent_sitl_review_20261128/proposal"
MISSION, SITL_SCENARIO = PROPOSAL / "real-sitl-mission", PROPOSAL / "scenarios/sitl_joint_native_v1.json"
RUN_DIR = next((FLIGHT / "runs").glob("*__EXE-240672bc97e8"))
RUN = json.loads((RUN_DIR / "run.json").read_bytes())
EXE, TEL = RUN["execution_id"], FLIGHT / "telemetry"
ADAPT = ROOT / "evaluation/observation_adaptation_20261128"
T_IDLE, T_FLYING, T_D1_DONE = "2026-11-28T14:43:30+00:00", "2026-11-28T14:44:20+00:00", "2026-11-28T14:44:36+00:00"
T_ROVER_DONE = "2026-11-28T14:45:20.580572+00:00"


def ctx(vid, **kw):
    return to.task_context(MISSION, vid, execution_id=EXE, binding=RUN["vehicles"][vid]["binding"], **kw)


def rec(vid, at, *, seq=1, completion=True, **kw):
    return to.recorded(ctx(vid, **kw), TEL / EXE / f"{vid}.tlog", at_utc=at, sequence=seq,
                       completion_evidence=to.recorded_completion(RUN_DIR, TEL, vid) if completion else None)


def fields(r):
    return r["payload"]["observer"]["fields"]


class Seq:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return self.n


# -------------------------------------------------------------------------------------------- MAVLink fixtures
HOME = ctx("drone_01")["home"]


def frames(t0, *, sysid=1, armed=False, mode=0, mav_type=2, battery=88, landed=1, at=HOME, n=4, period=0.5, extra=()):
    out = []
    for i in range(n):
        t = t0 + i * period
        out += [(t, sysid, "HEARTBEAT", {"custom_mode": mode, "armed": armed, "mav_type": mav_type}),
                (t, sysid, "SYS_STATUS", {"battery_remaining": battery}),
                (t, sysid, "GLOBAL_POSITION_INT", {"lat": at[0], "lon": at[1], "rel_alt_m": 0.0 if landed == 1 else 5.0}),
                (t, sysid, "EXTENDED_SYS_STATE", {"landed_state": landed})]
    return sorted(out + list(extra), key=lambda m: m[0])


def tlog(path, msgs):
    path.parent.mkdir(parents=True, exist_ok=True)
    return to.write_fixture_tlog(path, msgs)


T0 = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc).timestamp()


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


class HB:
    def __init__(self, sysid, custom_mode=0, armed=False, mav_type=2):
        self.sysid, self.custom_mode, self.base_mode, self.type, self.autopilot = sysid, custom_mode, (128 if armed else 0) | 1, mav_type, 3

    def get_srcSystem(self):
        return self.sysid


class FakeVehicle:
    """The attributes of sitl_mavlink_adapter._Vehicle the observer reads (no connection, nothing sent)."""

    def __init__(self, vid, binding, hb, last_hb):
        self.vid, self.binding, self.hb, self.last_hb = vid, binding, hb, last_hb


# ------------------------------------------------------------------------------------- complete observations
def test_complete_observation_of_a_flying_vehicle_from_sealed_sitl_telemetry():
    r = rec("drone_01", T_FLYING)
    f = fields(r)
    assert to.is_snapshot(r) and r["provenance"] == "REPLAY_RECORDED_SITL" and r["clock"]["source"] == "TLOG_RECEIPT"
    assert r["source"]["sha256"] == RUN["vehicles"]["drone_01"]["evidence_sha256"]["drone_01.tlog"]
    assert {k: f[k]["class"] for k in ("identity", "armed", "mode", "on_ground", "battery_percent", "position")} == dict.fromkeys(
        ("identity", "armed", "mode", "on_ground", "battery_percent", "position"), "OBSERVED")
    assert (f["armed"]["value"], f["mode"]["value"], f["on_ground"]["value"]) == (True, "GUIDED", False)
    assert f["link"] == {"class": "DERIVED", "value": "CONNECTED", "rule": f["link"]["rule"]}
    assert all(0 <= f[k]["age_s"] <= to.MAX_FIELD_AGE_S for k in f if "age_s" in f[k])
    assert f["task_state"]["value"] == "RUNNING" and f["completion"]["class"] == "UNKNOWN"
    assert f["waypoint_error_m"]["class"] == "UNKNOWN" and f["waypoint_error_m"]["reason"] == "ACTIVE_TARGET_NOT_DECLARED"
    with_target = fields(rec("drone_01", T_FLYING, target_index=1, waypoint_tolerance_m=1.0))
    assert with_target["waypoint_error_m"]["class"] == "DERIVED" and with_target["waypoint_tolerance_m"]["class"] == "DECLARED"
    idle = fields(rec("drone_01", T_IDLE))
    assert idle["task_state"]["value"] == "NOT_STARTED" and idle["at_declared_start"]["value"] is True


def test_completion_comes_only_from_the_trusted_report_never_from_disarm_or_position():
    done = rec("drone_01", T_D1_DONE)
    assert fields(done)["task_state"]["value"] == "COMPLETED"
    assert done["payload"]["observer"]["completion"]["status"] == "CONFIRMED_OBSERVATIONS"
    no_report = fields(rec("drone_01", T_D1_DONE, completion=False))          # same disarmed, landed, at-home frames
    assert (no_report["armed"]["value"], no_report["on_ground"]["value"], no_report["at_declared_start"]["value"]) == (False, True, True)
    assert no_report["task_state"]["value"] == "UNKNOWN" and "not inferred as completed" in no_report["task_state"]["rule"]
    ev = to.recorded_completion(RUN_DIR, TEL, "drone_01")
    ev["result"] = dict(ev["result"], completion_report=dict(ev["result"]["completion_report"], sha256="0" * 64))
    forged = to.recorded(ctx("drone_01"), TEL / EXE / "drone_01.tlog", at_utc=T_D1_DONE, sequence=1, completion_evidence=ev)
    assert fields(forged)["task_state"]["value"] == "UNKNOWN"
    assert "COMPLETION_REPORT_UNAVAILABLE_OR_MODIFIED" in forged["payload"]["observer"]["completion"]["errors"]
    rover = fields(rec("rover_01", T_ROVER_DONE))                               # the rover has no completion contract
    assert rover["armed"]["value"] is False and rover["task_state"]["value"] == "UNKNOWN"
    assert rover["on_ground"] == {"class": "DERIVED", "value": True, "rule": rover["on_ground"]["rule"]}


# ----------------------------------------------------------------------------- incomplete / stale / contradictory
def test_incomplete_data_is_unknown_and_never_reaches_the_engine(tmp_path):
    p = tlog(tmp_path / "hb_only.tlog", [(T0 + i * 0.5, 1, "HEARTBEAT", {"custom_mode": 0}) for i in range(4)])
    r = to.fixture(ctx("drone_01"), p, at_utc=iso(T0 + 2), sequence=1)
    f = fields(r)
    assert r["provenance"] == "SYNTHETIC"
    assert [k for k in ("battery_percent", "on_ground", "position", "at_declared_start") if f[k]["class"] == "UNKNOWN"] == \
        ["battery_percent", "on_ground", "position", "at_declared_start"]
    assert f["task_state"]["value"] == "UNKNOWN" and not {"battery_percent", "on_ground"} & set(r["payload"])
    out = to.observe_and_adapt(tmp_path / "c", MISSION, SITL_SCENARIO, [r], event_id="incomplete")
    assert out["action"] == "INTERVENTION_REQUIRED" and out["engine_called"] is False and out["execution_authorized"] is False
    assert not (tmp_path / "c/session").exists()


def test_stale_telemetry_is_a_link_loss_live_and_unknown_after_a_recording_ends(tmp_path):
    p = tlog(tmp_path / "stale.tlog", frames(T0))                              # last frame T0+1.5
    f = fields(to.fixture(ctx("drone_01"), p, at_utc=iso(T0 + 1.5 + 5), sequence=1))
    assert f["link"]["value"] == "DISCONNECTED" and f["available"]["value"] is False
    assert all(f[k]["class"] == "UNKNOWN" for k in ("armed", "mode", "battery_percent", "on_ground", "task_state"))
    ended = fields(rec("drone_01", "2026-11-28T14:46:00+00:00"))
    assert ended["link"]["class"] == "UNKNOWN" and "RECORDING_ENDED" in ended["link"]["reason"]
    with pytest.raises(to.NotObservable, match="CUT_BEFORE_RECORDING"):
        rec("drone_01", "2026-11-28T14:00:00+00:00")
    out = to.observe_and_adapt(tmp_path / "c", MISSION, SITL_SCENARIO, [rec("rover_01", "2026-11-28T14:46:00+00:00")],
                               event_id="ended")
    assert out["action"] == "INTERVENTION_REQUIRED" and out["engine_called"] is False


def test_contradictory_states_are_not_resolved_by_guessing(tmp_path):
    foreign = tlog(tmp_path / "two.tlog", frames(T0, extra=[(T0 + 0.2, 7, "HEARTBEAT", {"custom_mode": 4})]))
    f = fields(to.fixture(ctx("drone_01"), foreign, at_utc=iso(T0 + 1.6), sequence=1))
    assert f["identity"]["class"] == "UNKNOWN" and "FOREIGN_AUTOPILOT_SYSIDS [7]" in f["identity"]["reason"]
    assert f["available"]["value"] is False and f["task_state"]["value"] == "UNKNOWN" and f["armed"]["class"] == "UNKNOWN"
    # completion confirmed by the trusted report, but the link shows the vehicle armed again
    ev = to.recorded_completion(RUN_DIR, TEL, "drone_01")
    t = ev["available_from"] + 10
    s = to.read_frames(list(to.tlog_frames(tlog(tmp_path / "rearmed.tlog", frames(t - 1.5, armed=True)))), 1, until=t)
    a = to.assess(ctx("drone_01"), s, now=t, completion_evidence=ev)
    assert a["completion"]["status"] == "CONFIRMED_OBSERVATIONS" and a["fields"]["task_state"]["value"] == "UNKNOWN"
    assert "CONTRADICTION" in a["fields"]["task_state"]["rule"]
    # two snapshots of the same vehicle that disagree are refused by the bridge
    a1 = rec("drone_01", T_IDLE, seq=1)
    a2 = rec("drone_01", T_FLYING, seq=2)
    with pytest.raises(ValueError, match="CONFLICTING_FIELD"):
        ab.to_execution_event([a1, a2], event_id="x", sequence=1)


def test_identities_are_bound_and_never_mixed(tmp_path):
    rover_on_copter = tlog(tmp_path / "type.tlog", frames(T0, sysid=3, mav_type=2))
    f = fields(to.fixture(ctx("rover_01"), rover_on_copter, at_utc=iso(T0 + 1.6), sequence=1))
    assert "VEHICLE_TYPE_MISMATCH" in f["identity"]["reason"] and f["available"]["value"] is False
    other_sysid = fields(to.fixture(ctx("drone_02"), tlog(tmp_path / "d1.tlog", frames(T0)), at_utc=iso(T0 + 1.6), sequence=1))
    assert other_sysid["identity"]["class"] == "UNKNOWN" and other_sysid["task_state"]["value"] == "UNKNOWN"
    mixed = [rec("drone_01", T_IDLE)]
    other = to.task_context(MISSION, "drone_02", execution_id="EXE-other000001", binding=RUN["vehicles"]["drone_02"]["binding"])
    mixed.append(to.recorded(other, TEL / EXE / "drone_02.tlog", at_utc=T_IDLE, sequence=2))
    with pytest.raises(ValueError, match="MIXED_OR_MISSING_IDENTITIES"):
        ab.to_execution_event(mixed, event_id="x", sequence=1)
    copy = tmp_path / "mission"
    shutil.copytree(MISSION, copy)
    plan = copy / "plans/drone_1.plan"
    plan.write_bytes(plan.read_bytes().replace(b"149.165", b"149.166", 1))
    with pytest.raises(ValueError, match="PLAN_HASH_MISMATCH"):
        to.task_context(copy, "drone_01", execution_id=EXE, binding=RUN["vehicles"]["drone_01"]["binding"])


# ------------------------------------------------------------------------------------------ live vs replay
def _live_tlog(tmp_path, now, **kw):
    return tlog(tmp_path / EXE / "drone_01.tlog", frames(now - 1.6, **kw))


def test_live_needs_the_bound_link_and_its_own_fresh_log(tmp_path):
    now = time.time()
    path = _live_tlog(tmp_path, now)
    b = RUN["vehicles"]["drone_01"]["binding"]
    mono = time.monotonic()
    v = FakeVehicle("drone_01", b, HB(1), mono - 0.1)
    r = to.live(ctx("drone_01"), v, path, sequence=1, now_utc=datetime.fromtimestamp(now, timezone.utc), now_monotonic=mono)
    assert r["provenance"] == "LIVE_MAVLINK" and r["payload"]["observer"]["live_check"]["wall_age_s"] < 1
    assert fields(r)["task_state"]["value"] == "NOT_STARTED"
    cases = {"VEHICLE_OBJECT_NOT_BOUND": FakeVehicle("drone_02", RUN["vehicles"]["drone_02"]["binding"], HB(2), mono - 0.1),
             "LINK_AND_LOG_DISAGREE": FakeVehicle("drone_01", b, HB(1, armed=True), mono - 0.1),
             "NOT_LIVE": FakeVehicle("drone_01", b, HB(1), mono - 30.0),
             "NO_HEARTBEAT": FakeVehicle("drone_01", b, None, 0.0)}
    for reason, vehicle in cases.items():
        with pytest.raises(to.NotObservable, match=reason):
            to.live(ctx("drone_01"), vehicle, path, sequence=1, now_utc=datetime.fromtimestamp(now, timezone.utc), now_monotonic=mono)
    elsewhere = tlog(tmp_path / "EXE-other000001" / "drone_01.tlog", frames(now - 1.6))
    with pytest.raises(to.NotObservable, match="TLOG_NOT_THIS_EXECUTION"):
        to.live(ctx("drone_01"), v, elsewhere, sequence=1, now_utc=datetime.fromtimestamp(now, timezone.utc), now_monotonic=mono)


def test_a_historical_replay_is_never_admitted_as_live(tmp_path):
    sealed = TEL / EXE / "drone_01.tlog"                                       # right name, right execution folder
    v = FakeVehicle("drone_01", RUN["vehicles"]["drone_01"]["binding"], HB(1, custom_mode=9), time.monotonic() - 0.2)
    with pytest.raises(to.NotObservable, match="NOT_LIVE"):
        to.live(ctx("drone_01"), v, sealed, sequence=1)
    copy = tmp_path / EXE / "drone_01.tlog"
    copy.parent.mkdir()
    shutil.copyfile(sealed, copy)
    with pytest.raises(to.NotObservable, match="NOT_SEALED"):
        to.recorded(ctx("drone_01"), copy, at_utc=T_IDLE, sequence=1)
    r = rec("drone_01", T_IDLE)
    relabelled = dict(r, provenance="LIVE_MAVLINK", data_domain="SITL_LIVE")
    with pytest.raises(ValueError, match="INVALID_OBSERVATION"):
        ab.to_execution_event([relabelled], event_id="x", sequence=1)
    event, meta = ab.to_execution_event([r], event_id="x", sequence=1)
    assert (event["source_kind"], event["origin_kind"]) == ("REPLAY", "REAL_SITL") and meta["replay_at"] == r["clock"]["utc"]


def test_live_records_reach_the_engine_only_as_intervention(tmp_path):
    now = time.time()
    mono = time.monotonic()
    r = to.live(ctx("drone_01"), FakeVehicle("drone_01", RUN["vehicles"]["drone_01"]["binding"], HB(1), mono - 0.1),
                _live_tlog(tmp_path, now), sequence=1, now_utc=datetime.fromtimestamp(now, timezone.utc), now_monotonic=mono)
    out = to.observe_and_adapt(tmp_path / "c", MISSION, SITL_SCENARIO, [r], event_id="live",
                               now=datetime.fromtimestamp(now, timezone.utc))
    assert out["engine_called"] and out["action"] == "INTERVENTION_REQUIRED"
    assert out["reason"] == "LIVE_OBSERVER_NOT_ACCREDITED_IN_OFFLINE_MODULE" and out["execution_authorized"] is False


# ------------------------------------------------------------------------------- restart, causality, engine
def test_a_restarted_process_recomputes_the_same_record_and_cannot_claim_live():
    code = ("import json,sys;sys.path.insert(0,%r);sys.path.insert(0,%r);import test_task_observer as t;"
            "print(t.rec('drone_01',t.T_FLYING)['event_id'])" % (str(ROOT), str(ROOT / "tests")))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=True, cwd=ROOT)
    assert out.stdout.strip() == rec("drone_01", T_FLYING)["event_id"]
    with pytest.raises(to.NotObservable, match="NO_HEARTBEAT"):
        to.live(ctx("drone_01"), FakeVehicle("drone_01", RUN["vehicles"]["drone_01"]["binding"], None, 0.0),
                TEL / EXE / "drone_01.tlog", sequence=1)


def test_one_engine_session_consumes_three_replayed_instants_with_causality_and_provenance(tmp_path):
    seq = Seq()
    batches = [to.recorded_execution(MISSION, RUN_DIR, TEL, at_utc=t, seq=seq) for t in (T_IDLE, T_FLYING, T_D1_DONE)]
    assert [r["sequence"] for b in batches for r in b] == list(range(1, 10))
    session = MissionAdaptation.create(tmp_path / "s", MISSION, SITL_SCENARIO, execution_id=EXE)
    answers = []
    try:
        for n, batch in enumerate(batches, start=1):
            assert to.input_problems(batch) == []
            event, meta = ab.to_execution_event(batch, event_id=f"replay_{n}", sequence=n)
            assert meta["input_provenance"] == ["REPLAY_RECORDED_SITL"] and event["source_kind"] == "REPLAY"
            assert {p["event_id"] for p in meta["field_provenance"].values()} <= {r["event_id"] for r in batch}
            path = tmp_path / f"event_{n}.json"
            path.write_text(json.dumps(event))
            answers.append(session.process(path, replay_at=meta["replay_at"]))
        journal = session.export()
    finally:
        session.close()
    assert [(a["action"], a["reason"]) for a in answers] == [
        ("CONTINUE_MONITORING", "NO_ADAPTATION_TRIGGER"), ("WAIT_FOR_DEPENDENCY", "PREDECESSOR_NOT_CONFIRMED"),
        ("INTERVENTION_REQUIRED", "COMPLETION_REQUIRES_TRUSTED_EVIDENCE_READER")]
    assert all(a["execution_authorized"] is False and a["commands_sent"] == 0 for a in answers)
    received = [n for n in journal if n["decision"] == "OBSERVATION_RECEIVED"]
    import hashlib
    assert [n["detail"]["source_kind"] for n in received] == ["REPLAY"] * 3
    assert [n["detail"]["input_sha256"] for n in received] == [
        hashlib.sha256((tmp_path / f"event_{n}.json").read_bytes()).hexdigest() for n in (1, 2, 3)]
    assert all(b["previous_hash"] == a["decision_sha256"] for a, b in zip(journal, journal[1:]))   # hash-chained order


def test_observer_records_carry_no_authority():
    r = rec("drone_01", T_D1_DONE)
    assert r["commands_sent"] == 0 and r["execution_authorized"] is False
    assert r["payload"]["observer"]["commands_sent"] == 0 and r["payload"]["observer"]["execution_authorized"] is False
    forged = {k: v for k, v in r.items() if k != "event_id"} | {"execution_authorized": True}
    forged["event_id"] = mo._digest(forged)
    assert mo.validate(forged)


# ---------------------------------------------------------------------------------------- V1 continuity
def _v1_session(tmp_path, case):
    """A copy of a sealed offline case: its v1 mission and its recorded input observations."""
    c = ADAPT / case / "cycle"
    return c / "session/versions/v0001/mission", [json.loads(l) for l in (c / "input-observations.jsonl").read_text().splitlines()]


def _relabel(r, **payload):
    r = {k: v for k, v in r.items() if k != "event_id"} | {"payload": dict(r["payload"], **payload)}
    r["event_id"] = mo._digest(r)
    return r


def test_case_A_new_proposal_infeasible_while_v1_remains_safe(tmp_path):
    mission, records = _v1_session(tmp_path, "nominal")
    # drone_01 finished its task; its battery at the reserve is a label, but it has no V1 work left
    records = [_relabel(r, battery_percent=20.0) if r["vehicle_id"] == "drone_01" and "battery_percent" in r["payload"] else r
               for r in records]
    event, meta = ab.to_execution_event(records, event_id="alt", sequence=1)
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event))
    s = MissionAdaptation.create(tmp_path / "s", mission, SCENARIO, execution_id=event["execution_id"])
    try:
        result = s.process(path, now=datetime.fromisoformat(meta["replay_at"] or records[-1]["clock"]["utc"]) + timedelta(seconds=1),
                           candidate_ground_order=["GP_N1", "GP_N2"])     # an alternative that drops a pending point
        completed = set(s.state["completion"])
    finally:
        s.close()
    assert (result["action"], result["reason"]) == ("REJECT_ALTERNATIVE", "PROPOSAL_CHANGED_PENDING_OBJECTIVES")
    man = json.loads((mission / "manifest.json").read_bytes())
    a = pc.assess_v1(event, man, reserve_percent=20.0, completed=completed, proposal_result=result)
    assert (a["case"], a["v1"], a["proposal_rejected"]) == ("A", "V1_OBSERVED_SAFE", True)
    assert a["vehicles"]["drone_01"]["status"] == "DONE" and a["required_response"] == "CONTINUE_V1_UNDER_ITS_EXISTING_AUTHORIZATION"
    assert pc.recommend_hold(a) is None and a["authorization_changed"] is False


def test_case_B_observation_invalidates_v1_and_the_gap_is_visible(tmp_path):
    mission, _ = _v1_session(tmp_path, "B-no-viable-option")
    c = ADAPT / "B-no-viable-option/cycle"
    event = json.loads((c / "engine-event.json").read_bytes())
    man = json.loads((mission / "manifest.json").read_bytes())
    completed = set(json.loads((c / "session/state.json").read_bytes())["completion"])
    a = pc.assess_v1(event, man, reserve_percent=20.0, completed=completed,
                     proposal_result=json.loads((c / "engine-result.json").read_bytes()))
    assert (a["case"], a["v1"]) == ("B", "V1_OPERATIONALLY_INVALID") and a["proposal_rejected"]
    assert a["vehicles"]["drone_02"]["labels"] == ["VEHICLE_UNAVAILABLE"] and a["vehicles"]["drone_01"]["status"] == "DONE"
    assert set(a["mechanisms_that_apply"]) == {"ADMISSION_AT_START", "DEPENDENCY_RELEASE"} and a["gap"]
    # today: V1 approvals of the not-started vehicles are still accepted (no successor -> no supersession)
    now = datetime.now(timezone.utc)
    approvals = fixture_records(man, event["execution_id"], now)
    today = pc.v1_approvals_still_accepted(approvals, man, execution_id=event["execution_id"],
                                           runs_root=c / "session/offline-runs", now=now)
    assert today["drone_02"] == [] and today["rover_01"] == []
    # the proposal: only an operator-issued hold, bound to this manifest and grounded on B, would refuse them
    rec_ = pc.recommend_hold(a)
    assert rec_["effective"] is False and pc.validate_hold(rec_, manifest=man, execution_id=event["execution_id"],
                                                           assessment=a, evidence=[]) == ["NOT_A_HOLD_RECORD"]
    evidence = [json.loads(l) for l in (c / "input-observations.jsonl").read_text().splitlines()]
    ids = [r["event_id"] for r in evidence if r["vehicle_id"] == "drone_02"]
    hold = pc.make_hold(man, execution_id=event["execution_id"], assessment=a, operator_id="joel.moreno",
                        issued_at=now.isoformat(), evidence_event_ids=ids)
    assert pc.validate_hold(hold, manifest=man, execution_id=event["execution_id"], assessment=a, evidence=evidence) == []
    assert pc.check_with_hold(today["drone_02"], []) == ["PLAN_ON_HOLD"]


def test_hold_proposal_negative_cases(tmp_path):
    mission, _ = _v1_session(tmp_path, "B-no-viable-option")
    c = ADAPT / "B-no-viable-option/cycle"
    event = json.loads((c / "engine-event.json").read_bytes())
    man = json.loads((mission / "manifest.json").read_bytes())
    a = pc.assess_v1(event, man, reserve_percent=20.0, completed={"AIR_drone_01"})
    evidence = [json.loads(l) for l in (c / "input-observations.jsonl").read_text().splitlines()]
    ids = [evidence[-2]["event_id"]]
    exe = event["execution_id"]

    def hold(**kw):
        h = pc.make_hold(man, execution_id=exe, assessment=a, operator_id=kw.pop("operator_id", "joel.moreno"),
                         issued_at="2026-11-28T22:00:00+00:00", evidence_event_ids=kw.pop("ids", ids))
        if kw:
            h = {k: v for k, v in h.items() if k != "hold_id"} | kw
            h["hold_id"] = pc._sha(h)
        return h

    check = lambda h, **kw: pc.validate_hold(h, manifest=kw.get("manifest", man), execution_id=kw.get("exe", exe),
                                             assessment=kw.get("assessment", a), evidence=kw.get("evidence", evidence))
    for who in ("task_observer", "SupervisorAgent", "DroneAgent_drone_01", "adaptation-engine"):
        assert "ISSUER_IS_NOT_AN_OPERATOR" in check(hold(operator_id=who))
    assert "HOLD_EFFECT_IS_ONLY_BLOCKING" in check(hold(effect="RELEASE"))
    assert any(e.startswith("FIELDS_NOT_ALLOWED") for e in check(hold(execution_authorized=True)))
    assert any(e.startswith("FIELDS_NOT_ALLOWED") for e in check(hold(approval={"mode": "OPERATIONAL"})))
    assert "HOLD_TAMPERED" in check(dict(hold(), case="C"))
    assert "HOLD_NOT_FOR_THIS_MANIFEST_OR_EXECUTION" in check(hold(), exe="EXE-other000001")
    assert "EVIDENCE_NOT_PROVIDED" in check(hold(ids=["0" * 64]))
    safe = dict(a, case="A")
    assert "NO_GROUNDS: the assessment is not B or C" in check(hold(), assessment=safe)
    foreign = [dict(evidence[0], execution_id="EXE-other000001")]
    assert any(e.startswith("EVIDENCE_FROM_ANOTHER_MISSION") for e in check(hold(ids=[evidence[0]["event_id"]]), evidence=foreign))
    assert pc.check_with_hold([], ["ISSUER_IS_NOT_AN_OPERATOR"]) == []              # an invalid hold widens nothing


def test_case_C_unknown_state_requires_intervention():
    seq = Seq()
    records = to.recorded_execution(MISSION, RUN_DIR, TEL, at_utc=T_ROVER_DONE, seq=seq)
    event, _ = ab.to_execution_event(records, event_id="unknown", sequence=1)
    man = json.loads((MISSION / "manifest.json").read_bytes())
    a = pc.assess_v1(event, man, reserve_percent=20.0)
    assert (a["case"], a["v1"], a["required_response"]) == ("C", "V1_STATE_UNKNOWN", "INTERVENTION_REQUIRED")
    assert a["vehicles"]["rover_01"]["missing"] == ["task_state"]                  # disarmed, no completion contract
    assert {"drone_01", "drone_02"} <= {v for v, x in a["vehicles"].items() if "link" in x["missing"]}   # recording ended
    assert pc.recommend_hold(a)["effective"] is False
    assert to.input_problems(records)


# ------------------------------------------------------------- case B on a REAL controlled fault (sealed replay)
FAULT = ROOT / "evaluation/multivehicle_sitl_runs"
FAULT_MISSION = FAULT / "missions/SUP-20261127T190007Z-6ce40de7ee"
FAULT_RUN = next((FAULT / "runs").glob("*__EXE-f94c6caa37fc"))
FAULT_SCENARIO = ROOT / json.loads((FAULT_MISSION / "request.json").read_bytes())["scenario_path"]


def fault_records(at, seq=None):
    return to.recorded_execution(FAULT_MISSION, FAULT_RUN, FAULT / "telemetry", at_utc=at, seq=seq or Seq(),
                                 vehicles=["drone_01", "drone_02"])           # the rover was never released: no tlog


def test_case_B_on_the_recorded_gcs_silence_fault(tmp_path):
    run = json.loads((FAULT_RUN / "run.json").read_bytes())
    assert run["data_kind"] == "REAL_SITL" and run["fault_injection"] == {"drone_01": {"kind": "GCS_HEARTBEAT_SILENCE", "from_step": 2}}
    man = json.loads((FAULT_MISSION / "manifest.json").read_bytes())
    before = pc.assess_v1(ab.to_execution_event(fault_records("2026-11-27T19:25:00+00:00"), event_id="b", sequence=1)[0],
                          man, reserve_percent=20.0)
    assert before["vehicles"]["drone_01"]["status"] == "SAFE" and before["case"] == "C"   # rover not observed at all
    during = fault_records("2026-11-27T19:25:10+00:00")
    f = fields(during[0])
    assert f["mode"]["value"] == "RTL" and f["autopilot_failsafe"]["class"] == "OBSERVED"
    assert f["autopilot_failsafe"]["value"] == {"text": "GCS Failsafe", "active": True, "severity": 4}
    assert f["available"] == {"class": "DERIVED", "value": False, "rule": f["available"]["rule"]}
    assert f["link"]["value"] == "CONNECTED" and f["task_state"]["value"] == "RUNNING"
    event, _ = ab.to_execution_event(during, event_id="fault", sequence=1)
    a = pc.assess_v1(event, man, reserve_percent=20.0)
    assert (a["case"], a["v1"]) == ("B", "V1_OPERATIONALLY_INVALID")
    assert a["vehicles"]["drone_01"]["labels"] == ["VEHICLE_UNAVAILABLE"]
    assert {"DEPENDENCY_RELEASE", "AUTOPILOT_FAILSAFES", "ENGINE_INTERVENTION"} <= set(a["mechanisms_that_apply"])
    out = to.observe_and_adapt(tmp_path / "c", FAULT_MISSION, FAULT_SCENARIO, during, event_id="gcs_failsafe")
    assert (out["action"], out["reason"], out["origin_kind"]) == ("INTERVENTION_REQUIRED", "ACTIVE_TASK_SAFETY_EVENT", "REAL_SITL")
    assert out["source_kind"] == "REPLAY" and out["execution_authorized"] is False
    # what the existing mechanism did in the recorded run: the dependent rover was not released
    assert [d["decision"] for d in run["decisions"] if d.get("vehicle_id") == "rover_01"][-1] == "ROVER_NOT_RELEASED"
    landed = fields(fault_records("2026-11-27T19:25:53+00:00")[0])
    assert landed["armed"]["value"] is False and landed["task_state"]["value"] == "UNKNOWN"     # not "completed"


def test_a_cleared_failsafe_does_not_keep_the_vehicle_unavailable(tmp_path):
    extra = [(T0 + 0.1, 1, "STATUSTEXT", {"text": "GCS Failsafe"}), (T0 + 1.1, 1, "STATUSTEXT", {"text": "GCS Failsafe Cleared"})]
    f = fields(to.fixture(ctx("drone_01"), tlog(tmp_path / "fs.tlog", frames(T0, extra=extra)), at_utc=iso(T0 + 1.6), sequence=1))
    assert f["autopilot_failsafe"]["value"]["active"] is False and f["available"]["value"] is True
