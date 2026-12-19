// Shared by the viewer and SafeFlight Planner pages: language (es, ca, en) and light or dark theme, both kept in localStorage.
// Loaded in <head> before the page script, so the theme is set before the first paint.
// Spanish is the source language. Fixed labels are translated by exact text (dictionary in i18n.js);
// sentences that carry values call T('… {n} …', {n}). Recorded content (notes, reports, codes) is never translated.
(() => {
  const LANGS = {es: 'es-ES', ca: 'ca-ES', en: 'en-GB'};
  const q = new URLSearchParams(location.search);
  const pick = (k, ok, dflt) => { const v = q.get(k) || localStorage.getItem('mc.' + k); return ok(v) ? v : dflt; };
  const lang = pick('lang', v => v in LANGS, 'es');
  const dark = matchMedia && matchMedia('(prefers-color-scheme: dark)').matches;
  const preset = document.documentElement.dataset.theme;     // a page may set its own default (the Monitor is dark)
  const theme = pick('theme', v => v === 'light' || v === 'dark', preset || (dark ? 'dark' : 'light'));
  if (q.get('lang') === lang) localStorage.setItem('mc.lang', lang);
  if (q.get('theme') === theme) localStorage.setItem('mc.theme', theme);
  document.documentElement.lang = lang;
  document.documentElement.dataset.theme = theme;

  const norm = (s) => s.replace(/\s+/g, ' ').trim();
  const lookup = (key) => { if (lang === 'es') return null; const e = (window.I18N || {})[key]; return e ? e[lang === 'ca' ? 0 : 1] : null; };
  window.LANG = lang;
  window.LOCALE = LANGS[lang];
  window.T = (key, vars) => {
    let s = lookup(key) ?? key;
    if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
    return s;
  };

  // Exact-text translation of static and rendered labels: a text node, a title, an aria-label or an optgroup label.
  const SKIP = new Set(['SCRIPT', 'STYLE', 'PRE', 'CODE', 'TEXTAREA']);
  function translateNode(root) {
    if (lang === 'es' || !root) return;
    if (root.nodeType === 3) {
      const key = norm(root.nodeValue); if (!key) return;
      const tr = lookup(key); if (tr != null) root.nodeValue = root.nodeValue.replace(/\S[\s\S]*\S|\S/, tr);
      return;
    }
    if (root.nodeType !== 1 || SKIP.has(root.tagName)) return;
    for (const a of ['title', 'aria-label', 'label', 'placeholder']) {
      const v = root.getAttribute(a); const tr = v && lookup(norm(v)); if (tr != null) root.setAttribute(a, tr);
    }
    root.childNodes.forEach(translateNode);
  }
  window.translateNode = translateNode;

  function controls() {
    const top = document.querySelector('header.top'); if (!top) return;
    const box = document.createElement('div'); box.className = 'prefs';
    const sel = document.createElement('select'); sel.setAttribute('aria-label', T('Idioma'));
    for (const [k, label] of [['es', 'ES · castellano'], ['ca', 'CA · català'], ['en', 'EN · English']]) {
      const o = document.createElement('option'); o.value = k; o.textContent = label; o.selected = k === lang; sel.append(o);
    }
    sel.onchange = () => { localStorage.setItem('mc.lang', sel.value); const u = new URL(location.href); u.searchParams.delete('lang'); location.replace(u); };
    const btn = document.createElement('button'); btn.type = 'button'; btn.className = 'themebtn';
    btn.textContent = theme === 'dark' ? T('Tema claro') : T('Tema oscuro');
    btn.onclick = () => { localStorage.setItem('mc.theme', theme === 'dark' ? 'light' : 'dark'); const u = new URL(location.href); u.searchParams.delete('theme'); location.replace(u); };
    box.append(sel, btn);
    const slot = top.querySelector('.top-right');            // SafeFlight Planner pages keep their own right-hand group
    if (slot) slot.prepend(box); else top.append(box);
  }

  document.addEventListener('DOMContentLoaded', () => {
    if (lang !== 'es') {
      const t = lookup(norm(document.title)); if (t) document.title = t;
      translateNode(document.body);
      new MutationObserver((muts) => muts.forEach((m) => m.addedNodes.forEach(translateNode)))
        .observe(document.body, {childList: true, subtree: true});
    }
    controls();
  });
})();
