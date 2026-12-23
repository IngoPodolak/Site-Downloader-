"use strict";
// Medien: Zeitachse wie in Immich (Monate, Tage, Kacheln) und Betrachter
(() => {
  const F = { person: "", kind: "", source: "", q: "" };
  let items = [], next = null, months = [], busy = false, token = 0, pos = -1, start = null;
  const SRC = { geladen: "von der Seite", importiert: "von der Seite, importiert", andere: "Andere Quelle", gefunden: "im Ordner gefunden" };
  const qs = (x) => new URLSearchParams(Object.entries({ ...F, ...x }).filter(([, v]) => v)).toString();
  const box = () => $("#tab-media");
  const dt = (t, o) => new Date(t * 1000).toLocaleDateString("de-DE", o);
  const monthKey = (t) => dt(t, { month: "long", year: "numeric" }), dayKey = (t) => dt(t, { day: "numeric", month: "short" });
  const len = (s) => { s = Math.round(s || 0); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

  window.sdMedia = (f) => { Object.assign(F, { person: "", kind: "", source: "", q: "" }, f); box().innerHTML = ""; };
  window.viewMedia = (el, full) => {
    if ($("#mgrid", el)) { if (full && !items.length) reload(); return; }
    el.innerHTML = `<div class="toolbar"><input type="text" id="mq" placeholder="Name, Pseudonym oder Dateiname" value="${esc(F.q)}">
      <select id="mperson" aria-label="Darsteller"><option value="">Alle Darsteller</option>${S.list.filter((c) => c.files).map((c) => `<option value="${c.id}" ${c.id === F.person ? "selected" : ""}>${esc(nameOf(c))} (${num(c.files)})</option>`).join("")}</select>
      <select id="mmonth" aria-label="Monat"></select></div>
      <div class="toolbar"><div class="pills" id="mkind">${[["", "Alles"], ["image", "Bilder"], ["video", "Videos"], ["audio", "Audio"]].map(([k, v]) => `<button data-v="${k}" class="${F.kind === k ? "active" : ""}">${v}</button>`).join("")}</div>
      <div class="pills" id="msrc">${[["", "Alle Quellen"], ["geladen", "Von der Seite geladen"], ["importiert", "Importiert"], ["andere", "Andere Quelle"]].map(([k, v]) => `<button data-v="${k}" class="${F.source === k ? "active" : ""}">${v}</button>`).join("")}</div></div>
      <div id="mgrid"></div><div id="mend"></div>`;
    let t = 0;
    $("#mq", el).oninput = (e) => { clearTimeout(t); t = setTimeout(() => { F.q = e.target.value.trim(); reload(); }, 350); };
    $("#mperson", el).onchange = (e) => { F.person = e.target.value; reload(); };
    $("#mmonth", el).onchange = (e) => { start = e.target.value ? +e.target.value + 1 : null; reload(true); };
    for (const [id, k] of [["#mkind", "kind"], ["#msrc", "source"]]) $(id, el).onclick = (e) => {
      const b = e.target.closest("button"); if (!b) return;
      F[k] = b.dataset.v; $$("button", $(id, el)).forEach((x) => x.classList.toggle("active", x === b)); reload();
    };
    $("#mgrid", el).onclick = (e) => { const b = e.target.closest("[data-m]"); if (b) open(items.findIndex((x) => x.id === +b.dataset.m)); };
    new IntersectionObserver((en) => { if (en[0].isIntersecting && next) load(); }, { rootMargin: "1200px" }).observe($("#mend", el));
    reload();
  };

  async function reload(keep) {
    if (!keep) start = null;
    const my = ++token; items = []; next = null; busy = false;
    try {
      if (!keep) { months = await api("media/months?" + qs()); if (my !== token) return; }
      $("#mmonth").innerHTML = `<option value="">Neueste zuerst</option>` + months.map((m) => `<option value="${m.newest}" ${start === m.newest + 1 ? "selected" : ""}>${new Date(m.month + "-02").toLocaleDateString("de-DE", { month: "long", year: "numeric" })} (${num(m.count)})</option>`).join("");
      $("#mgrid").innerHTML = "";
      await load(true);
      if (my === token && !items.length) $("#mgrid").innerHTML = `<div class="card empty">Hier sind noch keine Medien</div>`;
    } catch (e) { toast(e.message); }
  }
  async function load(first) {
    if (busy && !first) return;
    busy = true; const my = token;
    try {
      const r = await api("media?" + qs({ limit: 120, cursor: first ? (start ? `${start},0` : "") : next }));
      if (my !== token) return;
      items.push(...r.items); next = r.next; draw(r.items);
    } finally { if (my === token) busy = false; }
    // Reicht die erste Seite nicht bis zum unteren Rand, gleich weiterladen
    if (my === token && next && $("#mend").getBoundingClientRect().top < innerHeight + 800 && S.tab === "media") load();
  }
  function draw(list) {
    const g = $("#mgrid");
    for (const a of list) {
      const key = monthKey(a.taken), day = dayKey(a.taken); let sec = g.lastElementChild;
      if (!sec || sec.dataset.month !== key) { sec = document.createElement("div"); sec.dataset.month = key; sec.innerHTML = `<h3>${key}</h3><div class="mtiles"></div>`; g.append(sec); }
      const first = sec.dataset.day !== day; sec.dataset.day = day;
      $(".mtiles", sec).insertAdjacentHTML("beforeend", `<button class="mt" data-m="${a.id}" title="${esc(a.person)}">${a.kind === "audio" ? `<span class="au">${icon("file")}<small>${esc(a.name)}</small></span>` : `<img src="thumb/${a.id}" alt="${esc(a.name)}" loading="lazy">`}${first ? `<span class="da">${day}</span>` : ""}${a.kind === "video" ? `<span class="du">${icon("play")}${a.duration ? len(a.duration) : ""}</span>` : ""}${a.source === "andere" ? `<span class="so">Andere Quelle</span>` : ""}</button>`);
    }
  }
  document.addEventListener("error", (e) => { if (e.target.matches?.(".mt img")) e.target.replaceWith(Object.assign(document.createElement("span"), { className: "au", innerHTML: icon("img") })); }, true);

  // ---- Betrachter
  const V = document.getElementById("viewer");
  function open(i) {
    if (i < 0 || i >= items.length) return;
    const a = items[pos = i]; V.hidden = false; document.body.style.overflow = "hidden";
    if (next && i > items.length - 20) load();
    const media = a.kind === "image" ? `<img src="file/${a.id}" alt="${esc(a.name)}">` : a.kind === "video" ? `<video src="file/${a.id}" poster="thumb/${a.id}" controls autoplay playsinline></video>` : `<audio src="file/${a.id}" controls autoplay></audio>`;
    V.innerHTML = `<div class="v-main">${media}<button class="v-b l" data-v="-1" aria-label="Zurück" ${i ? "" : "disabled"}>${icon("left")}</button><button class="v-b r" data-v="1" aria-label="Weiter" ${i < items.length - 1 ? "" : "disabled"}>${icon("right")}</button><button class="v-b x" data-v="x" aria-label="Schließen">${icon("close")}</button></div>
      <aside><h2>${esc(a.person || "Käufe")}</h2><dl><dt>Datum</dt><dd>${a.taken_estimated ? "ca. " + new Date(a.taken * 1000).toLocaleDateString("de-DE", { month: "long", year: "numeric" }) + " (geschätzt)" : when(a.taken)}</dd><dt>Datei</dt><dd>${esc(a.name)}</dd>${a.original_name ? `<dt>Ursprünglicher Name</dt><dd>${esc(a.original_name)}</dd>` : ""}<dt>Quelle</dt><dd>${SRC[a.source] || esc(a.source)}</dd><dt>Größe</dt><dd>${bytes(a.size)}${a.width ? ` · ${a.width} × ${a.height}` : ""}${a.duration ? " · " + len(a.duration) : ""}</dd><dt>Ordner</dt><dd>${esc(a.path.slice(0, a.path.lastIndexOf("/")))}</dd></dl>${a.person && a.kind !== "audio" ? `<button class="btn" data-v="b">${icon("img")} Als Profilbild</button>` : ""}${a.person ? `<button class="btn" data-v="p">Alle Medien von ${esc(a.person)}</button>` : ""}</aside>`;
  }
  function shut() { V.hidden = true; V.innerHTML = ""; document.body.style.overflow = ""; }
  V.onclick = (e) => {
    const b = e.target.closest("[data-v]"); if (!b) return;
    if (b.dataset.v === "b") window.sdPortrait(items[pos].person_id, V.querySelector(".v-main img, .v-main video")); else if (b.dataset.v === "x") shut(); else if (b.dataset.v === "p") { const p = items[pos].person_id; shut(); window.sdMedia({ person: p }); window.viewMedia(box()); } else open(pos + +b.dataset.v);
  };
  document.addEventListener("keydown", (e) => { if (V.hidden || document.querySelector("dialog[open]")) return; if (e.key === "Escape") shut(); if (e.key === "ArrowLeft") open(pos - 1); if (e.key === "ArrowRight") open(pos + 1); });
  let x0 = null;
  V.addEventListener("touchstart", (e) => { x0 = e.touches.length === 1 && !e.target.closest("video") ? e.touches[0].clientX : null; }, { passive: true });
  V.addEventListener("touchend", (e) => { if (x0 === null) return; const d = e.changedTouches[0].clientX - x0; x0 = null; if (Math.abs(d) > 60) open(pos + (d < 0 ? 1 : -1)); });
})();
