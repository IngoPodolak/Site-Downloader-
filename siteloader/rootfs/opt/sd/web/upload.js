"use strict";
// Import vom eigenen Gerät: Ordner und Dateien sammeln (Ziehen oder Auswählen) und stückweise hochladen
(() => {
  const OK = /\.(jpe?g|png|gif|webp|heic|avif|bmp|mp4|mov|m4v|webm|mkv|ts|mp3|m4a|aac|wav|ogg)$/i, PART = 8 * 1024 * 1024;
  const files = new Map();           // Pfad → File
  let skipped = 0, up = null, twice = 0, names = {};
  const total = () => { let n = 0; for (const f of files.values()) n += f.size; return n; };
  const folders = () => new Set([...files.keys()].filter((p) => p.includes("/")).map((p) => p.split("/")[0]));
  const redraw = () => { const b = $("#upbox"); if (b) b.innerHTML = window.sdUploadCard(); };

  window.sdUploadCard = () => {
    if (up) {
      const pct = up.total ? Math.round((100 * up.done) / up.total) : 100;
      return `<div class="card job-now"><div class="bc-head"><span class="bc-ico lg">${icon("up")}</span><div class="grow"><h2>${num(pct)} % hochgeladen</h2><div class="bc-sub">${bytes(up.done)} von ${bytes(up.total)} · ${num(up.n)} von ${plural(files.size, "Datei", "Dateien")}. Bitte dieses Fenster offen lassen.</div></div><button class="btn" data-upstop>${icon("stop")} Abbrechen</button></div><div class="bc-bar" style="margin-top:14px"><i style="width:${pct}%"></i></div></div>`;
    }
    if (!files.size) return "";
    const dirs = [...folders()], loose = [...files.keys()].filter((p) => !p.includes("/")).length;
    return `<div class="card"><div class="bc-head"><span class="bc-ico lg">${icon("folder")}</span><div class="grow"><h2>${dirs.length ? plural(dirs.length, "Ordner", "Ordner") : plural(files.size, "Datei", "Dateien")} ausgewählt</h2><div class="bc-sub">${plural(files.size, "Datei", "Dateien")}, ${bytes(total())}${skipped ? `. ${skipped === 1 ? "1 andere Datei wird" : num(skipped) + " andere Dateien werden"} ausgelassen` : ""}</div></div></div>
      <div class="meta chips">${dirs.slice(0, 60).map((d) => `<button class="badge" data-updrop="${esc(d)}" title="Entfernen">${esc(d)} ×</button>`).join("")}${loose && dirs.length ? `<span class="badge">${plural(loose, "einzelne Datei", "einzelne Dateien")}</span>` : ""}</div>
      <p class="small muted">Du kannst weitere Ordner dazuziehen oder auswählen.</p>
      <div class="save-row row"><button class="btn" data-upclear>Leeren</button><button class="btn primary" data-upgo>${icon("up")} Hochladen und prüfen</button></div></div>`;
  };

  function add(path, file) {
    path = path.replace(/^\/+/, "");
    if (path.split("/").some((p) => p.startsWith(".")) || !OK.test(path)) { skipped++; return; }
    // Gleicher Ordner noch einmal: nicht doppelt aufnehmen. Anderer Ordner mit gleichem Namen: getrennt halten
    const same = (p) => files.has(p) && files.get(p).size === file.size && files.get(p).lastModified === file.lastModified;
    const cut = path.indexOf("/"), top = cut < 0 ? "" : path.slice(0, cut), rest = path.slice(cut + 1), dot = rest.lastIndexOf(".");
    const nth = (n) => (n < 2 ? path : top ? `${top} (${n})/${rest}` : `${rest.slice(0, dot)} (${n})${rest.slice(dot)}`);
    for (let n = 1; ; n++) if (same(nth(n))) { twice++; return; } else if (!files.has(nth(n))) break;
    let n = top ? names[top] || 1 : 1;
    while (files.has(nth(n))) n++;
    if (top) names[top] = n;
    files.set(nth(n), file);
  }
  const begin = () => { twice = 0; names = {}; };
  const told = () => { if (twice) toast(`${plural(twice, "Datei war", "Dateien waren")} schon ausgewählt und ${twice === 1 ? "wird" : "werden"} nicht doppelt aufgenommen`, 6000); };
  function ready() { if (up) { toast("Es läuft schon ein Upload"); return false; } return true; }

  // ---- Auswählen
  window.sdPick = (dir) => {
    if (!ready()) return;
    const inp = document.createElement("input"); inp.type = "file"; inp.multiple = true; if (dir) inp.webkitdirectory = true; else inp.accept = "image/*,video/*,audio/*,.mkv,.heic";
    inp.onchange = () => { begin(); for (const f of inp.files) add(f.webkitRelativePath || f.name, f); redraw(); told(); if (!files.size) toast("Keine Bilder oder Videos gefunden"); };
    inp.click();
  };

  // ---- Ziehen und Ablegen
  let depth = 0;
  const hot = (on) => { window.sdHot = on; $("#drop")?.classList.toggle("hot", on); };
  const isFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  addEventListener("dragenter", (e) => { if (isFiles(e)) { e.preventDefault(); depth++; if (S.tab !== "import") showTab("import"); hot(true); } });
  addEventListener("dragleave", () => { depth = Math.max(0, depth - 1); if (!depth) hot(false); });
  addEventListener("dragover", (e) => { if (isFiles(e)) { e.preventDefault(); hot(true); } });
  addEventListener("drop", async (e) => {
    if (!isFiles(e)) return;
    e.preventDefault(); depth = 0; hot(false);
    if (!ready()) return;
    // Einträge sofort holen: nach dem ersten „await“ sind sie nicht mehr verfügbar
    const list = [...e.dataTransfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean), plain = [...e.dataTransfer.files];
    toast("Ordner werden gelesen …"); begin();
    try { if (list.length) for (const x of list) await walk(x); else plain.forEach((f) => add(f.name, f)); } catch (err) { toast("Ein Ordner ließ sich nicht lesen: " + err.message, 7000); }
    redraw(); told(); if (!files.size) toast("Keine Bilder oder Videos gefunden");
  });
  async function walk(x) {
    if (x.isFile) { if (OK.test(x.name)) add(x.fullPath, await new Promise((ok, no) => x.file(ok, no))); else skipped++; return; }
    const rd = x.createReader();
    for (;;) {                       // liefert höchstens 100 Einträge je Aufruf
      const part = await new Promise((ok, no) => rd.readEntries(ok, no));
      if (!part.length) return;
      for (const y of part) await walk(y);
    }
  }

  // ---- Hochladen
  async function send(id, path, file, my) {
    let off = 0;
    do {
      const blob = file.slice(off, off + PART);
      for (let n = 0; ; n++) {
        if (my.stop) throw new Error("stop");
        try {
          const q = new URLSearchParams({ path, offset: off, size: file.size, mtime: Math.floor(file.lastModified / 1000) });
          const r = await fetch(`upload/${id}?${q}`, { method: "POST", headers: { "X-SD": "1", "Content-Type": "application/octet-stream" }, body: blob, signal: my.ctl.signal });
          if (r.ok) break;
          const msg = (await r.json().catch(() => ({}))).error || "Fehler " + r.status;
          if (r.status < 500 || n >= 5) throw Object.assign(new Error(msg), { final: true });
        } catch (e) { if (my.stop || e.final || n >= 5) throw e; }
        await new Promise((ok) => setTimeout(ok, 1000 * 2 ** n));      // kurze Aussetzer im WLAN überbrücken
      }
      off += blob.size; my.done += blob.size; tick();
    } while (off < file.size);
    my.n++;
  }
  let last = 0;
  const tick = () => { if (Date.now() - last > 300) { last = Date.now(); redraw(); } };
  async function go() {
    if (!files.size || !ready()) return;
    if (S.scan && !(await ask(`<h2>Zuordnung verwerfen?</h2><p>Es wartet noch eine Zuordnung. Sie wird durch den neuen Upload ersetzt.</p>${btns("Ersetzen")}`))) return;
    if (S.scan) await CLICK.discard();
    const my = up = { total: total(), done: 0, n: 0, stop: false, ctl: new AbortController() }; redraw();
    let id = null;
    try {
      id = (await api("upload/start", { total: my.total })).id;
      const todo = [...files], bad = [];
      await Promise.all([1, 2, 3].map(async () => {
        for (let x; (x = todo.shift()); ) {
          const before = my.done;
          try { await send(id, x[0], x[1], my); } catch (e) { if (my.stop) throw e; my.done = Math.max(before, my.done); bad.push(`${x[0]}: ${e.message}`); if (bad.length > 20) { my.stop = true; my.ctl.abort(); throw new Error("Zu viele Fehler: " + e.message); } }
        }
      }));
      up = null; files.clear(); skipped = 0; redraw();
      if (bad.length) await ask(`<h2>${plural(bad.length, "Datei wurde", "Dateien wurden")} nicht hochgeladen</h2><p class="small">${bad.map(esc).join("<br>")}</p><div class="actions"><button class="btn primary" value="ok">Mit den übrigen weiter</button></div>`);
      await scanNow({ upload: id });
    } catch (e) {
      const own = e.message === "stop" || e.name === "AbortError";
      up = null; redraw(); toast(own ? "Upload abgebrochen" : e.message, 7000);
      if (id) api("upload/cancel", { id }).catch(() => {});
    }
  }
  addEventListener("beforeunload", (e) => { if (up) e.preventDefault(); });
  document.addEventListener("click", (e) => {
    const t = (n) => e.target.closest(`[data-${n}]`);
    if (t("upgo")) go();
    else if (t("upstop") && up) { up.stop = true; up.ctl.abort(); }
    else if (t("upclear")) { files.clear(); skipped = 0; redraw(); }
    else if (t("updrop")) { const d = t("updrop").dataset.updrop + "/"; for (const p of [...files.keys()]) if (p.startsWith(d)) files.delete(p); redraw(); }
  });
})();
