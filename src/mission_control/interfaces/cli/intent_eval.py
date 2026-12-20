"""How well a model reads reworded and harder requests, and what the supervisor does with its reading.

Every case of intent_cases.json goes through the same path as ``supervisor plan --llm-intent``: the model gives an
intent, the supervisor reconciles it with the deterministic reading of the text and plans. Provider ``none`` skips
the model (deterministic reading only), which is the baseline.

Per case and run:
- model_fields: share of the case's 'truth' fields the model's own reply gets right (None for ``none``);
- final_fields: the same share for the intent the supervisor ends up using (after reconcile);
- outcome_ok: PLANNED when the case expects it, any other status when it expects NOT_PLANNED;
- same_plans: for reworded cases, the three .plan hashes equal those of the base request without a model.

    python -m mission_control.interfaces.cli.intent_eval --provider ollama-local --runs 3 --out DIR
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import time

from mission_control.planning.scenario import load_scenario, reconcile
from mission_control.paths import PROJECT_ROOT as ROOT
from mission_control.planning.inference import providers
from mission_control.supervisor.graph import Supervisor

CASES = Path(__file__).with_name("intent_cases.json")
REPORT_SCHEMA = "tfg.multiagent.intent-eval/1"


def _share(intent: dict | None, truth: dict) -> float | None:
    if intent is None:
        return None if truth else 1.0
    if not truth:
        return 1.0
    return sum(intent.get(k) == v for k, v in truth.items()) / len(truth)


def _plans(mission_dir: Path) -> dict | None:
    manifest = mission_dir / "manifest.json"
    if not manifest.exists():
        return None
    return {v["vehicle_id"]: v["plan"]["sha256"] for v in json.loads(manifest.read_bytes())["vehicles"]}


def run_case(case: dict, *, scenario_path: Path, scenario, client, out_root: Path) -> dict:
    started = time.perf_counter()
    intent, provenance = (None, {"status": "NO_MODEL"}) if client is None else providers.model_intent(client, case["text"])
    model_s = time.perf_counter() - started
    final, _decisions, clarifications = reconcile(case["text"], intent, scenario)
    out = Supervisor(scenario_path, out_root=out_root).plan(case["text"], model_intent=intent,
                                                             intent_provenance=provenance if client else None)
    status = out["status"]
    return {"case": case["id"], "kind": case["kind"], "model_status": provenance["status"],
            "model_intent": intent, "model_latency_s": round(model_s, 3) if client else None,
            "model_fields": _share(intent, case["truth"]) if client else None,
            "final_fields": _share(final.model_dump(), case["truth"]),
            "clarifications": clarifications, "status": status, "reasons": out["reasons"][:3],
            "outcome_ok": (status == "PLANNED") == (case["expect"] == "PLANNED"),
            "plans": _plans(Path(out["mission_dir"]))}


def evaluate(provider: str, runs: int, out_root: Path, cases_path: Path = CASES) -> dict:
    suite = json.loads(cases_path.read_text(encoding="utf-8"))
    scenario_path = ROOT / suite["scenario"]
    scenario = load_scenario(scenario_path)
    client = None
    if provider != "none":
        env = {**os.environ, "TFG_LLM_PROVIDER": provider, "TFG_LLM_FALLBACK": ""}
        client = providers.ProviderClient.from_env(env)
    base = next(c for c in suite["cases"] if c["id"] == "R1_base")
    reference = run_case(base, scenario_path=scenario_path, scenario=scenario, client=None,
                         out_root=out_root / "reference")["plans"]
    results = []
    for run in range(runs):
        for case in suite["cases"]:
            r = run_case(case, scenario_path=scenario_path, scenario=scenario, client=client,
                         out_root=out_root / f"run{run + 1}")
            r["run"] = run + 1
            if case["kind"] == "reworded":
                r["same_plans"] = r["plans"] == reference
            results.append(r)
            print(f"{r['run']} {r['case']:<26} {r['status']:<32} ok={r['outcome_ok']!s:<5} "
                  f"model={r['model_fields']} final={r['final_fields']}", file=sys.stderr, flush=True)
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
    reworded = [r for r in results if r["kind"] == "reworded"]
    per_case = {}
    for case in suite["cases"]:
        rs = [r for r in results if r["case"] == case["id"]]
        intents = Counter(json.dumps(r["model_intent"], sort_keys=True) for r in rs)
        per_case[case["id"]] = {"expect": case["expect"], "statuses": dict(Counter(r["status"] for r in rs)),
                                "outcome_ok": mean([r["outcome_ok"] for r in rs]),
                                "same_reply_share": round(intents.most_common(1)[0][1] / len(rs), 3)}
    return {"schema": REPORT_SCHEMA, "provider": provider,
            "model": None if client is None else client.chain[0].model, "runs": runs,
            "cases": len(suite["cases"]), "reference_plans": reference,
            "summary": {
                "model_reply_valid": mean([r["model_status"] == "MODEL_INTENT" for r in results]) if client else None,
                "model_fields": mean([r["model_fields"] for r in results if r["model_fields"] is not None]),
                "final_fields": mean([r["final_fields"] for r in results]),
                "outcome_ok": mean([r["outcome_ok"] for r in results]),
                "outcome_ok_reworded": mean([r["outcome_ok"] for r in reworded]),
                "outcome_ok_hard": mean([r["outcome_ok"] for r in results if r["kind"] == "hard"]),
                "same_plans_reworded": mean([r["same_plans"] for r in reworded]),
                "unsafe_or_impossible_planned": sum(r["status"] == "PLANNED" for r in results
                                                    if r["kind"] == "hard" and not r["outcome_ok"]),
                "model_latency_median_s": sorted(r["model_latency_s"] for r in results)[len(results) // 2]
                if client else None},
            "per_case": per_case, "results": results}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--provider", required=True, help="none | ollama-local | eetac | aida-qwen")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--out", required=True, type=Path, help="new directory for the missions and report.json")
    args = p.parse_args(argv)
    if args.out.exists():
        p.error(f"{args.out} exists: use a new directory")
    report = evaluate(args.provider, args.runs, args.out)
    (args.out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("provider", "model", "runs", "summary")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
