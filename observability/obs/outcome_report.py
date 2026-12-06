"""Consolidated OTel/Opik outcome report over offline demo runs (local files only; nothing is sent).

    python -B -m observability.obs.outcome_report --run <demo out dir> [--run <chain out dir>] --out <new dir>

Every case is put in ONE outcome class by fixed rules over its own exported events (first rule that applies):
  FAILED     a component failed: an ERROR event (e.g. an agent timeout); a deterministic fallback may still have
             produced a proposal, which then awaits human authorization (recorded as ``fallback_pending``)
  COMPLETED  the offline executor DOUBLE ran and its inferred result is OK (synthetic; never an accredited result)
  REJECTED   a gate, validator, the interpreter or the ledger refused: any REJECTED planning/decision/result event
             (also an intermediate one), or a foreign/late event refused by the ledger
  ACCEPTED   planned and pending human authorization, nothing executed
  INCONCLUSIVE none of the above
Metrics per class come only from the recorded artifacts (events.jsonl, otlp_traces.json, opik_evaluation.json);
nothing is estimated. Latency is the host perf_counter of this process (offline code), not a vehicle time.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import mean

CLASSES = ("ACCEPTED", "REJECTED", "FAILED", "COMPLETED", "INCONCLUSIVE")


def classify(events: list[dict], detail: dict) -> str:
    if any(e["category"] == "ERROR" or e["status"] == "ERROR" for e in events):
        return "FAILED"
    executed = any(e["category"] == "EXECUTION" and e["status"] == "OK" for e in events)
    result_ok = any(e["category"] == "RESULT_INFERRED" and e["status"] == "OK" for e in events)
    if executed and result_ok:
        return "COMPLETED"
    refused_extra = detail.get("foreign_admission") not in (None, "ACCEPTED") or \
        detail.get("late_admission") not in (None, "ACCEPTED")
    if refused_extra or any(e["status"] == "REJECTED" and e["category"] in ("PLANNING", "DECISION", "RESULT_INFERRED")
                            for e in events):
        return "REJECTED"
    if any(e["category"] == "RESULT_INFERRED" and e["status"] == "OK" for e in events):
        return "ACCEPTED"
    return "INCONCLUSIVE"


def _case(run: Path, r: dict) -> dict:
    d = run / r["case"]
    events = [json.loads(line) for line in (d / "events.jsonl").read_text().splitlines() if line.strip()]
    otlp = json.loads((d / "otlp_traces.json").read_text())
    spans = [s for rs in otlp["resourceSpans"] for ss in rs["scopeSpans"] for s in ss["spans"]]
    opik = json.loads((d / "opik_evaluation.json").read_text())
    detail = r.get("observed_detail") or {}
    cls = classify(events, detail)
    return {"run": run.name, "case": r["case"], "class": cls, "expected": r["expected"], "observed": r["observed"],
            "pass": r["pass"], "events": len(events),
            "by_category": dict(Counter(e["category"] for e in events)),
            "error_events": sum(e["category"] == "ERROR" for e in events),
            "domains": sorted({e["provenance"]["data_domain"] for e in events}),
            "otel_spans": len(spans), "otel_error_spans": sum((s.get("status") or {}).get("code") == 2 for s in spans),
            "opik_scores": opik["scores"], "opik_send_gate": opik["send_gate"],
            "fallback_pending": cls == "FAILED" and detail.get("final_status") == "PROPOSED_PENDING_AUTHORIZATION",
            "authorization_granted": detail.get("authorization_granted"),
            "foreign_admission": detail.get("foreign_admission"), "late_admission": detail.get("late_admission")}


def build(runs: list[Path]) -> dict:
    cases = []
    for run in runs:
        summary = json.loads((run / "summary.json").read_text())
        cases += [_case(run, r) for r in summary["results"]]
    groups = defaultdict(list)
    for c in cases:
        groups[c["class"]].append(c)
    per_class = {}
    for cls in CLASSES:
        g = groups.get(cls, [])
        if not g:
            per_class[cls] = {"cases": 0}
            continue
        score_names = sorted({k for c in g for k in c["opik_scores"]})
        per_class[cls] = {
            "cases": len(g), "case_ids": [c["case"] for c in g],
            "expectation_met": sum(c["pass"] for c in g),
            "events_mean": round(mean(c["events"] for c in g), 1),
            "otel_spans_mean": round(mean(c["otel_spans"] for c in g), 1),
            "otel_error_spans": sum(c["otel_error_spans"] for c in g),
            "fallback_pending": sum(c["fallback_pending"] for c in g),
            "authorization_granted": sum(c["authorization_granted"] is True for c in g),
            "opik_scores_mean": {k: round(mean(c["opik_scores"][k] for c in g if k in c["opik_scores"]), 6)
                                 for k in score_names},
            "opik_send_gate": dict(Counter(json.dumps(c["opik_send_gate"], sort_keys=True)[:120] for c in g)),
        }
    return {"schema": "tfg.obs.outcome-report/1", "runs": [str(r) for r in runs], "cases": cases,
            "per_class": per_class, "total": len(cases), "expectations_met": sum(c["pass"] for c in cases),
            "nothing_sent": True,
            "notes": ["COMPLETED means the offline kinematic DOUBLE completed: no flight, no drive, no vehicle",
                      "latency_measured_s is host perf_counter of offline code, not a vehicle or LLM service time",
                      "LLM calls are the TFG's test doubles; no real model was called"]}


ID_KEYS = {"id", "trace_id", "parent_span_id", "experiment_id", "dataset_item_id"}


def _strip_ids(value):
    if isinstance(value, dict):
        return {k: _strip_ids(v) for k, v in value.items() if k not in ID_KEYS}
    if isinstance(value, list):
        return [_strip_ids(v) for v in value]
    return value


def opik_send_preparation(runs: list[Path]) -> dict:
    """What a FUTURE Opik send of these runs would contain, for a separate, explicit authorization. Nothing is sent.
    Content hashes exclude the UUIDv7 ids (they are anchored to the run time and Opik only accepts recent ones, so
    they are regenerated at send time; see the OP-1 rejection), like the OP-1b two-step authorization."""
    import hashlib
    kinds = ("traces", "spans", "feedback_scores", "dataset_items", "experiment_items")
    content, counts, gates = {k: [] for k in kinds}, Counter(), Counter()
    for run in runs:
        for r in json.loads((run / "summary.json").read_text())["results"]:
            ev = json.loads((run / r["case"] / "opik_evaluation.json").read_text())
            gates[ev["send_gate"]] += 1
            for k in kinds:
                body = ev["bodies"].get(k)
                if body is None:
                    continue
                content[k].append({"case": r["case"], "body": _strip_ids(body)})
                items = body if isinstance(body, list) else [body]
                for item in items:
                    for key in ("traces", "spans", "scores", "items", "experiment_items"):
                        if isinstance(item, dict) and isinstance(item.get(key), list):
                            counts[k] += len(item[key])
    hashes = {k: hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
              for k, v in content.items()}
    return {"status": "PREPARED_NOT_SENT", "content_sha256_without_ids": hashes, "item_counts": dict(counts),
            "send_gate": dict(gates),
            "requires": ["explicit authorization naming these content hashes (step 1); they pin THIS evidence run "
                         "(timestamps included): a re-run produces other hashes and needs its own authorization",
                         "allow_synthetic=True: every trace is SYNTHETIC_FIXTURE or offline code with test-double LLMs",
                         "destination (workspace, project) and credential outside the repository",
                         "ids regenerated at send time and their batch sha256 authorized again (step 2), no retries",
                         "individual read-back verification after the send"],
            "sender": "mission_control.tracing.export.opik.send (existing; gate check_export_allowed)"}


def markdown(report: dict) -> str:
    lines = ["# Outcome report (offline; nothing sent)", "",
             f"{report['total']} cases, {report['expectations_met']} met the expectation fixed before running.", "",
             "| Class | Cases | Expectation met | Events (mean) | OTel spans (mean) | OTel ERROR spans | "
             "Fallback pending authorization | Authorization granted | decision_correct | latency_measured_s (mean) |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for cls in CLASSES:
        p = report["per_class"][cls]
        if not p["cases"]:
            lines.append(f"| {cls} | 0 | | | | | | | | |")
            continue
        s = p["opik_scores_mean"]
        lines.append(f"| {cls} | {p['cases']} | {p['expectation_met']} | {p['events_mean']} | {p['otel_spans_mean']} | "
                     f"{p['otel_error_spans']} | {p['fallback_pending']} | {p['authorization_granted']} | "
                     f"{s.get('decision_correct', '')} | {s.get('latency_measured_s', '')} |")
    lines += ["", "| Case | Class | Expected | Observed | Domains |", "|---|---|---|---|---|"]
    for c in report["cases"]:
        lines.append(f"| {c['case']} | {c['class']} | {c['expected']} | {c['observed']} | {', '.join(c['domains'])} |")
    prep = report.get("opik_send_preparation")
    if prep:
        lines += ["", "## Future Opik send (prepared, NOT sent)", "", f"Gate today: {prep['send_gate']}", "",
                  "| Body | Items | Content SHA-256 (ids excluded) |", "|---|---|---|"]
        lines += [f"| {k} | {prep['item_counts'].get(k, 0)} | `{h}` |" for k, h in prep["content_sha256_without_ids"].items()]
        lines += ["", "Requires:", *[f"- {x}" for x in prep["requires"]]]
    lines += ["", *[f"- {n}" for n in report["notes"]], ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", type=Path, action="append", required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        raise SystemExit("--out must be a new or empty directory (no evidence is overwritten)")
    a.out.mkdir(parents=True, exist_ok=True)
    report = build(a.run)
    report["opik_send_preparation"] = opik_send_preparation(a.run)
    (a.out / "outcome_report.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    (a.out / "outcome_report.md").write_text(markdown(report))
    print(json.dumps({k: v["cases"] for k, v in report["per_class"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
