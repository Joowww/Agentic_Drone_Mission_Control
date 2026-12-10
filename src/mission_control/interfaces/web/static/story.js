// Read-only view of recorded missions. Every value shown comes from /api/stories/<id> (recorded evidence).
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "—").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const short = (h, n = 12) => (h ? esc(String(h).slice(0, n)) + "…" : "—");
const hm = (u) => (u ? esc(String(u).slice(11, 23)) : "—");
const BASE_COLORS = {drone_01: "#0f9d58", drone_02: "#d97706", rover_01: "#7c3aed"};
const SPARE_COLORS = ["#2563eb", "#db2777", "#0891b2", "#65a30d", "#dc2626", "#9333ea", "#ca8a04", "#475569"];
const COLORS = new Proxy(BASE_COLORS, {get: (t, v) => t[v] || SPARE_COLORS[(parseInt(String(v).replace(/\D/g, "") || "0", 10)) % SPARE_COLORS.length]});
let current = null, timer = null;

async function get(url) { const r = await fetch(url); if (!r.ok) throw new Error(url + " " + r.status); return r.json(); }

async function init() {
  const list = await get("/api/stories");
  const opt = (s) => `<option value="${esc(s.id)}">${s.demo ? esc(s.demo) : `[${esc(s.presentation === "GENERATIVE_PLANNING" ? "LLM" : s.mode)}] ${esc(s.title)}`} — ${esc(s.status)}</option>`;
  const OBSP = ["OBSERVATION_TIMELINE", "ADAPTATION_COMPARE", "PLAN_HOLD"];
  const obs = list.filter((s) => OBSP.includes(s.presentation) && s.presentation !== "PLAN_HOLD");
  const holds = list.filter((s) => s.presentation === "PLAN_HOLD");
  $("#pick").innerHTML = `<optgroup label="Demo para Toni">${list.filter((s) => s.demo).map(opt).join("")}</optgroup>
    <optgroup label="Observación y adaptación (tfg.mission-observation/1 + motor de adaptación)">${obs.map((s) => `<option value="${esc(s.id)}">[${esc(s.mode)}] ${esc(s.title)}</option>`).join("")}</optgroup>
    <optgroup label="Retención del plan (tfg.plan-hold/1)">${holds.map((s) => `<option value="${esc(s.id)}">[${esc(s.mode)}] ${esc(s.title)} — ${esc(s.status)}</option>`).join("")}</optgroup>
    <optgroup label="Todas las evidencias registradas">${list.filter((s) => !s.demo && !OBSP.includes(s.presentation)).map(opt).join("")}</optgroup>`;
  const want = new URLSearchParams(location.search).get("story");
  if (want) $("#pick").value = want;
  $("#pick").onchange = () => { history.replaceState(null, "", "?story=" + encodeURIComponent($("#pick").value)); load(); };
  $("#download").onclick = () => {
    if (!current) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(current, null, 2)], {type: "application/json"}));
    a.download = current.id + ".story.json"; a.click();
  };
  load();
}

async function load() {
  clearInterval(timer);
  current = await get("/api/stories/" + encodeURIComponent($("#pick").value));
  const b = $("#banner");
  const gen = ["GENERATIVE_PLANNING", "BENCHMARK", "STRATEGY_BENCHMARK"].includes(current.presentation);
  b.className = "banner " + (gen ? current.presentation : current.mode);
  const kind = current.planning_kind ? ` <span class="cls ${esc(current.planning_kind)}">${T("planificación")}: ${esc(current.planning_kind)}</span>` : "";
  const replay = current.presentation === "RECORDED_EVIDENCE_REPLAY" ? ` <span class="cls REPLAY">REPLAY</span>` : "";
  b.innerHTML = `<span class="ev ${esc(current.mode)}">${esc(current.mode)}</span>${replay}${kind} ${esc(current.banner)}`;
  $("#main").innerHTML = current.presentation === "RECORDED_EVIDENCE_REPLAY" ? flight(current)
    : current.presentation === "GENERATIVE_PLANNING" ? generative(current)
    : current.presentation === "BENCHMARK" ? benchmark(current)
    : current.presentation === "STRATEGY_BENCHMARK" ? strategy(current)
    : current.presentation === "OBSERVATION_TIMELINE" ? observation(current)
    : current.presentation === "ADAPTATION_COMPARE" ? adaptCompare(current)
    : current.presentation === "PLAN_HOLD" ? holdView(current) : stages(current);
  if (current.trajectories) setupMap(current);
}

// ------------------------------------------------------------------------------------------ REAL_SITL flight
function flight(s) {
  const vids = Object.keys(s.vehicles);
  return `
  <section class="card"><h2>1 · Petición del usuario</h2><p>«${esc(s.request)}»</p>
    <p class="small muted">${T("Misión")} ${esc(s.mission_id)} · ${T("ejecución")} ${esc(s.execution_id)} · ${T("manifiesto")} <span class="mono">${short(s.manifest_sha256, 16)}</span> · ${esc(s.inference)}</p></section>
  <section class="card"><h2>2 · Agentes y mensajes registrados</h2><div class="agents">${s.agents.map((a) => `
    <div class="agent ${esc(a.role)}"><b>${esc(a.name)}</b><div class="small muted">${esc(a.role)}</div>
    <div class="small">${T("enviados {a} · recibidos {b}", {a: a.messages_sent, b: a.messages_received})}</div>
    <div class="small muted">${esc(a.decision_kind.join(", "))}</div></div>`).join("")}</div>
    <p class="small muted">${T("Regla del coordinador")}: ${esc(s.coordinator_rule)}. ${T("Dependencia del manifiesto")}: ${s.dependencies.map((d) => `${esc(d.task_id)} ${T("después de")} ${esc(d.after)} (${esc(d.condition)})`).join("; ")}.</p></section>
  <section class="card"><h2>3 · Trazabilidad por vehículo: quién propuso, quién validó, quién aprobó, quién ejecutó</h2>
    <div class="vehicles">${vids.map((v) => chain(v, s.vehicles[v])).join("")}</div></section>
  <section class="card"><h2>4 · Trayectorias: planificada (discontinua) y ejecutada (MAVLink GLOBAL_POSITION_INT del tlog)</h2>
    <div id="player"><button id="play">▶ Reproducir</button> <span id="clock" class="mono"></span>
    <span class="small muted"> reproducción de la telemetría registrada (×4), no es en directo</span></div>
    <input id="scrub" type="range" min="0" max="1000" value="1000"><svg id="map" viewBox="0 0 900 520"></svg>
    <div class="legend">${vids.map((v) => `<span style="color:${COLORS[v]}">■ ${esc(v)}</span>`).join("")}
    <span>- - planificada</span><span>— ejecutada</span><span>○ waypoint (distancia mínima)</span></div></section>
  <section class="card"><h2>5 · Estado y velocidades por vehículo</h2><div class="vehicles">${vids.map((v) => vehicle(v, s.vehicles[v])).join("")}</div></section>
  <section class="card"><h2>6 · Línea temporal correlacionada (UTC)</h2>
    <p class="small muted">Mensajes de agentes, revalidación, aprobaciones del operador, decisiones del coordinador y transiciones MAVLink leídas del tlog. Filtrar:
    <select id="flt"><option value="">todo</option>${["supervisor", "drone", "rover", "validator", "operator", "coordinator", "mavlink"].map((l) => `<option>${l}</option>`).join("")}</select></p>
    <div style="max-height:420px;overflow:auto"><table id="tl">${timeline(s.timeline, "")}</table></div>
    <p class="small muted">${esc(s.clock_note)}</p></section>
  <section class="card"><h2>${T("7 · Métricas ({k}, registradas)", {k: esc(s.metrics.data_kind)})}</h2><div class="grid"><div>
    <table><tr><th>Fase</th><th>Inicio</th><th>Fin</th><th>s</th></tr>${s.metrics.phases.map((p) => `<tr><td>${esc(p.phase)}</td><td class="mono">${hm(p.start)}</td><td class="mono">${hm(p.end)}</td><td>${esc(p.duration_s)}</td></tr>`).join("")}</table>
    <p class="small">Latencia de la dependencia (último RESULT de dron → EXECUTE del rover): <b>${esc(s.metrics.dependency_latency_s.last_drone_result_to_rover_execute)} s</b> · ${T("comandos entregados {a} · rechazados {b} · rechazos de aprobación {c}", {a: esc(s.metrics.commands_delivered), b: esc(s.metrics.commands_refused.length), c: esc(s.metrics.rejections.length)})}</p></div><div>
    <table><tr><th>Vehículo</th><th>Resultado</th><th>v máx / límite</th><th>error WP máx</th><th>WP</th><th>s</th></tr>${Object.entries(s.metrics.vehicles).map(([v, m]) => `<tr><td>${esc(v)}</td><td>${esc(m.status)}</td><td>${esc(m.max_speed_mps)} / ${esc(m.speed_limit_mps)}</td><td>${esc(m.max_waypoint_error_m)} m</td><td>${esc(m.waypoints_reached)}</td><td>${esc(m.duration_s)}</td></tr>`).join("")}</table>
    <p class="small">Global: <span class="badge ${esc(s.metrics.global)}">${esc(s.metrics.global)}</span> · backend ${esc(s.metrics.execution_backend)}</p></div></div></section>
  <section class="card"><h2>8 · Verificación, evidencias y hashes</h2>
    <p>sitl_verify: <b class="${s.verification.sitl_verify.verified ? "ok" : "bad"}">${T(s.verification.sitl_verify.verified ? "verificado" : "NO verificado")}</b> · ${T("{n} comprobaciones", {n: esc(s.verification.sitl_verify.checks)})} · ${T("fallidas")}: ${esc(s.verification.sitl_verify.failed.join(", ") || T("ninguna"))}</p>
    <table>${s.verification.seals.map((x) => `<tr><td class="mono">${esc(x.folder)}</td><td>${T("{n} archivos sellados", {n: x.files})}</td><td class="${x.verified ? "ok" : "bad"}">${x.verified ? T("SHA256SUMS verificado") : T("discrepancias") + ": " + esc(x.mismatches.join(", "))}</td></tr>`).join("")}</table>
    <table>${vids.map((v) => `<tr><td>${esc(v)}</td><td class="mono">plan ${short(s.vehicles[v].plan_sha256, 16)}</td><td class="${s.vehicles[v].plan_hash_chain_ok ? "ok" : "bad"}">${T("manifiesto = aprobación = ejecutado")}: ${T(s.vehicles[v].plan_hash_chain_ok ? "sí" : "NO")}</td><td class="small mono">${esc(Object.keys(s.vehicles[v].evidence_sha256 || {}).join(", "))}</td></tr>`).join("")}</table>
    <p class="small muted">${T("Fuentes")}: ${esc(s.sources.planning)} · ${esc(s.sources.flight)} · ${T("Opik (dry-run, no enviado)")}: ${esc(s.exports_reused.planning_opik_dry_run)}, ${esc(s.exports_reused.execution_opik_dry_run)}</p></section>`;
}

function chain(v, x) {
  const c = x.chain, p = c.proposal || {}, val = c.supervisor_validation || {};
  return `<div class="agent ${v.startsWith("rover") ? "rover" : "drone"}"><h3>${esc(v)} · ${esc(x.vehicle_class)} · SYSID ${esc(x.sysid)}</h3><table class="chain small">
    <tr><td>Tarea delegada a</td><td>${esc(c.delegated_to.join(", "))} (${T("{n} delegaciones", {n: c.delegations.length})})</td></tr>
    <tr><td>Plan propuesto por</td><td><b>${esc(c.proposed_by)}</b> · ${esc(c.proposal_task_id)} · ${esc(p.status)}${p.points ? " · " + esc(p.points.join("→")) : ""}${p.length_m ? " · " + esc(p.length_m) + " m" : ""}</td></tr>
    <tr><td>Validación del Supervisor</td><td>${esc(val.validator)} · ${T("global")} ${esc(val.global_validation)} · ${T("vehículo")} ${esc((val.vehicle_validation || {}).status)}</td></tr>
    <tr><td>Decisión del Supervisor</td><td>${esc((c.supervisor_decision || {}).decision)}</td></tr>
    <tr><td>Revalidación offline</td><td class="mono">${short(c.offline_revalidation_message_id)}</td></tr>
    <tr><td>Validadores</td><td>${c.validators.map(esc).join("<br>")}</td></tr>
    <tr><td>Aprobación</td><td>${esc(c.approved_by.id)} (${esc(c.approved_by.role)}) · <span class="mono">${short(c.approval_id)}</span></td></tr>
    <tr><td>Coordinador</td><td>${esc(c.coordinator.join(" → "))}</td></tr>
    <tr><td>Ejecutado por</td><td>${esc(c.executed_by)}</td></tr>
    <tr><td>Evidencia de finalización</td><td>${c.completion_evidence.map(esc).join("<br>")}</td></tr></table></div>`;
}

function vehicle(v, x) {
  const pct = Math.min(100, (100 * (x.max_speed_mps || 0)) / (x.speed_limit_mps || 1));
  return `<div class="agent ${v.startsWith("rover") ? "rover" : "drone"}"><h3>${esc(v)} <span class="badge ${esc(x.status)}">${esc(x.status)}</span></h3>
    <div class="small">${T("Finalización")}: <b>${esc(x.completion || T("no aplica (rover)"))}</b> · ${T("modo final")} ${esc(x.final_mode)} · ${T("armado")} ${esc(x.final_armed)}</div>
    <div class="small">${T("v máx {a} m/s de {b}", {a: esc(x.max_speed_mps), b: esc(x.speed_limit_mps)})} (${esc(x.speed_compliance)})</div><div class="bar"><span style="width:${pct}%"></span></div>
    <div class="small">${T("recorrido")} ${esc(x.path_m)} m · ${esc(x.duration_s)} s · ${T("altura máx")} ${esc(x.max_alt_m)} m</div>
    <div class="small">${T("Admisión en vivo")}: ${x.admission ? `${T("problemas")} ${esc(JSON.stringify(x.admission.problems))} · SYSID ${esc(x.admission.heartbeat_sysid)} · GPS ${esc(x.admission.gps_fix)}` : "—"}</div>
    <table class="small"><tr><th>WP</th><th>tipo</th><th>dist. mín</th><th>v máx</th><th>≤ límite</th></tr>${x.waypoints.map((w) => `<tr><td>${w.step}</td><td>${esc(w.kind)}</td><td>${esc(w.closest_m)} m</td><td>${esc(w.max_speed_mps)}</td><td class="${w.within_absolute_limit === false ? "bad" : "ok"}">${T(w.within_absolute_limit === false ? "no" : "sí")}</td></tr>`).join("")}</table>
    <div class="small muted">${T("Modos (tlog)")}: ${x.modes.map((m) => `${hm(m.utc)} ${esc(m.mode)}${m.armed ? "·" + T("armado") : ""}`).join(" → ")}</div></div>`;
}

function timeline(rows, lane) {
  return `<tr><th>UTC</th><th>capa</th><th>evento</th><th>de → a</th><th>vehículo / tarea</th><th>estado</th><th>plan</th></tr>` + rows.filter((e) => !lane || e.lane === lane).map((e) => `
    <tr><td class="mono">${hm(e.utc)}</td><td><span class="lane ${esc(e.lane)}">${esc(e.lane)}</span></td><td>${esc(e.kind)}</td>
    <td class="small">${e.from ? esc(e.from) + " → " + esc(e.to) : ""}</td><td class="small">${esc(e.vehicle_id || "")} ${esc(e.task_id || "")}</td>
    <td class="small">${e.status == null ? "" : esc(typeof e.status === "object" ? JSON.stringify(e.status) : e.status)}</td><td class="mono">${e.plan_sha256 ? short(e.plan_sha256, 8) : ""}</td></tr>`).join("");
}

// ---------------------------------------------------------------------------------------------- map + player
function setupMap(s) {
  $("#flt").onchange = () => { $("#tl").innerHTML = timeline(s.timeline, $("#flt").value); };
  const pts = Object.values(s.trajectories).flatMap((t) => [...t.planned, ...t.executed, t.home]);
  const xs = pts.map((p) => p.east_m), ys = pts.map((p) => p.north_m);
  const [x0, x1, y0, y1] = [Math.min(...xs) - 4, Math.max(...xs) + 4, Math.min(...ys) - 4, Math.max(...ys) + 4];
  const k = Math.min(860 / (x1 - x0), 480 / (y1 - y0));
  const X = (e) => 20 + (e - x0) * k, Y = (n) => 500 - (n - y0) * k;
  const times = Object.values(s.trajectories).flatMap((t) => t.executed.map((p) => Date.parse(p.utc)));
  const [t0, t1] = [Math.min(...times), Math.max(...times)];
  let svg = `<text x="20" y="16" class="m-ink" font-size="11">${T('escala: {px} px = 10 m · norte arriba', {px: (10 * k).toFixed(0)})}</text>`;
  for (const [v, t] of Object.entries(s.trajectories)) {
    const col = COLORS[v];
    const plan = [t.home, ...t.planned].map((p) => `${X(p.east_m).toFixed(1)},${Y(p.north_m).toFixed(1)}`).join(" ");
    svg += `<polyline points="${plan}" fill="none" stroke="${col}" stroke-width="1.5" stroke-dasharray="6 5" opacity="0.8"/>`;
    svg += `<polyline id="ex-${v}" fill="none" stroke="${col}" stroke-width="2.5"/>`;
    t.planned.forEach((p, i) => { if (p.kind !== "TAKEOFF") {
      const w = s.vehicles[v].waypoints.find((q) => q.step === i + 1) || {};
      svg += `<circle cx="${X(p.east_m)}" cy="${Y(p.north_m)}" r="6" fill="none" stroke="${col}"/><text x="${X(p.east_m) + 8}" y="${Y(p.north_m) - 6}" fill="${col}" font-size="11">${w.closest_m != null ? esc(w.closest_m) + " m" : esc(p.kind)}</text>`;
    }});
    svg += `<circle id="pos-${v}" r="7" fill="${col}"/><text id="lab-${v}" class="m-ink" font-size="11"></text>`;
  }
  $("#map").innerHTML = svg;
  const draw = (frac) => {
    const now = t0 + frac * (t1 - t0);
    $("#clock").textContent = new Date(now).toISOString().slice(11, 23) + " " + T("UTC (registrado)");
    for (const [v, t] of Object.entries(s.trajectories)) {
      const seen = t.executed.filter((p) => Date.parse(p.utc) <= now);
      $("#ex-" + v).setAttribute("points", seen.map((p) => `${X(p.east_m).toFixed(1)},${Y(p.north_m).toFixed(1)}`).join(" "));
      const last = seen[seen.length - 1] || t.executed[0];
      $("#pos-" + v).setAttribute("cx", X(last.east_m)); $("#pos-" + v).setAttribute("cy", Y(last.north_m));
      const lab = $("#lab-" + v); lab.setAttribute("x", X(last.east_m) + 9); lab.setAttribute("y", Y(last.north_m) + 14);
      const f = (x, n) => (Math.abs(x) < 0.05 ? 0 : x).toFixed(n);
      lab.textContent = `${v} ${f(last.alt_m, 1)} m · ${f(last.speed_mps, 2)} m/s`;
    }
  };
  $("#scrub").oninput = () => draw($("#scrub").value / 1000);
  $("#play").onclick = () => {
    clearInterval(timer); let f = 0; const step = 4 * 100 / (t1 - t0);
    timer = setInterval(() => { f = Math.min(1, f + step); $("#scrub").value = f * 1000; draw(f); if (f >= 1) clearInterval(timer); }, 100);
  };
  draw(1);
}

// ------------------------------------------------------------------------------------ generative planning (LLM)
const LEGEND = `<p class="small">Clases: <span class="cls REAL_LLM_INFERENCE">REAL_LLM_INFERENCE</span> respuesta real del modelo ·
  <span class="cls HEURISTIC">HEURISTIC</span> regla o heurística del agente · <span class="cls DETERMINISTIC_VALIDATION">DETERMINISTIC_VALIDATION</span> validador ·
  <span class="cls SYNTHETIC_MODEL_FIXTURE">SYNTHETIC_MODEL_FIXTURE</span> control sintético · <span class="cls MODEL_INFERENCE_ERROR">MODEL_INFERENCE_ERROR</span> fallo registrado</p>`;

function generative(s) {
  const vids = Object.keys(s.vehicles || {});
  const agents = Object.entries(s.calls_per_agent);
  return `
  <section class="card"><h2>1 · Petición y resultado</h2><p>«${esc(s.request)}»</p>
    <p>${T("Estado")}: <span class="badge">${esc(s.status)}</span> · ${T("misión")} ${esc(s.mission_id)} · ${T("manifiesto")} <span class="mono">${short(s.manifest_sha256, 16)}</span> · ${T("origen")}: ${esc(s.origin)} · ${T("fuente")} ${esc(s.sources.run)}</p>
    <p class="small muted">${esc(s.note)}</p></section>
  <section class="card"><h2>2 · Proveedor, modelo y agentes que llamaron al modelo</h2>
    <p>${s.providers.map((p) => `<b>${esc(p.provider)}</b> · ${esc(p.model)}`).join("; ") || T("ninguno")} · ${T("respuestas reales")}: <b>${s.real_model_responses}</b> ·
    ${T("llamadas {a} · válidas {b} · inválidas {c} · errores de proveedor {d}", {a: esc(s.inference_summary.calls), b: esc(s.inference_summary.valid_schema), c: esc(s.inference_summary.invalid_responses), d: esc(s.inference_summary.provider_errors)})} · ${esc(s.inference_summary.duration_s != null ? (+s.inference_summary.duration_s).toFixed(2) : "—")} s</p>
    <div class="agents">${agents.map(([a, n]) => `<div class="agent ${a.startsWith("Supervisor") ? "supervisor" : a.startsWith("Rover") ? "rover" : "drone"}"><b>${esc(a)}</b>
      <div class="small">${n ? `<span class="cls REAL_LLM_INFERENCE">${T("{n} llamadas reales", {n})}</span>` : `<span class="cls HEURISTIC">${T("sin llamadas al modelo")}</span>`}</div></div>`).join("")}</div></section>
  <section class="card"><h2>3 · Propuestas del modelo y qué hizo con ellas la parte determinista</h2>${LEGEND}
    <table class="small"><tr><th>Agente</th><th>Tarea · rev.</th><th>Clase</th><th>Propuesta registrada</th><th>Resultado determinista</th><th>Paso siguiente del Supervisor</th></tr>
    ${s.model_outcomes.map((o) => `<tr><td>${esc(o.agent)}</td><td>${esc(o.task_id)} · ${o.revision}</td><td><span class="cls ${esc(o.class)}">${esc(o.class)}</span></td>
      <td class="mono">${esc(JSON.stringify(o.model_proposal))}${o.consumed_as_intent ? `<br><b>${T("usada como intención (selected-intent.json)")}</b>` : ""}</td>
      <td>${o.deterministic_result ? esc(o.deterministic_result.type + " · " + (o.deterministic_result.status ?? "")) : "—"}</td>
      <td>${o.next_supervisor_step ? esc(o.next_supervisor_step.type + (o.next_supervisor_step.decision ? " · " + o.next_supervisor_step.decision : "")) : "—"}</td></tr>`).join("")}</table></section>
  <section class="card"><h2>4 · Planes resultantes (pendientes de autorización)</h2>
    ${vids.length ? `<table class="small"><tr><th>Vehículo</th><th>Clase</th><th>Tarea</th><th>Validación</th><th>Plan sha256</th></tr>${vids.map((v) => `<tr><td>${esc(v)}</td><td>${esc(s.vehicles[v].vehicle_class)}</td><td>${esc(s.vehicles[v].task_id)}</td><td>${esc(s.vehicles[v].validation)}</td><td class="mono">${short(s.vehicles[v].plan_sha256, 16)}</td></tr>`).join("")}</table>
      <p class="small muted">${T("Dependencias")}: ${esc(JSON.stringify(s.dependencies))}</p>` : `<p>${T("No se generaron planes (rechazo o bloqueo registrado).")}</p>`}</section>
  <section class="card"><h2>5 · Conversación registrada (clasificada)</h2><div style="max-height:420px;overflow:auto"><table class="small">
    <tr><th>#</th><th>UTC</th><th>clase</th><th>tipo</th><th>de → a</th><th>tarea</th><th>contenido registrado</th></tr>
    ${s.messages.map((m) => `<tr><td>${m.sequence}</td><td class="mono">${hm(m.utc)}</td><td><span class="cls ${esc(m.class)}">${esc(m.class)}</span></td><td>${esc(m.kind)}</td><td>${esc(m.from)} → ${esc(m.to)}</td><td>${esc(m.task_id)} · ${m.revision}</td><td class="mono">${esc(JSON.stringify(m.summary)).slice(0, 300)}</td></tr>`).join("")}</table></div></section>
  <section class="card"><h2>6 · Llamadas al modelo (texto de respuesta registrado y hashes)</h2>
    ${s.calls.map((c) => `<div class="small"><b>${esc(c.role)}</b> ${esc(c.task_id)} · rev ${esc(c.revision)} · <span class="cls ${c.data_kind === "MODEL_OUTPUT" ? "REAL_LLM_INFERENCE" : c.status === "PROVIDER_ERROR" ? "MODEL_INFERENCE_ERROR" : "SYNTHETIC_MODEL_FIXTURE"}">${esc(c.data_kind)}</span>
      ${esc(c.status)} · ${esc(c.provider)} → ${esc(c.response_model || c.requested_model)} · ${esc(c.duration_s && c.duration_s.toFixed(2))} s · tokens ${esc(JSON.stringify(c.usage))}
      ${c.error_class ? " · error " + esc(c.error_class) : ""} · ${T("respuesta")} <span class="mono">${short(c.response_sha256)}</span> ${c.response_hash_verified === true ? `<span class="ok">${T("hash verificado")}</span>` : c.response_hash_verified === false ? `<span class="bad">${T("hash NO coincide")}</span>` : ""}
      ${c.response_text ? `<pre class="resp">${esc(c.response_text)}</pre>` : ""}</div>`).join("") || `<p>${T("Sin llamadas.")}</p>`}</section>
  <section class="card"><h2>7 · Evidencia</h2><p class="small">${s.verification.seals.map((x) => `${esc(x.folder)}: ${T("{n} archivos", {n: x.files})}, ${x.verified ? `<span class="ok">${T("sellado y verificado")}</span>` : `<span class="bad">${T("sin sello verificado")}</span>`}`).join("<br>")}</p></section>`;
}

function benchmark(s) {
  const t = s.traceability, maxs = Math.max(...s.table.map((r) => r.median_total_s));
  return `${switcher("llm-benchmark")}<section class="card"><h2>${T("Resultados ({n} ensayos registrados · casos: {c})", {n: s.trials, c: esc(s.cases.join(", "))})}</h2>
    <table class="small"><tr><th>Variante</th><th></th><th>aceptados (TP)</th><th>rechazos (TN)</th><th>FN</th><th>exactitud</th><th>recuperación</th><th>respuestas reales</th><th>tokens prompt/salida</th><th>mediana total</th></tr>
    ${s.table.map((r) => `<tr><td><b>${esc(r.variant)}</b></td><td>${esc(r.description)} ${r.actual_model_responses ? '<span class="cls REAL_LLM_INFERENCE">LLM</span>' : '<span class="cls HEURISTIC">HEURISTIC</span>'}</td>
      <td>${r.tp}/9</td><td>${r.tn}/9</td><td class="${r.fn ? "bad" : ""}">${r.fn}</td><td>${(+r.accuracy).toFixed(3)}</td><td>${esc(r.recovery_rate)}</td><td>${r.actual_model_responses}</td><td>${esc(r.prompt_tokens ?? "—")} / ${esc(r.completion_tokens ?? "—")}</td>
      <td><div class="barh" style="width:${Math.max(2, 140 * r.median_total_s / maxs)}px"></div>${r.median_total_s.toFixed(3)} s</td></tr>`).join("")}</table>
    <ul>${s.reading.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></section>
  <section class="card"><h2>Trazabilidad de las respuestas reales</h2><table class="small">
    <tr><td>Filas de métricas por llamada</td><td>${t.service_metric_rows} (${T("únicas")} ${t.unique_call_ids}) · ${T("todas MODEL_OUTPUT")}: ${T(t.all_model_output ? "sí" : "NO")} · ${T("modelo")} ${esc(t.response_models.join(", "))}</td></tr>
    <tr><td>Por variante</td><td>${esc(JSON.stringify(t.per_variant))}</td></tr>
    <tr><td>Ensayos copiados a la demo</td><td>${T("{n} llamadas, todas presentes en el benchmark", {n: t.demo_trial_calls})}: ${T(t.demo_calls_in_benchmark ? "sí" : "NO")} · ${T("hashes de respuesta verificados")}: ${T(t.demo_response_hashes_verified ? "sí" : "NO")}</td></tr>
    <tr><td>Archivo completo de los 72 ensayos (fuera de Git)</td><td class="mono">${esc(t.raw_archive.sha256)} · ${esc(t.raw_archive.bytes)} bytes · ${T("{n} ensayos", {n: esc(t.raw_archive.trial_count)})}</td></tr>
    <tr><td>Sello</td><td>${s.verification.seals.map((x) => `${esc(x.folder)}: ${T("{n} archivos", {n: x.files})}, ${T(x.verified ? "verificado" : "NO verificado")}`).join("")}</td></tr></table>
    <p class="small muted">Benchmark ≠ pruebas unitarias: las pruebas comprueban contratos; el benchmark mide comportamiento con respuestas reales.</p></section>
  ${figures("benchmark", s.figures)}`;
}

function switcher(active) {
  const b = (id, label) => id === active ? `<b>${label}</b>` : `<a href="?story=${id}" onclick="event.preventDefault();$('#pick').value='${id}';$('#pick').onchange()">${label}</a>`;
  return `<section class="card small">${T("Evaluación")}: ${b("llm-benchmark", T("D1 · benchmark anterior (A–D, 6 escenarios, 72 ensayos)"))} · ${b("llm-strategy-benchmark", T("D2 · evaluación ampliada (A–E, 7 + 2 casos)"))}
    <span class="muted"> — ${T("experimentos distintos, con sus propios denominadores; no se suman.")}</span></section>`;
}

function figures(which, names) {
  return names && names.length ? `<section class="card"><h2>Gráficas originales del experimento (sin modificar)</h2>
    ${names.map((n) => `<figure style="margin:8px 0"><img src="/api/figures/${which}/${encodeURIComponent(n)}" style="max-width:100%;background:#fff;border-radius:6px"><figcaption class="small muted">${esc(n)}</figcaption></figure>`).join("")}</section>` : "";
}

function strategy(s) {
  const V = "ABCDE", r = s.responses;
  const pct = (w) => `[${(+w[0]).toFixed(3)}; ${(+w[1]).toFixed(3)}]`;
  const cell = (x) => x ? `<td class="${x.correct ? "ok" : "bad"}">${x.correct ? "✔" : "✘"} ${esc(Object.entries(x.observed).map(([k, n]) => k + "×" + n).join(" "))}</td>` : "<td>—</td>";
  return `${switcher("llm-strategy-benchmark")}
  <section class="card"><h2>Cinco estrategias (primera repetición de cada caso único)</h2>
    <table class="small"><tr><th></th><th>Estrategia</th><th>factibles completos</th><th>IC Wilson 95 %</th><th>negativos rechazados</th><th>exactitud binaria</th><th>respuestas Qwen nuevas</th><th>reutilizadas (benchmark anterior)</th><th>tokens entrada/salida</th></tr>
    ${s.table.map((t) => `<tr><td><b>${t.variant}</b></td><td>${esc(t.description)} ${t.uses_model ? '<span class="cls REAL_LLM_INFERENCE">LLM</span>' : '<span class="cls HEURISTIC">HEURISTIC</span>'}</td>
      <td><b>${t.plan_correct}/${t.plan_total}</b></td><td>${pct(t.plan_wilson95)}</td><td>${t.reject_correct}/${t.reject_total}</td><td>${(+t.binary_accuracy).toFixed(3)} ${pct(t.binary_wilson95)}</td>
      <td>${t.new_model_responses}</td><td>${t.reused_model_responses}</td><td>${esc(t.tokens.prompt_tokens)} / ${esc(t.tokens.completion_tokens)}</td></tr>`).join("")}</table>
    <p class="small">${T("Respuestas reales: {a} nuevas + {b} reutilizadas = {c} en esta matriz · {d} en el benchmark anterior", {a: r.new_real, b: r.reused_in_this_matrix, c: r.in_this_matrix, d: r.previous_benchmark_real})} · <b>${T("{n} distintas en total", {n: r.distinct_real_overall})}</b>. ${esc(r.note)}</p>
    <ul>${s.reading.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></section>
  <section class="card"><h2>Resultado por caso y estrategia (resultados observados en todas las repeticiones; ✔/✘ según el criterio del caso)</h2>
    <table class="small"><tr><th>Caso</th><th>esperado</th>${[...V].map((v) => `<th>${v}</th>`).join("")}<th>criterio</th></tr>
    ${[...s.plan_cases, ...s.reject_cases].map((c) => `<tr><td>${esc(c)}</td><td>${esc(s.matrix[c].expected)}</td>${[...V].map((v) => cell(s.matrix[c].results[v])).join("")}<td class="muted">${esc(s.matrix[c].criterion)}</td></tr>`).join("")}</table></section>
  <section class="card"><h2>Donde el LLM falla y la heurística acierta</h2><table class="small"><tr><th>Caso</th><th>LLM incorrecto</th><th>heurística correcta</th><th>criterio</th></tr>
    ${s.llm_fails_heuristic_right.map((x) => `<tr><td>${esc(x.case)}</td><td class="bad">${esc(x.llm_wrong.join(", "))}</td><td class="ok">${esc(x.heuristic_right.join(", "))}</td><td>${esc(x.criterion)}</td></tr>`).join("")}</table>
    <h3>Donde la heurística falla</h3><table class="small"><tr><th>Caso</th><th>heurística incompleta</th><th>correctas</th><th>control léxico sin modelo</th></tr>
    ${s.heuristic_fails.map((x) => `<tr><td>${esc(x.case)}</td><td class="bad">${esc(x.heuristic_wrong.join(", "))}</td><td class="ok">${esc(x.right.join(", "))}</td>
      <td>${esc(s.lexical_control.status)} · ${T(s.lexical_control.external_check.passed ? "comprobación externa superada" : "comprobación externa no superada")} · ${s.lexical_control.total_s.toFixed(3)} s · ${T("{n} llamadas al modelo", {n: s.lexical_control.model_calls})}</td></tr>`).join("")}</table>
    <p class="small"><b>${T("Por eso el 7/7 de la híbrida no demuestra superioridad general:")}</b> ${T("su única ventaja es un caso que una regla determinista también resuelve.")}</p></section>
  <section class="card"><h2>Latencia mediana por caso (bloque nuevo, s) y llamadas al modelo</h2>
    <table class="small"><tr><th>Caso</th>${[...V].map((v) => `<th>${v}</th>`).join("")}</tr>
    ${s.latency.map((l) => `<tr><td>${esc(l.case)}</td>${[...V].map((v) => `<td>${l[v].median_s.toFixed(3)}${l[v].calls ? ` <span class="cls REAL_LLM_INFERENCE">${l[v].calls}</span>` : ""}</td>`).join("")}</tr>`).join("")}</table>
    <p class="small muted">Número morado: llamadas al modelo en ese caso. Host compartido; las latencias no aíslan el coste de coordinación.</p></section>
  ${figures("strategy", s.figures)}
  <section class="card small">${T("Sello")}: ${s.verification.seals.map((x) => `${esc(x.folder)}: ${T("{n} archivos", {n: x.files})}, ${x.verified ? `<span class="ok">${T("verificado")}</span>` : `<span class="bad">${T("NO verificado")}</span>`}`).join("")} · ${T("fuente")} ${esc(s.sources.run)}</section>`;
}

// ------------------------------------------------------------------------------------- observation timelines
const PROV = {LIVE_MAVLINK: "REAL_SITL", REPLAY_RECORDED_SITL: "REPLAY", REPLAY_RECORDED_SIMULATED: "REPLAY",
  OFFLINE_REAL_CODE: "HEURISTIC", SYNTHETIC: "SYNTHETIC_MODEL_FIXTURE"};
const COLS = [["observed", "Evento observado"], ["recipient", "Agente que lo recibe"], ["proposal", "Propuesta de replanificación"],
  ["validation", "Validación"], ["decision", "Aceptación / rechazo"], ["plan", "Plan (versión, id, hash)"],
  ["auth", "Autorización"], ["outcome", "Resultado final"]];

function obsCells(r) {
  const p = r.payload, c = {};
  const brief = (o) => esc(Object.entries(o).filter(([k, v]) => v != null && !["completion_confirmed"].includes(k)).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : v}`).join(" · "));
  if (["MISSION_STATE", "VEHICLE_STATE", "VEHICLE_AVAILABILITY", "EXECUTION_PROBLEM"].includes(r.kind))
    c.observed = `<b class="${r.kind === "EXECUTION_PROBLEM" || p.available === false ? "bad" : ""}">${esc(r.kind)}</b> ${esc(r.vehicle_id || "")}<br>${brief(p)}`;
  if (r.kind === "DELIVERY") c.recipient = `<b>${esc(r.recipient)}</b><br>${esc(p.channel)} → <b>${esc(p.recommendation)}</b>`;
  if (r.kind === "REVISION_PROPOSAL") c.proposal = `<b>${esc(p.proposed_by)}</b>${p.message_type ? " · " + esc(p.message_type) : ""}${p.task ? " " + esc(p.task) : ""}: ${esc(p.change || p.status || "")}`
    + (p.points ? `<br>${esc(p.points.join("→"))}` : "") + (p.pending_air ? `<br>${T("pendientes: aéreos")} ${esc(p.pending_air.join(","))} · ${T("terrestres")} ${esc((p.pending_ground || []).join(","))}` : "")
    + (p.affected ? `<br>${T("afecta")} ${esc(p.affected.join(", "))} · ${esc(p.reason)}` : "") + (p.reasons && p.reasons.length ? `<br><span class="bad">${esc(p.reasons.slice(0, 2).join(" · "))}</span>` : "");
  if (r.kind === "REVISION_DECISION") {
    c.validation = esc((p.validators || []).join(" · ")) + `<br>${esc(p.status)}`;
    c.decision = p.accepted ? `<b class="ok">${T("ACEPTADA")}</b>` : `<b class="bad">${T("RECHAZADA")}</b>`;
  }
  if (r.kind === "PLAN_VERSION") c.plan = `<b>v${r.plan_version}</b> · ${T("manifiesto")} <span class="mono">${short(r.manifest_sha256, 12)}</span><br>${Object.entries(p.vehicles).map(([v, h]) => `${esc(v)} <span class="mono">${short(h, 8)}</span>`).join("<br>")}${p.superseded_by ? `<br><span class="bad">${T("sustituida por")} ${esc(p.superseded_by)} (${esc(p.supersession_reason)})</span>` : ""}`;
  if (r.authorization_required != null) c.auth = r.authorization_required ? `<b>${T("nueva autorización necesaria")}</b>` : T("no necesaria");
  if (r.kind === "OUTCOME") c.outcome = `<b>${esc(p.global)}</b>${p.basis ? "<br>" + esc(p.basis) : ""}${p.note ? `<br><span class="muted">${esc(p.note)}</span>` : ""}`;
  return c;
}

function adaptPanel(a) {
  if (!a) return "";
  const appr = a.previous_approvals || {};
  return `<section class="card"><h2>Ciclo de adaptación (motor real, registrado)</h2><table class="small chain">
    <tr><td>1 · Observación original</td><td>${a.observation.map((o) => `<span class="cls ${PROV[o.provenance] || "HEURISTIC"}">${esc(o.provenance)}</span> <b>${esc(o.vehicle_id)}</b> ${esc(JSON.stringify(o.fields))}${o.has_completion_result ? " · " + T("resultado de ejecución registrado") : ""}${o.derived && Object.keys(o.derived).length ? `<br><span class="muted">${T("derivado")}: ${esc(JSON.stringify(o.derived))}</span>` : ""}`).join("<br>")}</td></tr>
    <tr><td>2 · Vehículo afectado</td><td>${esc(JSON.stringify(a.affected))}</td></tr>
    <tr><td>3 · Tareas completadas / pendientes</td><td class="ok">${esc(a.completed_tasks.join(", ") || "—")}</td></tr>
    <tr><td></td><td>${T("pendientes")}: <b>${esc(a.pending_tasks.join(", ") || "—")}</b></td></tr>
    <tr><td>4 · Supervisor y especialistas consultados</td><td>${esc(a.consulted.join(", "))}</td></tr>
    <tr><td>5 · Alternativas propuestas</td><td>${a.alternatives.map((p) => `<b>${esc(p.proposed_by)}</b> ${esc(p.message_type || "")} ${esc(p.task || "")} · ${esc(p.status || p.change || "")} ${p.points ? esc(p.points.join("→")) : ""}${p.pending_air ? ` · ${T("aéreos pendientes")} ${esc(p.pending_air.join(","))} · ${T("terrestres")} ${esc((p.pending_ground || []).join(","))}` : ""}${p.reasons && p.reasons.length ? `<br><span class="bad">${esc(p.reasons.slice(0, 2).join(" · "))}</span>` : ""}`).join("<br>")}</td></tr>
    <tr><td>6 · Validaciones y rechazos</td><td>${a.validations.map((v) => `<span class="${v.accepted ? "ok" : "bad"}">${v.accepted ? "✔" : "✘"} ${esc(v.status)}</span> ${esc(v.by || "")} ${esc(v.task || "")}${v.reason ? " · " + esc(v.reason) : ""}`).join("<br>")}</td></tr>
    <tr><td>7–8 · Versiones del plan y hashes</td><td>${a.versions.map((v) => `<b>v${v.version}</b> ${T("manifiesto")} <span class="mono">${short(v.manifest_sha256, 16)}</span> · ${Object.entries(v.tasks || {}).map(([k, t]) => `${esc(k)}: ${esc((t.points || []).join("→"))}`).join(" · ")}<br><span class="muted">${Object.entries(v.plans).map(([k, h]) => `${esc(k)} ${short(h, 10)}`).join(" · ")}</span>${v.superseded_by ? ` <span class="bad">· ${T("sustituida por")} ${esc(v.superseded_by)}</span>` : ""}`).join("<br>")}</td></tr>
    <tr><td>9 · Revocación persistente</td><td>${Object.entries(appr).map(([v, b]) => `${esc(v)}: ${T("simulado")} ${b.SIMULATED_ADAPTER.length ? `<span class="bad">${esc(b.SIMULATED_ADAPTER[0].split(":")[0])}</span>` : `<span class="ok">${T("aún válida (v1 no sustituida)")}</span>`} · REAL_SITL <span class="bad">${esc((b.REAL_SITL[0] || "").split(":")[0])}</span>`).join("<br>") || "—"}</td></tr>
    <tr><td>10 · Autorización</td><td>${a.authorization_required ? `<b>${T("nueva autorización independiente necesaria")}</b> (${T("no se ha emitido ninguna")})` : T("no se ha generado una versión nueva que autorizar")}</td></tr>
    <tr><td>11 · Resultado final</td><td><b>${esc(a.result)}</b> · ${esc(a.reason)} · ${T("comandos enviados")}: ${esc(a.commands_sent)}</td></tr></table></section>`;
}

function adaptCompare(s) {
  const C = s.cases;
  const row = (label, f) => `<tr><td>${T(label)}</td>${C.map((c) => `<td>${f(c)}</td>`).join("")}</tr>`;
  return `<section class="card"><h2>${esc(s.title)}</h2><table class="small"><tr><th></th>${C.map((c) => `<th><a href="?story=${esc(c.story_id)}">${esc(c.title)}</a></th>`).join("")}</tr>
    ${row("Vehículo afectado", (c) => esc(JSON.stringify(c.affected)))}
    ${row("Tareas completadas", (c) => esc(c.completed_tasks.join(", ") || "—"))}
    ${row("Tareas pendientes", (c) => esc(c.pending_tasks.join(", ") || "—"))}
    ${row("Alternativas", (c) => c.alternatives.map((p) => `${esc(p.proposed_by)}: ${esc(p.status || T("delegación"))}`).join("<br>") || "—")}
    ${row("Plan v1 (nominal)", (c) => c.versions[0] ? Object.entries(c.versions[0].tasks || {}).map(([k, t]) => `${esc(k)}: ${esc((t.points || []).join("→"))}`).join("<br>") : "—")}
    ${row("Plan v2 (adaptado)", (c) => c.versions[1] ? Object.entries(c.versions[1].tasks || {}).map(([k, t]) => `${esc(k)}: ${esc((t.points || []).join("→"))}`).join("<br>") + `<br><span class="mono">${short(c.versions[1].manifest_sha256, 12)}</span>` : T("sin versión nueva"))}
    ${row("v1 sustituida", (c) => c.versions[0] && c.versions[0].superseded_by ? `<span class="bad">${T("sí (persistente)")}</span>` : T("no"))}
    ${row("Autorización", (c) => c.authorization_required ? `<b>${T("nueva necesaria")}</b>` : "—")}
    ${row("Resultado", (c) => `<b>${esc(c.result)}</b><br>${esc(c.reason)}`)}
    ${row("Comandos enviados", (c) => esc(c.commands_sent))}</table>
    <p class="small muted">${T("Fuente")} ${esc(s.sources.run)} · ${s.verification.seals.map((x) => `${T("sello")} ${T(x.verified ? "verificado" : "NO verificado")} (${x.files})`).join("")}</p></section>`;
}

// tfg.plan-hold/1: four facts that are never merged into one
function holdView(s) {
  const v = s.view, st = v.states, h = v.hold;
  const yes = (b, t) => b ? `<span class="bad">${T("sí")}</span>${t ? " · " + t : ""}` : `<span class="ok">${T("no")}</span>${t ? " · " + t : ""}`;
  const card = (n, label, body, note) => `<div class="card" style="flex:1;min-width:210px"><div class="small muted">${n}</div><h3>${T(label)}</h3><p>${body}</p><p class="small muted">${T(note)}</p></div>`;
  const active = h.status === "ACTIVE" ? yes(true, T("emitida por {by} (entrada {seq})", {by: esc((h.hold.by || {}).id), seq: esc(h.hold.seq)}))
    : h.status === "INVALID" ? `<span class="ok">${T("no")}</span> · <span class="bad">${T("registro inválido")}</span>` : yes(false, esc(h.status));
  const blocked = st.new_start_blocked ? `<span class="bad">${T("sí")}</span>` +
      (st.blocked_by_hold.length ? `<br>${T(h.status === "INVALID" ? "por registro de retención inválido" : "por retención")}: ${esc(st.blocked_by_hold.join(", "))}` : "") +
      (st.blocked_otherwise.length ? `<br>${T("por otros controles")}: ${esc(st.blocked_otherwise.join(", "))}` : "")
    : `<span class="ok">${T("no")}</span>`;
  return `<section class="card"><h2>${esc(s.title)}</h2>
    <p class="small">${T("Alcance")}: ${T("misión")} <span class="mono">${esc(v.scope.mission_id)}</span> · ${T("manifiesto")} <span class="mono">${short(v.scope.manifest_sha256, 16)}</span> · ${T("ejecución")} <span class="mono">${esc(v.scope.execution_id)}</span> · ${T("evaluación de V1")}: <b>${esc(v.assessment_case || "—")}</b> ${esc(v.assessment_v1 || "")}</p>
    <p class="small">${T("Autenticación de operador")}: <b>${esc(st.authentication)}</b></p>
    <div style="display:flex;gap:12px;flex-wrap:wrap">
      ${card("1", "Intervención recomendada", yes(st.intervention_recommended), "evaluación de continuidad de V1 (B o C)")}
      ${card("2", "Retención solicitada", yes(st.hold_requested, st.hold_requested ? `${T("{n} solicitud(es)", {n: h.requests.length})}: ${esc(h.requests.map((r) => r.by.id).join(", "))}` : ""), "una solicitud no tiene efecto")}
      ${card("3", "Retención efectivamente activa", active, "solo con una entrada de operador verificada por el lector")}
      ${card("4", "Nuevo inicio bloqueado", blocked, "check_approval en el momento de cada inicio")}
    </div>
    ${h.problems.length ? `<p class="small bad">${T("Integridad")}: ${esc(h.problems.join(" · "))}</p>` : ""}
    <ul class="small">${v.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></section>
  <section class="card"><h2>Registro persistente (.plan-holds)</h2><table class="small"><tr><th>#</th><th>tipo</th><th>por</th><th>credencial</th><th>caso</th><th>motivo</th><th>hora</th></tr>
    ${v.ledger.map((e) => `<tr><td>${esc(e.seq)}</td><td><b>${esc(e.kind)}</b></td><td>${esc(e.by && e.by.role)} ${esc(e.by && e.by.id)}</td><td>${esc(e.credential || "—")}</td><td>${esc(e.basis_case || "—")}</td><td>${esc(e.reason || "—")}</td><td>${hm(e.at)}</td></tr>`).join("") || `<tr><td colspan="7">${T("sin entradas")}</td></tr>`}</table></section>
  <section class="card"><h2>Comprobación de nuevos inicios</h2><table class="small"><tr><th>vehículo</th><th>respuesta</th></tr>
    ${Object.entries(v.start_checks).map(([k, p]) => `<tr><td>${esc(k)}</td><td>${p.length ? `<span class="bad">${esc(p.join("; "))}</span>` : `<span class="ok">${T("aceptado")}</span>`}</td></tr>`).join("") || `<tr><td colspan="2">${T("no se muestra: ver notas")}</td></tr>`}</table>
    ${v.run ? `<p class="small">${T("Ejecución (adaptador determinista)")}: ${esc(v.run.global)} · ${esc(JSON.stringify(v.run.vehicles))}</p>
      <table class="small"><tr><th>hora</th><th>decisión</th><th>vehículo</th><th>detalle</th></tr>${v.run.decisions.map((d) => `<tr><td>${hm(d.at)}</td><td>${esc(d.decision)}</td><td>${esc(d.vehicle_id)}</td><td>${esc((d.problems || []).join("; ") || d.hold_status || "")}</td></tr>`).join("")}</table>` : ""}
    <p class="small muted">${T("Comandos enviados")}: ${esc(v.commands_sent)} · MAVLink: ${esc(v.mavlink)} · ${T("fuente")} ${esc(s.sources.run)} · ${s.verification.seals.map((x) => `${T("sello")} ${x.verified ? `<span class="ok">${T("verificado")}</span>` : '<span class="bad">NO</span>'} (${x.files})`).join("")}</p></section>`;
}

function observation(s) {
  const vers = s.versions, clock = s.clock_report;
  return `${adaptPanel(s.adaptation)}<section class="card"><h2>${esc(s.title)}</h2>
    <p class="small">${T("Procedencia")}: ${s.provenance.map((p) => `<span class="cls ${PROV[p] || "HEURISTIC"}">${esc(p)}</span>`).join(" ")} ·
      ${T("tipos")} ${esc(JSON.stringify(Object.fromEntries(Object.entries(s.kinds).filter(([, n]) => n))))} ·
      ${T("eventos válidos según el contrato")}: ${Object.keys(s.invalid_events).length ? '<span class="bad">NO</span>' : `<span class="ok">${T("todos")}</span>`} ·
      ${T("hash de la línea temporal")}: ${s.timeline_sha256_ok ? `<span class="ok">${T("verificado")}</span>` : `<span class="bad">${T("NO coincide")}</span>`} ·
      ${s.verification.seals.map((x) => `${T("sello")} ${x.verified ? `<span class="ok">${T("verificado")}</span>` : '<span class="bad">NO</span>'} (${x.files})`).join("")} · ${T("fuente")} ${esc(s.sources.run)}</p></section>
  <section class="card"><h2>Línea temporal correlacionada</h2>
    <p class="small muted">Cada fila es un registro tfg.mission-observation/1; la columna indica su papel. «causa» enlaza con el evento que lo provocó. Reloj: UTC de pared (tlog, decisiones, mensajes); nunca el reloj monotónico del adaptador.</p>
    <div><table class="small"><tr><th>#</th><th>UTC</th><th>procedencia</th><th>causa</th>${COLS.map(([, t]) => `<th>${T(t)}</th>`).join("")}</tr>
    ${s.rows.map((r) => { const c = obsCells(r); return `<tr><td>${r.sequence}</td><td class="mono" style="white-space:nowrap">${esc(String(r.clock.utc || "").slice(11, 23))}<br><span class="muted" style="font-size:10px">${esc(r.clock.source.toLowerCase())}</span></td>
      <td><span class="cls ${PROV[r.provenance] || "HEURISTIC"}">${esc(r.provenance)}</span></td><td>${r.caused_by && r.caused_by.sequence ? `#${r.caused_by.sequence} ${esc(r.caused_by.kind)}` : ""}</td>
      ${COLS.map(([k]) => `<td>${c[k] || ""}</td>`).join("")}</tr>`; }).join("")}</table></div></section>
  <section class="card"><h2>Historial de versiones del plan</h2><table class="small"><tr><th>Versión</th><th>Misión</th><th>Manifiesto</th><th>Planes</th><th>Sustituida por</th><th>Aprobaciones anteriores válidas</th></tr>
    ${vers.map((v) => `<tr><td><b>v${v.plan_version}</b></td><td>${esc((v.source || {}).path)}</td><td class="mono">${short(v.manifest_sha256, 16)}</td>
      <td>${Object.entries(v.payload.vehicles).map(([k, h]) => `${esc(k)} <span class="mono">${short(h, 10)}</span>`).join("<br>")}</td>
      <td class="${v.payload.superseded_by ? "bad" : ""}">${esc(v.payload.superseded_by || "—")}</td><td>${v.payload.previous_approvals_valid === false ? T("no (versión nueva)") : "—"}</td></tr>`).join("")}</table></section>
  ${clock ? `<section class="card"><h2>Correlación temporal (WSL2)</h2><p class="small">${esc(clock.method)}. ${esc(clock.rule)}.</p>
    <table class="small"><tr><th>Vehículo</th><th>pares</th><th>tramo reloj adaptador (s)</th><th>tramo reloj de pared (s)</th><th>divergencia (s)</th><th>ratio</th></tr>
    ${Object.entries(clock.vehicles).map(([v, x]) => `<tr><td>${esc(v)}</td><td>${x.pairs}</td><td>${x.adapter_span_s}</td><td>${x.wall_span_s}</td><td class="bad">${x.divergence_s}</td><td>${x.rate_ratio}</td></tr>`).join("")}</table></section>` : ""}`;
}

// ------------------------------------------------------------------------------- recorded integrated-mode runs
function stages(s) {
  return `<section class="card"><h2>${esc(s.title)} → <span class="badge">${esc(s.status)}</span></h2>
    <p class="small muted">${T("misión")} ${esc(s.mission_id)} · ${T("ejecución")} ${esc(s.execution_id)} · ${esc(s.inference)} · ${T("fuente")} ${esc(s.sources.run)}</p>
    <p class="small">${T("Sello de la carpeta")}: ${s.verification.seals.map((x) => `${T("{n} archivos", {n: x.files})}, ${x.verified ? T("verificado") : T("discrepancias") + " " + esc(x.mismatches.length)}`).join("; ")}</p></section>` +
    s.stages.map((st, i) => `<section class="card"><h3>${i + 1} · ${esc(st.stage)}${st.label ? " · " + esc(st.label) : ""}</h3>${detail(st)}</section>`).join("");
}

function detail(st) {
  const skip = new Set(["stage", "label"]);
  return `<table class="small">${Object.entries(st).filter(([k]) => !skip.has(k)).map(([k, v]) => `<tr><td style="width:22%">${esc(k)}</td><td class="mono">${esc(typeof v === "object" ? JSON.stringify(v).slice(0, 900) : v)}</td></tr>`).join("")}</table>`;
}

init().catch((e) => { $("#main").innerHTML = `<section class="card bad">${esc(e.message)}</section>`; });
