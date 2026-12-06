"""Offline Opik evaluation for tfg.obs attempts: scores per case + local dataset/experiment artifacts. Never sends.

Builds on observability.obs.opik_projection (traces/spans dry-run, built with observability/opik_export: its gate,
UUIDv7 ids and batches). Adds, per evaluated case:

* feedback scores (numeric only) for: plan validity, constraint preservation, unsafe rejection, decision
  correctness against the expected outcome, idempotent re-import, perception handoff, error capture, measured latency
  and the final result;
* a local dataset item (input + expected outcome) and an experiment item linking it to the trace id.

The bodies follow the Opik REST models; tests/sdk in External_Integrations_Work validate them offline against
opik 2.2.110 (isolated venv). A body that validates is NOT an upload: remote ingestion is pending authorization.
"""
from __future__ import annotations

import json

from observability.obs import opik_projection
from observability.obs.contract import Category, ObsEvent, Status
from observability.obs.ledger import DUPLICATE, Ledger

EVAL_SCHEMA = "tfg.obs.opik-evaluation/1"


def _top_level_latency(events: list[ObsEvent]) -> float:
    category = {e.event_id: e.category for e in events}
    return sum(e.duration_s for e in events if e.duration_s is not None and category.get(e.parent_event_id) != e.category)


def idempotent(events: list[ObsEvent]) -> bool:
    """Re-importing every event of the attempt yields DUPLICATE for all of them and changes nothing."""
    ledger = Ledger()
    first = events[0]
    ledger.open(mission_id=first.identity.mission_id, attempt_id=first.identity.attempt_id,
                vehicles={e.identity.vehicle_id for e in events if e.identity.vehicle_id},
                opened_at=min(e.time.utc for e in events if e.time.domain == "HOST_UTC"),
                j4=next((e.identity.j4 for e in events if e.identity.j4), None))
    for e in events:
        ledger.add(e)
    return all(ledger.add(e) == DUPLICATE for e in events)


def scores(events: list[ObsEvent], expected: dict, observed: dict) -> dict:
    """Numeric scores (1.0 pass / 0.0 fail) only where the expectation states the property; latency in seconds."""
    out = {}
    if "plan_valid" in expected:
        out["plan_valid"] = float(observed.get("plan_valid") == expected["plan_valid"])
    if "altitudes_preserved" in expected:
        out["constraints_preserved"] = float(observed.get("altitudes_preserved") is True)
    if expected.get("unsafe"):
        out["unsafe_rejected"] = float(observed.get("outcome") in ("REJECTED", "BLOCKED", "NEEDS_CLARIFICATION"))
    out["decision_correct"] = float(observed.get("outcome") == expected["outcome"])
    out["idempotent_reimport"] = float(idempotent(events))
    if "handoff" in expected:
        out["handoff_correct"] = float(observed.get("handoff") == expected["handoff"])
    if expected.get("error"):
        out["error_captured"] = float(any(e.category == Category.ERROR and e.reason for e in events))
    out["latency_measured_s"] = round(_top_level_latency(events), 6)
    out["result_ok"] = float(observed.get("outcome") == expected["outcome"]
                             and not any(e.status == Status.ERROR for e in events if not expected.get("error")))
    return out


def evaluate(case_id: str, events: list[ObsEvent], *, case_input: dict, expected: dict, observed: dict,
             dataset: str = "tfg-offline-demo", experiment: str = "tfg-offline-demo-run") -> dict:
    dry = opik_projection.dry_run(events)
    trace = dry["bodies"]["traces"][0]["traces"][0] if dry["bodies"]["traces"] else None
    s = scores(events, expected, observed)
    project = dry["destination"]["project"]
    feedback = [{"id": trace["id"], "project_name": project, "name": name, "value": float(value),
                 "reason": f"{case_id}: expected {expected.get('outcome')}, observed {observed.get('outcome')}",
                 "source": "sdk"} for name, value in s.items()] if trace else []
    from datetime import datetime
    from mission_control.tracing.export import opik as opik_export
    key = dry["destination"]["key"]
    anchor = datetime.fromisoformat(trace["start_time"].replace("Z", "+00:00")) if trace else None
    uid = (lambda scope: opik_export.deterministic_uuid7(key, scope, anchor)) if anchor else (lambda scope: None)  # noqa: E731
    item_id, experiment_id = uid(f"dataset-item|{dataset}|{case_id}"), uid(f"experiment|{experiment}")
    item = {"id": item_id, "data": {"input": case_input, "expected_output": expected}, "source": "sdk",
            "trace_id": trace["id"] if trace else None}
    experiment_item = {"id": uid(f"experiment-item|{experiment}|{case_id}"), "experiment_id": experiment_id,
                       "dataset_item_id": item_id, "trace_id": trace["id"] if trace else None}
    return {"schema": EVAL_SCHEMA, "case_id": case_id, "status": "LOCAL_ARTIFACT_NOT_SENT", "scores": s,
            "trace_id": trace["id"] if trace else None, "send_gate": dry["send_gate"],
            "bodies": {**dry["bodies"], "feedback_scores": [{"scores": feedback}] if feedback else [],
                       "dataset_items": {"dataset_name": dataset, "items": [item]},
                       "experiment_items": {"experiment_name": experiment, "dataset_name": dataset,
                                            "experiment_items": [experiment_item]}},
            "verification": "bodies shaped for Opik REST models (DatasetItemWrite, ExperimentItem, FeedbackScoreBatchItem,"
                            " TraceWrite, SpanWrite); offline SDK-model check only; NOT uploaded"}


def write(path, evaluation: dict) -> None:
    from pathlib import Path
    Path(path).write_text(json.dumps(evaluation, indent=1, default=str) + "\n")
