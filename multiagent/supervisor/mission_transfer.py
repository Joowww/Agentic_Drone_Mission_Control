"""Mission transfer between the supervisor (local) and a simulation host (local or remote). Offline, no network.

bundle   build_bundle(mission_dir, out_dir, key): copies the EXACT .plan bytes of a supervisor mission, the dispatch
         validation of each plan and a manifest (tfg.multiagent.mission-transfer/1) with every SHA-256, then signs
         the manifest bytes with HMAC-SHA256 (same construction as safeflight.sitl-receipt). The transport (scp, rsync
         over SSH, a shared volume) is NOT part of the contract: integrity and authenticity are checked at the
         destination, so any channel the operator authorizes can carry it.
verify   verify_bundle(dir, key) at the destination: signature, manifest schema, file set, hashes, then the plans are
         validated AGAIN with the same dispatch rules (a bundle never trusts its own validation labels).
approval A bundle is NEVER an authorization. ``approval`` only states what is required; execution still needs the
         simulation host's own protected session and the operator's independent grants.
result   build_result / verify_result: the simulation host returns per-vehicle result files (e.g. trial-result.json,
         safeflight.sitl-result) with hashes, signed the same way and bound to the mission bundle hash.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import shutil

from multiagent.supervisor import plan_dispatch as pd

SCHEMA = "tfg.multiagent.mission-transfer/1"
RESULT_SCHEMA = "tfg.multiagent.mission-transfer-result/1"
DOMAIN = b"tfg.multiagent.mission-transfer/1\n"
RESULT_DOMAIN = b"tfg.multiagent.mission-transfer-result/1\n"
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class TransferError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sign(domain: bytes, data: bytes, key: bytes) -> str:
    if len(key) < 32:
        raise TransferError("transfer key must be at least 32 bytes")
    return hmac.new(key, domain + _sha(data).encode() + b"\n", hashlib.sha256).hexdigest()


def key_id(key: bytes) -> str:
    return hashlib.sha256(b"tfg.multiagent.mission-transfer/key-id\n" + key).hexdigest()[:16]


def build_bundle(mission_dir: Path, out_dir: Path, key: bytes, *, target_host: str, created_at: str | None = None) -> dict:
    mission_dir, out_dir = Path(mission_dir), Path(out_dir)
    manifest = json.loads((mission_dir / "manifest.json").read_bytes())
    dispatch = pd.dispatch_mission(mission_dir)
    out_dir.mkdir(parents=True, exist_ok=False)
    (out_dir / "plans").mkdir()
    vehicles = []
    for v, d in zip(manifest["vehicles"], dispatch["vehicles"]):
        name = Path(v["plan"]["path"]).name
        if not SAFE_NAME.fullmatch(name):
            raise TransferError(f"unsafe plan file name {name!r}")
        data = (mission_dir / v["plan"]["path"]).read_bytes()
        if _sha(data) != v["plan"]["sha256"]:
            raise TransferError(f"{v['vehicle_id']}: plan bytes differ from the supervisor manifest")
        (out_dir / "plans" / name).write_bytes(data)
        vehicles.append({"vehicle_id": v["vehicle_id"], "vehicle_class": d.get("vehicle_class"),
                         "plan_file": f"plans/{name}", "plan_sha256": v["plan"]["sha256"],
                         "validation_at_source": d["stages"]["VALIDATED"], "strategy": (d.get("execution") or {}).get("strategy")})
    body = {"schema": SCHEMA, "mission_id": manifest["mission_id"], "supervisor_manifest_sha256": manifest["manifest_sha256"],
            "created_at": created_at or datetime.now(timezone.utc).isoformat(), "target_host": target_host,
            "contracts": {"plan_dispatch": pd.SCHEMA, "rover_execution": "tfg.rover.plan-mission-execution/1",
                          "result": "safeflight.sitl-result/1"},
            "vehicles": vehicles, "execution_order": manifest.get("execution_order"),
            "approval": {"required": True, "granted_by_this_bundle": False,
                         "note": "execution needs the simulation host's protected session and independent operator grants"}}
    data = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode()
    (out_dir / "transfer-manifest.json").write_bytes(data)
    sig = {"schema": SCHEMA + "#signature", "algorithm": "HMAC-SHA256", "key_id": key_id(key),
           "manifest_sha256": _sha(data), "hmac_sha256": _sign(DOMAIN, data, key)}
    (out_dir / "transfer-manifest.sig.json").write_text(json.dumps(sig, indent=2) + "\n")
    return {"bundle_dir": str(out_dir), "bundle_sha256": _sha(data), "vehicles": len(vehicles)}


def verify_bundle(bundle_dir: Path, key: bytes) -> dict:
    """Destination check. VERIFIED means intact, authentic and re-validated; it never means authorized."""
    bundle_dir = Path(bundle_dir)
    reasons = []
    data = (bundle_dir / "transfer-manifest.json").read_bytes()
    sig = json.loads((bundle_dir / "transfer-manifest.sig.json").read_bytes())
    if sig.get("manifest_sha256") != _sha(data):
        reasons.append("MANIFEST_BYTES_CHANGED")
    if sig.get("key_id") != key_id(key) or not hmac.compare_digest(str(sig.get("hmac_sha256")), _sign(DOMAIN, data, key)):
        reasons.append("SIGNATURE_INVALID")
    body = json.loads(data)
    if body.get("schema") != SCHEMA:
        reasons.append("UNKNOWN_SCHEMA")
    listed = {v["plan_file"] for v in body.get("vehicles", [])}
    present = {f"plans/{p.name}" for p in (bundle_dir / "plans").iterdir()}
    if listed != present:
        reasons.append(f"FILE_SET_DIFFERS: extra {sorted(present - listed)} missing {sorted(listed - present)}")
    revalidated = []
    for v in body.get("vehicles", []):
        path = bundle_dir / v["plan_file"]
        if not path.exists():
            continue
        rec = pd.dispatch_plan(path, vehicle_id=v["vehicle_id"], expected_sha256=v["plan_sha256"])
        if rec["stages"]["IMPORTED"] != "DONE":
            reasons.append(f"{v['vehicle_id']}: PLAN_HASH_MISMATCH")
        if rec.get("vehicle_class") != v.get("vehicle_class"):
            reasons.append(f"{v['vehicle_id']}: VEHICLE_CLASS_MISMATCH")
        revalidated.append({"vehicle_id": v["vehicle_id"], "validated_at_destination": rec["stages"]["VALIDATED"],
                            "reasons": rec["reasons"]})
    return {"status": "VERIFIED_NOT_AUTHORIZED" if not reasons else "REJECTED", "reasons": reasons,
            "mission_id": body.get("mission_id"), "bundle_sha256": _sha(data), "vehicles": revalidated,
            "executable_now": False}


def build_result(bundle_sha256: str, results: dict[str, Path], out_dir: Path, key: bytes) -> dict:
    """Simulation host -> supervisor: per-vehicle result files bound to the transferred bundle."""
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=False)
    entries = []
    for vehicle_id, src in sorted(results.items()):
        if not SAFE_NAME.fullmatch(vehicle_id):
            raise TransferError("unsafe vehicle id")
        dest = out_dir / f"{vehicle_id}.result.json"
        shutil.copyfile(src, dest)
        entries.append({"vehicle_id": vehicle_id, "file": dest.name, "sha256": _sha(dest.read_bytes())})
    body = {"schema": RESULT_SCHEMA, "bundle_sha256": bundle_sha256, "results": entries}
    data = (json.dumps(body, indent=2, sort_keys=True) + "\n").encode()
    (out_dir / "transfer-result.json").write_bytes(data)
    (out_dir / "transfer-result.sig.json").write_text(json.dumps(
        {"algorithm": "HMAC-SHA256", "key_id": key_id(key), "hmac_sha256": _sign(RESULT_DOMAIN, data, key)}) + "\n")
    return {"result_dir": str(out_dir), "results": len(entries)}


def verify_result(result_dir: Path, key: bytes, *, bundle_sha256: str) -> dict:
    result_dir = Path(result_dir)
    data = (result_dir / "transfer-result.json").read_bytes()
    sig = json.loads((result_dir / "transfer-result.sig.json").read_bytes())
    body = json.loads(data)
    reasons = []
    if not hmac.compare_digest(str(sig.get("hmac_sha256")), _sign(RESULT_DOMAIN, data, key)):
        reasons.append("SIGNATURE_INVALID")
    if body.get("bundle_sha256") != bundle_sha256:
        reasons.append("RESULT_FOR_ANOTHER_BUNDLE")
    for e in body.get("results", []):
        p = result_dir / e["file"]
        if not p.exists() or _sha(p.read_bytes()) != e["sha256"]:
            reasons.append(f"{e['vehicle_id']}: RESULT_FILE_CHANGED")
    return {"status": "VERIFIED" if not reasons else "REJECTED", "reasons": reasons,
            "results": [e["vehicle_id"] for e in body.get("results", [])],
            "note": "authentic transfer only; each result is then read by its own reader (rover_plan_execution, results)"}
