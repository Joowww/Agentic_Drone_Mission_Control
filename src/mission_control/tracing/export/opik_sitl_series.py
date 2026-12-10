"""A series of SITL repetitions -> Opik: one trace per repetition, from its files only.

Each trace covers one repetition of the integrated demo, end to end, as five steps:

1. the model call that interpreted the operator's request (one native LLM span: model, provider, tokens);
2. the supervisor's planning and validation (its own trace.jsonl, unchanged);
3. the three operator approvals (when, for which plan, and their statement);
4. the SITL execution (the coordinator's trace.jsonl, unchanged);
5. the independent re-verification (sitl_verify: global result and checks).

The input is a series table (TSV with ``rep``, ``mission_id`` and ``execution_id`` columns) plus the folders the
runs left: the supervisor's mission folder and the run folder. Nothing is re-run and nothing is inferred: a
repetition without its model call, run or verification is reported and left out.

Sending reuses opik_bridge (egress check, ledger that never resends, UUIDv7 window, single pass, GET verification)
with a project of its own and the ledger outside the repository. ``dry-run`` sends nothing.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from mission_control.tracing import trace as tracing
from mission_control.tracing.export import opik
from mission_control.tracing.export import opik_bridge as bridge
from mission_control.tracing.export.opik_model_calls import mission_record, _short

IMPORT_KIND = "SITL_REPETITION_RECORD"
KIND = "real_sitl_run_record"
DEFAULT_PROJECT = "TFG-Repeticions-SITL"
VEHICLES = ("drone_01", "drone_02", "rover_01")   # fallback when the mission manifest is not at hand


def _records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def read_series(table: Path) -> list[dict]:
    with open(table, newline="") as f:
        return [row for row in csv.DictReader(f, delimiter="\t") if row.get("execution_id", "-") not in ("", "-")]


def repetition(row: dict, *, missions: Path, runs: Path, approvals: Path) -> dict:
    """Everything one repetition left on disk, by its identifiers; raises if a required file is missing."""
    mid, exe = row["mission_id"], row["execution_id"]
    mission_dir = missions / mid
    run_name = f"{mid}__{exe}"
    run_dir = runs / run_name
    verify = json.loads((runs / f"{run_name}.verify.json").read_text())
    vehicles = [v["vehicle_id"] for v in json.loads((mission_dir / "manifest.json").read_text())["vehicles"]] \
        if (mission_dir / "manifest.json").is_file() else list(VEHICLES)
    approval_files = {v: approvals / run_name / "approvals" / f"{v}.approval.json" for v in vehicles}
    return {"rep": row["rep"], "mission_id": mid, "execution_id": exe, "mission_dir": mission_dir,
            "run_dir": run_dir, "run_name": run_name, "verify": verify,
            "vehicles": {v: x.get("status") for v, x in json.loads((run_dir / "run.json").read_text())["vehicles"].items()},
            "model": mission_record(mission_dir),
            "planning": _records(mission_dir / "trace" / "trace.jsonl"),
            "execution": _records(run_dir / "observability" / "trace.jsonl"),
            "approvals": {v: json.loads(p.read_text()) for v, p in approval_files.items()},
            "run_ref": _short((run_dir / "observability" / "trace.jsonl").read_bytes())}


def _adopt(plan: opik.OpikPlan, sub: opik.OpikPlan, *, trace_id: str, parent: str, base: str) -> None:
    """Move a sub-plan's spans into the repetition trace; its own top-level spans hang from ``parent``.

    Each span gets a new id derived from this series' destination and a ``span|`` scope (the sub-plan's
    own scopes are not span scopes), and parent links are remapped to the new ids."""
    key = plan.destination["key"]
    trace_ids = {t["id"] for t in sub.traces}
    new_ids = {}
    for span in sub.spans:
        scope = f"{base}|{sub.id_scopes[span['id']]}"
        start = datetime.fromisoformat(span["start_time"].replace("Z", "+00:00"))
        new_ids[span["id"]] = opik.deterministic_uuid7(key, scope, start)
        plan.id_scopes[new_ids[span["id"]]] = scope
    for span in sub.spans:
        old_parent = span.get("parent_span_id")
        span = dict(span, id=new_ids[span["id"]], trace_id=trace_id,
                    parent_span_id=new_ids.get(old_parent, parent) if old_parent not in trace_ids else parent)
        plan.spans.append(span)


def build_plan(reps: list[dict], *, series: str, project: str = DEFAULT_PROJECT,
               workspace: str = bridge.WORKSPACE) -> opik.OpikPlan:
    destination = opik.make_destination(project, workspace)
    plan = opik.OpikPlan(destination=destination)
    key = destination["key"]

    def span(scope, name, start, end, *, trace_id, parent=None, kind="general", **fields):
        sid = opik.deterministic_uuid7(key, scope, start)
        plan.id_scopes[sid] = scope
        body = {"id": sid, "trace_id": trace_id, "project_name": project, "type": kind, "name": name,
                "start_time": opik._iso(start), "end_time": opik._iso(end), **fields}
        if parent:
            body["parent_span_id"] = parent
        plan.spans.append(bridge._clean(body))
        return sid

    for rep in reps:
        call = rep["model"]["call"]
        if call is None:
            plan.errors.append(f"repetition {rep['rep']}: no successful model call recorded")
            continue
        planning = tracing.opik_plan(rep["planning"], project, workspace=workspace, native_fields=True)
        execution = tracing.opik_plan(rep["execution"], project, workspace=workspace)
        if planning.errors or execution.errors:
            plan.errors.append(f"repetition {rep['rep']}: {planning.errors + execution.errors}")
            continue
        m_start = _at(call["at"])
        m_end = m_start + timedelta(seconds=call["latency_s"])
        p_start, p_end = _at(planning.traces[0]["start_time"]), _at(planning.traces[0]["end_time"])
        e_start, e_end = _at(execution.traces[0]["start_time"]), _at(execution.traces[0]["end_time"])
        approved = sorted(_at(a["approved_at_utc"]) for a in rep["approvals"].values())
        verify = rep["verify"]
        checks_ok = sum(c["ok"] for c in verify["checks"])
        scope = f"trace|sitl-series|{series}|{rep['rep']}|{rep['execution_id']}"
        start = min(m_start, p_start)
        tid = opik.deterministic_uuid7(key, scope, start)
        plan.id_scopes[tid] = scope
        model, provider = call.get("response_model") or call["model"], call["provider"]
        output = {"result": verify["global"], "verified": verify["verified"], "vehicles": rep["vehicles"],
                  "checks": f"{checks_ok}/{len(verify['checks'])}",
                  "failed_checks": [c["check"] for c in verify["checks"] if not c["ok"]]}
        plan.traces.append(bridge._clean({
            "id": tid, "project_name": project, "name": f"Repetició {rep['rep']}",
            "start_time": opik._iso(start), "end_time": opik._iso(e_end),
            "input": {"operator_text": rep["model"]["text"]}, "output": output,
            "metadata": {"tfg_import": IMPORT_KIND, "tfg_data_kind": KIND, "tfg_series": series,
                         "tfg_case_id": f"{series}/{rep['rep']}", "tfg_mission_id": rep["mission_id"],
                         "tfg_execution_id": rep["execution_id"], "tfg_backend": "ARDUPILOT_SITL",
                         "tfg_model": {"provider": provider, "model": model},
                         "tfg_approvals": "DELEGATED_BY_OPERATOR_FOR_THE_SERIES",
                         "tfg_cost": "NOT_APPLICABLE_LOCAL_MODEL" if provider == "ollama-local" else "UNKNOWN",
                         "tfg_sources": {"trace_file": f"{rep['run_name']}/observability/trace.jsonl",
                                         "trace_file_sha256": rep["run_ref"],
                                         "mission_request_sha256": rep["model"]["request_ref"]}},
            "tags": ["tfg", "sitl-series", f"series:{series}", f"model:{model}", f"result:{verify['global']}",
                     "verified" if verify["verified"] else "not-verified"]}))
        plan.trace_kinds[tid] = KIND
        base = f"span|sitl-series|{series}|{rep['rep']}|{rep['execution_id']}"
        usage = bridge.native_usage(call)
        span(f"{base}|model", f"1. Model: {model}", m_start, m_end, trace_id=tid, kind="llm",
             input={"operator_text": rep["model"]["text"]}, output={"model_intent": rep["model"]["model_intent"]},
             model=model, provider=provider, **({"usage": usage} if usage else {}),
             metadata={"tfg_latency_s": call["latency_s"], "tfg_attempts": rep["model"]["attempts"]})
        g_plan = span(f"{base}|planning", "2. Planificació i validació", p_start, p_end, trace_id=tid,
                      output={"status": rep["model"]["status"], "plans": rep["model"]["plans"]})
        _adopt(plan, planning, trace_id=tid, parent=g_plan, base=f"{base}|planning")
        span(f"{base}|approvals", "3. Aprovacions de l'operador", approved[0], approved[-1], trace_id=tid,
             output={v: {"plan_sha256": a["plan_sha256"][:16], "approved_at": a["approved_at_utc"],
                         "source": a["source"], "statement": a["statement"]} for v, a in rep["approvals"].items()})
        g_exec = span(f"{base}|execution", "4. Execució a ArduPilot SITL", e_start, e_end, trace_id=tid,
                      output={"result": verify["global"], "vehicles": rep["vehicles"]})
        _adopt(plan, execution, trace_id=tid, parent=g_exec, base=f"{base}|execution")
        span(f"{base}|verify", "5. Reverificació independent", e_end, e_end, trace_id=tid,
             output={"verified": verify["verified"], "checks": f"{checks_ok}/{len(verify['checks'])}",
                     "failed_checks": output["failed_checks"]})
    return plan


def summary(plan: opik.OpikPlan) -> dict:
    return {"traces": len(plan.traces), "spans": len(plan.spans),
            "results": [t["output"]["result"] + " " + t["output"]["checks"] for t in plan.traces]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("dry-run", "send"):
        p = sub.add_parser(name)
        p.add_argument("series_table", type=Path, help="TSV with rep, mission_id and execution_id")
        p.add_argument("--series", required=True, help="name of the series (shared by its traces)")
        p.add_argument("--project", default=DEFAULT_PROJECT)
        p.add_argument("--missions", type=Path, default=Path.home() / "tfg-supervisor-runs/out")
        p.add_argument("--runs", type=Path, default=Path.home() / "tfg-multivehicle-demo-runs/runs")
        p.add_argument("--approvals", type=Path, default=Path.home() / "tfg-multivehicle-demo-runs/missions")
        p.add_argument("--out", type=Path, help="dry-run: write the exact request bodies here")
        if name == "send":
            p.add_argument("--i-authorize-send", action="store_true")
            p.add_argument("--ledger", type=Path, required=True, help="ledger folder (outside the repository)")
            p.add_argument("--record", type=Path, required=True, help="new send-record JSONL (must not exist)")
    v = sub.add_parser("verify")
    v.add_argument("--project", default=DEFAULT_PROJECT)
    v.add_argument("--ledger", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "verify":
        ledger = bridge.load_ledger(args.ledger)
        results = {tid: bridge.verify_trace(tid, root=args.ledger, project=args.project) for tid in ledger["traces"]}
        print(json.dumps({tid: {"verified": r["verified"], "link": r["link"]} for tid, r in results.items()}, indent=1))
        return 0 if all(r["verified"] for r in results.values()) else 1
    reps = [repetition(row, missions=args.missions, runs=args.runs, approvals=args.approvals)
            for row in read_series(args.series_table)]
    plan = build_plan(reps, series=args.series, project=args.project)
    findings = bridge.egress_findings(plan)
    head = {"destination": f"{bridge.WORKSPACE}/{args.project}", **summary(plan), "egress_findings": findings,
            "plan_errors": plan.errors}
    if args.command == "dry-run":
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps({**head, "status": "DRY_RUN_NOT_SENT",
                                            "bodies": {"traces": opik.batch_bodies("traces", plan.traces),
                                                       "spans": opik.batch_bodies("spans", plan.spans)}},
                                           indent=1, sort_keys=True, ensure_ascii=False) + "\n")
        print(json.dumps({**head, "status": "DRY_RUN_NOT_SENT"}, indent=1, ensure_ascii=False))
        return 0 if not findings and not plan.errors else 1
    if plan.errors or findings:
        print(json.dumps(head, indent=1, ensure_ascii=False))
        return 1
    result = bridge.send_import(plan, authorized=args.i_authorize_send, record_path=args.record, root=args.ledger,
                                max_traces=len(plan.traces), project=args.project)
    print(json.dumps({"status": result["status"], "send_status": result["send_report"]["status"],
                      "http": result["send_report"].get("http_statuses_received"),
                      "trace_ids": [t["id"] for t in plan.traces]}, indent=1))
    return 0 if result["status"] == "HTTP_ACCEPTED_NOT_VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
