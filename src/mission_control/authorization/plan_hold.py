"""Plan holds (``tfg.plan-hold/1``): a persistent, logical block on NEW starts of one manifest in one execution.

Scope: exactly (manifest_sha256, execution_id); plan_version and mission_id are recorded and must stay consistent.
A hold never sends anything, never touches a vehicle that is already executing (it is read only where a vehicle is
about to start) and never changes ArduPilot failsafes. Other manifests and executions are not affected.

Authority
  * Who may CREATE or RELEASE a hold: an operator authenticated by ``operator_authenticator()``. Today there is NO
    verifiable operator authentication in this repository (approval.py records are "NOT_AUTHENTICATED"), so the
    function returns None and both operations are DISABLED: an attempt is refused and logged as ATTEMPT_REFUSED.
    No signature is simulated.
  * Anyone (an agent, the observer, an assessment, a replay tool) may only append a REQUEST: it has no effect.
  * Whether a record counts is decided by the READER's authenticator, never by the writer: a hold or release that the
    reader cannot verify makes the scope INVALID, which blocks new starts of that scope (fail closed) and is never
    reported as an active hold.

Persistence (per scope)
  .plan-holds/<manifest_sha256>/<execution_id>.jsonl   hash-chained entries, appended under an exclusive lock
  .plan-holds/<manifest_sha256>/<execution_id>.head    entry count and last hash, rewritten atomically after each append
A missing, extra, reordered, edited or truncated entry, a log without its head (or the reverse), an entry of another
scope, a RELEASE without an active HOLD or a second HOLD while active -> INVALID for that scope. Deleting BOTH files
of a scope is not detectable without an external authenticated anchor (stated limitation).
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re

SCHEMA = "tfg.plan-hold/1"
DIR = ".plan-holds"
KINDS = ("REQUEST", "HOLD", "RELEASE", "ATTEMPT_REFUSED")
EFFECTIVE = ("HOLD", "RELEASE")
BASIS_CASES = ("B", "C")
AUTHENTICATION_STATUS = ("NOT_AVAILABLE: signed operator authorizations (tfg.operator-authorization/1, Ed25519) are "
                         "implemented, but no trust store is enabled on this host (operator_auth.deployment_status). "
                         "Create and release are disabled.")


class HoldOperationDisabled(PermissionError):
    pass


def operator_authenticator():
    """The accredited operator authenticator: signed HOLD/RELEASE authorizations verified against the enabled trust
    store (operator_auth.HoldAuthenticator), or None while operator_auth.deployment_status() reports blockers."""
    from mission_control.authorization.operator_auth import hold_authenticator
    return hold_authenticator()


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def scope_of(manifest: dict, execution_id: str, plan_version: int) -> dict:
    if not re.fullmatch(r"EXE-[A-Za-z0-9_-]{1,100}", execution_id or "") or not re.fullmatch(r"[0-9a-f]{64}", manifest.get("manifest_sha256", "")):
        raise ValueError("SCOPE_IDENTITY_FORMAT")
    if type(plan_version) is not int or plan_version < 1:
        raise ValueError("SCOPE_PLAN_VERSION")
    return {"mission_id": manifest["mission_id"], "manifest_sha256": manifest["manifest_sha256"],
            "plan_version": plan_version, "execution_id": execution_id}


def _paths(runs_root: Path, manifest_sha256: str, execution_id: str):
    base = Path(runs_root) / DIR / manifest_sha256
    return base / f"{execution_id}.jsonl", base / f"{execution_id}.head"


def statement(entry_body: dict) -> bytes:
    """The exact bytes an operator credential must cover: scope, kind, operator, time, basis and reason. Order (seq,
    prev_hash) is bound by the chain and the head, not by the credential."""
    return json.dumps({k: v for k, v in entry_body.items() if k not in ("credential", "entry_hash", "seq", "prev_hash")},
                      sort_keys=True, separators=(",", ":")).encode()


@contextmanager
def _locked(runs_root: Path, manifest_sha256: str, execution_id: str, exclusive: bool):
    log, _ = _paths(runs_root, manifest_sha256, execution_id)
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log.parent / f"{execution_id}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


# ---------------------------------------------------------------------------------------------- reading
def _read(runs_root: Path, scope: dict) -> tuple[list[dict], list[str]]:
    key = {k: scope[k] for k in ("mission_id", "manifest_sha256", "execution_id")}
    versions = set()
    log, head = _paths(runs_root, scope["manifest_sha256"], scope["execution_id"])
    if not log.exists() and not head.exists():
        return [], []
    if not log.exists() or not head.exists():
        return [], ["LOG_OR_HEAD_MISSING"]
    problems, entries = [], []
    try:
        h = json.loads(head.read_bytes())
    except ValueError:
        return [], ["HEAD_UNREADABLE"]
    prev = None
    for n, line in enumerate(log.read_text().splitlines(), start=1):
        try:
            e = json.loads(line)
        except ValueError:
            return [], [f"ENTRY_{n}_UNREADABLE"]
        body = {k: v for k, v in e.items() if k != "entry_hash"}
        if e.get("schema") != SCHEMA or e.get("kind") not in KINDS:
            problems.append(f"ENTRY_{n}_SCHEMA")
        if e.get("entry_hash") != _sha(body):
            problems.append(f"ENTRY_{n}_TAMPERED")
        if e.get("seq") != n or e.get("prev_hash") != prev:
            problems.append(f"ENTRY_{n}_CHAIN")
        s = e.get("scope") or {}
        if {k: s.get(k) for k in ("mission_id", "manifest_sha256", "execution_id")} != key:
            problems.append(f"ENTRY_{n}_OTHER_SCOPE")
        versions.add(s.get("plan_version"))
        prev = e.get("entry_hash")
        entries.append(e)
    if len(versions) > 1:
        problems.append(f"INCONSISTENT_PLAN_VERSION {sorted(map(str, versions))}")
    if h != {"schema": SCHEMA, "count": len(entries), "last_hash": prev}:
        problems.append("HEAD_DOES_NOT_MATCH_LOG (entries removed, added or reordered)")
    return entries, problems


def state(runs_root: Path | None, manifest: dict, execution_id: str, *, plan_version: int = 1) -> dict:
    """The effective hold state of one scope, judged with the READER's authenticator. Never raises for a bad store:
    any doubt becomes INVALID with blocks_new_starts True."""
    auth = operator_authenticator()
    out = {"schema": SCHEMA, "authentication": auth.scheme if auth else "NOT_AVAILABLE", "status": "NONE",
           "hold_active": False, "blocks_new_starts": False, "requests": [], "refused_attempts": 0, "problems": [],
           "entries": 0}
    if not runs_root:
        return out | {"store": None}
    try:
        scope = scope_of(manifest, execution_id, plan_version)
        if not _paths(runs_root, scope["manifest_sha256"], execution_id)[0].parent.exists():
            return out                                              # nothing ever recorded: reading creates nothing
        with _locked(runs_root, scope["manifest_sha256"], execution_id, exclusive=False):
            entries, problems = _read(runs_root, scope)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return out | {"status": "INVALID", "blocks_new_starts": True, "problems": [f"STORE_UNREADABLE {type(exc).__name__}"]}
    active, nonces = None, set()
    for e in entries:
        if e.get("kind") == "REQUEST":
            out["requests"].append({"seq": e["seq"], "by": e.get("by"), "case": (e.get("basis") or {}).get("case"), "at": e.get("at")})
        elif e.get("kind") == "ATTEMPT_REFUSED":
            out["refused_attempts"] += 1
        elif e.get("kind") in EFFECTIVE:
            if auth is None:
                problems.append(f"ENTRY_{e['seq']}_{e['kind']}_UNVERIFIABLE: no operator authentication available")
                continue
            try:
                operator = auth.verify(statement(e), e.get("credential") or {})
                if operator != (e.get("by") or {}).get("id") or (e.get("by") or {}).get("role") != "OPERATOR" \
                        or not auth.authorized(operator, e["kind"], e["scope"]):
                    raise PermissionError("operator not authorized for this action and scope")
            except Exception as exc:                                  # any verification failure fails closed
                problems.append(f"ENTRY_{e['seq']}_{e['kind']}_NOT_VERIFIED: {type(exc).__name__}")
                continue
            nonce = auth.nonce(e.get("credential")) if hasattr(auth, "nonce") else None
            if nonce is not None:
                if nonce in nonces:
                    problems.append(f"ENTRY_{e['seq']}_AUTHORIZATION_REPLAYED")
                    continue
                nonces.add(nonce)
            if e["kind"] == "HOLD":
                if active is not None:
                    problems.append(f"ENTRY_{e['seq']}_HOLD_WHILE_ACTIVE (contradictory)")
                active = e
            else:
                if active is None:
                    problems.append(f"ENTRY_{e['seq']}_RELEASE_WITHOUT_ACTIVE_HOLD (contradictory)")
                elif hasattr(auth, "releases") and not auth.releases(e.get("credential"), active.get("credential")):
                    problems.append(f"ENTRY_{e['seq']}_RELEASE_NOT_BOUND_TO_THE_ACTIVE_HOLD")
                active = None
    out["entries"] = len(entries)
    out["problems"] = problems
    if problems:
        return out | {"status": "INVALID", "blocks_new_starts": True}
    if active is not None:
        return out | {"status": "ACTIVE", "hold_active": True, "blocks_new_starts": True,
                      "hold": {"seq": active["seq"], "by": active["by"], "basis": active.get("basis"), "at": active["at"]}}
    released = any(e["kind"] == "RELEASE" for e in entries)
    return out | {"status": "RELEASED" if released else "REQUESTED" if out["requests"] else "NONE"}


# ---------------------------------------------------------------------------------------------- writing
def _append(runs_root: Path, scope: dict, kind: str, *, by: dict, basis: dict | None = None, reason: str | None = None,
            credential: dict | None = None, at: str | None = None) -> dict:
    log, head = _paths(runs_root, scope["manifest_sha256"], scope["execution_id"])
    with _locked(runs_root, scope["manifest_sha256"], scope["execution_id"], exclusive=True):
        entries, problems = _read(runs_root, scope)
        if problems:
            raise ValueError(f"STORE_INVALID: {problems} (nothing appended; the scope stays blocked)")
        body = {"schema": SCHEMA, "seq": len(entries) + 1, "prev_hash": entries[-1]["entry_hash"] if entries else None,
                "kind": kind, "scope": scope, "by": by, "at": at or _now(), "basis": basis, "reason": reason}
        if credential is not None:
            body["credential"] = credential
        entry = body | {"entry_hash": _sha(body)}
        with open(log, "a") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
            f.flush()
            os.fsync(f.fileno())
        tmp = head.with_suffix(".head.tmp")
        tmp.write_text(json.dumps({"schema": SCHEMA, "count": entry["seq"], "last_hash": entry["entry_hash"]}))
        os.replace(tmp, head)
    return entry


def _basis(assessment: dict, evidence: list[dict], scope: dict) -> dict:
    if assessment.get("case") not in BASIS_CASES:
        raise ValueError("NO_GROUNDS: a hold request needs a B or C continuity assessment")
    for r in evidence:
        if (r.get("mission_id"), r.get("execution_id"), r.get("manifest_sha256")) != \
                (scope["mission_id"], scope["execution_id"], scope["manifest_sha256"]):
            raise ValueError(f"EVIDENCE_FROM_ANOTHER_SCOPE {r.get('event_id')}")
    return {"case": assessment["case"], "assessment_sha256": _sha(assessment),
            "evidence": [{"event_id": r["event_id"], "provenance": r["provenance"]} for r in evidence]}


def request_hold(runs_root: Path, manifest: dict, execution_id: str, *, plan_version: int, requested_by: dict,
                 assessment: dict, evidence: list[dict], at: str | None = None) -> dict:
    """A request with no effect. Any role may file it; it is what an agent, the observer or a replay may do."""
    scope = scope_of(manifest, execution_id, plan_version)
    return _append(runs_root, scope, "REQUEST", by=dict(requested_by), basis=_basis(assessment, evidence, scope), at=at)


def _effective(kind: str, runs_root, manifest, execution_id, *, plan_version, operator_id, credential_for, reason,
               assessment=None, evidence=(), at=None) -> dict:
    scope = scope_of(manifest, execution_id, plan_version)
    auth = operator_authenticator()
    if auth is None:
        _append(runs_root, scope, "ATTEMPT_REFUSED", by={"role": "CLAIMED_OPERATOR", "id": str(operator_id)},
                reason=f"{kind}: OPERATOR_AUTHENTICATION_NOT_AVAILABLE", at=at)
        raise HoldOperationDisabled(f"{kind} disabled: {AUTHENTICATION_STATUS}")
    current = state(runs_root, manifest, execution_id, plan_version=plan_version)
    if current["status"] == "INVALID":
        raise ValueError(f"STORE_INVALID: {current['problems']}")
    if kind == "HOLD" and current["hold_active"] or kind == "RELEASE" and not current["hold_active"]:
        raise ValueError(f"{kind}_CONTRADICTS_STATE {current['status']}")
    body = {"schema": SCHEMA, "kind": kind, "scope": scope, "by": {"role": "OPERATOR", "id": operator_id},
            "at": at or _now(), "basis": _basis(assessment, list(evidence), scope) if kind == "HOLD" else None,
            "reason": reason}
    # the statement is signed over the final body; seq/prev are bound inside _append's lock, so they are not signed
    # here: verification covers scope, kind, operator, time, basis and reason (the chain covers order)
    credential = credential_for(statement(body))
    if auth.verify(statement(body), credential) != operator_id or not auth.authorized(operator_id, kind, scope):
        raise PermissionError("OPERATOR_NOT_AUTHORIZED_FOR_THIS_SCOPE")
    return _append(runs_root, scope, kind, by=body["by"], basis=body["basis"], reason=reason, credential=credential,
                   at=body["at"])


def create_hold(runs_root, manifest, execution_id, *, plan_version, operator_id, credential_for, assessment, evidence,
                reason, at=None) -> dict:
    return _effective("HOLD", runs_root, manifest, execution_id, plan_version=plan_version, operator_id=operator_id,
                      credential_for=credential_for, reason=reason, assessment=assessment, evidence=evidence, at=at)


def release_hold(runs_root, manifest, execution_id, *, plan_version, operator_id, credential_for, reason, at=None) -> dict:
    return _effective("RELEASE", runs_root, manifest, execution_id, plan_version=plan_version, operator_id=operator_id,
                      credential_for=credential_for, reason=reason, at=at)


# ------------------------------------------------------------------------------------- what the viewer shows
def continuity_view(assessment: dict | None, hold: dict, *, start_checks: dict | None = None) -> dict:
    """Four separate facts, never merged: intervention recommended, hold requested, hold active, new start blocked."""
    blocked = {vid: p for vid, p in (start_checks or {}).items() if p}
    by_hold = {vid: p for vid, p in blocked.items() if any(x.startswith(("PLAN_ON_HOLD", "PLAN_HOLD_STATE_INVALID")) for x in p)}
    return {"intervention_recommended": bool(assessment and assessment.get("case") in ("B", "C")),
            "hold_requested": bool(hold["requests"]), "hold_active": hold["hold_active"],
            "hold_status": hold["status"], "new_start_blocked": bool(blocked),
            "blocked_by_hold": sorted(by_hold), "blocked_otherwise": sorted(set(blocked) - set(by_hold)),
            "authentication": hold["authentication"], "problems": hold["problems"]}
