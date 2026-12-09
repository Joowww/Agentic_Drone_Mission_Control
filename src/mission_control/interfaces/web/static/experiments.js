const node = id => document.getElementById(id);
const text = (tag, value) => { const el = document.createElement(tag); el.textContent = value; return el; };
const get = async path => { const r = await fetch(path); if (!r.ok) throw Error(`HTTP ${r.status}`); return r.json(); };
function table(id, headers, rows) {
  const target = node(id); target.replaceChildren(); const head = document.createElement('tr');
  headers.forEach(v => head.append(text('th', v))); target.append(head);
  rows.forEach(values => { const row = document.createElement('tr'); values.forEach(v => row.append(text('td', v ?? 'No disponible'))); target.append(row); });
}
function agentSummary(message) {
  const p=message.payload, parts=['action','decision','status','result','reason','recommendation','global_validation']
    .filter(k=>p[k]!==undefined).map(k=>`${k}: ${p[k]}`);
  if(p.sector) parts.push(`${p.sector.sector_id}: ${p.sector.points.join(', ')}`);
  if(p.points) parts.push(`${T('puntos')}: ${p.points.join(', ')}`);
  if(p.missing?.length) parts.push(`${T('pendiente')}: ${p.missing.join(', ')}`);
  if(p.vehicle_validation) parts.push(`${T('validación')}: ${p.vehicle_validation.status}`);
  if(p.candidate?.status) parts.push(`${T('alternativa')}: ${p.candidate.status}`);
  return parts.join(' · ') || Object.keys(p).join(', ');
}
async function openRun(id) {
  const d = await get('/api/experiments/' + encodeURIComponent(id)), r = d.report;
  node('detail').hidden = false; node('title').textContent = `${r.mission_id ?? T('Sin misión generada')} · ${r.status}`;
  node('kind').textContent = `${r.data_kind} · ${r.interpretation} · ${T('comandos físicos')}: ${r.physical_commands_sent} · ${T('Opik remoto')}: ${r.opik_remote_sent}`;
  node('request').textContent = (r.recorded_stages ?? r.stages).find(s => s.stage === 'request_received')?.request ?? T('No registrado');
  table('stages', ['Etapa','Estado','Tiempo s','Motivo / comprobación'], [...(r.recorded_stages ?? []).map(s=>({...s,stage:T('Registrado')+': '+s.stage})),...r.stages].map(s => [s.stage,s.status,s.duration_s,JSON.stringify(s.reason ?? s.statuses ?? s.source ?? '')]));
  node('errors').textContent = JSON.stringify(r.errors, null, 2); node('correlation').textContent = JSON.stringify(r.correlation ?? {run_id:r.run_id}, null, 2);
  node('files').replaceChildren(...d.artifacts.map(f => {const li = document.createElement('li'), a = text('a',f); a.href = '/api/experiments/' + encodeURIComponent(id) + '/artifact/' + f.split('/').map(encodeURIComponent).join('/');a.target='_blank';li.append(a);return li;}));
  node('limits').replaceChildren(...r.limitations.map(v => text('li',v)));
  const view = await get('/api/experiments/' + encodeURIComponent(id) + '/view');
  if(view.recorded_request) node('request').textContent=view.recorded_request.text;
  table('vehicles',['Vehículo','SYSID','Estado registrado','Hash plan','Origen','Recursos liberados'],view.vehicles.map(v=>[v.vehicle_id,v.sysid,
    v.source_data_kind==='SIMULATED_ADAPTER'&&v.state==='COMPLETED'?'COMPLETED_SIMULATED_ADAPTERS':v.state,v.plan_hash,v.source_data_kind,v.released]));
  plot(view.vehicles);
  table('channels',['Vehículo','Posición WGS84','Altura relativa m','Velocidad m/s','Modo','Waypoint','Conexión histórica','Armado al final (resumen)','Reloj'],view.vehicles.map(v=>[v.vehicle_id,
    v.latest.latitude_deg!==undefined?`${v.latest.latitude_deg}, ${v.latest.longitude_deg}`:null,v.latest.relative_height_m,v.latest.speed_mps,v.latest.mode,
    v.current_waypoint,v.recorded_connected,v.final_armed_summary,v.sample_clock]));
  table('events',['Vehículo','Evento','Tiempo de origen s','Timestamp registrado'],view.events.map(e=>[e.vehicle_id,e.payload.event ?? e.type,e.payload.sample_t_s,e.sent_at]));
  table('agentmessages',['Secuencia','Emisor','Receptor','Vehículo','Mensaje','Revisión','Referencia','Resumen; contenido completo en artefactos'],(view.agent_messages ?? []).map(m=>[m.sequence,m.sender,m.recipient,m.vehicle_id,m.type,m.revision,m.in_reply_to,agentSummary(m)]));
  node('inferencepanel').hidden=!(view.model_calls?.length);
  if(view.model_calls?.length) table('modelcalls',['Rol','Proveedor / modelo','Origen','Estado de respuesta','Tiempo s','Tokens declarados','Propuesta o fallo'],view.model_calls.map(c=>[c.role,`${c.provider} / ${c.response_model??c.requested_model??T('no registrado')}`,c.data_kind??T('SIN RESPUESTA'),c.status,c.duration_s,JSON.stringify(c.usage),JSON.stringify(c.proposal??{error_class:c.error_class,error_code:c.error_code})]));
  const preparation=view.preparation;
  node('preparationpanel').hidden=!preparation;
  if(preparation){
    node('preparationstatus').textContent=`${preparation.status} · ${T('evaluado')} ${preparation.evaluated_at_utc} · ${T('perfil')} ${preparation.rover_profile} · ${T('ejecución: NO INICIADA · autorización real: NO')} · ${preparation.reasons.join('; ')}`;
    table('preparationtasks',['Vehículo / SYSID previsto','Tarea del agente → ejecutor','SHA-256 del plan','Dependencias declaradas','Aprobación de prueba registrada'],preparation.vehicles.map(v=>[`${v.vehicle_id} / ${v.binding.sysid}`,`${v.agent_task_id} → ${v.executor_task_id}`,v.plan_sha256,v.dependencies.map(d=>`${d.after}: ${d.condition}`).join(', ')||T('Sin dependencia declarada'),preparation.test_approval_checks[v.vehicle_id]?.status]));
    table('preparationmessages',['Secuencia','Emisor','Receptor','Vehículo','Evento','Resultado'],(view.preparation_messages??[]).map(m=>[m.sequence,m.sender,m.recipient,m.vehicle_id,m.type,agentSummary(m)]));
  }
  node('decisions').textContent=JSON.stringify(view.planning_decisions?.length?{planificacion:view.planning_decisions,ejecucion:view.decisions}:view.decisions,null,2);
  node('validations').textContent=JSON.stringify(view.validations,null,2);
  node('gaps').replaceChildren(...view.gaps.map(g=>text('li',g)));
  history.replaceState(null,'','?run=' + encodeURIComponent(id));
}
get('/api/experiments').then(runs => {if(!runs.length) node('runs').append(text('p','No hay ejecuciones del pipeline experimental en este equipo. Se listan las de la carpeta de resultados del pipeline cuando existen.'));node('runs').replaceChildren(...node('runs').childNodes,...runs.map(r => {const b=text('button',`${r.id} · ${r.status} · ${r.data_kind}`);b.className='chip';b.onclick=()=>openRun(r.id).catch(e=>node('errors').textContent=e.message);return b;}));const id=new URLSearchParams(location.search).get('run');if(id) return openRun(id);}).catch(e=>node('runs').textContent=e.message);

function plot(vehicles) {
  const svg=node('trajectory');svg.replaceChildren();node('legend').replaceChildren();
  const points=vehicles.flatMap(v=>[...v.planned,...v.executed]).filter(p=>Number.isFinite(p.longitude_deg)&&Number.isFinite(p.latitude_deg));
  if(!points.length){node('legend').append(text('li','No hay coordenadas registradas'));return;}
  const lat0=points.reduce((s,p)=>s+p.latitude_deg,0)/points.length;
  const cos=Math.cos(lat0*Math.PI/180);
  const xs=points.map(p=>p.longitude_deg*cos),ys=points.map(p=>p.latitude_deg);
  const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...ys),maxY=Math.max(...ys);
  const scale=Math.min(700/Math.max(maxX-minX,1e-8),280/Math.max(maxY-minY,1e-8));
  const colors=['#0f9d58','#d97706','#7c3aed','#2563eb'];
  vehicles.forEach((v,i)=>{
    const color=colors[i%colors.length];
    for(const [name,dashed] of [['planned',true],['executed',false]]){
      const path=document.createElementNS('http://www.w3.org/2000/svg','polyline');
      path.setAttribute('points',v[name].filter(p=>Number.isFinite(p.longitude_deg)&&Number.isFinite(p.latitude_deg)).map(p=>`${30+(p.longitude_deg*cos-minX)*scale},${310-(p.latitude_deg-minY)*scale}`).join(' '));
      path.setAttribute('fill','none');path.setAttribute('stroke',color);path.setAttribute('stroke-width',dashed?'2':'3');
      if(dashed)path.setAttribute('stroke-dasharray','7 5');svg.append(path);
    }
    const item=text('li',`${v.vehicle_id} · SYSID ${v.sysid ?? T('no registrado')} · ${v.source_data_kind} · ${v.state} · ${T('{a}/{b} muestras', {a: v.shown_samples, b: v.total_samples})} · ${T('waypoint actual')}: ${v.current_waypoint ?? T('no registrado')}`);
    item.style.color=color;node('legend').append(item);
  });
}
