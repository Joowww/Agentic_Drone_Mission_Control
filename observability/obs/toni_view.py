"""Self-contained HTML view for the supervisor (no external script, no network): the REAL recorded H2 SITL flight
(trajectory, altitude, tracking error, waypoints) next to the offline multi-agent chain (agent events, decisions,
result) and the outcome classes. Every panel names its data domain; nothing is interpolated or invented.

    python -B -m observability.obs.toni_view --dataset <pilot_v0_2_1> --execution <id> --run <id> \
        --chain-run <perception_chain out> --outcome <outcome_report.json> --out <new dir>
"""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path

from observability.obs import telemetry, trajectory_report

W, H, PAD = 560, 300, 44
CSS = """
:root{--surface:#fcfcfb;--panel:#ffffff;--ink:#0b0b0b;--ink2:#52514e;--grid:#e4e3df;--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;
--ok:#008300;--bad:#e34948;--warn:#eda100;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--surface:#1a1a19;--panel:#222221;--ink:#f0efec;
--ink2:#c3c2b7;--grid:#3a3a37;--s1:#3987e5;--s2:#d95926;--s3:#199e70;--ok:#0ca30c;--bad:#e66767;--warn:#c98500;color-scheme:dark}}
:root[data-theme="dark"]{--surface:#1a1a19;--panel:#222221;--ink:#f0efec;--ink2:#c3c2b7;--grid:#3a3a37;--s1:#3987e5;
--s2:#d95926;--s3:#199e70;--ok:#0ca30c;--bad:#e66767;--warn:#c98500;color-scheme:dark}
body{margin:0;background:var(--surface);color:var(--ink);font:15px/1.45 system-ui,sans-serif}
main{max-width:1180px;margin:0 auto;padding:16px}
h1{font-size:22px;margin:8px 0 4px}h2{font-size:17px;margin:0 0 4px}
.sub{color:var(--ink2);margin:0 0 16px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,520px),1fr));gap:16px}
section{background:var(--panel);border:1px solid var(--grid);border-radius:10px;padding:14px;min-width:0}
.badge{display:inline-block;font-size:12px;padding:1px 8px;border-radius:99px;border:1px solid var(--ink2);color:var(--ink2);margin-left:6px}
svg{width:100%;height:auto;display:block}svg text{fill:var(--ink2);font-size:11px}
.axis{stroke:var(--grid)}.legend{display:flex;gap:14px;flex-wrap:wrap;color:var(--ink2);font-size:13px;margin:6px 0}
.sw{display:inline-block;width:12px;height:3px;vertical-align:middle;margin-right:5px}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:4px 6px;border-bottom:1px solid var(--grid)}
th{color:var(--ink2);font-weight:600}.scroll{overflow-x:auto}
ol.tl{padding-left:20px;margin:0}ol.tl li{margin:3px 0}.ok{color:var(--ok)}.bad{color:var(--bad)}.muted{color:var(--ink2)}
details{margin-top:6px}summary{cursor:pointer;color:var(--ink2)}
"""


def _scale(lo, hi, a, b):
    span = (hi - lo) or 1.0
    return lambda v: a + (v - lo) / span * (b - a)


def _axes(xl, xh, yl, yh, xlabel, ylabel, ticks=5):
    sx, sy = _scale(xl, xh, PAD, W - 12), _scale(yl, yh, H - 30, 12)
    out = [f'<line class="axis" x1="{PAD}" y1="{H-30}" x2="{W-12}" y2="{H-30}"/>',
           f'<line class="axis" x1="{PAD}" y1="12" x2="{PAD}" y2="{H-30}"/>']
    for i in range(ticks + 1):
        x, y = xl + (xh - xl) * i / ticks, yl + (yh - yl) * i / ticks
        out.append(f'<text x="{sx(x):.1f}" y="{H-14}" text-anchor="middle">{x:.0f}</text>')
        out.append(f'<line class="axis" x1="{PAD}" y1="{sy(y):.1f}" x2="{W-12}" y2="{sy(y):.1f}" opacity=".5"/>')
        out.append(f'<text x="{PAD-6}" y="{sy(y)+4:.1f}" text-anchor="end">{y:.1f}</text>')
    out.append(f'<text x="{(PAD+W)/2:.0f}" y="{H-1}" text-anchor="middle">{escape(xlabel)}</text>')
    out.append(f'<text x="12" y="{H/2:.0f}" transform="rotate(-90 12 {H/2:.0f})" text-anchor="middle">{escape(ylabel)}</text>')
    return sx, sy, out


def _svg(body, label):
    return f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{escape(label)}">{"".join(body)}</svg>'


def _dot(x, y, color, tip, r=4):
    return (f'<g><circle cx="{x:.1f}" cy="{y:.1f}" r="10" fill="transparent"><title>{escape(tip)}</title></circle>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{color}" stroke="var(--panel)" stroke-width="2" '
            f'pointer-events="none"/></g>')


def trajectory_panel(norm):
    pos, tg = norm["positions"], [t for t in norm["targets"] if t["operation"] != "land"]
    xs = [p["east_m"] for p in pos] + [t["east_m"] for t in tg]
    ys = [p["north_m"] for p in pos] + [t["north_m"] for t in tg]
    lo, hi = min(xs + ys) - 2, max(xs + ys) + 2
    sx, sy, body = _axes(lo, hi, lo, hi, "east (m)", "north (m)")
    path = " ".join(f"{sx(t['east_m']):.1f},{sy(t['north_m']):.1f}" for t in tg)
    body.append(f'<polyline points="{path}" fill="none" stroke="var(--s2)" stroke-width="2" stroke-dasharray="6 4"/>')
    for t in tg:
        body.append(_dot(sx(t["east_m"]), sy(t["north_m"]), "var(--s2)",
                         f"commanded #{t['index']} {t['operation']} N {t['north_m']:.2f} E {t['east_m']:.2f} m", r=5))
    for p in pos:
        body.append(_dot(sx(p["east_m"]), sy(p["north_m"]), "var(--s1)",
                         f"read t={p['t_s']:.1f} s (±{p['t_unc_s']:.2f} s) N {p['north_m']:.2f} E {p['east_m']:.2f} up {p['up_m']:.2f} m"))
    return _svg(body, "plan view of the recorded H2 flight")


def altitude_panel(norm):
    pos, tg = norm["positions"], norm["targets"]
    t_hi = max(p["t_s"] for p in pos) + 5
    up_hi = max(max(p["up_m"] for p in pos), max(t["up_m"] for t in tg)) + 1
    sx, sy, body = _axes(min(0, min(p["t_s"] for p in pos)), t_hi, 0, up_hi, "time since first command (s, host UTC)",
                         "up (m)")
    cmd = [t for t in tg if t["operation"] != "land"]
    if cmd:
        body.append(f'<line x1="{sx(cmd[0]["t_s"]):.1f}" y1="{sy(cmd[0]["up_m"]):.1f}" x2="{sx(next(t["t_s"] for t in tg if t["operation"] == "land")):.1f}" '
                    f'y2="{sy(cmd[0]["up_m"]):.1f}" stroke="var(--s2)" stroke-width="2" stroke-dasharray="6 4"/>')
    body.append('<polyline points="' + " ".join(f"{sx(p['t_s']):.1f},{sy(p['up_m']):.1f}" for p in pos)
                + '" fill="none" stroke="var(--s1)" stroke-width="2" opacity=".45"/>')
    for p in pos:
        body.append(_dot(sx(p["t_s"]), sy(p["up_m"]), "var(--s1)", f"t={p['t_s']:.1f} s up {p['up_m']:.2f} m"))
    for t in tg:
        body.append(f'<line x1="{sx(t["t_s"]):.1f}" y1="12" x2="{sx(t["t_s"]):.1f}" y2="{H-30}" stroke="var(--grid)"/>'
                    f'<text x="{sx(t["t_s"])+3:.1f}" y="22">{escape(t["operation"])}</text>')
    return _svg(body, "altitude of the recorded H2 flight")


def tracking_panel(norm):
    rows = [r for r in norm["tracking"] if norm["targets"][int(r["target_index"])]["operation"] in ("navigate", "return_home")]
    if not rows:
        return "<p class='muted'>No read inside a navigation segment.</p>"
    hi = max(r["cross_track_m"] for r in rows) * 1.2 or 1
    sx, sy, body = _axes(min(r["t_s"] for r in rows) - 5, max(r["t_s"] for r in rows) + 5, 0, hi,
                         "time since first command (s)", "cross-track error (m)")
    for r in rows:
        x = sx(r["t_s"])
        body.append(f'<line x1="{x:.1f}" y1="{sy(0):.1f}" x2="{x:.1f}" y2="{sy(r["cross_track_m"]):.1f}" stroke="var(--s3)" stroke-width="2"/>')
        body.append(_dot(x, sy(r["cross_track_m"]), "var(--s3)",
                         f"t={r['t_s']:.1f} s to target #{r['target_index']}: {r['cross_track_m']:.3f} m"))
    return _svg(body, "cross-track error per read")


def _table(headers, rows):
    head = "".join(f"<th>{escape(str(h))}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def chain_panel(chain_run: Path, case="K_red_card_to_rover"):
    events = [json.loads(l) for l in (chain_run / case / "events.jsonl").read_text().splitlines() if l.strip()]
    steps = ("natural_language_input", "perception_observation", "observation_validation", "observation_attribution",
             "target_position", "supervisor_decision", "rover_task", "rover_executor_double", "rover_result")
    items = []
    for e in events:
        if e["name"] not in steps:
            continue
        cls = "ok" if e["status"] == "OK" else "bad"
        out = {k: v for k, v in (e.get("output") or {}).items() if k not in ("ground", "authorization")}
        items.append(f"<li><b>{escape(e['name'])}</b> <span class='{cls}'>{escape(e['status'])}</span>"
                     f"<span class='badge'>{escape(e['provenance']['data_domain'])}</span>"
                     f"<div class='muted'>{escape(json.dumps(out, ensure_ascii=False)[:220])}</div></li>")
    agents = sorted({e["identity"]["agent_id"] for e in events if e["identity"].get("agent_id")})
    llm = sum(e["name"].startswith("llm:") for e in events)
    return (f"<ol class='tl'>{''.join(items)}</ol><p class='muted'>{len(events)} events; agents: "
            f"{escape(', '.join(agents))}; {llm} LLM spans, all TEST_DOUBLE_LLM_CALL.</p>")


def build(dataset, execution, run, chain_run: Path, outcome: Path) -> str:
    norm = telemetry.normalize(telemetry.load_run(dataset, execution, run))
    rep = trajectory_report.build(dataset, execution, run)
    out = json.loads(outcome.read_text())
    cls_rows = [(c, p["cases"], ", ".join(p.get("case_ids", []))) for c, p in out["per_class"].items()]
    wp = [(w["event"], w["target_index"], f"{w['horizontal_error_m']:.3f}", w["executor_horizontal_error_m"])
          for w in rep["waypoint_tracking"]]
    pos_rows = [(f"{p['t_s']:.1f}", f"{p['t_unc_s']:.2f}", f"{p['north_m']:.2f}", f"{p['east_m']:.2f}", f"{p['up_m']:.2f}")
                for p in norm["positions"]]
    leg = ('<div class="legend"><span><i class="sw" style="background:var(--s1)"></i>recorded position reads</span>'
           '<span><i class="sw" style="background:var(--s2)"></i>commanded targets (dashed)</span></div>')
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TFG Mission View</title><style>{CSS}</style></head><body><main>
<h1>TFG: vuelo SITL H2 y cadena multiagente offline</h1>
<p class="sub">Izquierda/arriba: datos <b>reales grabados</b> del SITL H2 (24/10, {escape(rep['run_id'])}). Abajo: cadena multiagente
<b>offline</b> (código real del TFG, percepción sintética, LLM de prueba, ejecutor doble). Ninguna actuación real; ninguna autorización concedida.</p>
<div class="grid">
<section><h2>Trayectoria (vista en planta)<span class="badge">SITL_RECORDED</span></h2>{leg}{trajectory_panel(norm)}
<p class="muted">{rep['coverage']['position_reads']} lecturas (hueco mediano {rep['coverage']['median_gap_s']:.1f} s): puntos, no una trayectoria continua.</p></section>
<section><h2>Altitud<span class="badge">SITL_RECORDED</span></h2>{leg}{altitude_panel(norm)}
<p class="muted">Crucero medio {rep['altitude']['cruise_mean_m']:.2f} m (ordenado {rep['altitude']['commanded_m']}); escalón de despegue no identificable.</p></section>
<section><h2>Error lateral por lectura<span class="badge">SITL_RECORDED</span></h2>{tracking_panel(norm)}
<p class="muted">RMSE {rep['lateral_error']['rmse_m']:.2f} m, máximo {rep['lateral_error']['max_m']:.2f} m ({escape(rep['lateral_error']['basis'])}).</p></section>
<section><h2>Waypoints: error de llegada</h2>{_table(("evento", "objetivo", "reproducido (m)", "ejecutor (m)"), wp)}
<p class="muted">Reproducción independiente de los errores que calculó el ejecutor.</p>
<details><summary>Tabla de lecturas de posición</summary>{_table(("t (s)", "±t (s)", "N (m)", "E (m)", "up (m)"), pos_rows)}</details></section>
<section><h2>Cadena tarjeta → rover<span class="badge">OFFLINE + SYNTHETIC</span></h2>{chain_panel(chain_run)}</section>
<section><h2>Decisiones por clase ({out['total']} casos)</h2>{_table(("clase", "casos", "ids"), cls_rows)}
<p class="muted">COMPLETED = el doble cinemático completó, no un vuelo ni una conducción.</p></section>
</div>
<p class="muted">Límites: {escape('; '.join(rep['limits']))}.</p>
</main></body></html>
"""


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    for a in ("--dataset", "--chain-run", "--outcome", "--out"):
        p.add_argument(a, type=Path, required=True)
    p.add_argument("--execution", required=True)
    p.add_argument("--run", required=True)
    a = p.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        raise SystemExit("--out must be new or empty")
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "mission_view.html").write_text(build(a.dataset, a.execution, a.run, a.chain_run, a.outcome))
    print(a.out / "mission_view.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
