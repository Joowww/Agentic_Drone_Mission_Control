"""Figures for the memoria, as standalone SVG files, from recorded data only (stdlib, no plotting library).

  fig_rutes_EXE-56f75ae9a6e9.svg   planned vs flown route of the three vehicles (ArduPilot SITL, 7/12/2026)
  fig_repetibilitat_error.svg      worst arrival error per vehicle in the 4 valid runs, against the 1 m tolerance
  fig_latencia_models.svg          model latency of the planning step, per model (Opik experiment intent-stability-2026-12-07)

Usage:
  .venv/bin/python tools/memoria_figures.py --dataset ../Agentic_Drone_Mission_Control_Datasets/multivehicle_v1 \
      --mission evaluation/multivehicle_sitl_runs/missions/SUP-20261127T190007Z-6ce40de7ee \
      --opik multiagent/benchmark/opik_imports/joowww__tfg-multiagent-benchmarks/model_calls_2026-12-07/dry_run.json \
             multiagent/benchmark/opik_imports/joowww__tfg-multiagent-benchmarks/model_calls_2026-12-09_aida/dry_run.json \
      --out docs/figures
Labels are in Catalan (the memoria's language). Simulation data: never present these as real flights.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

from mission_control.safety import swarm_plan_check as spc

EXE = "EXE-56f75ae9a6e9"
RUNS = ["EXE-d068372b60b9", "EXE-fb3490c4e2f7", "EXE-f7bc0846636c", "EXE-56f75ae9a6e9"]
VEHICLES = [("drone_01", "drone_1.plan", "Dron 1", "#1d4ed8"), ("drone_02", "drone_2.plan", "Dron 2", "#c2410c"),
            ("rover_01", "rover.plan", "Rover", "#15803d")]
FONT = "font-family='Helvetica, Arial, sans-serif'"
INK, MUTED, GRID = "#1f2937", "#6b7280", "#e5e7eb"


def svg(w, h, body):
    return (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' width='{w}' height='{h}' {FONT}>"
            f"<rect width='{w}' height='{h}' fill='white'/>{body}</svg>\n")


def text(x, y, s, size=13, fill=INK, anchor="start", weight="normal"):
    return f"<text x='{x:.1f}' y='{y:.1f}' font-size='{size}' fill='{fill}' text-anchor='{anchor}' font-weight='{weight}'>{s}</text>"


def read_track(path):
    with open(path) as fh:
        rows = [r for r in csv.DictReader(fh)]
    return [(float(r["x"]), float(r["y"]), float(r["lat"]), float(r["lon"])) for r in rows]


def routes(dataset: Path, mission: Path):
    """Flown tracks (local x/y of the dataset) and planned routes converted to the same local frame."""
    out = []
    for vid, plan_name, label, colour in VEHICLES:
        track = read_track(dataset / "telemetry" / EXE / f"{vid}.csv")
        x, y, lat, lon = track[0]
        lat0 = lat - y / spc.M_PER_DEG
        lon0 = lon - x / (spc.M_PER_DEG * math.cos(math.radians(lat0)))
        plan = spc.read_plan(mission / "plans" / plan_name)
        home = plan["mission"]["plannedHomePosition"]
        pts = [(home[0], home[1])] + [(la, lo) for la, lo, _ in spc.route(plan)]
        planned = [((lo - lon0) * spc.M_PER_DEG * math.cos(math.radians(lat0)), (la - lat0) * spc.M_PER_DEG)
                   for la, lo in pts]
        out.append((label, colour, planned, [(p[0], p[1]) for p in track]))
    return out


def fig_routes(data):
    W, H, pad = 640, 600, 60
    xs = [p[0] for _, _, a, b in data for p in a + b]
    ys = [p[1] for _, _, a, b in data for p in a + b]
    span = max(max(xs) - min(xs), max(ys) - min(ys)) + 8
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    s = (min(W, H - 60) - 2 * pad) / span
    X = lambda v: W / 2 + (v - cx) * s  # noqa: E731
    Y = lambda v: (H - 60) / 2 + 30 - (v - cy) * s  # noqa: E731
    body = [text(20, 28, f"Rutes planificades i executades — {EXE}", 15, weight="bold"),
            text(20, 46, "ArduPilot SITL, 7/12/2026. Simulació, no vol real.", 11.5, MUTED)]
    g0, g1 = math.floor((cy - span / 2) / 10) * 10, math.ceil((cy + span / 2) / 10) * 10
    for v in range(int(math.floor((cx - span / 2) / 10) * 10), int(math.ceil((cx + span / 2) / 10) * 10) + 1, 10):
        body.append(f"<line x1='{X(v):.1f}' y1='{Y(g0):.1f}' x2='{X(v):.1f}' y2='{Y(g1):.1f}' stroke='{GRID}'/>")
    for v in range(int(g0), int(g1) + 1, 10):
        body.append(f"<line x1='{X(cx - span / 2):.1f}' y1='{Y(v):.1f}' x2='{X(cx + span / 2):.1f}' y2='{Y(v):.1f}' stroke='{GRID}'/>")
    for label, colour, planned, flown in data:
        body.append("<polyline fill='none' stroke='%s' stroke-width='2.5' stroke-opacity='0.85' points='%s'/>"
                    % (colour, " ".join(f"{X(a):.1f},{Y(b):.1f}" for a, b in flown)))
        body.append("<polyline fill='none' stroke='%s' stroke-width='1.6' stroke-dasharray='6 5' points='%s'/>"
                    % (INK, " ".join(f"{X(a):.1f},{Y(b):.1f}" for a, b in planned)))
        hx, hy = planned[0]
        body.append(f"<rect x='{X(hx) - 6:.1f}' y='{Y(hy) - 6:.1f}' width='12' height='12' fill='white' stroke='{colour}' stroke-width='2'/>")
        body.append(text(X(hx), Y(hy) + 4, "H", 9, colour, "middle", "bold"))
        shown = [(hx, hy)]
        n = 0
        for a, b in planned[1:]:
            if any(math.dist((a, b), q) < 1.0 for q in shown):
                continue
            shown.append((a, b))
            n += 1
            i = n
            body.append(f"<circle cx='{X(a):.1f}' cy='{Y(b):.1f}' r='9' fill='white' stroke='{colour}' stroke-width='1.5'/>")
            body.append(text(X(a), Y(b) + 4, str(i), 10, colour, "middle", "bold"))
    # scale bar and north arrow
    bx, by = pad, H - 40
    body.append(f"<line x1='{bx}' y1='{by}' x2='{bx + 10 * s:.1f}' y2='{by}' stroke='{INK}' stroke-width='2'/>")
    body.append(text(bx + 5 * s, by - 6, "10 m", 11, INK, "middle"))
    body.append(f"<path d='M{W - pad} {H - 70} l-7 18 h14 z' fill='{INK}'/>" + text(W - pad, H - 76, "N", 12, INK, "middle", "bold"))
    lx = pad + 10 * s + 40
    for i, (label, colour, _, _) in enumerate(data):
        x0 = lx + i * 95
        body.append(f"<line x1='{x0}' y1='{by - 4}' x2='{x0 + 22}' y2='{by - 4}' stroke='{colour}' stroke-width='3'/>")
        body.append(text(x0 + 28, by, label, 12))
    x0 = lx + 3 * 95
    body.append(f"<line x1='{x0}' y1='{by - 4}' x2='{x0 + 22}' y2='{by - 4}' stroke='{INK}' stroke-width='1.6' stroke-dasharray='6 5'/>")
    body.append(text(x0 + 28, by, "pla", 12))
    body.append(text(20, H - 12, "Contínua: telemetria registrada. Discontínua: ruta del .plan. H: home (enlairament i aterratge).", 11, MUTED))
    return svg(W, H, "".join(body))


def fig_repeatability(dataset: Path):
    with open(dataset / "vehicle_runs.csv") as fh:
        rows = [r for r in csv.DictReader(fh) if r["execution_id"] in RUNS]
    W, H, left, top, right, bottom = 640, 330, 90, 60, 30, 70
    vmax = 1.2
    X = lambda v: left + v / vmax * (W - left - right)  # noqa: E731
    body = [text(20, 28, "Error màxim d'arribada per execució (n = 4, ArduPilot SITL)", 15, weight="bold")]
    for v in (0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2):
        body.append(f"<line x1='{X(v):.1f}' y1='{top}' x2='{X(v):.1f}' y2='{H - bottom}' stroke='{GRID}'/>")
        body.append(text(X(v), H - bottom + 18, f"{v:.1f}".replace(".", ","), 11, MUTED, "middle"))
    body.append(f"<line x1='{X(1.0):.1f}' y1='{top - 8}' x2='{X(1.0):.1f}' y2='{H - bottom}' stroke='#b91c1c' stroke-width='2' stroke-dasharray='5 4'/>")
    body.append(text(X(1.0), top - 14, "tolerància 1 m", 11, "#b91c1c", "middle"))
    band = (H - top - bottom) / len(VEHICLES)
    for i, (vid, _, label, colour) in enumerate(VEHICLES):
        yc = top + band * (i + 0.5)
        body.append(text(left - 12, yc + 4, label, 13, INK, "end"))
        vals = sorted(float(r["max_waypoint_error_m"]) for r in rows if r["vehicle_id"] == vid)
        for j, v in enumerate(vals):
            body.append(f"<circle cx='{X(v):.1f}' cy='{yc + (j - 1.5) * 5:.1f}' r='6' fill='{colour}' fill-opacity='0.8'/>")
        body.append(text(X(max(vals)) + 12, yc + 4, "màx. " + f"{max(vals):.3f}".replace(".", ",") + " m", 11, MUTED))
    body.append(text((left + W - right) / 2, H - bottom + 40, "error màxim d'arribada a un punt de pas (m)", 12, INK, "middle"))
    body.append(text(20, H - 10, "EXE-d068372b60b9, -fb3490c4e2f7, -f7bc0846636c (28/11) i -56f75ae9a6e9 (7/12); dataset multivehicle_v1.", 10.5, MUTED))
    return svg(W, H, "".join(body))


def fig_latency(opik_dry_runs: list[Path]):
    traces = [t for f in opik_dry_runs for b in json.loads(f.read_text())["bodies"]["traces"] for t in b["traces"]]
    groups = {}
    for t in sorted(traces, key=lambda t: t["start_time"]):
        m = t["metadata"]
        groups.setdefault(m["tfg_model"]["model"], []).append(m["tfg_latency"]["model_call_s"])
    names = {"qwen3-4b-instruct-64k": ("Qwen3-4B (Ollama, portàtil)", "#1d4ed8"),
             "eetac-llm": ("Qwen3-Coder-30B (servidor EETAC)", "#7c3aed"),
             "qwen": ("qwen (AIDA, HPC)", "#0f766e")}
    W, H, left, top, right, bottom = 640, 60 + 85 + 60 * 3, 250, 60, 40, 85
    vmax = 20
    X = lambda v: left + v / vmax * (W - left - right)  # noqa: E731
    body = [text(20, 28, "Latència de la crida al model en la planificació (n = 10 per model)", 15, weight="bold")]
    for v in range(0, vmax + 1, 5):
        body.append(f"<line x1='{X(v):.1f}' y1='{top}' x2='{X(v):.1f}' y2='{H - bottom}' stroke='{GRID}'/>")
        body.append(text(X(v), H - bottom + 18, str(v), 11, MUTED, "middle"))
    band = (H - top - bottom) / len(groups)
    for i, (model, vals) in enumerate(sorted(groups.items(), key=lambda kv: -sum(kv[1]))):
        label, colour = names.get(model, (model, INK))
        yc = top + band * (i + 0.5)
        body.append(text(left - 12, yc + 4, label, 12, INK, "end"))
        for j, v in enumerate(vals):
            body.append(f"<circle cx='{X(v):.1f}' cy='{yc + ((j % 3) - 1) * 6:.1f}' r='5.5' fill='{colour}' fill-opacity='0.7'/>")
        warm = sorted(vals[1:])
        med = warm[len(warm) // 2] if len(warm) % 2 else (warm[len(warm) // 2 - 1] + warm[len(warm) // 2]) / 2
        body.append(f"<line x1='{X(med):.1f}' y1='{yc - 16}' x2='{X(med):.1f}' y2='{yc + 16}' stroke='{INK}' stroke-width='2'/>")
        body.append(text(X(med) + 8, yc - 18, f"mediana {med:.2f} s".replace(".", ","), 11, INK))
        if vals[0] > 2 * max(vals[1:]):   # only a clearly separated first call is labelled as the cold start
            body.append(text(X(vals[0]), yc + 26, "1a crida (en fred)", 10.5, MUTED, "end"))
    body.append(text((left + W - right) / 2, H - bottom + 40, "latència (s); línia: mediana sense la primera crida", 12, INK, "middle"))
    body.append(text(20, H - 24, "Mateixa petició, temperatura 0: mateixa intenció i mateixos plans en les 30 crides.", 10.5, MUTED))
    body.append(text(20, H - 9, "Experiment Opik intent-stability-2026-12-07 (local i EETAC 7/12, AIDA 9/12).", 10.5, MUTED))
    return svg(W, H, "".join(body))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dataset", type=Path, required=True)
    p.add_argument("--mission", type=Path, required=True)
    p.add_argument("--opik", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    files = {f"fig_rutes_{EXE}.svg": fig_routes(routes(a.dataset, a.mission)),
             "fig_repetibilitat_error.svg": fig_repeatability(a.dataset),
             "fig_latencia_models.svg": fig_latency(a.opik)}
    for name, content in files.items():
        (a.out / name).write_text(content)
        print(a.out / name)


if __name__ == "__main__":
    main()
