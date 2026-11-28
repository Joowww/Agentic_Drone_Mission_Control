"""Test helper: operator approval records (approval.OPERATIONAL source) for accredited REAL_SITL stand-ins.

Only tests use it; operationally the records are written by `python -m multiagent.supervisor approve --mode OPERATIONAL`.
"""
from datetime import datetime, timedelta, timezone
import json

from multiagent.supervisor import approval


def operator_records(mission, execution_id, now=None):
    now = now or datetime.now(timezone.utc)
    man = json.loads((mission / "manifest.json").read_bytes())
    return {v["vehicle_id"]: approval.record(man, v["vehicle_id"], operator_id="op", session_id=execution_id,
                                             session_expires_at=now + timedelta(hours=1), at=now, valid_for_s=600,
                                             statement="TEST: operator record for an accredited stand-in",
                                             source="OPERATOR_CLI") for v in man["vehicles"]}
