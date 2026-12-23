"use strict";
// Siteloader – Weboberfläche (läuft über HA-Ingress, daher nur relative Adressen)
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const S = { tab: "overview", ov: null, list: [], filter: "all", site: "", search: "", sort: "name", scan: null, jobs: null };

const ICONS = {
  down: "M5 20h14v-2H5zM19 9h-4V3H9v6H5l7 7z",
  user: "M12 4a4 4 0 1 1 0 8 4 4 0 0 1 0-8m0 10c4.42 0 8 1.79 8 4v2H4v-2c0-2.21 3.58-4 8-4",
  card: "M20 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2m0 14H4v-6h16zm0-10H4V6h16z",
  clock: "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16m0-18a10 10 0 1 1 0 20 10 10 0 0 1 0-20m.5 5v5.25l4.5 2.67-.75 1.23L11 13V7z",
  file: "M13 9V3.5L18.5 9M6 2a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6z",
  folder: "M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8z",
  disk: "M6 2h12a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2m6 2a6 6 0 0 0-6 6 6 6 0 0 0 6 6 6 6 0 0 0 6-6 6 6 0 0 0-6-6m0 4a2 2 0 1 1 0 4 2 2 0 0 1 0-4",
  sync: "M12 18a6 6 0 0 1-6-6c0-1 .25-1.97.7-2.8L5.24 7.74A7.93 7.93 0 0 0 4 12a8 8 0 0 0 8 8v3l4-4-4-4m0-11V1L8 5l4 4V6a6 6 0 0 1 6 6c0 1-.25 1.97-.7 2.8l1.46 1.46A7.93 7.93 0 0 0 20 12a8 8 0 0 0-8-8",
  gear: "M12 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7m7.43-2.53c.04-.32.07-.64.07-.97s-.03-.66-.07-1l2.11-1.63a.5.5 0 0 0 .12-.64l-2-3.46a.5.5 0 0 0-.61-.22l-2.49 1a7.3 7.3 0 0 0-1.69-.98l-.37-2.65A.5.5 0 0 0 14 2h-4a.5.5 0 0 0-.5.42l-.37 2.65c-.63.25-1.17.59-1.69.98l-2.49-1a.5.5 0 0 0-.61.22l-2 3.46a.5.5 0 0 0 .12.64L4.57 11c-.04.34-.07.67-.07 1s.03.65.07.97l-2.11 1.66a.5.5 0 0 0-.12.64l2 3.46c.12.22.39.3.61.22l2.49-1.01c.52.4 1.06.74 1.69.99l.37 2.65c.04.24.25.42.5.42h4c.25 0 .46-.18.5-.42l.37-2.65a7 7 0 0 0 1.69-.99l2.49 1.01c.22.08.49 0 .61-.22l2-3.46a.5.5 0 0 0-.12-.64z",
  bell: "M21 19v1H3v-1l2-2v-6a7 7 0 0 1 5-6.71V4a2 2 0 1 1 4 0v.29A7 7 0 0 1 19 11v6zm-7 2a2 2 0 1 1-4 0",
  img: "M8.5 13.5l2.5 3 3.5-4.5 4.5 6H5m16 1V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2",
  play: "M8 5.14v14l11-7z", left: "M15.41 16.59 10.83 12l4.58-4.59L14 6l-6 6 6 6z", right: "M8.59 16.59 13.17 12 8.59 7.41 10 6l6 6-6 6z",
  close: "M19 6.41 17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z", undo: "M12.5 8a10 10 0 0 0-6.6 2.6L2 7v9h9l-3.6-3.6A8 8 0 0 1 20.1 16l2.4-.8A10.5 10.5 0 0 0 12.5 8",
  up: "M7.41 15.41 12 10.83l4.59 4.58L18 14l-6-6-6 6z", stop: "M6 6h12v12H6z", plus: "M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6z",
  login: "M10 17v-3H3v-4h7V7l5 5zm0-15h9a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-2h2v2h9V4h-9v2H8V4a2 2 0 0 1 2-2",
  import: "M14 12l-4-4v3H2v2h8v3m12-4a10 10 0 0 1-19.54 3h2.13a8 8 0 1 0 0-6H2.46A10 10 0 0 1 22 12",
};
const icon = (n) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="${ICONS[n]}"/></svg>`;
const num = (v, d = 0) => Number(v || 0).toLocaleString("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d });
const usd = (mill) => (mill == null ? "unbekannt" : mill === 0 ? "0 $" : num(mill / 1000, 2) + " $");
function bytes(b) { const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0, v = Number(b || 0); while (v >= 1000 && i < 4) { v /= 1000; i++; } return num(v, v < 10 && i > 1 ? 1 : 0) + " " + u[i]; }
const day = (t) => new Date(t * 1000).toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit", year: "numeric" });
function when(t) {
  if (!t) return "–";
  const d = new Date(t * 1000), n = new Date(), days = Math.round((new Date(d).setHours(0, 0, 0, 0) - new Date(n).setHours(0, 0, 0, 0)) / 864e5);
  const hm = d.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  return days === 0 ? "heute " + hm : days === 1 ? "morgen " + hm : days === -1 ? "gestern " + hm : day(t) + " " + hm;
}
const STATUS = { abo: "Abonniert", kostenlos: "Kostenlos", abgelaufen: "Abgelaufen", gefolgt: "Nicht abonniert", lokal: "Eigene" };
const SITES = { fansly: "Fansly", onlyfans: "OnlyFans" }, PLACES = { ...SITES, lokal: "Eigene" };
const siteTag = (k) => `<span class="site ${k}">${PLACES[k]}</span>`;
const anyOk = () => Object.values(S.ov.accounts).some((a) => a.ok);
const KIND = { creator: "Download", refresh: "Liste & Preise", purchases: "Käufe", post: "Beitrag", import: "Ordner übernehmen", move: "Verschieben", check: "Import prüfen", apply: "Import", undo: "Import zurücknehmen", index: "Index", restore: "Sammlung einlesen" };
const ONDISK = ["import", "move", "check", "apply", "undo", "index", "restore"];
const plural = (n, one, many) => `${num(n)} ${n === 1 ? one : many}`;

// ---------------------------------------------------------------- Server
async function api(path, body) {
  const r = await fetch("api/" + path, body ? { method: "POST", headers: { "Content-Type": "application/json", "X-SD": "1" }, body: JSON.stringify(body) } : {});
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || "Die App antwortet nicht");
  return data;
}
function toast(msg, ms = 4000) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), ms); }
async function act(path, body, ok) {
  try { const r = await api(path, body || {}); if (ok) toast(ok); await refresh(true); return r; } catch (e) { toast(e.message, 7000); return null; }
}

// ---------------------------------------------------------------- Dialoge
function formData(f) {
  const out = {};
  for (const el of $$("[name]", f)) {
    if (el.type === "checkbox") out[el.name] = el.checked;
    else if (el.type === "radio") { if (el.checked) out[el.name] = el.value; } else out[el.name] = el.type === "number" ? Number(el.value) : el.value;
  }
  return out;
}
const btns = (ok, cls = "primary") => `<div class="actions"><button class="btn" value="cancel" formnovalidate>Abbrechen</button><button class="btn ${cls}" value="ok">${esc(ok)}</button></div>`;
function ask(html, onOpen) {
  return new Promise((res) => {
    const d = $("#dlg"), f = $("#dlg-body");
    if (d.open) d.close();
    f.innerHTML = html;
    let data = null;
    f.onsubmit = (ev) => { if (ev.submitter?.value !== "cancel") data = formData(f); };
    d.onclose = () => { d.onclose = null; res(data); };
    d.showModal();
    if (onOpen) onOpen(f, (v) => { data = v; d.close(); });
  });
}
const check = (name, label, on, hint = "") => `<label class="check"><input type="checkbox" name="${name}" ${on ? "checked" : ""}> <span>${esc(label)}${hint ? `<br><small class="muted">${esc(hint)}</small>` : ""}</span></label>`;
const pathField = (name, value) => `<div class="pathpick"><input type="text" name="${name}" value="${esc(value)}" autocomplete="off" spellcheck="false"><button type="button" class="btn" data-browse="${name}">${icon("folder")} Wählen</button></div>`;

// Ordnerauswahl in eigenem Fenster, damit das darunterliegende Formular erhalten bleibt
function pickFolder(start, multi) {
  return new Promise((res) => {
    const d = document.createElement("dialog");
    d.innerHTML = `<form method="dialog"><h2>${multi ? "Ordner auf dem Server" : "Ordner wählen"}</h2><div class="crumb"></div>${multi ? `<p class="small muted">Hake mehrere Ordner an oder öffne einen und nimm ihn ganz.</p>` : ""}<div class="dirs"></div>
      <div class="field" ${multi ? "hidden" : ""}><span>Neuer Unterordner (optional)</span><input type="text" class="sub" autocomplete="off"></div>
      <div class="actions"><button class="btn" value="">Abbrechen</button><button class="btn primary" value="ok">Diesen Ordner nehmen</button></div></form>`;
    document.body.append(d);
    let cur = null; const sel = new Set();
    const label = () => { if (multi) { $(".primary", d).textContent = sel.size ? `${plural(sel.size, "Ordner", "Ordner")} nehmen` : "Diesen Ordner nehmen"; $(".primary", d).disabled = !sel.size && (!cur?.path || cur.root); } };
    const load = async (path) => {
      try { cur = await api("browse?path=" + encodeURIComponent(path)); } catch (e) { if (path) return load(""); toast(e.message); return; }
      $(".crumb", d).textContent = cur.path || "Speicherorte";
      $(".primary", d).disabled = !cur.path;
      $(".dirs", d).innerHTML = (cur.parent != null ? `<button type="button" data-p="${esc(cur.parent)}">${icon("up")} Eine Ebene höher</button>` : "")
        + (cur.dirs.map((x) => { const b = `<button type="button" data-p="${esc(x.path)}">${icon("folder")} ${esc(x.name)}</button>`; return multi && cur.path ? `<div class="dsel"><input type="checkbox" value="${esc(x.path)}" ${sel.has(x.path) ? "checked" : ""} aria-label="${esc(x.name)} auswählen">${b}</div>` : b; }).join("") || `<p class="muted">Keine Unterordner</p>`);
      label();
    };
    d.addEventListener("change", (e) => { if (e.target.closest(".dsel")) { if (e.target.checked) sel.add(e.target.value); else sel.delete(e.target.value); label(); } });
    d.addEventListener("click", (e) => { const b = e.target.closest("[data-p]"); if (b) load(b.dataset.p); });
    d.onclose = () => {
      if (multi) { res(d.returnValue !== "ok" ? null : sel.size ? [...sel] : cur?.path && !cur.root ? [cur.path] : null); d.remove(); return; }
      const sub = $(".sub", d).value.trim().replace(/[\\/]/g, "");
      res(d.returnValue === "ok" && cur?.path && (sub || !cur.root) ? cur.path + (sub ? "/" + sub : "") : null);
      if (d.returnValue === "ok" && cur?.root && !sub) toast("Bitte einen Unterordner wählen");
      d.remove();
    };
    d.showModal(); load(start || "");
  });
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-browse]"); if (!b) return;
  const inp = $(`[name="${b.dataset.browse}"]`, b.parentElement), p = await pickFolder(inp.value);
  if (p) { inp.value = p; inp.dispatchEvent(new Event("input", { bubbles: true })); }
});

// ---------------------------------------------------------------- Navigation und Laden
function showTab(tab) {
  S.tab = tab;
  $$("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $$("main > section").forEach((s) => (s.hidden = s.id !== "tab-" + tab));
  const sec = $("#tab-" + tab);
  sec.classList.remove("enter"); void sec.offsetWidth; sec.classList.add("enter");
  setTimeout(() => sec.classList.remove("enter"), 900);
  if (location.hash.slice(1) !== tab) location.hash = tab;
  refresh(true);
}
$$("nav button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
addEventListener("hashchange", () => { const h = location.hash.slice(1); if (h !== S.tab && $("#tab-" + h)) showTab(h); });

async function refresh(full = false) {
  try {
    const ids = () => S.ov?.jobs.running.map((j) => j.id).join(), job = ids(), tab = S.tab;
    S.ov = await api("overview");
    if (full || job !== ids() || !S.list.length) S.list = await api("creators");
    if (S.tab === "jobs") S.jobs = await api("jobs");
    if (S.tab === "settings" && full) S.set = await api("settings");
    if (S.tab === "import") {
      [S.imports, S.waiting] = await Promise.all([api("imports"), api("upload/waiting")]);
      if (S.scan?.old && S.scan.upload && !S.waiting.some((w) => w.id === S.scan.upload)) S.scan = null;
    }
    S.err = null;
    if (tab !== S.tab) return;
  } catch (e) { S.err = e.message; }
  render(full);
}
const VIEWS = { overview: viewOverview, creators: viewCreators, jobs: viewJobs, media: (el, full) => window.viewMedia(el, full), import: viewImport, settings: viewSettings };
function render(full) {
  const ov = S.ov;
  $("#banner").innerHTML = S.err ? `<div class="banner bad">${esc(S.err)}</div>` : Object.entries(ov?.accounts || {}).filter(([, a]) => a.expired).map(([k, a]) => `<div class="banner warn row spread"><span>Die Anmeldung bei ${a.label} ist abgelaufen. Downloads von dort pausieren, bis du dich neu anmeldest.</span><button class="btn primary" data-login="${k}">Neu anmelden</button></div>`).join("");
  if (!ov) return;
  $("#hdr-info").innerHTML = Object.values(ov.accounts).map((a) => `<span class="hdr-chip" title="${a.ok ? "@" + esc(a.username) : "Nicht angemeldet"}"><span class="dot ${a.ok ? "online" : a.expired ? "offline" : ""}"></span>${a.label}</span>`).join("");
  // Formulare nicht unter den Fingern austauschen
  if (!full && S.tab === "settings") return;
  VIEWS[S.tab]($("#tab-" + S.tab), full);
}
const byId = (id) => S.list.find((c) => c.id === id || c.profiles.some((p) => p.id === id));
const nameOf = (c) => c.display || c.username;
const ava = (c, cls = "") => `<span class="ava st-${c.status} ${cls}">${c.avatar ? `<img src="${esc(c.avatar)}" alt="" loading="lazy">` : esc((c.display || c.username || "?").trim()[0]?.toUpperCase())}<i></i></span>`;
document.addEventListener("error", (e) => { const a = e.target.closest?.(".ava"); if (a) e.target.replaceWith("?"); }, true);
const tile = (ic, val, label, c) => `<div class="bc-tile" style="--c:${c || "var(--accent)"}"><span class="bc-ico">${icon(ic)}</span><div><b>${val}</b><span>${label}</span></div></div>`;

function jobNow(j) {
  if (!j) return "";
  const c = byId(j.creator_id);
  return `<div class="card job-now"><div class="bc-head">${c ? ava(c) : `<span class="bc-ico lg">${icon("sync")}</span>`}
    <div class="grow"><h2>${j.kind === "creator" ? "@" : ""}${esc(j.title)} ${siteTag(j.site)}</h2><div class="bc-sub">${KIND[j.kind]} · ${esc(j.phase)}${j.file ? " · " + esc(j.file) : ""}</div></div>
    <button class="btn" data-cancel="${j.id}">${icon("stop")} Abbrechen</button></div>
    <div class="bc-bar" style="margin:14px 0 8px"><i style="width:${j.pct ?? 0}%"></i></div>
    <div class="row small muted"><span>${num(j.new)} neu</span><span>·</span><span>${num(j.skipped)} schon vorhanden</span><span>·</span><span>${bytes(j.bytes)}</span>${j.locked ? `<span>·</span><span>${num(j.locked)} gesperrt oder Vorschau</span>` : ""}${j.protected ? `<span>·</span><span>${plural(j.protected, "Video", "Videos")} kopiergeschützt</span>` : ""}${j.failed ? `<span>·</span><span class="fail">${num(j.failed)} fehlgeschlagen</span>` : ""}</div></div>`;
}
// Was als Nächstes kommt: Laden und Import haben je eine eigene Reihenfolge
function queueCard(q, max) {
  if (!q.length) return "";
  const row = (x) => `<div class="bc-row"><div class="grow"><b class="ellip">${x.kind === "creator" ? "@" : ""}${esc(x.title)}</b><div class="bc-sub">${KIND[x.kind]}${ONDISK.includes(x.kind) ? "" : " · " + PLACES[x.site]}</div></div><button class="btn icon" data-cancel="${x.id}" title="Entfernen" aria-label="Entfernen">${icon("stop")}</button></div>`;
  const lanes = [["Laden von der Seite", q.filter((x) => !ONDISK.includes(x.kind))], ["Import und Ablage", q.filter((x) => ONDISK.includes(x.kind))]].filter(([, l]) => l.length);
  return `<div class="card"><div class="bc-head"><h2 class="grow">Als Nächstes (${num(q.length)})</h2><button class="btn" data-cancel="">Alle abbrechen</button></div><div class="lanes">${lanes.map(([t, l]) => `<div><h3>${t} (${num(l.length)})</h3>${l.slice(0, max).map(row).join("")}</div>`).join("")}</div>${lanes.some(([, l]) => l.length > max) ? `<button class="btn" data-next style="margin-top:10px">Alle anzeigen</button>` : S.allNext && S.tab === "overview" ? `<button class="btn" data-next style="margin-top:10px">Weniger anzeigen</button>` : ""}</div>`;
}
function paidText(p) {
  if (!p.ends_at) return "läuft";
  return ({ 1: "verlängert sich am ", 0: "läuft aus am " }[p.auto_renew] ?? "bezahlt bis ") + day(p.ends_at);
}
function paidCard(ov) {
  if (!ov.paid.length) return "";
  return `<div class="card paid-card"><div class="bc-head"><span class="bc-ico lg" style="--c:var(--c-abo)">${icon("card")}</span>
    <div class="grow"><h2>${plural(ov.paid.length, "bezahltes Abo läuft", "bezahlte Abos laufen")}</h2><div class="bc-sub">zusammen ${num(ov.paid_sum, 2)} $ je Abo-Zeitraum</div></div></div>
    <div class="bc-cols">${ov.paid.map((p) => `<div class="bc-row ${p.days != null && p.days < 3 ? "soon" : ""}">${ava(byId(p.id) || { ...p, status: "abo", avatar: null }, "sm")}
      <div class="grow"><div class="ln"><b class="ellip">@${esc(p.username)}</b><b>${num(p.usd, 2)} $</b></div><div class="bc-sub when">${SITES[p.site]} · ${paidText(p)}${p.tier ? " · " + esc(p.tier) : ""}</div></div></div>`).join("")}</div></div>`;
}
function loginCard() {
  return `<div class="card hero-login"><span class="bc-ico lg">${icon("login")}</span><h2>Konto verbinden</h2>
    <p>Es öffnet sich ein Fenster mit der echten Seite. Melde dich dort wie gewohnt an, den Rest übernimmt die App. Du kannst beide Seiten verbinden.</p>
    <div class="row">${Object.entries(SITES).map(([k, v]) => `<button class="btn primary" data-login="${k}">${icon("login")} Bei ${v} anmelden</button>`).join("")}<button class="btn" data-restore>${icon("folder")} Vorhandene Sammlung einlesen</button></div></div>`;
}
function viewOverview(el) {
  const ov = S.ov, sch = ov.schedule, n = Object.values(ov.counts).reduce((a, b) => a + b, 0);
  if (!Object.values(ov.accounts).some((a) => a.ok || a.expired) && !S.list.length) { el.innerHTML = loginCard(); return; }
  const recent = S.list.filter((c) => c.last_new).sort((a, b) => b.last_new - a.last_new).slice(0, 6);
  el.innerHTML = `<div class="bc-tiles">${tile("user", num(n), "Darsteller")}${tile("card", num(ov.paid_sum, 2) + " $", "laufende Abos", "var(--c-abo)")}
    ${tile("down", num(ov.new_24h), "neu in 24 Stunden")}${tile("file", num(ov.files), bytes(ov.bytes) + " gesichert")}${tile("disk", bytes(ov.disk.free), "frei im Zielordner", ov.disk.free / ov.disk.total < .03 ? "var(--warn)" : "")}</div>
    <div style="height:12px"></div>${ov.jobs.running.map(jobNow).join("")}${queueCard(ov.jobs.queue, S.allNext ? 200 : 6)}${paidCard(ov)}
    <div class="card"><div class="bc-head"><span class="bc-ico lg">${icon("clock")}</span><div class="grow"><h2>${sch.mode === "off" ? "Automatik ist aus" : "Nächste Aktualisierung " + when(ov.next_run)}</h2>
      <div class="bc-sub">${ov.auto ? plural(ov.auto, "Darsteller wird", "Darsteller werden") + " automatisch geladen" : "Noch kein Darsteller für die Automatik ausgewählt"}</div></div>
      <button class="btn" data-go="settings">Zeitplan</button><button class="btn primary" data-auto ${ov.auto && anyOk() ? "" : "disabled"}>${icon("sync")} Jetzt aktualisieren</button></div></div>
    ${recent.length ? `<div class="card"><h2>Zuletzt Neues geladen</h2><div class="bc-cols">${recent.map((c) => `<div class="bc-row">${ava(c, "sm")}<div class="grow"><div class="ln"><b class="ellip">${esc(nameOf(c))}</b><span class="muted">${when(c.last_new)}</span></div><div class="bc-sub">${plural(c.files, "Datei", "Dateien")} · ${bytes(c.bytes)}</div></div></div>`).join("")}</div></div>` : ""}`;
}

// ---------------------------------------------------------------- Darsteller
function priceBox(c) {
  if (c.status === "lokal") return "";
  if (c.status === "abo") return `<b>${c.sub_price == null ? usd(c.price) : c.sub_price ? usd(c.sub_price) : "gratis"}</b><span>${c.price != null && c.sub_price != null && c.price !== c.sub_price ? "aktuell " + usd(c.price) : "je Zeitraum"}</span>`;
  if (c.price === 0 || (c.status === "kostenlos" && c.price == null)) return `<b>0 $</b><span>${c.site === "onlyfans" ? "gratis abonniert" : "kein Abo nötig"}</span>`;
  return `<b>${usd(c.price)}</b><span>${c.price == null ? "Preis" : "im Monat"}</span>`;
}
function creatorCard(c) {
  const busy = [...S.ov.jobs.running, ...S.ov.jobs.queue].find((j) => j?.creator_id && byId(j.creator_id) === c);
  const end = c.ends_at ? (c.status === "abo" ? paidText(c) : c.status === "abgelaufen" ? "seit " + day(c.ends_at) : "") : "";
  return `<div class="guest creator st-${c.status}" data-c="${c.id}" tabindex="0"><div class="top">${ava(c)}<div style="min-width:0"><div class="name">${esc(c.display || c.username)}</div><div class="sub">${c.profiles.length ? c.profiles.map((p) => "@" + esc(p.username)).filter((x, i, a) => a.indexOf(x) === i).join(" · ") : "eigener Darsteller"}</div></div><div class="price">${priceBox(c)}</div></div>
    <div class="meta">${c.profiles.length ? `<span class="st">${STATUS[c.status]}</span>` : ""}${(c.profiles.length ? c.profiles : [c]).map((p) => siteTag(p.site)).join("")}${end ? `<span class="small muted">${end}</span>` : ""}</div>
    ${c.aliases.length ? `<div class="alias" title="${esc(c.aliases.join(", "))}">auch: ${esc(c.aliases.join(", "))}</div>` : ""}
    <div class="path ${c.missing ? "gone" : ""}" title="${esc(c.path)}">${icon("folder")}<span>&lrm;${c.missing ? "Ordner nicht gefunden: " : ""}${esc(c.path)}</span></div>
    <div class="foot"><span class="grow">${busy ? (S.ov.jobs.running.includes(busy) ? (ONDISK.includes(busy.kind) ? "Import läuft …" : "lädt gerade …") : "in der Warteschlange") : `${plural(c.files, "Datei", "Dateien")} · ${bytes(c.bytes)}<br>${c.last_run ? "geprüft " + when(c.last_run) : "noch nie geladen"}`}</span>
      <button class="btn icon" data-show="${c.id}" title="Medien ansehen" aria-label="Medien ansehen" ${c.files ? "" : "disabled"}>${icon("img")}</button>${c.profiles.length ? `<button class="btn icon ${c.auto ? "on" : ""}" data-toggle="${c.id}" title="Automatisch aktualisieren: ${c.auto ? "an" : "aus"}" aria-label="Automatik" aria-pressed="${!!c.auto}">${icon("clock")}</button>
      <button class="btn icon" data-load="${c.id}" title="Jetzt laden" aria-label="Jetzt laden" ${busy ? "disabled" : ""}>${icon("down")}</button>` : ""}</div></div>`;
}
const onSite = (c) => !S.site || (S.site === "lokal" ? !c.profiles.length : c.profiles.some((p) => p.site === S.site));
const hasStatus = (c, k) => (c.profiles.length ? c.profiles.some((p) => p.status === k) : c.status === k);
function visible() {
  const q = S.search.toLowerCase();
  const rows = S.list.filter((c) => onSite(c) && (S.filter === "all" || (S.filter === "auto" ? c.auto : hasStatus(c, S.filter))) && (!q || [c.username, c.display, ...c.aliases, ...c.profiles.map((p) => p.username)].join(" ").toLowerCase().includes(q)));
  const by = { name: (a, b) => nameOf(a).localeCompare(nameOf(b), "de"), price: (a, b) => (b.sub_price ?? b.price ?? -1) - (a.sub_price ?? a.price ?? -1), files: (a, b) => b.files - a.files, end: (a, b) => (a.ends_at || 9e12) - (b.ends_at || 9e12) };
  return rows.sort(by[S.sort]);
}
function viewCreators(el, full) {
  if (!anyOk() && !S.list.length) { el.innerHTML = loginCard(); return; }
  if (!$(".toolbar", el)) {
    el.innerHTML = `<div class="toolbar"><input type="text" id="q" placeholder="Darsteller suchen" value="${esc(S.search)}"><select id="site" aria-label="Seite"><option value="">Alle Seiten</option>${Object.entries(PLACES).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select><select id="sort" aria-label="Sortierung"><option value="name">Name</option><option value="price">Preis</option><option value="end">Abo-Ende</option><option value="files">Dateien</option></select>
      <button class="btn" data-refresh>${icon("sync")} Preise und Abos abrufen</button><button class="btn" data-bulk>${icon("clock")} Automatik</button><button class="btn primary" data-add>${icon("plus")} Hinzufügen</button></div><div class="toolbar"><div class="pills" id="flt"></div></div><div class="grid" id="cgrid"></div>`;
    $("#site", el).value = S.site;
    $("#site", el).onchange = (e) => { S.site = e.target.value; viewCreators(el); };
    $("#sort", el).value = S.sort;
    $("#q", el).oninput = (e) => { S.search = e.target.value; viewCreators(el); };
    $("#sort", el).onchange = (e) => { S.sort = e.target.value; viewCreators(el); };
  }
  const mine = S.list.filter(onSite), n = (f) => mine.filter(f).length;
  $("#flt", el).innerHTML = [["all", "Alle", mine.length], ...Object.entries(STATUS).map(([k, v]) => [k, v, n((c) => hasStatus(c, k))]), ["auto", "Automatik", n((c) => c.auto)]]
    .map(([k, v, x]) => `<button data-filter="${k}" class="${S.filter === k ? "active" : ""}">${v} <span class="muted">${x}</span></button>`).join("");
  const html = visible().map(creatorCard).join("") || `<div class="empty">Keine Darsteller gefunden</div>`;
  if (el._html !== html) { el._html = html; $("#cgrid", el).innerHTML = html; }
}
async function editCreator(id) {
  const c = byId(id); if (!c) return;
  const g = await api("settings"), o = { ...g, ...c.opts }, own = c.site === "lokal", has = (k) => c.profiles.some((p) => p.site === k);
  const others = S.list.filter((x) => x.id !== c.id);
  const d = await ask(`<div class="bc-head">${ava(c)}<div class="grow"><h2>${esc(nameOf(c))}</h2><div class="bc-sub">${c.profiles.length ? `${plural(c.images, "Bild", "Bilder")}, ${plural(c.videos, "Video", "Videos")} online` : "eigener Darsteller ohne Profil"} · ${plural(c.files, "Datei", "Dateien")} gesichert</div></div></div>
    ${own ? `<div class="field"><span>Name</span><input type="text" name="display" value="${esc(c.display)}" required maxlength="80"></div>` : ""}
    <div class="field"><span>Weitere Namen (Pseudonyme)</span><input type="text" name="aliases" value="${esc(c.aliases.join(", "))}" placeholder="mit Komma trennen" autocomplete="off"><small>Stehen in Klammern im Ordnernamen und in der Info-Datei. Beim Import werden sie als Name erkannt.</small></div>
    <div class="field"><span>Download-Ordner</span>${pathField("folder", c.path)}${c.missing ? `<small class="fail">Dieser Ordner wurde nicht gefunden. Wähle den neuen Ort oder verbinde den Speicher.</small>` : ""}</div>
    <div id="mv" hidden>${check("move", "Vorhandene Dateien mit umziehen", c.files > 0, "Bestehende Dateien im neuen Ordner werden nie überschrieben.")}</div>
    ${c.other && c.profiles.length ? `<div class="bc-row"><div class="grow"><b>${plural(c.other, "Datei", "Dateien")} in „Andere Quelle“</b><div class="bc-sub">Beim nächsten Laden ordnet die App zu, was sie auf der Seite wiederfindet. Weißt du sicher, dass alle von dort stammen, kannst du sie selbst einordnen.</div></div><button type="button" class="btn" data-claim="${c.id}">Stammen von der Seite</button></div>` : ""}
    <div class="field"><span>Profilbild</span><div class="row"><button type="button" class="btn" data-picfile="${c.id}">${icon("plus")} Vom Gerät</button><button type="button" class="btn" data-picmedia="${c.id}" ${c.files ? "" : "disabled"}>${icon("img")} Aus den Medien</button>${c.portrait ? `<button type="button" class="btn" data-picreset="${c.id}">Zurücksetzen</button>` : ""}</div></div>
    <h3>Verknüpfte Profile</h3>
    ${c.profiles.map((p) => `<div class="bc-row">${siteTag(p.site)}<div class="grow"><b>@${esc(p.username)}</b><div class="bc-sub">${STATUS[p.status]} · ${usd(p.status === "abo" ? p.sub_price : p.price)}</div></div>${p.id !== c.id ? `<button type="button" class="btn" data-unlink="${p.id}">Lösen</button>` : ""}</div>`).join("") || `<p class="small muted">Noch keins. Du kannst jederzeit ein Profil von Fansly oder OnlyFans zuordnen.</p>`}
    ${others.length ? `<div class="pathpick" style="margin-top:8px"><select id="lnk" aria-label="Eintrag zum Verknüpfen" style="flex:1;min-width:0"><option value="">Eintrag auswählen …</option>${others.map((x) => `<option value="${x.id}">${esc(nameOf(x))} (${(x.profiles.length ? x.profiles : [x]).map((p) => PLACES[p.site]).join(", ")})</option>`).join("")}</select><button type="button" class="btn" data-link="${c.id}">Verknüpfen</button></div>` : ""}
    ${c.profiles.length ? `<h3>Was geladen wird</h3>${check("auto", "Automatisch aktualisieren", c.auto, "Nach dem Zeitplan in den Einstellungen")}
    <div class="fgrid">${check("get_timeline", "Beiträge", o.get_timeline)}${check("get_messages", "Nachrichten", o.get_messages)}${has("onlyfans") ? check("get_stories", "Storys", o.get_stories) : ""}${has("fansly") ? check("previews", "Vorschaubilder gesperrter Inhalte", o.previews) + check("separate_previews", "Vorschauen in eigenen Ordner", o.separate_previews) : ""}${check("separate_timeline", "Beiträge in eigenen Ordner", o.separate_timeline)}${check("separate_messages", "Nachrichten in eigenen Ordner", o.separate_messages)}</div>
    ${check("full", "Jetzt alles vollständig prüfen", false, "Geht alle Beiträge durch und ergänzt, was fehlt. Dauert bei vielen Beiträgen länger.")}` : `<div class="row" style="margin-top:14px"><button type="button" class="btn danger" data-remove="${c.id}">Aus der Liste entfernen</button></div>`}${btns("Speichern")}`,
  (f) => { f.folder.oninput = () => { $("#mv", f).hidden = f.folder.value === c.path || !c.files; }; });
  if (!d) return;
  const opts = { ...c.opts };
  for (const k of ["get_timeline", "get_messages", "get_stories", "previews", "separate_timeline", "separate_messages", "separate_previews"]) if (d[k] === undefined) continue; else if (d[k] !== g[k]) opts[k] = d[k]; else delete opts[k];
  const body = { id: c.id, folder: d.folder, move: d.folder !== c.path && d.move, auto: !!d.auto, opts, aliases: d.aliases.split(",") };
  if (own) body.display = d.display;
  if (await act("creator/save", body, "Gespeichert") && d.full) act("download", { ids: [c.id], full: true }, "Vollständige Prüfung gestartet");
}

// ---------------------------------------------------------------- Downloads
function viewJobs(el) {
  const j = S.jobs; if (!j) return;
  const st = { fertig: "ok", teilweise: "warn", fehler: "bad", abgebrochen: "" };
  const title = (x) => (x.kind === "creator" ? "@" : "") + esc(x.title);
  el.innerHTML = `<div class="toolbar"><button class="btn primary" data-auto ${S.ov.auto && anyOk() ? "" : "disabled"}>${icon("sync")} Automatik jetzt starten</button><button class="btn" data-post>${icon("plus")} Einzelner Beitrag</button><button class="btn" data-buy>${icon("card")} Käufe laden</button></div>
    ${j.running.map(jobNow).join("") || `<div class="card empty">Gerade läuft nichts</div>`}
    ${queueCard(j.queue, 200)}
    ${j.history.length ? `<div class="card"><h2>Verlauf</h2><div class="table-wrap"><table><thead><tr><th>Auftrag</th><th>Ergebnis</th><th class="num">Neu</th><th class="num hide-s">Vorhanden</th><th class="num hide-s">Größe</th><th class="num">Ende</th></tr></thead><tbody>${j.history.map((h) => `<tr><td><b>${title(h)}</b><div class="bc-sub">${PLACES[h.site]} · ${KIND[h.kind]}</div></td><td><span class="badge ${st[h.state] ?? ""}">${esc(h.state)}</span>${h.failed ? ` <span class="small fail">${plural(h.failed, "Datei", "Dateien")} fehlgeschlagen</span>` : ""}${h.protected ? `<div class="bc-sub">${plural(h.protected, "kopiergeschütztes Video", "kopiergeschützte Videos")} übersprungen</div>` : ""}${h.message ? `<div class="bc-sub">${esc(h.message)}</div>` : ""}</td><td class="num">${num(h.new)}</td><td class="num hide-s">${num(h.skipped)}</td><td class="num hide-s">${bytes(h.bytes)}</td><td class="num">${when(h.finished)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}`;
}

// ---------------------------------------------------------------- Import
const IMP = { neu: ["Neu", "info"], vorhanden: ["Schon vorhanden", "ok"], aehnlich: ["Gleiches Motiv", "warn"], eigene: ["Bereits in der Sammlung", ""], fehler: ["Fehler", "bad"], wartet: ["Wird geprüft", ""], "übernommen": ["Übernommen", "ok"], "gelöscht": ["Doppelt, gelöscht", ""], "zurück": ["Zurückgenommen", ""] };
const IMPSTATE = { "prüfen": "wird geprüft", bereit: "bereit zum Übernehmen", "läuft": "läuft", fertig: "abgeschlossen", unterbrochen: "unterbrochen", "rückgängig": "zurückgenommen" };
// Auswahl gehört in den Zustand: die Seite zeichnet sich regelmäßig neu
const pickOf = (it) => it.pick ?? (it.listed ? "" : it.creator_id) ?? "";
const saveScan = () => { try { S.scan ? localStorage.setItem("sd-scan", JSON.stringify(S.scan)) : localStorage.removeItem("sd-scan"); } catch { /* nur Komfort */ } };
try { S.scan = JSON.parse(localStorage.getItem("sd-scan") || "null"); if (S.scan) S.scan.old = true; } catch { /* nur Komfort */ }
const isDone = (im) => ["fertig", "rückgängig"].includes(im.state), openImps = () => (S.imports || []).filter((im) => !isDone(im)), doneImps = () => (S.imports || []).filter(isDone);
const impUi = (id) => ((S.impUi ??= {})[id] ??= {});
const waitCard = () => (S.scan || S.waiting === undefined ? [] : S.waiting.filter((w) => !w.active)).map((w) => `<div class="card"><div class="bc-head"><span class="bc-ico lg">${icon("folder")}</span><div class="grow"><h2>Upload wartet auf Zuordnung</h2><div class="bc-sub">${plural(w.files, "Datei liegt", "Dateien liegen")} schon auf dem Server</div></div><button class="btn" data-dropup="${w.id}">Löschen</button><button class="btn primary" data-resume="${w.id}">Weiter zuordnen</button></div></div>`).join("");
function viewImport(el, full) {
  const sc = S.scan, active = el.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName);
  if (!full && active) return;
  saveScan();
  const html = `<div class="card drop ${window.sdHot ? "hot" : ""}" id="drop"><span class="bc-ico lg">${icon("import")}</span><h2>Ordner oder Dateien hierher ziehen</h2>
      <p>Auch mehrere Darsteller-Ordner auf einmal. Erst wird jede Datei mit der Sammlung verglichen, dann entscheidest du.</p>
      <div class="row"><button class="btn primary" data-local="dir">${icon("folder")} Ordner auf diesem Gerät</button><button class="btn" data-local="files">${icon("file")} Dateien auf diesem Gerät</button><button class="btn" data-server>${icon("disk")} Ordner auf dem Server</button></div></div>
    <div id="upbox">${window.sdUploadCard()}</div>
    ${sc ? scanCard(sc) : ""}${waitCard()}${readyImports().length > 1 ? `<div class="card"><div class="bc-head"><div class="grow"><h2>${plural(readyImports().length, "Import", "Importe")} bereit</h2><div class="bc-sub">Übernimmt alles, was angehakt ist. Doppelte in Server-Ordnern bleiben dabei liegen.</div></div><button class="btn primary" data-applyall>Alle übernehmen</button></div></div>` : ""}${openImps().map(importCard).join("")}${doneImps().length ? `<div class="row spread" style="margin:18px 4px 10px"><h3 style="margin:0">Erledigt</h3><button class="btn" data-done>${S.doneOpen ? "Ausblenden" : `${num(doneImps().length)} anzeigen`}</button></div>${S.doneOpen ? doneImps().map(importCard).join("") : ""}` : ""}`;
  if (!full && el._html === html && el.firstChild) return;
  const top = $("#flist")?.scrollTop;
  el._html = html; el.innerHTML = html;
  if (top && $("#flist")) $("#flist").scrollTop = top;
}
function scanCard(sc) {
  if (!sc.items.length) return `<div class="card empty">Hier sind keine Bilder oder Videos</div>`;
  const radio = (n, v, on, t, h) => `<label class="check"><input type="radio" name="${n}" value="${v}" ${on ? "checked" : ""}> <span>${t}<br><small class="muted">${h}</small></span></label>`;
  return `<div class="card" id="scanbox"><h2>Zuordnung</h2><p class="small muted">${num(sc.items.filter((x) => x.creator_id && !x.listed).length)} von ${num(sc.items.length)} automatisch zugeordnet${sc.items.some((x) => x.listed) ? `, ${num(sc.items.filter((x) => x.listed).length)} schon in der Liste und deshalb ausgelassen` : ""}</p>${sc.items.map((it, i) => `<div class="bc-row"><span class="bc-ico" style="--c:${pickOf(it) ? "var(--ok)" : "var(--warn)"}">${icon("folder")}</span><div class="grow"><b class="ellip">${esc(it.name)}${it.flat && it.name !== "Einzelne Dateien" ? " (einzelne Dateien)" : ""}</b><div class="bc-sub">${plural(it.files, "Datei", "Dateien")}${it.with_id ? `, davon ${num(it.with_id)} mit Kennung` : ""}${it.creator_id && it.why && pickOf(it) === it.creator_id ? ` · erkannt: ${esc(it.why)}` : ""}${it.listed ? ` · <b>${it.listed === "offen" ? "steht schon in der Import-Liste" : "schon importiert, nichts Neues"}</b>` : ""}</div></div>
      ${it.subs > 1 ? `<button type="button" class="btn" data-split="${i}" title="Jeden Unterordner einzeln zuordnen">Aufteilen</button>` : ""}<select data-i="${i}" aria-label="Darsteller" style="max-width:45%"><option value="">Nicht importieren</option>${it.suggest ? `<option value="+" ${pickOf(it) === "+" ? "selected" : ""}>Neu anlegen: ${esc(it.suggest)}</option>` : ""}${S.list.map((c) => `<option value="${c.id}" ${c.id === pickOf(it) ? "selected" : ""}>${esc(nameOf(c))} (${(c.profiles.length ? c.profiles : [c]).map((p) => PLACES[p.site]).join(", ")})</option>`).join("")}</select></div>`).join("")}
    ${sc.upload ? `<p class="small muted">Die Dateien werden geprüft und als „Darstellername - Originalname“ einsortiert. Auf deinem Gerät ändert sich nichts.</p><input type="radio" name="mode" value="sort" checked hidden>` : `<h3>Art des Imports</h3>${radio("mode", "sort", sc.mode !== "adopt", "Prüfen und einsortieren", "Dateien kommen in den Ordner des Darstellers und heißen danach „Darstellername - Originalname“. Was es dort noch nicht gibt und nicht von der Seite stammt, landet in „Andere Quelle“.")}${radio("mode", "adopt", sc.mode === "adopt", "Ordner unverändert übernehmen", "Der Ordner wird zum Ordner des Darstellers. Nichts wird verschoben oder umbenannt.")}`}
    <div class="save-row row"><button class="btn" data-discard>Verwerfen</button>${sc.items.some((x) => !pickOf(x) && x.suggest && !x.listed) ? `<button class="btn" data-newall>${icon("plus")} Unbekannte neu anlegen</button>` : ""}<button class="btn primary" data-start>Weiter</button></div></div>`;
}
const importBusy = (im) => [...S.ov.jobs.running, ...S.ov.jobs.queue].some((j) => j && ["check", "apply", "undo"].includes(j.kind) && byId(j.creator_id) === byId(im.creator_id));
const readyImports = () => (S.imports || []).filter((im) => im.state === "bereit" && byId(im.creator_id) && !importBusy(im) && ((im.counts.neu || 0) + (im.counts.aehnlich || 0) + (im.upload ? im.counts.vorhanden || 0 : 0)));
function importCard(im) {
  const c = byId(im.creator_id), n = im.counts, open = S.impOpen === im.id, ready = ["bereit", "unterbrochen"].includes(im.state), dup = n.vorhanden || 0;
  const cur = importBusy(im);
  return `<div class="card imp"><div class="bc-head">${c ? ava(c) : `<span class="bc-ico lg">${icon("import")}</span>`}<div class="grow"><h2>${c ? esc(nameOf(c)) : "Entfernter Darsteller"}</h2><div class="bc-sub">${im.upload ? "vom eigenen Gerät hochgeladen" : esc(im.source)} · ${IMPSTATE[im.state] || im.state}</div></div>
      <button class="btn" data-files="${im.id}">${open ? "Liste schließen" : "Dateiliste"}</button></div>
    <div class="meta" style="margin-top:10px">${Object.entries(n).map(([k, v]) => `<button class="badge ${IMP[k]?.[1] || ""} ${open && S.impState === k ? "sel" : ""}" data-files="${im.id}" data-state="${k}">${num(v)} ${IMP[k]?.[0] || k}</button>`).join("") || `<span class="small muted">Noch keine Dateien geprüft</span>`}</div>
    ${open ? `<div class="flist" id="flist">${fileRows(im)}</div>` : ""}
    ${ready && !cur && c && im.upload && dup ? `<p class="small muted">Schon Vorhandenes wird nicht noch einmal gespeichert. Auf deinem Gerät bleibt alles, wie es ist.</p>` : ""}
    ${ready && !cur && c && !im.upload ? `<div class="fgrid" style="margin-top:12px"><div class="field"><span>Neue Dateien</span><select id="act-${im.id}"><option value="move" ${(impUi(im.id).action ?? im.action) === "move" ? "selected" : ""}>Verschieben</option><option value="copy" ${(impUi(im.id).action ?? im.action) === "copy" ? "selected" : ""}>Kopieren, Original behalten</option></select></div></div>
      ${dup ? `<label class="check"><input type="checkbox" id="del-${im.id}" ${impUi(im.id).del ?? im.del_dupes ? "checked" : ""}> <span>${plural(dup, "doppelte Datei", "doppelte Dateien")} aus dem Import-Ordner löschen<br><small class="muted">Nur Dateien, die Byte für Byte gleich schon vorhanden sind. Kurz vor dem Löschen wird noch einmal verglichen.</small></span></label>` : ""}` : ""}
    <div class="save-row row">${cur ? `<span class="muted small"><span class="spinner"></span> Auftrag läuft, Fortschritt unter „Downloads“</span>` : `${["fertig", "unterbrochen"].includes(im.state) && ((n["übernommen"] || 0) + (n["gelöscht"] || 0)) ? `<button class="btn" data-undo="${im.id}">${icon("undo")} Rückgängig</button>` : ""}${ready && !(n["übernommen"] || n["gelöscht"]) ? `<button class="btn" data-recheck="${im.id}" ${n.wartet ? "data-rest" : ""}>${n.wartet ? "Weiter prüfen" : "Neu prüfen"}</button>` : ""}<button class="btn" data-forget="${im.id}">Aus der Liste nehmen</button>${ready && c && ((n.neu || 0) + (n.aehnlich || 0) + dup) ? `<button class="btn primary" data-apply="${im.id}">Übernehmen</button>` : ""}`}</div></div>`;
}
function fileRows(im) {
  const rows = S.impFiles || [], edit = ["bereit", "unterbrochen"].includes(im.state), base = (p) => p.split("/").pop();
  return rows.map((f) => `<div class="frow">${["neu", "aehnlich"].includes(f.state) && edit ? `<input type="checkbox" data-take="${f.id}" data-imp="${im.id}" ${f.take ? "checked" : ""} aria-label="Übernehmen">` : `<span></span>`}
    <div><b>${esc(base(f.path))}</b>${f.target ? `<div class="bc-sub">→ ${esc(f.target)}</div>` : f.twin ? `<div class="bc-sub">= ${esc(f.twin)}</div>` : ""}</div><div class="r"><span class="badge ${IMP[f.state]?.[1] || ""}">${IMP[f.state]?.[0] || f.state}</span><div class="bc-sub">${esc(f.message || bytes(f.size))}</div></div></div>`).join("")
    + (rows.length && rows.length % 200 === 0 ? `<button class="btn" data-more="${im.id}">Weitere anzeigen</button>` : rows.length ? "" : `<p class="muted">Keine Einträge</p>`);
}
async function loadFiles(id, state, more) {
  const got = await api(`import/files?id=${id}&state=${encodeURIComponent(state)}&offset=${more ? S.impFiles.length : 0}`);
  S.impFiles = more ? [...S.impFiles, ...got] : got; S.impOpen = id; S.impState = state;
  viewImport($("#tab-import"), true);
}

// ---------------------------------------------------------------- Einstellungen
function viewSettings(el) {
  const s = S.set, m = S.ov.mqtt; if (!s) return;
  const sch = s.schedule, seg = (n, v, opts) => `<select name="${n}">${opts.map(([k, t]) => `<option value="${k}" ${k === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;
  el.innerHTML = `<form id="sf"><div class="set-grid">
    <div class="card"><div class="bc-head"><span class="bc-ico">${icon("user")}</span><div class="grow"><h2>Konten</h2></div></div>
      ${Object.entries(S.ov.accounts).map(([k, a]) => `<div class="bc-row acc"><div class="grow"><b>${a.label}</b><div class="bc-sub">${a.ok ? "Angemeldet als @" + esc(a.username) : a.expired ? "Anmeldung abgelaufen" : "Nicht angemeldet"}</div></div><button type="button" class="btn ${a.ok ? "" : "primary"}" data-login="${k}">${a.ok ? "Neu anmelden" : "Anmelden"}</button><button type="button" class="btn" data-token="${k}">Von Hand</button>${a.ok || a.expired ? `<button type="button" class="btn danger" data-logout="${k}">Abmelden</button>` : ""}</div>`).join("")}</div>
    <div class="card"><div class="bc-head"><span class="bc-ico">${icon("clock")}</span><h2 class="grow">Zeitplan</h2></div>
      <div class="field"><span>Automatisch aktualisieren</span>${seg("mode", sch.mode, [["off", "Aus"], ["daily", "Zu fester Uhrzeit"], ["interval", "Alle paar Stunden"]])}</div>
      <div data-m="daily"><div class="field"><span>Uhrzeit</span><input type="time" name="time" value="${sch.time}" style="border:0;border-radius:16px;background:var(--card2);color:var(--fg);padding:8px 12px;font:inherit"></div>
        <div class="days">${["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"].map((d, i) => `<label><input type="checkbox" class="day" value="${i}" ${sch.days.includes(i) ? "checked" : ""}><span>${d}</span></label>`).join("")}</div></div>
      <div data-m="interval" class="field"><span>Abstand in Stunden</span><input type="number" name="hours" min="1" max="168" value="${sch.hours}"></div>
      <div class="field"><span>Neue Darsteller automatisch laden</span>${seg("auto_new", s.auto_new, [["none", "Nein, ich wähle selbst"], ["abo", "Nur abonnierte"], ["all", "Alle"]])}</div></div>
    <div class="card"><div class="bc-head"><span class="bc-ico">${icon("folder")}</span><h2 class="grow">Speicherort</h2></div>
      <div class="field"><span>Standard-Ordner</span>${pathField("base_folder", s.base_folder)}<small>Gilt für Darsteller ohne eigene Downloads. Je Darsteller lässt sich ein anderer Ordner einstellen.</small></div>
      <div class="field"><span>Vorhandene Sammlung</span><div><button type="button" class="btn" data-restore>${icon("folder")} Sammlung einlesen</button></div><small>Stellt Darsteller und Dateien anhand der Info-Dateien in den Ordnern wieder her, zum Beispiel nach einer Neuinstallation. Es wird nichts verschoben.</small></div>
      <div class="field"><span>Downloads anhalten, wenn weniger frei ist (GB)</span><input type="number" name="min_free_gb" min="0" value="${s.min_free_gb}"></div>
      ${check("folder_suffix", "„_fansly“ an Ordnernamen anhängen", s.folder_suffix, "Ordner von OnlyFans enden immer auf „_onlyfans“.")}${check("separate_timeline", "Beiträge in eigenen Ordner „Timeline“", s.separate_timeline)}${check("separate_messages", "Nachrichten in eigenen Ordner „Messages“", s.separate_messages)}</div>
    <div class="card"><div class="bc-head"><span class="bc-ico">${icon("down")}</span><h2 class="grow">Downloads</h2></div>
      ${check("get_timeline", "Beiträge laden", s.get_timeline)}${check("get_messages", "Medien aus Nachrichten laden", s.get_messages)}${check("get_stories", "Storys laden (OnlyFans)", s.get_stories)}${check("previews", "Vorschaubilder gesperrter Inhalte laden (Fansly)", s.previews)}${check("separate_previews", "Vorschauen in eigenen Ordner", s.separate_previews)}${check("hash_dedupe", "Doppelte Dateien am Inhalt erkennen", s.hash_dedupe, "Bereits vorhandene Bilder und Videos werden nicht ein zweites Mal gespeichert.")}</div>
    <div class="card"><div class="bc-head"><span class="bc-ico">${icon("bell")}</span><div class="grow"><h2>Hinweise und Home Assistant</h2><div class="bc-sub">${m.connected ? "Entitäten sind verbunden" : esc(m.error || "Entitäten nicht verbunden")}</div></div></div>
      ${check("notify_renew", "An laufende bezahlte Abos erinnern", s.notify_renew)}<div class="field"><span>Tage vor dem Abo-Datum</span><input type="number" name="notify_days" min="1" max="30" value="${s.notify_days}"></div>
      ${check("notify_new", "Neue Dateien melden", s.notify_new)}${check("notify_login", "Abgelaufene Anmeldung melden", s.notify_login)}${check("names_in_ha", "Namen der Darsteller in Home Assistant zeigen", s.names_in_ha, "Aus: Meldungen und Entitäten nennen nur Anzahl, Preis und Datum.")}
      <div class="field"><span>Zusätzlich ans Handy</span><input type="text" name="notify_service" value="${esc(s.notify_service)}" placeholder="notify.mobile_app_handy"></div></div>
    <div class="card"><div class="bc-head"><span class="bc-ico">${icon("img")}</span><div class="grow"><h2>Medien-Index und andere Apps</h2><div class="bc-sub">Vorschaubilder, Angaben und die Schnittstelle, z. B. für RAIDPool</div></div></div>
      <div class="row" style="margin-top:12px"><button type="button" class="btn" data-index>${icon("sync")} Ordner abgleichen und Index aktualisieren</button></div>
      <div class="field"><span>Schlüssel für andere Apps (nur Lesezugriff)</span>${s.api_key ? `<div class="pathpick"><input type="password" id="akey" readonly value="${esc(s.api_key)}"><button type="button" class="btn" data-key="show">Zeigen</button></div>` : `<small>Der Zugriff ist ausgeschaltet.</small>`}</div>
      <div class="row"><button type="button" class="btn" data-key="new">${s.api_key ? "Neuen Schlüssel erzeugen" : "Einschalten"}</button>${s.api_key ? `<button type="button" class="btn danger" data-key="off">Ausschalten</button>` : ""}</div></div>
    <div class="card"><div class="bc-head"><span class="bc-ico">${icon("gear")}</span><h2 class="grow">Erweitert</h2></div>
      <div class="field"><span>Fansly-Prüfschlüssel</span><input type="text" name="check_key" value="${esc(s.check_key)}" placeholder="automatisch"><small>Nur ausfüllen, wenn Fansly etwas umgestellt hat und die automatische Erkennung nicht mehr klappt.</small></div><p class="small muted">Version ${esc(S.ov.version)}</p></div>
    </div><div class="save-row"><button class="btn primary">Speichern</button></div></form>`;
  const f = $("#sf", el), sync = () => $$("[data-m]", f).forEach((x) => (x.hidden = x.dataset.m !== f.mode.value));
  f.mode.onchange = sync; sync();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const d = formData(f);
    d.schedule = { mode: d.mode, time: d.time, hours: d.hours, days: $$(".day", f).filter((x) => x.checked).map((x) => +x.value) };
    act("settings/save", d, "Gespeichert");
  };
}

// ---------------------------------------------------------------- Aktionen
async function tokenDialog(site) {
  if (site === "onlyfans") {
    const d = await ask(`<h2>OnlyFans von Hand verbinden</h2><p>Nur nötig, wenn das Anmelde-Fenster nicht klappt. Nimm den Browser, in dem du bei OnlyFans angemeldet bist, und öffne auch diese App darin:</p>
      <p>1. onlyfans.com öffnen und F12 drücken.<br>2. Unter „Anwendung“ (Application) → „Cookies“ stehen <b>auth_id</b> und <b>sess</b>.<br>3. Unter „Local Storage“ steht <b>bcTokenSha</b>.</p>
      ${[["auth_id", "auth_id"], ["sess", "sess"], ["xbc", "bcTokenSha"]].map(([k, v]) => `<div class="field"><span>${v}</span><input type="password" name="${k}" required autocomplete="off"></div>`).join("")}<p class="small muted">Diese Werte sind wie ein Passwort. Sie bleiben auf deinem Home Assistant und gehen nur an OnlyFans.</p>${btns("Prüfen und speichern")}`);
    if (d) act("login/token", { ...d, site, agent: navigator.userAgent }, "Angemeldet");
    return;
  }
  const code = "javascript:(()=>{const s=JSON.parse(localStorage.getItem('session_active_session')||'{}');prompt('Fansly-Token (kopieren)',s.token||'nicht angemeldet')})()";
  const d = await ask(`<h2>Token selbst eintragen</h2><p>Nur nötig, wenn das Anmelde-Fenster nicht klappt. In dem Browser, in dem du bei Fansly angemeldet bist:</p>
    <p>1. Diesen Knopf in die Lesezeichenleiste ziehen: <a class="btn" href="${esc(code)}" onclick="return false">Fansly-Token</a><br>2. fansly.com öffnen und das Lesezeichen anklicken.<br>3. Den angezeigten Text hier einfügen.</p>
    <div class="field"><span>Token</span><input type="password" name="token" required autocomplete="off"></div><p class="small muted">Das Token ist wie ein Passwort. Es bleibt auf deinem Home Assistant und geht nur an Fansly.</p>${btns("Prüfen und speichern")}`);
  if (d) act("login/token", { site, token: d.token, agent: navigator.userAgent }, "Angemeldet");
}
async function scanNow(q) {
  toast("Ordner werden durchsucht …");
  try { S.scan = { upload: q.upload, items: await api("import/scan", q) }; S.list = await api("creators"); } catch (e) { toast(e.message, 7000); }
  viewImport($("#tab-import"), true);
}
const CLICK = {
  login: (v) => window.sdLogin(v, SITES[v]), token: (v) => tokenDialog(v),
  go: (v) => showTab(v), auto: () => act("download/auto", {}, "Aktualisierung gestartet"),
  async restore() {
    const d = await ask(`<h2>Sammlung einlesen</h2><p>Die App sucht in allen Unterordnern nach ihren Info-Dateien und trägt Darsteller, Pseudonyme, Herkunft und ursprüngliche Dateinamen wieder ein. Keine Datei wird verschoben.</p>
      <div class="field"><span>Ordner der Sammlung</span>${pathField("folder", S.set?.base_folder || (await api("settings")).base_folder)}</div>
      <div class="field"><span>Ordner dabei umbenennen in (optional)</span><input type="text" name="rename" autocomplete="off"></div>${btns("Einlesen")}`);
    if (d) act("library/restore", { folder: d.folder, rename: d.rename }, "Sammlung wird eingelesen");
  },
  next: () => { S.allNext = !S.allNext; render(true); },
  cancel: (v) => act("jobs/cancel", v ? { id: +v } : {}, "Abgebrochen"),
  filter: (v) => { S.filter = v; viewCreators($("#tab-creators")); },
  toggle: (v) => act("creators/bulk", { ids: [v], auto: !byId(v).auto }),
  load: (v) => act("download", { ids: [v] }, "Zur Warteschlange hinzugefügt"),
  refresh: () => act("creators/refresh", {}, "Liste wird abgerufen"),
  async add() {
    const d = await ask(`<h2>Darsteller hinzufügen</h2><label class="check"><input type="radio" name="kind" value="own" checked> <span>Eigener Darsteller<br><small class="muted">Auf keiner der Seiten. Ein Profil lässt sich später verknüpfen.</small></span></label><label class="check"><input type="radio" name="kind" value="site"> <span>Profil von Fansly oder OnlyFans<br><small class="muted">Wem du folgst oder wen du abonniert hast, erscheint von selbst in der Liste.</small></span></label>
      <div class="field"><span>Name (bei Profilen auch der Link)</span><input type="text" name="name" required autocomplete="off"></div><div class="field" data-k="own"><span>Weitere Namen (Pseudonyme)</span><input type="text" name="aliases" autocomplete="off" placeholder="mit Komma trennen"></div>
      <div class="field" data-k="site" hidden><span>Seite</span><select name="site">${Object.entries(SITES).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></div>${btns("Hinzufügen")}`,
    (f) => { f.onchange = () => $$("[data-k]", f).forEach((x) => (x.hidden = x.dataset.k !== f.kind.value)); });
    if (d) act(d.kind === "own" ? "creators/new" : "creators/add", { ...d, aliases: d.aliases.split(",") }, "Hinzugefügt");
  },
  async link(v) {
    const other = byId($("#lnk").value), c = byId(v); if (!other) { toast("Bitte zuerst einen Eintrag auswählen"); return; }
    if (await ask(`<h2>Verknüpfen?</h2><p><b>${esc(nameOf(other))}</b> wird mit <b>${esc(nameOf(c))}</b> zusammengeführt. Der Name kommt zu den Pseudonymen, die Dateien ziehen in den Ordner von ${esc(nameOf(c))} um.</p>${btns("Verknüpfen")}`)) act("creator/link", { id: v, other: other.id }, "Verknüpft");
  },
  async unlink(v) { if (await ask(`<h2>Profil lösen?</h2><p>Das Profil wird wieder ein eigener Eintrag. Schon geladene Dateien bleiben beim bisherigen Darsteller; beim nächsten Laden werden sie für das gelöste Profil erneut geladen.</p>${btns("Lösen", "danger solid")}`)) act("creator/unlink", { id: v }, "Gelöst"); },
  async remove(v) { if (await ask(`<h2>Aus der Liste entfernen?</h2><p>Der Eintrag verschwindet aus der App. Ordner und Dateien bleiben unverändert auf der Platte.</p>${btns("Entfernen", "danger solid")}`)) act("creator/delete", { id: v }, "Entfernt"); },
  show: (v) => { window.sdMedia({ person: v }); showTab("media"); },
  index: () => act("index/run", {}, "Abgleich gestartet"),
  async key(v) {
    if (v === "show") { const i = $("#akey"); i.type = i.type === "text" ? "password" : "text"; return; }
    if (S.set.api_key && !(await ask(`<h2>${v === "off" ? "Zugriff ausschalten" : "Neuer Schlüssel"}?</h2><p>Apps mit dem bisherigen Schlüssel haben danach keinen Zugriff mehr.</p>${btns("Fortfahren", "danger solid")}`))) return;
    act("api/key", { on: v !== "off" }, "Gespeichert");
  },
  async bulk() {
    const rows = visible(), d = await ask(`<h2>Automatik einstellen</h2><p>Gilt für die ${plural(rows.length, "gerade angezeigten Darsteller", "gerade angezeigten Darsteller")} (Filter und Suche beachten).</p><label class="check"><input type="radio" name="on" value="1" checked> <span>Automatisch aktualisieren</span></label><label class="check"><input type="radio" name="on" value=""> <span>Nicht automatisch aktualisieren</span></label>${btns("Übernehmen")}`);
    if (d) act("creators/bulk", { ids: rows.map((c) => c.id), auto: !!d.on }, "Übernommen");
  },
  async post() { const d = await ask(`<h2>Einzelnen Beitrag laden</h2><div class="field"><span>Link zum Beitrag (Fansly oder OnlyFans)</span><input type="text" name="post" required autocomplete="off" placeholder="https://fansly.com/post/…"></div>${btns("Laden")}`); if (d) act("download/post", d, "Zur Warteschlange hinzugefügt"); },
  buy: () => act("download/purchases", {}, "Käufe werden geladen"),
  async logout(v) { if (await ask(`<h2>Bei ${SITES[v]} abmelden?</h2><p>Laufende Downloads von dort werden beendet. Dateien und Einstellungen bleiben erhalten.</p>${btns("Abmelden", "danger solid")}`)) act("login/logout", { site: v }, "Abgemeldet"); },
  local: (v) => window.sdPick(v === "dir"),
  async server() { const p = await pickFolder(S.scanPath, true); if (p) { S.scanPath = p[0].slice(0, p[0].lastIndexOf("/")); scanNow({ paths: p }); } },
  async split(v) {
    const it = S.scan.items[v];
    try { const got = await api("import/scan", { path: it.path, how: "split" }); S.scan.items.splice(v, 1, ...got); viewImport($("#tab-import"), true); } catch (e) { toast(e.message); }
  },
  newall: () => { for (const it of S.scan.items) if (!pickOf(it) && it.suggest && !it.listed) it.pick = "+"; viewImport($("#tab-import"), true); },
  picfile: (v, b) => { b.closest("dialog")?.close(); window.sdPortraitFile(v); },
  picmedia: (v, b) => { b.closest("dialog")?.close(); CLICK.show(v); toast("Bild oder Video öffnen und „Als Profilbild“ wählen", 7000); },
  picreset: (v, b) => { b.closest("dialog")?.close(); act("creator/portrait", { id: v }, "Profilbild zurückgesetzt"); },
  async claim(v, b) { b.disabled = true; b.closest("dialog")?.close(); try { const r = await api("creator/claim", { id: v }); toast(plural(r.count, "Datei", "Dateien") + " eingeordnet"); } catch (e) { toast(e.message, 7000); } refresh(true); },
  done: () => { S.doneOpen = !S.doneOpen; viewImport($("#tab-import"), true); },
  resume: (v) => scanNow({ upload: v }),
  async dropup(v) { if (await ask(`<h2>Hochgeladene Kopien löschen?</h2><p>Gelöscht wird nur, was auf dem Server auf die Zuordnung wartet. Auf deinem Gerät bleibt alles, wie es ist.</p>${btns("Löschen", "danger solid")}`)) act("upload/cancel", { id: v }, "Gelöscht"); },
  async applyall() {
    try { for (const im of readyImports()) await api("import/apply", { id: im.id, del_dupes: false, action: $("#act-" + im.id)?.value || "move" }); toast("Importe gestartet"); } catch (e) { toast(e.message, 7000); }
    refresh(true);
  },
  async discard() { const up = S.scan.upload; S.scan = null; viewImport($("#tab-import"), true); if (up) api("upload/cancel", { id: up }).catch(() => {}); },
  async start() {
    const mode = $('#scanbox [name="mode"]:checked').value;
    const items = $$("#scanbox select[data-i]").filter((x) => x.value).map((x) => { const it = S.scan.items[x.dataset.i]; return { path: it.path, flat: it.flat, ...(x.value === "+" ? { new: it.suggest } : { creator_id: x.value }) }; });
    if (!items.length) { toast("Bitte mindestens einen Ordner zuordnen"); return; }
    const r = await act("import/start", { items, mode, action: "move", upload: S.scan.upload }, mode === "sort" ? "Prüfung gestartet" : "Ordner wird übernommen");
    if (r) { if (r.listed) toast(`${plural(r.listed, "Ordner stand", "Ordner standen")} schon in der Liste`, 6000); S.scan = null; saveScan(); refresh(true); }
  },
  files: (v, b) => { const st = b.dataset.state || ""; if (S.impOpen === +v && (!b.dataset.state || S.impState === st)) { S.impOpen = null; viewImport($("#tab-import"), true); } else loadFiles(+v, st); },
  more: (v) => loadFiles(+v, S.impState, true),
  async apply(v) {
    const del = !!$("#del-" + v)?.checked, action = $("#act-" + v)?.value || "move";
    if (del && !(await ask(`<h2>Doppelte löschen?</h2><p>Die doppelten Dateien werden im Import-Ordner gelöscht. Mit „Rückgängig“ stellt die App sie aus der vorhandenen Datei wieder her.</p>${btns("Übernehmen und löschen", "danger solid")}`))) return;
    act("import/apply", { id: +v, del_dupes: del, action }, "Import gestartet");
  },
  async undo(v) { if (await ask(`<h2>Import zurücknehmen?</h2><p>Die Dateien gehen mit ihrem alten Namen an den alten Ort zurück, gelöschte Doppelte werden wiederhergestellt.</p>${btns("Zurücknehmen")}`)) act("import/undo", { id: +v }, "Import wird zurückgenommen"); },
  recheck: (v, b) => act("import/check", { id: +v, resume: b.dataset.rest !== undefined }, "Prüfung gestartet"),
  async forget(v) { if (await ask(`<h2>Import aus der Liste nehmen?</h2><p>Dateien bleiben unverändert. „Rückgängig“ geht für diesen Import danach nicht mehr.</p>${btns("Entfernen")}`)) act("import/delete", { id: +v }, "Entfernt"); },
};
document.addEventListener("click", (e) => {
  for (const [k, fn] of Object.entries(CLICK)) {
    const b = e.target.closest(`[data-${k}]`);
    if (b && !b.disabled) { e.preventDefault(); fn(b.dataset[k], b); return; }
  }
  const c = e.target.closest("[data-c]"); if (c && !e.target.closest("button")) editCreator(c.dataset.c);
});
document.addEventListener("change", (e) => {
  const x = e.target, id = x.id || "";
  if (S.scan && x.closest?.("#scanbox")) {
    if (x.dataset.i) { S.scan.items[x.dataset.i].pick = x.value; x.closest(".bc-row").querySelector(".bc-ico").style.setProperty("--c", x.value ? "var(--ok)" : "var(--warn)"); }
    else if (x.name === "mode") S.scan.mode = x.value;
    saveScan();
  }
  if (id.startsWith("act-")) impUi(id.slice(4)).action = x.value;
  if (id.startsWith("del-")) impUi(id.slice(4)).del = x.checked;
});
document.addEventListener("change", (e) => { const t = e.target.closest?.("[data-take]"); if (t) { const f = (S.impFiles || []).find((y) => y.id === +t.dataset.take); if (f) f.take = t.checked; } if (t) api("import/take", { id: +t.dataset.imp, file: +t.dataset.take, take: t.checked }).catch((x) => toast(x.message)); });
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches?.("[data-c]")) editCreator(e.target.dataset.c); });

$("#brand-logo").innerHTML = icon("down");
showTab($("#tab-" + location.hash.slice(1)) && location.hash ? location.hash.slice(1) : "overview");
(async function loop() { for (;;) { await new Promise((r) => setTimeout(r, S.ov?.jobs.running.length ? 2000 : 8000)); if (!document.hidden) await refresh(); } })();
