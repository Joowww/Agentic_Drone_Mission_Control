"""tfg.operator-authorization/1. All keys here are TEST keys generated in memory for the test process and never
written to disk; trust stores are marked test_only and handed to the verifier explicitly (trust_store() never
returns them). No MAVLink, no SITL: executor runs use an accredited-looking deterministic adapter that sends nothing."""
import ast
import re
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mission_control.execution import coordinator as mv
from mission_control.authorization import operator_auth as oa
from mission_control.authorization import plan_hold as ph
from mission_control.interfaces.cli import operator_console as oc

ROOT = Path(__file__).resolve().parents[1]
MISSION = ROOT / "evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission"
MAN = json.loads((MISSION / "manifest.json").read_bytes())
OTHER = ROOT / "evaluation/multivehicle_sitl_runs/missions/SUP-20261127T190007Z-6ce40de7ee"
OTHER_MAN = json.loads((OTHER / "manifest.json").read_bytes())
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"
NOW = datetime.now(timezone.utc)


class Keys:
    def __init__(self):
        self.alice, self.bob, self.mallory, self.revoked = (Ed25519PrivateKey.generate() for _ in range(4))
        self.trust = {"schema": oa.TRUST_SCHEMA, "test_only": True, "operators": [
            oc.public_entry(self.alice, operator_id="TEST-op-alice"),
            oc.public_entry(self.bob, operator_id="TEST-op-bob", actions=["HOLD"]),
            oc.public_entry(self.revoked, operator_id="TEST-op-revoked") | {"revoked": True}],
            "revoked_key_ids": [], "revoked_authorizations": []}


@pytest.fixture
def keys(monkeypatch):
    k = Keys()
    monkeypatch.setattr(oa, "trust_store", lambda: k.trust)       # the consumer's trust, explicitly a TEST store
    return k


def env(key, *, action="APPROVE_START", mission=MISSION, vehicle="drone_01", exe="EXE-auth00000001", version=1,
        operator="TEST-op-alice", now=NOW, valid=900, target=None):
    text, req = oc.build_review(mission, action=action, execution_id=exe, plan_version=version,
                                vehicle_id=vehicle if action == "APPROVE_START" else None, target_nonce=target, valid_for_s=valid)
    return oc.sign_request(req, text, key, operator_id=operator, confirmation=oc.phrase(req), now=now)


def start(e, *, man=MAN, vehicle="drone_01", exe="EXE-auth00000001", version=1, now=None, hold=None):
    v = next(x for x in man["vehicles"] if x["vehicle_id"] == vehicle)
    return mv.check_approval(e, mission_id=man["mission_id"], vehicle_id=vehicle, plan_sha256=v["plan"]["sha256"],
                             execution_id=exe, manifest=man, now=now or NOW + timedelta(seconds=5), backend="REAL_SITL",
                             plan_version=version, hold=hold)


def resign(key, e, **change):
    p = dict(e["payload"], **change)
    return {"schema": e["schema"], "payload": p, "signature": dict(e["signature"], value=base64.b64encode(key.sign(oa.canonical(p))).decode())}


# --------------------------------------------------------------------------------- real enablement state
def test_operational_authorization_is_disabled_on_this_host():
    st = oa.deployment_status()
    assert st["enabled"] is False and st["operational_authorization"] == "DISABLED" and st["blockers"]
    assert oa.trust_store() is None and ph.operator_authenticator() is None
    e = env(Ed25519PrivateKey.generate())
    assert start(e)[0].startswith("OPERATOR_TRUST_NOT_ENABLED")             # even a well-formed signature is refused


def test_a_test_store_or_one_owned_by_the_executor_user_is_never_the_production_anchor(tmp_path, monkeypatch):
    store = tmp_path / "trust.json"
    store.write_text(json.dumps(Keys().trust))
    monkeypatch.setenv(oa.TRUST_STORE_ENV, str(store))
    b = oa.deployment_status()["blockers"]
    assert any(x.startswith("TRUST_STORE_OWNED_BY_EXECUTOR_USER") for x in b) and "TEST_TRUST_STORE" in b
    assert "TRUST_STORE_WRITABLE_BY_EXECUTOR" in b and oa.trust_store() is None
    inside = ROOT / "multiagent/fixtures/supervisor/sitl_joint_native.scenario.json"
    monkeypatch.setenv(oa.TRUST_STORE_ENV, str(inside))
    assert "TRUST_STORE_INSIDE_PROJECT_OR_RELATIVE" in oa.deployment_status()["blockers"]


# ----------------------------------------------------------------------------- signatures and canonical form
def test_a_valid_signed_approval_for_exactly_this_start_is_accepted(keys):
    e = env(keys.alice)
    assert start(e) == []
    assert e["payload"]["review_sha256"] == oc._sha_text(oc.build_review(MISSION, action="APPROVE_START",
        execution_id="EXE-auth00000001", vehicle_id="drone_01")[0])                # bound to the text the operator read


def test_canonical_form_is_unambiguous(keys):
    e = env(keys.alice)
    shuffled = {"signature": e["signature"], "payload": dict(reversed(list(e["payload"].items()))), "schema": e["schema"]}
    assert start(json.loads(json.dumps(shuffled))) == []                         # key order is irrelevant
    with pytest.raises(ValueError, match="FLOAT"):
        oa.canonical(dict(e["payload"], plan_version=1.0))
    assert start(dict(e, payload=dict(e["payload"], extra="x"))) == ["PAYLOAD_KEYS"]
    assert start(dict(e, payload=dict(e["payload"], plan_version=1.0)))[0].startswith("NOT_CANONICAL")
    assert oa.canonical(e["payload"]).startswith(oa.DOMAIN)                      # domain-separated


@pytest.mark.parametrize("change,error", [
    (lambda k, e: dict(e, payload=dict(e["payload"], scope=dict(e["payload"]["scope"], vehicle_id="drone_02"))), "SIGNATURE_INVALID"),
    (lambda k, e: dict(e, signature=dict(e["signature"], value=base64.b64encode(b"\0" * 64).decode())), "SIGNATURE_INVALID"),
    (lambda k, e: dict(e, payload=dict(e["payload"], expires_at="2099-01-01T00:00:00Z")), "SIGNATURE_INVALID"),
])
def test_tampered_payload_or_signature_is_refused(keys, change, error):
    assert error in start(change(keys, env(keys.alice)))


def test_signature_for_another_manifest_vehicle_execution_or_version_is_refused(keys):
    other = env(keys.alice, mission=OTHER)
    assert "MANIFEST_SHA256_MISMATCH" in start(other) and "MISSION_ID_MISMATCH" in start(other)
    assert "SCOPE_MISMATCH" in start(env(keys.alice), vehicle="drone_02")
    assert "EXECUTION_ID_MISMATCH" in start(env(keys.alice), exe="EXE-auth00000002")
    v1 = env(keys.alice, version=1)
    assert "PLAN_VERSION_MISMATCH" in start(v1, version=2)                       # a V1 authorization does not serve V2
    assert "MANIFEST_SHA256_MISMATCH" in start(v1, man=OTHER_MAN)


def test_expired_future_and_overlong_authorizations_are_refused(keys):
    e = env(keys.alice, valid=60)
    assert "AUTHORIZATION_EXPIRED" in start(e, now=NOW + timedelta(seconds=61))
    assert "ISSUED_IN_THE_FUTURE" in start(env(keys.alice, now=NOW + timedelta(hours=1)))
    long = resign(keys.alice, e, expires_at=oa.utc_ts(NOW + timedelta(hours=5)))
    assert "VALIDITY_WINDOW_INVALID" in start(long)


def test_unknown_unauthorized_revoked_or_impersonating_operators_are_refused(keys):
    assert start(env(keys.mallory, operator="TEST-op-mallory")) == ["KEY_NOT_TRUSTED"]
    assert "OPERATOR_NOT_AUTHORIZED_FOR APPROVE_START" in start(env(keys.bob, operator="TEST-op-bob"))
    assert "KEY_REVOKED" in start(env(keys.revoked, operator="TEST-op-revoked"))
    assert "OPERATOR_IDENTITY_MISMATCH" in start(env(keys.alice, operator="TEST-op-bob"))
    e = env(keys.alice)
    keys.trust["revoked_authorizations"].append(e["payload"]["nonce"])
    assert "AUTHORIZATION_REVOKED" in start(e)
    keys.trust["revoked_key_ids"].append(e["signature"]["key_id"])
    assert "KEY_REVOKED" in start(env(keys.alice))


def test_operator_cli_records_are_accepted_only_for_their_execution_and_window(keys):
    """D7-4a: the operator's plan-approval/1 record is the operational approval, bound to its execution and window."""
    path = FLIGHT / "approvals/drone_01.approval.json"
    before = path.read_bytes()
    rec = json.loads(before)
    assert rec["source"] == "OPERATOR_CLI"
    inside = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
    assert start(rec, exe="EXE-240672bc97e8", now=inside) == []
    assert any(e.startswith("SESSION_MISMATCH") for e in start(rec, exe="EXE-000000000000", now=inside))
    assert "APPROVAL_OUTSIDE_VALIDITY_WINDOW" in start(rec, exe="EXE-240672bc97e8",
                                                       now=datetime(2026, 12, 7, tzinfo=timezone.utc))
    fixture = {**rec, "source": "TEST_FIXTURE"}
    assert "FIXTURE_APPROVAL_NOT_ACCEPTED_IN_OPERATIONAL_MODE" in start(fixture, exe="EXE-240672bc97e8", now=inside)
    assert path.read_bytes() == before
    sums = (FLIGHT / "SHA256SUMS").read_text()
    assert __import__("hashlib").sha256(before).hexdigest() in sums


# ---------------------------------------------------------------------------------- replay and restarts
class Accredited(mv.DeterministicSimAdapter):
    """Looks accredited to the coordinator; sends nothing (deterministic kinematics)."""
    data_kind = "REAL_SITL"

    def accreditation(self):
        return {"backend": "ARDUPILOT_SITL", "network_interfaces": ["lo"]}


def _run(root, approvals, exe):
    return mv.run_mission(MISSION, Accredited(), approvals, execution_id=exe, out_root=root, rover_profile="SITL_NATIVE")


def test_executor_starts_only_with_signed_unconsumed_authorizations(keys, tmp_path):
    exe = mv.new_execution_id()
    signed = {v["vehicle_id"]: env(keys.alice, vehicle=v["vehicle_id"], exe=exe) for v in MAN["vehicles"]}
    out = _run(tmp_path / "a", signed, exe)
    started = [d["vehicle_id"] for d in out["decisions"] if d["decision"] == "EXECUTE"]
    assert started == ["drone_01", "drone_02"]
    # a fake REAL_SITL adapter has no trusted completion report: the drones stay INCOMPLETE and the rover is not released
    assert [d["decision"] for d in out["decisions"] if d.get("vehicle_id") == "rover_01"] == ["ROVER_NOT_RELEASED"]
    claims = sorted(p.name for p in (tmp_path / "a/.approval-claims").iterdir())            # the existing one-start claim
    assert claims == sorted(mv._sha(signed[v]["payload"]["nonce"].encode()) for v in started)
    # the same authorizations for another execution: refused before any link is opened
    exe2 = mv.new_execution_id()
    out2 = _run(tmp_path / "a", signed, exe2)
    assert not any(d["decision"] == "EXECUTE" for d in out2["decisions"])
    assert all("EXECUTION_ID_MISMATCH" in d["problems"] for d in out2["decisions"] if d["decision"] == "APPROVAL_REFUSED")
    # operator records of another execution (the 28/11 flight): refused for this one (D7-4a binds them to theirs)
    exe3 = mv.new_execution_id()
    legacy = {v["vehicle_id"]: json.loads((FLIGHT / "approvals" / f"{v['vehicle_id']}.approval.json").read_bytes()) for v in MAN["vehicles"]}
    out3 = _run(tmp_path / "b", legacy, exe3)
    assert not any(d["decision"] == "EXECUTE" for d in out3["decisions"])
    assert all(any(p.startswith("SESSION_MISMATCH") for p in d["problems"])
               for d in out3["decisions"] if d["decision"] == "APPROVAL_REFUSED")


def test_replay_is_stopped_by_bindings_and_the_existing_one_start_claims(keys, tmp_path):
    exe = mv.new_execution_id()
    e = env(keys.alice, exe=exe)
    with pytest.raises(mv.RunRefused, match="EXECUTION_ID_ALREADY_USED"):
        _run(tmp_path, {"drone_01": e}, exe) and _run(tmp_path, {"drone_01": e}, exe)   # same execution twice
    # a second process (restart) with the same authorization and the same runs root: the claim on disk refuses it
    code = ("import json,sys;sys.path[:0]=[%r,%r];import test_operator_auth as t;from mission_control.authorization import operator_auth as oa;"
            "from mission_control.execution import coordinator as mv;k=t.Keys();oa.trust_store=lambda:json.load(open(sys.argv[3]));"
            "e=json.load(open(sys.argv[2]));exe=e['payload']['execution_id'];"
            "o=mv.run_mission(t.MISSION,t.Accredited(),{'drone_01':e},execution_id=exe,out_root=sys.argv[1],rover_profile='SITL_NATIVE')"
            ) % (str(ROOT), str(ROOT / "tests"))
    (tmp_path / "e.json").write_text(json.dumps(e))
    (tmp_path / "t.json").write_text(json.dumps(keys.trust))
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path), str(tmp_path / "e.json"), str(tmp_path / "t.json")],
                         capture_output=True, text=True, cwd=ROOT)
    assert out.returncode != 0 and "EXECUTION_ID_ALREADY_USED" in out.stderr
    # the per-authorization claim itself is write-once across processes (8 concurrent claimants, one wins)
    claim = ("import os,sys\ntry:\n os.open(sys.argv[1],os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);print('WON')\n"
             "except FileExistsError:print('REFUSED')")
    target = tmp_path / "race-claim"
    procs = [subprocess.Popen([sys.executable, "-c", claim, str(target)], stdout=subprocess.PIPE, text=True) for _ in range(8)]
    outs = [p.communicate(timeout=60)[0].strip() for p in procs]
    assert outs.count("WON") == 1 and outs.count("REFUSED") == 7


# ---------------------------------------------------------------------------------------------- holds
@pytest.fixture
def holds(keys, monkeypatch):
    monkeypatch.setattr(ph, "operator_authenticator", lambda: oa.HoldAuthenticator(keys.trust))
    return keys


def _hold(root, e, exe="EXE-auth00000001", man=MAN):
    return ph.create_hold(root, man, exe, plan_version=1, operator_id=e["payload"]["operator"]["id"], credential_for=lambda s: e,
                          assessment={"case": "B", "v1": "V1_OPERATIONALLY_INVALID"}, evidence=[], reason="incident")


def test_signed_hold_and_release(holds, tmp_path):
    h = env(holds.bob, action="HOLD", operator="TEST-op-bob")                    # bob may hold, not approve
    _hold(tmp_path, h)
    st = ph.state(tmp_path, MAN, "EXE-auth00000001")
    assert st["status"] == "ACTIVE" and st["authentication"].startswith("tfg.operator-authorization/1")
    assert start(env(holds.alice), hold=st)[0].startswith("PLAN_ON_HOLD")       # a valid approval is refused
    with pytest.raises(PermissionError):                                          # bob cannot release
        ph.release_hold(tmp_path, MAN, "EXE-auth00000001", plan_version=1, operator_id="TEST-op-bob",
                        credential_for=lambda s: env(holds.bob, action="RELEASE", operator="TEST-op-bob", target=h["payload"]["nonce"]),
                        reason="r")
    rel = env(holds.alice, action="RELEASE", target=h["payload"]["nonce"])
    ph.release_hold(tmp_path, MAN, "EXE-auth00000001", plan_version=1, operator_id="TEST-op-alice", credential_for=lambda s: rel, reason="ok")
    assert ph.state(tmp_path, MAN, "EXE-auth00000001")["status"] == "RELEASED"


def test_wrong_signatures_never_create_or_release_a_hold(holds, tmp_path):
    with pytest.raises(PermissionError):
        _hold(tmp_path, env(holds.alice))                                          # an APPROVE_START is not a HOLD
    with pytest.raises(PermissionError):
        _hold(tmp_path, env(holds.alice, action="HOLD", mission=OTHER))            # another manifest
    with pytest.raises(PermissionError):
        _hold(tmp_path, env(holds.alice, action="HOLD", exe="EXE-auth00000009"))  # another execution
    with pytest.raises(PermissionError):
        _hold(tmp_path, env(holds.mallory, action="HOLD", operator="TEST-op-mallory"))
    h = env(holds.alice, action="HOLD")
    _hold(tmp_path, h)
    with pytest.raises(PermissionError):                                          # an approval cannot release
        ph.release_hold(tmp_path, MAN, "EXE-auth00000001", plan_version=1, operator_id="TEST-op-alice",
                        credential_for=lambda s: env(holds.alice), reason="r")
    # a release signed for ANOTHER hold, appended by hand with a consistent chain: the scope fails closed
    other_release = env(holds.alice, action="RELEASE", target="0" * 64)
    ph._append(tmp_path, ph.scope_of(MAN, "EXE-auth00000001", 1), "RELEASE", by={"role": "OPERATOR", "id": "TEST-op-alice"},
               credential=other_release)
    st = ph.state(tmp_path, MAN, "EXE-auth00000001")
    assert st["status"] == "INVALID" and st["blocks_new_starts"] and any("NOT_BOUND" in p for p in st["problems"])


def test_a_replayed_hold_signature_fails_closed(holds, tmp_path):
    h = env(holds.alice, action="HOLD")
    _hold(tmp_path, h)
    rel = env(holds.alice, action="RELEASE", target=h["payload"]["nonce"])
    ph.release_hold(tmp_path, MAN, "EXE-auth00000001", plan_version=1, operator_id="TEST-op-alice", credential_for=lambda s: rel, reason="ok")
    ph._append(tmp_path, ph.scope_of(MAN, "EXE-auth00000001", 1), "HOLD", by={"role": "OPERATOR", "id": "TEST-op-alice"}, credential=h)
    assert any("REPLAYED" in p for p in ph.state(tmp_path, MAN, "EXE-auth00000001")["problems"])


def test_holds_survive_a_restart_and_absence_of_trust_never_enables(holds, tmp_path):
    _hold(tmp_path, env(holds.alice, action="HOLD"))
    store = tmp_path / "trust.json"
    store.write_text(json.dumps(holds.trust))
    code = ("import json,sys;sys.path.insert(0,%r);from mission_control.authorization import operator_auth as oa, plan_hold as ph;"
            "import pathlib;m=json.loads(pathlib.Path(%r).read_bytes());"
            "t=json.loads(open(sys.argv[2]).read()) if sys.argv[2] else None;"
            "ph.operator_authenticator=(lambda:oa.HoldAuthenticator(t)) if t else (lambda:None);"
            "s=ph.state(sys.argv[1],m,'EXE-auth00000001');print(json.dumps([s['status'],s['blocks_new_starts']]))"
            ) % (str(ROOT), str(MISSION / "manifest.json"))
    run = lambda t: json.loads(subprocess.run([sys.executable, "-c", code, str(tmp_path), t], capture_output=True, text=True,
                                              timeout=120, check=True, cwd=ROOT).stdout)
    assert run(str(store)) == ["ACTIVE", True]
    assert run("") == ["INVALID", True]                                            # no trust: still blocked
    holds.trust["revoked_key_ids"].append(holds.trust["operators"][0]["key_id"])
    store.write_text(json.dumps(holds.trust))
    assert run(str(store)) == ["INVALID", True]                                    # revoked signer: still blocked
    log, head = ph._paths(tmp_path, MAN["manifest_sha256"], "EXE-auth00000001")
    head.unlink()
    assert run(str(store))[1] is True                                              # corruption: still blocked


def test_executor_respects_a_signed_hold_created_mid_run(holds, tmp_path):
    exe = mv.new_execution_id()
    signed = {v["vehicle_id"]: env(holds.alice, vehicle=v["vehicle_id"], exe=exe) for v in MAN["vehicles"]}
    h = env(holds.alice, action="HOLD", exe=exe)

    class HoldWhileFlying(Accredited):
        def execute(self, vehicle_id, binding, plan_bytes, router):
            if vehicle_id == "drone_01":
                _hold(tmp_path, h, exe=exe)
            return super().execute(vehicle_id, binding, plan_bytes, router)
    out = mv.run_mission(MISSION, HoldWhileFlying(), signed, execution_id=exe, out_root=tmp_path, rover_profile="SITL_NATIVE")
    d1 = [d["decision"] for d in out["decisions"] if d.get("vehicle_id") == "drone_01"]
    assert d1[:2] == ["APPROVAL_ACCEPTED", "EXECUTE"] and d1[-1] == "RESULT"          # ran to its end, no new order
    assert [d["vehicle_id"] for d in out["decisions"] if d["decision"] == "START_BLOCKED_BY_HOLD"] == ["drone_02"]
    assert len(list((tmp_path / ".approval-claims").iterdir())) == 1              # only drone_01's authorization was used


# ------------------------------------------------------------------------------------ separation of authority
def _imports(path):
    tree = ast.parse(Path(path).read_text())
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            yield from (a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            yield n.module


def test_agents_executor_mcp_and_viewer_cannot_reach_the_signer():
    for d in ("multiagent", "webapp", "tools"):
        for f in (ROOT / d).rglob("*.py"):
            assert not any(m.startswith("operator_console") for m in _imports(f)), f
    signing = ("Ed25519PrivateKey", "load_pem_private_key", "load_ssh_private_key", "private_bytes", ".sign(")
    for f in (ROOT / "multiagent").rglob("*.py"):
        text = f.read_text()
        assert not any(s in text for s in signing), f"{f} can sign"
    import re
    names = re.findall(r'add_tool\([^\n]*?name="([^"]+)"', (ROOT / "src/mission_control/adapters/hermes/mcp_server.py").read_text(), re.S)
    names += re.findall(r'^\s+name="([^"]+)"', (ROOT / "src/mission_control/adapters/hermes/mcp_server.py").read_text(), re.M)
    assert names and not any(re.search("sign|approv|hold|release|authoriz|execute", n) for n in names), names


def test_no_private_key_material_is_tracked_or_in_evidence():
    files = subprocess.run(["git", "ls-files", "-z"], capture_output=True, cwd=ROOT, check=True).stdout.split(b"\0")
    hits = [f for f in files if f and (ROOT / f.decode()).is_file()
            and re.search(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*\n[A-Za-z0-9+/=]{40,}", (ROOT / f.decode()).read_bytes()[:1_000_000])
            and not f.decode().startswith("tests/")]
    assert hits == []


def test_the_signer_needs_the_exact_phrase_the_reviewed_text_and_a_protected_key(tmp_path):
    text, req = oc.build_review(MISSION, action="HOLD", execution_id="EXE-auth00000001")
    key = Ed25519PrivateKey.generate()
    with pytest.raises(PermissionError, match="CONFIRMATION"):
        oc.sign_request(req, text, key, operator_id="TEST-op", confirmation="yes")
    with pytest.raises(PermissionError, match="REVIEW_CHANGED"):
        oc.sign_request(req, text + "x", key, operator_id="TEST-op", confirmation=oc.phrase(req))
    from cryptography.hazmat.primitives import serialization as s
    plain = tmp_path / "k.pem"
    plain.write_bytes(key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()))
    os.chmod(plain, 0o600)
    with pytest.raises(PermissionError, match="UNENCRYPTED_KEY"):
        oc.load_key(plain, b"")
    os.chmod(plain, 0o644)
    with pytest.raises(PermissionError, match="KEY_FILE_PERMISSIONS"):
        oc.check_key_file(plain)
    with pytest.raises(PermissionError, match="KEY_INSIDE_PROJECT"):
        oc.check_key_file(ROOT / "README.md")
    out = subprocess.run([sys.executable, "-m", "operator_console", "sign", "--review", str(tmp_path), "--key", str(plain),
                          "--operator-id", "x", "--out", str(tmp_path / "e.json")], input="", capture_output=True, text=True,
                         cwd=ROOT, env=dict(os.environ, PYTHONPATH=str(ROOT)))
    assert out.returncode == 3 and "interactive terminal" in out.stderr and not (tmp_path / "e.json").exists()
