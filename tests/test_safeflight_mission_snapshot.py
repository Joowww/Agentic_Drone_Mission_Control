"""Mission snapshot for SafeFlight (tfg.safeflight-mission/1 inside safeflight.supervisor-view/2).

Producer (export), reference reader (read) and the exact SafeFlight consumer copy pinned for tfg.safeflight-projection/1.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from mission_control.execution import coordinator as mv
from mission_control.authorization import operator_auth as oa
from mission_control.authorization import plan_hold as ph
from mission_control.observation.safeflight import mission as sm
from mission_control.observation.safeflight.view import write_atomic
from mission_control.interfaces.cli import operator_console as console
from tests.sitl_operator_approvals import TEST_KEY, TEST_OPERATOR, TEST_TRUST, operator_records, use_test_trust

ROOT = Path(__file__).resolve().parents[1]
MISSION = ROOT / "evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission"
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
RUN = FLIGHT / "runs/SUP-20261128T143626Z-cfd65e71bf__EXE-240672bc97e8"
FIX = Path(__file__).parent / "contract_fixtures"
FIXTURES = FIX / "safeflight_mission_v1"
PIN = json.loads((FIX / "safeflight_view_v2_pin.json").read_bytes())
_spec = importlib.util.spec_from_file_location("pinned_safeflight_adapter_mission", FIX / PIN["fixture"])
consumer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(consumer)
EXE = "EXE-0123456789ab"


def completed():
    return sm.export(MISSION, run_dir=RUN, approvals=FLIGHT / "approvals")


def adapter(at: str):
    t = datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    fleet = SimpleNamespace(vehicles={"drone_01": None, "drone_02": None})
    return consumer.SupervisorFleetAdapter(fleet, clock=lambda: t + 1)


@pytest.fixture
def trust(monkeypatch):
    use_test_trust(monkeypatch)
    monkeypatch.setattr(ph, "operator_authenticator", lambda: oa.HoldAuthenticator(TEST_TRUST))


def signed_hold(root, exe=EXE):
    text, req = console.build_review(MISSION, action="HOLD", execution_id=exe)
    env = console.sign_request(req, text, TEST_KEY, operator_id=TEST_OPERATOR, confirmation=console.phrase(req))
    man = json.loads((MISSION / "manifest.json").read_bytes())
    ph.create_hold(root, man, exe, plan_version=1, operator_id=TEST_OPERATOR, credential_for=lambda s: env,
                   assessment={"case": "B", "v1": "V1_OPERATIONALLY_INVALID"}, evidence=[], reason="TEST hold")


# ------------------------------------------------------------------ authentic snapshots of a Supervisor mission

def test_real_sitl_flight_is_completed_with_its_evidence():
    s = completed()
    m = s["mission"]
    assert m["state"] == "COMPLETED" and m["data_kind"] == "REAL_SITL" and m["execution_id"] == "EXE-240672bc97e8"
    assert m["run_verification"]["status"] == "VERIFIED" and m["run_verification"]["failed_checks"] == []
    assert {v["source_vehicle_id"]: v["sysid"] for v in m["vehicles"]} == {"drone_01": 1, "drone_02": 2, "rover_01": 3}
    assert all(v["sysid_source"] == "RUN_BINDING" for v in m["vehicles"])
    drone = m["vehicles"][0]
    assert "COPTER_COMPLETION_CONTRACT_CONFIRMED" in drone["state_basis"]
    assert any(b.startswith("ROVER_COMPLETION_FROM_RUN_RECORD") for b in m["vehicles"][2]["state_basis"])
    # historical unsigned approvals stay evidence: the run accepted them, the snapshot never calls them VERIFIED
    assert {v["authorization"]["status"] for v in m["vehicles"]} == {"ACCEPTED_BY_RECORDED_RUN"}
    assert {v["authorization"]["signed"] for v in m["vehicles"]} == {False}
    kinds = [e["kind"] for e in m["events"]]
    assert kinds[0] == "MISSION_PLANNED" and kinds[-1] == "RUN_END" and kinds.count("RESULT") == 3
    assert s["timestamp"] == m["events"][-1]["at"] == "2026-11-28T14:45:20.583403Z"
    assert m["execution_authorized"] is False and m["commands_sent"] == 0
    assert sm.read(s)["state"] == "COMPLETED"


def test_same_mission_before_execution_is_planned():
    s = sm.export(MISSION)
    m = s["mission"]
    assert m["state"] == "PLANNED" and m["execution_id"] is None and s["run_id"] == m["mission_id"]
    assert all(v["sysid_source"] == "FLEET_DECLARATION" for v in m["vehicles"])
    assert m["hold"]["status"] == "NOT_EVALUATED" and m["data_kind"] == "PLANNING_ONLY"
    assert sm.read(s)["state"] == "PLANNED"


def test_export_is_deterministic_and_matches_the_committed_fixtures():
    assert completed() == json.loads((FIXTURES / "completed_real_sitl.json").read_bytes())
    assert sm.export(MISSION) == json.loads((FIXTURES / "planned.json").read_bytes())


def test_export_creates_nothing(tmp_path):
    copy_dir = tmp_path / "mission"
    shutil.copytree(MISSION, copy_dir)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    sm.export(copy_dir, execution_id=EXE, runs_root=tmp_path, approvals={})
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before


# ------------------------------------------------------------------ the actual SafeFlight consumer

def test_pinned_consumer_ingests_planned_then_completed_and_stays_read_only():
    planned, done = sm.export(MISSION), completed()
    a = adapter(done["timestamp"])
    a.ingest(planned)
    assert a.external_view("drone_01")["state"] == "PLANNED"
    a.ingest(done)                      # later evidence, another run id: accepted
    for vid in ("drone_01", "drone_02", "rover"):
        view = a.external_view(vid)
        assert view["state"] == "COMPLETED" and view["source"] == "EXTERNAL_READ_ONLY"
        assert view["authenticated_live_telemetry"] is False and view["position"] is None
    assert a.external_view("drone_01")["plan"] == {"id": done["vehicles"][0]["plan"]["id"],
                                                   "sha256": done["mission"]["vehicles"][0]["plan"]["sha256"]}
    with pytest.raises(ValueError, match="repetido"):
        a.ingest(done)                  # re-exporting never refreshes: same evidence, same timestamp


def test_written_file_round_trips(tmp_path):
    s = completed()
    path = write_atomic(tmp_path / "snapshot.json", s)
    assert sm.read(json.loads(path.read_bytes())) == sm.read(s)


# ------------------------------------------------------------------ approval and hold states

def test_signed_approval_makes_approved_only_with_trust(tmp_path, trust):
    records = operator_records(MISSION, EXE)
    s = sm.export(MISSION, execution_id=EXE, approvals=records, runs_root=tmp_path)
    assert s["mission"]["state"] == "APPROVED"
    v = s["mission"]["vehicles"][0]
    assert v["authorization"]["status"] == "VERIFIED" and v["authorization"]["signed"] is True
    view = sm.read(s)
    assert view["state"] == "APPROVED" and not view["vehicles"][0]["authorization_expired"]
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    assert sm.read(s, now=later)["vehicles"][0]["authorization_expired"] is True
    a = adapter(s["timestamp"])
    a.ingest(s)
    assert a.external_view("rover")["state"] == "APPROVED"


def test_without_trust_a_signed_approval_is_not_verified(tmp_path, monkeypatch):
    use_test_trust(monkeypatch)
    records = operator_records(MISSION, EXE)
    monkeypatch.setattr(oa, "trust_store", lambda: None)        # this host: operational authorization disabled
    s = sm.export(MISSION, execution_id=EXE, approvals=records, runs_root=tmp_path)
    v = s["mission"]["vehicles"][0]
    assert s["mission"]["state"] == "PLANNED" and v["authorization"]["status"] == "NOT_VERIFIED"
    assert v["authorization"]["problems"]


def test_unsigned_historical_approval_is_only_a_record(tmp_path):
    s = sm.export(MISSION, execution_id=EXE, approvals=FLIGHT / "approvals", runs_root=tmp_path)
    assert s["mission"]["state"] == "PLANNED"
    assert {v["authorization"]["status"] for v in s["mission"]["vehicles"]} == {"UNSIGNED_RECORD"}


def test_approval_without_execution_is_not_evaluated():
    s = sm.export(MISSION, approvals=FLIGHT / "approvals")
    assert {v["authorization"]["status"] for v in s["mission"]["vehicles"]} == {"NOT_EVALUATED"}


def test_consumed_approval_without_its_run_is_unknown(tmp_path, trust):
    records = operator_records(MISSION, EXE)
    claims = tmp_path / ".approval-claims"
    claims.mkdir()
    (claims / sm._sha(str(mv._approval_id(records["drone_01"])).encode())).write_text(EXE)
    s = sm.export(MISSION, execution_id=EXE, approvals=records, runs_root=tmp_path)
    d1 = s["mission"]["vehicles"][0]
    assert d1["state"] == "UNKNOWN" and d1["authorization"]["status"] == "CONSUMED"
    assert s["mission"]["state"] == "UNKNOWN"


def test_verified_hold_is_on_hold_and_blocks_approved(tmp_path, trust):
    signed_hold(tmp_path)
    s = sm.export(MISSION, execution_id=EXE, approvals=operator_records(MISSION, EXE), runs_root=tmp_path)
    assert s["mission"]["state"] == "ON_HOLD" and s["mission"]["hold"]["status"] == "ACTIVE"
    assert {v["state"] for v in s["mission"]["vehicles"]} == {"ON_HOLD"}
    assert "HOLD_ACTIVE" in [e["kind"] for e in s["mission"]["events"]]
    assert sm.read(s)["state"] == "ON_HOLD"


def test_hold_without_verification_is_unknown(tmp_path, trust, monkeypatch):
    signed_hold(tmp_path)
    monkeypatch.setattr(ph, "operator_authenticator", lambda: None)     # the reader cannot verify the entry
    s = sm.export(MISSION, execution_id=EXE, runs_root=tmp_path)
    assert s["mission"]["hold"]["status"] == "INVALID" and s["mission"]["state"] == "UNKNOWN"


# ------------------------------------------------------------------ incomplete or altered sources

def test_tampered_run_is_never_completed(tmp_path):
    shutil.copytree(FLIGHT, tmp_path / "flight")
    run = tmp_path / "flight" / "runs" / RUN.name
    trace = run / "drone_01.trace.jsonl"
    trace.write_bytes(trace.read_bytes() + b"\n")
    s = sm.export(MISSION, run_dir=run)
    assert s["mission"]["run_verification"]["status"] == "NOT_VERIFIED"
    assert {v["state"] for v in s["mission"]["vehicles"]} == {"UNKNOWN"}
    assert sm.read(s)["state"] == "UNKNOWN"


def test_export_refusals(tmp_path):
    shutil.copytree(MISSION, tmp_path / "m")
    plan = tmp_path / "m" / "plans" / "drone_1.plan"
    plan.chmod(0o644)
    plan.write_bytes(plan.read_bytes() + b" ")
    with pytest.raises(sm.ExportRefused, match="MISSION_NOT_VERIFIABLE"):
        sm.export(tmp_path / "m")
    with pytest.raises(sm.ExportRefused, match="MISSION_NOT_VERIFIABLE"):
        sm.export(tmp_path / "missing")
    with pytest.raises(sm.ExportRefused, match="RUN_OF_ANOTHER_EXECUTION"):
        sm.export(MISSION, run_dir=RUN, execution_id=EXE)
    with pytest.raises(sm.ExportRefused, match="EXECUTION_ID_FORMAT"):
        sm.export(MISSION, execution_id="RUN-1")


# ------------------------------------------------------------------ the reader rejects ambiguity

def _mut(fn):
    s = copy.deepcopy(completed())
    fn(s)
    return s


def _set(path, value):
    def apply(s):
        target = s
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return apply


@pytest.mark.parametrize("change, reason", [
    (_set(["mission", "schema"], "tfg.safeflight-mission/2"), "MISSION_SCHEMA_NOT_SUPPORTED"),
    (_set(["schema"], "safeflight.supervisor-view/1"), "VIEW_SCHEMA_NOT_SUPPORTED"),
    (lambda s: s["mission"].pop("hold"), "MISSION_FIELDS"),
    (_set(["mission", "extra"], 1), "MISSION_FIELDS"),
    (_set(["mission", "execution_authorized"], True), "SNAPSHOT_CLAIMS_AUTHORITY"),
    (_set(["run_id"], "SUP-20261128T143626Z-cfd65e71bf"), "RUN_ID_MISMATCH"),
    (_set(["mission", "state"], "PLANNED"), "MISSION_STATE_INCONSISTENT"),
    (_set(["mission", "data_kind"], "SIMULATED_ADAPTER"), "COMPLETION_DATA_KIND"),
    (_set(["mission", "run_verification", "status"], "NOT_VERIFIED"), "STATE_WITHOUT_RUN"),
    (_set(["mission", "vehicles", 0, "sysid"], 2), "SYSID_REPEATED"),
    (_set(["vehicles", 0, "state"], "PLANNED"), "VEHICLE_STATE"),
    (_set(["vehicles", 0, "plan", "sha256"], "0" * 64), "PLAN_BINDING"),
    (_set(["mission", "vehicles", 0, "authorization", "status"], "VERIFIED"), "VERIFIED_AUTHORIZATION_WITHOUT"),
    (_set(["mission", "vehicles", 0, "authorization", "status"], "MAYBE"), "AUTHORIZATION_FIELDS"),
    (_set(["timestamp"], "2026-11-28T15:00:00Z"), "SNAPSHOT_TIME_IS_NOT_THE_LAST_EVIDENCE"),
    (lambda s: s["mission"]["events"].reverse(), "EVENTS_NOT_ORDERED_UTC"),
    (lambda s: s["vehicles"].pop(), "VEHICLE_LISTS_DIFFER"),
])
def test_reader_rejects(change, reason):
    with pytest.raises(sm.SnapshotRejected, match=reason):
        sm.read(_mut(change))


def test_reader_rejects_ambiguous_approval_and_hold():
    planned = sm.export(MISSION)

    def approved_without_signature(s):
        for v in s["mission"]["vehicles"]:
            v["state"] = "APPROVED"
        for v in s["vehicles"]:
            v["state"] = "APPROVED"
        s["mission"]["state"] = "APPROVED"
    s = copy.deepcopy(planned)
    approved_without_signature(s)
    with pytest.raises(sm.SnapshotRejected, match="AMBIGUOUS_APPROVAL"):
        sm.read(s)
    s = copy.deepcopy(planned)
    for v in s["mission"]["vehicles"] + s["vehicles"]:
        v["state"] = "ON_HOLD"
    s["mission"]["state"] = "ON_HOLD"
    with pytest.raises(sm.SnapshotRejected, match="AMBIGUOUS_HOLD"):
        sm.read(s)


def test_aggregate():
    assert sm.aggregate(["COMPLETED", "COMPLETED"]) == "COMPLETED"
    assert sm.aggregate(["COMPLETED", "PLANNED"]) == "UNKNOWN"
    assert sm.aggregate(["FAILED", "COMPLETED"]) == "FAILED"
    assert sm.aggregate(["APPROVED", "PLANNED"]) == "PLANNED"
    assert sm.aggregate(["APPROVED", "APPROVED"]) == "APPROVED"
    assert sm.aggregate(["ON_HOLD"]) == "ON_HOLD"
    assert sm.aggregate([]) == "UNKNOWN"


def test_committed_fixtures_for_the_consumer():
    """Every fixture is either accepted by the reference reader and the pinned consumer, or rejected with the
    reason its name declares."""
    index = json.loads((FIXTURES / "index.json").read_bytes())
    for name, expect in index["fixtures"].items():
        snap = json.loads((FIXTURES / name).read_bytes())
        if expect["reader"] == "ACCEPT":
            assert sm.read(snap)["state"] == expect["state"], name
            a = adapter(snap["timestamp"])
            a.ingest(snap)
            assert {k: a.external_view(k)["state"] for k in ("drone_01", "drone_02", "rover")} == \
                {"drone_01": expect["state"], "drone_02": expect["state"], "rover": expect["state"]}, name
        else:
            with pytest.raises(sm.SnapshotRejected, match=expect["reason"]):
                sm.read(snap)
