// Missions list. Each mission shows its request, its vehicles and every execution prepared for it: how many vehicles
// were authorized and, when it flew, the verification result. Opening one goes to the mission screen in that state.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const DRONE = '<svg viewBox="0 0 24 24"><path d="M7 7l10 10M17 7L7 17"/><circle cx="6" cy="6" r="3"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="18" r="3"/></svg>';
const ROVER = '<svg viewBox="0 0 24 24"><rect x="4" y="7" width="16" height="10" rx="2"/><path d="M6 5h4M14 5h4M6 19h4M14 19h4"/></svg>';
let missions = [], filter = "all";

function execution(m, e) {
  const n = m.vehicles.length, a = e.approved.length, r = e.run;
  const [cls, text] = r ? [r.global === "COMPLETED" && r.verified ? "ok" : "bad", `${r.global} · ${r.ok}/${r.total} ${T("comprobaciones")}`]
    : a === n ? ["armed", T("autorizada, sin volar")] : ["", T("{a}/{n} vehículos autorizados", {a, n})];
  const open = `/mission.html?mission=${encodeURIComponent(m.mission_id)}&execution=${encodeURIComponent(e.execution_id)}`;
  return `<li><span class="mono">${esc(e.execution_id)}</span><span class="res"><i class="dot ${cls}"></i>${esc(text)}</span>`
    + `<span><a href="${open}">${T("Abrir")}</a>${r ? `<a href="/index.html?mission=${encodeURIComponent(r.run)}">${T("Visor de misión")}</a>` : ""}</span></li>`;
}

function render() {
  const shown = missions.filter((m) => filter === "all" || (filter === "flown") === m.executions.some((e) => e.run));
  if (!shown.length) { $("list").innerHTML = `<div class="empty">${T("No hay misiones en esta vista.")}</div>`; return; }
  $("list").innerHTML = shown.map((m) => {
    const drones = m.vehicles.filter((v) => v.role !== "rover").length, rovers = m.vehicles.length - drones;
    return `<article class="mrow"><div class="mrow-top"><div>`
      + `<div class="when">${esc(m.created || m.mission_id)}${m.model ? " · " + esc(m.model) : ""}</div>`
      + (m.request ? `<p class="req">«${esc(m.request)}»</p>` : `<p class="req none">${T("Importada de archivos .plan")}</p>`)
      + `<div class="fleet-mini"><span>${DRONE}${T(drones === 1 ? "{n} dron" : "{n} drones", {n: drones})}</span>`
      + (rovers ? `<span>${ROVER}${T(rovers === 1 ? "{n} rover" : "{n} rovers", {n: rovers})}</span>` : "") + `</div></div>`
      + `<div class="acts"><a class="ghost" href="/index.html?mission=${encodeURIComponent(m.mission_id)}">${T("Visor de misión")}</a>`
      + `<a class="ghost" href="/mission.html?mission=${encodeURIComponent(m.mission_id)}">${T("Abrir")}</a></div></div>`
      + (m.executions.length ? `<ul class="exes">${m.executions.map((e) => execution(m, e)).join("")}</ul>` : "")
      + `</article>`;
  }).join("");
}

document.querySelectorAll("#filters button").forEach((b) => {
  b.onclick = () => {
    filter = b.dataset.f;
    document.querySelectorAll("#filters button").forEach((x) => x.classList.toggle("on", x === b));
    render();
  };
});
fetch("/api/console/missions?all=1").then((r) => r.json()).then((d) => {
  if (!Array.isArray(d)) { $("list").innerHTML = `<div class="empty">${T("La consola local no está activa.")}</div>`; return; }
  missions = d; render();
}).catch(() => { $("list").innerHTML = `<div class="empty">${T("Sin conexión con el servidor local.")}</div>`; });
