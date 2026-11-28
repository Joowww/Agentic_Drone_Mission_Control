// Read-only view of recorded missions. Every value shown comes from /api/stories/<id> (recorded evidence).
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "—").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const short = (h, n = 12) => (h ? esc(String(h).slice(0, n)) + "…" : "—");
const hm = (u) => (u ? esc(String(u).slice(11, 23)) : "—");
const COLORS = {drone_01: "#fb7185", drone_02: "#f472b6", rover_01: "#f59e0b"};
let current = null, timer = null;

async function get(url) { const r = await fetch(url); if (!r.ok) throw new Error(url + " " + r.status); return r.json(); }

async function init() {
  const list = await get("/api/stories");
  $("#pick").innerHTML = list.map((s) => `<option value="${esc(s.id)}">[${esc(s.mode)}] ${esc(s.title)} — ${esc(s.status)}</option>`).join("");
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
  b.className = "banner " + current.mode;
  b.innerHTML = `<span class="ev ${esc(current.mode)}">${esc(current.mode)}</span> ${esc(current.banner)}`;
  $("#main").innerHTML = current.presentation === "RECORDED_EVIDENCE_REPLAY" ? flight(current) : stages(current);
  if (current.trajectories) setupMap(current);
}

// ------------------------------------------------------------------------------------------ REAL_SITL flight
function flight(s) {
  const vids = Object.keys(s.vehicles);
  return `
  <section class="card"><h2>1 · Petición del usuario</h2><p>«${esc(s.request)}»</p>
    <p class="small muted">Misión ${esc(s.mission_id)} · ejecución ${esc(s.execution_id)} · manifiesto <span class="mono">${short(s.manifest_sha256, 16)}</span> · ${esc(s.inference)}</p></section>
  <section class="card"><h2>2 · Agentes y mensajes registrados</h2><div class="agents">${s.agents.map((a) => `
    <div class="agent ${esc(a.role)}"><b>${esc(a.name)}</b><div class="small muted">${esc(a.role)}</div>
    <div class="small">enviados ${a.messages_sent} · recibidos ${a.messages_received}</div>
    <div class="small muted">${esc(a.decision_kind.join(", "))}</div></div>`).join("")}</div>
    <p class="small muted">Regla del coordinador: ${esc(s.coordinator_rule)}. Dependencia del manifiesto: ${s.dependencies.map((d) => `${esc(d.task_id)} después de ${esc(d.after)} (${esc(d.condition)})`).join("; ")}.</p></section>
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
  <section class="card"><h2>7 · Métricas (${esc(s.metrics.data_kind)}, registradas)</h2><div class="grid"><div>
    <table><tr><th>Fase</th><th>Inicio</th><th>Fin</th><th>s</th></tr>${s.metrics.phases.map((p) => `<tr><td>${esc(p.phase)}</td><td class="mono">${hm(p.start)}</td><td class="mono">${hm(p.end)}</td><td>${esc(p.duration_s)}</td></tr>`).join("")}</table>
    <p class="small">Latencia de la dependencia (último RESULT de dron → EXECUTE del rover): <b>${esc(s.metrics.dependency_latency_s.last_drone_result_to_rover_execute)} s</b> · comandos entregados ${esc(s.metrics.commands_delivered)} · rechazados ${esc(s.metrics.commands_refused.length)} · rechazos de aprobación ${esc(s.metrics.rejections.length)}</p></div><div>
    <table><tr><th>Vehículo</th><th>Resultado</th><th>v máx / límite</th><th>error WP máx</th><th>WP</th><th>s</th></tr>${Object.entries(s.metrics.vehicles).map(([v, m]) => `<tr><td>${esc(v)}</td><td>${esc(m.status)}</td><td>${esc(m.max_speed_mps)} / ${esc(m.speed_limit_mps)}</td><td>${esc(m.max_waypoint_error_m)} m</td><td>${esc(m.waypoints_reached)}</td><td>${esc(m.duration_s)}</td></tr>`).join("")}</table>
    <p class="small">Global: <span class="badge ${esc(s.metrics.global)}">${esc(s.metrics.global)}</span> · backend ${esc(s.metrics.execution_backend)}</p></div></div></section>
  <section class="card"><h2>8 · Verificación, evidencias y hashes</h2>
    <p>sitl_verify: <b class="${s.verification.sitl_verify.verified ? "ok" : "bad"}">${s.verification.sitl_verify.verified ? "verificado" : "NO verificado"}</b> · ${esc(s.verification.sitl_verify.checks)} comprobaciones · fallidas: ${esc(s.verification.sitl_verify.failed.join(", ") || "ninguna")}</p>
    <table>${s.verification.seals.map((x) => `<tr><td class="mono">${esc(x.folder)}</td><td>${x.files} archivos sellados</td><td class="${x.verified ? "ok" : "bad"}">${x.verified ? "SHA256SUMS verificado" : "discrepancias: " + esc(x.mismatches.join(", "))}</td></tr>`).join("")}</table>
    <table>${vids.map((v) => `<tr><td>${esc(v)}</td><td class="mono">plan ${short(s.vehicles[v].plan_sha256, 16)}</td><td class="${s.vehicles[v].plan_hash_chain_ok ? "ok" : "bad"}">manifiesto = aprobación = ejecutado: ${s.vehicles[v].plan_hash_chain_ok ? "sí" : "NO"}</td><td class="small mono">${esc(Object.keys(s.vehicles[v].evidence_sha256 || {}).join(", "))}</td></tr>`).join("")}</table>
    <p class="small muted">Fuentes: ${esc(s.sources.planning)} · ${esc(s.sources.flight)} · Opik (dry-run, no enviado): ${esc(s.exports_reused.planning_opik_dry_run)}, ${esc(s.exports_reused.execution_opik_dry_run)}</p></section>`;
}

function chain(v, x) {
  const c = x.chain, p = c.proposal || {}, val = c.supervisor_validation || {};
  return `<div class="agent ${v.startsWith("rover") ? "rover" : "drone"}"><h3>${esc(v)} · ${esc(x.vehicle_class)} · SYSID ${esc(x.sysid)}</h3><table class="chain small">
    <tr><td>Tarea delegada a</td><td>${esc(c.delegated_to.join(", "))} (${c.delegations.length} delegaciones)</td></tr>
    <tr><td>Plan propuesto por</td><td><b>${esc(c.proposed_by)}</b> · ${esc(c.proposal_task_id)} · ${esc(p.status)}${p.points ? " · " + esc(p.points.join("→")) : ""}${p.length_m ? " · " + esc(p.length_m) + " m" : ""}</td></tr>
    <tr><td>Validación del Supervisor</td><td>${esc(val.validator)} · global ${esc(val.global_validation)} · vehículo ${esc((val.vehicle_validation || {}).status)}</td></tr>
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
    <div class="small">Finalización: <b>${esc(x.completion || "no aplica (rover)")}</b> · modo final ${esc(x.final_mode)} · armado ${esc(x.final_armed)}</div>
    <div class="small">v máx ${esc(x.max_speed_mps)} m/s de ${esc(x.speed_limit_mps)} (${esc(x.speed_compliance)})</div><div class="bar"><span style="width:${pct}%"></span></div>
    <div class="small">recorrido ${esc(x.path_m)} m · ${esc(x.duration_s)} s · altura máx ${esc(x.max_alt_m)} m</div>
    <div class="small">Admisión en vivo: ${x.admission ? `problemas ${esc(JSON.stringify(x.admission.problems))} · SYSID ${esc(x.admission.heartbeat_sysid)} · GPS ${esc(x.admission.gps_fix)}` : "—"}</div>
    <table class="small"><tr><th>WP</th><th>tipo</th><th>dist. mín</th><th>v máx</th><th>≤ límite</th></tr>${x.waypoints.map((w) => `<tr><td>${w.step}</td><td>${esc(w.kind)}</td><td>${esc(w.closest_m)} m</td><td>${esc(w.max_speed_mps)}</td><td class="${w.within_absolute_limit === false ? "bad" : "ok"}">${w.within_absolute_limit === false ? "no" : "sí"}</td></tr>`).join("")}</table>
    <div class="small muted">Modos (tlog): ${x.modes.map((m) => `${hm(m.utc)} ${esc(m.mode)}${m.armed ? "·armado" : ""}`).join(" → ")}</div></div>`;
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
  let svg = `<text x="20" y="16" fill="#888" font-size="11">escala: ${(10 * k).toFixed(0)} px = 10 m · norte arriba</text>`;
  for (const [v, t] of Object.entries(s.trajectories)) {
    const col = COLORS[v];
    const plan = [t.home, ...t.planned].map((p) => `${X(p.east_m).toFixed(1)},${Y(p.north_m).toFixed(1)}`).join(" ");
    svg += `<polyline points="${plan}" fill="none" stroke="${col}" stroke-width="1.5" stroke-dasharray="6 5" opacity="0.8"/>`;
    svg += `<polyline id="ex-${v}" fill="none" stroke="${col}" stroke-width="2.5"/>`;
    t.planned.forEach((p, i) => { if (p.kind !== "TAKEOFF") {
      const w = s.vehicles[v].waypoints.find((q) => q.step === i + 1) || {};
      svg += `<circle cx="${X(p.east_m)}" cy="${Y(p.north_m)}" r="6" fill="none" stroke="${col}"/><text x="${X(p.east_m) + 8}" y="${Y(p.north_m) - 6}" fill="${col}" font-size="11">${esc(p.kind)}${w.closest_m != null ? " · " + w.closest_m + " m" : ""}</text>`;
    }});
    svg += `<circle id="pos-${v}" r="7" fill="${col}"/><text id="lab-${v}" fill="#fff" font-size="11"></text>`;
  }
  $("#map").innerHTML = svg;
  const draw = (frac) => {
    const now = t0 + frac * (t1 - t0);
    $("#clock").textContent = new Date(now).toISOString().slice(11, 23) + " UTC (registrado)";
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

// ------------------------------------------------------------------------------- recorded integrated-mode runs
function stages(s) {
  return `<section class="card"><h2>${esc(s.title)} → <span class="badge">${esc(s.status)}</span></h2>
    <p class="small muted">misión ${esc(s.mission_id)} · ejecución ${esc(s.execution_id)} · ${esc(s.inference)} · fuente ${esc(s.sources.run)}</p>
    <p class="small">Sello de la carpeta: ${s.verification.seals.map((x) => `${x.files} archivos, ${x.verified ? "verificado" : "discrepancias " + esc(x.mismatches.length)}`).join("; ")}</p></section>` +
    s.stages.map((st, i) => `<section class="card"><h3>${i + 1} · ${esc(st.stage)}${st.label ? " · " + esc(st.label) : ""}</h3>${detail(st)}</section>`).join("");
}

function detail(st) {
  const skip = new Set(["stage", "label"]);
  return `<table class="small">${Object.entries(st).filter(([k]) => !skip.has(k)).map(([k, v]) => `<tr><td style="width:22%">${esc(k)}</td><td class="mono">${esc(typeof v === "object" ? JSON.stringify(v).slice(0, 900) : v)}</td></tr>`).join("")}</table>`;
}

init().catch((e) => { $("#main").innerHTML = `<section class="card bad">${esc(e.message)}</section>`; });
