"""Build the tfg.safeflight-mission/1 fixtures for the SafeFlight side (tests/contract_fixtures/safeflight_mission_v1).

    .venv/bin/python -m experiments.safeflight_mission_fixtures.build

Sources, all already in the repository and read-only:
  - the Supervisor mission of the first agent SITL flight (evaluation/first_agent_sitl_review_20261128/...);
  - its recorded REAL_SITL run EXE-240672bc97e8 (evaluation/first_agent_sitl_flight_20261128).

APPROVED and ON_HOLD need a signed authorization. They are produced with the TEST-ONLY key of
tests/sitl_operator_approvals.py in a temporary directory: they show the format, they are not authorizations (the
snapshot never carries the signature, only its verified status). Nothing is executed or sent.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests/contract_fixtures/safeflight_mission_v1"
EXE = "EXE-0123456789ab"


def main() -> None:
    from multiagent.supervisor import operator_auth as oa
    from multiagent.supervisor import plan_hold as ph
    from multiagent.supervisor import safeflight_mission as sm
    from tests import test_safeflight_mission_snapshot as t
    from tests.sitl_operator_approvals import TEST_TRUST, operator_records, use_test_trust

    use_test_trust()
    ph.operator_authenticator = lambda: oa.HoldAuthenticator(TEST_TRUST)
    snaps, index = {}, {}
    snaps["planned.json"] = sm.export(t.MISSION)
    snaps["completed_real_sitl.json"] = t.completed()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        snaps["approved_test_key.json"] = sm.export(t.MISSION, execution_id=EXE, approvals=operator_records(t.MISSION, EXE),
                                                    runs_root=root / "a")
        (root / "h").mkdir()
        t.signed_hold(root / "h")
        snaps["on_hold_test_key.json"] = sm.export(t.MISSION, execution_id=EXE, runs_root=root / "h")
        shutil.copytree(t.FLIGHT, root / "flight")
        trace = root / "flight" / "runs" / t.RUN.name / "drone_01.trace.jsonl"
        trace.write_bytes(trace.read_bytes() + b"\n")
        snaps["unknown_tampered_run.json"] = sm.export(t.MISSION, run_dir=root / "flight" / "runs" / t.RUN.name)
    for name, snap in snaps.items():
        index[name] = {"reader": "ACCEPT", "state": snap["mission"]["state"]}
    rejected = {
        "rejected_unknown_version.json": ("MISSION_SCHEMA_NOT_SUPPORTED", lambda s: s["mission"].update(schema="tfg.safeflight-mission/2")),
        "rejected_claims_authority.json": ("SNAPSHOT_CLAIMS_AUTHORITY", lambda s: s["mission"].update(execution_authorized=True)),
        "rejected_missing_field.json": ("MISSION_FIELDS", lambda s: s["mission"].pop("hold")),
        "rejected_ambiguous_approval.json": ("AMBIGUOUS_APPROVAL", _approved_without_signature),
        "rejected_completion_not_real.json": ("COMPLETION_DATA_KIND", lambda s: s["mission"].update(data_kind="SIMULATED_ADAPTER")),
    }
    for name, (reason, change) in rejected.items():
        base = copy.deepcopy(snaps["planned.json"] if "approval" in name else snaps["completed_real_sitl.json"])
        change(base)
        snaps[name] = base
        index[name] = {"reader": "REJECT", "reason": reason}
    OUT.mkdir(parents=True, exist_ok=True)
    sums = []
    for name, snap in sorted(snaps.items()):
        data = (json.dumps(snap, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
        (OUT / name).write_bytes(data)
        sums.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    (OUT / "index.json").write_text(json.dumps({
        "schema": "tfg.safeflight-mission-fixtures/1", "contract": "docs/contracts/safeflight-mission-v1.md",
        "builder": "experiments/safeflight_mission_fixtures/build.py",
        "note": "APPROVED and ON_HOLD use a TEST-ONLY key; no fixture is an authorization",
        "fixtures": index}, indent=2, sort_keys=True) + "\n")
    (OUT / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    print(json.dumps(index, indent=2))


def _approved_without_signature(s):
    for v in s["mission"]["vehicles"] + s["vehicles"]:
        v["state"] = "APPROVED"
    s["mission"]["state"] = "APPROVED"


if __name__ == "__main__":
    main()
