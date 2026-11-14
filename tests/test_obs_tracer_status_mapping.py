"""Projection of tracer statuses onto tfg.obs (observability/obs/tracer_adapter.py): gate verdicts are decisions,
not 'inconclusive'; an agent whose proposal was not adopted stays INCONCLUSIVE; infrastructure errors are ERROR."""
import pytest

from observability.obs import tracer_adapter
from observability.obs.contract import Category, Status


def _record(status, kind="validation"):
    return {"schema": "tfg.multiagent.trace/1", "span_id": "0001", "run_id": "r", "mission_id": "m",
            "parent_span_id": None, "agent": "mission_orchestrator", "kind": kind, "name": "gate:x",
            "data_kind": "SYNTHETIC", "experiment": None, "model": None, "input": None, "output": None,
            "started_utc": "2026-11-14T10:00:00+00:00", "status": status, "duration_s": 0.001}


@pytest.mark.parametrize("raw,status,category", [
    ("ACCEPTED", Status.OK, Category.DECISION), ("AGREES", Status.OK, Category.DECISION),
    ("PASS", Status.OK, Category.DECISION),
    ("REFUSED", Status.REJECTED, Category.DECISION), ("REJECTED", Status.REJECTED, Category.DECISION),
    ("REJECTED_BY_ROVER_GATE_DETERMINISTIC_KEPT", Status.REJECTED, Category.DECISION),
    ("AGENT_FAILED", Status.INCONCLUSIVE, Category.INCONCLUSIVE),
    ("DISAGREES_DETERMINISTIC_KEPT", Status.INCONCLUSIVE, Category.INCONCLUSIVE),
    ("ERROR_INFRASTRUCTURE", Status.ERROR, Category.ERROR)])
def test_status_mapping(raw, status, category):
    [e] = tracer_adapter.from_records([_record(raw)], mission_id="m", attempt_id="a", plan_sha256=None, input_kind="T")
    assert (e.status, e.category) == (status, category)
    assert e.attributes["tracer_status"] == raw  # the original verdict is never lost
