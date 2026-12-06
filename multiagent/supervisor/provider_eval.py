"""Provider capability probe and reproducible comparison: ollama-local | eetac | aida (aida-qwen).

probe      GET /v1/models (model ids, context length when the service exposes it) and ONE chat completion with
           an OpenAI ``tools`` array to see whether the service returns structured ``tool_calls``. Same transport
           policy as every call (providers.transport_check): no credential over plain HTTP to a remote host.
benchmark  the same intent cases through providers.model_intent for each provider: correctness of the extracted
           fields, latency, reported tokens, errors, availability. Writes JSON + Markdown.
Secrets are never printed, logged or written: records keep hosts, statuses, hashes and counts only.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request

from mission_control.planning.inference import providers as pv

SCHEMA_PROBE = "tfg.multiagent.provider-probe/1"
SCHEMA_BENCH = "tfg.multiagent.provider-benchmark/1"
TOOL = {"type": "function", "function": {"name": "supervisor_registry",
        "description": "Lists the declared vehicles.", "parameters": {"type": "object", "properties": {}}}}
CONTEXT_KEYS = ("context_length", "max_model_len", "max_context_length", "context_window")
CASES = [
    {"id": "agri-3v", "text": "Planifica la inspección de una parcela agrícola utilizando dos drones y un rover. Divide el "
                              "terreno en dos sectores aéreos y asigna tres puntos terrestres al rover. Todos deben "
                              "regresar a su punto de origen.",
     "expected": {"drones_requested": 2, "rovers_requested": 1, "aerial_sectors": 2, "ground_point_count": 3,
                  "return_to_start": True}},
    {"id": "one-drone", "text": "Inspecciona la parcela con un solo dron y vuelve al punto de despegue.",
     "expected": {"drones_requested": 1, "rovers_requested": 0, "return_to_start": True}},
    {"id": "rover-only", "text": "Envía el rover a cuatro puntos de muestreo del suelo sin usar drones.",
     "expected": {"drones_requested": 0, "rovers_requested": 1, "ground_point_count": 4}},
]


def http_transport(method, url, headers, body, timeout):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - explicit operator command
        return resp.status, resp.read()


def _headers(spec, env):
    h = {"Content-Type": "application/json"}
    secret = pv.resolve_secret(spec.key_env, env) if spec.key_env else None
    if secret:
        h["Authorization"] = f"Bearer {secret}"
    return h


def probe(name, *, environ=None, transport=http_transport, timeout_s=30.0) -> dict:
    env = os.environ if environ is None else environ
    spec = pv.specs(env)[pv.canonical(name)]
    check = pv.transport_check(spec, env)
    out = {"schema": SCHEMA_PROBE, "provider": spec.name, "host": check["host"], "model": spec.model,
           "at": datetime.now(timezone.utc).isoformat(), "transport": {k: check[k] for k in ("ok", "problems", "scheme")},
           "models": None, "context_length": spec.context_length, "context_source": "spec" if spec.context_length else None,
           "tool_calls": "NOT_TESTED", "errors": []}
    if not check["ok"]:
        out["status"] = "REFUSED_BY_POLICY"
        return out
    base = spec.base_url.rstrip("/")
    try:
        status, raw = transport("GET", base + "/v1/models", _headers(spec, env), None, timeout_s)
        data = json.loads(raw) if status == 200 else {}
        rows = data.get("data") or []
        out["models"] = [r.get("id") for r in rows if isinstance(r, dict)]
        for r in rows:
            if isinstance(r, dict) and r.get("id") == spec.model:
                for k in CONTEXT_KEYS:
                    if isinstance(r.get(k), int):
                        out.update(context_length=r[k], context_source=f"/v1/models {k}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out["errors"].append({"step": "models", "error_class": pv._classify(exc)[0]})
    payload = {"model": spec.model, "temperature": 0, "stream": False, "tools": [TOOL], "tool_choice": "auto",
               "messages": [{"role": "user", "content": "Call the supervisor_registry tool now. Do not answer in text."}]}
    started = time.perf_counter()
    try:
        status, raw = transport("POST", base + "/v1/chat/completions", _headers(spec, env),
                                json.dumps(payload).encode(), timeout_s)
        out["tool_latency_s"] = round(time.perf_counter() - started, 3)
        reply = json.loads(raw) if status == 200 else {}
        msg = ((reply.get("choices") or [{}])[0].get("message") or {})
        calls = msg.get("tool_calls") or []
        names = [((c.get("function") or {}).get("name")) for c in calls if isinstance(c, dict)]
        out["tool_calls"] = ("STRUCTURED" if "supervisor_registry" in names
                             else "TEXT_ONLY" if msg.get("content") else "NO_CALL") if status == 200 else f"HTTP_{status}"
        out["usage"] = reply.get("usage")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out["errors"].append({"step": "tool_call", "error_class": pv._classify(exc)[0]})
        out["tool_calls"] = "ERROR"
    out["status"] = "REACHABLE" if out["models"] is not None or out["tool_calls"] not in ("ERROR",) else "UNREACHABLE"
    out["context_ok_64k"] = (out["context_length"] >= 65536) if isinstance(out["context_length"], int) else "UNKNOWN"
    return out


def score(intent: dict | None, expected: dict) -> dict:
    if intent is None:
        return {"fields": len(expected), "correct": 0, "ratio": 0.0}
    correct = sum(1 for k, v in expected.items() if intent.get(k) == v)
    return {"fields": len(expected), "correct": correct, "ratio": round(correct / len(expected), 3)}


def benchmark(names, *, cases=CASES, environ=None, client_factory=None) -> dict:
    env = dict(os.environ if environ is None else environ)
    rows = []
    for name in names:
        canon = pv.canonical(name)
        spec = pv.specs(env)[canon]
        check = pv.transport_check(spec, env)
        for case in cases:
            row = {"provider": canon, "case": case["id"]}
            if not check["ok"]:
                row.update(status="REFUSED_BY_POLICY", problems=check["problems"]); rows.append(row); continue
            client = (client_factory or (lambda e: pv.ProviderClient.from_env(e)))({**env, "TFG_LLM_PROVIDER": canon,
                                                                                     "TFG_LLM_FALLBACK": ""})
            started = time.perf_counter()
            intent, prov = pv.model_intent(client, case["text"])
            rec = (prov.get("records") or [{}])[-1]
            row.update(status=prov["status"], latency_s=round(time.perf_counter() - started, 3),
                       error_class=rec.get("error_class"), usage=rec.get("usage"),
                       score=score(intent, case["expected"]))
            rows.append(row)
    summary = {}
    for name in {r["provider"] for r in rows}:
        mine = [r for r in rows if r["provider"] == name]
        ok = [r for r in mine if r["status"] == "MODEL_INTENT"]
        lat = sorted(r["latency_s"] for r in ok)
        summary[name] = {"cases": len(mine), "answered": len(ok),
                         "availability": round(len(ok) / len(mine), 3) if mine else 0.0,
                         "mean_field_accuracy": round(sum(r["score"]["ratio"] for r in ok) / len(ok), 3) if ok else None,
                         "median_latency_s": lat[len(lat) // 2] if lat else None,
                         "tokens": sum(((r.get("usage") or {}).get("total_tokens") or 0) for r in ok) or None,
                         "errors": sorted({r.get("error_class") or r["status"] for r in mine if r["status"] != "MODEL_INTENT"})}
    return {"schema": SCHEMA_BENCH, "at": datetime.now(timezone.utc).isoformat(), "cases": [c["id"] for c in cases],
            "rows": rows, "summary": summary}


def markdown(bench: dict) -> str:
    lines = ["| Proveedor | Casos | Respondidos | Disponibilidad | Precisión de campos | Latencia mediana (s) | Tokens | Errores |",
             "|---|---|---|---|---|---|---|---|"]
    for name, s in sorted(bench["summary"].items()):
        lines.append(f"| {name} | {s['cases']} | {s['answered']} | {s['availability']} | {s['mean_field_accuracy']} | "
                     f"{s['median_latency_s']} | {s['tokens']} | {', '.join(s['errors']) or '—'} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p = sub.add_parser("probe"); p.add_argument("--provider", required=True)
    b = sub.add_parser("benchmark"); b.add_argument("--providers", required=True); b.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "status":
        print(json.dumps(pv.status_report(), indent=2)); return
    if args.cmd == "probe":
        print(json.dumps(probe(args.provider), indent=2)); return
    bench = benchmark([n.strip() for n in args.providers.split(",") if n.strip()])
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        (args.out / "benchmark.json").write_text(json.dumps(bench, indent=2) + "\n")
        (args.out / "benchmark.md").write_text(markdown(bench))
    print(markdown(bench))


if __name__ == "__main__":
    main()
