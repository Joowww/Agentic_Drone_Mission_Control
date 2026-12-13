// Read-only mission viewer: renders /api data and never sends commands. Playback replays recorded positions only.
const $ = (id) => document.getElementById(id);
const esc = (x) => String(x ?? '—').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const num = (x, n = 1) => x == null || isNaN(x) ? '—' : Number(x).toLocaleString(window.LOCALE || 'es-ES', {minimumFractionDigits: n, maximumFractionDigits: n});

const VCOLOR = {drone_01: '#0f9d58', drone_02: '#d97706', rover_01: '#7c3aed'};
const SPARE = ['#2563eb', '#db2777', '#0891b2', '#65a30d'];
const color = (vid, i = 0) => VCOLOR[vid] || SPARE[i % SPARE.length];
const VNAME = (vid) => {
  const m = /^(drone|rover)_(\d+)$/.exec(vid || '');
  if (!m) return vid;
  if (m[1] === 'rover') return m[2] === '01' ? T('Rover') : `${T('Rover')} ${Number(m[2])}`;
  return `${T('Dron')} ${Number(m[2])}`;
};
const VCLASS = {ArduCopter: 'multirrotor', ArduRover: 'vehículo terrestre'};

// What each record is. A run on real ArduPilot autopilots is never shown like a replay, a simulation or a validation.
const EVIDENCE = {REAL_SITL: ['SITL · ArduPilot real', 'ok'], SIMULATED_ADAPTERS: ['Adaptadores simulados', 'warn'],
  REPLAY: ['Reproducción grabada', 'info'], OFFLINE_VALIDATION: ['Solo validación', 'neutral'], UNKNOWN: ['Desconocido', 'neutral']};
const STATE = {COMPLETED: ['Completada', 'ok'], FAILED: ['Fallida', 'bad'], INCOMPLETE: ['Incompleta', 'warn'],
  ABORTED: ['Abortada', 'warn'], PLANNED: ['Planificada', 'info'], COMPLETED_SIMULATED_ADAPTERS: ['Completada (simulada)', 'neutral'],
  INTERRUPTED_SUPERVISOR_LOST: ['Interrumpida', 'bad'], RUNNING: ['En curso', 'info'], CANCELLED: ['Cancelada', 'warn'],
  BLOCKED_DEPENDENCY: ['Bloqueado por dependencia', 'warn'], NOT_STARTED: ['No iniciado', 'neutral'], INTERRUPTED: ['Interrumpida', 'bad']};
const NOTE = {VALID: ['Válida', 'ok'], INVALID: ['No válida', 'bad'], INVALID_SPEED: ['No válida: velocidad', 'bad'],
  ADAPTER_BUG: ['Error del adaptador', 'bad'], EXPERIMENT: ['Experimento', 'info']};
const KIND = {MULTI_VEHICLE_RUN: 'Ejecución multivehículo', SUPERVISOR_MISSION: 'Misión planificada', ROVER_SESSION: 'Sesión del rover'};
const pill = (map, k) => { const [t, c] = map[k] || [k || '—', 'neutral']; return `<span class="pill ${c}">${esc(T(t))}</span>`; };

const DECISION = {RUN_START: ['Inicio de la ejecución', 'info'], PREADMISSION_STARTED: ['Comprobación previa (solo lectura)', ''],
  APPROVAL_ACCEPTED: ['Aprobación del operador aceptada', 'ok'], APPROVAL_REFUSED: ['Aprobación rechazada', 'bad'],
  EXECUTE: ['Arranca la misión', 'info'], RESULT: ['Resultado', ''], RUN_END: ['Fin de la ejecución', 'info'],
  BLOCKED: ['Bloqueado', 'bad'], WAITING: ['En espera', ''], SKIPPED: ['Omitido', 'bad']};

const fmtDate = (s) => { if (!s) return '—'; const d = new Date(s);
  return isNaN(d) ? s : d.toLocaleString(window.LOCALE || 'es-ES', {day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'UTC'}) + ' UTC'; };
const hms = (s) => (s || '').slice(11, 19) || '—';
// '07/12/2026 15:23' in UTC: the list column and the human title of a record.
const fmtShort = (s) => { const d = new Date(s); if (!s || isNaN(d)) return '—';
  const p = (n) => String(n).padStart(2, '0');
  return `${p(d.getUTCDate())}/${p(d.getUTCMonth() + 1)}/${d.getUTCFullYear()} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`; };
const ro = (k) => k.map(([v, l, s]) => `<div class="ro"><span class="l">${esc(T(l))}</span><span class="v">${esc(v)}</span>${s ? `<span class="s">${esc(s)}</span>` : ''}</div>`).join('');

async function getJSON(url) { const r = await fetch(url); if (!r.ok) throw new Error(url + ' ' + r.status); return r.json(); }

/* ---------------- list ---------------- */
let rows = [], filter = 'all';
const FILTERS = [['all', 'Todas', () => true], ['run', 'Ejecuciones', r => r.kind === 'MULTI_VEHICLE_RUN'],
  ['plan', 'Planificadas', r => r.kind === 'SUPERVISOR_MISSION'], ['rover', 'Rover', r => r.kind === 'ROVER_SESSION']];

// Human titles: the date says which record it is; the internal identifiers stay in the reference line and the technical details.
function title(r) {
  const base = r.kind === 'MULTI_VEHICLE_RUN' ? (r.evidence === 'REAL_SITL' ? 'Ejecución en SITL' : 'Ejecución simulada')
    : r.kind === 'ROVER_SESSION' ? 'Sesión del rover' : 'Plan';
  return r.created_at ? T(base + ' del {d}', {d: fmtShort(r.created_at)}) : T(base);
}
const ref = (id) => id.split('__').pop();
const planOf = (r) => { const p = rows.find(x => x.id === r.id.split('__')[0]); return p?.created_at ? T('del plan del {d}', {d: fmtShort(p.created_at)}) : ''; };
const runsOf = (id) => rows.filter(r => r.kind === 'MULTI_VEHICLE_RUN' && r.id.startsWith(id + '__'));

function renderList() {
  const runs = rows.filter(r => r.kind === 'MULTI_VEHICLE_RUN' && r.evidence === 'REAL_SITL');
  const ok = runs.filter(r => r.state === 'COMPLETED').length;
  const last = runs.map(r => r.created_at).sort().pop();
  $('kpis').innerHTML = ro([
    [runs.length, 'ejecuciones en SITL', T('{a} completadas, {b} fallidas o incompletas', {a: ok, b: runs.length - ok})],
    [rows.filter(r => r.kind === 'SUPERVISOR_MISSION').length, 'planes de los agentes', 'pendientes o ejecutados'],
    [rows.filter(r => r.kind === 'ROVER_SESSION').length, 'sesiones del rover', 'odometría grabada'],
    [last ? fmtShort(last) : '—', 'última ejecución en SITL', 'hora UTC']]);
  $('filters').innerHTML = FILTERS.map(([k, label, f]) =>
    `<button class="chip ${k === filter ? 'on' : ''}" data-f="${k}">${T(label)}<span class="n">${rows.filter(f).length}</span></button>`).join('');
  document.querySelectorAll('.chip').forEach(b => b.onclick = () => { filter = b.dataset.f; renderList(); });
  const shown = rows.filter(FILTERS.find(f => f[0] === filter)[2]).sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')));
  $('missions').innerHTML = shown.length ? shown.map(r => {
    const n = runsOf(r.id).length;
    const sub = r.kind === 'SUPERVISOR_MISSION' ? [n ? T('{n} ejecuciones', {n}) : T('sin ejecutar'), r.provider ? T('IA: {p}', {p: r.provider}) : ''].filter(Boolean).join(' · ')
      : r.kind === 'MULTI_VEHICLE_RUN' ? planOf(r) : '';
    return `<tr data-id="${esc(r.id)}" tabindex="0">
      <td class="when">${fmtShort(r.created_at)}</td>
      <td class="what">${esc(T(r.kind === 'MULTI_VEHICLE_RUN' ? (r.evidence === 'REAL_SITL' ? 'Ejecución en SITL' : 'Ejecución simulada') : r.kind === 'ROVER_SESSION' ? 'Sesión del rover' : 'Plan'))}<span class="muted">${esc(sub)}</span></td>
      <td>${r.vehicles.map((v, i) => `<span class="vtag"><i style="background:${color(v, i)}"></i>${VNAME(v)}</span>`).join('')}</td>
      <td>${pill(STATE, r.state)}</td>
      <td>${pill(EVIDENCE, r.evidence)}</td>
      <td>${r.annotation ? pill(NOTE, r.annotation.validity) : ''}</td></tr>`; }).join('')
    : '<tr><td colspan="6" class="empty">No hay registros de este tipo.</td></tr>';
  document.querySelectorAll('#missions tr[data-id]').forEach(el => {
    el.onclick = () => go(el.dataset.id);
    el.onkeydown = (e) => { if (e.key === 'Enter') go(el.dataset.id); };
  });
}

function go(id) { history.pushState({}, '', id ? '?mission=' + encodeURIComponent(id) : '/index.html'); route(); }
window.onpopstate = () => route();

/* ---------------- detail ---------------- */
let anim = null, t = 0, playing = false, last = null, timer = null, view = null;

function stepper(d, row) {
  const rep = d.report || {}, dec = rep.decisions || [], vs = rep.vehicles || [], n = vs.length || (row?.vehicles || []).length;
  const count = (k) => dec.filter(x => x.decision === k).length;
  const results = dec.filter(x => x.decision === 'RESULT');
  const failed = results.some(x => x.status && x.status !== 'COMPLETED');
  const validated = vs.length && vs.every(v => ['VALIDATED', 'PASS'].includes(v.validation));
  const isRun = row?.kind === 'MULTI_VEHICLE_RUN', isRover = row?.kind === 'ROVER_SESSION';
  const st = (ok, fail) => fail ? 'fail' : ok ? 'done' : 'todo';
  const s = [
    ['Planificada', 'done', 'agentes de planificación'],
    ['Validada', st(validated || isRover, vs.some(v => v.validation && !['VALIDATED', 'PASS'].includes(v.validation))), 'validador determinista'],
    ['Aprobada', isRover ? 'done' : st(isRun && count('APPROVAL_ACCEPTED') >= n, false), isRun ? T('operador · {a}/{n}', {a: count('APPROVAL_ACCEPTED'), n}) : 'operador humano'],
    ['Ejecutada', isRover ? st(row.state === 'COMPLETED', row.state !== 'COMPLETED') : st(isRun && results.length >= n && !failed, isRun && (failed || ['FAILED', 'INTERRUPTED_SUPERVISOR_LOST'].includes(row.state))),
      isRun ? T('{a}/{n} vehículos', {a: results.filter(x => x.status === 'COMPLETED').length, n}) : isRover ? 'rover en SITL' : runsOf(d.id || '').length ? T('ver {n} ejecuciones', {n: runsOf(d.id || '').length}) : 'pendiente'],
    ['Registrada', st(isRun && d.run?.event_integrity?.events || isRover, false), isRun ? T('{n} eventos encadenados', {n: d.run?.event_integrity?.events ?? '—'}) : isRover ? 'odometría grabada' : '—']];
  $('stepper').innerHTML = s.map(([l, c, who], i) => `<li class="${c}"><div class="st"><span class="ic">${c === 'done' ? '✓' : c === 'fail' ? '✕' : i + 1}</span>${T(l)}</div><div class="who">${esc(T(who))}</div></li>`).join('');
}

function kpisDetail(d, row) {
  const det = d.vehicle_details || [];
  let k = [];
  if (det.length) {
    const ok = det.filter(v => v.state === 'COMPLETED').length;
    const lim = Math.max(...det.flatMap(v => (v.steps || []).map(s => s.speed_limit_mps || 0)), 0);
    const vmax = Math.max(...det.map(v => v.max_speed_mps || 0));
    const dec = d.report.decisions || [], a = dec.find(x => x.decision === 'RUN_START'), b = dec.find(x => x.decision === 'RUN_END');
    const wall = a && b ? (new Date(b.at) - new Date(a.at)) / 1000 : null;
    const errs = det.flatMap(v => v.waypoint_errors_m || []);
    k = [[`${ok}/${det.length}`, 'vehículos completados', ok === det.length ? 'todos terminaron su misión' : 'ver detalle por vehículo'],
      [num(det.reduce((s, v) => s + (v.path_m || 0), 0), 0) + ' m', 'distancia total recorrida', 'suma de los tres vehículos'],
      [wall ? num(wall / 60, 1) + ' min' : '—', 'duración de la ejecución', 'desde el inicio hasta el cierre'],
      [num(vmax, 2) + ' m/s', 'velocidad máxima', lim ? T('límite del plan {v} m/s', {v: num(lim, 2)}) : ''],
      [errs.length ? num(Math.max(...errs), 2) + ' m' : '—', 'mayor error de llegada', 'a un punto de paso']];
  } else if (anim && anim.rover) {
    const m = ((d.report.vehicles || [])[0]?.execution || {}).metrics || {};
    k = [[num(anim.duration, 0) + ' s', 'duración grabada', T('{n} muestras de odometría', {n: anim.recorded})],
      [m.distance_m != null ? num(m.distance_m, 2) + ' m' : '—', 'distancia', ''],
      [m.waypoints_planned ? `${m.waypoints_reached}/${m.waypoints_planned}` : '—', 'puntos alcanzados', ''],
      [anim.events.length, 'eventos registrados', 'llegadas y paradas']];
  } else {
    const vs = d.report.vehicles || [];
    k = [[vs.length, 'vehículos asignados', vs.map(v => VNAME(v.vehicle_id)).join(', ')],
      [vs.reduce((s, v) => s + (v.waypoints || 0), 0) || '—', 'puntos de paso', 'en todos los planes'],
      [vs.filter(v => v.validation === 'VALIDATED').length + '/' + vs.length, 'planes validados', 'validador determinista'],
      [runsOf(d.id || '').length, 'ejecuciones en SITL', runsOf(d.id || '').filter(r => r.state === 'COMPLETED').length + ' completadas']];
  }
  $('dkpis').innerHTML = ro(k.map(([v, l, x]) => [v, l, T(x || '')]));
}

// Flight strips: one row per vehicle, its sequence of steps as the autopilot reported them, and what it waited for.
const VID = (task) => String(task || '').replace(/^(AIR|GROUND)_/, '');
function waits(d) {
  const start = ((d.report || {}).decisions || []).find(x => x.decision === 'RUN_START');
  const out = {};
  (start?.dependencies || []).forEach(dp => {
    const m = /proximity ([\d.]+) m < ([\d.]+) m/.exec(dp.reason || '');
    out[VID(dp.task_id)] = T('sale cuando {v} termina', {v: VNAME(VID(dp.after))})
      + (m ? ' ' + T('(aire y tierra a {a} m, menos de {b} m)', {a: num(Number(m[1]), 2), b: num(Number(m[2]), 1)}) : dp.reason ? ` (${dp.reason})` : '');
  });
  return out;
}
function stepCells(v) {
  let wp = 0;
  const cell = (name, val, st, tip) => `<div class="step ${st}" title="${esc(tip)}"><b>${esc(name)}</b><span>${esc(val || ' ')}</span></div>`;
  const cells = (v.steps || []).map(s => {
    const res = s.reached === false ? 'bad' : 'ok';
    if (s.kind === 'TAKEOFF') return cell('Despegue', s.alt_m != null ? num(s.alt_m, 1) + ' m' : '', res, 'altura alcanzada');
    if (s.kind === 'WAYPOINT') { wp++; return cell('WP' + wp, s.closest_m != null ? num(s.closest_m, 2) + ' m' : '', res, 'distancia mínima al punto de paso'); }
    if (s.kind === 'LAND_APPROACH') return cell('Aproximación', s.closest_m != null ? num(s.closest_m, 2) + ' m' : '', res, 'distancia mínima al punto de aterrizaje');
    if (s.kind === 'LAND') return cell('Aterrizaje', s.landing_error_m != null ? num(s.landing_error_m, 2) + ' m' : '', s.landing_error_m != null || s.reached ? 'ok' : s.reached === false ? 'bad' : 'todo', 'distancia al punto de aterrizaje del plan');
    if (s.kind === 'HOLD+DISARM') return cell('Parada', s.stopped && s.disarmed ? 'desarmado' : '', s.stopped && s.disarmed ? 'ok' : 'bad', 'parada y desarmado observados');
    return cell(s.kind, '', res, '');
  });
  if (v.state && v.state !== 'COMPLETED') cells.push(cell('Sin terminar', '', 'todo', 'la secuencia no se completó'));
  return cells.join('');
}
function vehicles(d) {
  const det = d.vehicle_details, rep = d.report.vehicles || [], wait = waits(d);
  if (det && det.length) {
    $('striphint').textContent = 'cifra de cada paso: altura alcanzada o distancia al punto (m)';
    $('vehicles').innerHTML = det.map((v, i) => {
      const lim = Math.max(...(v.steps || []).map(s => s.speed_limit_mps || 0), 0), over = lim && v.max_speed_mps > lim;
      return `<div class="strip" style="--c:${color(v.vehicle_id, i)}"><div class="band"></div>
        <div class="cs"><div class="n">${VNAME(v.vehicle_id)}</div><div class="c">${esc(T(VCLASS[v.vehicle_class] || v.vehicle_class))} · SYSID ${esc(v.sysid)}</div></div>
        <div class="seq">${stepCells(v)}${wait[v.vehicle_id] ? `<div class="dep">${esc(wait[v.vehicle_id])}</div>` : ''}${v.failure ? `<div class="fail">${esc(v.failure)}</div>` : ''}</div>
        <div class="nums"><div class="v">${num(v.path_m, 1)} m</div><div class="v">${num(v.duration_s, 1)} s</div><div class="v ${over ? 'over' : ''}">${num(v.max_speed_mps, 2)}${lim ? ' / ' + num(lim, 2) : ''}</div>
          <div class="l">recorrido</div><div class="l">en misión</div><div class="l">v máx. / límite (m/s)</div></div>
        <div class="state">${pill(STATE, v.state)}</div></div>`; }).join('');
    return;
  }
  $('striphint').textContent = 'sin telemetría de ejecución: se muestra el plan';
  $('vehicles').innerHTML = rep.map((v, i) => {
    const ex = v.execution || {}, m = ex.metrics || {};
    const state = ex.state || (ex.lifecycle_outcome ? (ex.lifecycle_outcome.includes('COMPLETE') && !ex.lifecycle_outcome.includes('INCOMPLETE') ? 'COMPLETED' : 'INCOMPLETE') : v.state);
    const n = v.waypoints ?? m.waypoints_planned;
    const val = v.validation === 'VALIDATED' ? 'ok' : v.validation ? 'bad' : 'todo';
    return `<div class="strip" style="--c:${color(v.vehicle_id, i)}"><div class="band"></div>
      <div class="cs"><div class="n">${VNAME(v.vehicle_id)}</div><div class="c">${esc(T(VCLASS[v.vehicle_class] || v.vehicle_class || ''))}</div></div>
      <div class="seq"><div class="step ${val}"><b>Validación</b><span>${v.validation === 'VALIDATED' ? 'válido' : esc(v.validation || '—')}</span></div>
        <div class="step ok"><b>Puntos de paso</b><span>${esc(n ?? '—')}</span></div>
        ${(v.validation_reasons || []).length ? `<div class="fail">${esc(v.validation_reasons.join('; '))}</div>` : ''}</div>
      <div class="nums"><div class="v">${m.distance_m != null ? num(m.distance_m, 2) + ' m' : m.path_m != null ? num(m.path_m, 1) + ' m' : '—'}</div><div class="v">${m.max_speed_mps != null ? num(m.max_speed_mps, 2) : '—'}</div><div class="v"></div>
        <div class="l">recorrido</div><div class="l">v máx. (m/s)</div><div class="l"></div></div>
      <div class="state">${state ? pill(STATE, state) : ''}</div></div>`; }).join('') || '<p class="muted" style="padding:8px 12px">Sin vehículos en el informe.</p>';
}

function timeline(d) {
  const dec = (d.report || {}).decisions || [];
  if (dec.length) {
    $('timeline').innerHTML = dec.map(x => {
      let [label, c] = DECISION[x.decision] || [x.decision, ''];
      let extra = '';
      if (x.decision === 'RESULT') { const okr = x.status === 'COMPLETED'; c = okr ? 'ok' : 'bad'; label = okr ? 'Misión completada' : 'Misión no completada';
        extra = x.failure ? esc(x.failure) : (x.released ? 'vehículo liberado' : ''); }
      if (x.decision === 'EXECUTE') extra = `SYSID ${esc(x.sysid)}`;
      if (x.decision === 'RUN_START') extra = Object.entries(waits(d)).map(([v, w]) => `${VNAME(v)} ${w}`).join('; ');
      if (x.decision === 'RUN_END') { c = x.status === 'COMPLETED' ? 'ok' : 'bad'; extra = (STATE[x.status] || [x.status])[0]; }
      if (x.decision === 'APPROVAL_ACCEPTED') extra = T('registro') + ' ' + String(x.approval_id || '').slice(0, 10) + '…';
      return `<li><span class="tm">${hms(x.at)}</span><span class="mk ${c}"></span><div class="tx"><b>${esc(label)}</b>${x.vehicle_id ? ' · ' + VNAME(x.vehicle_id) : ''}${extra ? `<div class="muted">${esc(extra)}</div>` : ''}</div></li>`;
    }).join('');
  } else if (anim && anim.events.length) {
    $('timeline').innerHTML = anim.events.map(e => `<li data-t="${e.t}"><span class="tm">+${num(e.t, 1)} s</span><span class="mk ${/STOP|ARRIVED/.test(e.label) ? 'ok' : 'info'}"></span><div class="tx"><b>${esc(e.label.replace('ARRIVED_STATIONARY_GUIDED', T('llegada y parada')).replace('STOP_OBSERVED', T('parada final observada')).replace('error', T('error de llegada')))}</b></div></li>`).join('');
  } else {
    const n = runsOf(d.id || '').length;
    $('timeline').innerHTML = n
      ? `<li><span class="tm">—</span><span class="mk info"></span><div class="tx"><b>${T('Informe de planificación')}</b><div class="muted">${T('Este informe se generó al planificar y no incluye ejecuciones. Esta misión tiene {n} ejecuciones registradas en SITL: ábrelas desde «Ejecuciones de este plan». Cada ejecución vuelve a validar los planes con los límites vigentes.', {n})}</div></div></li>`
      : `<li><span class="tm">—</span><span class="mk"></span><div class="tx"><b>Sin ejecución</b><div class="muted">La misión está planificada y espera la aprobación de un operador. El visor no puede aprobarla ni arrancarla.</div></div></li>`;
  }
}

function files(d, id) {
  const plans = (d.planned_routes || []).map(r => r.plan_file
    ? `<li><span><span class="vtag"><i style="background:${color(r.vehicle_id)}"></i>${VNAME(r.vehicle_id)}</span> <a href="/api/missions/${encodeURIComponent(id)}/plan/${encodeURIComponent(r.plan_file)}">${esc(r.plan_file)}</a></span><span class="mono muted">${esc(String(r.plan_sha256).slice(0, 12))}…</span></li>`
    : `<li><span>${VNAME(r.vehicle_id)} · plan</span><span class="mono muted">${esc(String(r.plan_sha256).slice(0, 12))}…</span></li>`).join('');
  const runs = Object.entries(d.executed_by || {}).map(([v, s]) => `<li><span>${T('{v} ejecutado en', {v: VNAME(v)})}</span><a href="?mission=${encodeURIComponent(s)}">${esc(s.slice(0, 12))}…</a></li>`).join('')
    + runsOf(id).map(r => `<li><span>${esc(title(r))} · ${fmtDate(r.created_at)}</span>${pill(STATE, r.state)} <a href="?mission=${encodeURIComponent(r.id)}">abrir</a></li>`).join('');
  $('files').innerHTML = `<h3>Informe</h3><ul class="filelist"><li><span>Informe legible</span><a href="/api/missions/${encodeURIComponent(id)}/report.md" target="_blank">Markdown</a></li>
      <li><span>Informe completo</span><a href="/api/missions/${encodeURIComponent(id)}/report.json" target="_blank">JSON</a></li></ul>
    ${plans ? `<h3>Planes de vuelo (.plan, QGroundControl)</h3><ul class="filelist">${plans}</ul>` : ''}
    ${runs ? `<h3>Ejecuciones de este plan</h3><ul class="filelist">${runs}</ul>` : ''}`;
  const rowsT = [];
  const add = (k, v) => v != null && v !== '' && rowsT.push(`<tr><th>${esc(T(k))}</th><td class="mono">${esc(v)}</td></tr>`);
  add('Identificador', id);
  if (d.run) { add('Backend', d.run.execution_backend); add('Interfaces de red', (d.isolation || {}).network_interfaces?.join(', '));
    add('Fallos inyectados', Object.keys(d.fault_injection || {}).length ? JSON.stringify(d.fault_injection) : 'ninguno');
    add('Órdenes entregadas / rechazadas', `${d.run.commands_delivered} / ${(d.run.commands_refused || []).length}`);
    add('Cadena de eventos (cabeza)', d.run.event_integrity?.head); add('Protección contra repetición', d.run.replay_protection); }
  (d.vehicle_details || []).forEach(v => { add(`${VNAME(v.vehicle_id)} · ${T('conexión')}`, `SYSID ${v.sysid} · ${v.endpoint}`);
    add(`${VNAME(v.vehicle_id)} · ${T('plan')} sha256`, v.plan_sha256); add(`${VNAME(v.vehicle_id)} · ${T('traza')} sha256`, v.trace_sha256); });
  if (anim && anim.rover) add('Fuente de la reproducción', anim.source);
  $('tech').innerHTML = `<table>${rowsT.join('')}</table>`;
}

/* ---------------- map ---------------- */
function niceStep(span) { const raw = span / 8, p = Math.pow(10, Math.floor(Math.log10(raw)));
  return [1, 2, 5, 10].map(m => m * p).find(s => s >= raw) || 10 * p; }

function drawMap(d) {
  const svg = $('map'), W = 720, H = 480, M = 36;
  const routes = d.planned_routes || [], series = anim ? anim.series : [];
  const pts = routes.flatMap(r => r.points).concat(series.flatMap(s => s.pts));
  if (!pts.length) { svg.innerHTML = `<text x="${W / 2}" y="${H / 2}" text-anchor="middle" class="m-ink">${T('Sin geometría registrada')}</text>`; return; }
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  pts.forEach(([x, y]) => { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); });
  const pad = Math.max(1, 0.08 * Math.max(x1 - x0, y1 - y0)); x0 -= pad; y0 -= pad; x1 += pad; y1 += pad;
  const s = Math.min((W - 2 * M) / (x1 - x0), (H - 2 * M) / (y1 - y0));
  const ox = (W - (x1 - x0) * s) / 2, oy = (H - (y1 - y0) * s) / 2;
  const P = (x, y) => [ox + (x - x0) * s, H - (oy + (y - y0) * s)];
  const F = (x, y) => P(x, y).map(v => v.toFixed(1)).join(',');
  view = {P};
  let h = '';
  const step = niceStep(Math.max(x1 - x0, y1 - y0));
  for (let gx = Math.ceil(x0 / step) * step; gx <= x1; gx += step) { const [px] = P(gx, 0);
    h += `<line x1="${px}" y1="${oy - 10}" x2="${px}" y2="${H - oy + 10}" class="${Math.abs(gx) < 1e-9 ? 'm-axis' : 'm-grid'}"/>`; }
  for (let gy = Math.ceil(y0 / step) * step; gy <= y1; gy += step) { const [, py] = P(0, gy);
    h += `<line x1="${ox - 10}" y1="${py}" x2="${W - ox + 10}" y2="${py}" class="${Math.abs(gy) < 1e-9 ? 'm-axis' : 'm-grid'}"/>`; }
  routes.forEach((r, i) => { const c = color(r.vehicle_id, i);
    h += `<polyline points="${r.points.map(p => F(p[0], p[1])).join(' ')}" fill="none" stroke="${c}" stroke-width="2" stroke-dasharray="6 5" opacity=".55"/>`; });
  series.forEach(se => { h += `<polyline points="${se.pts.map(p => F(p[0], p[1])).join(' ')}" fill="none" stroke="${se.color}" stroke-width="3" opacity=".22" stroke-linejoin="round"/>`
    + `<polyline id="drv-${se.key}" fill="none" stroke="${se.color}" stroke-width="3" stroke-linejoin="round" stroke-linecap="round"/>`; });
  routes.forEach((r, i) => { const c = color(r.vehicle_id, i);
    r.points.forEach((p, j) => { const [x, y] = P(p[0], p[1]);
      h += j === 0 ? `<rect x="${x - 7}" y="${y - 7}" width="14" height="14" rx="1" class="m-hole" stroke="${c}" stroke-width="2"/><text x="${x}" y="${y + 4}" text-anchor="middle" font-size="9" font-weight="700" fill="${c}">H</text>`
        : `<circle cx="${x}" cy="${y}" r="9" class="m-hole" stroke="${c}" stroke-width="2"/><text x="${x}" y="${y + 4}" text-anchor="middle" font-size="10" font-weight="700" fill="${c}">${j}</text>`; }); });
  series.forEach(se => { h += `<g id="veh-${se.key}"><circle r="8" fill="${se.color}" class="m-halo" stroke-width="2.5"/></g>`; });
  // scale bar + north arrow
  const sb = step * s, [bx, by] = [M - 12, H - 16];
  h += `<g font-size="11" class="m-ink"><line x1="${bx}" y1="${by}" x2="${bx + sb}" y2="${by}" class="m-line" stroke-width="2"/>
    <line x1="${bx}" y1="${by - 4}" x2="${bx}" y2="${by + 1}" class="m-line" stroke-width="2"/><line x1="${bx + sb}" y1="${by - 4}" x2="${bx + sb}" y2="${by + 1}" class="m-line" stroke-width="2"/>
    <text x="${bx + sb + 6}" y="${by + 4}">${step} m</text>
    <g transform="translate(${W - 26},30)"><path d="M0,-14 L6,6 L0,2 L-6,6 Z" class="m-ink"/><text y="20" text-anchor="middle" font-weight="700">N</text></g></g>`;
  svg.innerHTML = h;
  $('legend').innerHTML = [...new Set(routes.map(r => r.vehicle_id).concat(series.map(s => s.vid)))].map((v, i) =>
    `<span><span class="sw" style="border-color:${color(v, i)}"></span>${VNAME(v)}</span>`).join('') +
    `<span><span class="sw dash" style="border-color:var(--muted)"></span>${T('planificado')}</span><span><span class="sw" style="border-color:var(--muted)"></span>${T('ejecutado')}</span>`;
}

function idx(ts, time) { let lo = 0, hi = ts.length - 1; if (time < ts[0]) return -1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (ts[m] <= time) lo = m; else hi = m - 1; } return lo; }

function render() {
  if (!anim || !view) return;
  anim.series.forEach(se => {
    const i = idx(se.ts, t), g = $('veh-' + se.key), line = $('drv-' + se.key);
    if (i < 0) { g.setAttribute('visibility', 'hidden'); line.setAttribute('points', ''); return; }
    line.setAttribute('points', se.pts.slice(0, i + 1).map(p => view.P(p[0], p[1]).map(v => v.toFixed(1)).join(',')).join(' '));
    const [x, y] = view.P(se.pts[i][0], se.pts[i][1]);
    g.setAttribute('transform', `translate(${x.toFixed(1)},${y.toFixed(1)})`); g.setAttribute('visibility', 'visible');
  });
  $('clock').textContent = `${num(t, 1)} / ${num(anim.duration, 1)} s`;
  $('scrub').value = Math.round(1000 * t / Math.max(anim.duration, 1e-9));
  document.querySelectorAll('#timeline li[data-t]').forEach(li => li.classList.toggle('done', Number(li.dataset.t) <= t));
  if (t >= anim.duration && playing) { playing = false; $('play').textContent = '▶'; }
}

const TICK_MS = 50;   // timer on performance.now(): also runs headless, where animation frames are never produced
function tick() { if (!playing) return; const now = performance.now();
  if (last !== null) t = Math.min(anim.duration, t + (now - last) / 1000 * Number($('rate').value));
  last = now; render(); timer = setTimeout(tick, TICK_MS); }

async function openMission(id) {
  playing = false; clearTimeout(timer); anim = null;
  const d = await getJSON('/api/missions/' + encodeURIComponent(id)); d.id = id; const row = rows.find(r => r.id === id) || {};
  const rep = d.report || {};
  $('list').hidden = true; $('detail').hidden = false; window.scrollTo(0, 0);
  $('title').textContent = row.kind ? title(row) : id;
  $('pills').innerHTML = `<span class="pill outline">${KIND[row.kind] || 'Registro'}</span>${pill(STATE, row.state || rep.global)}${pill(EVIDENCE, d.evidence || row.evidence)}${(d.simulator || row.simulator) === 'gazebo' ? `<span class="pill outline">Gazebo</span>` : ''}${d.annotation ? pill(NOTE, d.annotation.validity) : ''}`;
  $('ids').innerHTML = `${T('ref.')} ${esc(ref(id))}<br>${fmtDate(row.created_at)}`;
  // The report summary opens with internal identifiers and raw states; the header and the strips already say that.
  $('summary').textContent = (rep.summary_es || '').split(/(?<=\.)\s+/).filter(x => !/EXE-|SUP-|\b\w+_0\d: /.test(x)).join(' ');
  if (d.annotation?.note) $('summary').innerHTML += `<br><b>Nota:</b> ${esc(d.annotation.note)}`;
  const tracks = d.executed_tracks || [];
  if (tracks.length && tracks.some(tr => tr.times && tr.times.length)) {
    const t0 = Math.min(...tracks.map(tr => tr.times[0]));
    const series = tracks.map((tr, i) => ({key: i, vid: tr.vehicle_id, color: color(tr.vehicle_id, i), pts: tr.points, ts: tr.times.map(x => x - t0)}));
    anim = {series, duration: Math.max(...series.map(s => s.ts[s.ts.length - 1])), events: [], rover: false};
  } else if (d.replay) {
    const r = await getJSON(d.replay);
    if (r.samples.length) anim = {series: [{key: 0, vid: 'rover_01', color: color('rover_01'), pts: r.samples.map(p => [p.x, p.y]), ts: r.samples.map(p => p.t)}],
      duration: r.duration_s, events: r.events || [], rover: true, recorded: r.recorded_samples, source: r.source};
  }
  stepper(d, row); kpisDetail(d, row); drawMap(d); vehicles(d); timeline(d); files(d, id);
  $('player').hidden = !anim;
  $('maphint').textContent = anim ? (anim.rover ? 'Posiciones de odometría grabadas del rover (no es una animación calculada).'
      : 'Trayectorias registradas por cada autopiloto ArduPilot SITL. Pulsa ▶ para reproducirlas en su orden real.')
    : 'Solo se muestran las rutas planificadas: esta misión no tiene telemetría de ejecución.';
  if (anim) { t = anim.duration; render(); }
}

$('play').onclick = () => { if (!anim) return; if (t >= anim.duration) t = 0; playing = !playing;
  $('play').textContent = playing ? '❚❚' : '▶'; last = null; if (playing) { clearTimeout(timer); timer = setTimeout(tick, 0); } };
$('scrub').oninput = (e) => { if (!anim) return; t = anim.duration * Number(e.target.value) / 1000; render(); };
$('back').onclick = (e) => { e.preventDefault(); go(null); };

// Deep link (shareable instant, also used for headless verification): ?mission=<id>&t=<s>&rate=<x>&play=1
async function route() {
  const q = new URLSearchParams(location.search);
  if (!q.get('mission')) { playing = false; $('detail').hidden = true; $('list').hidden = false; renderList(); return; }
  await openMission(q.get('mission'));
  if ([...$('rate').options].some(o => o.value === q.get('rate'))) $('rate').value = q.get('rate');
  if (anim && q.get('t')) { t = Math.min(anim.duration, Math.max(0, Number(q.get('t')))); render(); }
  if (anim && q.get('play') === '1') $('play').click();
}

async function boot() { rows = await getJSON('/api/missions'); await route(); document.body.dataset.ready = '1'; }
boot().catch(e => { $('missions').innerHTML = `<tr><td colspan="6" class="empty">${T('Error al cargar:')} ${esc(e.message)}</td></tr>`; document.body.dataset.ready = '1'; });
