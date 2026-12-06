"""Immutable byte input and bounded request envelope; no vehicle authorization."""
import base64
from experiments.agent_sandbox.pilot.validator import MAX_BYTES, OPERATION, digest


def request_for(raw: bytes, mission_id="evaluation", constraints=None, timeout_s=2):
    if not isinstance(raw,bytes) or len(raw)>MAX_BYTES: raise ValueError("input exceeds byte limit")
    return dict(mission_id=mission_id, plan_hash=digest(raw), operation=OPERATION,
                constraints=constraints or {}, timeout_s=timeout_s,
                input_b64=base64.b64encode(raw).decode("ascii"))
