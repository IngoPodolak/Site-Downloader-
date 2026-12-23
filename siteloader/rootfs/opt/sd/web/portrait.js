// Profilbild wählen: Ausschnitt verschieben und zoomen, das fertige Quadrat geht an die App
(() => {
  const SIZE = 400;
  window.sdPortrait = (person, src) => new Promise((res) => {
    const w = src.naturalWidth || src.videoWidth || src.width, h = src.naturalHeight || src.videoHeight || src.height;
    if (!w || !h) { toast("Das Bild ist noch nicht geladen"); return res(false); }
    // Bei Videos das gerade sichtbare Bild festhalten
    let pic = src;
    if (src.tagName === "VIDEO") { src.pause(); pic = document.createElement("canvas"); pic.width = w; pic.height = h; pic.getContext("2d").drawImage(src, 0, 0); }
    const d = document.createElement("dialog"), min = SIZE / Math.min(w, h);
    let zoom = 1, x = (SIZE - w * min) / 2, y = h > w ? (SIZE - h * min) * 0.25 : 0;      // Gesichter sind meist oben
    d.innerHTML = `<form method="dialog"><h2>Profilbild</h2><p class="small muted">Bild mit Finger oder Maus verschieben, mit dem Regler vergrößern.</p>
      <canvas class="crop" width="${SIZE}" height="${SIZE}"></canvas><input type="range" min="1" max="5" step="0.01" value="1" aria-label="Vergrößern">
      <div class="actions"><button class="btn" value="">Abbrechen</button><button class="btn primary" value="ok">Übernehmen</button></div></form>`;
    document.body.append(d);
    const c = d.querySelector("canvas"), g = c.getContext("2d"), r = d.querySelector("input");
    const draw = () => {
      const s = min * zoom; x = Math.min(0, Math.max(SIZE - w * s, x)); y = Math.min(0, Math.max(SIZE - h * s, y));
      g.clearRect(0, 0, SIZE, SIZE); g.drawImage(pic, x, y, w * s, h * s);
    };
    const setZoom = (z) => { z = Math.min(5, Math.max(1, z)); const f = z / zoom, m = SIZE / 2; x = m - (m - x) * f; y = m - (m - y) * f; zoom = z; r.value = z; draw(); };
    r.oninput = () => setZoom(+r.value);
    c.onwheel = (e) => { e.preventDefault(); setZoom(zoom * (e.deltaY < 0 ? 1.1 : 0.9)); };
    let from = null;
    c.onpointerdown = (e) => { c.setPointerCapture(e.pointerId); from = [e.clientX, e.clientY]; };
    c.onpointermove = (e) => { if (!from) return; const k = SIZE / c.clientWidth; x += (e.clientX - from[0]) * k; y += (e.clientY - from[1]) * k; from = [e.clientX, e.clientY]; draw(); };
    c.onpointerup = c.onpointercancel = () => { from = null; };
    draw();
    d.onclose = async () => {
      d.remove(); if (d.returnValue !== "ok") return res(false);
      try {
        const body = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.92));
        const a = await fetch("portrait/" + encodeURIComponent(person), { method: "POST", headers: { "X-SD": "1" }, body });
        if (!a.ok) throw new Error((await a.json().catch(() => ({}))).error || "Das Bild wurde nicht gespeichert");
        toast("Profilbild geändert"); refresh(true); res(true);
      } catch (e) { toast(e.message, 7000); res(false); }
    };
    d.showModal();
  });
  window.sdPortraitFile = (person) => {
    const inp = document.createElement("input"); inp.type = "file"; inp.accept = "image/*";
    inp.onchange = () => {
      const f = inp.files[0]; if (!f) return;
      const img = new Image(), url = URL.createObjectURL(f);
      img.onload = () => window.sdPortrait(person, img).then(() => URL.revokeObjectURL(url));
      img.onerror = () => { URL.revokeObjectURL(url); toast("Dieses Bildformat kann der Browser nicht öffnen", 6000); };
      img.src = url;
    };
    inp.click();
  };
})();
