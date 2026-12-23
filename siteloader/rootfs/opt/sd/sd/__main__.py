"""Siteloader – Einstiegspunkt: Weboberfläche (Ingress), Zeitplan und HA-Entitäten."""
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
import uuid
from datetime import datetime, timedelta, timezone

import aiohttp
from aiohttp import web

from . import config, downloader
from .browser import Browser
from .db import Db
from .fansly import Fansly
from .gallery import TYPES, Gallery
from .importer import Importer
from .library import Library, list_media as library_media, read_info, scan, safe_name
from .match import Matcher
from .mqtt import Mqtt, Notifier
from .onlyfans import OnlyFans
from .site import ApiError
from .upload import INBOX, Uploads, is_upload

VERSION = "0.8.2"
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
        self.state = config.JsonStore(config.STATE_FILE)
        self.db = Db(config.DATA_DIR + "/siteloader.db")
        self.sites = {cls.key: cls(config.JsonStore(f"{config.DATA_DIR}/account_{cls.key}.json"), self.settings)
                      for cls in (Fansly, OnlyFans)}
        self.notifier = Notifier(self)
        self.jobs = downloader.Jobs(self)
        self.library = Library(self)
        self.importer = Importer(self)
        self.gallery = Gallery(self)
        self.uploads = Uploads(self)
        self.browser = Browser(self.set_login)
        self.mqtt = Mqtt(self)
        self.login_id = None            # (Kennung, Seite) des nächsten Anmelde-Fensters
        self.next = None
        self._bg = set()
        self.plan()

    def bg(self, coro):
        t = asyncio.ensure_future(coro)
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)

    # ------------------------------------------------------------ Anmeldung
    async def set_login(self, site, cred, agent):
        """Anmeldung prüfen und übernehmen."""
        old = {k: site.account.get(k) for k in ("cred", "user_agent")}
        site.account.update(cred=cred, user_agent=agent or old["user_agent"] or "Mozilla/5.0")
        site.reset()
        try:
            await site.connect()
        except (ApiError, aiohttp.ClientError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as err:
            log.warning("%s: Anmeldung nicht angenommen: %s", site.label, err)
            site.account.update(**old)
            site.reset()
            return False
        site.account.update(expired=False)
        self.jobs.add("refresh", title=f"{site.label}-Liste", site=site.key)
        self.mqtt.publish()
        return True

    async def recover_login(self, site):
        site.reset()
        if site.cred and await self.browser.silent(site, site.cred):
            log.info("%s: Anmeldung automatisch erneuert", site.label)
            return True
        if site.ok and self.settings.get("notify_login"):
            self.notifier.send(f"login_{site.key}", "Neu anmelden",
                               "Eine Anmeldung ist abgelaufen. Bitte in der App neu anmelden.")
        site.account.update(expired=True)
        return False

    def set_api_key(self, key):
        """Schlüssel für andere Apps; die Datei im App-Ordner lässt RAIDPool ihn selbst finden."""
        self.state.update(api_key=key)
        path = config.APP_CONFIG + "/api_key.txt"
        try:
            if key:
                os.makedirs(config.APP_CONFIG, exist_ok=True)
                with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
                    fh.write(key + "\n")
            elif os.path.exists(path):
                os.unlink(path)
        except OSError as err:
            log.warning("Schlüssel-Datei: %s", err)

    # ------------------------------------------------------------ Darsteller
    def store_creator(self, site, info, manual=None):
        info = dict(info)
        cid = info.pop("id")
        old = self.db.creator(cid)
        vals = {**info, "site": site.key, "listed": 1, "updated": int(time.time())}
        if manual is not None:
            vals["manual"] = manual
        rule = self.settings.get("auto_new")
        if not old and (rule == "all" or (rule == "abo" and info["status"] == "abo")):
            vals["auto"] = 1
        # Neu abonniert: ältere, bisher gesperrte Beiträge beim nächsten Lauf vollständig prüfen
        if old and info["status"] != old["status"] and info["status"] in ("abo", "kostenlos"):
            vals["complete"] = 0
        self.db.save_creator(cid, **vals)
        return cid

    async def refresh_creators(self, site):
        manual = [site.raw_id(c["id"]) for c in self.db.all("SELECT id FROM creators WHERE manual=1 AND site=?", site.key)]
        found = await site.creators(manual)
        # Erst nach vollständigem Abruf umstellen, sonst fehlten bei einem Abbruch Darsteller
        self.db.run("UPDATE creators SET listed=0, following=0 WHERE site=?", site.key)
        for info in found:
            self.store_creator(site, info)
        site.account.update(refreshed=int(time.time()))
        self.check_renewals()
        return len(found)

    def paid(self):
        rows = self.db.all("SELECT * FROM creators WHERE status='abo' AND sub_price>0 AND listed=1 AND site!='lokal' ORDER BY ends_at")
        now = time.time()
        return [{"id": r["id"], "site": r["site"], "username": r["username"], "display": r["display"], "usd": r["sub_price"] / 1000,
                 "tier": r["tier"], "ends_at": r["ends_at"], "ends_iso": iso(r["ends_at"]),
                 "auto_renew": r["auto_renew"], "days": max(0, int((r["ends_at"] - now) // 86400)) if r["ends_at"] else None}
                for r in rows if not r["ends_at"] or r["ends_at"] > now]

    def check_renewals(self):
        if not self.settings.get("notify_renew"):
            return
        told = dict(self.state.get("told") or {})
        due = [p for p in self.paid() if p["days"] is not None and p["days"] < self.settings.get("notify_days")
               and told.get(p["id"]) != p["ends_at"]]
        if not due:
            return
        lines = []
        for p in due:
            who = f"@{p['username']} ({self.sites[p['site']].label})" if self.settings.get("names_in_ha") else "Ein bezahltes Abo"
            verb = {1: "verlängert sich", 0: "läuft aus", None: "endet oder verlängert sich"}[p["auto_renew"]]
            lines.append(f"{who} ({p['usd']:.2f} $) {verb} am {datetime.fromtimestamp(p['ends_at']):%d.%m.%Y}.")
            told[p["id"]] = p["ends_at"]
        self.notifier.send("renew", "Bezahltes Abo", "\n".join(lines))
        self.state.update(told=told)

    # ------------------------------------------------------------ Zeitplan
    def plan(self):
        self.next = next_run(self.settings.get("schedule"), int(time.time()), self.state.get("last_auto") or 0)

    def refresh_all(self):
        for site in self.sites.values():
            if site.ok:
                self.jobs.add("refresh", title=f"{site.label}-Liste", site=site.key)

    def run_auto(self):
        self.refresh_all()
        rows = [r for r in self.db.all("SELECT p.id, p.username, p.site FROM creators o JOIN creators p "
                                      "ON p.id=o.id OR p.owner=o.id WHERE o.auto=1 AND p.site!='lokal' ORDER BY p.last_run")
                if self.sites[r["site"]].ok]
        for r in rows:
            self.jobs.add("creator", r["id"], r["username"], r["site"])
        return len(rows)

    async def clock(self):
        while True:
            await asyncio.sleep(20)
            try:
                now = time.time()
                if self.next and now >= self.next:
                    self.state.update(last_auto=int(now))
                    self.plan()
                    self.run_auto()
                else:
                    for site in self.sites.values():        # Preise und Abos aktuell halten
                        if site.ok and now - (site.account.get("refreshed") or 0) > 12 * 3600 \
                                and now - (site.account.get("tried") or 0) > 3600:
                            site.account.update(tried=int(now))
                            self.jobs.add("refresh", title=f"{site.label}-Liste", site=site.key)
                if now - self.library.checked > 900:
                    await asyncio.to_thread(self.library.check_all)
                await asyncio.to_thread(self.uploads.cleanup)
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
        if name == "aktualisieren":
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
            "SELECT status, COUNT(*) n FROM creators WHERE listed=1 AND (site!='lokal' OR status='lokal') GROUP BY status")}
        new = self.db.one("SELECT COALESCE(SUM(new),0) n FROM jobs WHERE kind IN ('creator','post','purchases') "
                          "AND finished>?", int(time.time()) - 86400)["n"]
        accounts = {s.key: {"label": s.label, "ok": s.ok, "username": s.account.get("username"),
                            "expired": bool(s.cred) and not s.ok, "refreshed": s.account.get("refreshed")}
                    for s in self.sites.values()}
        return {"version": VERSION, "accounts": accounts,
                "paid": paid, "paid_sum": round(sum(p["usd"] for p in paid), 2), "counts": counts, **n, "new_24h": new,
                "auto": self.db.one("SELECT COUNT(*) n FROM creators WHERE auto=1 AND owner IS NULL")["n"],
                "disk": {"free": disk.free, "total": disk.total}, "jobs": self.jobs.state(), "next_run": self.next,
                "next_run_iso": iso(self.next), "schedule": self.settings.get("schedule"),
                "mqtt": {"connected": self.mqtt.connected, "error": self.mqtt.error}}

    def creators(self):
        """Haupteinträge; Status und Preis kommen vom besten verknüpften Profil."""
        rank, out = {"abo": 0, "kostenlos": 1, "abgelaufen": 2, "gefolgt": 3}, []
        for o in self.db.owners():
            for p in o["profiles"]:
                if p["status"] == "abo" and p["ends_at"] and p["ends_at"] < time.time():
                    p["status"] = "abgelaufen"
            best = min((p for p in o["profiles"] if p["listed"]), key=lambda p: rank.get(p["status"], 9), default=None) \
                or (o["profiles"] or [None])[0]
            if best:
                for k in ("status", "price", "sub_price", "ends_at", "auto_renew", "tier"):
                    o[k] = best[k]
            pic = next((p for p in o["profiles"] if p["avatar"]), None)
            cover = None if pic else self.db.one("SELECT id FROM media WHERE creator_id=? AND path IS NOT NULL AND width>0 "
                                                 "ORDER BY taken DESC LIMIT 1", o["id"])
            o.update(avatar=f"avatar/{o['id']}?eigen{o['portrait']}" if o["portrait"] else f"avatar/{pic['id']}?{pic['updated'] or 0}" if pic else f"thumb/{cover['id']}" if cover else None,
                     path=self.library.folder(o), images=sum(p["images"] for p in o["profiles"]),
                     videos=sum(p["videos"] for p in o["profiles"]),
                     profiles=[{k: p[k] for k in ("id", "site", "username", "display", "status", "price", "sub_price", "ends_at",
                                                  "auto_renew", "listed")} for p in o["profiles"]])
            o.pop("uid")
            out.append(o)
        return out

    async def api_get(self, path, q):
        if path == "overview":
            return await asyncio.to_thread(self.overview)     # ein beschäftigter Speicher hält die Oberfläche nicht auf
        if path == "creators":
            await asyncio.to_thread(self.library.check_all)
            return await asyncio.to_thread(self.creators)
        if path == "jobs":
            return {**self.jobs.state(), "history": self.db.all(
                "SELECT * FROM jobs WHERE state NOT IN ('wartet','läuft') ORDER BY finished DESC, id DESC LIMIT 100")}
        if path == "settings":
            return {**self.settings.data, "api_key": self.state.get("api_key") or ""}
        if path == "imports":
            return self.importer.overview()
        if path == "upload/waiting":
            return await asyncio.to_thread(self.uploads.waiting)
        if path == "import/files":
            return self.importer.files(q["id"], q.get("state") or "", q.get("offset") or 0)
        if path == "media":
            return self.gallery.assets(q)
        if path == "media/months":
            return self.gallery.buckets(q)
        if path == "media/people":
            return self.gallery.persons()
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

    def need_login(self, key):
        site = self.sites.get(key)
        if not site:
            raise ValueError("Unbekannte Seite")
        if not site.ok:
            raise ValueError(f"Bitte zuerst bei {site.label} anmelden")
        return site

    async def api_post(self, path, b):
        if path == "login/token":
            site = self.sites[b["site"]]
            fields = {"fansly": ("token",), "onlyfans": ("auth_id", "sess", "xbc")}[site.key]
            cred = {f: str(b.get(f) or "").strip().strip('"') for f in fields}
            if not all(re.fullmatch(r"[\x21-\x3a\x3c-\x7e]{1,600}", v) for v in cred.values()):
                raise ValueError("Bitte alle Felder ohne Leerzeichen ausfüllen")
            if not await self.set_login(site, cred, str(b.get("agent") or "")[:400]):
                raise ValueError(f"{site.label} nimmt diese Anmeldung nicht an")
            return {"ok": True}
        if path == "login/start":
            self.login_id = (secrets.token_urlsafe(24), self.sites[b["site"]])
            return {"id": self.login_id[0]}
        if path == "login/logout":
            site = self.sites[b["site"]]
            self.jobs.cancel_downloads("Abgemeldet", site.key)
            for j in list(self.jobs.running):
                if j["site"] == site.key and j["kind"] not in downloader.LOCAL_JOBS:
                    self.jobs.cancel(j["id"])
            site.account.update(cred=None, username=None, expired=False)
            site.reset()
            if self.browser.lock.locked():
                raise ValueError("Abgemeldet. Bitte noch das offene Anmelde-Fenster schließen")
            if any(s.cred for s in self.sites.values()):
                await self.browser.sign_out(site)
            else:
                self.browser.forget()
            self.mqtt.publish()
            return {"ok": True}
        if path == "creators/refresh":
            if not any(s.ok for s in self.sites.values()):
                raise ValueError("Bitte zuerst anmelden")
            self.refresh_all()
            return {"ok": True}
        if path == "creators/add":
            name = str(b.get("name") or "").strip().split("?")[0].rstrip("/")
            key = next((k for k in self.sites if f"{k}.com" in name.lower()), b.get("site"))
            site = self.need_login(key)
            name = re.sub(r"/(posts|media|wall)$", "", name).split("/")[-1].lstrip("@")
            if not re.fullmatch(r"[\w.-]{1,60}", name):
                raise ValueError("Ungültiger Name")
            info = await site.lookup(name)
            if not info:
                raise ValueError(f"„{name}“ wurde bei {site.label} nicht gefunden")
            return {"id": self.store_creator(site, info, manual=1)}
        if path == "creators/bulk":
            # nur den Zeitplan schalten
            for cid in b["ids"]:
                self.need(cid)
                self.db.save_creator(cid, auto=int(bool(b["auto"])))
            return {"ok": True}
        if path == "creators/new":
            return {"id": self.library.create(b.get("name"), b.get("aliases") or [])}
        if path == "creator/link":
            self.library.link(b["id"], b["other"])
            return {"ok": True}
        if path == "creator/unlink":
            self.library.unlink(b["id"])
            return {"ok": True}
        if path == "creator/delete":
            o = self.need(b["id"])
            if o["site"] != "lokal" or self.db.profiles(o["id"]):
                raise ValueError("Nur eigene Darsteller ohne verknüpftes Profil lassen sich entfernen")
            if o["id"] in self.library.busy() or any(j["creator_id"] == o["id"] for j in self.jobs.queue):
                raise ValueError("Für diesen Darsteller läuft gerade ein Auftrag")
            # Nur der Eintrag verschwindet, die Dateien bleiben auf der Platte
            self.db.run("DELETE FROM media WHERE creator_id=?", o["id"])
            self.db.run("DELETE FROM creators WHERE id=?", o["id"])
            return {"ok": True}
        if path == "creator/portrait":              # zurück zum Bild der Seite
            await asyncio.to_thread(self.library.set_portrait, self.db.owner(self.need(b["id"])["id"]), None)
            return {"ok": True}
        if path == "creator/claim":
            c = self.need(b["id"])
            if c["owner"] or not self.db.profiles(c["id"]):
                raise ValueError("Dieser Eintrag hat kein Profil auf einer Seite")
            if c["id"] in self.library.busy():
                raise ValueError("Für diesen Darsteller läuft gerade ein Auftrag")
            return {"count": await asyncio.to_thread(self.library.claim_all, c)}
        if path == "creator/save":
            c = self.need(b["id"])
            if c["owner"]:
                raise ValueError("Bitte den Haupteintrag bearbeiten")
            opts = {k: bool(v) for k, v in (b.get("opts") or {}).items() if k in (
                "get_timeline", "get_messages", "get_stories", "previews", "separate_timeline", "separate_messages",
                "separate_previews") and v is not None}
            old = self.library.folder(c)
            new = config.safe_path(b["folder"]) if b.get("folder") else old
            if new != old:
                if c["id"] in self.library.busy():
                    raise ValueError("Für diesen Darsteller läuft gerade ein Auftrag")
                info = read_info(new)
                if info and info["id"] != c["uid"]:
                    raise ValueError("Dieser Ordner gehört schon zu einem anderen Darsteller")
                if (new + os.sep).startswith(old + os.sep) or (old + os.sep).startswith(new + os.sep):
                    if b.get("move"):
                        raise ValueError("Alter und neuer Ordner liegen ineinander – bitte ohne Verschieben speichern")
                os.makedirs(new, exist_ok=True)
                self.db.save_creator(c["id"], folder=new, uid=c["uid"] or uuid.uuid4().hex, missing=0)
                if b.get("move"):
                    self.jobs.add("move", c["id"], self.library.name(c), c["site"], old=old, new=new)
                else:
                    self.library.write_info(c["id"])
            self.db.save_creator(c["id"], opts=opts, auto=int(bool(b.get("auto"))))
            if "aliases" in b:
                self.library.set_aliases(self.need(c["id"]), b["aliases"], b.get("display"))
            return {"ok": True}
        if path == "download":
            for cid in b["ids"]:
                found = self.db.profiles(self.need(cid)["id"])
                if not found:
                    raise ValueError("Dieser Darsteller ist mit keiner Seite verknüpft")
                usable = [p for p in found if self.sites[p["site"]].ok]
                if not usable:
                    self.need_login(found[0]["site"])
                for p in usable:
                    self.jobs.add("creator", p["id"], p["username"], p["site"], **({"full": True} if b.get("full") else {}))
            return {"ok": True}
        if path == "download/auto":
            return {"count": self.run_auto()}
        if path == "download/purchases":
            sites = [s for s in self.sites.values() if s.ok]
            if not sites:
                raise ValueError("Bitte zuerst anmelden")
            for site in sites:
                self.jobs.add("purchases", title=f"{site.label}-Käufe", site=site.key)
            return {"ok": True}
        if path == "download/post":
            ref = str(b.get("post") or "").strip()
            m = re.search(r"onlyfans\.com/(\d{5,25})/", ref + "/")
            key = "onlyfans" if m else "fansly"
            m = m or re.search(r"(?:^|fansly\.com/post/)(\d{10,25})(?:\D|$)", ref)
            if not m:
                raise ValueError("Bitte den Link eines Beitrags eingeben")
            self.need_login(key)
            return {"job": self.jobs.add("post", None, f"Beitrag {m[1]}", key, post_id=m[1])}
        if path == "jobs/cancel":
            self.jobs.cancel(b.get("id"))
            return {"ok": True}
        if path == "import/scan":
            how = b.get("how") or ""
            if b.get("upload"):
                paths = [self.uploads.folder(b["upload"])]
            else:
                paths = [config.safe_path(p) for p in (b.get("paths") or [b["path"]])[:500]]
            if not all(os.path.isdir(p) for p in paths):
                raise ValueError("Ordner nicht gefunden")
            await asyncio.to_thread(self.library.check_all, 0)
            matcher, found = await asyncio.to_thread(Matcher, self.db, self.db.owners()), {}
            for p in paths:
                # Mehrere einzeln ausgewählte Ordner: jeder steht für einen Darsteller
                for f in await asyncio.to_thread(scan, p, matcher, how or ("whole" if len(paths) > 1 else ""), INBOX):
                    if os.path.basename(os.path.dirname(f["path"])) == INBOX:
                        f.update(name="Einzelne Dateien", suggest="")
                    f["listed"] = await asyncio.to_thread(self.importer.listed, f["path"], f["flat"])
                    found[f["path"], f["flat"]] = f
            return list(found.values())
        if path == "upload/start":
            return {"id": await asyncio.to_thread(self.uploads.start, int(b["total"]))}
        if path == "upload/cancel":
            folder = self.uploads.folder(b["id"])
            if self.db.one("SELECT 1 x FROM imports WHERE source=? OR substr(source,1,?)=?", folder, len(folder) + 1, folder + os.sep):
                raise ValueError("Dieser Upload wird schon importiert")
            await asyncio.to_thread(self.uploads.drop, folder)
            return {"ok": True}
        if path == "import/start":
            mode, action = b.get("mode"), b.get("action")
            if mode not in ("sort", "adopt") or action not in ("move", "copy"):
                raise ValueError("Ungültige Auswahl")
            items, made = [], {}
            for it in b["items"]:
                if is_upload(config.safe_path(it["path"])) and mode != "sort":
                    raise ValueError("Hochgeladene Ordner lassen sich nur einsortieren")
                if it.get("new"):                   # gleichnamige Ordner gehören zu einem neuen Darsteller
                    name = str(it["new"]).strip().lower()
                    cid = made[name] = made.get(name) or self.library.create(it["new"])
                else:
                    cid = self.need(it["creator_id"])["id"]
                items.append({**it, "creator_id": cid})
            if b.get("upload"):
                await asyncio.to_thread(self.uploads.keep_only, b["upload"], items)
            listed = 0
            for it in items:
                if mode == "sort":
                    listed += self.importer.create(it, action, b.get("del_dupes")) is None
                elif it.get("flat"):
                    raise ValueError("Einzelne Dateien lassen sich nur einsortieren, nicht als Ordner übernehmen")
                else:
                    o = self.db.owner(it["creator_id"])
                    self.jobs.add("import", o["id"], self.library.name(o), o["site"], path=config.safe_path(it["path"]),
                                  deep=bool(b.get("deep")))
            return {"ok": True, "listed": listed}
        if path in ("import/apply", "import/undo", "import/check"):
            kind = path[7:]
            imp = self.importer.need(b["id"], *{"apply": ("bereit", "unterbrochen"), "undo": ("fertig", "unterbrochen"),
                                                "check": ("bereit", "unterbrochen")}[kind])
            if kind == "check" and self.db.one("SELECT 1 x FROM import_files WHERE import_id=? AND state IN ('übernommen','gelöscht')", imp["id"]):
                raise ValueError("Dieser Import wurde schon teilweise übernommen")
            if kind == "apply" and not is_upload(imp["source"]):
                self.importer.set(imp["id"], del_dupes=int(bool(b.get("del_dupes"))),
                                  action="copy" if b.get("action") == "copy" else "move")
            o = self.db.owner(imp["creator_id"])
            self.jobs.add(kind, o["id"], self.library.name(o), o["site"], import_id=imp["id"],
                          **({"resume": True} if kind == "check" and b.get("resume") else {}))
            return {"ok": True}
        if path == "import/take":
            self.importer.need(b["id"], "bereit", "unterbrochen")
            self.db.run("UPDATE import_files SET take=? WHERE id=? AND import_id=? AND state IN ('neu','aehnlich')",
                        int(bool(b["take"])), int(b["file"]), int(b["id"]))
            return {"ok": True}
        if path == "import/delete":
            imp = self.importer.need(b["id"], "bereit", "unterbrochen", "fertig", "rückgängig")
            self.db.run("DELETE FROM import_files WHERE import_id=?", imp["id"])
            self.db.run("DELETE FROM imports WHERE id=?", imp["id"])
            await asyncio.to_thread(self.uploads.drop, imp["source"], bool(imp["flat"]))
            return {"ok": True}
        if path == "library/restore":
            folder = config.safe_path(b["folder"])
            if not os.path.isdir(folder):
                raise ValueError("Ordner nicht gefunden")
            new = safe_name(b.get("rename") or "")
            if new and new != os.path.basename(folder):
                # Vor dem Einlesen umbenennen; alles darin bleibt an seinem Platz
                dest = config.safe_path(os.path.join(os.path.dirname(folder), new))
                if os.path.exists(dest):
                    raise ValueError(f"Den Ordner „{new}“ gibt es schon")
                if self.jobs.running or self.jobs.queue:
                    raise ValueError("Bitte warten, bis alle Aufträge fertig sind")
                if self.db.one("SELECT 1 x FROM creators WHERE substr(folder,1,?)=?", len(folder) + 1, folder + os.sep):
                    raise ValueError("Diese Sammlung ist schon eingelesen und lässt sich hier nicht umbenennen")
                await asyncio.to_thread(os.rename, folder, dest)
                folder = dest
            self.settings.update(base_folder=folder)
            return {"job": self.jobs.add("restore", title=os.path.basename(folder), site="lokal", folder=folder), "folder": folder}
        if path == "index/run":
            return {"job": self.jobs.add("index", title="Medien-Index", site="lokal")}
        if path == "api/key":
            self.set_api_key(secrets.token_urlsafe(32) if b.get("on") else None)
            return {"key": self.state.get("api_key") or ""}
        if path == "settings/save":
            self.settings.update(**config.clean_settings(b))
            self.plan()
            self.mqtt.publish()
            return {"ok": True}
        raise KeyError(path)


def build_web(app):
    @web.middleware
    async def guard(request, handler):
        if request.path.startswith("/api/v1/"):
            # Schnittstelle für andere Apps: nur lesend und nur mit Schlüssel
            key = app.state.get("api_key") or ""
            given = request.headers.get("x-api-key") or ""
            if not key or not secrets.compare_digest(given.encode(), key.encode()):
                return web.json_response({"error": "x-api-key fehlt oder ist falsch"}, status=401)
            # Schreibend nur das Übergeben neuer Dateien an einen Darsteller (Import mit Prüfung, wie ein Upload)
            if request.method not in ("GET", "HEAD") and not (request.method == "POST" and request.path == "/api/v1/import"):
                raise web.HTTPMethodNotAllowed(request.method, ["GET"])
            return await handler(request)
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
        except (ValueError, TypeError, AttributeError, ApiError) as e:
            return reply({"error": str(e)}, 400)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return reply({"error": "Die Seite ist nicht erreichbar"}, 502)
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

    async def original(request):
        """Originaldatei, mit Sprungmarken fürs Abspielen (Range)."""
        a = app.gallery.asset(int(request.match_info["id"]))
        ext = os.path.splitext(a["path"])[1].lower() if a else ""
        if ext not in TYPES or not os.path.isfile(a["path"]):
            raise web.HTTPNotFound()
        return web.FileResponse(config.safe_path(a["path"]), headers={
            "Content-Type": TYPES[ext], "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})

    async def thumb(request):
        path = await app.gallery.thumb(int(request.match_info["id"]))
        if not path:
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": "image/webp", "Cache-Control": "private, max-age=604800"})

    async def v1(request):
        """Lesende Schnittstelle nach dem Vorbild von Immich, beschrieben in docs/API.md."""
        path, q, g = request.match_info["path"], request.query, app.gallery

        async def run():
            if path == "info":
                n = app.db.one("SELECT COUNT(*) n, COALESCE(MAX(added),0) newest FROM media WHERE path IS NOT NULL")
                return {"app": "siteloader", "version": VERSION, "api": 1, "assets": n["n"], "newest": n["newest"],
                        "base": app.settings.get("base_folder"), "inbox": INBOX}
            if path == "people":
                return g.persons()
            if path == "timeline/buckets":
                return g.buckets(q)
            if path == "assets":
                return g.assets(q)
            if re.fullmatch(r"imports/\d+", path):
                imp = app.importer.need(int(path[8:]))
                counts = {x["state"]: x["n"] for x in app.db.all(
                    "SELECT state, COUNT(*) n FROM import_files WHERE import_id=? GROUP BY state", imp["id"])}
                return {"id": imp["id"], "state": imp["state"], "person_id": imp["creator_id"], "counts": counts}
            if path == "assets/by-path":
                a = g.asset(path=q["path"])
            else:
                a = g.asset(int(re.fullmatch(r"assets/(\d+)", path)[1])) if re.fullmatch(r"assets/\d+", path) else None
            if not a:
                raise KeyError(path)
            return a
        return await call(run())

    async def v1_import(request):
        """Dateien, die eine andere App (z. B. RAIDPool) in einen Eingangsordner gelegt hat, einem Darsteller zuordnen:
        Prüfen wie beim Hochladen, danach ohne Rückfrage einsortieren. Doppelte werden gelöscht, Ähnliches bleibt
        zur Entscheidung im Eingang liegen."""
        async def run():
            try:
                b = await request.json()
            except ValueError as err:
                raise ValueError("Ungültiges JSON") from err
            folder = app.uploads.folder(str(b.get("upload") or ""))
            if not os.path.isdir(folder) or not await asyncio.to_thread(library_media, folder):
                raise ValueError("Im Eingangsordner liegen keine Bilder, Videos oder Audiodateien")
            o = app.db.owner(app.need(b.get("person"))["id"])
            iid = app.importer.create({"creator_id": o["id"], "path": folder}, "move", True, auto=True)
            if iid is None:
                raise ValueError("Dieser Ordner wird schon importiert")
            return {"ok": True, "import_id": iid, "person": app.library.name(o)}
        return await call(run())

    async def upload(request):
        return await call(app.uploads.write(request.match_info["id"], request.query, request.content, request.content_length))

    async def portrait(request):
        async def run():
            o = app.need(request.match_info["id"])
            data = await request.read()
            await asyncio.to_thread(app.library.set_portrait, app.db.owner(o["id"]), data)
            return {"ok": True}
        return await call(run())

    async def avatar(request):
        """Profilbild über die App laden und zwischenspeichern."""
        cid = request.match_info["id"]
        path = f"{config.DATA_DIR}/avatars/{cid}"
        own = app.library.portrait_path(cid)
        if os.path.exists(own):
            path = own
        elif not os.path.exists(path) or time.time() - os.path.getmtime(path) > 7 * 86400:
            c = app.db.creator(cid)
            if c and not c["avatar"]:
                c = next((p for p in app.db.profiles(c["id"]) if p["avatar"]), None)
            if not c or not c["avatar"]:
                raise web.HTTPNotFound()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            try:
                await app.jobs.fetch_to(app.sites[c["site"]], c["avatar"], path + ".tmp")
                os.replace(path + ".tmp", path)
            except (ApiError, aiohttp.ClientError, asyncio.TimeoutError) as err:
                raise web.HTTPNotFound() from err
        with open(path, "rb") as fh:
            head = fh.read(12)
        kind = "image/png" if head.startswith(b"\x89PNG") else "image/webp" if head[8:12] == b"WEBP" else "image/jpeg"
        return web.FileResponse(path, headers={"Content-Type": kind, "Cache-Control": "private, max-age=86400",
                                               "X-Content-Type-Options": "nosniff"})

    async def login_ws(request):
        """Bild und Eingaben des Anmelde-Fensters (einmalige Kennung aus login/start)."""
        if not app.login_id or not secrets.compare_digest(request.match_info["id"], app.login_id[0]):
            raise web.HTTPForbidden()
        site, app.login_id = app.login_id[1], None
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
                await ws.send_json({"done": True, "username": site.account.get("username")})
            else:
                await ws.send_json({"error": "Zeit abgelaufen"})
            await ws.close()

        async with app.browser.lock:
            task = None
            try:
                w = max(320, min(1300, int(request.query.get("w", 1000))))
                h = max(400, min(950, int(request.query.get("h", 720))))
                await app.browser.start(site, frame, (w, h))
                task = asyncio.ensure_future(watch())
                async for msg in ws:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        try:
                            await app.browser.input(json.loads(msg.data))
                        except (RuntimeError, ValueError, KeyError, asyncio.TimeoutError) as err:
                            log.debug("Eingabe: %s", err)
            except (RuntimeError, OSError, TypeError, LookupError, aiohttp.ClientError, asyncio.TimeoutError) as err:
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
    srv.router.add_get("/api/v1/assets/{id:\\d+}/thumbnail", thumb)
    srv.router.add_get("/api/v1/assets/{id:\\d+}/original", original)
    srv.router.add_get("/api/v1/people/{id:[\\w-]+}/thumbnail", avatar)
    srv.router.add_post("/api/v1/import", v1_import)
    srv.router.add_get("/api/v1/{path:.+}", v1)
    srv.router.add_get("/thumb/{id:\\d+}", thumb)
    srv.router.add_get("/file/{id:\\d+}", original)
    srv.router.add_get("/api/{path:.+}", get)
    srv.router.add_post("/api/{path:.+}", post)
    srv.router.add_get("/avatar/{id:[\\w-]+}", avatar)
    srv.router.add_get("/login/{id}", login_ws)
    srv.router.add_post("/upload/{id}", upload)
    srv.router.add_post("/portrait/{id:[\\w-]+}", portrait)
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
    log.info("Siteloader %s bereit", VERSION)
    app.mqtt.start(loop)
    if app.state.get("api_key") is None and not app.state.get("api_seen"):
        app.state.update(api_seen=True)
        app.set_api_key(secrets.token_urlsafe(32))
    app.jobs.restore()
    app.importer.startup()
    tasks = [asyncio.ensure_future(app.jobs.loop()), asyncio.ensure_future(app.clock())]
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    # Nur anhalten, nicht abbrechen: die Warteschlange geht nach dem Neustart weiter
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await app.browser.stop()
    if app.mqtt.connected:
        app.mqtt.client.publish("siteloader/available", "offline", retain=True)
    await runner.cleanup()
    for site in app.sites.values():
        await site.close()


if __name__ == "__main__":
    asyncio.run(main())
