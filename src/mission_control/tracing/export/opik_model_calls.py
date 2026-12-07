"""Supervisor planning runs -> Opik (joowww/tfg-multiagent-benchmarks), one trace per mission, for comparing models.

The supervisor's own trace (trace/opik_dry_run.json) holds the deterministic planning steps but not the model call:
that call is recorded in request.json (intent_provenance, schema tfg.multiagent.model-call/1) with its provider,
model, start time, latency, token usage and response hash. This module turns that record into an Opik trace with one
native LLM span (model, provider, usage), so Opik can group and chart latency and tokens per model.

Everything else is reused from opik_bridge: the fixed destination, the egress check, the ledger that never resends,
the 24 h UUIDv7 window check, the single-pass send and the GET verification. Nothing is re-run; a mission without
a successful model call is reported, not sent.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from mission_control.tracing.export import opik
from mission_control.tracing.export import opik_bridge as bridge

IMPORT_KIND = "MODEL_CALL_RECORD"
KIND = "real_model_output_record"   # passes the export gate; never "synthetic" or "captured"
PLANS = ("drone_1.plan", "drone_2.plan", "rover.plan")


def _short(data: bytes) -> str:
    """The capture convention: sha256: + 16 hex digits (a full digest trips the exporter's secret check)."""
    return "sha256:" + hashlib.sha256(data).hexdigest()[:16]


def mission_record(mission_dir: Path) -> dict:
    """What one planning run says about its model call, read from its files only."""
    mission_dir = Path(mission_dir)
    raw = (mission_dir / "request.json").read_bytes()
    request = json.loads(raw)
    prov = request.get("intent_provenance") or {}
    calls = [r for r in prov.get("records") or [] if r.get("data_kind") == "MODEL_OUTPUT" and r.get("status") == "OK"]
    glob = json.loads((mission_dir / "results/global_result.json").read_text())
    plans = {p: _short((mission_dir / "plans" / p).read_bytes()) for p in PLANS if (mission_dir / "plans" / p).is_file()}
    return {"mission_id": mission_dir.name, "text": request.get("text"), "intent_status": prov.get("status"),
            "attempts": len(prov.get("records") or []), "call": calls[-1] if calls else None,
            "model_intent": request.get("model_intent"), "status": glob.get("global_status") or glob.get("status"),
            "plans": plans, "request_ref": _short(raw)}


def build_plan(mission_dirs, *, experiment: str, project: str = bridge.PROJECT, workspace: str = bridge.WORKSPACE):
    destination = opik.make_destination(project, workspace)
    plan = opik.OpikPlan(destination=destination)
    for mission_dir in mission_dirs:
        rec = mission_record(mission_dir)
        call = rec["call"]
        if call is None:
            plan.errors.append(f"{rec['mission_id']}: no successful model call recorded ({rec['intent_status']})")
            continue
        start = datetime.fromisoformat(call["at"]).astimezone(timezone.utc)
        start = datetime.fromisoformat(opik._iso(start).replace("Z", "+00:00"))
        end = start + timedelta(seconds=call["latency_s"])
        model, provider = call.get("response_model") or call["model"], call["provider"]
        scope = f"trace|planning-model-call|{experiment}|{rec['mission_id']}"
        trace_id = opik.deterministic_uuid7(destination["key"], scope, start)
        usage = bridge.native_usage(call)
        metadata = {
            "tfg_import": IMPORT_KIND, "tfg_data_kind": KIND, "tfg_rerun": False, "tfg_experiment_id": experiment,
            "tfg_case_id": rec["mission_id"], "tfg_model": {"provider": provider, "model": model},
            "tfg_latency": {"model_call_s": call["latency_s"], "basis": "recorded by the provider chain (wall clock)"},
            "tfg_tokens": call.get("usage"), "tfg_attempts": rec["attempts"], "tfg_fallback": call.get("fallback"),
            "tfg_intent_status": rec["intent_status"], "tfg_model_intent": rec["model_intent"],
            "tfg_result": {"status": rec["status"], "plans": rec["plans"]},
            "tfg_cost": "NOT_APPLICABLE_LOCAL_MODEL" if provider == "ollama-local" else "UNKNOWN",
            "tfg_sources": {"trace_file": f"{rec['mission_id']}/request.json", "trace_file_sha256": rec["request_ref"],
                            "prompt_sha256": call.get("prompt_sha256", "")[:16],
                            "response_sha256": call.get("response_sha256", "")[:16]}}
        tags = ["tfg-multiagent", "planning-model-call", "real-llm-call", f"experiment:{experiment}",
                f"model:{model}", f"provider:{provider}", f"status:{rec['status']}"]
        plan.traces.append(bridge._clean({
            "id": trace_id, "project_name": project, "name": f"planning_intent:{model}",
            "start_time": opik._iso(start), "end_time": opik._iso(end), "input": {"operator_text": rec["text"]},
            "output": {"model_intent": rec["model_intent"], "status": rec["status"]}, "metadata": metadata,
            "tags": tags}))
        plan.trace_kinds[trace_id] = KIND
        plan.id_scopes[trace_id] = scope
        s_scope = f"span|planning-model-call|{experiment}|{rec['mission_id']}|supervisor_intent"
        span_id = opik.deterministic_uuid7(destination["key"], s_scope, start)
        span = {"id": span_id, "trace_id": trace_id, "project_name": project, "type": "llm",
                "name": f"supervisor_intent:{model}", "start_time": opik._iso(start), "end_time": opik._iso(end),
                "input": {"operator_text": rec["text"]}, "output": {"model_intent": rec["model_intent"]},
                "model": model, "provider": provider,
                "metadata": {"tfg_execution": "REAL_LLM_CALL", "tfg_agent": "hermes_supervisor",
                             "tfg_purpose": call.get("purpose"), "tfg_http_status": call.get("http_status"),
                             "tfg_duration_s": call["latency_s"]},
                "tags": ["tfg-multiagent", "planning-model-call", "real-llm-call"]}
        if usage:
            span["usage"] = usage
        plan.spans.append(bridge._clean(span))
        plan.id_scopes[span_id] = s_scope
    return plan


def summary(plan) -> dict:
    """Per model: n, latency mean/min/max, distinct responses and plan sets (what the Opik charts will show)."""
    by = {}
    for t in plan.traces:
        m = t["metadata"]
        key = f"{m['tfg_model']['provider']}/{m['tfg_model']['model']}"
        g = by.setdefault(key, {"n": 0, "latency_s": [], "responses": set(), "plans": set(), "statuses": set()})
        g["n"] += 1
        g["latency_s"].append(m["tfg_latency"]["model_call_s"])
        g["responses"].add(m["tfg_sources"]["response_sha256"])
        g["plans"].add(json.dumps(m["tfg_result"]["plans"], sort_keys=True))
        g["statuses"].add(m["tfg_result"]["status"])
    return {k: {"n": g["n"], "latency_mean_s": round(sum(g["latency_s"]) / g["n"], 3),
                "latency_min_s": min(g["latency_s"]), "latency_max_s": max(g["latency_s"]),
                "distinct_responses": len(g["responses"]), "distinct_plan_sets": len(g["plans"]),
                "statuses": sorted(g["statuses"])} for k, g in by.items()}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("dry-run", "send"):
        p = sub.add_parser(name)
        p.add_argument("mission_dirs", nargs="+", type=Path)
        p.add_argument("--experiment", required=True, help="label shared by the runs being compared")
        p.add_argument("--out", type=Path, help="dry-run: write the exact request bodies and manifest here")
        if name == "send":
            p.add_argument("--i-authorize-send", action="store_true")
            p.add_argument("--record", type=Path, required=True, help="new send-record JSONL (must not exist)")
    args = parser.parse_args(argv)
    plan = build_plan(sorted(args.mission_dirs), experiment=args.experiment)
    findings = bridge.egress_findings(plan)
    head = {"destination": f"{bridge.WORKSPACE}/{bridge.PROJECT}", "traces": len(plan.traces),
            "spans": len(plan.spans), "egress_findings": findings, "plan_errors": plan.errors,
            "summary": summary(plan)}
    if args.command == "dry-run":
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps({**head, "status": "DRY_RUN_NOT_SENT",
                                            "bodies": {"traces": opik.batch_bodies("traces", plan.traces),
                                                       "spans": opik.batch_bodies("spans", plan.spans)}},
                                           indent=1, sort_keys=True, ensure_ascii=False) + "\n")
        print(json.dumps({**head, "status": "DRY_RUN_NOT_SENT"}, indent=1))
        return 0 if not findings and not plan.errors else 1
    if plan.errors:
        print(json.dumps(head, indent=1))
        return 1
    result = bridge.send_import(plan, authorized=args.i_authorize_send, record_path=args.record,
                                max_traces=len(plan.traces))
    print(json.dumps({"status": result["status"], "send_status": result["send_report"]["status"],
                      "http": result["send_report"].get("http_statuses_received"),
                      "trace_ids": [t["id"] for t in plan.traces]}, indent=1))
    return 0 if result["status"] == "HTTP_ACCEPTED_NOT_VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
