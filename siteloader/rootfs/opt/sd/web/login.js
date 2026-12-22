"use strict";
// Anmelde-Fenster: zeigt den eingebauten Browser und gibt Maus und Tastatur weiter
(() => {
  const d = $("#login"), img = $("#lg-img"), view = $("#lg-view"), keys = $("#lg-keys"), wait = $("#lg-wait");
  const SPECIAL = ["Enter", "Backspace", "Tab", "Delete", "ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown", "Home", "End"];
  let ws = null, size = null, down = false, last = 0;
  const send = (m) => { if (ws?.readyState === 1) ws.send(JSON.stringify(m)); };
  const note = (t, spin) => { wait.hidden = false; wait.innerHTML = (spin ? `<span class="spinner"></span> ` : "") + `<span>${esc(t)}</span>`; };

  window.sdLogin = async (site, name) => {
    $("#lg-title").textContent = `Bei ${name} anmelden`;
    size = [Math.round(Math.min(1000, innerWidth - 40)), Math.round(Math.max(400, Math.min(760, innerHeight - 170)))];
    view.style.width = size[0] + "px"; view.style.height = size[1] + "px";
    img.removeAttribute("src"); note("Browser startet …", true); d.showModal();
    try {
      const { id } = await api("login/start", { site });
      const u = new URL(`login/${id}?w=${size[0]}&h=${size[1]}`, location.href); u.protocol = u.protocol.replace("http", "ws"); u.hash = "";
      const sock = ws = new WebSocket(u); ws.binaryType = "blob";
      let ended = false;
      sock.onmessage = (e) => {
        if (typeof e.data !== "string") { const old = img.src; img.src = URL.createObjectURL(e.data); if (old) setTimeout(() => URL.revokeObjectURL(old), 500); wait.hidden = true; return; }
        const m = JSON.parse(e.data); ended = true;
        if (m.done) { d.close(); toast(`Bei ${name} angemeldet als @${m.username}`); setTimeout(() => refresh(true), 600); setTimeout(() => refresh(true), 5000); } else note(m.error);
      };
      sock.onclose = () => { if (!ended && d.open && ws === sock) note("Verbindung zum Browser beendet"); };
    } catch (e) { note(e.message); }
  };
  d.addEventListener("close", () => { const s = ws; ws = null; s?.close(); });
  $("#lg-close").onclick = () => d.close();
  $("#lg-reload").onclick = () => send({ t: "reload" });

  const pos = (e) => { const r = view.getBoundingClientRect(); return { x: (e.clientX - r.left) * size[0] / r.width, y: (e.clientY - r.top) * size[1] / r.height }; };
  let touch = null;
  view.addEventListener("pointerdown", (e) => {
    e.preventDefault(); keys.focus({ preventScroll: true }); view.setPointerCapture(e.pointerId);
    if (e.pointerType === "touch") { touch = { ...pos(e), moved: false }; return; }
    down = true; send({ t: "down", ...pos(e) });
  });
  view.addEventListener("pointermove", (e) => {
    if (Date.now() - last < 30) return; last = Date.now();
    const p = pos(e);
    if (touch) {                    // Wischen = Scrollen
      const dy = touch.y - p.y; if (Math.abs(dy) > 6 || touch.moved) { touch.moved = true; send({ t: "wheel", ...p, d: dy }); touch.y = p.y; }
      return;
    }
    send({ t: "move", ...p, b: down });
  });
  view.addEventListener("pointerup", (e) => {
    const p = pos(e);
    if (touch) { if (!touch.moved) { send({ t: "move", ...p }); send({ t: "down", ...p }); send({ t: "up", ...p }); } touch = null; return; }
    if (down) { down = false; send({ t: "up", ...p }); }
  });
  view.addEventListener("pointercancel", () => { touch = null; down = false; });
  view.addEventListener("wheel", (e) => { e.preventDefault(); send({ t: "wheel", ...pos(e), d: e.deltaY }); }, { passive: false });
  keys.addEventListener("keydown", (e) => {
    if (SPECIAL.includes(e.key) && !e.ctrlKey && !e.metaKey) { e.preventDefault(); send({ t: "key", v: e.key, shift: e.shiftKey }); }
  });
  // Buchstaben, Einfügen und Handy-Tastatur kommen als Text an
  keys.addEventListener("input", (e) => { if (e.isComposing) return; if (keys.value) send({ t: "text", v: keys.value }); keys.value = ""; });
  keys.addEventListener("compositionend", () => { if (keys.value) send({ t: "text", v: keys.value }); keys.value = ""; });
})();
