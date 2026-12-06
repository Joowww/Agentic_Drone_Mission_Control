"""Verifiable operator authorization (``tfg.operator-authorization/1``): Ed25519 signatures checked by the CONSUMER.

This module only VERIFIES. It holds no private key, imports no signer and offers no way to sign: signing lives in
``operator_console`` (outside the ``multiagent`` package), run by the operator with a key the executor, the agents,
the LLM/MCP processes and the viewer must not be able to read.

Envelope
  {"schema": "tfg.operator-authorization/1",
   "payload": {contract_version, action, operator{id,key_id}, mission_id, execution_id, manifest_sha256, plan_version,
               scope, target_nonce, nonce, issued_at, expires_at, statement, review_sha256},
   "signature": {"alg": "Ed25519", "key_id": ..., "value": base64}}
  signed bytes = DOMAIN + canonical(payload); canonical = UTF-8 JSON, keys sorted, no whitespace, ASCII escapes,
  only str / int / bool / null / dict / list (no floats), exact key set, timestamps "YYYY-MM-DDTHH:MM:SSZ".

Actions: APPROVE_START (scope VEHICLE: vehicle_id, vehicle_class, task_id, plan_sha256, mission_json_sha256),
HOLD and RELEASE (scope MANIFEST; a RELEASE names the nonce of the HOLD it releases in target_nonce).

Trust anchor (public keys only): the file named by TFG_OPERATOR_TRUST_STORE, accepted only when
``deployment_status()`` finds no blocker. Today it finds several (see the contract document), so ``trust_store()``
returns None: OPERATIONAL approvals and hold create/release are refused. Test stores (``test_only``) are never
accepted by ``trust_store()``; tests pass them explicitly to the verifier.
"""
from __future__ import annotations
from mission_control.paths import PROJECT_ROOT

import base64
from datetime import datetime, timezone
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SCHEMA = "tfg.operator-authorization/1"
TRUST_SCHEMA = "tfg.operator-trust/1"
DOMAIN = b"tfg.operator-authorization/1\n"
ACTIONS = ("APPROVE_START", "HOLD", "RELEASE")
MAX_VALIDITY_S = 3600
CLOCK_SKEW_S = 60
TRUST_STORE_ENV = "TFG_OPERATOR_TRUST_STORE"
ROOT = PROJECT_ROOT
PAYLOAD_KEYS = {"contract_version", "action", "operator", "mission_id", "execution_id", "manifest_sha256", "plan_version",
                "scope", "target_nonce", "nonce", "issued_at", "expires_at", "statement", "review_sha256"}
SCOPE_KEYS = {"VEHICLE": {"kind", "vehicle_id", "vehicle_class", "task_id", "plan_sha256", "mission_json_sha256"},
              "MANIFEST": {"kind"}}
TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


# ------------------------------------------------------------------------------------------ canonical form
def _plain(v, path="payload"):
    if v is None or isinstance(v, (str, bool)) or (type(v) is int):
        return
    if isinstance(v, float):
        raise ValueError(f"FLOAT_NOT_ALLOWED {path}")
    if isinstance(v, list):
        for i, x in enumerate(v):
            _plain(x, f"{path}[{i}]")
        return
    if isinstance(v, dict):
        for k, x in v.items():
            if not isinstance(k, str):
                raise ValueError(f"NON_STRING_KEY {path}")
            _plain(x, f"{path}.{k}")
        return
    raise ValueError(f"TYPE_NOT_ALLOWED {path}: {type(v).__name__}")


def canonical(payload: dict) -> bytes:
    _plain(payload)
    return DOMAIN + json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def key_id(public_raw: bytes) -> str:
    return hashlib.sha256(public_raw).hexdigest()


def utc_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(s: str) -> datetime:
    if not isinstance(s, str) or not TS.match(s):
        raise ValueError("TIMESTAMP_FORMAT")
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------- verification
def verify(envelope, *, trust: dict | None, expected: dict, now: datetime) -> list[str]:
    """[] only if the envelope is a well-formed authorization, signed by a trusted, unrevoked operator key allowed to
    perform this action, valid at ``now``, and every field in ``expected`` matches the signed payload exactly."""
    if trust is None:
        return ["OPERATOR_TRUST_NOT_ENABLED: no accepted trust store (see operator_auth.deployment_status)"]
    if not isinstance(envelope, dict) or set(envelope) != {"schema", "payload", "signature"} or envelope.get("schema") != SCHEMA:
        return ["NOT_AN_OPERATOR_AUTHORIZATION"]
    p, sig = envelope["payload"], envelope["signature"]
    if not isinstance(p, dict) or set(p) != PAYLOAD_KEYS:
        return ["PAYLOAD_KEYS"]
    if not isinstance(sig, dict) or set(sig) != {"alg", "key_id", "value"} or sig.get("alg") != "Ed25519":
        return ["SIGNATURE_FORMAT"]
    errors = []
    try:
        data = canonical(p)
    except ValueError as exc:
        return [f"NOT_CANONICAL: {exc}"]
    if p["contract_version"] != 1 or p["action"] not in ACTIONS:
        errors.append("CONTRACT_VERSION_OR_ACTION")
    scope = p.get("scope") if isinstance(p.get("scope"), dict) else {}
    want_kind = "VEHICLE" if p["action"] == "APPROVE_START" else "MANIFEST"
    if scope.get("kind") != want_kind or set(scope) != SCOPE_KEYS[want_kind]:
        errors.append("SCOPE_SHAPE_FOR_ACTION")
    if (p["action"] == "RELEASE") != (p["target_nonce"] is not None):
        errors.append("TARGET_NONCE_ONLY_FOR_RELEASE")
    if not (isinstance(p["nonce"], str) and HEX64.match(p["nonce"])) or not HEX64.match(str(p["manifest_sha256"])):
        errors.append("NONCE_OR_MANIFEST_FORMAT")
    op = p.get("operator") if isinstance(p.get("operator"), dict) else {}
    if set(op) != {"id", "key_id"} or op.get("key_id") != sig.get("key_id"):
        errors.append("OPERATOR_KEY_BINDING")
    # trust: the consumer's list of operators, never the envelope's claim
    entry = next((o for o in trust.get("operators", []) if o.get("key_id") == sig.get("key_id")), None)
    if entry is None:
        return errors + ["KEY_NOT_TRUSTED"]
    try:
        raw = base64.b64decode(entry["public_key"], validate=True)
    except (ValueError, KeyError, TypeError):
        return errors + ["TRUST_STORE_KEY_FORMAT"]
    if key_id(raw) != entry.get("key_id") or entry.get("id") != op.get("id"):
        errors.append("OPERATOR_IDENTITY_MISMATCH")
    if entry.get("revoked") or sig.get("key_id") in trust.get("revoked_key_ids", []):
        errors.append("KEY_REVOKED")
    if p["nonce"] in trust.get("revoked_authorizations", []):
        errors.append("AUTHORIZATION_REVOKED")
    if p["action"] not in entry.get("actions", []):
        errors.append(f"OPERATOR_NOT_AUTHORIZED_FOR {p['action']}")
    try:
        sig_bytes = base64.b64decode(sig["value"], validate=True)
        Ed25519PublicKey.from_public_bytes(raw).verify(sig_bytes, data)
    except (InvalidSignature, ValueError, TypeError):
        errors.append("SIGNATURE_INVALID")
    try:
        issued, expires = _ts(p["issued_at"]), _ts(p["expires_at"])
        if not issued < expires or (expires - issued).total_seconds() > MAX_VALIDITY_S:
            errors.append("VALIDITY_WINDOW_INVALID")
        if (issued - now).total_seconds() > CLOCK_SKEW_S:
            errors.append("ISSUED_IN_THE_FUTURE")
        if now > expires:
            errors.append("AUTHORIZATION_EXPIRED")
        if entry.get("valid_from") and issued < _ts(entry["valid_from"]) or \
                entry.get("valid_until") and issued > _ts(entry["valid_until"]):
            errors.append("KEY_NOT_VALID_AT_ISSUE_TIME")
    except ValueError:
        errors.append("TIMESTAMP_FORMAT")
    for k, v in expected.items():
        got = p.get(k) if k != "operator_id" else op.get("id")
        if got != v:
            errors.append(f"{k.upper()}_MISMATCH")
    return errors


# ------------------------------------------------------------------------------- approvals (APPROVE_START)
def expected_start(manifest: dict, vehicle_id: str, *, execution_id: str, plan_version: int) -> dict | None:
    v = next((x for x in manifest.get("vehicles", []) if x["vehicle_id"] == vehicle_id), None)
    if v is None:
        return None
    return {"action": "APPROVE_START", "mission_id": manifest["mission_id"], "execution_id": execution_id,
            "manifest_sha256": manifest["manifest_sha256"], "plan_version": plan_version,
            "scope": {"kind": "VEHICLE", "vehicle_id": vehicle_id, "vehicle_class": v["vehicle_class"], "task_id": v["task_id"],
                      "plan_sha256": v["plan"]["sha256"], "mission_json_sha256": (v.get("mission_json") or {}).get("sha256")}}


def check_start(envelope, manifest: dict, vehicle_id: str, *, execution_id: str, plan_version: int, now: datetime,
                plan_sha256_on_disk: str | None, mission_json_sha256_on_disk: str | None, trust: dict | None) -> list[str]:
    """The OPERATIONAL approval check: a signed APPROVE_START for exactly this vehicle, plan, manifest, version and
    execution, plus the on-disk bytes still matching. An unsigned plan-approval/1 record is refused."""
    if isinstance(envelope, dict) and envelope.get("schema") == "tfg.multiagent.plan-approval/1":
        return ["OPERATOR_SIGNATURE_REQUIRED: an unsigned approval record is evidence, not an operational authorization"]
    exp = expected_start(manifest, vehicle_id, execution_id=execution_id, plan_version=plan_version)
    if exp is None:
        return [f"VEHICLE_NOT_IN_MANIFEST: {vehicle_id}"]
    errors = verify(envelope, trust=trust, expected=exp, now=now)
    if plan_sha256_on_disk != exp["scope"]["plan_sha256"]:
        errors.append("PLAN_MODIFIED_AFTER_APPROVAL")
    if exp["scope"]["mission_json_sha256"] and mission_json_sha256_on_disk != exp["scope"]["mission_json_sha256"]:
        errors.append("MISSION_MODIFIED_AFTER_APPROVAL")
    return errors


# ----------------------------------------------------------------------------------------- holds (HOLD/RELEASE)
class HoldAuthenticator:
    """plan_hold's authenticator interface backed by signed HOLD / RELEASE authorizations."""
    scheme = "tfg.operator-authorization/1 (Ed25519)"

    def __init__(self, trust: dict):
        self.trust = trust

    def verify(self, statement: bytes, credential: dict) -> str:
        body = json.loads(statement)
        s = body["scope"]
        expected = {"action": body["kind"], "mission_id": s["mission_id"], "execution_id": s["execution_id"],
                    "manifest_sha256": s["manifest_sha256"], "plan_version": s["plan_version"],
                    "scope": {"kind": "MANIFEST"}, "operator_id": (body.get("by") or {}).get("id")}
        at = datetime.fromisoformat(body["at"])
        errors = verify(credential, trust=self.trust, expected=expected, now=at)
        if errors:
            raise PermissionError(errors)
        return credential["payload"]["operator"]["id"]

    def authorized(self, operator_id, action, scope) -> bool:
        return True                                  # the action permission is part of verify()

    @staticmethod
    def nonce(credential: dict) -> str | None:
        return ((credential or {}).get("payload") or {}).get("nonce")

    @staticmethod
    def releases(release_credential: dict, hold_credential: dict) -> bool:
        return (release_credential or {}).get("payload", {}).get("target_nonce") == HoldAuthenticator.nonce(hold_credential)


# ------------------------------------------------------------------------------------------ the trust anchor
def environment_blockers() -> list[str]:
    """Facts of THIS host that let a process of the executor's user become another user (and so read an operator key
    or rewrite the trust store). Any of them keeps operational authorization disabled."""
    out = []
    if Path("/proc/sys/fs/binfmt_misc/WSLInterop").exists():
        out.append("WSL_INTEROP_ENABLED: any process can run wsl.exe -u root without a password")
    try:
        groups = {grp.getgrgid(g).gr_name for g in os.getgroups()}
    except KeyError:
        groups = set()
    if "docker" in groups:
        out.append("PROCESS_USER_IN_DOCKER_GROUP: root-equivalent")
    if groups & {"sudo", "wheel", "admin"}:
        out.append(f"PROCESS_USER_CAN_SUDO ({sorted(groups & {'sudo', 'wheel', 'admin'})}): separation depends on a password "
                   "agents could capture; not verifiable here")
    return out


def deployment_status() -> dict:
    blockers = environment_blockers()
    path = os.environ.get(TRUST_STORE_ENV)
    if not path:
        blockers.append(f"TRUST_STORE_NOT_CONFIGURED ({TRUST_STORE_ENV})")
    else:
        p = Path(path)
        try:
            st = p.stat()
            if not p.is_absolute() or ROOT in p.resolve().parents:
                blockers.append("TRUST_STORE_INSIDE_PROJECT_OR_RELATIVE")
            if st.st_uid == os.getuid():
                blockers.append("TRUST_STORE_OWNED_BY_EXECUTOR_USER")
            if os.access(p, os.W_OK) or os.access(p.parent, os.W_OK):
                blockers.append("TRUST_STORE_WRITABLE_BY_EXECUTOR")
            if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                blockers.append("TRUST_STORE_GROUP_OR_WORLD_WRITABLE")
            if json.loads(p.read_bytes()).get("test_only"):
                blockers.append("TEST_TRUST_STORE")
        except (OSError, ValueError) as exc:
            blockers.append(f"TRUST_STORE_UNREADABLE {type(exc).__name__}")
    return {"enabled": not blockers, "blockers": blockers, "user": pwd.getpwuid(os.getuid()).pw_name,
            "trust_store": path, "operational_authorization": "ENABLED" if not blockers else "DISABLED"}


def load_trust(path: Path) -> dict:
    t = json.loads(Path(path).read_bytes())
    if t.get("schema") != TRUST_SCHEMA:
        raise ValueError("NOT_A_TRUST_STORE")
    return t


def trust_store() -> dict | None:
    """The production trust store, or None while any blocker exists. Never a test store."""
    status = deployment_status()
    if not status["enabled"]:
        return None
    t = load_trust(Path(os.environ[TRUST_STORE_ENV]))
    return None if t.get("test_only") else t


def hold_authenticator():
    t = trust_store()
    return HoldAuthenticator(t) if t else None


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Consumer-side checks (no signing here).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    v = sub.add_parser("verify")
    v.add_argument("envelope", type=Path)
    v.add_argument("--trust", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "status":
        print(json.dumps(deployment_status(), indent=2))
        return 0
    env = json.loads(a.envelope.read_bytes())
    errs = verify(env, trust=load_trust(a.trust), expected={}, now=datetime.now(timezone.utc))
    print(json.dumps({"valid_signature_and_trust": not errs, "errors": errs,
                      "note": "no binding to a mission was checked: use check_start / plan_hold for that"}, indent=2))
    return 0 if not errs else 1


if __name__ == "__main__":
    raise SystemExit(main())
