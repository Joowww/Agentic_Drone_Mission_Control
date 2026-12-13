// Mission report: the plan, each operator authorization, the verification result and the recorded tracks,
// laid out for printing. Read only: it calls the same GET endpoints as the mission screen.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const num = (v) => (Math.abs(v) < 0.005 ? 0 : Number(v)).toLocaleString(window.LOCALE || "es-ES", {maximumFractionDigits: 2});
const when = (iso) => (iso ? new Date(iso).toLocaleString(window.LOCALE || "es-ES", {dateStyle: "short", timeStyle: "short"}) : "—");
const get = async (p) => { const r = await fetch("/api/console/" + p); if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); };

async function main() {
  const q = new URLSearchParams(location.search), mid = q.get("mission"), exe = q.get("execution");
  $("print").onclick = () => print();
  const v = await get("missions/" + encodeURIComponent(mid) + (exe ? "?execution=" + encodeURIComponent(exe) : ""));
  const live = exe ? await get("telemetry/" + encodeURIComponent(exe)).catch(() => null) : null;
  $("made").textContent = when(new Date().toISOString());
  const run = v.run, ok = run && run.global === "COMPLETED" && run.verified;
  const d = v.vehicles.filter((x) => x.role !== "rover").length;
  $("summary").innerHTML = [
    [T("Ejecución"), `<span class="mono">${esc(exe || "—")}</span>`],
    [T("Zona"), esc(v.scenario || "—")],
    [T("Vehículos"), `${d} ${T(d === 1 ? "dron" : "drones")} · ${v.vehicles.length - d} rover`],
    [T("Resultado"), run ? `<b class="${ok ? "ok" : "bad"}">${esc(run.global)} · ${run.ok}/${run.total}</b>` : T("sin volar")],
  ].map(([k, x]) => `<div><span>${k}</span><b>${x}</b></div>`).join("");
  $("request").textContent = v.request || "—";
  $("vehicles").innerHTML = v.vehicles.map((x) => {
    const alt = x.altitudes_m.filter((a) => a > 0), a = x.approval;
    const plan = [`${x.waypoints} ${T(x.waypoints === 1 ? "punto" : "puntos")}`, alt.length ? `${num(Math.max(...alt))} m` : T("suelo"),
                  x.speed_mps != null ? `${num(x.speed_mps)} m/s` : null].filter(Boolean).join(" · ");
    return `<tr><td class="mono">${esc(x.vehicle_id)}</td><td>${plan}</td><td>${esc(x.validation || "—")}</td>`
      + `<td>${a ? `${esc(a.statement)}<span class="st">${esc(a.operator)} · ${when(a.at)} · ${T("caduca")} ${when(a.expires)}</span>` : T("sin autorizar")}</td></tr>`;
  }).join("");
  drawMap(v.vehicles, live);
  $("charts").innerHTML = v.vehicles.map((x) => chart(x, live && live.vehicles[x.vehicle_id])).join("")
    || `<p class="note">${T("Sin posiciones registradas.")}</p>`;
  document.title = `${T("Informe de misión")} · ${exe || mid}`;
}

function drawMap(vehicles, live) {
  const W = 900, H = 420, withRoute = vehicles.filter((x) => x.home && x.route && x.route.length);
  if (!withRoute.length) return;
  const [lat0, lon0] = withRoute[0].home, R = 6371000, k = Math.PI / 180;
  const xy = (lat, lon) => [(lon - lon0) * k * R * Math.cos(lat0 * k), (lat - lat0) * k * R];
  const tracks = withRoute.map((x) => {
    const l = live && live.vehicles[x.vehicle_id];
    return {x, pts: [xy(...x.home), ...x.route.filter((p) => p[3] !== 22).map((p) => xy(p[0], p[1]))],
            flown: l ? l.samples.filter((s) => s.lat || s.lon).map((s) => xy(s.lat, s.lon)) : []};
  });
  const all = tracks.flatMap((t) => t.pts.concat(t.flown));
  let [x0, x1, y0, y1] = [Math.min(...all.map((p) => p[0])), Math.max(...all.map((p) => p[0])),
                          Math.min(...all.map((p) => p[1])), Math.max(...all.map((p) => p[1]))];
  const pad = Math.max(4, 0.12 * Math.max(x1 - x0, y1 - y0)); x0 -= pad; x1 += pad; y0 -= pad; y1 += pad;
  const s = Math.min(W / (x1 - x0), H / (y1 - y0)), ox = (W - s * (x1 - x0)) / 2, oy = (H - s * (y1 - y0)) / 2;
  const px = (p) => [ox + (p[0] - x0) * s, oy + (y1 - p[1]) * s];
  const step = [1, 2, 5, 10, 20, 50, 100].find((d) => d * s >= 60) || 200;
  let g = "";
  for (let gx = ((ox - x0 * s) % (step * s) + step * s) % (step * s); gx < W; gx += step * s) g += `<line class="grid" x1="${gx}" y1="0" x2="${gx}" y2="${H}"/>`;
  for (let gy = ((oy + y1 * s) % (step * s) + step * s) % (step * s); gy < H; gy += step * s) g += `<line class="grid" x1="0" y1="${gy}" x2="${W}" y2="${gy}"/>`;
  const line = (P, cls) => `<polyline class="${cls}" points="${P.map(px).map((p) => p.join(",")).join(" ")}"/>`;
  g += tracks.map((t) => line(t.pts, "route" + (t.x.role === "rover" ? " rover" : ""))
    + (t.flown.length > 1 ? line(t.flown, "flown") : "")).join("");
  g += tracks.map((t) => { const [hx, hy] = px(t.pts[0]);
    return `<circle class="home" cx="${hx}" cy="${hy}" r="4"/><text x="${hx + 7}" y="${hy + 14}">${esc(t.x.vehicle_id)}</text>`; }).join("");
  g += `<line x1="20" y1="${H - 18}" x2="${20 + step * s}" y2="${H - 18}" stroke="#5b6570"/><text x="20" y="${H - 24}">${step} m</text>`;
  $("map").innerHTML = g;
}

// One small chart per vehicle: altitude for a drone, ground speed for the rover, with the plan's limit dashed.
function chart(x, l) {
  if (!l || l.samples.length < 2) return "";
  const rover = x.role === "rover", key = rover ? "speed" : "alt", unit = rover ? "m/s" : "m";
  const alt = x.altitudes_m.filter((a) => a > 0), lim = rover ? x.speed_mps : (alt.length ? Math.max(...alt) : null);
  const S = l.samples, t0 = S[0].t, t1 = S[S.length - 1].t, W = 320, H = 110, L = 30, B = 18;
  const top = Math.max(lim || 0, ...S.map((p) => p[key])) * 1.15 || 1;
  const X = (t) => L + (t - t0) / Math.max(1, t1 - t0) * (W - L - 6), Y = (v) => H - B - v / top * (H - B - 8);
  const pts = S.map((p) => `${X(p.t).toFixed(1)},${Y(p[key]).toFixed(1)}`).join(" ");
  const max = Math.max(...S.map((p) => p[key]));
  return `<div class="chart"><h3>${esc(x.vehicle_id)} <span>· ${T(rover ? "velocidad" : "altura")} (${unit}) · ${T("máx.")} ${num(max)}</span></h3>`
    + `<svg viewBox="0 0 ${W} ${H}"><line class="axis" x1="${L}" y1="${H - B}" x2="${W}" y2="${H - B}"/>`
    + `<line class="axis" x1="${L}" y1="6" x2="${L}" y2="${H - B}"/>`
    + (lim ? `<line class="lim" x1="${L}" y1="${Y(lim)}" x2="${W}" y2="${Y(lim)}"/><text x="${W - 4}" y="${Y(lim) - 3}" text-anchor="end">${T("plan")} ${num(lim)}</text>` : "")
    + `<polyline class="line" points="${pts}"/>`
    + `<text x="${L - 4}" y="${H - B}" text-anchor="end">0</text><text x="${L - 4}" y="12" text-anchor="end">${num(top)}</text>`
    + `<text x="${L}" y="${H - 4}">0 s</text><text x="${W}" y="${H - 4}" text-anchor="end">${Math.round(t1 - t0)} s</text></svg></div>`;
}

main().catch((e) => { document.querySelector(".sheet").insertAdjacentHTML("afterbegin", `<p>${esc(e.message)}</p>`); });
