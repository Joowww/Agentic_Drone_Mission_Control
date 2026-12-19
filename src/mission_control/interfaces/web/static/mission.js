// Create-mission screen. The operator picks the model (with its notice), talks to the supervisor, and the plan
// appears on the map: one icon per vehicle, grey until the operator authorizes it, light green once authorized,
// strong green while it flies. Each authorization is the operator's, one vehicle at a time.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const num = (v) => (Math.abs(v) < 0.005 ? 0 : Number(v)).toLocaleString(window.LOCALE || "es-ES", {maximumFractionDigits: 2});
const store = {
  get: (k) => localStorage.getItem("sfm." + k),
  set: (k, v) => (v == null ? localStorage.removeItem("sfm." + k) : localStorage.setItem("sfm." + k, v)),
};
const S = {replay: null, replayTimer: null, status: null, vehicles: [], scenario: store.get("scenario"), simulator: store.get("simulator"), model: store.get("model"), vpn: store.get("vpn") === "1", session: store.get("session"),
           mission: store.get("mission"), exe: store.get("exe"), result: JSON.parse(store.get("result") || "null"),
           job: null, view: null, live: null, flying: null, selected: null};

async function api(path, body) {
  const opt = body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json", "X-TFG-Console": "1"},
                                          body: JSON.stringify(body)};
  const r = await fetch("/api/console/" + path, opt);
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || "HTTP " + r.status);
  return d;
}

// ------------------------------------------------------------------ models
const MODEL_INFO = {
  "ollama-local": {
    name: "Qwen local", sub: T("Qwen3 4B en este PC, con Ollama"),
    title: T("Modelo local: Qwen3 4B"),
    body: (st) => `<p>${T("Este modelo se ejecuta en tu ordenador. Para usarlo tienes que tener <b>Qwen3 4B descargado en Ollama</b> en este PC; si no está, la planificación no funcionará.")}</p>
      <ul><li>${T("No necesita internet ni credenciales.")}</li><li>${T("Es el más lento y el menos preciso de los tres.")}</li></ul>
      <p>${T("Estado ahora:")} ${st.ollama.up ? `<span class="state ok">${T("Ollama en marcha")}</span>`
        : `<span class="state bad">${T("Ollama parado")}</span> <button id="startollama" class="ghost" type="button">${T("Arrancar")}</button>`}</p>`,
    ready: (st) => st.ollama.up,
  },
  "aida-qwen": {
    name: "AIDA", sub: T("Qwen en el servidor AIDA, en línea"),
    title: "AIDA · Qwen",
    body: (st) => `<p>${T("Modelo remoto: funciona desde cualquier red con conexión a internet.")}</p>
      <p>${T("Credencial en este equipo:")} ${cred(st, "aida-qwen")}</p>`,
    ready: (st) => model(st, "aida-qwen").credential,
  },
  eetac: {
    name: "EETAC", sub: T("Modelo de la escuela, con wifi EETAC o VPN"),
    title: T("Modelo de la EETAC"),
    body: (st) => `<p>${T("El modelo de la escuela solo responde desde la <b>wifi de la EETAC</b> o con la <b>VPN UPCLink</b> conectada.")}</p>
      <p>${T("Al aceptar confirmas que estás en una de las dos.")}</p>
      <p>${T("Credencial en este equipo:")} ${cred(st, "eetac")}</p>`,
    ready: (st) => model(st, "eetac").credential,
  },
};
const model = (st, id) => st.models.find((m) => m.id === id) || {};
const cred = (st, id) => (model(st, id).credential ? `<span class="state ok">${T("presente")}</span>` : `<span class="state bad">${T("no encontrada")}</span>`);

function showPicker() {
  $("models").innerHTML = Object.entries(MODEL_INFO).map(([id, m]) =>
    `<button class="model" type="button" data-id="${id}"><strong>${m.name}</strong><span>${m.sub}</span></button>`).join("");
  $("models").querySelectorAll(".model").forEach((b) => { b.onclick = () => showNotice(b.dataset.id); });
  $("picker").hidden = false;
}
function showNotice(id) {
  const m = MODEL_INFO[id], st = S.status;
  $("ntitle").textContent = m.title;
  $("nbody").innerHTML = m.body(st);
  $("naccept").disabled = !m.ready(st);
  $("notice").hidden = false;
  if ($("startollama")) $("startollama").onclick = async () => {
    $("startollama").disabled = true; $("startollama").textContent = T("Arrancando…");
    try { await waitJob((await api("ollama", {})).id); } catch (e) { /* shown by the refreshed state */ }
    S.status = await api("status"); showNotice(id);
  };
  $("naccept").onclick = () => {
    if (S.model && S.model !== id) { S.session = null; store.set("session", null); }   // one Hermes profile per model
    S.model = id; S.vpn = id === "eetac"; store.set("model", id); store.set("vpn", S.vpn ? "1" : null);
    $("notice").hidden = true; $("picker").hidden = true; showModel();
  };
  $("nclose").onclick = () => { $("notice").hidden = true; };
}
function showModel() {
  const chip = $("modelchip");
  chip.hidden = !S.model;
  if (S.model) chip.textContent = MODEL_INFO[S.model].name;
}

// ------------------------------------------------------------------ chat
function chatItem(who, text, cls) {
  const li = document.createElement("li");
  li.className = cls || "";
  li.innerHTML = (who ? `<span class="who">${esc(who)}</span>` : "") + esc(text).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  return li;
}
function say(who, text, cls) {
  $("chat").append(chatItem(who, text, cls));
  $("chat").scrollTop = $("chat").scrollHeight;
  const hist = JSON.parse(store.get("chat") || "[]");
  hist.push([who, text, cls || ""]);
  store.set("chat", JSON.stringify(hist.slice(-40)));
}
function thinking(on, label) {
  let li = $("chat").querySelector(".thinking");
  if (on && !li) { li = chatItem("Supervisor", "", "thinking"); $("chat").append(li); }
  if (li && on) li.innerHTML = `<span class="who">Supervisor</span><span class="dots">${esc(label)}</span>`;
  if (li && !on) li.remove();
  $("chat").scrollTop = $("chat").scrollHeight;
}
function busy(on) {
  for (const id of ["send", "plandirect"]) $(id).disabled = on;
  document.querySelectorAll("#steps button").forEach((b) => { if (on) b.disabled = true; });
  if (!on) renderSteps();
}

async function waitJob(id, onTick) {
  for (;;) {
    const job = await api("jobs/" + id);
    if (onTick) await onTick(job);
    if (!job.running) return job;
    await new Promise((r) => setTimeout(r, 1000));
  }
}
const LABEL = {opik_export: "preparando el JSON para Opik", plan_check: "comprobando para el DroneLab", import: "importando y validando", chat: "pensando", plan: "planificando", approve: "registrando la autorización", fly: "volando"};
async function follow(id) {
  S.job = id; store.set("job", id); busy(true);
  try {
    const job = await waitJob(id, async (j) => {
      if (j.kind === "fly") { S.flying = j.seconds; await loadLive(); renderSteps(); }
      else thinking(true, `${T(LABEL[j.kind] || "trabajando")} · ${j.seconds} s`);
    });
    thinking(false);
    const r = job.result || {};
    if (job.kind === "chat") {
      if (r.session) { S.session = r.session; store.set("session", r.session); }
      say("Supervisor", r.reply || (job.code === 0 ? T("(sin respuesta)") : T("No he podido responder (error {c}).", {c: job.code})));
    } else if (job.kind === "approve") {
      say("", job.code === 0 ? T("{v} autorizado.", {v: r.vehicle}) : T("La autorización de {v} no se ha registrado: ", {v: r.vehicle})
        + (job.log.slice(-1)[0] || "error " + job.code), "sys");
    } else if (job.kind === "fly") {
      S.flying = null;
      S.result = {ok: job.code === 0, verify: r.verify || null, run: r.run || null, opik: !!r.opik};
      store.set("result", JSON.stringify(S.result));
      say("", T(job.code === 0 ? "Ejecución completada." : "La ejecución no ha terminado bien.")
        + (r.verify ? " " + T("Verificación:") + " " + r.verify : ""), "sys");
      notifyEnd(job.code === 0, r.verify);
    } else if (job.kind === "opik_export") {
      if (r.ready) {
        say("", T("JSON para Opik preparado. No se ha enviado nada: en Opik puedes importarlo a mano."), "sys");
        location.href = "/api/console/opik-export/" + encodeURIComponent(r.execution_id);
      } else say("", T("No se ha podido preparar el JSON para Opik:") + " " + (job.log.slice(-1)[0] || ""), "sys");
    } else if (job.kind === "plan_check") {
      say("", r.verdict ? T("Comprobación para el DroneLab: {v}. Es informativa: no autoriza ningún vuelo.", {v: r.verdict})
        : T("La comprobación para el DroneLab no ha dado veredicto:") + " " + (job.log.slice(-1)[0] || ""), "sys");
    } else if (job.kind === "import") {
      if (r.mission_id) { S.importing = false; say("", T("Plan importado y validado por el supervisor."), "sys"); }
      else say("", T("El supervisor no ha aceptado los .plan:") + " " + ((r.reasons || []).join(" · ") || job.log.slice(-1)[0] || "error " + job.code), "sys");
    } else if (job.code !== 0) {
      say("", T("La planificación no ha terminado bien.") + " " + (job.log.slice(-1)[0] || ""), "sys");
    }
    if (r.mission_id) { setMission(r.mission_id); await loadMission(true); }
    else if (job.kind === "approve" || job.kind === "fly") await loadMission(false);
  } catch (e) {
    thinking(false); say("", e.message, "sys");
  }
  S.job = null; store.set("job", null); busy(false);
}
function requireModel() {
  if (S.model) return true;
  showPicker();
  return false;
}
async function send() {
  const text = $("text").value.trim();
  if (!text || !requireModel()) return;
  if (S.status.models.find((m) => m.id === S.model)?.chat === false) {
    say("", T("Este modelo no puede conversar con Hermes, así que planifico directamente."), "sys");
    return planDirect();
  }
  $("text").value = "";
  say(T("Tú"), text, "op");
  try { follow((await api("chat", {text, model: S.model, session: S.session, vpn: S.vpn, scenario: S.scenario})).id); }
  catch (e) { say("", e.message, "sys"); }
}
async function planDirect() {
  const text = $("text").value.trim();
  if (!text || !requireModel()) return;
  $("text").value = "";
  say(T("Tú"), text, "op");
  try { follow((await api("plan", {text, model: S.model, vpn: S.vpn, scenario: S.scenario})).id); }
  catch (e) { say("", e.message, "sys"); }
}

// ------------------------------------------------------------------ mission state
// grey: waiting for its authorization · light green: authorized for this execution · strong green: armed and flying
const isRover = (v) => v.role === "rover";
function liveOf(v) {
  const l = (S.live && S.live.vehicles[v.vehicle_id]) || null;
  if (!l || !S.replay) return l;
  const upto = l.samples.filter((x) => x.t <= S.replay.t0 + S.replay.t);         // replay: only what was recorded so far
  const up = (x) => (isRover(v) ? x.speed > 0.05 : x.alt > 0.3);                  // off the ground, or the rover rolling
  const first = l.samples.findIndex(up), last = l.samples.length - 1 - [...l.samples].reverse().findIndex(up);
  const n = upto.length, now = first >= 0 && n > first && n <= last + 1;          // between first and last movement
  return {...l, samples: upto, armed: now, was_armed: first >= 0 && n > last + 1};
}
function stateOf(v) {
  const l = liveOf(v);
  if (l && l.armed) return "flying";
  if (l && l.was_armed) return "done";
  return valid(v) ? "armed" : "pending";
}
const valid = (v) => !!(v.approval && !v.approval.expired);
const hhmm = (iso) => (iso ? new Date(iso).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) : "");
const minutesLeft = (v) => (v.approval && v.approval.expires ? (new Date(v.approval.expires) - Date.now()) / 60000 : null);
const count = (n, one, many) => T(n === 1 ? one : many, {n});
const STATE_TEXT = {pending: "pendiente de autorizar", armed: "autorizado", flying: "en vuelo", done: "misión terminada"};

// ------------------------------------------------------------------ replay and end-of-flight notice
// The replay redraws the recorded positions at four times their pace; nothing is sent to any vehicle.
function replay() {
  const all = Object.values((S.live && S.live.vehicles) || {}).flatMap((l) => l.samples);
  if (!all.length) { say("", T("No hay posiciones registradas para repetir."), "sys"); return; }
  const t0 = Math.min(...all.map((x) => x.t)), end = Math.max(...all.map((x) => x.t)) - t0;
  S.replay = {t0, t: 0, end};
  const tick = () => {
    if (!S.replay) return;
    S.replay.t += 1;                                  // 250 ms per tick, 1 s of flight: ×4
    drawMap(S.vehicles); renderSteps();
    if (S.replay.t >= end) { S.replay = null; drawMap(S.vehicles); renderSteps(); return; }
    S.replayTimer = setTimeout(tick, 250);
  };
  tick();
}
function stopReplay() { clearTimeout(S.replayTimer); S.replay = null; drawMap(S.vehicles); renderSteps(); }
function askNotify() {
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission();
}
function notifyEnd(ok, verify) {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  new Notification("SafeFlight Planner", {icon: "/icon.svg", tag: "flight",
    body: T(ok ? "Ejecución completada." : "La ejecución no ha terminado bien.") + (verify ? " " + verify : "")});
}

function setMission(id) {
  S.mission = id; S.exe = null; S.result = null; S.live = null; S.selected = null;
  store.set("mission", id); store.set("exe", null); store.set("result", null);
}
async function loadMission(fresh) {
  if (!S.mission) { S.view = null; $("viewerlink").hidden = true; drawMap([]); renderSteps(); return; }
  try {
    if (!S.exe) { S.exe = (await api("execution-id")).execution_id; store.set("exe", S.exe); }
    S.view = await api("missions/" + encodeURIComponent(S.mission) + "?execution=" + encodeURIComponent(S.exe));
  } catch (e) {
    setMission(null); S.view = null; drawMap([]); renderSteps(); return;
  }
  if (S.view.run && !S.result) {
    const r = S.view.run;
    S.result = {ok: r.global === "COMPLETED" && r.verified, verify: `${r.global} · ${r.ok}/${r.total} ${T("comprobaciones")}`, run: r.run};
  }
  const zone = S.status.scenarios.find((x) => x.label === S.view.scenario);     // the selector follows the open mission
  if (zone && zone.id !== S.scenario) { S.scenario = zone.id; store.set("scenario", zone.id); $("scenario").value = zone.id; }
  $("viewerlink").hidden = false;
  $("viewerlink").href = "/index.html?mission=" + encodeURIComponent((S.result && S.result.run) || S.mission);
  await loadLive();
  if (fresh) {
    const d = S.view.vehicles.filter((v) => !isRover(v)).length, r = S.view.vehicles.length - d;
    say("", T("Plan listo:") + " " + count(d, "{n} dron", "{n} drones") + " " + T("y") + " " + count(r, "{n} rover", "{n} rovers") + ". "
      + T("Están en gris en el mapa porque falta autorizarlos uno a uno."), "sys");
    const INFER = {ground_point_count: "puntos terrestres del rover", drones_requested: "drones", rovers_requested: "rovers",
                   aerial_sectors: "sectores aéreos", return_to_start: "volver al inicio", altitude_m: "altura"};
    if ((S.view.inferred || []).length)
      say("", T("Atención: tu petición no lo decía y el modelo lo ha deducido:") + " "
        + S.view.inferred.map((x) => `${T(INFER[x.field] || x.field)} = ${JSON.stringify(x.value)}`).join(", ")
        + ". " + T("Revísalo antes de autorizar; si no es lo que querías, pídelo de nuevo con más detalle."), "warn");
  }
  renderSteps();
}
async function loadLive() {
  if (S.exe && (S.flying != null || S.result)) {
    try { S.live = await api("telemetry/" + S.exe); } catch (e) { /* keep the last picture */ }
  }
  drawMap(S.view ? S.view.vehicles : []);
}

// ------------------------------------------------------------------ authorization and flight (side panel)
function facts(v) {
  const alt = v.altitudes_m.filter((a) => a > 0);
  return {
    route: count(v.waypoints, "Ruta de {n} punto dentro de la zona", "Ruta de {n} puntos dentro de la zona")
      + (v.takeoff ? T(", con despegue") : "") + (v.land ? T(" y aterrizaje") : ""),
    height: alt.length ? T("Altura máxima {h} m", {h: num(Math.max(...alt))}) : T("Recorrido por tierra, sin altura"),
    speed: v.speed_mps != null ? T("Velocidad máxima {s} m/s", {s: num(v.speed_mps)}) : T("Velocidad del autopiloto (sin límite en el plan)"),
    ca: [`ruta de ${v.waypoints} punts dins de la zona`, alt.length ? `altura màxima ${num(Math.max(...alt))} m` : "recorregut per terra",
         v.speed_mps != null ? `velocitat màxima ${num(v.speed_mps)} m/s` : "velocitat de l'autopilot"],
  };
}
async function planCheck() {
  try { follow((await api("plan-check", {mission_id: S.mission})).id); } catch (e) { say("", e.message, "sys"); }
}
function operator() { return (S.status && S.status.operator) || "operador"; }

function renderSteps() {
  const box = $("steps"), v = S.view;
  if (S.importing && !v) { renderImport(box); return; }
  if (!v) { box.hidden = true; return; }
  box.hidden = false;
  const total = v.vehicles.length, done = v.vehicles.filter(valid).length;
  if (S.flying != null) {
    const sec = Math.floor(S.flying), m = Math.floor(sec / 60), s = String(sec % 60).padStart(2, "0");
    box.innerHTML = `<div class="step-head"><b>${T("Vuelo en curso")}</b><span>${m}:${s}</span></div>`
      + `<p class="muted small">${esc(S.status.simulators[S.simulator] || "")} · ${T("el mapa y las alturas se actualizan solos.")}</p>`;
    return;
  }
  if (S.replay) {
    const sec = Math.floor(S.replay.t), m = Math.floor(sec / 60), ss = String(sec % 60).padStart(2, "0");
    box.innerHTML = `<div class="step-head"><b>${T("Repetición del vuelo")}</b><span>${m}:${ss} · ×4</span></div>`
      + `<div class="bar"><i style="width:${(100 * S.replay.t / S.replay.end).toFixed(1)}%"></i></div>`
      + `<p class="muted small">${T("Posiciones registradas, a cuatro veces su velocidad.")}</p>`
      + `<div class="step-actions"><button id="stopreplay" class="ghost" type="button">${T("Parar")}</button></div>`;
    $("stopreplay").onclick = stopReplay;
    return;
  }
  if (S.result) {
    const r = S.result;
    box.innerHTML = `<div class="step-head"><b>${T(r.ok ? "Ejecución completada" : "La ejecución no ha terminado bien")}</b>`
      + `<span class="mono">${esc(S.exe)}</span></div>`
      + (r.verify ? `<p class="small">${esc(r.verify)}</p>` : "")
      + (r.opik ? `<p class="muted small">${T("Enviada a Opik.")}</p>` : "")
      + `<div class="step-actions result"><button id="replay" class="ghost" type="button">${T("Repetir el vuelo")}</button>`
      + `<button id="report" class="ghost" type="button">${T("Informe PDF")}</button>`
      + (r.run ? `<a class="ghost" href="/index.html?mission=${encodeURIComponent(r.run)}">${T("Ver en el visor")}</a>` : "") + `</div>`
      + `<div class="step-actions opik"><a class="linkish" href="${esc(S.status.opik_url)}" target="_blank" rel="noopener">${T("Abrir Opik")}</a>`
      + `<button id="opikjson" class="linkish" type="button">${T("Descargar el JSON para Opik")}</button>`
      + `<button id="again" class="linkish" type="button">${T("Volver a volar")}</button></div>`;
    $("opikjson").onclick = async () => {
      try { follow((await api("opik-export", {mission_id: S.mission, execution_id: S.exe})).id); } catch (e) { say("", e.message, "sys"); }
    };
    $("replay").onclick = replay;
    $("report").onclick = () => window.open(`/report.html?mission=${encodeURIComponent(S.mission)}&execution=${encodeURIComponent(S.exe)}`, "_blank");
    $("again").onclick = async () => { S.exe = null; S.result = null; S.live = null; store.set("exe", null); store.set("result", null); await loadMission(false); };
    return;
  }
  if (v.ready_to_fly) {
    const sims = v.simulators || ["sitl"];
    if (!sims.includes(S.simulator)) S.simulator = sims[0];
    const left = Math.min(...v.vehicles.map(minutesLeft).filter((m) => m != null));
    box.innerHTML = `<div class="step-head"><b>${T("Todos los vehículos autorizados")}</b><span>${done}/${total}</span></div>`
      + `<div class="sims">${sims.map((k) => `<label><input type="radio" name="sim" value="${k}" ${k === S.simulator ? "checked" : ""}>`
        + `${esc(S.status.simulators[k])}</label>`).join("")}</div>`
      + `<label class="check"><input type="checkbox" id="opik"> ${T("Enviar esta ejecución a Opik")}</label>`
      + `<div class="step-actions"><button id="check" class="linkish" type="button">${T("Comprobar para el DroneLab")}</button>`
      + `<button id="fly" class="primary" type="button">${T("Lanzar vuelo")}</button></div>`
      + `<p class="${left < 5 ? "warn" : "muted"} small">${left < 5 ? T("Las autorizaciones caducan en {m} min.", {m: Math.max(0, Math.round(left))})
        : T("Las autorizaciones caducan a las {h}.", {h: hhmm(v.vehicles.map((x) => x.approval.expires).sort()[0])})}`
      + `${S.simulator === "gazebo-gui" ? " " + T("Gazebo abrirá su ventana en el PC.") : ""}</p>`;
    box.querySelectorAll('[name="sim"]').forEach((r) => { r.onchange = () => { S.simulator = r.value; store.set("simulator", r.value); renderSteps(); }; });
    $("check").onclick = planCheck;
    $("fly").disabled = !!S.job;
    $("fly").onclick = async () => {
      const drones = v.vehicles.filter((x) => x.vehicle_id.startsWith("drone")).length;
      if (S.simulator.startsWith("gazebo") && drones > 2
          && !confirm(T("Este plan tiene {n} drones. Gazebo simula cada dron en 3D: con 4 drones y el rover ya iba unas 4 veces más lento que la realidad. ¿Abrirlo igualmente?", {n: drones}))) return;
      try {
        say("", T("Vuelo lanzado en {s}. Arrancando el simulador…", {s: S.status.simulators[S.simulator]}), "sys");
        askNotify();
        S.flying = 0; renderSteps();
        follow((await api("fly", {mission_id: S.mission, execution_id: S.exe, operator: operator(), opik: $("opik") && $("opik").checked,
                                  simulator: S.simulator})).id);
      } catch (e) { S.flying = null; say("", e.message, "sys"); renderSteps(); }
    };
    return;
  }
  const pending = v.vehicles.filter((x) => !valid(x));
  const cur = pending.find((x) => x.vehicle_id === S.selected) || pending[0];
  S.selected = cur.vehicle_id;
  const f = facts(cur);
  box.innerHTML = `<div class="step-head"><b>${T("Autorizar {v}", {v: esc(cur.vehicle_id)})}</b><span>${done}/${total} ${T("autorizados")}</span></div>`
    + `<div class="checks">`
    + [["route", f.route], ["height", f.height], ["speed", f.speed]].map(([k, t]) =>
      `<label class="check"><input type="checkbox" data-k="${k}"> ${esc(t)}</label>`).join("")
    + `</div><p class="muted small">${T("Validación del plan:")} <b>${esc(cur.validation || "—")}</b> · ${T("operador")} <b>${esc(operator())}</b></p>`
    + `<div class="step-actions"><button id="check" class="linkish" type="button">${T("Comprobar para el DroneLab")}</button>`
    + `<button id="authorize" class="primary" type="button" disabled>${T("Autorizo {v}", {v: esc(cur.vehicle_id)})}</button></div>`
    + `<div class="err small" id="autherr"></div>`;
  $("check").onclick = planCheck;
  const checks = [...box.querySelectorAll("[data-k]")];
  const btn = $("authorize");
  checks.forEach((c) => { c.onchange = () => { btn.disabled = !!S.job || !checks.every((x) => x.checked); }; });
  btn.onclick = async () => {
    btn.disabled = true;
    const statement = `${cur.vehicle_id} revisat per ${operator()}: ${f.ca.join(", ")}. Validació ${cur.validation || "sense dada"}.`;
    try {
      if (!S.view.prepared) S.view = await api("prepare", {mission_id: S.mission, execution_id: S.exe});
      follow((await api("approve", {mission_id: S.mission, execution_id: S.exe, vehicle: cur.vehicle_id, operator: operator(), statement})).id);
    } catch (e) { $("autherr").textContent = e.message; btn.disabled = false; }
  };
  drawMap(v.vehicles);
}

// ------------------------------------------------------------------ import .plan
// The files are checked first: an exact .plan that already has valid approvals of one execution opens that execution
// (light green, ready to fly). Otherwise the supervisor validates them as a new mission and each vehicle is authorized.
function renderImport(box) {
  box.hidden = false;
  const c = S.check;
  if (!c) {
    box.innerHTML = `<label class="drop" id="drop"><input type="file" id="files" accept=".plan" multiple hidden>`
      + `<b>${T("Arrastra aquí los .plan")}</b><span>${T("o haz clic para elegirlos · uno por vehículo")}</span></label><div class="err small" id="imperr"></div>`;
    const drop = $("drop");
    $("files").onchange = () => readFiles($("files").files);
    drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
    drop.ondragleave = () => drop.classList.remove("over");
    drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); readFiles(e.dataTransfer.files); };
    return;
  }
  const hhmm = (t) => (t || "").slice(11, 16);
  const rows = c.files.map((f) => {
    const valid = f.approvals.filter((a) => a.valid_until > new Date().toISOString());
    const st = valid.length ? `<span class="tag armed">${T("autorizado")} · ${esc(valid[0].execution_id)} · ${T("hasta {h} UTC", {h: hhmm(valid[0].valid_until)})}</span>`
      : `<span class="tag">${T(f.approvals.length ? "autorización caducada" : "sin autorizar")}</span>`;
    return `<li><span class="mono">${esc(f.name)}</span>${st}</li>`;
  }).join("");
  box.innerHTML = `<div class="step-head"><b>${count(c.files.length, "{n} archivo .plan", "{n} archivos .plan")}</b>`
    + `<button id="reimport" class="linkish" type="button">${T("Elegir otros")}</button></div><ul class="files">${rows}</ul>`
    + (c.authorized
      ? `<p class="small">${T("Todos tienen autorización vigente en la ejecución {e}.", {e: `<span class="mono">${esc(c.authorized.execution_id)}</span>`})}</p>`
        + `<div class="step-actions"><button id="planimport" class="ghost" type="button">${T("Importar como misión nueva")}</button>`
        + `<button id="openauth" class="primary" type="button">${T("Abrir la ejecución autorizada")}</button></div>`
      : `<p class="muted small">${T("Se validarán como una misión nueva y tendrás que autorizar cada vehículo.")}</p>`
        + `<div class="step-actions"><button id="planimport" class="primary" type="button">${T("Importar y validar")}</button></div>`);
  $("reimport").onclick = () => { S.check = null; renderSteps(); };
  $("planimport").onclick = async () => {
    try { follow((await api("import", {upload: c.upload, scenario: S.scenario})).id); } catch (e) { say("", e.message, "sys"); }
  };
  if ($("openauth")) $("openauth").onclick = async () => {
    setMission(c.authorized.mission_id); S.exe = c.authorized.execution_id; store.set("exe", S.exe); S.importing = false;
    say("", T("Ejecución ya autorizada: los vehículos salen en verde flojo y se puede volar."), "sys");
    await loadMission(false);
  };
}
async function readFiles(list) {
  const files = await Promise.all([...list].map(async (f) => ({name: f.name, text: await f.text()})));
  if (!files.length) return;
  try {
    S.check = await api("import-check", {files});
    say(T("Tú"), T("Importo") + " " + files.map((f) => f.name).join(", "), "op");
    renderSteps();
  } catch (e) { $("imperr").textContent = e.message; }
}

// ------------------------------------------------------------------ map
function drawMap(vehicles) {
  S.vehicles = vehicles;
  const svg = $("map");
  const withRoute = vehicles.filter((v) => v.home && v.route && v.route.length);
  $("mapempty").hidden = withRoute.length > 0;
  drawFleet(vehicles);
  const W = svg.clientWidth || 1000, H = svg.clientHeight || 600;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  if (!withRoute.length) { svg.innerHTML = grid(W, H, 40); return; }

  const [lat0, lon0] = withRoute[0].home, R = 6371000, k = Math.PI / 180;
  const xy = (lat, lon) => [(lon - lon0) * k * R * Math.cos(lat0 * k), (lat - lat0) * k * R];
  const tracks = withRoute.map((v) => {
    const legs = v.route.filter((p) => p[3] !== 22);
    const l = liveOf(v);
    return {v, pts: [xy(...v.home), ...legs.map((p) => xy(p[0], p[1]))], land: legs.map((p) => p[3] === 21),
            flown: l ? l.samples.filter((s) => s.lat || s.lon).map((s) => xy(s.lat, s.lon)) : []};
  });
  const all = tracks.flatMap((t) => t.pts.concat(t.flown));
  let [x0, x1] = [Math.min(...all.map((p) => p[0])), Math.max(...all.map((p) => p[0]))];
  let [y0, y1] = [Math.min(...all.map((p) => p[1])), Math.max(...all.map((p) => p[1]))];
  const pad = Math.max(4, 0.15 * Math.max(x1 - x0, y1 - y0));
  x0 -= pad; x1 += pad; y0 -= pad; y1 += pad;
  const s = Math.min(W / (x1 - x0), H / (y1 - y0));
  const ox = (W - s * (x1 - x0)) / 2, oy = (H - s * (y1 - y0)) / 2;
  const px = (p) => [ox + (p[0] - x0) * s, oy + (y1 - p[1]) * s];
  const step = [1, 2, 5, 10, 20, 50, 100].find((d) => d * s >= 60) || 200;

  const routes = tracks.map((t) => {
    const P = t.pts.map(px);
    const wps = P.slice(1).map((p, j) => (t.land[j] ? "" :
      `<circle class="wp" cx="${p[0]}" cy="${p[1]}" r="3"/><text class="wpn" x="${p[0] + 6}" y="${p[1] - 6}">${j + 1}</text>`)).join("");
    const flown = t.flown.length > 1 ? `<polyline class="flown" points="${t.flown.map(px).map((p) => p.join(",")).join(" ")}"/>` : "";
    return `<polyline class="route${isRover(t.v) ? " rover" : ""}" points="${P.map((p) => p.join(",")).join(" ")}"/>${wps}${flown}`;
  }).join("");
  const spots = tracks.map((t) => px(t.flown.length ? t.flown[t.flown.length - 1] : t.pts[0]));
  // each name goes below its icon, or above when that would cover another name or icon
  const taken = [];
  const clear = (x, y) => taken.every(([a, b]) => Math.abs(a - x) > 62 || Math.abs(b - y) > 14)
    && spots.every(([a, b]) => Math.abs(a - x) > 40 || Math.abs(b - y) > 22);
  const above = spots.map(([x, y]) => {
    const up = !clear(x, y + 28) && clear(x, y - 28);
    taken.push([x, up ? y - 28 : y + 28]);
    return up;
  });
  const icons = tracks.map((t, i) => icon(t.v, spots[i], above[i])).join("");
  const sx = 24, sy = H - 24, len = step * s;
  const scale = `<g class="scale"><line x1="${sx}" y1="${sy}" x2="${sx + len}" y2="${sy}"/>`
    + `<line x1="${sx}" y1="${sy - 4}" x2="${sx}" y2="${sy + 4}"/><line x1="${sx + len}" y1="${sy - 4}" x2="${sx + len}" y2="${sy + 4}"/>`
    + `<text x="${sx + len / 2}" y="${sy - 8}" text-anchor="middle">${step} m</text></g>`;
  const north = `<g class="north" transform="translate(${W - 30},${H - 56})"><path d="M0,22 L0,0 M-5,8 L0,0 L5,8"/>`
    + `<text x="0" y="-6" text-anchor="middle">N</text></g>`;
  svg.innerHTML = grid(W, H, step * s, ox - x0 * s, oy + y1 * s) + routes + icons + scale + north;
  svg.querySelectorAll(".veh").forEach((g) => {
    g.onclick = () => { const x = vehicles.find((v) => v.vehicle_id === g.dataset.id); if (x && !valid(x)) { S.selected = x.vehicle_id; renderSteps(); } };
  });
}

function grid(W, H, d, cx = 0, cy = 0) {
  let g = "";
  if (!(d >= 8)) return g;                       // degenerate scale: no grid rather than thousands of lines
  for (let x = ((cx % d) + d) % d; x < W; x += d) g += `<line class="grid" x1="${x}" y1="0" x2="${x}" y2="${H}"/>`;
  for (let y = ((cy % d) + d) % d; y < H; y += d) g += `<line class="grid" x1="0" y1="${y}" x2="${W}" y2="${y}"/>`;
  return g;
}

// Drone: four rotors on an X frame. Rover: a body on four wheels. The outline colour is the vehicle's state.
function icon(v, [x, y], above = false) {
  const st = stateOf(v);
  const sel = S.selected === v.vehicle_id && st === "pending" && S.view && !S.view.ready_to_fly ? " sel" : "";
  const glyph = isRover(v)
    ? `<rect class="body" x="-12" y="-8" width="24" height="16" rx="3"/>`
      + `<g class="glyph"><path d="M-9,-11 h6 M3,-11 h6 M-9,11 h6 M3,11 h6"/></g><rect class="core" x="-3" y="-3" width="6" height="6"/>`
    : `<g class="glyph"><path d="M-8,-8 L8,8 M8,-8 L-8,8"/></g>`
      + [[-9, -9], [9, -9], [-9, 9], [9, 9]].map(([a, b]) => `<circle class="body" cx="${a}" cy="${b}" r="5.5"/>`).join("")
      + `<rect class="core" x="-3.5" y="-3.5" width="7" height="7" rx="1.5"/>`;
  return `<g class="veh ${st}${sel}" data-id="${esc(v.vehicle_id)}" transform="translate(${x},${y})"><circle class="halo" r="20"/>${glyph}`
    + `<text y="${above ? -24 : 32}" text-anchor="middle">${esc(v.vehicle_id)}</text></g>`;
}

// One card per vehicle; during and after the flight it carries a small altitude (drone) or speed (rover) trace.
function drawFleet(vehicles) {
  $("fleet").innerHTML = vehicles.map((v) => {
    const st = stateOf(v), l = liveOf(v);
    const alt = v.altitudes_m.filter((a) => a > 0);
    const plan = [count(v.waypoints, "{n} punto", "{n} puntos"), alt.length ? num(Math.max(...alt)) + " m" : T("suelo"),
                  v.speed_mps != null ? num(v.speed_mps) + " m/s" : null].filter(Boolean).join(" · ");
    const last = l && l.samples.length ? l.samples[l.samples.length - 1] : null;
    const now = last ? (isRover(v) ? `${num(last.speed)} m/s` : `${num(last.alt)} m · ${num(last.speed)} m/s`) : plan;
    return `<div class="card ${st}" data-id="${esc(v.vehicle_id)}"><b>${esc(v.vehicle_id)}</b><span class="now">${now}</span>`
      + (l && l.samples.length > 1 ? spark(l.samples, isRover(v) ? "speed" : "alt") : "")
      + `<span>${st === "armed" ? T("autorizado · caduca {h}", {h: hhmm(v.approval.expires)})
               : T(st === "pending" && v.approval && v.approval.expired ? "autorización caducada" : STATE_TEXT[st])}</span></div>`;
  }).join("");
  $("fleet").querySelectorAll(".spark").forEach((svg) => {
    const card = svg.closest(".card"), v = vehicles.find((x) => x.vehicle_id === card.dataset.id), l = liveOf(v);
    const key = svg.dataset.key, unit = key === "alt" ? "m" : "m/s", label = card.querySelector(".now"), keep = label.textContent;
    svg.onmousemove = (e) => {
      const r = svg.getBoundingClientRect(), i = Math.round((e.clientX - r.left) / r.width * (l.samples.length - 1));
      const p = l.samples[Math.max(0, Math.min(l.samples.length - 1, i))];
      label.textContent = `t ${Math.round(p.t - l.samples[0].t)} s · ${num(p[key])} ${unit}`;
      svg.querySelector(".cross").setAttribute("x1", e.clientX - r.left);
      svg.querySelector(".cross").setAttribute("x2", e.clientX - r.left);
      svg.querySelector(".cross").style.opacity = 1;
    };
    svg.onmouseleave = () => { label.textContent = keep; svg.querySelector(".cross").style.opacity = 0; };
  });
}
function spark(samples, key) {
  const W = 150, H = 34, t0 = samples[0].t, t1 = samples[samples.length - 1].t || t0 + 1;
  const top = Math.max(1, ...samples.map((s) => s[key]));
  const pts = samples.map((s) => `${((s.t - t0) / Math.max(1, t1 - t0) * W).toFixed(1)},${(H - 2 - s[key] / top * (H - 6)).toFixed(1)}`).join(" ");
  return `<svg class="spark" data-key="${key}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">`
    + `<line class="base" x1="0" y1="${H - 2}" x2="${W}" y2="${H - 2}"/><polyline points="${pts}"/>`
    + `<line class="cross" x1="0" y1="0" x2="0" y2="${H}"/></svg>`;
}

// ------------------------------------------------------------------ start
function newMission() {
  S.session = null; setMission(null);
  for (const k of ["session", "chat", "job"]) store.set(k, null);
  $("chat").innerHTML = "";
  greet();
  loadMission(false);
}
function greet() {
  say("Supervisor", T("Hola. Dime qué misión quieres hacer: qué zona, cuántos drones y rovers, y cualquier límite (altura, velocidad, puntos que visitar). Prepararé un plan para cada vehículo."));
}

async function main() {
  try { S.status = await api("status"); }
  catch (e) { say("", T("Sin conexión con el servidor local."), "sys"); return; }
  if (!S.status.enabled) { say("", T("La consola local no está activa: arranca el visor con --console."), "sys"); busy(true); return; }
  $("presets").innerHTML = S.status.presets.map((p, i) => `<button type="button" data-i="${i}">${esc(p.label)}</button>`).join("");
  $("presets").querySelectorAll("button").forEach((b) => { b.onclick = () => { $("text").value = S.status.presets[b.dataset.i].text; $("text").focus(); }; });
  const hist = JSON.parse(store.get("chat") || "[]");
  if (hist.length) for (const [who, text, cls] of hist) $("chat").append(chatItem(who, text, cls));
  else greet();
  $("chat").scrollTop = $("chat").scrollHeight;
  showModel();
  const avail = S.status.scenarios.filter((x) => x.available);
  if (!avail.some((x) => x.id === S.scenario)) S.scenario = avail.length ? avail[0].id : null;
  $("scenario").innerHTML = S.status.scenarios.map((x) => `<option value="${x.id}" ${x.available ? "" : "disabled"}>${esc(x.label)}</option>`).join("");
  $("scenario").value = S.scenario;
  $("scenario").onchange = () => {
    S.scenario = $("scenario").value; store.set("scenario", S.scenario);
    S.session = null; store.set("session", null);
    say("", T("Zona:") + " " + $("scenario").selectedOptions[0].textContent + ". " + T("Empiezo una conversación nueva con el supervisor."), "sys");
  };
  setInterval(() => { if (S.view && !S.job && S.flying == null && !S.result) loadMission(false); }, 30000);   // expiry
  const q = new URLSearchParams(location.search);
  if (q.has("new") && !(S.status.busy)) {
    S.session = null; setMission(null);
    for (const k of ["session", "chat", "job"]) store.set(k, null);
    $("chat").innerHTML = ""; greet();
    history.replaceState(null, "", "/mission.html");
  }
  if (q.has("import")) {
    S.importing = true; S.check = null; S.session = null; setMission(null);
    for (const k of ["session", "chat", "job"]) store.set(k, null);
    $("chat").innerHTML = "";
    say("Supervisor", T("Sube los .plan de QGroundControl o SafeFlight, uno por vehículo. Primero miro si ese mismo plan ya tiene una autorización vigente; si no, los valido como una misión nueva."));
    history.replaceState(null, "", "/mission.html");
  } else if (q.get("mission")) {
    if (q.get("mission") !== S.mission || q.get("execution")) {
      setMission(q.get("mission"));
      if (q.get("execution")) { S.exe = q.get("execution"); store.set("exe", S.exe); }
      S.session = null;
      for (const k of ["session", "chat", "job"]) store.set(k, null);
      $("chat").innerHTML = "";
      say("", T("Misión abierta desde la lista") + (q.get("execution") ? ", " + T("ejecución") + " " + q.get("execution") : "") + ".", "sys");
    }
    history.replaceState(null, "", "/mission.html");
    if (!S.model) showModel();
  }
  if (!S.model && !S.importing && !q.get("mission")) showPicker();
  await loadMission(false);
  let job = store.get("job") || (S.status.busy && S.status.busy.id);
  if (job && !(await api("jobs/" + job).catch(() => null))) { store.set("job", null); job = null; }   // server restarted
  if (job) follow(job).catch(() => {});
}

$("send").onclick = send;
$("plandirect").onclick = planDirect;
$("text").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
$("modelchip").onclick = showPicker;
$("newmission").onclick = newMission;
addEventListener("resize", () => drawMap(S.vehicles));
main();
