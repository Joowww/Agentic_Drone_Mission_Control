"""tfg.plan-hold/1: persistent logical block on NEW starts of one manifest in one execution.

The repository has no verifiable operator authentication, so create/release are disabled in production; every test
that needs an ACTIVE hold installs OperatorAuthForTests (an HMAC key held by the test only, explicitly not an operator
authentication scheme). Nothing here sends MAVLink or starts SITL; runs use the deterministic adapter under tmp_path."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

import pytest

from multiagent.supervisor import plan_continuity as pc
from mission_control.execution import coordinator as mv
from mission_control.authorization import plan_hold as ph
from mission_control.interfaces.cli.preparation_demo import fixture_records

ROOT = Path(__file__).resolve().parents[1]
ADAPT = ROOT / "evaluation/observation_adaptation_20261128"
V1 = ADAPT / "B-no-viable-option/cycle/session/versions/v0001/mission"
MAN = json.loads((V1 / "manifest.json").read_bytes())
V2_MAN = json.loads((ADAPT / "A-drone-unavailable/cycle/session/versions/v0002/mission/manifest.json").read_bytes()) \
    if (ADAPT / "A-drone-unavailable/cycle/session/versions/v0002/mission/manifest.json").exists() else None
EVENT = json.loads((ADAPT / "B-no-viable-option/cycle/engine-event.json").read_bytes())
EXE = EVENT["execution_id"]
EVIDENCE = [json.loads(l) for l in (ADAPT / "B-no-viable-option/cycle/input-observations.jsonl").read_text().splitlines()]
ASSESS_B = pc.assess_v1(EVENT, MAN, reserve_percent=20.0, completed={"AIR_drone_01"})
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
SITL_MAN = json.loads((ROOT / "evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission/manifest.json").read_bytes())


class OperatorAuthForTests:
    """TEST ONLY. A key in the test process stands in for an operator credential so the effect path can be exercised.
    It proves nothing about who an operator is and is never installed outside tests."""
    scheme = "TEST_ONLY_HMAC"

    def __init__(self, key: bytes, operators: dict):
        self.key, self.operators = key, operators          # {operator_id: set of manifest_sha256 it may act on}

    def sign(self, operator_id):
        return lambda stmt: {"scheme": self.scheme, "operator_id": operator_id,
                             "mac": hmac.new(self.key, operator_id.encode() + b"\0" + stmt, hashlib.sha256).hexdigest()}

    def verify(self, stmt: bytes, credential: dict) -> str:
        oid = credential.get("operator_id", "")
        good = hmac.new(self.key, oid.encode() + b"\0" + stmt, hashlib.sha256).hexdigest()
        if credential.get("scheme") != self.scheme or not hmac.compare_digest(good, credential.get("mac", "")):
            raise PermissionError("bad credential")
        return oid

    def authorized(self, operator_id, action, scope) -> bool:
        return action in ("HOLD", "RELEASE") and scope["manifest_sha256"] in self.operators.get(operator_id, set())


@pytest.fixture
def auth(monkeypatch):
    a = OperatorAuthForTests(secrets.token_bytes(32), {"op.joel": {MAN["manifest_sha256"], SITL_MAN["manifest_sha256"]}})
    monkeypatch.setattr(ph, "operator_authenticator", lambda: a)
    return a


def hold(root, auth, *, man=MAN, exe=EXE, operator="op.joel", signer=None):
    return ph.create_hold(root, man, exe, plan_version=1, operator_id=operator, credential_for=signer or auth.sign(operator),
                          assessment=ASSESS_B, evidence=[e for e in EVIDENCE if e["execution_id"] == exe] if man is MAN else [],
                          reason="drone_02 unavailable: V1 invalid")


def starts(root, man=MAN, exe=EXE, now=None):
    now = now or datetime.now(timezone.utc)
    approvals = fixture_records(man, exe, now)
    st = ph.state(root, man, exe)
    return {v["vehicle_id"]: mv.check_approval(approvals[v["vehicle_id"]], mission_id=man["mission_id"],
                                               vehicle_id=v["vehicle_id"], plan_sha256=v["plan"]["sha256"],
                                               execution_id=exe, manifest=man, now=now, hold=st)
            for v in man["vehicles"]}


# --------------------------------------------------------------------------------- real authentication state
def test_production_has_no_operator_authentication_and_disables_create_and_release(tmp_path):
    assert ph.operator_authenticator() is None and ph.AUTHENTICATION_STATUS.startswith("NOT_AVAILABLE")
    with pytest.raises(ph.HoldOperationDisabled, match="NOT_AVAILABLE"):
        ph.create_hold(tmp_path, MAN, EXE, plan_version=1, operator_id="joel", credential_for=lambda s: {"sig": "x"},
                       assessment=ASSESS_B, evidence=EVIDENCE, reason="B")
    with pytest.raises(ph.HoldOperationDisabled):
        ph.release_hold(tmp_path, MAN, EXE, plan_version=1, operator_id="joel", credential_for=lambda s: {}, reason="r")
    st = ph.state(tmp_path, MAN, EXE)
    assert (st["status"], st["hold_active"], st["blocks_new_starts"], st["refused_attempts"]) == ("NONE", False, False, 2)
    assert starts(tmp_path) == {"drone_01": [], "drone_02": [], "rover_01": []}      # nothing pretends to be held


def test_requests_from_agents_observer_or_replay_have_no_effect(tmp_path):
    for by in ({"role": "AGENT", "id": "SupervisorAgent"}, {"role": "OBSERVER", "id": "task_observer"},
               {"role": "REPLAY", "id": "observation_scenarios"}, {"role": "MODEL", "id": "qwen3-4b"}):
        ph.request_hold(tmp_path, MAN, EXE, plan_version=1, requested_by=by, assessment=ASSESS_B, evidence=EVIDENCE)
    st = ph.state(tmp_path, MAN, EXE)
    assert st["status"] == "REQUESTED" and len(st["requests"]) == 4 and not st["blocks_new_starts"] and not st["hold_active"]
    assert all(p == [] for p in starts(tmp_path).values())
    with pytest.raises(ValueError, match="NO_GROUNDS"):
        ph.request_hold(tmp_path, MAN, EXE, plan_version=1, requested_by={"role": "AGENT", "id": "x"},
                        assessment=dict(ASSESS_B, case="A"), evidence=EVIDENCE)
    with pytest.raises(ValueError, match="EVIDENCE_FROM_ANOTHER_SCOPE"):
        ph.request_hold(tmp_path, MAN, "EXE-other000001", plan_version=1, requested_by={"role": "AGENT", "id": "x"},
                        assessment=ASSESS_B, evidence=EVIDENCE)


# --------------------------------------------------------------------------------------- effect, with test auth
def test_an_active_hold_refuses_new_starts_even_with_an_existing_operational_approval(tmp_path, auth):
    hold(tmp_path, auth, man=SITL_MAN, exe="EXE-240672bc97e8")
    rec = json.loads((FLIGHT / "approvals/drone_01.approval.json").read_bytes())     # sealed historical record
    assert rec["source"] == "OPERATOR_CLI"
    v = next(x for x in SITL_MAN["vehicles"] if x["vehicle_id"] == "drone_01")
    at = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)                           # inside its validity window
    kw = dict(mission_id=SITL_MAN["mission_id"], vehicle_id="drone_01", plan_sha256=v["plan"]["sha256"],
              execution_id="EXE-240672bc97e8", manifest=SITL_MAN, now=at, backend="REAL_SITL")
    # since tfg.operator-authorization/1 an unsigned OPERATOR_CLI record is evidence only: without the hold it is
    # refused for lacking a signature (and for nothing else); with the hold, the hold is reported first
    assert mv.check_approval(rec, **kw)[0].startswith("OPERATOR_SIGNATURE_REQUIRED")
    st = ph.state(tmp_path, SITL_MAN, "EXE-240672bc97e8")
    assert st["status"] == "ACTIVE" and st["hold_active"]
    assert mv.check_approval(rec, **kw, hold=st)[0].startswith("PLAN_ON_HOLD")


def test_scope_is_one_manifest_and_one_execution(tmp_path, auth):
    hold(tmp_path, auth)
    assert all(p[0].startswith("PLAN_ON_HOLD") for p in starts(tmp_path).values())
    assert all(p == [] for p in starts(tmp_path, exe="EXE-other000001").values())
    assert all(p == [] for p in starts(tmp_path, man=SITL_MAN).values())


def test_only_an_authorized_operator_counts(tmp_path, auth):
    with pytest.raises(PermissionError):
        hold(tmp_path, auth, operator="SupervisorAgent")                               # not an authorized operator
    with pytest.raises(PermissionError):
        hold(tmp_path, auth, signer=OperatorAuthForTests(b"other", {}).sign("op.joel"))   # forged credential
    other = dict(MAN, manifest_sha256="f" * 64)
    with pytest.raises(PermissionError):                                               # operator not allowed there
        ph.create_hold(tmp_path, other, EXE, plan_version=1, operator_id="op.joel", credential_for=auth.sign("op.joel"),
                       assessment=ASSESS_B, evidence=[], reason="x")
    # a hand-written HOLD with a consistent chain but no valid credential: blocks (INVALID), never "active"
    ph._append(tmp_path, ph.scope_of(MAN, EXE, 1), "HOLD", by={"role": "OPERATOR", "id": "op.joel"},
               credential={"scheme": "TEST_ONLY_HMAC", "operator_id": "op.joel", "mac": "0" * 64})
    st = ph.state(tmp_path, MAN, EXE)
    assert st["status"] == "INVALID" and st["blocks_new_starts"] and not st["hold_active"]
    assert all(p[0].startswith("PLAN_HOLD_STATE_INVALID") for p in starts(tmp_path).values())


def test_a_hold_written_without_authentication_is_unverifiable_and_fails_closed(tmp_path, monkeypatch):
    ph._append(tmp_path, ph.scope_of(MAN, EXE, 1), "HOLD", by={"role": "OPERATOR", "id": "joel"}, credential={"local": "declared"})
    st = ph.state(tmp_path, MAN, EXE)
    assert st["status"] == "INVALID" and not st["hold_active"] and "UNVERIFIABLE" in st["problems"][0]
    ph._append(tmp_path / "r", ph.scope_of(MAN, EXE, 1), "RELEASE", by={"role": "OPERATOR", "id": "joel"})
    assert ph.state(tmp_path / "r", MAN, EXE)["blocks_new_starts"]                     # a forged release blocks too


# ---------------------------------------------------------------------------------- tampering, persistence
def _log(root, man=MAN, exe=EXE):
    return ph._paths(root, man["manifest_sha256"], exe)


@pytest.mark.parametrize("damage", ["edit", "truncate", "drop_log", "drop_head", "reorder", "other_scope", "version"])
def test_tampered_store_blocks_only_the_affected_scope(tmp_path, auth, damage):
    hold(tmp_path, auth)
    ph.request_hold(tmp_path, MAN, EXE, plan_version=1, requested_by={"role": "AGENT", "id": "a"}, assessment=ASSESS_B, evidence=EVIDENCE)
    ph.request_hold(tmp_path, SITL_MAN, "EXE-240672bc97e8", plan_version=1, requested_by={"role": "AGENT", "id": "a"},
                    assessment=dict(ASSESS_B), evidence=[])
    log, head = _log(tmp_path)
    lines = log.read_text().splitlines()
    if damage == "edit":
        log.write_text("\n".join([lines[0].replace("V1 invalid", "V1 fine")] + lines[1:]) + "\n")
    elif damage == "truncate":
        log.write_text(lines[0] + "\n")
    elif damage == "drop_log":
        log.unlink()
    elif damage == "drop_head":
        head.unlink()
    elif damage == "reorder":
        log.write_text("\n".join(lines[::-1]) + "\n")
    elif damage == "other_scope":
        other = _log(tmp_path, SITL_MAN, "EXE-240672bc97e8")[0].read_text().splitlines()[0]
        log.write_text("\n".join(lines + [other]) + "\n")
    elif damage == "version":
        ph._append(tmp_path, ph.scope_of(MAN, EXE, 2), "REQUEST", by={"role": "AGENT", "id": "a"})
    st = ph.state(tmp_path, MAN, EXE)
    assert st["status"] == "INVALID" and st["blocks_new_starts"] and not st["hold_active"]
    assert ph.state(tmp_path, SITL_MAN, "EXE-240672bc97e8")["status"] == "REQUESTED"          # other scope unaffected
    if damage != "version":
        with pytest.raises(ValueError, match="STORE_INVALID"):                        # nothing can be appended to fix it
            ph.request_hold(tmp_path, MAN, EXE, plan_version=1, requested_by={"role": "AGENT", "id": "a"},
                            assessment=ASSESS_B, evidence=EVIDENCE)


def test_deleting_both_files_is_the_stated_limitation(tmp_path, auth):
    hold(tmp_path, auth)
    log, head = _log(tmp_path)
    log.unlink()
    head.unlink()
    assert ph.state(tmp_path, MAN, EXE)["status"] == "NONE"      # undetectable without an external authenticated anchor


def test_the_hold_survives_a_restart_and_a_lost_authenticator_keeps_it_blocked(tmp_path, auth):
    hold(tmp_path, auth)
    reader = ("import json,sys,hmac,hashlib;sys.path[:0]=[%r,%r];from mission_control.authorization import plan_hold as ph;"
              "import test_plan_hold as t;key=bytes.fromhex(sys.argv[1]);"
              "a=t.OperatorAuthForTests(key,{'op.joel':{t.MAN['manifest_sha256']}}) if key else None;"
              "ph.operator_authenticator=lambda:a;s=ph.state(sys.argv[2],t.MAN,t.EXE);"
              "print(json.dumps([s['status'],s['hold_active'],s['blocks_new_starts']]))") % (str(ROOT), str(ROOT / "tests"))
    run = lambda key: json.loads(subprocess.run([sys.executable, "-c", reader, key, str(tmp_path)], capture_output=True,
                                                text=True, timeout=120, check=True, cwd=ROOT).stdout)
    assert run(auth.key.hex()) == ["ACTIVE", True, True]
    assert run("") == ["INVALID", False, True]                    # restart without authentication: still blocked


def test_concurrent_writers_keep_a_consistent_chain(tmp_path):
    code = ("import sys;sys.path[:0]=[%r,%r];from mission_control.authorization import plan_hold as ph;import test_plan_hold as t\n"
            "for i in range(5):ph.request_hold(sys.argv[1],t.MAN,t.EXE,plan_version=1,requested_by={'role':'AGENT','id':sys.argv[2]},"
            "assessment=t.ASSESS_B,evidence=t.EVIDENCE)") % (str(ROOT), str(ROOT / "tests"))
    procs = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path), f"w{i}"], cwd=ROOT) for i in range(8)]
    assert [p.wait(timeout=120) for p in procs] == [0] * 8
    st = ph.state(tmp_path, MAN, EXE)
    assert st["problems"] == [] and st["entries"] == 40 and st["status"] == "REQUESTED"


# --------------------------------------------------------------------------------- releases and new versions
def test_release_needs_the_operator_and_contradictions_fail_closed(tmp_path, auth):
    with pytest.raises(ValueError, match="RELEASE_CONTRADICTS_STATE"):
        ph.release_hold(tmp_path, MAN, EXE, plan_version=1, operator_id="op.joel", credential_for=auth.sign("op.joel"), reason="r")
    hold(tmp_path, auth)
    with pytest.raises(ValueError, match="HOLD_CONTRADICTS_STATE"):
        hold(tmp_path, auth)
    ph.release_hold(tmp_path, MAN, EXE, plan_version=1, operator_id="op.joel", credential_for=auth.sign("op.joel"),
                    reason="drone_02 replaced; reviewed")
    assert ph.state(tmp_path, MAN, EXE)["status"] == "RELEASED" and all(p == [] for p in starts(tmp_path).values())
    ph._append(tmp_path, ph.scope_of(MAN, EXE, 1), "RELEASE", by={"role": "OPERATOR", "id": "op.joel"},
               credential=auth.sign("op.joel")(b"not this entry"))
    assert ph.state(tmp_path, MAN, EXE)["status"] == "INVALID"


def test_a_new_plan_version_does_not_lift_the_hold_and_needs_its_own_authorization(tmp_path, auth):
    hold(tmp_path, auth)
    v2 = dict(MAN, mission_id="SUP-v2", manifest_sha256=hashlib.sha256(b"v2").hexdigest())
    mv.supersede(tmp_path, MAN, new_manifest=v2, reason="REPLANNED")
    assert ph.state(tmp_path, MAN, EXE)["hold_active"]                                   # V1 stays held
    now = datetime.now(timezone.utc)
    v1_approvals = fixture_records(MAN, EXE, now)
    v = MAN["vehicles"][1]
    reused = mv.check_approval(v1_approvals[v["vehicle_id"]], mission_id=v2["mission_id"], vehicle_id=v["vehicle_id"],
                               plan_sha256=v["plan"]["sha256"], execution_id=EXE, manifest=v2, now=now,
                               hold=ph.state(tmp_path, v2, EXE))
    assert reused and not reused[0].startswith("PLAN_ON_HOLD")          # V2 is not held, but V1's approval is refused


# ----------------------------------------------------------------------------- run_mission: new starts only
class HoldDuringExecution(mv.DeterministicSimAdapter):
    """Creates the hold while drone_01 is executing (through the test authenticator)."""

    def __init__(self, root, auth, exe):
        super().__init__()
        self.root, self.auth, self.exe = root, auth, exe

    def execute(self, vehicle_id, binding, plan_bytes, router):
        if vehicle_id == "drone_01":
            hold(self.root, self.auth, exe=self.exe)
        return super().execute(vehicle_id, binding, plan_bytes, router)


def _run(root, adapter, exe, mission=V1):
    man = json.loads((Path(mission) / "manifest.json").read_bytes())
    approvals = fixture_records(man, exe, datetime.now(timezone.utc))
    return mv.run_mission(mission, adapter, approvals, execution_id=exe, out_root=root, rover_profile="SITL_NATIVE")


def test_a_hold_created_mid_run_leaves_the_running_vehicle_alone_and_blocks_later_starts(tmp_path, auth):
    exe = mv.new_execution_id()
    out = _run(tmp_path, HoldDuringExecution(tmp_path, auth, exe), exe)
    v = out["vehicles"]
    assert v["drone_01"]["status"] == "COMPLETED"                            # executing: no new order, not interrupted
    assert v["drone_02"]["status"] == "REFUSED" and v["rover_01"]["status"] in ("REFUSED", "BLOCKED_DEPENDENCY")
    blocked = [d for d in out["decisions"] if d["decision"] == "START_BLOCKED_BY_HOLD"]
    assert [d["vehicle_id"] for d in blocked][0] == "drone_02" and blocked[0]["hold_active"] is True
    assert not any(d["decision"] == "EXECUTE" and d["vehicle_id"] != "drone_01" for d in out["decisions"])


def test_case_A_no_hold_v1_runs_and_production_case_B_does_not_claim_a_hold(tmp_path):
    out = _run(tmp_path / "a", mv.DeterministicSimAdapter(), mv.new_execution_id())
    assert out["global"] == "COMPLETED_SIMULATED_ADAPTERS"
    root = tmp_path / "b"
    ph.request_hold(root, MAN, EXE, plan_version=1, requested_by={"role": "OBSERVER", "id": "task_observer"},
                    assessment=ASSESS_B, evidence=EVIDENCE)
    with pytest.raises(ph.HoldOperationDisabled):
        ph.create_hold(root, MAN, EXE, plan_version=1, operator_id="joel", credential_for=lambda s: {}, assessment=ASSESS_B,
                       evidence=EVIDENCE, reason="B")
    st = ph.state(root, MAN, EXE)
    view = ph.continuity_view(ASSESS_B, st, start_checks=starts(root))
    assert view == {"intervention_recommended": True, "hold_requested": True, "hold_active": False, "hold_status": "REQUESTED",
                    "new_start_blocked": False, "blocked_by_hold": [], "blocked_otherwise": [],
                    "authentication": "NOT_AVAILABLE", "problems": []}


def test_a_tampered_store_blocks_its_run_but_not_a_run_of_another_manifest(tmp_path, auth):
    exe = mv.new_execution_id()
    hold(tmp_path, auth, exe=exe)
    log, _ = _log(tmp_path, exe=exe)
    log.write_text(log.read_text().replace("V1 invalid", "V1 fine"))
    out = _run(tmp_path, mv.DeterministicSimAdapter(), exe)
    assert all(d["problems"][0].startswith("PLAN_HOLD_STATE_INVALID") for d in out["decisions"] if d["decision"] == "START_BLOCKED_BY_HOLD")
    assert {v["status"] for v in out["vehicles"].values()} <= {"REFUSED", "BLOCKED_DEPENDENCY"}
    other = _run(tmp_path, mv.DeterministicSimAdapter(), mv.new_execution_id())     # same manifest, other execution
    assert other["global"] == "COMPLETED_SIMULATED_ADAPTERS" and not any(d["decision"] == "START_BLOCKED_BY_HOLD" for d in other["decisions"])


# ------------------------------------------------------------------------------------------------- viewer
def test_the_viewer_keeps_the_four_facts_apart_and_the_evidence_is_sealed():
    from mission_control.observation import mission_story as ms
    assert ms.seal_status(ms.HOLDS)["verified"]
    rows = {r["id"]: r["status"] for r in ms.stories() if r["presentation"] == "PLAN_HOLD"}
    assert rows == {"hold-A-v1-safe": "NONE", "hold-B-production-no-authentication": "REQUESTED",
                    "hold-B-test-authenticator": "ACTIVE", "hold-C-unknown": "REQUESTED", "hold-tampered-store": "INVALID"}
    s = {k: ms.story(k)["view"]["states"] for k in rows}
    key = ("intervention_recommended", "hold_requested", "hold_active", "new_start_blocked")
    assert [s["hold-B-production-no-authentication"][k] for k in key] == [True, True, False, False]
    assert [s["hold-B-test-authenticator"][k] for k in key] == [True, True, True, True]
    assert [s["hold-tampered-store"][k] for k in key] == [True, False, False, True]
    assert [s["hold-A-v1-safe"][k] for k in key] == [False, False, False, False]
    assert s["hold-B-test-authenticator"]["authentication"].startswith("TEST_ONLY_HMAC")
    assert s["hold-B-production-no-authentication"]["authentication"] == "NOT_AVAILABLE"
    run = ms.story("hold-B-test-authenticator")["view"]["run"]
    assert run["vehicles"]["drone_01"] == "COMPLETED" and [d["vehicle_id"] for d in run["decisions"] if d["decision"] == "EXECUTE"] == ["drone_01"]
