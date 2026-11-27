// Read-only viewer: renders /api data; never sends commands. Replay = recorded odometry, not an animation model.
const $ = (id) => document.getElementById(id);
const COLORS = {ArduCopter: '#fb7185', ArduRover: '#e67e22'};
const TRACK = {drone_01: '#2ecc71', drone_02: '#f1c40f', rover_01: '#e67e22'};
// What a row's evidence is. A real autopilot run is never shown like a replay, a simulation or a validation.
const EVIDENCE = {REAL_SITL: 'SITL real', SIMULATED_ADAPTERS: 'adaptadores simulados', REPLAY: 'reproducción grabada',
                  OFFLINE_VALIDATION: 'validación offline', UNKNOWN: 'desconocido'};
const ev = (k) => `<span class="ev ${k || 'UNKNOWN'}">${EVIDENCE[k] || k || '—'}</span>`;
const esc = (x) => String(x ?? '—').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
let replay = null, playing = false, t = 0, last = null, frame = null, view = null;

async function getJSON(url) { const r = await fetch(url); if (!r.ok) throw new Error(url + ' ' + r.status); return r.json(); }

async function loadList() {
  const rows = await getJSON('/api/missions');
  $('missions').innerHTML = '<table><tr><th>Misión</th><th>Fecha</th><th>Vehículos</th><th>Estado</th><th>Evidencia</th><th>IA</th><th>Resultado</th></tr>' +
    rows.map(r => `<tr class="row" data-id="${r.id}"><td>${r.kind === 'ROVER_SESSION' ? 'Rover ' + r.id.slice(0, 8) : r.id}</td>
      <td>${(r.created_at || '').slice(0, 19).replace('T', ' ')}</td><td>${r.vehicles.join(', ')}</td>
      <td><span class="badge ${r.android_status}">${r.state}</span></td><td>${ev(r.evidence)}</td><td>${r.provider || '—'}</td><td>${r.result || '—'}${r.annotation ? `<br><span class="note ${esc(r.annotation.validity)}">${esc(r.annotation.validity)}</span>` : ''}</td></tr>`).join('') + '</table>';
  document.querySelectorAll('.row').forEach(el => el.onclick = () => openMission(el.dataset.id));
}

function bounds(routes, samples) {
  const pts = routes.flatMap(r => r.points).concat(samples.map(s => [s.x, s.y]));
  if (!pts.length) return null;
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  pts.forEach(([x, y]) => { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); });
  const pad = Math.max(0.5, 0.1 * Math.max(x1 - x0, y1 - y0));
  return {x0: x0 - pad, y0: y0 - pad, x1: x1 + pad, y1: y1 + pad};
}

function project(b, x, y) {   // Gazebo ENU metres -> SVG, equal scale, north up
  const s = Math.min(600 / (b.x1 - b.x0), 420 / (b.y1 - b.y0));
  return [(x - b.x0) * s + (600 - (b.x1 - b.x0) * s) / 2, 420 - ((y - b.y0) * s + (420 - (b.y1 - b.y0) * s) / 2)];
}

function drawMap(routes, samples, tracks = []) {
  const svg = $('map'); view = bounds(routes.concat(tracks), samples); if (!view) { svg.innerHTML = ''; return; }
  const P = (x, y) => project(view, x, y).map(v => v.toFixed(1)).join(',');
  let html = '';
  for (const r of routes) {
    const c = COLORS[r.vehicle_class] || '#9cc9ef';
    html += `<polyline points="${r.points.map(p => P(p[0], p[1])).join(' ')}" fill="none" stroke="#9cc9ef" stroke-dasharray="6 4" stroke-width="2"/>`;
    r.points.forEach((p, i) => { const [x, y] = project(view, p[0], p[1]);
      html += `<circle cx="${x}" cy="${y}" r="5" fill="none" stroke="${c}"/><text x="${x + 7}" y="${y - 7}" fill="#aaa" font-size="11">${i ? (r.vehicle_id.startsWith('rover') ? 'WP' : 'P') + i : 'inicio ' + r.vehicle_id}</text>`; });
  }
  for (const tr of tracks) {    // executed route of each vehicle, from its own autopilot positions
    const c = TRACK[tr.vehicle_id] || '#2ecc71', pts = tr.points.map(p => P(p[0], p[1]));
    html += `<polyline points="${pts.join(' ')}" fill="none" stroke="${c}" stroke-width="2.5" opacity="0.9"/>`;
    if (pts.length) { const [x, y] = pts[pts.length - 1].split(',');
      html += `<text x="${Number(x) + 7}" y="${Number(y) + 14}" fill="${c}" font-size="11">fin ${tr.vehicle_id}</text>`; }
  }
  html += '<polyline id="driven" fill="none" stroke="#2ecc71" stroke-width="2.5"/><rect id="veh" width="10" height="10" fill="#e67e22" visibility="hidden"/>';
  svg.innerHTML = html;
}

function at(time) {        // last recorded sample at or before `time` (no interpolation beyond the data)
  const s = replay.samples; let lo = 0, hi = s.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (s[mid].t <= time) lo = mid; else hi = mid - 1; }
  return lo;
}

function render() {
  const i = at(t), s = replay.samples[i];
  $('driven').setAttribute('points', replay.samples.slice(0, i + 1).map(p => project(view, p.x, p.y).join(',')).join(' '));
  const [x, y] = project(view, s.x, s.y); const v = $('veh');
  v.setAttribute('x', x - 5); v.setAttribute('y', y - 5); v.setAttribute('visibility', 'visible');
  $('clock').textContent = `t = ${t.toFixed(1)} s / ${replay.duration_s.toFixed(1)} s`;
  $('telemetry').textContent = `x ${s.x.toFixed(3)} m · y ${s.y.toFixed(3)} m · v ${(s.speed ?? 0).toFixed(3)} m/s`;
  $('scrub').value = Math.round(1000 * t / Math.max(replay.duration_s, 1e-9));
  document.querySelectorAll('#events li').forEach(li => li.classList.toggle('done', Number(li.dataset.t) <= t));
  if (t >= replay.duration_s) { playing = false; $('play').textContent = '▶ Play'; $('final').hidden = false; }
}

// 50 ms timer on performance.now() (not requestAnimationFrame): same behaviour in a browser, and it also runs in
// headless verification where animation frames are never produced.
const TICK_MS = 50;
function tick() {
  if (!playing) return;
  const now = performance.now();
  if (last !== null) t = Math.min(replay.duration_s, t + (now - last) / 1000 * Number($('rate').value));
  last = now; render(); frame = setTimeout(tick, TICK_MS);
}

async function openMission(id) {
  playing = false; clearTimeout(frame);
  const d = await getJSON('/api/missions/' + id), rep = d.report;
  $('list').hidden = true; $('detail').hidden = false; $('final').hidden = true;
  $('title').innerHTML = `<a href="#" id="back">← volver</a> · ${rep.mission_id} ${d.evidence ? ev(d.evidence) : ''}`;
  $('back').onclick = (e) => { e.preventDefault(); playing = false; $('detail').hidden = true; $('list').hidden = false; };
  $('summary').textContent = rep.summary_es;
  if (d.annotation) $('summary').innerHTML += `<p><span class="note ${esc(d.annotation.validity)}">${esc(d.annotation.validity)}</span> ${esc(d.annotation.note)}</p>`;
  $('vehicles').innerHTML = '<tr><th>Vehículo</th><th>Clase</th><th>Validación</th><th>Estado</th><th>Duración / recorrido</th><th>Análisis aislado</th></tr>' + rep.vehicles.map(v =>
    `<tr><td>${v.vehicle_id}</td><td>${v.vehicle_class || '—'}</td><td>${v.validation}</td><td>${(v.execution || {}).state || v.state}</td><td>${v.execution?.metrics?.duration_s ?? '—'} s / ${v.execution?.metrics?.path_m ?? '—'} m</td><td>${v.execution?.metrics?.analysis_status ?? '—'}</td></tr>`).join('');
  const runs = Object.entries(d.executed_by || {});
  $('reportlinks').innerHTML = `<a href="/api/missions/${id}/report.md" target="_blank">informe (Markdown)</a> · ` +
    `<a href="/api/missions/${id}/report.json" target="_blank">informe (JSON)</a>` +
    (runs.length ? '<br>' + runs.map(([v, s]) => `${v} ejecutado en la sesión protegida <a href="?mission=${s}">${s.slice(0, 8)}</a>`).join('<br>')
                 : (id.startsWith('SUP-') && !id.includes('__EXE-') ? '<br><span class="muted">Sin ejecución: ninguna sesión protegida ha usado este .plan.</span>' : ''));
  $('plans').innerHTML = d.planned_routes.map(r => r.plan_file ?
    `<li><a href="/api/missions/${id}/plan/${r.plan_file}">${r.plan_file}</a> <span class="muted">${r.plan_sha256.slice(0, 12)}…</span></li>` :
    `<li>${r.vehicle_id}: plan ${String(r.plan_sha256).slice(0, 12)}…</li>`).join('');
  replay = d.replay ? await getJSON(d.replay) : null;
  const has = replay && replay.samples.length;
  $('player').hidden = !has; $('noreplay').hidden = !!has;
  const tracks = d.executed_tracks || [];
  drawMap(d.planned_routes, has ? replay.samples : [], tracks);
  if (d.vehicle_details) {
    $('noreplay').textContent = tracks.length ? 'Recorridos ejecutados: posiciones registradas de cada autopiloto (no animación).'
                                              : 'Sin telemetría registrada para esta ejecución.';
    const mode = (v) => v.final_mode == null ? '—' : `${v.final_mode}${v.final_armed ? ' armado' : ' desarmado'}`;
    const num = (x, n = 2) => x == null ? '—' : Number(x).toFixed(n);
    $('final').hidden = false;
    $('final').innerHTML = `<h3>Ejecución por vehículo ${ev(d.evidence)}</h3>
      <p class="muted">Aislamiento: interfaces ${esc((d.isolation || {}).network_interfaces)} ·
      ${Object.keys(d.fault_injection || {}).length ? 'EXPERIMENTO con fallo inyectado: ' + esc(JSON.stringify(d.fault_injection)) : 'sin fallos inyectados'}</p>
      <table><tr><th>Vehículo</th><th>SYSID · puerto</th><th>Estado</th><th>Modo final</th><th>Distancia</th><th>Duración</th>
      <th>Alt. máx</th><th>v máx</th><th>Errores de llegada</th><th>Fallo / recuperación</th></tr>` +
      d.vehicle_details.map(v => `<tr><td>${esc(v.vehicle_id)}<br><span class="muted">${esc(v.vehicle_class)}</span></td>
        <td>${esc(v.sysid)} · ${esc(v.endpoint)}</td><td><span class="badge ${v.state === 'COMPLETED' ? 'COMPLETED' : (v.state === 'FAILED' ? 'FAILED' : 'PENDING')}">${esc(v.state)}</span></td>
        <td>${mode(v)}</td><td>${num(v.path_m, 1)} m</td><td>${num(v.duration_s, 1)} s</td><td>${num(v.max_alt_m)} m</td>
        <td>${num(v.max_speed_mps)} m/s</td><td>${v.waypoint_errors_m.map(e => num(e, 3)).join(' / ') || '—'} m</td>
        <td>${esc(v.failure || '—')}${v.recovery ? '<br><span class="muted">' + esc(JSON.stringify(v.recovery)) + '</span>' : ''}</td></tr>`).join('') +
      '</table><h3>Integridad</h3><ul>' + d.vehicle_details.map(v => `<li>${esc(v.vehicle_id)}: plan ${esc(String(v.plan_sha256).slice(0, 12))}… ·
        traza ${v.trace_sha256 ? esc(v.trace_sha256.slice(0, 12)) + '…' : '—'} · ` + Object.entries(v.telemetry_files).map(([f, h]) => `${esc(f)} ${h.slice(0, 12)}…`).join(' · ') + '</li>').join('') + '</ul>';
  }
  if (has) {
    t = 0; last = null;
    $('events').innerHTML = replay.events.map(e => `<li data-t="${e.t}">${e.t.toFixed(1)} s — ${e.label}</li>`).join('');
    const ex = rep.vehicles[0].execution || {}, m = ex.metrics || {};
    $('final').innerHTML = `<h3>Resultado: ${rep.global}</h3><p>${rep.summary_es}</p><p>Puntos ${m.waypoints_reached}/${m.waypoints_planned} ·
      distancia ${m.distance_m ? m.distance_m.toFixed(3) : '—'} m · v máx ${m.max_speed_mps ? m.max_speed_mps.toFixed(3) : '—'} m/s ·
      desviación lateral máx ${m.max_lateral_m ? m.max_lateral_m.toFixed(3) : '—'} m ·
      errores de llegada ${(m.arrival_errors_m || []).map(e => e.toFixed(3)).join(' / ') || '—'} m ·
      duración del movimiento ${m.motion_duration_s ?? '—'} s · incidencias: ${(ex.safety_events || []).join(', ') || 'ninguna'}</p>
      <p class="muted">Fuente: ${replay.recorded_samples} muestras de odometría grabadas (${replay.source}).</p>`;
    render();
  }
}

$('play').onclick = () => { if (!replay) return; if (t >= replay.duration_s) t = 0; playing = !playing;
  $('play').textContent = playing ? '❚❚ Pausa' : '▶ Play'; last = null; if (playing) { clearTimeout(frame); frame = setTimeout(tick, 0); } };
$('scrub').oninput = (e) => { if (!replay) return; t = replay.duration_s * Number(e.target.value) / 1000; render(); };
// Deep link (shareable instant, also used for headless verification): ?mission=<id>&t=<s>&rate=<x>&play=1
async function boot() {
  await loadList();
  const q = new URLSearchParams(location.search);
  if (!q.get('mission')) return;
  await openMission(q.get('mission'));
  if ([...$('rate').options].some(o => o.value === q.get('rate'))) $('rate').value = q.get('rate');  // only listed rates
  if (replay && q.get('t')) { t = Math.min(replay.duration_s, Math.max(0, Number(q.get('t')))); render(); }
  if (replay && q.get('play') === '1') $('play').click();
  document.body.dataset.ready = '1';
}
boot().catch(e => $('missions').textContent = 'Error: ' + e.message);
