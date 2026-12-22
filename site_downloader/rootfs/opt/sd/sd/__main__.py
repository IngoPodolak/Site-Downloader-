"""Site Downloader – Einstiegspunkt: Weboberfläche (Ingress), Zeitplan und HA-Entitäten."""
import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import signal
import sys
import time
from datetime import datetime, timedelta, timezone

import aiohttp
from aiohttp import web

from . import config, downloader, fansly
from .browser import Browser
from .db import Db
from .mqtt import Mqtt, Notifier

VERSION = "0.1.0"
WEB_DIR = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web"))
INGRESS_IP = "172.30.32.2"
PORT = 8099
log = logging.getLogger("sd")


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None


def next_run(sch, now, last=0):
    """Nächster Zeitpunkt des Zeitplans (Unix-Zeit) oder None."""
    if sch["mode"] == "interval":
        return max(now, (last or now) + sch["hours"] * 3600)
    if sch["mode"] == "daily":
        hh, mm = map(int, sch["time"].split(":"))
        for d in range(8):
            t = (datetime.fromtimestamp(now) + timedelta(days=d)).replace(hour=hh, minute=mm, second=0, microsecond=0)
            if t.timestamp() > now and t.weekday() in sch["days"]:
                return int(t.timestamp())
    return None


class App:
    def __init__(self):
        self.version = VERSION
        self.opts = config.load_options()
        self.settings = config.JsonStore(config.SETTINGS_FILE, config.DEFAULTS)
        self.account = config.JsonStore(config.ACCOUNT_FILE)
        self.db = Db(config.DATA_DIR + "/site_downloader.db")
        self.api = fansly.Fansly(self.account, self.settings)
        self.notifier = Notifier(self)
        self.jobs = downloader.Jobs(self)
        self.browser = Browser(self.set_token)
        self.mqtt = Mqtt(self)
        self.login_ok = bool(self.account.get("token")) and not self.account.get("expired")
        self.login_id = None
        self.next = None
        self._bg = set()
        self.plan()

    def bg(self, coro):
        t = asyncio.ensure_future(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)

    # ------------------------------------------------------------ Anmeldung
    async def set_token(self, token, agent):
        """Token prüfen und übernehmen."""
        old = dict(self.account.data)
        self.account.update(token=token.strip(), user_agent=agent or old.get("user_agent") or "Mozilla/5.0",
                            device_id=None)
        self.api.reset()
        try:
            await self.api.connect()
        except (fansly.ApiError, aiohttp.ClientError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as err:
            log.warning("Token nicht angenommen: %s", err)
            self.account.update(**{"token": None, "device_id": None, **old})
            self.api.reset()
            return False
        self.account.update(expired=False)
        self.login_ok = True
        self.jobs.add("refresh", title="Darstellerliste")
        self.mqtt.publish()
        return True

    async def recover_login(self):
        self.api.reset()
        if self.account.get("token") and await self.browser.silent(self.account.get("token")):
            log.info("Anmeldung automatisch erneuert")
            return True
        if self.login_ok and self.settings.get("notify_login"):
            self.notifier.send("login", "Neu anmelden", "Die Anmeldung ist abgelaufen. Bitte in der App neu anmelden.")
        self.login_ok = False
        self.account.update(expired=True)
        return False

    # ------------------------------------------------------------ Darsteller
    def creator_folder(self, c):
        if c.get("folder"):
            return c["folder"]
        name = re.sub(r"[^\w.-]", "_", c["username"] or c["id"]).strip(".") or c["id"]
        return os.path.join(self.settings.get("base_folder"), name + ("_fansly" if self.settings.get("folder_suffix") else ""))

    def store_account(self, acc, sub, following, manual=None):
        cid, old = str(acc["id"]), self.db.creator(acc["id"])
        info = fansly.classify(acc, sub)
        stats = acc.get("timelineStats") or {}
        vals = {**info, "username": acc.get("username") or cid, "display": acc.get("displayName") or "",
                "avatar": fansly.avatar_url(acc), "following": int(following), "listed": 1,
                "images": stats.get("imageCount") or 0, "videos": stats.get("videoCount") or 0,
                "updated": int(time.time())}
        if manual is not None:
            vals["manual"] = manual
        rule = self.settings.get("auto_new")
        if not old and (rule == "all" or (rule == "abo" and info["status"] == "abo")):
            vals["auto"] = 1
        # Neu abonniert: ältere, bisher gesperrte Beiträge beim nächsten Lauf vollständig prüfen
        if old and info["status"] == "abo" and old["status"] != "abo":
            vals["complete"] = 0
        self.db.save_creator(cid, **vals)
        return cid

    async def refresh_creators(self):
        follow = await self.api.following()
        subs = fansly.newest_subs(await self.api.subscriptions())
        manual = [c["id"] for c in self.db.all("SELECT id FROM creators WHERE manual=1")]
        ids = list(dict.fromkeys([*follow, *subs, *manual]))
        accounts = await self.api.accounts(ids)
        # Erst nach vollständigem Abruf umstellen, sonst fehlten bei einem Abbruch Darsteller
        self.db.run("UPDATE creators SET listed=0, following=0")
        fset = set(follow)
        for acc in accounts:
            self.store_account(acc, subs.get(str(acc["id"])), str(acc["id"]) in fset)
        self.account.update(refreshed=int(time.time()))
        self.check_renewals()
        return len(accounts)

    def paid(self):
        rows = self.db.all("SELECT * FROM creators WHERE status='abo' AND sub_price>0 AND listed=1 ORDER BY ends_at")
        now = time.time()
        return [{"id": r["id"], "username": r["username"], "display": r["display"], "usd": r["sub_price"] / 1000,
                 "tier": r["tier"], "ends_at": r["ends_at"], "ends_iso": iso(r["ends_at"]),
                 "auto_renew": r["auto_renew"], "days": max(0, int((r["ends_at"] - now) // 86400)) if r["ends_at"] else None}
                for r in rows if not r["ends_at"] or r["ends_at"] > now]

    def check_renewals(self):
        if not self.settings.get("notify_renew"):
            return
        told = dict(self.account.get("told") or {})
        due = [p for p in self.paid() if p["days"] is not None and p["days"] < self.settings.get("notify_days")
               and told.get(p["id"]) != p["ends_at"]]
        if not due:
            return
        lines = []
        for p in due:
            who = "@" + p["username"] if self.settings.get("names_in_ha") else "Ein bezahltes Abo"
            verb = {1: "verlängert sich", 0: "läuft aus", None: "endet oder verlängert sich"}[p["auto_renew"]]
            lines.append(f"{who} ({p['usd']:.2f} $) {verb} am {datetime.fromtimestamp(p['ends_at']):%d.%m.%Y}.")
            told[p["id"]] = p["ends_at"]
        self.notifier.send("renew", "Bezahltes Abo", "\n".join(lines))
        self.account.update(told=told)

    # ------------------------------------------------------------ Zeitplan
    def plan(self):
        self.next = next_run(self.settings.get("schedule"), int(time.time()), self.account.get("last_auto") or 0)

    def run_auto(self):
        self.jobs.add("refresh", title="Darstellerliste")
        rows = self.db.all("SELECT id, username FROM creators WHERE auto=1 ORDER BY last_run")
        for r in rows:
            self.jobs.add("creator", r["id"], r["username"])
        return len(rows)

    async def clock(self):
        while True:
            await asyncio.sleep(20)
            try:
                now = time.time()
                if self.next and now >= self.next:
                    self.account.update(last_auto=int(now))
                    self.plan()
                    if self.login_ok:
                        self.run_auto()
                elif self.login_ok and now - (self.account.get("refreshed") or 0) > 12 * 3600 \
                        and now - (self.account.get("tried") or 0) > 3600:
                    self.account.update(tried=int(now))
                    self.jobs.add("refresh", title="Darstellerliste")       # Preise und Abos aktuell halten
                self.check_renewals()
                self.mqtt.publish()
            except Exception:  # noqa: BLE001
                log.exception("Zeitplan")

    def job_done(self, job, state):
        self.mqtt.publish()
        if job["kind"] == "creator" and job["new"] and self.settings.get("notify_new"):
            who = f"@{job['title']}: " if self.settings.get("names_in_ha") else ""
            self.notifier.send(f"new_{job['creator_id']}", "Neue Dateien", f"{who}{job['new']} neue Dateien geladen")
        log.info("%s „%s“: %s, %s neu", job["kind"], job["title"], state, job["new"])

    def command(self, name, _payload):
        if name == "aktualisieren" and self.login_ok:
            self.run_auto()
        elif name == "abbrechen":
            self.jobs.cancel()

    # ------------------------------------------------------------ API
    def overview(self):
        paid = self.paid()
        base = self.settings.get("base_folder")
        while base != "/" and not os.path.isdir(base):
            base = os.path.dirname(base)
        disk = shutil.disk_usage(base)
        n = self.db.one("SELECT COUNT(*) files, COALESCE(SUM(size),0) bytes FROM media WHERE path IS NOT NULL")
        counts = {r["status"]: r["n"] for r in self.db.all(
            "SELECT status, COUNT(*) n FROM creators WHERE listed=1 GROUP BY status")}
        new = self.db.one("SELECT COALESCE(SUM(new),0) n FROM jobs WHERE kind IN ('creator','post','purchases') "
                          "AND finished>?", int(time.time()) - 86400)["n"]
        return {"version": VERSION, "account": {"ok": self.login_ok, "username": self.account.get("username"),
                                                "expired": bool(self.account.get("expired")),
                                                "refreshed": self.account.get("refreshed")},
                "paid": paid, "paid_sum": round(sum(p["usd"] for p in paid), 2), "counts": counts, **n, "new_24h": new,
                "auto": self.db.one("SELECT COUNT(*) n FROM creators WHERE auto=1")["n"],
                "disk": {"free": disk.free, "total": disk.total}, "jobs": self.jobs.state(), "next_run": self.next,
                "next_run_iso": iso(self.next), "schedule": self.settings.get("schedule"),
                "mqtt": {"connected": self.mqtt.connected, "error": self.mqtt.error}}

    def creators(self):
        rows = self.db.creators()
        for r in rows:
            r["opts"] = json.loads(r["opts"] or "{}")
            r["avatar"] = bool(r["avatar"])
            r["path"] = self.creator_folder(r)
            if r["status"] == "abo" and r["ends_at"] and r["ends_at"] < time.time():
                r["status"] = "abgelaufen"
        return rows

    async def api_get(self, path, q):
        if path == "overview":
            return self.overview()
        if path == "creators":
            return self.creators()
        if path == "jobs":
            return {**self.jobs.state(), "history": self.db.all(
                "SELECT * FROM jobs WHERE state NOT IN ('wartet','läuft') ORDER BY finished DESC, id DESC LIMIT 100")}
        if path == "settings":
            return self.settings.data
        if path == "browse":
            return await asyncio.to_thread(self.browse, q.get("path") or "")
        raise KeyError(path)

    @staticmethod
    def browse(path):
        if not path:
            return {"path": "", "parent": None, "dirs": [{"name": os.path.basename(r), "path": r}
                                                          for r in config.MEDIA_ROOTS if os.path.isdir(r)]}
        full = config.safe_path(path, allow_root=True)
        while not os.path.isdir(full):
            full = os.path.dirname(full)
        root = full in [os.path.realpath(r) for r in config.MEDIA_ROOTS]
        dirs = sorted((e.name for e in os.scandir(full) if e.is_dir() and not e.name.startswith(".")), key=str.lower)
        return {"path": full, "parent": "" if root else os.path.dirname(full), "root": root,
                "dirs": [{"name": d, "path": os.path.join(full, d)} for d in dirs[:2000]]}

    def need(self, cid):
        c = self.db.creator(cid)
        if not c:
            raise ValueError("Darsteller nicht gefunden")
        return c

    def need_login(self):
        if not self.login_ok:
            raise ValueError("Bitte zuerst bei Fansly anmelden")

    async def api_post(self, path, b):
        if path == "login/token":
            token = str(b.get("token") or "").strip().strip('"')
            if not re.fullmatch(r"[\x21-\x7e]{20,400}", token):
                raise ValueError("Das sieht nicht nach einem Fansly-Token aus")
            if not await self.set_token(token, str(b.get("agent") or "")[:400]):
                raise ValueError("Fansly nimmt das Token nicht an")
            return {"ok": True}
        if path == "login/start":
            self.login_id = secrets.token_urlsafe(24)
            return {"id": self.login_id}
        if path == "login/logout":
            await self.browser.stop()
            self.browser.forget()
            self.jobs.cancel_downloads("Abgemeldet")
            self.account.update(token=None, username=None, expired=False, device_id=None)
            self.api.reset()
            self.login_ok = False
            return {"ok": True}
        if path == "creators/refresh":
            self.need_login()
            return {"job": self.jobs.add("refresh", title="Darstellerliste")}
        if path == "creators/add":
            self.need_login()
            name = str(b.get("name") or "").strip().rstrip("/").split("/")[-1].lstrip("@")
            if not re.fullmatch(r"[\w.-]{1,60}", name):
                raise ValueError("Ungültiger Name")
            acc = await self.api.account_by_name(name)
            if not acc:
                raise ValueError(f"„{name}“ wurde bei Fansly nicht gefunden")
            subs = fansly.newest_subs(await self.api.subscriptions())
            return {"id": self.store_account(acc, subs.get(str(acc["id"])), bool(acc.get("following")), manual=1)}
        if path == "creators/bulk":
            # nur den Zeitplan schalten
            for cid in b["ids"]:
                self.need(cid)
                self.db.save_creator(cid, auto=int(bool(b["auto"])))
            return {"ok": True}
        if path == "creator/save":
            c = self.need(b["id"])
            opts = {k: bool(v) for k, v in (b.get("opts") or {}).items() if k in (
                "get_timeline", "get_messages", "previews", "separate_timeline", "separate_messages",
                "separate_previews") and v is not None}
            vals, old = {"opts": opts, "auto": int(bool(b.get("auto")))}, self.creator_folder(c)
            new = config.safe_path(b["folder"]) if b.get("folder") else old
            if new != old:
                if self.jobs.current and self.jobs.current["creator_id"] == c["id"]:
                    raise ValueError("Für diesen Darsteller läuft gerade ein Auftrag")
                if (new + os.sep).startswith(old + os.sep) or (old + os.sep).startswith(new + os.sep):
                    if b.get("move"):
                        raise ValueError("Alter und neuer Ordner liegen ineinander – bitte ohne Verschieben speichern")
                os.makedirs(new, exist_ok=True)
                vals["folder"] = new
                if b.get("move"):
                    self.jobs.add("move", c["id"], c["username"], old=old, new=new)
            self.db.save_creator(c["id"], **vals)
            return {"ok": True}
        if path == "download":
            self.need_login()
            for cid in b["ids"]:
                c = self.need(cid)
                self.jobs.add("creator", c["id"], c["username"], **({"full": True} if b.get("full") else {}))
            return {"ok": True}
        if path == "download/auto":
            self.need_login()
            return {"count": self.run_auto()}
        if path == "download/purchases":
            self.need_login()
            return {"job": self.jobs.add("purchases", title="Käufe")}
        if path == "download/post":
            self.need_login()
            m = re.search(r"(?:^|/post/)(\d{10,25})(?:\D|$)", str(b.get("post") or "").strip())
            if not m:
                raise ValueError("Bitte den Link oder die Nummer eines Beitrags eingeben")
            return {"job": self.jobs.add("post", None, f"Beitrag {m[1]}", post_id=m[1])}
        if path == "jobs/cancel":
            self.jobs.cancel(b.get("id"))
            return {"ok": True}
        if path == "import/scan":
            folder = config.safe_path(b["path"])
            if not os.path.isdir(folder):
                raise ValueError("Ordner nicht gefunden")
            return await asyncio.to_thread(downloader.scan, folder, self.db.creators())
        if path == "import/apply":
            for it in b["items"]:
                c = self.need(it["creator_id"])
                self.jobs.add("import", c["id"], c["username"], path=config.safe_path(it["path"]), deep=bool(b.get("deep")))
            return {"ok": True}
        if path == "settings/save":
            self.settings.update(**config.clean_settings(b))
            self.plan()
            self.mqtt.publish()
            return {"ok": True}
        raise KeyError(path)


def build_web(app):
    @web.middleware
    async def guard(request, handler):
        if not config.DEV and request.remote not in (INGRESS_IP, "127.0.0.1"):
            raise web.HTTPForbidden(text="Nur über Home Assistant (Ingress) erreichbar")
        # Fremde Seiten können diese Kopfzeile nicht setzen
        if request.method not in ("GET", "HEAD") and request.headers.get("X-SD") != "1":
            raise web.HTTPForbidden(text="Anfrage ohne gültige Kennung abgelehnt")
        return await handler(request)

    def reply(data, status=200):
        return web.json_response(data, status=status, headers={"Cache-Control": "no-store"},
                                 dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def call(coro):
        try:
            return reply(await coro)
        except KeyError as e:
            return reply({"error": f"Nicht gefunden: {e}"}, 404)
        except (ValueError, TypeError, AttributeError, fansly.ApiError) as e:
            return reply({"error": str(e)}, 400)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return reply({"error": "Fansly ist nicht erreichbar"}, 502)
        except Exception as e:  # noqa: BLE001
            log.exception("API-Fehler")
            return reply({"error": str(e)}, 500)

    async def get(request):
        return await call(app.api_get(request.match_info["path"], request.query))

    async def post(request):
        try:
            body = await request.json()
        except ValueError:
            return reply({"error": "Ungültiges JSON"}, 400)
        return await call(app.api_post(request.match_info["path"], body))

    async def avatar(request):
        """Profilbild über die App laden und zwischenspeichern."""
        cid = request.match_info["id"]
        path = f"{config.DATA_DIR}/avatars/{cid}"
        if not os.path.exists(path) or time.time() - os.path.getmtime(path) > 7 * 86400:
            c = app.db.creator(cid)
            if not c or not c["avatar"]:
                raise web.HTTPNotFound()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                await app.jobs.fetch_to(c["avatar"], path + ".tmp")
                os.replace(path + ".tmp", path)
            except (fansly.ApiError, aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise web.HTTPNotFound() from err
        with open(path, "rb") as fh:
            head = fh.read(12)
        kind = "image/png" if head.startswith(b"\x89PNG") else "image/webp" if head[8:12] == b"WEBP" else "image/jpeg"
        return web.FileResponse(path, headers={"Content-Type": kind, "Cache-Control": "private, max-age=86400",
                                               "X-Content-Type-Options": "nosniff"})

    async def login_ws(request):
        """Bild und Eingaben des Anmelde-Fensters (einmalige Kennung aus login/start)."""
        if not app.login_id or not secrets.compare_digest(request.match_info["id"], app.login_id):
            raise web.HTTPForbidden()
        app.login_id = None
        ws = web.WebSocketResponse(heartbeat=25)
        await ws.prepare(request)
        if app.browser.lock.locked():
            await ws.send_json({"error": "Es ist bereits ein Anmelde-Fenster offen"})
            await ws.close()
            return ws

        async def frame(data):
            if not ws.closed:
                try:
                    await ws.send_bytes(data)
                except (ConnectionError, RuntimeError):
                    pass

        async def watch():
            if await app.browser.watch(None):
                await ws.send_json({"done": True, "username": app.account.get("username")})
            else:
                await ws.send_json({"error": "Zeit abgelaufen"})
            await ws.close()

        async with app.browser.lock:
            task = None
            try:
                w = max(320, min(1300, int(request.query.get("w", 1000))))
                h = max(400, min(950, int(request.query.get("h", 720))))
                await app.browser.start(frame, (w, h))
                task = asyncio.ensure_future(watch())
                async for msg in ws:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        try:
                            await app.browser.input(json.loads(msg.data))
                        except (RuntimeError, ValueError, KeyError, asyncio.TimeoutError) as err:
                            log.debug("Eingabe: %s", err)
            except (RuntimeError, OSError, aiohttp.ClientError) as err:
                log.warning("Anmelde-Fenster: %s", err)
                if not ws.closed:
                    await ws.send_json({"error": str(err)})
            finally:
                if task:
                    task.cancel()
                await app.browser.stop()
        return ws

    async def static(request):
        name = request.match_info.get("name") or "index.html"
        full = os.path.realpath(os.path.join(WEB_DIR, name))
        if not full.startswith(WEB_DIR + os.sep) or not os.path.isfile(full):
            raise web.HTTPNotFound()
        if name == "index.html":
            with open(full, encoding="utf-8") as fh:
                text = re.sub(r'((?:src|href)="[\w.-]+\.(?:js|css))"', rf'\1?v={VERSION}"', fh.read())
            return web.Response(text=text, content_type="text/html", headers={"Cache-Control": "no-store"})
        return web.FileResponse(full, headers={"Cache-Control": "no-cache"})

    srv = web.Application(middlewares=[guard], client_max_size=2 << 20)
    srv.router.add_get("/api/{path:.+}", get)
    srv.router.add_post("/api/{path:.+}", post)
    srv.router.add_get("/avatar/{id:\\d+}", avatar)
    srv.router.add_get("/login/{id}", login_ws)
    srv.router.add_get("/{name:.*}", static)
    return srv


async def main():
    app = App()
    logging.basicConfig(level=str(app.opts["log_level"]).upper(), stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s")
    loop = asyncio.get_running_loop()
    runner = web.AppRunner(build_web(app), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1" if config.DEV else "0.0.0.0", int(os.environ.get("SD_PORT", PORT))).start()
    log.info("Site Downloader %s bereit", VERSION)
    app.mqtt.start(loop)
    tasks = [asyncio.ensure_future(app.jobs.loop()), asyncio.ensure_future(app.clock())]
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    app.jobs.cancel()
    await asyncio.sleep(0.3)
    for t in tasks:
        t.cancel()
    await app.browser.stop()
    if app.mqtt.connected:
        app.mqtt.client.publish("site_downloader/available", "offline", retain=True)
    await runner.cleanup()
    await app.api.close()


if __name__ == "__main__":
    asyncio.run(main())
