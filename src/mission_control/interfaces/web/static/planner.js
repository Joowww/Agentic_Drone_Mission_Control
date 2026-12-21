// SafeFlight Planner: a mission is a place, the points marked on the map and, for each vehicle, its home and an
// ordered list of tasks. Every change is checked by the local server (routes, times, separation); the routes drawn
// here are the ones it computes, never a guess made in the browser.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
  const COLORS = ["#f2f2f2", "#5b9bd5", "#8fbf7f", "#c98fd0", "#7fc4c4", "#e0a3a3", "#b0b8c4"];
  const ROVER = "#c9a36b", WARN = "#d9a441", SVG = "http://www.w3.org/2000/svg";
  const TILE = (z, y, x) => `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${z}/${y}/${x}`;
  const PATTERNS = {sweep: "Barrido en S", crosshatch: "Doble rejilla", spiral: "Espiral"};
  const REAL_MAX_ALT = 10;

  const S = {
    mission: {name: "", place: null, marks: {}, vehicles: [], landing: []},
    id: null, version: null,
    sel: {v: 0, t: null}, tool: null, view: "sat",
    check: null, steps: null, model: null,
    center: {lat: 41.2756, lon: 1.9866}, z: 17,
    replay: null,
  };

  // ------------------------------------------------------------------ server
  async function post(action, body) {
    const r = await fetch(`/api/console/${action}`, {method: "POST", headers: {"Content-Type": "application/json", "X-TFG-Console": "1"},
                                                     body: JSON.stringify(body)});
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(out.error || T("Error {n}", {n: r.status}));
    return out;
  }
  const get = (path) => fetch(path).then((r) => r.ok ? r.json() : r.json().then((e) => { throw new Error(e.error || r.status); }));

  // ------------------------------------------------------------------ names and geometry
  const isRover = (v) => v.kind === "rover";
  function vname(v) {
    const n = Number(v.id.split("_").pop());
    if (isRover(v)) return S.mission.vehicles.filter(isRover).length > 1 ? T("Rover {n}", {n}) : T("Rover");
    return T("Dron {n}", {n});
  }
  function vcolor(v) {
    if (isRover(v)) return ROVER;
    const drones = S.mission.vehicles.filter((x) => !isRover(x));
    return COLORS[drones.indexOf(v) % COLORS.length];
  }
  const R = 111320;
  const offset = ([lat, lon], east, north) => [lat + north / R, lon + east / (R * Math.cos(lat * Math.PI / 180))];
  const meters = ([lat0, lon0], [lat, lon]) => [(lon - lon0) * R * Math.cos(lat0 * Math.PI / 180), (lat - lat0) * R];
  function rectCorners(t) {           // the inspection area, turned like a bearing, as the server builds it
    const a = (t.rotation_deg || 0) * Math.PI / 180, w = t.width_m / 2, l = t.length_m / 2;
    return [[-w, -l], [w, -l], [w, l], [-w, l]].map(([x, y]) =>
      offset(t.center, x * Math.cos(a) + y * Math.sin(a), -x * Math.sin(a) + y * Math.cos(a)));
  }
  const fmtMin = (s) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
  const num = (v) => Number(v).toLocaleString(window.LOCALE || "es-ES", {maximumFractionDigits: 1});

  // Same checks as planner/mission.py summary(), written here so they show in the page's language.
  const REAL_DRONE_MAX_ALT_M = 10, MAX_ALT_M = 120;
  // Near the EETAC a new mission is a DroneLab one; anywhere else, an open field with the legal ceiling.
  const DRONELAB_RADIUS_M = 1000;
  const site = () => S.mission.site || {kind: "dronelab"};
  const siteCeiling = () => site().kind === "dronelab" ? REAL_DRONE_MAX_ALT_M : site().ceiling_m;
  function summaryWarnings(v, s) {
    if (isRover(v)) return [];
    const out = [], c = siteCeiling();
    if (s.max_alt_m > c) out.push(site().kind === "dronelab"
      ? T("sube a {a} m: el dron real del DroneLab solo vuela hasta {m} m", {a: num(s.max_alt_m), m: c})
      : T("sube a {a} m: más que el techo de {m} m declarado para este sitio", {a: num(s.max_alt_m), m: num(c)}));
    if (v.endurance_min && s.flight_s > v.endurance_min * 60) out.push(T("{f} min de vuelo: más que los {e} min declarados de batería", {f: Math.round(s.flight_s / 60), e: num(v.endurance_min)}));
    return out;
  }

  // ------------------------------------------------------------------ map projection
  const map = $("map"), tiles = $("tiles"), draw = $("draw");
  const world = (lat, lon, z = S.z) => {
    const n = 256 * 2 ** z, s = Math.sin(lat * Math.PI / 180);
    return [(lon + 180) / 360 * n, (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * n];
  };
  const unworld = (x, y, z = S.z) => {
    const n = 256 * 2 ** z;
    return [Math.atan(Math.sinh(Math.PI * (1 - 2 * y / n))) * 180 / Math.PI, x / n * 360 - 180];
  };
  function px(lat, lon) {
    const [cx, cy] = world(S.center.lat, S.center.lon), [x, y] = world(lat, lon);
    return [x - cx + map.clientWidth / 2, y - cy + map.clientHeight / 2];
  }
  function geo(sx, sy) {
    const [cx, cy] = world(S.center.lat, S.center.lon);
    return unworld(cx + sx - map.clientWidth / 2, cy + sy - map.clientHeight / 2);
  }
  const mpp = () => 156543.03 * Math.cos(S.center.lat * Math.PI / 180) / 2 ** S.z;

  function renderTiles() {
    tiles.innerHTML = "";
    map.classList.toggle("esq", S.view === "esq");
    $("attr").textContent = S.view === "sat" ? "Imagen: Esri World Imagery" : S.offline ? T("Sin internet: sin imagen de satélite") : "";
    if (S.view !== "sat") return;
    const w = map.clientWidth, h = map.clientHeight, [cx, cy] = world(S.center.lat, S.center.lon);
    const ox = cx - w / 2, oy = cy - h / 2, max = 2 ** S.z;
    for (let tx = Math.floor(ox / 256); tx <= Math.floor((ox + w) / 256); tx++) {
      for (let ty = Math.floor(oy / 256); ty <= Math.floor((oy + h) / 256); ty++) {
        if (ty < 0 || ty >= max) continue;
        const img = new Image();
        img.src = TILE(S.z, ty, ((tx % max) + max) % max);
        img.style.left = `${tx * 256 - ox}px`; img.style.top = `${ty * 256 - oy}px`;
        img.onload = () => { S.tilesOk = true; };
        img.onerror = () => {
          img.remove();
          if (!S.tilesOk && !S.offline) {      // no imagery at all: show the grid instead of an empty map
            S.offline = true;
            $("vesq").click();
          }
        };
        tiles.append(img);
      }
    }
  }

  // ------------------------------------------------------------------ drawing
  const el = (tag, attrs, text) => {
    const e = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    return e;
  };
  const poly = (pts, color, extra = {}) =>
    el("polyline", {points: pts.map((p) => px(p[0], p[1]).join(",")).join(" "), fill: "none", stroke: color, "stroke-width": 1.6, ...extra});

  function grid() {
    const g = el("g", {});
    const step = [10, 20, 50, 100, 200, 500].find((m) => m / mpp() > 60) || 1000;
    const origin = S.mission.place ? [S.mission.place.lat, S.mission.place.lon] : [S.center.lat, S.center.lon];
    const [ox, oy] = px(...origin), sp = step / mpp(), w = map.clientWidth, h = map.clientHeight;
    for (let x = ((ox % sp) + sp) % sp; x < w; x += sp) g.append(el("line", {x1: x, y1: 0, x2: x, y2: h, stroke: "#1d2126"}));
    for (let y = ((oy % sp) + sp) % sp; y < h; y += sp) g.append(el("line", {x1: 0, y1: y, x2: w, y2: y, stroke: "#1d2126"}));
    return g;
  }

  function scale() {
    const m = [10, 20, 50, 100, 200, 500, 1000].find((v) => v / mpp() > 70) || 2000;
    const x = 24, y = map.clientHeight - (S.replay ? 100 : 60), g = el("g", {});
    g.append(el("line", {x1: x, y1: y, x2: x + m / mpp(), y2: y, stroke: "#c8ccd1"}));
    g.append(el("text", {x, y: y - 6, fill: "#c8ccd1", "font-size": 11, "font-family": "monospace"}, `${m} m`));
    return g;
  }

  function homeIcon(v, i) {
    const [x, y] = px(...v.home), c = vcolor(v), g = el("g", {class: "handle", "data-home": i});
    if (S.view === "esq" && !isRover(v)) {
      for (const [a, b] of [[-7, -7], [7, -7], [-7, 7], [7, 7]]) g.append(el("circle", {cx: x + a, cy: y + b, r: 5.5, fill: "none", stroke: c}));
      g.append(el("text", {x, y: y + 26, fill: c, "font-size": 11, "text-anchor": "middle", "font-family": "monospace"}, v.id));
    } else if (isRover(v)) {
      g.append(el("rect", {x: x - 8, y: y - 6, width: 16, height: 12, fill: "#101215", stroke: c}));
      if (S.view === "esq") g.append(el("text", {x, y: y + 24, fill: c, "font-size": 11, "text-anchor": "middle", "font-family": "monospace"}, v.id));
    } else {
      g.append(el("circle", {cx: x, cy: y, r: 9, fill: "#101215", stroke: c}));
      g.append(el("text", {x, y: y + 4, fill: c, "font-size": 11, "text-anchor": "middle"}, v.id.split("_").pop().replace(/^0/, "")));
    }
    g.append(el("circle", {cx: x, cy: y, r: 14, fill: "transparent"}));
    return g;
  }

  function render() {
    renderTiles();
    draw.innerHTML = "";
    if (S.view === "esq") draw.append(grid());
    const m = S.mission, routes = S.check?.ok ? S.check.routes : {};
    m.vehicles.forEach((v, i) => {
      const c = vcolor(v), on = i === S.sel.v;
      for (const t of v.tasks) {
        if (t.type === "inspect") {
          const pts = rectCorners(t);
          draw.append(poly([...pts, pts[0]], c, {fill: "rgba(91,155,213,.06)", "stroke-width": on ? 1.4 : 1, "stroke-dasharray": "4 3"}));
        }
      }
      const route = routes[v.id];
      if (route) draw.append(poly(route, c, isRover(v) ? {"stroke-dasharray": "2 3"} : {"stroke-width": on ? 2 : 1.4, opacity: on ? 1 : 0.8}));
    });
    for (const [name, p] of Object.entries(m.marks)) {
      const [x, y] = px(...p), ground = /^\d+$/.test(name), g = el("g", {class: "handle", "data-mark": name});
      if (ground) g.append(el("rect", {x: x - 4, y: y - 4, width: 8, height: 8, fill: ROVER}));
      else g.append(el("circle", {cx: x, cy: y, r: 4, fill: "#e4e6e9", stroke: "#101215"}));
      g.append(el("text", {x: x + 8, y: y - 7, fill: ground ? ROVER : "#e4e6e9", "font-size": 12, stroke: "#101215", "stroke-width": 3, "paint-order": "stroke"}, name));
      g.append(el("circle", {cx: x, cy: y, r: 12, fill: "transparent"}));
      draw.append(g);
    }
    (m.landing || []).forEach((p, i) => {
      const [x, y] = px(...p), g = el("g", {class: "handle", "data-land": i});
      g.append(el("circle", {cx: x, cy: y, r: 9, fill: "#101215", stroke: "#e4e6e9", "stroke-width": 1.5}));
      g.append(el("text", {x, y: y + 4, fill: "#e4e6e9", "font-size": 11, "font-weight": 700, "text-anchor": "middle"}, "H"));
      g.append(el("text", {x: x + 13, y: y + 4, fill: "#e4e6e9", "font-size": 11, stroke: "#101215", "stroke-width": 3, "paint-order": "stroke"}, `H${i + 1}`));
      g.append(el("circle", {cx: x, cy: y, r: 14, fill: "transparent"}));
      draw.append(g);
    });
    m.vehicles.forEach((v, i) => draw.append(homeIcon(v, i)));
    const conflict = S.check?.ok && S.check.separation.conflicts[0];
    if (conflict && m.place) {
      const [x, y] = px(...offset([m.place.lat, m.place.lon], conflict.point[0], conflict.point[1]));
      draw.append(el("circle", {cx: x, cy: y, r: 16, fill: "none", stroke: WARN, "stroke-width": 2}));
    }
    for (const [id, d] of Object.entries(S.terrain?.ok ? S.terrain.drones : {})) {
      if (!d.low || !m.vehicles.some((v) => v.id === id)) continue;
      const [x, y] = px(...d.at);
      draw.append(el("circle", {cx: x, cy: y, r: 10, fill: "none", stroke: WARN, "stroke-width": 2, "stroke-dasharray": "3 2"}));
    }
    if (S.replay) drawReplay();
    draw.append(scale());
    $("legend").innerHTML = m.vehicles.map((v) => `${esc(vname(v))}<i style="background:${vcolor(v)}"></i>`).join("");
  }

  function fit() {             // the zoom and centre that show every home, mark and route
    const pts = [...S.mission.vehicles.map((v) => v.home), ...Object.values(S.mission.marks), ...(S.mission.landing || [])];
    for (const r of Object.values(S.check?.ok ? S.check.routes : {})) pts.push(...r);
    if (!pts.length) return;
    const lats = pts.map((p) => p[0]), lons = pts.map((p) => p[1]);
    S.center = {lat: (Math.min(...lats) + Math.max(...lats)) / 2, lon: (Math.min(...lons) + Math.max(...lons)) / 2};
    for (S.z = 19; S.z > 3; S.z--) {
      const [x0, y0] = world(Math.max(...lats), Math.min(...lons)), [x1, y1] = world(Math.min(...lats), Math.max(...lons));
      if (x1 - x0 < map.clientWidth - 160 && y1 - y0 < map.clientHeight - 160) break;
    }
  }

  // ------------------------------------------------------------------ side panel
  function describe(t) {
    if (t.type === "goto") return [T("Ir a {p}", {p: t.label}), `${num(t.alt_m)} m`];
    if (t.type === "inspect") return [T("Inspección en {p}", {p: t.label}), `${T(PATTERNS[t.pattern])} · ${num(t.width_m)} × ${num(t.length_m)} m · ${num(t.alt_m)} m`];
    if (t.type === "orbit") return [T("Órbita en {p}", {p: t.label}), `${T("radio")} ${num(t.radius_m)} m · ${num(t.alt_m)} m`];
    if (t.type === "corridor") return [T("Corredor {p}", {p: t.label}), `${num(t.width_m)} m · ${num(t.alt_m)} m`];
    return [T("Puntos de suelo {p}", {p: t.label || t.points.map((_, k) => k + 1).join(", ")}), ""];
  }

  function renderTasks() {
    const box = $("tasks");
    if (!S.mission.vehicles.length) { box.innerHTML = `<div class="hint">${T("Elige primero el lugar.")}</div>`; return; }
    box.innerHTML = S.mission.vehicles.map((v, i) => {
      const head = `<div class="veh-h ${S.sel.v === i && S.sel.t === null ? "on" : ""}" data-v="${i}"><b style="background:${vcolor(v)}"></b>${esc(vname(v))}`
        + `${v.start_delay_s ? ` · ${T("sale a los {s} s", {s: v.start_delay_s})}` : ""}<button class="x" data-delv="${i}" title="${T("Quitar vehículo")}">×</button></div>`;
      const rows = v.tasks.map((t, k) => {
        const [a, b] = describe(t);
        return `<div class="task ${S.sel.v === i && S.sel.t === k ? "on" : ""}" data-v="${i}" data-t="${k}"><i>${k + 1}</i><span>${esc(a)} <small>${b ? "· " + esc(b) : ""}</small></span>`
          + `<button class="x" data-del="${i}:${k}" title="${T("Quitar tarea")}">×</button></div>`;
      }).join("");
      const back = v.tasks.length && v.return_home !== false ? `<div class="task muted" data-v="${i}"><i>${v.tasks.length + 1}</i><span>${T("Volver a casa")}</span></div>` : "";
      return head + rows + back;
    }).join("") + landingRows();
    box.querySelectorAll("[data-v]").forEach((r) => r.onclick = (e) => {
      if (e.target.closest(".x")) return;
      S.sel = {v: +r.dataset.v, t: r.dataset.t != null ? +r.dataset.t : null};
      refresh(false);
    });
    box.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => {
      const [i, k] = b.dataset.del.split(":").map(Number);
      S.mission.vehicles[i].tasks.splice(k, 1);
      S.sel = {v: i, t: null};
      dropUnusedMarks(); changed();
    });
    box.querySelectorAll("[data-delland]").forEach((b) => b.onclick = () => {
      S.mission.landing.splice(+b.dataset.delland, 1);
      changed();
    });
    box.querySelectorAll("[data-delv]").forEach((b) => b.onclick = () => {
      S.mission.vehicles.splice(+b.dataset.delv, 1);
      S.sel = {v: 0, t: null};
      dropUnusedMarks(); changed();
    });
    const v = S.mission.vehicles[S.sel.v];
    document.querySelectorAll("#addtask button").forEach((b) => {
      b.disabled = !v || (isRover(v) && b.dataset.tool !== "goto");
      b.classList.toggle("on", S.tool === b.dataset.tool);
    });
  }

  function landingRows() {
    const pts = S.mission.landing || [];
    if (!pts.length) return "";
    return `<div class="veh-h"><b style="background:#e4e6e9"></b>${T("Puntos de aterrizaje")}</div>` + pts.map((p, k) =>
      `<div class="task"><i>H${k + 1}</i><span>${p[0].toFixed(5)}, ${p[1].toFixed(5)}</span>`
      + `<button class="x" data-delland="${k}" title="${T("Quitar punto de aterrizaje")}">×</button></div>`).join("");
  }

  function field(label, key, value, attrs = "") {
    return `<div><label>${T(label)}</label><input data-k="${key}" value="${esc(value)}" ${attrs}></div>`;
  }
  function renderDetail() {
    const box = $("detail"), v = S.mission.vehicles[S.sel.v];
    if (!v) { box.hidden = true; return; }
    box.hidden = false;
    const t = S.sel.t != null ? v.tasks[S.sel.t] : null;
    let html;
    if (!t) {
      html = `<h3>${esc(vname(v))}</h3><div class="row">${field("Velocidad m/s", "v.speed_mps", v.speed_mps, 'type="number" step="0.1" min="0.1"')}`
        + `${field("Sale a los (s)", "v.start_delay_s", v.start_delay_s || 0, 'type="number" step="10" min="0"')}`
        + `<div><label>${T("Al acabar")}</label><select data-k="v.return_home"><option value="1">${T("vuelve")}</option><option value="0" ${v.return_home === false ? "selected" : ""}>${T("se queda")}</option></select></div></div>`
        + (isRover(v) ? "" : `<div class="row">${field("Batería (min)", "v.endurance_min", v.endurance_min || "", 'type="number" min="1"')}</div>`)
        + `<div class="hint">${T("Arrastra su casa en el mapa para moverla.")}</div>`;
    } else if (t.type === "inspect") {
      html = `<h3>${T("Inspección en {p}", {p: esc(t.label)})}</h3><div class="row"><div><label>${T("Patrón")}</label><select data-k="pattern">`
        + Object.entries(PATTERNS).map(([k, n]) => `<option value="${k}" ${t.pattern === k ? "selected" : ""}>${T(n)}</option>`).join("") + `</select></div>`
        + field("Ancho (m)", "width_m", t.width_m, 'type="number" min="2"') + field("Largo (m)", "length_m", t.length_m, 'type="number" min="2"') + `</div>`
        + `<div class="row">${field("Altura (m)", "alt_m", t.alt_m, 'type="number" min="1" max="120"')}${field("Solape (%)", "overlap", Math.round((t.overlap ?? 0.6) * 100), 'type="number" min="0" max="90"')}${field("Giro (°)", "rotation_deg", t.rotation_deg || 0, 'type="number" step="5"')}</div>`
        + `<div class="hint">${T("Arrastra el punto {p} para mover la zona.", {p: esc(t.label)})}</div>`;
    } else if (t.type === "orbit") {
      html = `<h3>${T("Órbita en {p}", {p: esc(t.label)})}</h3><div class="row">${field("Radio (m)", "radius_m", t.radius_m, 'type="number" min="2"')}${field("Altura (m)", "alt_m", t.alt_m, 'type="number" min="1" max="120"')}</div>`;
    } else if (t.type === "goto") {
      html = `<h3>${T("Ir a {p}", {p: esc(t.label)})}</h3><div class="row">${field("Altura (m)", "alt_m", t.alt_m, 'type="number" min="1" max="120"')}</div>`;
    } else {
      html = `<h3>${T("Puntos de suelo")}</h3><div class="hint">${T("Pulsa «+ Punto» con el rover elegido para añadir más.")}</div>`;
    }
    box.innerHTML = html;
    box.querySelectorAll("[data-k]").forEach((inp) => inp.onchange = () => {
      const k = inp.dataset.k, raw = inp.value;
      if (k.startsWith("v.")) {
        const key = k.slice(2);
        if (key === "return_home") v.return_home = raw === "1";
        else if (raw === "") delete v[key];
        else v[key] = Number(raw);
      } else if (k === "pattern") t.pattern = raw;
      else if (k === "overlap") t.overlap = Number(raw) / 100;
      else t[k] = Number(raw);
      changed();
    });
  }

  function renderCheck() {
    const box = $("check"), c = S.check, m = S.mission;
    $("export").disabled = $("simulate").disabled = true;
    $("export").textContent = T("Exportar .plan");
    if (!m.vehicles.length || !c) { box.innerHTML = T("Añade un vehículo y sus tareas."); return; }
    if (!c.ok) { box.innerHTML = `<span class="bad">${esc(c.error)}</span>`; return; }
    const sep = c.separation, byId = Object.fromEntries(m.vehicles.map((v) => [v.id, v]));
    let html = "";
    if (sep.conflicts.length) {
      const k = sep.conflicts[0];
      html += `<span class="warn">${T("{a} y {b} pasan a {d} m en el minuto {t}", {a: vname(byId[k.a]), b: vname(byId[k.b]), d: num(k.distance_m), t: fmtMin(k.t)})}</span><br>`;
      if (sep.suggestion) html += `<button type="button" id="fix" class="btn alt sm" style="margin:6px 0">${T("Retrasar {v} · {s} s", {v: vname(byId[sep.suggestion.vehicle]), s: sep.suggestion.extra_s})}</button><br>`;
      html += `<span class="muted">${T("También puedes cambiar la altura de uno o separar las zonas.")}</span><br>`;
    } else if (sep.crossings.length) {
      html += `${T("Sin cruces a la vez")} <span class="muted">· ${T("las rutas se cruzan en el mapa pero no al mismo tiempo")}</span><br>`;
    } else html += `${T("Sin cruces entre vehículos")}<br>`;
    html += m.vehicles.map((v) => {
      const s = c.summary[v.id];
      if (!s) return `${esc(vname(v))} · <span class="muted">${T("sin tareas")}</span>`;
      return `${esc(vname(v))} · ${fmtMin(s.flight_s)} min · ${num(s.length_m / 1000)} km` + summaryWarnings(v, s).map((w) => `<br><span class="warn">${w}</span>`).join("");
    }).join("<br>");
    const drones = m.vehicles.some((v) => !isRover(v)), landing = (m.landing || []).length;
    if (drones && !landing) {
      html += `<br><span class="warn">${T("¿Quieres añadir un punto de aterrizaje por si un dron se queda sin batería o tiene que bajar en otro sitio?")}</span>`
        + `<br><button type="button" id="askland" class="btn alt sm" style="margin:6px 0">${T("Añadir punto de aterrizaje")}</button>`;
    } else if (drones) html += `<br>${landing === 1 ? T("1 punto de aterrizaje") : T("{n} puntos de aterrizaje", {n: landing})}`;
    html += terrainHtml(m) + airspaceHtml(m);
    box.innerHTML = html;
    box.querySelectorAll(".raise").forEach((b) => { b.onclick = () => raiseTo(byId[b.dataset.v], Number(b.dataset.alt)); });
    box.querySelectorAll(".lower").forEach((b) => { b.onclick = () => lowerTo(byId[b.dataset.v], Number(b.dataset.alt)); });
    if ($("askland")) $("askland").onclick = () => setTool("land");
    if ($("fix")) $("fix").onclick = () => {
      byId[sep.suggestion.vehicle].start_delay_s = sep.suggestion.start_delay_s;
      changed();
    };
    const ok = !sep.conflicts.length;
    $("export").disabled = !ok;
    $("simulate").disabled = !ok;
    $("export").textContent = m.vehicles.length === 1 ? T("Exportar 1 archivo .plan") : T("Exportar {n} archivos .plan", {n: m.vehicles.length});
  }

  function refresh(redraw = true) {
    renderTasks(); renderDetail(); renderCheck();
    if (redraw) render(); else render();
    $("gazebo").disabled = !S.mission.vehicles.length;
  }

  // ------------------------------------------------------------------ changes and checking
  let timer = null, seq = 0;
  function changed() {
    S.steps = null;
    stopReplay();
    refresh();
    clearTimeout(timer);
    timer = setTimeout(runCheck, 250);
  }
  async function runCheck() {
    if (!S.mission.place || !S.mission.vehicles.some((v) => v.tasks.length)) { S.check = null; refresh(); return; }
    const mine = ++seq;
    const payload = {...S.mission, vehicles: S.mission.vehicles.filter((v) => v.tasks.length)};
    try {
      const out = await post("planner-check", {mission: payload});
      if (mine === seq) { S.check = out; if (S.fitNext) { S.fitNext = false; fit(); } refresh(); }
      if (mine === seq && out.ok) { runTerrain(payload, mine); runAirspace(payload, mine); }
    } catch (e) { S.check = {ok: false, error: e.message}; refresh(); }
  }

  // Ground and obstacles under the drone routes (ICGC): slower, so after the check.
  async function runTerrain(payload, mine) {
    const key = JSON.stringify(payload);
    if (S.terrainKey === key) return;
    S.terrain = {loading: true};
    refresh();
    try {
      const out = await post("planner-terrain", {mission: payload});
      if (mine === seq) { S.terrain = out; S.terrainKey = out.ok ? key : null; refresh(); }
    } catch (e) { if (mine === seq) { S.terrain = {ok: false, error: e.message}; refresh(); } }
  }

  // ENAIRE UAS zones crossed by the drone routes, also after the check.
  async function runAirspace(payload, mine) {
    const key = JSON.stringify(payload);
    if (S.airspaceKey === key) return;
    S.airspace = {loading: true};
    refresh();
    try {
      const out = await post("planner-airspace", {mission: payload});
      if (mine === seq) { S.airspace = out; S.airspaceKey = out.ok ? key : null; refresh(); }
    } catch (e) { if (mine === seq) { S.airspace = {ok: false, error: e.message}; refresh(); } }
  }

  function lowerTo(v, alt) {
    for (const t of v.tasks) if (t.alt_m !== undefined && t.alt_m > alt) t.alt_m = alt;
    changed();
  }

  function raiseTo(v, alt) {
    for (const t of v.tasks) if (t.alt_m !== undefined && t.alt_m < alt) t.alt_m = alt;
    changed();
  }

  function terrainHtml(m) {
    const tr = S.terrain, drones = m.vehicles.filter((v) => !isRover(v) && v.tasks.length);
    if (!tr || !drones.length) return "";
    let html = `<br><b>${T("Terreno y obstáculos")}</b><br>`;
    if (tr.loading) return html + `<span class="muted">${T("Consultando el terreno…")}</span>`;
    if (!tr.ok) return html + `<span class="muted">${T("Sin datos del terreno: {e}", {e: esc(tr.error)})}</span>`;
    html += drones.map((v) => {
      const d = tr.drones[v.id];
      if (!d) return "";
      if (!d.data) return `${esc(vname(v))} · <span class="muted">${T("no hay datos del terreno aquí")}</span>`;
      const what = d.lowest_clearance_m < 0
        ? T("{v} atraviesa un obstáculo de {h} m: vuela al menos a {s} m", {v: esc(vname(v)), h: num(d.obstacle_m), s: d.safe_alt_m})
        : T("{v} pasa solo {c} m por encima de un obstáculo de {h} m: vuela al menos a {s} m", {v: esc(vname(v)), c: num(d.lowest_clearance_m), h: num(d.obstacle_m), s: d.safe_alt_m});
      let line = d.low
        ? `<span class="warn">${what}</span>`
          + `<br><button type="button" class="btn alt sm raise" data-v="${v.id}" data-alt="${d.safe_alt_m}" style="margin:6px 0">${T("Subir {v} a {s} m", {v: esc(vname(v)), s: d.safe_alt_m})}</button>`
        : d.obstacles
          ? `${esc(vname(v))} · ${T("{c} m por encima de edificios y árboles como mínimo", {c: num(d.lowest_clearance_m)})}`
          : `${esc(vname(v))} · ${T("{c} m por encima del suelo como mínimo; sin datos de edificios ni árboles", {c: num(d.lowest_clearance_m)})}`;
      if (d.too_high) line += `<br><span class="bad">${T("{v} llega a {a} m sobre el suelo; el máximo es {m} m", {v: esc(vname(v)), a: num(d.max_agl_m), m: tr.max_agl_m})}</span>`;
      return line;
    }).filter(Boolean).join("<br>");
    return html + `<br><span class="muted">${T("Fuente: {s}. Lo construido después, grúas y cables no aparecen.", {s: tr.source})}</span>`;
  }

  function airspaceHtml(m) {
    const as = S.airspace, drones = m.vehicles.filter((v) => !isRover(v) && v.tasks.length);
    if (!as || !drones.length) return "";
    let html = `<br><b>${T("Espacio aéreo")}</b><br>`;
    if (as.loading) return html + `<span class="muted">${T("Consultando ENAIRE…")}</span>`;
    if (!as.ok) return html + `<span class="muted">${T("Sin datos de ENAIRE: {e}", {e: esc(as.error)})}</span>`;
    html += drones.map((v) => {
      const d = as.drones[v.id];
      if (!d) return "";
      const name = esc(vname(v)), zone = esc(d.limit_zone || "");
      let line;
      if (d.limit_m === null) line = `${name} · ${T("fuera de zonas UAS con límite de altura")}`;
      else if (d.from_ground) line = `<span class="bad">${T("{v} está en la zona {z}, que empieza en el suelo: hay que coordinar o pedir autorización antes de volar", {v: name, z: zone})}</span>`;
      else if (d.over) {
        const alt = Math.floor(d.limit_m);
        line = `<span class="warn">${T("{v} sube a {p} m y la zona {z} empieza a {l} m: bájalo o pide autorización", {v: name, p: num(d.planned_max_m), z: zone, l: num(d.limit_m)})}</span>`
          + `<br><button type="button" class="btn alt sm lower" data-v="${v.id}" data-alt="${alt}" style="margin:6px 0">${T("Bajar {v} a {s} m", {v: name, s: alt})}</button>`;
      } else line = `${name} · ${T("por debajo de {l} m, donde empieza {z}", {l: num(d.limit_m), z: zone})}`;
      if (d.unknown_limit.length) line += `<br><span class="muted">${T("No se sabe a qué altura empieza: {z}", {z: esc(d.unknown_limit.join(", "))})}</span>`;
      return line;
    }).filter(Boolean).join("<br>");
    if (drones.some((v) => as.drones[v.id]?.urban)) html += `<br><span class="muted">${T("ENAIRE pide comprobar si el sitio es entorno urbano.")}</span>`;
    return html + `<br><span class="muted">${T("Fuente: {s}. Es orientativo: el mapa oficial es {u}.", {s: as.source, u: as.official_map})}</span>`;
  }

  function dropUnusedMarks() {
    const used = new Set();
    for (const v of S.mission.vehicles) for (const t of v.tasks) (t.labels || [t.label]).forEach((l) => used.add(String(l)));
    for (const name of Object.keys(S.mission.marks)) if (!used.has(name) && !S.freeMarks?.has(name)) delete S.mission.marks[name];
  }
  function nextMark(ground) {
    if (ground) { let n = 1; while (S.mission.marks[String(n)]) n++; return String(n); }
    for (let i = 0; i < 26; i++) { const c = String.fromCharCode(65 + i); if (!S.mission.marks[c]) return c; }
    return `P${Object.keys(S.mission.marks).length + 1}`;
  }

  // ------------------------------------------------------------------ vehicles and tasks
  function addVehicle(kind) {
    if (!S.mission.place) return;
    const same = S.mission.vehicles.filter((v) => v.kind === kind);
    if (S.mission.vehicles.length >= 8) return;
    let n = 1; while (S.mission.vehicles.some((v) => v.id === `${kind}_${String(n).padStart(2, "0")}`)) n++;
    const base = same.length ? same[same.length - 1].home : S.mission.vehicles.length
      ? offset(S.mission.vehicles[S.mission.vehicles.length - 1].home, 20, 0) : offset([S.mission.place.lat, S.mission.place.lon], 0, -40);
    const v = {id: `${kind}_${String(n).padStart(2, "0")}`, kind, home: same.length ? offset(base, 20, 0) : base,
               speed_mps: kind === "rover" ? 0.5 : 3, tasks: []};
    if (kind === "rover" && !same.length) v.home = offset(v.home, 0, -12);
    S.mission.vehicles.push(v);
    S.sel = {v: S.mission.vehicles.length - 1, t: null};
    changed();
  }

  function placeTask(tool, at) {
    const v = S.mission.vehicles[S.sel.v];
    if (!v) return;
    if (tool === "mark") { const name = nextMark(false); S.mission.marks[name] = at; (S.freeMarks ||= new Set()).add(name); render(); return; }
    if (isRover(v)) {
      const name = nextMark(true);
      S.mission.marks[name] = at;
      let g = v.tasks.find((t) => t.type === "ground");
      if (!g) { g = {type: "ground", points: [], labels: []}; v.tasks.push(g); }
      g.points.push(at); g.labels.push(name); g.label = g.labels.join(", ");
      S.sel.t = v.tasks.indexOf(g);
      changed(); return;
    }
    const name = nextMark(false);
    S.mission.marks[name] = at;
    const alt = Math.min(...v.tasks.filter((t) => t.alt_m).map((t) => t.alt_m), 10);
    const t = tool === "goto" ? {type: "goto", point: at, alt_m: alt, label: name}
      : tool === "inspect" ? {type: "inspect", pattern: "sweep", center: at, width_m: 40, length_m: 30, alt_m: alt, overlap: 0.6, rotation_deg: 0, label: name}
        : {type: "orbit", center: at, radius_m: 20, alt_m: Math.max(alt, 12), label: name};
    v.tasks.push(t);
    S.sel.t = v.tasks.length - 1;
    changed();
  }

  function moveMark(name, at) {
    S.mission.marks[name] = at;
    for (const v of S.mission.vehicles) for (const t of v.tasks) {
      if (t.label === name) { if (t.type === "goto") t.point = at; else t.center = at; }
      if (t.type === "ground") t.labels?.forEach((l, k) => { if (l === name) t.points[k] = at; });
    }
  }

  function setTool(tool) {
    S.tool = S.tool === tool ? null : tool;
    map.classList.toggle("tool", !!S.tool);
    const v = S.mission.vehicles[S.sel.v];
    const hints = {goto: "Haz clic en el mapa donde debe ir {v}.", inspect: "Haz clic en el centro de la zona que inspeccionará {v}.",
                   orbit: "Haz clic en el punto que rodeará {v}.", land: "Haz clic donde un dron pueda aterrizar si se queda sin batería.", mark: "Haz clic para marcar puntos; luego nómbralos en el texto."};
    $("toolhint").hidden = !S.tool;
    if (S.tool) $("toolhint").textContent = T(hints[S.tool], {v: v ? vname(v) : ""});
    renderTasks();
    $("addland").classList.toggle("on", S.tool === "land");
  }

  // ------------------------------------------------------------------ map interaction
  let drag = null;
  map.addEventListener("pointerdown", (e) => {
    if (e.target.closest(".tools,.zoom,.bar,.drawer,.float,.legend")) return;
    const handle = e.target.closest(".handle");
    drag = {x: e.clientX, y: e.clientY, moved: false, handle: handle && (handle.dataset.mark ?? null), home: handle && handle.dataset.home,
            land: handle && handle.dataset.land,
            c: {...S.center}};
    map.setPointerCapture(e.pointerId);
  });
  map.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
    if (!drag.moved) return;
    const r = map.getBoundingClientRect(), at = geo(e.clientX - r.left, e.clientY - r.top);
    if (drag.handle != null) { moveMark(drag.handle, at); render(); return; }
    if (drag.home != null) { S.mission.vehicles[+drag.home].home = at; render(); return; }
    if (drag.land != null) { S.mission.landing[+drag.land] = at; render(); return; }
    const [cx, cy] = world(drag.c.lat, drag.c.lon), [lat, lon] = unworld(cx - dx, cy - dy);
    S.center = {lat, lon};
    render();
  });
  map.addEventListener("pointerup", (e) => {
    if (!drag) return;
    const d = drag; drag = null;
    if (d.moved && (d.handle != null || d.home != null || d.land != null)) { changed(); return; }
    if (d.moved || !S.tool || !S.mission.place) return;
    const r = map.getBoundingClientRect(), at = geo(e.clientX - r.left, e.clientY - r.top);
    if (S.tool === "land") {
      if ((S.mission.landing ||= []).length < 8) S.mission.landing.push(at);
      setTool(null); changed(); return;
    }
    placeTask(S.tool, at);
    if (S.tool !== "mark") setTool(null);
  });
  map.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = map.getBoundingClientRect(), sx = e.clientX - r.left, sy = e.clientY - r.top;
    zoomAt(e.deltaY < 0 ? 1 : -1, sx, sy);
  }, {passive: false});
  function zoomAt(step, sx = map.clientWidth / 2, sy = map.clientHeight / 2) {
    const z = Math.max(3, Math.min(19, S.z + step));
    if (z === S.z) return;
    const before = geo(sx, sy);
    S.z = z;
    const [bx, by] = world(...before), [cx, cy] = [bx - sx + map.clientWidth / 2, by - sy + map.clientHeight / 2];
    const [lat, lon] = unworld(cx, cy);
    S.center = {lat, lon};
    render();
  }
  $("zin").onclick = () => zoomAt(1);
  $("zout").onclick = () => zoomAt(-1);
  addEventListener("resize", render);

  // ------------------------------------------------------------------ place
  $("placeform").onsubmit = async (e) => {
    e.preventDefault();
    const text = $("place").value.trim(), box = $("results");
    if (!text) return;
    box.hidden = false; box.innerHTML = `<button type="button" disabled>${T("Buscando…")}</button>`;
    try {
      const found = await post("planner-place", {text});
      if (!found.length) { box.innerHTML = `<button type="button" disabled>${T("Sin resultados")}</button>`; return; }
      box.innerHTML = found.map((p, i) => `<button type="button" data-i="${i}">${esc(p.name)}<small>${esc(p.detail)}</small></button>`).join("");
      box.querySelectorAll("button").forEach((b) => b.onclick = () => choosePlace(found[+b.dataset.i]));
    } catch (err) { box.innerHTML = `<button type="button" disabled class="bad">${esc(err.message)}</button>`; }
  };
  function showSite() {
    const s = site();
    $("sitekind").value = s.kind;
    $("ceilbox").hidden = s.kind !== "field";
    if (s.kind === "field") $("ceiling").value = s.ceiling_m;
  }
  $("sitekind").onchange = () => {
    S.siteChosen = true;
    S.mission.site = $("sitekind").value === "dronelab" ? {kind: "dronelab"} : {kind: "field", ceiling_m: MAX_ALT_M};
    showSite(); changed();
  };
  $("ceiling").onchange = () => {
    S.siteChosen = true;
    const c = Number($("ceiling").value);
    if (Number.isFinite(c) && c >= 1 && c <= MAX_ALT_M) S.mission.site = {kind: "field", ceiling_m: c};
    showSite(); changed();
  };
  // Another place far from the current one moves the drones that have nothing to do yet, keeping how they stand
  // around the place, and sets the site again unless the operator chose it; drawn work is never moved.
  function choosePlace(p) {
    $("results").hidden = true;
    $("place").value = p.name;
    const old = S.mission.place, first = !old;
    const far = !old || Math.hypot(...meters([old.lat, old.lon], [p.lat, p.lon])) > DRONELAB_RADIUS_M;
    if (!S.mission.site || (far && !S.siteChosen)) {
      const [dx, dy] = meters([EETAC.lat, EETAC.lon], [p.lat, p.lon]);
      S.mission.site = Math.hypot(dx, dy) <= DRONELAB_RADIUS_M ? {kind: "dronelab"} : {kind: "field", ceiling_m: MAX_ALT_M};
      showSite();
    }
    const drawn = S.mission.vehicles.some((v) => v.tasks.length) || Object.keys(S.mission.marks || {}).length;
    if (old && far && !drawn) {
      S.mission.vehicles.forEach((v) => { v.home = offset([p.lat, p.lon], ...meters([old.lat, old.lon], v.home)); });
    }
    if (old && S.mission.name === old.name) S.mission.name = p.name;
    S.mission.place = {name: p.name, lat: p.lat, lon: p.lon};
    S.mission.name ||= p.name;
    S.center = {lat: p.lat, lon: p.lon}; S.z = 18;
    if (first && !S.mission.vehicles.length) addVehicle("drone"); else changed();
  }

  // ------------------------------------------------------------------ export and simulation
  function download(name, text) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], {type: "application/json"}));
    a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  function dialog(html, wire) {
    const d = $("dialog");
    d.innerHTML = html; d.hidden = false;
    d.querySelectorAll("[data-close]").forEach((b) => b.onclick = () => { d.hidden = true; });
    if (wire) wire(d);
  }
  async function save() {
    const payload = {...S.mission, vehicles: S.mission.vehicles.filter((v) => v.tasks.length)};
    const out = await post("planner-save", {mission: payload, id: S.id});
    S.id = out.id; S.version = out.version;
    history.replaceState(null, "", `/planner.html?id=${out.id}`);
    return out;
  }
  $("export").onclick = async () => {
    try {
      const out = await save();
      const files = Object.entries(out.files);
      dialog(`<h2>${T("Exportar")}</h2><div class="hint">${T("Versión {n} guardada.", {n: out.version})}</div>`
        + files.map(([n, text]) => {
          const id = n.replace(".plan", ""), s = S.check.summary[id] || {};
          return `<div class="file">${esc(n)}<small>${s.waypoints} ${T("puntos")} · ${T("hasta {a} m", {a: num(s.max_alt_m)})} · ${fmtMin(s.flight_s || 0)} min</small></div>`;
        }).join("")
        + `<div class="hint" style="margin-top:12px">${T("En SafeFlight Desktop: ☰ → CARGAR .plan, todos a la vez.")}</div>`
        + `<div class="hint">${T("También en")} <code>${esc(out.folder)}</code></div>`
        + `<div class="btns"><button type="button" class="btn alt sm" data-close>${T("Cerrar")}</button><button type="button" class="btn sm" id="dl">${T("Descargar")}</button></div>`,
      (d) => { d.querySelector("#dl").onclick = () => files.forEach(([n, text], k) => setTimeout(() => download(n, text), k * 300)); });
    } catch (e) { dialog(`<h2>${T("No se ha exportado")}</h2><div class="bad">${esc(e.message)}</div><div class="btns"><button class="btn alt sm" data-close>${T("Cerrar")}</button></div>`); }
  };
  $("simulate").onclick = async () => {
    try {
      const out = await save();
      const rovers = S.mission.vehicles.filter(isRover).length;
      dialog(`<h2>${T("Probar en simulación")}</h2>`
        + `<p>${T("Los .plan de esta misión están guardados (versión {n}). Para volarlos en el simulador:", {n: out.version})}</p>`
        + `<ol class="check"><li>${T("Abre SafeFlight Desktop y elige Simulador con {n} drones.", {n: S.mission.vehicles.length - rovers})}</li>`
        + `<li>${T("☰ → CARGAR .plan y elige estos archivos.")}</li><li>${T("Pulsa VOLAR TODOS.")}</li></ol>`
        + `<div class="hint">${T("Cada dron simulado sale de la casa de su .plan, en este mismo lugar.")}`
        + (rovers ? ` ${T("SafeFlight Desktop no simula el rover: su .plan es para el rover real.")}` : "") + `</div>`
        + `<div class="hint">${T("Carpeta:")} <code>${esc(out.folder)}</code></div>`
        + `<div class="btns"><button type="button" class="btn alt sm" data-close>${T("Cerrar")}</button><button type="button" class="btn sm" id="dl">${T("Descargar .plan")}</button></div>`,
      (d) => { d.querySelector("#dl").onclick = () => Object.entries(out.files).forEach(([n, text], k) => setTimeout(() => download(n, text), k * 300)); });
    } catch (e) { dialog(`<h2>${T("No se ha guardado")}</h2><div class="bad">${esc(e.message)}</div><div class="btns"><button class="btn alt sm" data-close>${T("Cerrar")}</button></div>`); }
  };
  $("gazebo").onclick = () => {
    const drones = S.mission.vehicles.filter((v) => !isRover(v)).length;
    const slow = drones > 2 ? `<p class="warn">${T("Este plan tiene {n} drones.", {n: drones})}</p><p>${T("Gazebo simula cada dron en 3D: con 4 drones y el rover ya iba unas 4 veces más lento que la realidad.")}</p>` : "";
    dialog(`<h2>${T("Ver en Gazebo")}</h2>${slow}<p>${T("Gazebo tiene su propio mundo, con la flota en la pista de pruebas: no puede poner los drones en este lugar.")}</p>`
      + `<p class="hint">${T("Para ver una misión en Gazebo, créala en la zona «Flota Gazebo» desde «Misiones en simulación». Para probar este plan aquí, usa «Probar en simulación».")}</p>`
      + `<div class="btns"><button type="button" class="btn alt sm" data-close>${T("Cerrar")}</button><a class="btn sm" style="width:auto;text-decoration:none" href="/mission.html?new=1">${T("Ir a Misiones en simulación")}</a></div>`);
  };

  // ------------------------------------------------------------------ agents
  $("agents").onclick = () => {
    const d = $("drawer");
    if (!d.hidden) { d.hidden = true; $("agents").classList.remove("on"); return; }
    const steps = S.steps || S.check?.steps;
    d.innerHTML = `<button type="button" class="close" aria-label="${T("Cerrar")}">×</button><h2>${T("Pasos de los agentes")}</h2>`
      + `<div class="hint" style="margin-bottom:14px">${S.model ? esc(S.model) : T("Misión editada a mano: solo hay pasos de cálculo.")}</div>`
      + (steps ? steps.map((s, i) => `<div class="step ${i === steps.length - 1 ? "last" : ""}"><b>${i + 1} · ${esc(T(s.title))}</b> <small>${esc(T(s.by))}</small><small>${esc(s.detail)}</small></div>`).join("")
        : `<div class="hint">${T("Todavía no hay plan.")}</div>`);
    d.hidden = false; $("agents").classList.add("on");
    d.querySelector(".close").onclick = () => { d.hidden = true; $("agents").classList.remove("on"); };
  };

  // ------------------------------------------------------------------ chat
  const msgs = $("msgs");
  function say(text, who, cls = "") { msgs.insertAdjacentHTML("beforeend", `<div class="msg ${who} ${cls}">${esc(text)}</div>`); msgs.scrollTop = 1e9; }
  $("chatopen").onclick = () => { $("edit").hidden = true; $("chat").hidden = false; setTool("mark"); };
  $("chatclose").onclick = () => { $("chat").hidden = true; $("edit").hidden = false; if (S.tool) setTool(null); };
  $("model").onchange = () => { document.querySelector(".vpn").hidden = $("model").value !== "eetac"; };
  $("send").onclick = async () => {
    const text = $("ask").value.trim();
    if (!text) return;
    if (!S.mission.place) { say(T("Elige primero el lugar."), "bot", "err"); return; }
    say(text, "me"); $("ask").value = ""; $("send").disabled = true;
    try {
      let job = await post("planner-chat", {text, model: $("model").value, vpn: $("vpn").checked, mission: S.mission});
      while (job.running) { await new Promise((r) => setTimeout(r, 900)); job = await get(`/api/console/jobs/${job.id}`); }
      const res = job.result || {};
      if (!res.ok) { say(T("No lo he podido aplicar: {e}", {e: res.error || T("sin respuesta del modelo")}), "bot", "err"); return; }
      if (res.changed === false) { say(`${T("Necesito más datos para planificar:")}\n· ${res.questions.join("\n· ")}`, "bot"); return; }
      S.mission = {...res.mission, marks: S.mission.marks};
      S.steps = res.steps; S.model = res.steps.find((s) => s.title === "Supervisor")?.by;
      const summary = S.mission.vehicles.map((v) => `${vname(v)}: ${v.tasks.map((t) => describe(t)[0]).join(", ")}`).join("\n");
      say(summary + (res.questions?.length ? `\n\n${T("Dudas y avisos:")}\n· ${res.questions.join("\n· ")}` : ""), "bot");
      S.sel = {v: 0, t: null};
      const steps = S.steps; changed(); S.steps = steps;
    } catch (e) { say(e.message, "bot", "err"); } finally { $("send").disabled = false; }
  };

  // ------------------------------------------------------------------ replay of the plan (planned times, not a flight)
  function stopReplay() {
    if (!S.replay) return;
    cancelAnimationFrame(S.replay.raf); S.replay = null;
    $("bar").hidden = true; $("play").classList.remove("on");
  }
  function where(times, route, t) {
    if (t <= times[0]) return route[0];
    for (let k = 1; k < times.length; k++) if (t <= times[k]) {
      const f = (t - times[k - 1]) / ((times[k] - times[k - 1]) || 1), a = route[k - 1], b = route[k];
      return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
    }
    return route[route.length - 1];
  }
  function drawReplay() {
    const r = S.replay, c = S.check;
    for (const v of S.mission.vehicles) {
      const route = c.routes[v.id], times = c.times[v.id];
      if (!route) continue;
      const p = where(times, route, r.t), [x, y] = px(p[0], p[1]);
      draw.append(el("circle", {cx: x, cy: y, r: 7, fill: vcolor(v), stroke: "#101215", "stroke-width": 2}));
      draw.append(el("text", {x: x + 10, y: y - 8, fill: "#e4e6e9", "font-size": 11, stroke: "#101215", "stroke-width": 3, "paint-order": "stroke"}, `${num(p[2])} m`));
    }
    $("clock").textContent = `${fmtMin(r.t)} / ${fmtMin(r.end)} · ${T("tiempos planificados")}`;
    $("seek").value = Math.round(r.t / r.end * 1000);
  }
  $("play").onclick = () => {
    if (S.replay) { stopReplay(); render(); return; }
    if (!S.check?.ok) return;
    const end = Math.max(...Object.values(S.check.times).map((t) => t[t.length - 1]));
    S.replay = {t: 0, end, playing: true, last: performance.now(), raf: 0};
    $("bar").hidden = false; $("play").classList.add("on"); $("pause").textContent = T("Pausa");
    const frame = (now) => {
      const r = S.replay; if (!r) return;
      if (r.playing) r.t = Math.min(r.end, r.t + (now - r.last) / 1000 * Number($("speed").value));
      r.last = now;
      render();
      if (r.t >= r.end) { r.playing = false; $("pause").textContent = T("Repetir"); }
      r.raf = requestAnimationFrame(frame);
    };
    S.replay.raf = requestAnimationFrame(frame);
  };
  $("pause").onclick = () => {
    const r = S.replay; if (!r) return;
    if (r.t >= r.end) r.t = 0;
    r.playing = !r.playing;
    $("pause").textContent = r.playing ? T("Pausa") : T("Seguir");
  };
  $("seek").oninput = () => { if (S.replay) S.replay.t = $("seek").value / 1000 * S.replay.end; };
  $("stop").onclick = () => { stopReplay(); render(); };

  // ------------------------------------------------------------------ views and tools
  $("vsat").onclick = () => { S.view = "sat"; $("vsat").classList.add("on"); $("vesq").classList.remove("on"); render(); };
  $("vesq").onclick = () => { S.view = "esq"; $("vesq").classList.add("on"); $("vsat").classList.remove("on"); render(); };
  document.querySelectorAll("#addtask button").forEach((b) => b.onclick = () => setTool(b.dataset.tool));
  $("addland").onclick = () => setTool("land");
  $("adddrone").onclick = () => addVehicle("drone");
  $("addrover").onclick = () => addVehicle("rover");
  addEventListener("keydown", (e) => { if (e.key === "Escape") { if (S.tool) setTool(null); $("dialog").hidden = true; } });

  // ------------------------------------------------------------------ start
  async function start() {
    try {
      const st = await get("/api/console/status");
      $("model").innerHTML = (st.models || []).map((m) => `<option value="${m.id}" ${m.credential === false ? "disabled" : ""}>${esc(m.label)}</option>`).join("");
    } catch { /* read-only viewer: the chat stays empty */ }
    const id = new URLSearchParams(location.search).get("id");
    if (id) {
      try {
        const out = await get(`/api/console/planner/missions/${encodeURIComponent(id)}`);
        S.id = out.id; S.version = out.version;
        const {saved_at, schema, ...mission} = out.mission;
        S.mission = {marks: {}, landing: [], ...mission};
        S.siteChosen = !!mission.site;
        $("place").value = mission.place?.name || "";
        showSite();
        S.center = {lat: mission.place.lat, lon: mission.place.lon}; S.z = 18;
        S.fitNext = true;
        changed();
        return;
      } catch (e) { $("placehint").innerHTML = `<span class="bad">${esc(e.message)}</span>`; }
    }
    refresh();
    startHere();
  }

  // A new mission starts where the operator is, as the browser reports it. Without permission, without a fix in
  // a few seconds or without a location service, it starts at the EETAC; the search box changes it at any time.
  const EETAC = {name: "EETAC, Castelldefels", lat: 41.2756, lon: 1.9866};
  function startHere() {
    const fallback = () => { if (!S.mission.place) choosePlace(EETAC); };
    if (!navigator.geolocation) { fallback(); return; }
    $("placehint").textContent = T("Buscando tu ubicación…");
    navigator.geolocation.getCurrentPosition((pos) => {
      $("placehint").textContent = T("Estás aquí. Busca otro sitio si la misión es en otro lugar.");
      if (!S.mission.place) {
        choosePlace({name: T("Mi ubicación"), lat: +pos.coords.latitude.toFixed(6), lon: +pos.coords.longitude.toFixed(6)});
      }
    }, () => {
      $("placehint").textContent = T("Sin tu ubicación: empieza en la EETAC. Busca otro sitio o escribe coordenadas.");
      fallback();
    }, {timeout: 6000, maximumAge: 600000});
  }
  start();
})();
