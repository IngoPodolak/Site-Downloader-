"use strict";
// Designs (Looks) für die ganze Oberfläche: 10 Varianten (wie RAIDPool), Glas-Stufe, Hell/Dunkel. Farben stehen in looks.css.
(() => {
  const KEY = "sd-theme";                         // hell/dunkel
  const LK = { dark: "sd-look-dark", light: "sd-look-light" }, GK = "sd-glass";
  const LOOKS = [
    { id: "bubble-dark", name: "Bubble dunkel", dark: 1, sw: ["#111317", "#1c1e23", "#3d9df3"] },
    { id: "bubble-light", name: "Bubble hell", dark: 0, sw: ["#eef0f4", "#ffffff", "#3d9df3"] },
    { id: "amber-glass", name: "Bernstein-Glas", dark: 1, glass: 2, sw: ["#101219", "#171a22", "#f5c26b"] },
    { id: "oled", name: "OLED schwarz", dark: 1, sw: ["#000000", "#141414", "#3d9df3"] },
    { id: "oled-red", name: "OLED rot (Amoled)", dark: 1, sw: ["#000000", "#000000", "#ff2d2d"] },
    { id: "ha-dark", name: "HA Standard dunkel", dark: 1, sw: ["#111111", "#1c1c1c", "#03a9f4"] },
    { id: "ha-light", name: "HA Standard hell", dark: 0, sw: ["#fafafa", "#ffffff", "#03a9f4"] },
    { id: "mush-dark", name: "Mushroom dunkel", dark: 1, sw: ["#111318", "#1d2026", "#ff9800"] },
    { id: "mush-light", name: "Mushroom hell", dark: 0, sw: ["#f3f4f6", "#ffffff", "#ff9800"] },
    { id: "auto", name: "Folgt HA-Theme", sw: null },
  ];
  const byId = (id) => LOOKS.find((l) => l.id === id);
  const ls = {
    get: (k) => { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* egal */ } },
  };
  const mq = matchMedia("(prefers-color-scheme: dark)");
  const H = document.documentElement;
  const weak = matchMedia("(pointer: coarse)").matches && ((navigator.hardwareConcurrency || 8) <= 4 || (navigator.deviceMemory || 8) <= 3);

  // ---- Home-Assistant-Theme auslesen (die App läuft im HA-Fenster, gleiche Adresse) ----
  function haDoc() {
    for (const w of [() => window.top, () => window.parent]) {
      try { const x = w(); if (x && x !== window && x.document && x.document.querySelector("home-assistant")) return x.document; } catch (e) { /* fremde Adresse */ }
    }
    return null;
  }
  let probe = null;
  function rgba(c) {           // beliebige CSS-Farbe → [r,g,b,a]
    if (!c) return null;
    if (!probe) { probe = document.createElement("i"); probe.style.display = "none"; document.documentElement.appendChild(probe); }
    probe.style.color = ""; probe.style.color = c;
    if (!probe.style.color) return null;
    const m = getComputedStyle(probe).color.match(/[\d.]+/g); if (!m) return null;
    return [+m[0], +m[1], +m[2], m[3] === undefined ? 1 : +m[3]];
  }
  const lum = (c) => (c ? (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255 : 0);
  const hex = (c) => `rgb(${c[0]},${c[1]},${c[2]})`;
  function haTheme() {
    const d = haDoc(); if (!d) return null;
    const cs = getComputedStyle(d.documentElement), v = (n) => cs.getPropertyValue(n).trim();
    const bg = v("--primary-background-color") || v("--lovelace-background");
    const card = v("--ha-card-background") || v("--card-background-color") || v("--primary-background-color");
    const fg = v("--primary-text-color"), mu = v("--secondary-text-color"), acc = v("--primary-color") || v("--accent-color");
    const bgC = rgba(bg), cardC = rgba(card), fgC = rgba(fg), accC = rgba(acc);
    if (!bgC || !cardC || !fgC) return null;
    const dark = lum(bgC) < 0.5;
    const r = v("--ha-card-border-radius");
    const bw = parseFloat(v("--ha-card-border-width")) || 0;
    const T = {
      "--L-bg": bg, "--L-card": card, "--L-fg": fg, "--L-mu": mu || (dark ? "#9a9ea8" : "#6b7280"),
      "--L-card2": `color-mix(in srgb, ${hex(cardC)} 90%, ${fg})`, "--L-line": v("--divider-color") || (dark ? "#ffffff14" : "#00000012"),
      "--L-acc": acc || "#03a9f4", "--L-on": accC && lum(accC) > 0.62 ? "#111" : "#fff", "--L-hover": dark ? "#ffffff0d" : "#0000000a",
      "--L-page": v("--lovelace-background") || bg,
    };
    if (r) T["--L-r"] = r;
    if (bw > 0) T["--L-border"] = v("--ha-card-border-color") || v("--divider-color");
    if (cardC[3] < 0.95) T["--L-glass"] = hex(cardC);
    return { vars: T, dark, glass: cardC[3] < 0.95 ? 2 : 0, sig: JSON.stringify(T) };
  }

  // ---- aktuellen Zustand bestimmen ----
  function state() {
    const mode = ls.get(KEY);                       // "dark" | "light" | null (= System)
    const ld = ls.get(LK.dark) || "bubble-dark", ll = ls.get(LK.light) || "bubble-light";
    let look, dark, ha = null;
    if (ld === "auto" && ll === "auto") {
      ha = haTheme();
      if (ha) { look = "auto"; dark = ha.dark; } else { dark = mode ? mode === "dark" : mq.matches; look = dark ? "bubble-dark" : "bubble-light"; }
    } else {
      dark = mode ? mode === "dark" : mq.matches;
      look = dark ? ld : ll;
      if (look === "auto" || !byId(look)) look = dark ? "bubble-dark" : "bubble-light";
    }
    const gs = ls.get(GK);                          // "auto" | 0..3
    const def = look === "auto" ? (ha ? ha.glass : 0) : (byId(look).glass || 0);
    const glass = gs === null || gs === "auto" ? def : Math.max(0, Math.min(3, +gs || 0));
    return { look, dark, ha, glass, noblur: (gs === null || gs === "auto") && weak };
  }
  const AUTO_VARS = ["--L-bg", "--L-card", "--L-card2", "--L-fg", "--L-mu", "--L-line", "--L-acc", "--L-on", "--L-hover", "--L-page", "--L-r", "--L-border", "--L-glass"];

  const SUN = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 4V2M12 22v-2M4 12H2M22 12h-2M5.6 5.6 4.2 4.2M19.8 19.8l-1.4-1.4M5.6 18.4l-1.4 1.4M19.8 4.2l-1.4 1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"/></svg>';
  const MOON = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z"/></svg>';
  const PAL = '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 21a9 9 0 0 1 0-18c4.97 0 9 3.58 9 8 0 2.5-2 4-4.5 4H15a2 2 0 0 0-1.5 3.3A1.6 1.6 0 0 1 12 21z"/><circle cx="7.5" cy="10.5" r=".6"/><circle cx="12" cy="7.5" r=".6"/><circle cx="16.5" cy="10.5" r=".6"/></svg>';

  let last = "", picker = null;
  function apply() {
    const S = state();
    const sig = [S.look, S.dark, S.glass, S.noblur, S.ha ? S.ha.sig : ""].join("|");
    const b = document.querySelector(".theme-btn:not(.look-btn)");
    if (b) { b.innerHTML = S.dark ? SUN : MOON; b.title = S.dark ? "Hell" : "Dunkel"; }
    if (sig === last) return;
    last = sig;
    H.dataset.look = S.look;
    H.dataset.theme = S.dark ? "dark" : "light";
    for (const n of AUTO_VARS) H.style.removeProperty(n);
    if (S.look === "auto" && S.ha) for (const [k, v] of Object.entries(S.ha.vars)) H.style.setProperty(k, v);
    H.classList.remove("glass", "glass-1", "glass-2", "glass-3", "noblur");
    if (S.glass > 0) H.classList.add("glass", "glass-" + S.glass);
    if (S.noblur) H.classList.add("noblur");
    const cs = getComputedStyle(H);
    H.classList.toggle("lr", !!cs.getPropertyValue("--L-r").trim());
    H.classList.toggle("lrb", !!cs.getPropertyValue("--L-rb").trim());
    const mc = document.querySelector('meta[name="theme-color"]'); if (mc) mc.content = cs.getPropertyValue("--L-bg").trim() || "";
    if (picker) renderPicker();
  }
  // Hell/Dunkel umschalten
  window.sdSetTheme = (t) => {
    if (ls.get(LK.dark) === "auto") { ls.set(LK.dark, "bubble-dark"); ls.set(LK.light, "bubble-light"); }
    ls.set(KEY, t); apply();
  };
  window.sdSetLook = (id) => {
    const L = byId(id); if (!L) return;
    if (id === "auto") { ls.set(LK.dark, "auto"); ls.set(LK.light, "auto"); ls.set(KEY, null); }
    else {
      if (ls.get(LK.dark) === "auto") { ls.set(LK.dark, "bubble-dark"); ls.set(LK.light, "bubble-light"); }
      ls.set(L.dark ? LK.dark : LK.light, id); ls.set(KEY, L.dark ? "dark" : "light");
    }
    apply();
  };
  window.sdSetGlass = (g) => { ls.set(GK, g); apply(); };
  window.sdLooks = LOOKS;
  mq.addEventListener("change", apply);
  apply();

  // HA-Theme beobachten (Wechsel in HA wirkt sofort)
  const watchHA = () => {
    const d = haDoc(); if (!d) return;
    try { new MutationObserver(() => setTimeout(apply, 50)).observe(d.documentElement, { attributes: true, attributeFilter: ["style", "class"] }); } catch (e) { /* egal */ }
    setInterval(() => { if (H.dataset.look === "auto" || ls.get(LK.dark) === "auto") apply(); }, 5000);
  };

  // ---- Auswahlfenster ----
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  function swatch(L) {
    if (!L.sw) return `<div class="lp-sw" style="background:linear-gradient(135deg,#101219 0 50%,#fafafa 50%)"><i style="background:#171a22"></i><i style="background:#ffffff"></i><b style="background:conic-gradient(#f5c26b,#03a9f4,#ff9800,#f5c26b)"></b></div>`;
    const [bg, card, acc] = L.sw;
    const g = L.id === "amber-glass" ? `radial-gradient(circle at 0 0,rgba(245,194,107,.35),transparent 60%),radial-gradient(circle at 100% 100%,rgba(79,209,197,.3),transparent 60%),${bg}` : bg;
    const bd = L.id === "oled-red" ? "outline:1px solid #333;" : "";
    return `<div class="lp-sw" style="background:${g}"><i style="background:${card};${bd}${L.id === "amber-glass" ? "background:rgba(22,24,28,.45);outline:1px solid rgba(255,255,255,.1);" : ""}"></i><i style="background:${card};${bd}${L.id === "amber-glass" ? "background:rgba(22,24,28,.45);outline:1px solid rgba(255,255,255,.1);" : ""}"></i><b style="background:${acc}"></b></div>`;
  }
  function renderPicker() {
    const S = state(), gs = ls.get(GK);
    const gsel = gs === null || gs === "auto" ? "auto" : String(gs);
    const haOk = !!haDoc();
    const G = [["auto", "Automatisch"], ["0", "Aus"], ["1", "Leicht"], ["2", "Mittel"], ["3", "Stark"]];
    picker.innerHTML = `<h4>Design</h4><div class="lp-grid">${LOOKS.map((L) => `<button type="button" class="lp${S.look === L.id || (L.id === "auto" && ls.get(LK.dark) === "auto") ? " on" : ""}" data-look="${L.id}">${swatch(L)}<span>${esc(L.name)}</span></button>`).join("")}</div>
      <h4>Glas (Milchglas)</h4><div class="seg">${G.map(([v, n]) => `<button type="button" data-glass="${v}" class="${gsel === v ? "active" : ""}">${n}</button>`).join("")}</div>
      <p class="lp-note">${gsel === "auto" ? (S.glass ? (S.noblur ? "Automatisch: durchscheinend ohne Unschärfe (schwächeres Gerät)." : "Automatisch: Glas passend zum Design.") : "Automatisch: dieses Design nutzt kein Glas.") : "Gilt für alle Designs auf diesem Gerät."}
      ${!haOk ? "<br>„Folgt HA-Theme“ funktioniert nur, wenn der Site Downloader in Home Assistant geöffnet ist." : ""}<br>Die Auswahl wird pro Browser gespeichert.</p>`;
  }
  function openPicker(btn) {
    if (picker) { closePicker(); return; }
    picker = document.createElement("div"); picker.className = "lookpick"; picker.setAttribute("role", "dialog");
    renderPicker(); document.body.appendChild(picker);
    const r = btn.getBoundingClientRect(), w = picker.offsetWidth;
    picker.style.top = r.bottom + 8 + "px";
    picker.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w)) + "px";
    picker.addEventListener("click", (e) => {
      const l = e.target.closest("[data-look]"), g = e.target.closest("[data-glass]");
      if (l) window.sdSetLook(l.dataset.look);
      if (g) window.sdSetGlass(g.dataset.glass === "auto" ? "auto" : +g.dataset.glass);
    });
    setTimeout(() => document.addEventListener("pointerdown", outside, true), 0);
    document.addEventListener("keydown", escKey);
  }
  const outside = (e) => { if (picker && !picker.contains(e.target) && !e.target.closest(".look-btn")) closePicker(); };
  const escKey = (e) => { if (e.key === "Escape") closePicker(); };
  function closePicker() {
    if (!picker) return;
    picker.remove(); picker = null;
    document.removeEventListener("pointerdown", outside, true); document.removeEventListener("keydown", escKey);
  }
  window.sdOpenLooks = openPicker;

  const add = () => {
    const h = document.querySelector("header"); if (!h || h.querySelector(".theme-btn")) return;
    const b = document.createElement("button");
    b.className = "theme-btn"; b.type = "button"; b.setAttribute("aria-label", "Hell / dunkel");
    b.onclick = () => window.sdSetTheme(H.dataset.theme === "dark" ? "light" : "dark");
    const lang = h.querySelector(".lang-switch");
    if (lang) h.insertBefore(b, lang); else h.appendChild(b);
    const p = document.createElement("button");
    p.className = "theme-btn look-btn"; p.type = "button"; p.setAttribute("aria-label", "Design"); p.title = "Design";
    p.innerHTML = PAL; p.onclick = () => openPicker(p);
    h.insertBefore(p, b);
    last = ""; apply();
  };
  const addAll = () => { add(); watchHA(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => setTimeout(addAll, 0)); else setTimeout(addAll, 0);
})();
