"""Adapter: TFG multi-agent Tracer records (tfg.multiagent.trace/1) -> tfg.obs events. Reuses the existing tracer.

Mapping of the tracer's ``kind``:
  agent      -> DECISION   (the agent named in the record decided; status OK)
  validation -> DECISION   by that validator; PASS/FEASIBLE/DECONFLICTED*/INFO/NOT_APPLICABLE/ACCEPTED/AGREES -> OK,
                FAIL/INFEASIBLE/BLOCKED/REJECTED/REFUSED/REJECTED_BY_ROVER_GATE_DETERMINISTIC_KEPT -> REJECTED;
                AGENT_FAILED and DISAGREES_DETERMINISTIC_KEPT stay INCONCLUSIVE (the agent's proposal was not
                adopted; the error itself, if any, is the llm span's ERROR); ERROR/ERROR_* -> ERROR.
                The original status is kept as an evaluation
  tool       -> PLANNING   (a tool used while planning; not a vehicle execution)
  llm        -> PLANNING   with tracing.execution_kind (REAL_LLM_CALL or TEST_DOUBLE_LLM_CALL), never guessed
Times: the tracer's started_utc (HOST_UTC) and duration_s (PERF_COUNTER_THIS_PROCESS), copied.
"""
from __future__ import annotations

from datetime import datetime

from observability.obs.contract import Category, Clock, DataDomain, Evaluation, Identity, ObsEvent, Provenance, Status, event_id_for
SOURCE_COMMIT = "IN_TREE"

from mission_control.tracing.trace import execution_kind

OK_STATUSES = {"OK", "PASS", "FEASIBLE", "INFO", "NOT_APPLICABLE", "DECONFLICTED_BY_START_DELAY", "DECONFLICTED",
               "ACCEPTED", "AGREES"}  # gate verdicts (drone/rover proposal gates, observation gate, rover agreement)
REJECT_STATUSES = {"FAIL", "INFEASIBLE", "BLOCKED", "REJECTED", "NOT FEASIBLE", "REFUSED",
                   "REJECTED_BY_ROVER_GATE_DETERMINISTIC_KEPT"}


def _status(raw: str) -> Status:
    if raw in OK_STATUSES or raw.startswith("DECONFLICTED"):
        return Status.OK
    if raw in REJECT_STATUSES:
        return Status.REJECTED
    if raw == "ERROR" or raw.startswith("ERROR_"):  # e.g. ERROR_INFRASTRUCTURE (timeout, connection) of an LLM call
        return Status.ERROR
    return Status.INCONCLUSIVE


def _error_text(r: dict) -> str | None:
    """The error the tracer recorded (span exception or an output ``error``), so a timeout stays named."""
    out = r.get("output") if isinstance(r.get("output"), dict) else {}
    text = r.get("error") or out.get("error") or out.get("blocked")  # "blocked": the interpret span of the supervisor
    return str(text)[:300] if text else None


def from_records(records: list[dict], *, mission_id: str, attempt_id: str, plan_sha256: str | None,
                 input_kind: str) -> list[ObsEvent]:
    events, ids = [], {}
    for r in records:
        status = _status(r["status"])
        kind = r["kind"]
        category = Category.DECISION if kind in ("agent", "validation") else Category.PLANNING
        if status == Status.INCONCLUSIVE:
            category = Category.INCONCLUSIVE
        elif status == Status.ERROR:
            category = Category.ERROR
        eid = event_id_for("tracer", r["run_id"], r["span_id"])
        ids[r["span_id"]] = eid
        evaluation = ()
        if kind == "validation":
            verdict = "PASS" if status == Status.OK else "FAIL" if status == Status.REJECTED else "INCONCLUSIVE"
            evaluation = (Evaluation(evaluator=f"{r['agent']}@{SOURCE_COMMIT[:9]}", metric=r["name"].replace(":", "_"),
                                     value=r["status"], verdict="INFO" if r["status"] == "INFO" else verdict),)
        events.append(ObsEvent(
            event_id=eid, identity=Identity(mission_id=mission_id, attempt_id=attempt_id, agent_id=r["agent"],
                                            plan_sha256=plan_sha256),
            category=category, name=f"{kind}:{r['name']}", status=status,
            reason=None if status == Status.OK and category != Category.INCONCLUSIVE else
            f"tracer status {r['status']}" + (f": {_error_text(r)}" if _error_text(r) else ""),
            time=Clock(domain="HOST_UTC", utc=datetime.fromisoformat(r["started_utc"])),
            duration_s=r.get("duration_s"), duration_clock="PERF_COUNTER_THIS_PROCESS" if r.get("duration_s") is not None else None,
            parent_event_id=ids.get(r.get("parent_span_id")), input=r.get("input"), output=r.get("output"),
            provenance=Provenance(data_domain=DataDomain.OFFLINE_REAL_CODE, producer=f"mission_control.tracing.trace@{SOURCE_COMMIT[:9]}",
                                  source_ref=f"tracer:{r['run_id']}#{r['span_id']}"),
            evaluation=evaluation,
            attributes={"tracer_kind": kind, "tracer_status": r["status"], "execution_kind": execution_kind(r),
                        "input_kind": input_kind}))
    return events
