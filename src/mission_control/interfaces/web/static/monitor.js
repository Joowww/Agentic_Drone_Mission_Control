// SafeFlight Monitor start screen: intro (a drone flies across, the name grows behind its wake), then the
// three entry points. The intro plays once per browser session; "Saltar" or any key ends it.
(function () {
  const intro = document.getElementById("intro");
  const start = document.getElementById("start");
  const FLIGHT_MS = 2600;
  let done = false;

  function finish() {
    if (done) return;
    done = true;
    sessionStorage.setItem("sfm-intro", "1");
    start.hidden = false;
    intro.classList.add("out");
    setTimeout(() => intro.remove(), 800);
  }

  function fly() {
    const route = document.getElementById("route");
    const wake = document.getElementById("wake");
    const drone = document.getElementById("drone");
    const brand = document.getElementById("brand");
    const total = route.getTotalLength();
    wake.style.strokeDasharray = total;
    wake.style.strokeDashoffset = total;
    const t0 = performance.now();
    let shown = false;
    function frame(now) {
      if (done) return;
      const k = Math.min(1, (now - t0) / FLIGHT_MS);
      const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;   // ease in-out
      const p = route.getPointAtLength(e * total);
      const q = route.getPointAtLength(Math.min(total, e * total + 2));
      const angle = Math.atan2(q.y - p.y, q.x - p.x) * 180 / Math.PI;
      drone.setAttribute("transform", `translate(${p.x} ${p.y}) rotate(${angle * 0.25})`);
      wake.style.strokeDashoffset = total * (1 - e);
      if (!shown && e > 0.42) { brand.classList.add("on"); shown = true; }
      if (k < 1) requestAnimationFrame(frame);
      else setTimeout(finish, 1300);
    }
    requestAnimationFrame(frame);
  }

  if (sessionStorage.getItem("sfm-intro") || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    intro.remove();
    start.hidden = false;
    done = true;
  } else {
    document.getElementById("skip").addEventListener("click", finish);
    addEventListener("keydown", finish, { once: true });
    fly();
  }

  // local server state
  const link = document.getElementById("link");
  fetch("/api/console/status").then((r) => r.json()).then((s) => {
    link.textContent = T(s.enabled ? "consola local activa" : "solo lectura");
    link.classList.toggle("ok", !!s.enabled);
  }).catch(() => { link.textContent = T("sin conexión con el servidor"); });

  // installable app
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  let deferred = null;
  const install = document.getElementById("install");
  addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); deferred = e; install.hidden = false; });
  install.addEventListener("click", async () => {
    if (!deferred) return;
    deferred.prompt();
    await deferred.userChoice;
    deferred = null;
    install.hidden = true;
  });
  addEventListener("appinstalled", () => { install.hidden = true; });
})();
