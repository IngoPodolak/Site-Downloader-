"""Eingebauter Browser für die Anmeldung.

Ein normales Chromium zeigt die echte Seite des Anbieters; Bild und Eingaben laufen in das Popup der Weboberfläche.
Nach der Anmeldung wird nur die Sitzung (Token bzw. Anmelde-Cookie) übernommen. Benutzername und Passwort
gehen direkt an den Anbieter und werden von der App weder gelesen noch gespeichert.
"""
import asyncio
import base64
import json
import logging
import os
import pwd
import re
import shutil
import signal

import aiohttp

from . import config

log = logging.getLogger("sd.browser")
KEYS = {"Enter": 13, "Backspace": 8, "Tab": 9, "Delete": 46, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39,
        "ArrowDown": 40, "Home": 36, "End": 35, "Escape": 27}


class Browser:
    def __init__(self, on_token):
        self.on_token = on_token
        self.site = None                # Seite, um die es gerade geht
        self.lock = asyncio.Lock()
        self.procs = []
        self.http = self.ws = None
        self.pages = []                 # offene Fenster [(target, session, url)], das letzte ist sichtbar
        self.waiting = {}
        self.seq = 0
        self.frame = None               # Rückruf für Bilder
        self.size = (1000, 720)
        self.tasks = set()

    @property
    def running(self):
        return self.ws is not None and not self.ws.closed

    def bg(self, coro):
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    # ------------------------------------------------------------ Start und Ende
    async def start(self, site, frame=None, size=None):
        await self.stop()
        self.site = site
        self.frame, self.size = frame, size or self.size
        profile = config.DATA_DIR + "/browser"
        os.makedirs(profile, exist_ok=True)
        for name in ("DevToolsActivePort", "SingletonLock", "SingletonCookie", "SingletonSocket"):
            try:
                os.unlink(os.path.join(profile, name))
            except FileNotFoundError:
                pass
        user = {}
        if os.geteuid() == 0 and not config.DEV:
            who = pwd.getpwnam("sdbrowser")
            os.chown(profile, who.pw_uid, who.pw_gid)
            for base, dirs, files in os.walk(profile):
                for n in dirs + files:
                    try:
                        os.lchown(os.path.join(base, n), who.pw_uid, who.pw_gid)
                    except FileNotFoundError:
                        pass
            user = {"user": "sdbrowser", "group": "sdbrowser", "extra_groups": []}
        env = {"PATH": os.environ["PATH"], "HOME": profile, "DISPLAY": ":77", "TZ": os.environ.get("TZ", ""),
               "LANG": "de_DE.UTF-8"}
        exe = os.environ.get("SD_CHROMIUM") or shutil.which("chromium") or shutil.which("chromium-browser")
        if not exe or not shutil.which("Xvfb"):
            raise RuntimeError("Der eingebaute Browser fehlt")
        quiet = {"stdout": asyncio.subprocess.DEVNULL, "stderr": asyncio.subprocess.DEVNULL, "start_new_session": True}
        self.procs.append(await asyncio.create_subprocess_exec(
            "Xvfb", ":77", "-screen", "0", "1400x1000x24", "-nolisten", "tcp", **quiet))
        await asyncio.sleep(0.5)
        self.procs.append(await asyncio.create_subprocess_exec(
            exe, f"--user-data-dir={profile}", "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1",
            "--no-sandbox", "--disable-dev-shm-usage", "--no-first-run", "--no-default-browser-check",
            "--disable-sync", "--password-store=basic", "--disable-features=Translate", "--disable-gpu",
            "--mute-audio", "--lang=de", "--window-position=0,0", "--window-size=1400,1000", "about:blank",
            env=env, **user, **quiet))
        port_file = os.path.join(profile, "DevToolsActivePort")
        for _ in range(120):
            if os.path.exists(port_file):
                lines = open(port_file, encoding="utf-8").read().splitlines()
                if len(lines) > 1:
                    break
            await asyncio.sleep(0.25)
        else:
            await self.stop()
            raise RuntimeError("Der eingebaute Browser startet nicht")
        self.http = aiohttp.ClientSession()
        self.ws = await self.http.ws_connect(f"ws://127.0.0.1:{lines[0]}{lines[1]}", max_msg_size=0)
        self.bg(self.reader(self.ws))
        await self.cmd("Target.setDiscoverTargets", {"discover": True})
        for _ in range(40):
            if self.pages:
                break
            await asyncio.sleep(0.1)
        await self.cmd("Page.navigate", {"url": self.site.home + "/"}, page=True)

    async def stop(self):
        ws, http, procs = self.ws, self.http, self.procs
        self.ws = self.http = self.frame = None
        self.procs, self.pages = [], []
        if ws and not ws.closed:
            try:                                    # sauber beenden, damit das Profil gespeichert wird
                await ws.send_json({"id": 0, "method": "Browser.close"})
                await asyncio.wait_for(procs[-1].wait(), 5)
            except (asyncio.TimeoutError, ConnectionError, RuntimeError):
                pass
        if http:
            await http.close()
        for fut in self.waiting.values():
            if not fut.done():
                fut.cancel()
        self.waiting = {}
        for p in reversed(procs):
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await p.wait()

    # ------------------------------------------------------------ DevTools-Protokoll
    async def cmd(self, method, params=None, page=False, session=None):
        if not self.running:
            raise RuntimeError("Browser läuft nicht")
        self.seq += 1
        msg = {"id": self.seq, "method": method, "params": params or {}}
        if page:
            if not self.pages:
                raise RuntimeError("Kein Fenster offen")
            session = self.pages[-1][1]
        if session:
            msg["sessionId"] = session
        fut = self.waiting[self.seq] = asyncio.get_running_loop().create_future()
        await self.ws.send_json(msg)
        try:
            return await asyncio.wait_for(fut, 20)
        finally:
            self.waiting.pop(msg["id"], None)

    async def reader(self, ws):
        async for raw in ws:
            if raw.type != aiohttp.WSMsgType.TEXT:
                break
            m = json.loads(raw.data)
            if "id" in m:
                fut = self.waiting.get(m["id"])
                if fut and not fut.done():
                    if "error" in m:
                        fut.set_exception(RuntimeError(m["error"].get("message", "Browserfehler")))
                    else:
                        fut.set_result(m.get("result") or {})
                continue
            p, method = m.get("params") or {}, m.get("method")
            if method == "Target.targetCreated" and p["targetInfo"]["type"] == "page":
                self.bg(self.attach(p["targetInfo"]["targetId"]))
            elif method == "Target.targetDestroyed":
                gone = p["targetId"]
                if any(x[0] == gone for x in self.pages):
                    self.pages = [x for x in self.pages if x[0] != gone]
                    if self.pages:
                        self.bg(self.show(self.pages[-1][1]))
            elif method == "Page.screencastFrame":
                self.bg(self.ack(m.get("sessionId"), p["sessionId"]))
                if self.frame and self.pages and self.pages[-1][1] == m.get("sessionId"):
                    self.bg(self.frame(base64.b64decode(p["data"])))

    async def ack(self, session, no):
        try:
            await self.cmd("Page.screencastFrameAck", {"sessionId": no}, session=session)
        except (RuntimeError, asyncio.TimeoutError, asyncio.CancelledError):
            pass

    async def attach(self, target):
        try:
            res = await self.cmd("Target.attachToTarget", {"targetId": target, "flatten": True})
            await self.cmd("Page.enable", session=res["sessionId"])
            self.pages.append((target, res["sessionId"]))
            await self.show(res["sessionId"])
        except (RuntimeError, asyncio.TimeoutError) as err:
            log.debug("Fenster: %s", err)

    async def show(self, session):
        w, h = self.size
        try:
            await self.cmd("Target.activateTarget", {"targetId": next(x[0] for x in self.pages if x[1] == session)})
            await self.cmd("Emulation.setDeviceMetricsOverride",
                           {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False}, session=session)
            if self.frame:
                await self.cmd("Page.startScreencast", {"format": "jpeg", "quality": 75, "maxWidth": w, "maxHeight": h},
                               session=session)
        except (RuntimeError, asyncio.TimeoutError, StopIteration) as err:
            log.debug("Anzeige: %s", err)

    # ------------------------------------------------------------ Eingaben aus dem Popup
    async def input(self, m):
        t = m.get("t")
        if t in ("down", "up", "move"):
            await self.cmd("Input.dispatchMouseEvent", {
                "type": {"down": "mousePressed", "up": "mouseReleased", "move": "mouseMoved"}[t],
                "x": float(m["x"]), "y": float(m["y"]), "button": "left" if t != "move" or m.get("b") else "none",
                "buttons": 1 if t == "down" or m.get("b") else 0, "clickCount": 0 if t == "move" else 1}, page=True)
        elif t == "wheel":
            await self.cmd("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": float(m["x"]), "y": float(m["y"]),
                                                        "deltaX": 0, "deltaY": float(m["d"])}, page=True)
        elif t == "text":
            await self.cmd("Input.insertText", {"text": str(m["v"])[:2000]}, page=True)
        elif t == "key" and m.get("v") in KEYS:
            k = {"key": m["v"], "code": m["v"], "windowsVirtualKeyCode": KEYS[m["v"]],
                 "modifiers": 8 if m.get("shift") else 0}
            if m["v"] == "Enter":
                k["text"] = "\r"
            await self.cmd("Input.dispatchKeyEvent", {"type": "keyDown", **k}, page=True)
            k.pop("text", None)
            await self.cmd("Input.dispatchKeyEvent", {"type": "keyUp", **k}, page=True)
        elif t == "reload":
            await self.cmd("Page.navigate", {"url": self.site.home + "/"}, page=True)

    # ------------------------------------------------------------ Token übernehmen
    async def read_token(self):
        """Anmeldung nur von der Seite des Anbieters selbst lesen."""
        for _, session in list(self.pages):
            try:
                tree = await self.cmd("Page.getFrameTree", session=session)
                url = tree["frameTree"]["frame"]["url"]
                if not re.match(re.escape(self.site.home) + r"(/|$)", url):
                    continue
                cred = await self.site.read_login(self, session)
                if cred:
                    res = await self.cmd("Runtime.evaluate", {"expression": "navigator.userAgent",
                                                              "returnByValue": True}, session=session)
                    return cred, res["result"]["value"]
            except (RuntimeError, asyncio.TimeoutError, KeyError, ValueError, AttributeError):
                continue
        return None

    async def watch(self, old=None, seconds=900):
        """Warten, bis eine (neue) Anmeldung vorliegt."""
        tried = 0
        for n in range(seconds):
            if not self.running:
                return False
            found = await self.read_token()
            # Dieselbe Sitzung später erneut prüfen: Bei Zwei-Faktor-Anmeldung wird sie erst danach gültig
            if found and found[0] != old and (tried == 0 or n - tried >= 8):
                tried = n or 1
                if await self.on_token(self.site, *found):
                    return True
            await asyncio.sleep(1)
        return False

    async def silent(self, site, old):
        """Mit dem gespeicherten Browser-Profil ohne Anzeige eine frische Anmeldung holen."""
        if self.lock.locked() or not os.path.isdir(config.DATA_DIR + "/browser"):
            return False
        async with self.lock:
            try:
                await self.start(site)
                return await self.watch(old, 25)
            except (RuntimeError, OSError, aiohttp.ClientError, asyncio.TimeoutError) as err:
                log.info("Automatische Neuanmeldung: %s", err)
                return False
            finally:
                await self.stop()

    async def sign_out(self, site):
        """Nur die Daten einer Seite aus dem Browser-Profil löschen."""
        async with self.lock:
            try:
                await self.start(site)
                await self.cmd("Storage.clearDataForOrigin", {"origin": site.home, "storageTypes": "all"}, page=True)
                for c in (await self.cmd("Network.getCookies", {"urls": [site.home + "/"]}, page=True))["cookies"]:
                    await self.cmd("Network.deleteCookies", {"name": c["name"], "domain": c["domain"], "path": c["path"]},
                                   page=True)
            finally:
                await self.stop()

    def forget(self):
        shutil.rmtree(config.DATA_DIR + "/browser", ignore_errors=True)
