"""Test helper: OPERATIONAL approvals for accredited REAL_SITL stand-ins.

Since tfg.operator-authorization/1 an OPERATIONAL approval is a signed APPROVE_START envelope. This helper signs with a
TEST-ONLY key derived from a constant below (so subprocesses reproduce it) and exposes the matching TEST trust store.
``operator_auth.trust_store()`` never returns a test store: tests install it explicitly with ``use_test_trust``.
"""
from datetime import datetime, timezone
import hashlib
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mission_control.authorization import operator_auth
from mission_control.interfaces.cli import operator_console as console

TEST_KEY = Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"TEST-ONLY operator key: tests/sitl_operator_approvals").digest())
TEST_OPERATOR = "TEST-op-sitl-stand-in"
TEST_TRUST = {"schema": operator_auth.TRUST_SCHEMA, "test_only": True,
              "operators": [console.public_entry(TEST_KEY, operator_id=TEST_OPERATOR)],
              "revoked_key_ids": [], "revoked_authorizations": []}


def use_test_trust(monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setattr(operator_auth, "trust_store", lambda: TEST_TRUST)
    else:                                   # a fresh subprocess of a test
        operator_auth.trust_store = lambda: TEST_TRUST


def operator_records(mission, execution_id, now=None, plan_version=1):
    now = now or datetime.now(timezone.utc)
    man = json.loads((mission / "manifest.json").read_bytes())
    out = {}
    for v in man["vehicles"]:
        text, req = console.build_review(mission, action="APPROVE_START", execution_id=execution_id, plan_version=plan_version,
                                         vehicle_id=v["vehicle_id"], valid_for_s=600, statement="TEST: accredited stand-in")
        out[v["vehicle_id"]] = console.sign_request(req, text, TEST_KEY, operator_id=TEST_OPERATOR,
                                                    confirmation=console.phrase(req), now=now)
    return out
