"""One end-to-end run -> Opik: one trace plus feedback scores, from the files the run left.

The trace is the one a SITL series repetition gets (model call, planning, approvals, SITL execution,
re-verification; see ``opik_sitl_series``), built for a single run named by its mission and execution ids.
On top of it the run gets Opik feedback scores, so runs can be compared and charted in Opik:

- ``verified``             1 when the independent re-verification passed, else 0;
- ``checks_passed``        fraction of re-verification checks that passed (0-1);
- ``arrival_margin_min_m`` smallest (tolerance - closest distance) over every waypoint of every vehicle;
- ``speed_margin_min_mps`` smallest (speed limit - maximum speed) over every leg of every vehicle;
- ``model_latency_s``      latency of the model call that interpreted the operator's request.

Scores are sent with ``PUT /v1/private/traces/feedback-scores`` (Opik REST API, ``FeedbackScoreBatch``), once,
only after the trace batch was accepted. ``dry-run`` sends nothing and is the default; ``send`` needs
``--i-authorize-send`` and keeps a ledger outside the repository, so a run is never sent twice.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import urllib.error
import urllib.request

from mission_control.tracing.export import opik
from mission_control.tracing.export import opik_bridge as bridge
from mission_control.tracing.export import opik_sitl_series as series

DEFAULT_PROJECT = "TFG-Execucions-SITL"
SERIES = "run"
SCORES_PATH = "/v1/private/traces/feedback-scores"
RUNS_HOME = Path.home() / "tfg-multivehicle-demo-runs"


def run_record(mission_id: str, execution_id: str, *, missions: Path, runs: Path, approvals: Path) -> dict:
    rep = series.repetition({"rep": execution_id, "mission_id": mission_id, "execution_id": execution_id},
                            missions=missions, runs=runs, approvals=approvals)
    rep["steps"] = {v: (x.get("result") or {}).get("steps", []) for v, x in
                    json.loads((rep["run_dir"] / "run.json").read_text())["vehicles"].items()}
    return rep


def scores(rep: dict) -> list[dict]:
    """(name, value, reason) of each feedback score; a score without data is left out, never invented."""
    verify = rep["verify"]
    steps = [(v, s) for v, ss in rep["steps"].items() for s in ss]
    arrival = [(round(s["tolerance_m"] - s["closest_m"], 3), v, s["step"]) for v, s in steps
               if "tolerance_m" in s and "closest_m" in s]
    speed = [(round(s["speed_limit_mps"] - s["max_speed_mps"], 3), v, s["step"]) for v, s in steps
             if "speed_limit_mps" in s and "max_speed_mps" in s]
    ok = sum(c["ok"] for c in verify["checks"])
    out = [("verified", 1.0 if verify["verified"] else 0.0, f"re-verification {verify['global']}"),
           ("checks_passed", round(ok / len(verify["checks"]), 4), f"{ok}/{len(verify['checks'])} checks")]
    if arrival:
        value, vehicle, step = min(arrival)
        out.append(("arrival_margin_min_m", value, f"{vehicle} step {step}"))
    if speed:
        value, vehicle, step = min(speed)
        out.append(("speed_margin_min_mps", value, f"{vehicle} step {step}"))
    call = (rep["model"] or {}).get("call")
    if call and call.get("latency_s") is not None:
        out.append(("model_latency_s", round(call["latency_s"], 3), call.get("response_model") or call["model"]))
    return out


def build(rep: dict, *, project: str = DEFAULT_PROJECT) -> tuple[opik.OpikPlan, dict]:
    """The trace plan and the FeedbackScoreBatch body for it."""
    plan = series.build_plan([rep], series=SERIES, project=project)
    for trace in plan.traces:
        trace["name"] = f"Execució {rep['execution_id']}"
        trace["metadata"]["tfg_approvals"] = sorted({a.get("source") for a in rep["approvals"].values()})
        trace["metadata"]["tfg_case_id"] = f"{rep['mission_id']}/{rep['execution_id']}"
        trace["tags"] = [t for t in trace["tags"] if t != f"series:{SERIES}"] + ["single-run"]
    body = {"scores": [{"id": t["id"], "project_name": project, "name": name, "value": value, "reason": reason,
                        "source": "sdk"} for t in plan.traces for name, value, reason in scores(rep)]}
    return plan, body


def put_transport(url, headers, body, timeout):
    """One PUT, no retry, no redirect, no proxy from the environment; returns the HTTP status only."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), opik._NoRedirect)
    request = urllib.request.Request(url, data=body, headers=headers, method="PUT")
    try:
        with opener.open(request, timeout=timeout) as response:  # noqa: S310 - fixed https endpoint
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def send_scores(body: dict, *, transport=put_transport, environ=None, config_path: Path = bridge.CONFIG_PATH,
                timeout: float = 30.0) -> dict:
    api_key = bridge._api_key(environ, config_path)
    if not api_key:
        raise opik.ExportError("no Opik credential: set OPIK_API_KEY or create ~/.opik.config")
    headers = {"authorization": api_key, "Comet-Workspace": bridge.WORKSPACE,
               "content-type": "application/json", "accept": "application/json"}
    try:
        status = transport(bridge.ENDPOINT + SCORES_PATH, headers, opik.body_bytes(body), timeout)
    except OSError as exc:
        return {"status": "UNCERTAIN", "error": type(exc).__name__}
    finally:
        api_key = headers = None
    return {"status": "HTTP_ACCEPTED" if 200 <= status < 300 else "REJECTED", "http": status}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("dry-run", "send"):
        p = sub.add_parser(name)
        p.add_argument("mission", help="mission id (SUP-...) or its folder")
        p.add_argument("execution_id", help="EXE-<12 hex>")
        p.add_argument("--project", default=DEFAULT_PROJECT)
        p.add_argument("--missions", type=Path, default=Path.home() / "tfg-supervisor-runs/out")
        p.add_argument("--runs", type=Path, default=RUNS_HOME / "runs")
        p.add_argument("--approvals", type=Path, default=RUNS_HOME / "missions")
        p.add_argument("--out", type=Path, help="dry-run: write the exact request bodies here")
        if name == "send":
            p.add_argument("--i-authorize-send", action="store_true")
            p.add_argument("--ledger", type=Path, default=RUNS_HOME / "opik" / "runs-ledger",
                           help="ledger folder (outside the repository)")
    args = parser.parse_args(argv)
    mission = Path(args.mission)
    missions, mission_id = (mission.parent, mission.name) if mission.is_dir() else (args.missions, args.mission)
    rep = run_record(mission_id, args.execution_id, missions=missions, runs=args.runs, approvals=args.approvals)
    plan, body = build(rep, project=args.project)
    findings = bridge.egress_findings(plan)
    head = {"destination": f"{bridge.WORKSPACE}/{args.project}", **series.summary(plan),
            "scores": {s["name"]: s["value"] for s in body["scores"]}, "egress_findings": findings,
            "plan_errors": plan.errors}
    if args.command == "dry-run":
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps({**head, "status": "DRY_RUN_NOT_SENT",
                                            "bodies": {"traces": opik.batch_bodies("traces", plan.traces),
                                                       "spans": opik.batch_bodies("spans", plan.spans),
                                                       "feedback_scores": body}},
                                           indent=1, sort_keys=True, ensure_ascii=False) + "\n")
        print(json.dumps({**head, "status": "DRY_RUN_NOT_SENT"}, indent=1, ensure_ascii=False))
        return 0 if not findings and not plan.errors else 1
    if plan.errors or findings:
        print(json.dumps(head, indent=1, ensure_ascii=False))
        return 1
    args.ledger.mkdir(parents=True, exist_ok=True)
    record = args.ledger / f"{args.execution_id}.send.jsonl"
    result = bridge.send_import(plan, authorized=args.i_authorize_send, record_path=record, root=args.ledger,
                                max_traces=1, project=args.project)
    scored = send_scores(body) if result["status"] == "HTTP_ACCEPTED_NOT_VERIFIED" else {"status": "NOT_SENT"}
    print(json.dumps({"status": result["status"], "scores": scored, "trace_id": plan.traces[0]["id"],
                      "project": f"{bridge.WORKSPACE}/{args.project}"}, indent=1))
    return 0 if result["status"] == "HTTP_ACCEPTED_NOT_VERIFIED" and scored["status"] == "HTTP_ACCEPTED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
