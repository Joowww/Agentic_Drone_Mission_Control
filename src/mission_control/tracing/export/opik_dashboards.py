"""Opik dashboards for the TFG projects, and the feedback scores those dashboards plot.

Dashboards are written through the Opik REST API (``POST /v1/private/dashboards``) with the widget configuration
the Opik web app itself uses (dashboard config version 4: sections, widgets, a 6-column layout). Every widget reads
data that is already in Opik; nothing here invents a value.

Scores that Opik does not compute by itself are added to traces and spans that are already there:
- SITL series traces: verified, checks_passed, arrival and speed margins, model latency, read from the run files
  (the same scores as ``opik_run``);
- model-comparison LLM spans: tokens_per_second and ms_per_output_token, from the span's own usage and duration;
- model-comparison traces and their model call: planned, same_plans_as_reference, attempts, from the trace's
  own metadata.

``dry-run`` writes the exact request bodies and sends nothing. ``create`` and ``scores`` need ``--i-authorize-send``.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

from mission_control.tracing.export import opik
from mission_control.tracing.export import opik_bridge as bridge
from mission_control.tracing.export import opik_run
from mission_control.tracing.export import opik_sitl_series as series

VERSION = 4                      # dashboard config version of the Opik web app
SERIES = "TFG-Repeticions-SITL"
BENCH = "tfg-multiagent-benchmarks"
RUNS = opik_run.DEFAULT_PROJECT
REFERENCE_PLANS = {"drone_1.plan": "sha256:44210be1876e0394", "drone_2.plan": "sha256:5c605392f294404b",
                   "rover.plan": "sha256:89415a0e1caceca9"}   # the plans of the integrated demo (EXE-6a1dc260ad12)
MODEL = {"field": "model"}
NAME = {"field": "name"}


def chart(title, project, metric, *, chart_type="line", breakdown=None, **config):
    return {"title": title, "type": "project_metrics", "project": project,
            "config": {"metricType": metric, "chartType": chart_type, **({"breakdown": breakdown} if breakdown else {}),
                       **config}}


def card(title, project, metric, source="traces"):
    return {"title": title, "type": "project_stats_card", "project": project,
            "config": {"source": source, "metric": metric, "traceFilters": []}}


def text(content):
    return {"title": "", "type": "text_markdown", "config": {"content": content}}


def p(*names):
    return {"durationMetrics": list(names)}


def tokens(*names):
    return {"usageMetrics": list(names)}


def scores(*names):
    return {"feedbackScores": list(names)}


DASHBOARDS = [
    ("TFG · Visió general", "Totes les dades del TFG a Opik d'un cop d'ull.", [
        ("Resum", [
            text("Traces de les execucions SITL, de la comparació de models i de l'agent Hermes. Ajusta el rang de "
                 "dates a dalt (les dades són de novembre i desembre de 2026)."),
            card("Execucions SITL", SERIES, "trace_count"), card("Crides comparades", BENCH, "trace_count"),
            card("Errors (models)", BENCH, "error_count"), card("Latència p50 (models)", BENCH, "duration.p50"),
            card("Latència p99 (models)", BENCH, "duration.p99"), card("Durada p50 (SITL)", SERIES, "duration.p50")]),
        ("Volum i durada", [
            chart("Traces per dia (models)", BENCH, "TRACE_COUNT", chart_type="bar"),
            chart("Traces per dia (SITL)", SERIES, "TRACE_COUNT", chart_type="bar"),
            chart("Durada de les traces (models)", BENCH, "DURATION", **p("p50", "p90", "p99")),
            chart("Durada de les traces (SITL)", SERIES, "DURATION", **p("p50", "p90", "p99"))])]),
    ("Models · Latència", "Quant triga cada model a interpretar la petició de l'operador.", [
        ("Per model", [
            chart("Latència p50 per model", BENCH, "SPAN_DURATION", chart_type="bar", breakdown=MODEL, **p("p50")),
            chart("Latència p90 per model", BENCH, "SPAN_DURATION", chart_type="bar", breakdown=MODEL, **p("p90")),
            chart("Latència p99 per model", BENCH, "SPAN_DURATION", chart_type="bar", breakdown=MODEL, **p("p99")),
            chart("Latència al llarg del temps", BENCH, "SPAN_DURATION", breakdown=MODEL, **p("p50"))])]),
    ("Models · Tokens", "Tokens d'entrada i de sortida de cada model.", [
        ("Per model", [
            chart("Tokens d'entrada", BENCH, "SPAN_TOKEN_USAGE", chart_type="bar", breakdown=MODEL,
                  **tokens("prompt_tokens")),
            chart("Tokens de sortida", BENCH, "SPAN_TOKEN_USAGE", chart_type="bar", breakdown=MODEL,
                  **tokens("completion_tokens")),
            chart("Tokens totals", BENCH, "SPAN_TOKEN_USAGE", chart_type="bar", breakdown=MODEL,
                  **tokens("total_tokens")),
            chart("Tokens al llarg del temps", BENCH, "TOKEN_USAGE", **tokens("prompt_tokens", "completion_tokens"))])]),
    ("Models · Eficiència", "Velocitat de generació de cada model, a partir dels seus tokens i la seva durada.", [
        ("Velocitat", [
            chart("Tokens de sortida per segon", BENCH, "SPAN_FEEDBACK_SCORES", chart_type="bar", breakdown=MODEL,
                  **scores("tokens_per_second")),
            chart("Mil·lisegons per token de sortida", BENCH, "SPAN_FEEDBACK_SCORES", chart_type="bar",
                  breakdown=MODEL, **scores("ms_per_output_token")),
            chart("Tokens per segon al llarg del temps", BENCH, "SPAN_FEEDBACK_SCORES", breakdown=MODEL,
                  **scores("tokens_per_second"))])]),
    ("Models · Qualitat", "Si cada model planifica, si dona els mateixos plans i quantes crides fa.", [
        ("Resultat", [
            chart("Planifica la missió (1 = sí)", BENCH, "SPAN_FEEDBACK_SCORES", chart_type="bar", breakdown=MODEL,
                  **scores("planned")),
            chart("Mateixos plans que la referència (1 = sí)", BENCH, "SPAN_FEEDBACK_SCORES", chart_type="bar",
                  breakdown=MODEL, **scores("same_plans_as_reference")),
            chart("Intents per petició", BENCH, "SPAN_FEEDBACK_SCORES", chart_type="bar", breakdown=MODEL,
                  **scores("attempts")),
            chart("Crides per model", BENCH, "SPAN_COUNT", chart_type="bar", breakdown=MODEL)])]),
    ("SITL · Resultats de les execucions", "Verificació, comprovacions i marges de cada execució a ArduPilot SITL.", [
        ("Verificació", [
            chart("Verificada (1 = sí)", SERIES, "FEEDBACK_SCORES", chart_type="bar", **scores("verified")),
            chart("Comprovacions superades (fracció)", SERIES, "FEEDBACK_SCORES", chart_type="bar",
                  **scores("checks_passed"))]),
        ("Marges", [
            chart("Marge mínim d'arribada (m)", SERIES, "FEEDBACK_SCORES", **scores("arrival_margin_min_m")),
            chart("Marge mínim de velocitat (m/s)", SERIES, "FEEDBACK_SCORES", **scores("speed_margin_min_mps")),
            chart("Latència del model dins la missió (s)", SERIES, "FEEDBACK_SCORES", **scores("model_latency_s"))])]),
    ("SITL · Durada i etapes", "Quant dura cada execució i cada etapa: model, planificació, aprovacions, vol.", [
        ("Durada", [
            card("Execucions", SERIES, "trace_count"), card("Durada p50", SERIES, "duration.p50"),
            card("Durada p99", SERIES, "duration.p99"),
            chart("Durada de l'execució completa", SERIES, "DURATION", **p("p50", "p90", "p99")),
            chart("Durada p90 per etapa", SERIES, "SPAN_DURATION", chart_type="bar", breakdown=NAME, **p("p90")),
            chart("Tokens del model en cada execució", SERIES, "SPAN_TOKEN_USAGE", chart_type="bar",
                  breakdown=MODEL, **tokens("prompt_tokens", "completion_tokens"))])]),
    ("Execucions individuals", "Cada vol enviat amb --opik: verificació, marges i latència.", [
        ("Resultats", [
            chart("Verificada i comprovacions", RUNS, "FEEDBACK_SCORES", chart_type="bar",
                  **scores("verified", "checks_passed")),
            chart("Marges mínims", RUNS, "FEEDBACK_SCORES", **scores("arrival_margin_min_m", "speed_margin_min_mps")),
            chart("Latència del model (s)", RUNS, "FEEDBACK_SCORES", **scores("model_latency_s")),
            chart("Durada de l'execució", RUNS, "DURATION", **p("p50", "p90"))])]),
]


def _layout(widgets):
    """6-column grid: text spans the row, cards are 1 wide, charts 3 wide (two per row)."""
    layout, x, y, row_h = [], 0, 0, 0
    for w in widgets:
        width, height = (6, 2) if w["type"] == "text_markdown" else (1, 2) if w["type"] == "project_stats_card" else (3, 4)
        if x + width > 6:
            x, y, row_h = 0, y + row_h, 0
        layout.append({"i": w["id"], "x": x, "y": y, "w": width, "h": height})
        x, row_h = x + width, max(row_h, height)
    return layout


def build(project_ids: dict, now_ms: int | None = None) -> list[dict]:
    """Dashboard_Write bodies. A dashboard whose projects are not in Opik yet is left out (listed by ``missing``)."""
    bodies = []
    for name, description, sections in DASHBOARDS:
        needed = {w["project"] for _, ws in sections for w in ws if "project" in w}
        if not needed <= set(project_ids):
            continue
        out = []
        for s, (title, widgets) in enumerate(sections, 1):
            ws = []
            for n, w in enumerate(widgets, 1):
                config = dict(w["config"])
                if "project" in w:
                    config["projectId"] = project_ids[w["project"]]
                ws.append({"id": f"s{s}-w{n}", "title": w["title"], "type": w["type"], "config": config})
            out.append({"id": f"s{s}", "title": title, "widgets": ws, "layout": _layout(ws)})
        bodies.append({"name": name, "description": description,
                       "config": {"version": VERSION, "sections": out,
                                  "lastModified": now_ms if now_ms is not None else int(time.time() * 1000)}})
    return bodies


def missing(project_ids: dict) -> list[str]:
    return [name for name, _, sections in DASHBOARDS
            if not {w["project"] for _, ws in sections for w in ws if "project" in w} <= set(project_ids)]


# ---- scores for data already in Opik ----

def benchmark_scores(traces: list[dict], spans: list[dict]) -> tuple[list[dict], list[dict]]:
    """(trace scores, span scores) for the model comparison, from the traces' and spans' own fields."""
    trace_scores, span_scores = [], []
    for t in traces:
        md = t.get("metadata") or {}
        if md.get("tfg_intent_status") is None:
            continue
        result = md.get("tfg_result") or {}
        planned = str(result.get("status", "")).startswith("PLANNED")
        trace_scores += [
            {"id": t["id"], "name": "planned", "value": 1.0 if planned else 0.0, "reason": str(result.get("status"))},
            {"id": t["id"], "name": "same_plans_as_reference",
             "value": 1.0 if result.get("plans") == REFERENCE_PLANS else 0.0, "reason": "plan hashes"},
            {"id": t["id"], "name": "attempts", "value": float(md.get("tfg_attempts") or 0), "reason": "provider chain"}]
    llm_span = {s["trace_id"]: s["id"] for s in spans if s.get("type") == "llm" and s.get("trace_id")}
    # the same three scores on the trace's model call, so the dashboards can split them by model
    span_scores += [{**score, "id": llm_span[t["id"]]} for t in traces for score in trace_scores
                    if score["id"] == t["id"] and t["id"] in llm_span]
    for s in spans:
        usage, duration_ms = s.get("usage") or {}, s.get("duration")
        out = usage.get("completion_tokens")
        if s.get("type") != "llm" or not out or not duration_ms:
            continue
        span_scores += [
            {"id": s["id"], "name": "tokens_per_second", "value": round(out / (duration_ms / 1000), 3),
             "reason": f"{out} output tokens in {duration_ms:.0f} ms"},
            {"id": s["id"], "name": "ms_per_output_token", "value": round(duration_ms / out, 3),
             "reason": f"{duration_ms:.0f} ms / {out} output tokens"}]
    return trace_scores, span_scores


def series_scores(table: Path, ledger: Path, *, missions: Path, runs: Path, approvals: Path) -> list[dict]:
    """The opik_run scores of every series repetition, bound to the trace id the ledger recorded for it."""
    by_case = {e["case_id"]: tid for tid, e in json.loads((ledger / "ledger.json").read_text())["traces"].items()
               if e.get("status") == "VERIFIED_PRESENT"}
    out = []
    for row in series.read_series(table):
        case = next((c for c in by_case if c.endswith("/" + row["rep"])), None)
        if case is None:
            continue
        rep = opik_run.run_record(row["mission_id"], row["execution_id"], missions=missions, runs=runs,
                                  approvals=approvals)
        out += [{"id": by_case[case], "name": n, "value": v, "reason": r} for n, v, r in opik_run.scores(rep)]
    return out


# ---- transport ----

def _headers():
    key = bridge._api_key()
    if not key:
        raise opik.ExportError("no Opik credential: set OPIK_API_KEY or create ~/.opik.config")
    return {"authorization": key, "Comet-Workspace": bridge.WORKSPACE, "content-type": "application/json",
            "accept": "application/json"}


def _call(method, path, body=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), opik._NoRedirect)
    data = None if body is None else opik.body_bytes(body)
    request = urllib.request.Request(bridge.ENDPOINT + path, data=data, headers=_headers(), method=method)
    try:
        with opener.open(request, timeout=60) as response:  # noqa: S310 - fixed https endpoint
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        return exc.code, None


def _get_all(path):
    items, page = [], 1
    while True:
        status, data = _call("GET", f"{path}{'&' if '?' in path else '?'}page={page}&size=100")
        if status != 200:
            raise opik.ExportError(f"GET {path}: HTTP {status}")
        items += data["content"]
        if len(items) >= data.get("total", 0) or not data["content"]:
            return items
        page += 1


def project_ids() -> dict:
    return {p["name"]: p["id"] for p in _get_all("/v1/private/projects")}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("dry-run", "create", "scores"):
        c = sub.add_parser(name)
        c.add_argument("--out", type=Path, help="write the exact request bodies here")
        if name != "dry-run":
            c.add_argument("--i-authorize-send", action="store_true")
    args = parser.parse_args(argv)
    home = Path.home() / "tfg-multivehicle-demo-runs"
    ids = project_ids()
    dashboards = build(ids)
    q = urllib.parse.quote
    traces = _get_all(f"/v1/private/traces?project_name={q(BENCH)}")
    spans = _get_all(f"/v1/private/spans?project_name={q(BENCH)}")
    bench_traces, bench_spans = benchmark_scores(traces, spans)
    sitl = series_scores(home / "series" / "series.tsv", home / "opik" / "ledger",
                         missions=Path.home() / "tfg-supervisor-runs/out", runs=home / "runs",
                         approvals=home / "missions")
    for s in bench_traces + bench_spans:
        s.update(project_name=BENCH, source="sdk")
    for s in sitl:
        s.update(project_name=SERIES, source="sdk")
    plan = {"dashboards": dashboards, "dashboards_left_out": missing(ids),
            "trace_scores": {"scores": bench_traces + sitl}, "span_scores": {"scores": bench_spans}}
    summary = {"dashboards": [d["name"] for d in dashboards], "left_out_until_their_project_exists": missing(ids),
               "widgets": sum(len(s["widgets"]) for d in dashboards for s in d["config"]["sections"]),
               "trace_scores": len(bench_traces) + len(sitl), "span_scores": len(bench_spans)}
    if args.out:
        args.out.write_text(json.dumps(plan, indent=1, ensure_ascii=False) + "\n")
    if args.command == "dry-run":
        print(json.dumps({**summary, "status": "DRY_RUN_NOT_SENT"}, indent=1, ensure_ascii=False))
        return 0
    if not args.i_authorize_send:
        raise opik.ExportError("sending needs explicit authorization (--i-authorize-send)")
    if args.command == "scores":
        results = {k: _call("PUT", path, plan[k])[0] for k, path in
                   (("trace_scores", "/v1/private/traces/feedback-scores"),
                    ("span_scores", "/v1/private/spans/feedback-scores")) if plan[k]["scores"]}
        print(json.dumps({"http": results}, indent=1))
        return 0 if all(200 <= s < 300 for s in results.values()) else 1
    existing = {d["name"]: d["id"] for d in _get_all("/v1/private/dashboards")}
    written = {}
    for body in dashboards:
        if body["name"] in existing:
            written[body["name"]] = _call("PATCH", f"/v1/private/dashboards/{existing[body['name']]}", body)[0]
        else:
            written[body["name"]] = _call("POST", "/v1/private/dashboards", body)[0]
    print(json.dumps({"written": written}, indent=1, ensure_ascii=False))
    return 0 if all(200 <= v < 300 for v in written.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
