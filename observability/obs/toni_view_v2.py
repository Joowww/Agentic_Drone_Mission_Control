"""Interactive, self-contained mission view for the supervisor meeting (v2; v1 ``toni_view`` is kept unchanged).

    python -B -m observability.obs.toni_view_v2 --dataset <pilot_v0_2_1> --demo-run <dir> --chain-run <dir> \
        --sequence-run <dir> --outcome <outcome_report.json> --batch <trajectory_batch.json> --out <new dir>

One HTML file, inline CSS/JS/data, no network, no external script. Tabs: Arquitectura, Flujo, Escenarios (select any
offline scenario, filter and read its trace), Vuelo H2 (REAL recorded SITL), Métricas, Evaluación. Real and synthetic
data are labelled everywhere; nothing is interpolated or invented.
"""
from __future__ import annotations

import argparse
from html import escape
import json
from pathlib import Path

from observability.obs import telemetry, toni_view

H2 = ("seq-6628bc51-e232-45f5-901e-f5fdeb05c6f4", "2f7db1f6-ef92-4302-b1ae-ec5566e24757")

ARCH = [  # (id, label, x, y, kind)
    ("op", "Operador (texto o .plan)", 20, 20, "real"), ("hermes", "Hermes (importador, LLM)", 20, 100, "real"),
    ("lg", "LangGraph (validación / replanificación)", 20, 180, "real"),
    ("sup", "Supervisor (MissionOrchestrator)", 300, 100, "real"),
    ("drone", "Agente dron", 580, 40, "real"), ("rover", "Agente rover", 580, 160, "real"),
    ("gate", "Puerta de capacidades (por rol)", 300, 240, "real"),
    ("obs", "Observación tfg.observation/2", 580, 260, "synthetic"),
    ("exec", "Ejecutor DOBLE offline", 300, 340, "synthetic"), ("j4", "Lifecycle J4 (protegido)", 580, 360, "external"),
    ("tel", "Telemetría (SIM_TIME doble; SITL H2 real)", 20, 340, "mixed"),
    ("eval", "tfg.obs → OTel + Opik (local)", 20, 420, "real"),
]
EDGES = [("op", "hermes"), ("hermes", "lg"), ("hermes", "sup"), ("lg", "sup"), ("sup", "drone"), ("sup", "rover"),
         ("drone", "gate"), ("rover", "gate"), ("sup", "gate"), ("obs", "sup"), ("gate", "exec"), ("gate", "j4"),
         ("exec", "tel"), ("tel", "eval"), ("sup", "eval")]
STEPS = [("1", "Recibir misión", "PLANNING"), ("2", "Validar plan (supervisor + Hermes adapter + LangGraph)", "PLANNING"),
         ("3", "Asignar tarea al dron", "PLANNING"), ("4", "Recibir observación", "PLANNING"),
         ("5", "Evaluar validez (contrato /2)", "PLANNING"), ("6", "Seleccionar rover", "PLANNING"),
         ("7", "Propuesta de navegación", "PLANNING"), ("8", "Validar capacidades y seguridad", "PLANNING"),
         ("9a", "Autorización: nunca real; doble con alcance OFFLINE_DOUBLE", "AUTHORIZATION"),
         ("9b", "Ejecución con dobles (vuelos de uno en uno, mutex real)", "EXECUTION"),
         ("10", "Resultado y evaluación (OTLP + Opik)", "EVALUATION")]


def _short(v, n=160):
    if v is None:
        return ""
    text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return text[:n] + ("…" if len(text) > n else "")


def _scenarios(run: Path, source: str) -> list[dict]:
    summary = json.loads((run / "summary.json").read_text())
    out = []
    for r in summary["results"]:
        events = [json.loads(l) for l in (run / r["case"] / "events.jsonl").read_text().splitlines() if l.strip()]
        out.append({"id": f"{source}:{r['case']}", "case": r["case"], "source": source, "expected": r["expected"],
                    "observed": r["observed"], "pass": r["pass"],
                    "scores": {k: v for k, v in r["scores"].items()},
                    "events": [{"name": e["name"], "cat": e["category"], "status": e["status"],
                                "agent": e["identity"].get("agent_id") or "", "vehicle": e["identity"].get("vehicle_id") or "",
                                "domain": e["provenance"]["data_domain"], "phase": (e.get("attributes") or {}).get("phase", ""),
                                "clock": e["time"]["domain"], "reason": _short(e.get("reason"), 220),
                                "output": _short(e.get("output"))} for e in events]})
    return out


def _arch_svg() -> str:
    pos = {i: (x, y) for i, _, x, y, _ in ARCH}
    w, h = 230, 48
    body = []
    for a, b in EDGES:
        (x1, y1), (x2, y2) = pos[a], pos[b]
        dashed = ' stroke-dasharray="6 4"' if "j4" in (a, b) else ""
        body.append(f'<line x1="{x1 + w / 2}" y1="{y1 + h / 2}" x2="{x2 + w / 2}" y2="{y2 + h / 2}" class="edge"{dashed}/>')
    for i, label, x, y, kind in ARCH:
        body.append(f'<g class="node {kind}"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8"/>'
                    f'<text x="{x + 10}" y="{y + 29}">{escape(label)}</text></g>')
    return f'<svg viewBox="0 0 830 480" role="img" aria-label="Arquitectura del TFG">{"".join(body)}</svg>'


CSS = toni_view.CSS + """
nav.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 14px}nav.tabs button{font:inherit;padding:6px 12px;border-radius:8px;
border:1px solid var(--grid);background:var(--panel);color:var(--ink);cursor:pointer}nav.tabs button[aria-selected=true]{
border-color:var(--s1);box-shadow:inset 0 -3px 0 var(--s1)}.tab{display:none}.tab.on{display:block}
.node rect{fill:var(--panel);stroke:var(--ink2);stroke-width:1.5}.node text{font-size:12px;fill:var(--ink)}
.node.synthetic rect{stroke:var(--s2);stroke-dasharray:5 3}.node.external rect{stroke:var(--bad);stroke-dasharray:2 3}
.node.mixed rect{stroke:var(--s3)}.edge{stroke:var(--ink2);stroke-width:1.2;opacity:.6}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:6px 0}select,input{font:inherit;padding:5px 8px;
border-radius:6px;border:1px solid var(--grid);background:var(--panel);color:var(--ink);max-width:100%}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;border:1px solid var(--grid)}
.pill.OK{color:var(--ok);border-color:var(--ok)}.pill.REJECTED,.pill.ERROR,.pill.FAILED{color:var(--bad);border-color:var(--bad)}
.pill.INCONCLUSIVE{color:var(--warn);border-color:var(--warn)}td.reason{max-width:380px;word-break:break-word}
.legend2 span{margin-right:14px}.kpi{display:flex;gap:10px;flex-wrap:wrap}.kpi div{border:1px solid var(--grid);border-radius:8px;
padding:8px 12px;min-width:120px}.kpi b{display:block;font-size:20px}
"""

JS = r"""
const DATA = JSON.parse(document.getElementById('data').textContent);
function el(tag, attrs, text){const e=document.createElement(tag);for(const k in (attrs||{}))e.setAttribute(k,attrs[k]);
 if(text!==undefined)e.textContent=text;return e;}
function showTab(id){document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('on',t.id===id));
 document.querySelectorAll('nav.tabs button').forEach(b=>b.setAttribute('aria-selected',b.dataset.tab===id));
 try{localStorage.setItem('tfgTab',id)}catch(e){}}
document.querySelectorAll('nav.tabs button').forEach(b=>b.addEventListener('click',()=>showTab(b.dataset.tab)));
let start='arq';try{start=localStorage.getItem('tfgTab')||'arq'}catch(e){}showTab(start);
const sel=document.getElementById('scenario'), cat=document.getElementById('cat'), q=document.getElementById('q');
const groups={};DATA.scenarios.forEach(s=>{(groups[s.source]=groups[s.source]||[]).push(s)});
Object.keys(groups).forEach(g=>{const og=el('optgroup',{label:g});groups[g].forEach(s=>og.appendChild(el('option',{value:s.id},
 (s.pass?'✓ ':'✗ ')+s.case)));sel.appendChild(og)});
function render(){const s=DATA.scenarios.find(x=>x.id===sel.value);if(!s)return;
 const head=document.getElementById('shead');head.replaceChildren();
 [['Esperado',s.expected],['Observado',s.observed],['Clase',(DATA.classes[s.case]||'—')],['Eventos',s.events.length]].forEach(([k,v])=>{
  const d=el('div');d.appendChild(el('span',{class:'muted'},k));d.appendChild(el('b',{},String(v)));head.appendChild(d)});
 const sc=document.getElementById('scores');sc.replaceChildren();Object.entries(s.scores).forEach(([k,v])=>{
  const tr=el('tr');tr.appendChild(el('td',{},k));tr.appendChild(el('td',{},String(v)));sc.appendChild(tr)});
 const tb=document.getElementById('trace');tb.replaceChildren();const term=q.value.toLowerCase();let n=0;
 s.events.forEach((e,i)=>{if(cat.value&&e.cat!==cat.value)return;
  if(term&&!(e.name+' '+e.agent+' '+e.reason+' '+e.output).toLowerCase().includes(term))return;n++;
  const tr=el('tr');tr.appendChild(el('td',{},String(i+1)));tr.appendChild(el('td',{},e.name));
  const st=el('td');st.appendChild(el('span',{class:'pill '+e.status},e.status));tr.appendChild(st);
  [e.cat,e.phase,e.agent||e.vehicle,e.domain,e.clock].forEach(v=>tr.appendChild(el('td',{},v)));
  const r=el('td',{class:'reason'},e.reason||e.output);tr.appendChild(r);tb.appendChild(tr)});
 document.getElementById('count').textContent=n+' de '+s.events.length+' eventos';
 try{localStorage.setItem('tfgScenario',sel.value)}catch(e){}}
[sel,cat].forEach(x=>x.addEventListener('change',render));q.addEventListener('input',render);
try{const v=localStorage.getItem('tfgScenario');if(v&&DATA.scenarios.some(s=>s.id===v))sel.value=v}catch(e){}
render();
"""


def build(dataset: Path, demo: Path, chain: Path, seq: Path, outcome: Path, batch: Path) -> str:
    norm = telemetry.normalize(telemetry.load_run(dataset, *H2))
    from observability.obs import trajectory_report
    rep = trajectory_report.build(dataset, *H2)
    out = json.loads(outcome.read_text())
    b = json.loads(batch.read_text())
    scenarios = _scenarios(seq, "Secuencia del supervisor (14)") + _scenarios(chain, "Cadena tarjeta → rover (8)") + \
        _scenarios(demo, "Demo de misiones (16)")
    data = {"scenarios": scenarios, "classes": {c["case"]: c["class"] for c in out["cases"]}}
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    leg = ('<div class="legend"><span><i class="sw" style="background:var(--s1)"></i>lecturas grabadas</span>'
           '<span><i class="sw" style="background:var(--s2)"></i>objetivos ordenados (discontinuo)</span></div>')
    steps = "".join(f"<li><b>{escape(n)}</b> {escape(t)} <span class='pill'>{p}</span></li>" for n, t, p in STEPS)
    cls_rows = [(c, p["cases"], p.get("expectation_met", ""), p.get("otel_error_spans", ""),
                 p.get("authorization_granted", "")) for c, p in out["per_class"].items()]
    batch_rows = [(x["run_id"][:8], x["position_reads"], x["nav_reads"], f"{x['cross_track_rmse_m']:.3f}",
                   f"{x['cross_track_max_m']:.3f}", f"{x['cruise_mean_m']:.3f}", x["arrival_errors_m"],
                   "no identificable" if not x["takeoff_step_identifiable"] else "identificable") for x in b["runs"]]
    total = len(scenarios)
    passed = sum(s["pass"] for s in scenarios)
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TFG Mission Explorer</title><style>{CSS}</style></head><body><main>
<h1>TFG: sistema multiagente de misiones dron + rover</h1>
<p class="sub">Demo <b>offline</b>: código real del TFG, percepción y ejecución <b>sintéticas</b>, LLM de prueba. La única telemetría
<b>real</b> es la del SITL H2 (24/10). Ninguna actuación real; ninguna autorización concedida. {passed}/{total} escenarios con el resultado fijado de antemano.</p>
<nav class="tabs" role="tablist">
<button data-tab="arq">Arquitectura</button><button data-tab="flujo">Flujo</button><button data-tab="esc">Escenarios y trazas</button>
<button data-tab="h2">Vuelo H2 (real)</button><button data-tab="met">Métricas</button><button data-tab="eva">Evaluación</button></nav>
<section class="tab" id="arq"><h2>Arquitectura</h2>{_arch_svg()}
<p class="legend2 muted"><span>— código real ejecutado offline</span><span>- - sintético (fixture o doble)</span>
<span>··· lifecycle J4: no conectado; las herramientas operativas solo pueden pasarle la petición</span></p>
<p>La <b>puerta de capacidades</b> comprueba en cada invocación: sesión firmada, identidad (sin suplantación), misión e intento,
herramienta conocida, rol, argumentos (rechazo, nunca recorte) y presupuesto. Las operativas nunca se ejecutan aquí.</p></section>
<section class="tab" id="flujo"><h2>Flujo de la secuencia del supervisor</h2><ol class="tl">{steps}</ol>
<p class="muted">Planificación, autorización y ejecución son fases separadas: la autorización real nunca se concede; los dobles
tienen un alcance explícito OFFLINE_DOUBLE. Los vuelos no son concurrentes (mutex real de un vuelo).</p></section>
<section class="tab" id="esc"><h2>Escenarios y trazas</h2>
<div class="row"><label>Escenario <select id="scenario"></select></label>
<label>Categoría <select id="cat"><option value="">todas</option><option>PLANNING</option><option>DECISION</option>
<option>EXECUTION</option><option>TELEMETRY_OBSERVED</option><option>RESULT_INFERRED</option><option>ERROR</option>
<option>INCONCLUSIVE</option></select></label><label>Buscar <input id="q" type="search" placeholder="nombre, agente, motivo"></label>
<span id="count" class="muted"></span></div>
<div class="kpi" id="shead"></div>
<details><summary>Puntuaciones de evaluación (Opik, local)</summary><table><tbody id="scores"></tbody></table></details>
<div class="scroll"><table><thead><tr><th>#</th><th>Evento</th><th>Estado</th><th>Categoría</th><th>Fase</th><th>Agente/vehículo</th>
<th>Dominio</th><th>Reloj</th><th>Motivo / salida</th></tr></thead><tbody id="trace"></tbody></table></div></section>
<section class="tab" id="h2"><h2>Vuelo SITL H2 (datos reales grabados, run {escape(H2[1][:8])})<span class="badge">SITL_RECORDED</span></h2>
<div class="grid"><section><h2>Trayectoria</h2>{leg}{toni_view.trajectory_panel(norm)}</section>
<section><h2>Altitud</h2>{leg}{toni_view.altitude_panel(norm)}</section>
<section><h2>Error lateral por lectura</h2>{toni_view.tracking_panel(norm)}
<p class="muted">RMSE {rep['lateral_error']['rmse_m']:.2f} m, máximo {rep['lateral_error']['max_m']:.2f} m.</p></section></div>
<p class="muted">Límites: {escape('; '.join(rep['limits']))}.</p></section>
<section class="tab" id="met"><h2>Métricas</h2><h3>Clases de resultado (escenarios offline)</h3>
{toni_view._table(("clase", "casos", "esperado cumplido", "spans OTel en ERROR", "autorizaciones concedidas"), cls_rows)}
<h3>Trayectorias registradas (método UAVbook, todas las del dataset)</h3>
{toni_view._table(("run", "lecturas", "lecturas en navegación", "RMSE lateral (m)", "máx. lateral (m)", "crucero medio (m)",
                   "errores de llegada (m)", "escalón de despegue"), batch_rows)}
<p class="muted">Agregado: {b['pooled']['nav_reads']} lecturas de navegación, RMSE {b['pooled']['cross_track_rmse_m']:.3f} m.
{len(b['executions_without_trajectory'])} ejecuciones del dataset solo tienen eventos (preflight): no se rellenan.</p></section>
<section class="tab" id="eva"><h2>Evaluación</h2>
<p>Cada escenario se exporta a OTLP/JSON y a cuerpos Opik locales (validados contra el SDK oficial). El emisor Opik está en
<b>dry-run obligatorio</b>: sin credenciales, sin conexión, envío real deshabilitado en el código.</p>
<p>En «Escenarios y trazas», «Puntuaciones» muestra las puntuaciones de cada caso (decisión correcta, reimportación idempotente,
error capturado, latencia medida del código offline).</p></section>
</main><script type="application/json" id="data">{payload}</script><script>{JS}</script></body></html>
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    for name in ("--dataset", "--demo-run", "--chain-run", "--sequence-run", "--outcome", "--batch", "--out"):
        ap.add_argument(name, type=Path, required=True)
    a = ap.parse_args(argv)
    if a.out.exists() and any(a.out.iterdir()):
        raise SystemExit("--out must be new or empty")
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "mission_explorer.html").write_text(build(a.dataset, a.demo_run, a.chain_run, a.sequence_run, a.outcome, a.batch))
    print(a.out / "mission_explorer.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
