"""Example of the operator flow with an EPHEMERAL TEST key (generated in memory, never written; discarded on exit):

    python -m experiments.operator_auth_demo.build --out DIR

review.md / request.json (what the operator reads and what is signed), envelope.json (TEST signature), trust.json
(public key only, test_only) and verdicts.json: what the consumer answers to the genuine envelope and to tampered,
retargeted, expired, unauthorized and unsigned inputs, plus the real enablement status of this host.
"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mission_control.execution import coordinator as mv
from mission_control.authorization import operator_auth as oa
from mission_control.interfaces.cli import operator_console as oc

ROOT = Path(__file__).resolve().parents[2]
MISSION = ROOT / "evaluation/first_agent_sitl_review_20261128/proposal/real-sitl-mission"
OTHER = ROOT / "evaluation/multivehicle_sitl_runs/missions/SUP-20261127T190007Z-6ce40de7ee"
FLIGHT = ROOT / "evaluation/first_agent_sitl_flight_20261128"


def build(out: Path) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    key, other = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    trust = {"schema": oa.TRUST_SCHEMA, "test_only": True, "revoked_key_ids": [], "revoked_authorizations": [],
             "operators": [oc.public_entry(key, operator_id="TEST-op-example"),
                           oc.public_entry(other, operator_id="TEST-op-hold-only", actions=["HOLD"])]}
    exe, now = "EXE-example000001", datetime.now(timezone.utc)
    text, req = oc.build_review(MISSION, action="APPROVE_START", execution_id=exe, vehicle_id="drone_01", valid_for_s=600)
    env = oc.sign_request(req, text, key, operator_id="TEST-op-example", confirmation=oc.phrase(req), now=now)
    man, oman = (json.loads((m / "manifest.json").read_bytes()) for m in (MISSION, OTHER))

    def check(e, m=man, exe_=exe, at=now + timedelta(seconds=5), version=1, t=trust):
        v = next(x for x in m["vehicles"] if x["vehicle_id"] == "drone_01")
        orig = oa.trust_store
        oa.trust_store = lambda: t
        try:
            return mv.check_approval(e, mission_id=m["mission_id"], vehicle_id="drone_01", plan_sha256=v["plan"]["sha256"],
                                     execution_id=exe_, manifest=m, now=at, backend="REAL_SITL", plan_version=version)
        finally:
            oa.trust_store = orig
    tampered = dict(env, payload=dict(env["payload"], scope=dict(env["payload"]["scope"], vehicle_id="drone_02")))
    hist = json.loads((FLIGHT / "approvals/drone_01.approval.json").read_bytes())
    verdicts = {
        "genuine": check(env),
        "tampered_payload": check(tampered),
        "other_manifest": check(env, m=oman),
        "other_execution": check(env, exe_="EXE-example000002"),
        "plan_version_2": check(env, version=2),
        "expired": check(env, at=now + timedelta(seconds=601)),
        "operator_without_approve_permission": check(oc.sign_request(req, text, other, operator_id="TEST-op-hold-only",
                                                                     confirmation=oc.phrase(req), now=now)),
        "revoked_key": check(env, t=dict(trust, revoked_key_ids=[env["signature"]["key_id"]])),
        "historical_unsigned_record": check(hist, exe_="EXE-240672bc97e8", at=datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)),
        "production_trust_on_this_host": mv.check_approval(env, mission_id=man["mission_id"], vehicle_id="drone_01",
                                                           plan_sha256=man["vehicles"][0]["plan"]["sha256"], execution_id=exe,
                                                           manifest=man, now=now, backend="REAL_SITL"),
    }
    (out / "review.md").write_text(text)
    for name, obj in {"request.json": req, "envelope.json": env, "trust.json": trust,
                      "verdicts.json": {"verdicts": verdicts, "deployment_status": oa.deployment_status(),
                                        "key": "EPHEMERAL TEST key, generated in memory and discarded; only its public half is here"}}.items():
        (out / name).write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    return {k: (v[0] if v else "ACCEPTED") for k, v in verdicts.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    print(json.dumps(build(ap.parse_args(argv).out), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
