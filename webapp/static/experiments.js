const node = id => document.getElementById(id);
const text = (tag, value) => { const el = document.createElement(tag); el.textContent = value; return el; };
const get = async path => { const r = await fetch(path); if (!r.ok) throw Error(`HTTP ${r.status}`); return r.json(); };
function table(id, headers, rows) {
  const target = node(id); target.replaceChildren(); const head = document.createElement('tr');
  headers.forEach(v => head.append(text('th', v))); target.append(head);
  rows.forEach(values => { const row = document.createElement('tr'); values.forEach(v => row.append(text('td', v ?? 'No disponible'))); target.append(row); });
}
async function openRun(id) {
  const d = await get('/api/experiments/' + encodeURIComponent(id)), r = d.report;
  node('detail').hidden = false; node('title').textContent = `${r.mission_id ?? 'Sin misión generada'} · ${r.status}`;
  node('kind').textContent = `${r.data_kind} · ${r.interpretation} · comandos físicos: ${r.physical_commands_sent} · Opik remoto: ${r.opik_remote_sent}`;
  node('request').textContent = r.stages.find(s => s.stage === 'request_received')?.request ?? 'No registrado';
  table('stages', ['Etapa','Estado','Tiempo s','Motivo / comprobación'], r.stages.map(s => [s.stage,s.status,s.duration_s,JSON.stringify(s.reason ?? s.statuses ?? s.source ?? '')]));
  table('vehicles', ['Vehículo','SYSID','Estado','Hash plan','Tiempo modelo s','Liberado'],Object.entries(r.execution?.vehicles ?? {}).map(([v,x]) => [v,x.binding?.sysid,x.status,x.plan_sha256,x.result?.duration_s,x.released]));
  node('errors').textContent = JSON.stringify(r.errors, null, 2); node('correlation').textContent = JSON.stringify(r.correlation ?? {run_id:r.run_id}, null, 2);
  node('files').replaceChildren(...d.artifacts.map(f => {const li = document.createElement('li'), a = text('a',f); a.href = '/api/experiments/' + encodeURIComponent(id) + '/artifact/' + f.split('/').map(encodeURIComponent).join('/');a.target='_blank';li.append(a);return li;}));
  node('limits').replaceChildren(...r.limitations.map(v => text('li',v)));
  history.replaceState(null,'','?run=' + encodeURIComponent(id));
}
get('/api/experiments').then(runs => {node('runs').replaceChildren(...runs.map(r => {const b=text('button',`${r.id} · ${r.status} · ${r.data_kind}`);b.onclick=()=>openRun(r.id);return b;}));const id=new URLSearchParams(location.search).get('run');if(id) return openRun(id);}).catch(e=>node('runs').textContent=e.message);
