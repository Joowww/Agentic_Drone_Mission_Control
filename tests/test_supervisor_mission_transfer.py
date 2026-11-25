"""Offline mission transfer bundle tests. The real session-h01 mission is copied, never modified."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from multiagent.supervisor import mission_transfer as mt

H01 = Path("/home/joelm/tfg-supervisor-runs/out/SUP-20261124T215735Z-9c3e8ce770")
KEY = bytes(range(32))
pytestmark = pytest.mark.skipif(not (H01 / "manifest.json").exists(), reason="session-h01 mission absent")


@pytest.fixture
def bundle(tmp_path):
    out = mt.build_bundle(H01, tmp_path / "bundle", KEY, target_host="sim-host.example", created_at="2026-11-25T00:00:00Z")
    return tmp_path / "bundle", out


def test_bundle_carries_exact_plans_and_verifies_without_authorizing(bundle):
    d, out = bundle
    for p in (d / "plans").iterdir():
        assert hashlib.sha256(p.read_bytes()).digest() == hashlib.sha256((H01 / "plans" / p.name).read_bytes()).digest()
    v = mt.verify_bundle(d, KEY)
    assert v["status"] == "VERIFIED_NOT_AUTHORIZED" and v["executable_now"] is False
    assert {x["vehicle_id"]: x["validated_at_destination"] for x in v["vehicles"]} == {
        "drone_01": "VALIDATED", "drone_02": "VALIDATED", "rover_01": "REJECTED"}
    body = json.loads((d / "transfer-manifest.json").read_text())
    assert body["approval"] == {"required": True, "granted_by_this_bundle": False,
                                "note": "execution needs the simulation host's protected session and independent operator grants"}


@pytest.mark.parametrize("tamper,reason", [
    (lambda d: (d / "plans/rover.plan").write_bytes((d / "plans/rover.plan").read_bytes().replace(b"1.0", b"0.1", 1)), "PLAN_HASH_MISMATCH"),
    (lambda d: (d / "transfer-manifest.json").write_text((d / "transfer-manifest.json").read_text().replace("sim-host", "other")), "SIGNATURE_INVALID"),
    (lambda d: shutil.copyfile(d / "plans/drone_1.plan", d / "plans/extra.plan"), "FILE_SET_DIFFERS"),
])
def test_tampered_bundles_are_rejected(bundle, tamper, reason):
    d, _ = bundle
    tamper(d)
    v = mt.verify_bundle(d, KEY)
    assert v["status"] == "REJECTED" and any(reason in r for r in v["reasons"])


def test_wrong_key_is_rejected(bundle):
    d, _ = bundle
    assert "SIGNATURE_INVALID" in mt.verify_bundle(d, bytes(32))["reasons"]


def test_result_roundtrip_bound_to_the_bundle(bundle, tmp_path):
    d, out = bundle
    res = tmp_path / "r.json"; res.write_text('{"status": "NOT_EXECUTED"}')
    mt.build_result(out["bundle_sha256"], {"rover_01": res}, tmp_path / "result", KEY)
    assert mt.verify_result(tmp_path / "result", KEY, bundle_sha256=out["bundle_sha256"])["status"] == "VERIFIED"
    assert "RESULT_FOR_ANOTHER_BUNDLE" in mt.verify_result(tmp_path / "result", KEY, bundle_sha256="0" * 64)["reasons"]
    (tmp_path / "result/rover_01.result.json").write_text('{"status": "COMPLETED"}')
    assert "rover_01: RESULT_FILE_CHANGED" in mt.verify_result(tmp_path / "result", KEY, bundle_sha256=out["bundle_sha256"])["reasons"]


def test_short_key_refused(tmp_path):
    with pytest.raises(mt.TransferError):
        mt.build_bundle(H01, tmp_path / "b", b"short", target_host="x")
