"""Re-verification of recorded REAL_SITL runs from the versioned evidence (works from a clean checkout)."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from mission_control.execution import sitl_verify

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evaluation/multivehicle_sitl_runs"
MISSION = EVIDENCE / "missions/SUP-20261127T190007Z-6ce40de7ee"
RUN = "SUP-20261127T190007Z-6ce40de7ee__{}"


def test_the_valid_joint_run_verifies_completely():
    out = sitl_verify.verify(EVIDENCE / "runs" / RUN.format("EXE-d068372b60b9"), MISSION)
    assert out["verified"], [c for c in out["checks"] if not c["ok"]]
    names = {c["check"] for c in out["checks"]}
    assert {"completion:drone_01", "completion:drone_02", "speed:rover_01", "plan:rover_01"} <= names


def test_a_run_without_completion_reports_is_not_confirmed_today():
    out = sitl_verify.verify(EVIDENCE / "runs" / RUN.format("EXE-0c16b23d00c1"), MISSION)
    assert not out["verified"]
    failed = {c["check"]: c.get("detail") for c in out["checks"] if not c["ok"]}
    assert failed == {"completion:drone_01": ["COMPLETION_REPORT_UNAVAILABLE_OR_MODIFIED"],
                      "completion:drone_02": ["COMPLETION_REPORT_UNAVAILABLE_OR_MODIFIED"]}


def test_a_recovered_run_verifies_as_interrupted():
    out = sitl_verify.verify(EVIDENCE / "runs" / RUN.format("EXE-b92190fd22b7"), MISSION)
    assert out["verified"] and out["global"] == "INTERRUPTED_SUPERVISOR_LOST"


@pytest.mark.parametrize("target", ["telemetry/EXE-d068372b60b9/drone_02.tlog",
                                    "telemetry/EXE-d068372b60b9/drone_01.completion.json",
                                    "runs/" + RUN.format("EXE-d068372b60b9") + "/rover_01.trace.jsonl"])
def test_any_altered_byte_fails_verification(tmp_path, target):
    copy = tmp_path / "sitl"
    for part in ("runs/" + RUN.format("EXE-d068372b60b9"), "telemetry/EXE-d068372b60b9"):
        shutil.copytree(EVIDENCE / part, copy / part)
    shutil.copy(EVIDENCE / "SHA256SUMS.2026-11-28", copy / "SHA256SUMS.2026-11-28")   # the run's seal travels with it
    f = copy / target
    f.chmod(0o644)
    f.write_bytes(f.read_bytes() + b" ")
    out = sitl_verify.verify(copy / "runs" / RUN.format("EXE-d068372b60b9"), MISSION)
    assert not out["verified"]


def test_the_versioned_mission_is_byte_identical_to_its_seal():
    import hashlib
    for line in (EVIDENCE / "SHA256SUMS.missions").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        assert hashlib.sha256((EVIDENCE / "missions" / name).read_bytes()).hexdigest() == digest
    man = json.loads((MISSION / "manifest.json").read_bytes())
    assert man["mission_id"] == "SUP-20261127T190007Z-6ce40de7ee"
