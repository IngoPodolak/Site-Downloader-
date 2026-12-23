"""Aufträge nacheinander abarbeiten: Laden, Import, Verschieben."""
import asyncio
import json
import logging
import os
import shutil
import tempfile
import time
import uuid

import aiohttp

from . import config, dates, hashing
from .importer import free_path, place, same_bytes
from .library import INFO, OLD_INFO, PICTURE, list_media, read_info, taken_of
from .site import LOCKED, PROTECTED, ApiError, AuthError, hls_cookies, parse_playlist

log = logging.getLogger("sd.jobs")
# Zwei Spuren laufen gleichzeitig: Laden von den Seiten und Arbeiten auf der eigenen Platte
LOCAL_JOBS = ("import", "move", "check", "apply", "undo", "index", "restore")      # brauchen keine Anmeldung
KNOWN_PAGES = 3       # so viele Seiten ohne Neues, dann ist der Rest schon da


class Cancelled(Exception):
    pass


class DiskFull(ApiError):
    pass


class Jobs:
    def __init__(self, app):
        self.app = app
        self.db = app.db
        self.queue = []
        self.running = []
        self.syncing = asyncio.Lock()   # Ordnerabgleich nie doppelt
        self.wake = asyncio.Event()
        self.known, self.listed = set(), set()

    @property
    def current(self):
        return self.running[0] if self.running else None

    # ------------------------------------------------------------ Warteschlange
    def add(self, kind, creator_id=None, title="", site="fansly", **args):
        for j in [*self.queue, *self.running]:
            if j.get("kind") == kind and j.get("creator_id") == creator_id and j.get("args") == args \
                    and j.get("site") == site:
                return j["id"]
        jid = self.db.run("INSERT INTO jobs(kind,creator_id,title,site,state,args) VALUES(?,?,?,?,'wartet',?)",
                          kind, creator_id, title, site, json.dumps(args)).lastrowid
        job = {"id": jid, "kind": kind, "creator_id": creator_id, "title": title, "site": site, "args": args}
        # Vom Nutzer angestoßenes Einsortieren wartet nicht auf lange Prüfungen
        at = next((n for n, j in enumerate(self.queue) if j["kind"] in ("check", "index")), len(self.queue)) \
            if kind in ("apply", "undo", "import", "move", "restore") else len(self.queue)
        self.queue.insert(at, job)
        self.wake.set()
        return jid

    def restore(self):
        """Nach einem Neustart oder Update mit der gespeicherten Warteschlange weitermachen."""
        self.db.run("DELETE FROM jobs WHERE state IN ('wartet','läuft') AND kind='check'")      # stellt der Import selbst wieder ein
        self.db.run("UPDATE jobs SET tries=tries+1 WHERE state='läuft'")
        self.db.run("UPDATE jobs SET state='wartet' WHERE state='läuft'")
        for r in self.db.all("SELECT * FROM jobs WHERE state='wartet' ORDER BY kind='index', id"):
            self.queue.append({**{k: r[k] for k in ("id", "kind", "creator_id", "title", "site")}, "args": json.loads(r["args"])})
        self.wake.set()

    def cancel(self, jid=None):
        """Einen Auftrag oder (ohne ID) alle abbrechen."""
        for j in [j for j in self.queue if jid in (None, j["id"])]:
            self.queue.remove(j)
            self.db.run("UPDATE jobs SET state='abgebrochen', finished=? WHERE id=?", int(time.time()), j["id"])
            if j["kind"] == "check":
                self.db.run("UPDATE imports SET state='unterbrochen' WHERE id=? AND state='prüfen'", j["args"]["import_id"])
        for j in self.running:
            if jid in (None, j["id"]):
                j["cancel"] = True
                if j.get("task"):
                    j["task"].cancel()

    def state(self):
        run = [{k: v for k, v in j.items() if k not in ("args", "cancel", "task")} for j in self.running]
        return {"current": run[0] if run else None, "running": run, "queue": [{k: j[k] for k in ("id", "kind", "creator_id", "title", "site")} for j in self.queue]}

    def owner_of(self, job):
        o = self.db.owner(job["creator_id"]) if job["creator_id"] else None
        return o["id"] if o else None

    def pick(self, local):
        """Nächster Auftrag dieser Spur. Am selben Darsteller arbeiten nie beide gleichzeitig."""
        busy = {self.owner_of(j) for j in self.running} - {None}
        for j in self.queue:
            if (j["kind"] in LOCAL_JOBS) == local and self.owner_of(j) not in busy:
                self.queue.remove(j)
                return j
        return None

    async def loop(self):
        await asyncio.gather(self.lane(False), self.lane(True))

    async def lane(self, local):
        while True:
            job = self.pick(local)
            if not job:
                self.wake.clear()
                await self.wake.wait()
                continue
            job.update(new=0, skipped=0, failed=0, locked=0, protected=0, bytes=0, phase="Vorbereiten", file=None, pct=None)
            self.running.insert(len(self.running) if local else 0, job)
            self.db.run("UPDATE jobs SET state='läuft', started=? WHERE id=?", int(time.time()), job["id"])
            state, msg = "fertig", None
            job["task"] = asyncio.ensure_future(getattr(self, "do_" + job["kind"])(job))
            try:
                msg = await job["task"]
                if job["failed"]:
                    state = "teilweise"
            except asyncio.CancelledError:
                if not job.get("cancel"):
                    raise
                state = "abgebrochen"
            except AuthError as err:
                state, msg = "fehler", str(err)
                # Ohne Anmeldung würden alle weiteren Lade-Aufträge ebenso scheitern
                if not await self.app.recover_login(self.app.sites[job["site"]]):
                    self.cancel_downloads(str(err), job["site"], "fehler")
                elif not job["args"].get("retried"):
                    self.queue.insert(0, {**{k: job[k] for k in ("kind", "creator_id", "title", "site")},
                                          "args": {**job["args"], "retried": True}, "id": self.db.run(
                        "INSERT INTO jobs(kind,creator_id,title,site,state,args) VALUES(?,?,?,?,'wartet',?)",
                        job["kind"], job["creator_id"], job["title"], job["site"],
                        json.dumps({**job["args"], "retried": True})).lastrowid})
            except DiskFull as err:
                state, msg = "fehler", str(err)
                self.cancel_downloads(str(err))
                self.app.notifier.send("space", "Speicher fast voll", str(err))
            except (ApiError, ValueError, OSError, aiohttp.ClientError, asyncio.TimeoutError) as err:
                state, msg = "fehler", str(err) or type(err).__name__
                log.warning("Auftrag %s: %s", job["title"], msg)
            except Exception as err:  # noqa: BLE001
                state, msg = "fehler", f"Unerwarteter Fehler: {err}"
                log.exception("Auftrag %s", job["title"])
            self.db.run("UPDATE jobs SET state=?,finished=?,new=?,skipped=?,failed=?,locked=?,protected=?,bytes=?,message=? WHERE id=?",
                        state, int(time.time()), job["new"], job["skipped"], job["failed"], job["locked"],
                        job["protected"], job["bytes"], msg, job["id"])
            self.db.run("DELETE FROM jobs WHERE id < (SELECT MAX(id) FROM jobs) - 500")
            self.running.remove(job)
            self.wake.set()                 # die andere Spur wartet vielleicht auf diesen Darsteller
            self.app.job_done(job, state)

    def cancel_downloads(self, reason, site=None, state="abgebrochen"):
        for j in [j for j in self.queue if j["kind"] not in LOCAL_JOBS and site in (None, j["site"])]:
            self.queue.remove(j)
            self.db.run("UPDATE jobs SET state=?, message=?, finished=? WHERE id=?", state, reason, int(time.time()), j["id"])

    # ------------------------------------------------------------ Laden
    async def do_refresh(self, job):
        job["phase"] = "Darsteller, Abos und Preise abrufen"
        n = await self.app.refresh_creators(self.app.sites[job["site"]])
        return f"{n} Darsteller"

    def begin(self, oid):
        self.loose = self.app.library.loose(oid)
        self.known = self.db.known_ids(oid)
        self.listed = {r["media_id"] for r in self.db.all("SELECT media_id FROM remote WHERE creator_id=?", oid)}

    async def do_creator(self, job):
        """Ein Seiten-Profil laden. Ordner und Medien gehören seinem Haupteintrag."""
        s, lib, p = self.app.settings, self.app.library, self.db.creator(job["creator_id"])
        if not p:
            raise ValueError("Darsteller nicht gefunden")
        o = self.db.owner(p["id"])
        full = bool(job["args"].get("full")) or not p["complete"]
        folder = await asyncio.to_thread(lib.ready, o)
        o = self.db.creator(o["id"])
        async with self.syncing:
            await asyncio.to_thread(lib.sync, o)
        self.begin(o["id"])
        # Seit dem letzten Lauf importiert und der Seite schon bekannt
        for n, r in list(self.loose.items()):
            key = next((k for k in (self.app.sites[x["site"]].prefix + n for x in self.db.profiles(o["id"])) if k in self.listed), None)
            if key and key not in self.known and await asyncio.to_thread(lib.claim, r, key, os.path.join(folder, lib.site_folder(o, r["kind"]))):
                self.known.add(key)
                self.loose = {k: v for k, v in self.loose.items() if v["id"] != r["id"]}
        opt, site, problems = {**s.data, **o["opts"]}, self.app.sites[p["site"]], []
        try:
            for area, phase, pages in site.areas(p, opt):
                job["phase"] = phase
                try:
                    await self.pages(job, site, o["id"], opt, folder, area, full, pages)
                except (AuthError, DiskFull):
                    raise
                except ApiError as err:         # ein gestörter Bereich hält die übrigen nicht auf
                    job["failed"] += 1
                    problems.append(f"{phase}: {err}")
        finally:
            lib.write_info(o["id"])
        now = int(time.time())
        self.db.save_creator(p["id"], last_run=now, **({} if job["failed"] else {"complete": 1}))
        self.db.save_creator(o["id"], last_run=now, **({"last_new": now} if job["new"] else {}))
        return "; ".join(problems) or None

    async def pages(self, job, site, cid, opt, folder, area, full, pages):
        quiet = 0
        async for page in pages:
            before, usable = job["new"] + job["failed"], 0
            for it in page:
                usable += await self.item(job, site, cid, it, opt, folder, area)
            # Seiten ganz ohne ladbare Medien sagen nichts aus und zählen deshalb nicht
            if usable:
                quiet = quiet + 1 if job["new"] + job["failed"] == before else 0
            if not full and quiet >= KNOWN_PAGES:
                await pages.aclose()
                return

    async def do_purchases(self, job):
        job["phase"] = "Käufe"
        site = self.app.sites[job["site"]]
        folder = os.path.join(self.app.settings.get("base_folder"), "Collections", site.label)
        cid = site.prefix + "collections"
        self.begin(cid)
        async for page in site.purchases():
            for it in page:
                # Schon beim Darsteller gesichert (z. B. aus den Nachrichten)
                if not isinstance(it, str):
                    o = self.db.owner(it.creator_id)
                    if self.db.one("SELECT 1 x FROM media WHERE creator_id=? AND media_id=?", o["id"] if o else it.creator_id,
                                   site.prefix + it.id):
                        job["skipped"] += 1
                        continue
                await self.item(job, site, cid, it, self.app.settings.data, folder, None)

    async def do_post(self, job):
        job["phase"] = "Einzelner Beitrag"
        site = self.app.sites[job["site"]]
        info, items = await site.post(job["args"]["post_id"])
        if not items:
            raise ValueError("Der Beitrag enthält keine Medien oder ist nicht zugänglich")
        if not self.db.creator(info["id"]):
            self.app.store_creator(site, info, manual=1)
        o = self.db.owner(info["id"])
        folder = await asyncio.to_thread(self.app.library.ready, o)
        self.begin(o["id"])
        for it in items:
            await self.item(job, site, o["id"], it, {**self.app.settings.data, **o["opts"]}, folder, "Timeline")
        self.app.library.write_info(o["id"])

    @staticmethod
    def target(opt, folder, area, kind):
        if opt["separate_messages" if area == "Messages" else "separate_timeline"]:
            folder = os.path.join(folder, area)
        return os.path.join(folder, {"image": "Pictures", "video": "Videos", "audio": "Audio"}[kind])

    async def have(self, job, site, cid, it, opt, folder, area):
        """Schon gesichert? Erkennt auch importierte Dateien, deren Name die Kennung enthält – ohne sie zu laden."""
        key = site.prefix + it.id
        if key not in self.listed:
            self.listed.add(key)
            self.db.run("INSERT OR IGNORE INTO remote VALUES(?,?)", cid, key)
        if key not in self.known:
            r = self.loose.get(it.id)
            if not r or not area or getattr(it, "preview", False) or (
                    getattr(it, "kind", r["kind"]) != r["kind"] and not r["path"].lower().endswith(".gif")):
                return False
            try:
                if not await asyncio.to_thread(self.app.library.claim, r, key, self.target(opt, folder, area, r["kind"]), getattr(it, "created", None)):
                    return False
            except OSError as err:
                log.warning("Vorhandene Datei nicht einsortiert: %s", err)
                return False
            self.known.add(key)
            self.loose = {k: v for k, v in self.loose.items() if v["id"] != r["id"]}
        job["skipped"] += 1
        return True

    async def item(self, job, site, cid, it, opt, folder, area):
        """Ein Medium laden. Rückgabe 1, wenn es für das Konto zugänglich ist."""
        closed = isinstance(it, str)
        if closed and it.id and await self.have(job, site, cid, it, opt, folder, area):
            return 0
        if it == PROTECTED:
            job["protected"] += 1
            return 0
        if closed or (it.preview and not opt["previews"]):
            job["locked"] += 1
            return 0
        key = site.prefix + it.id
        if await self.have(job, site, cid, it, opt, folder, area):
            return 1
        target = folder
        if area:
            target = self.target(opt, folder, area, it.kind)
            if it.preview and opt["separate_previews"]:
                target = os.path.join(target, "Previews")
        config.safe_path(target)
        os.makedirs(target, exist_ok=True)
        free = shutil.disk_usage(target).free
        if free < self.app.settings.get("min_free_gb") * 1e9:
            raise DiskFull(f"Nur noch {free / 1e9:.0f} GB frei – Downloads angehalten")
        job.update(file=hashing.file_name(it), pct=0)
        if it.ext == "m3u8":
            it.ext = "mp4"
            stream = True
        else:
            stream = False
        tmp = tempfile.mkdtemp(prefix=".laden-", dir=target)
        try:
            part = os.path.join(tmp, f"datei.{it.ext}")
            await (self.hls if stream else self.direct)(site, job, it.url, part)
            digest = await asyncio.to_thread(hashing.digest, part, it.kind)
            size = os.path.getsize(part)
            twin = self.db.by_hash(cid, digest) if opt["hash_dedupe"] else None
            if twin and not os.path.exists(twin["path"]):
                twin = None
            other = twin and twin["source"] == "andere"
            if other and it.kind == "image" and not await asyncio.to_thread(same_bytes, part, twin["path"]):
                twin = None                 # gleiches Motiv in anderer Qualität: beide behalten
            dest = os.path.join(target, hashing.file_name(it, digest))
            if twin and other:
                # Eine Datei aus „Andere Quelle“ gibt es doch auf der Seite: an den richtigen Platz umziehen
                if not os.path.exists(dest):
                    await asyncio.to_thread(place, twin["path"], dest, False)
                    self.db.run("UPDATE media SET path=?, media_id=?, source='geladen', taken=? WHERE id=?",
                                dest, key, it.created, twin["id"])
                job["skipped"] += 1
            elif twin:
                # Gleicher Inhalt liegt schon da (z. B. importiert): nur die Kennung merken
                if twin["media_id"]:
                    self.db.add_media(cid, key, digest, None, it.kind, 0, "doppelt", it.created)
                else:
                    self.db.run("UPDATE media SET media_id=? WHERE id=?", key, twin["id"])
                job["skipped"] += 1
            else:
                if not os.path.exists(dest):
                    os.rename(part, dest)
                    os.utime(dest, (it.created, it.created))
                ref = self.db.add_media(cid, key, digest, dest, it.kind, size, "geladen", it.created)
                job["new"] += 1
                job["bytes"] += size
                await self.app.gallery.thumb(ref)       # Vorschaubild, solange die Platte ohnehin läuft
            self.known.add(key)
        except (aiohttp.ClientError, asyncio.TimeoutError, ApiError, OSError, ValueError) as err:
            if isinstance(err, AuthError):
                raise
            job["failed"] += 1
            log.warning("Medium %s nicht geladen: %s", it.id, str(err) or type(err).__name__)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return 1

    async def fetch_to(self, site, url, path, cookies=None, progress=None):
        http = await site.client()
        for attempt in range(4):
            try:
                target = url
                for _ in range(5):
                    # Weiterleitungen selbst verfolgen: fremde Adressen dürfen die Anmeldung nicht bekommen
                    headers = site.headers(target)
                    if cookies and target == url:
                        headers["Cookie"] = cookies
                    r = await http.get(self.raw_url(target), headers=headers, allow_redirects=False)
                    if r.status not in (301, 302, 303, 307, 308):
                        break
                    r.release()
                    target = str(r.url.join(self.raw_url(r.headers["Location"])))
                else:
                    raise ApiError("Zu viele Weiterleitungen")
                async with r:
                    if r.status in (429, 500, 502, 503, 504) and attempt < 3:
                        await asyncio.sleep(5 * 2 ** attempt)
                        continue
                    if r.status != 200:
                        raise ApiError(f"Datei-Server antwortet mit Fehler {r.status}")
                    total, done = r.content_length or 0, 0
                    with open(path, "wb") as fh:
                        async for chunk in r.content.iter_chunked(1 << 20):
                            fh.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total)
                    if total and done != total:
                        raise ApiError("Datei unvollständig")
                    return
            except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, asyncio.TimeoutError):
                if attempt == 3:
                    raise
                await asyncio.sleep(3 * 2 ** attempt)

    @staticmethod
    def raw_url(url):
        from yarl import URL  # noqa: PLC0415
        return URL(url, encoded=True)       # Signatur nicht neu kodieren

    async def direct(self, site, job, url, path):
        def progress(done, total):
            job["pct"] = round(100 * done / total) if total else None
        await self.fetch_to(site, url, path, progress=progress)

    async def playlist(self, site, url, cookies):
        headers = {**site.headers(url), "Cookie": cookies}
        http = await site.client()
        async with http.get(self.raw_url(url), headers=headers) as r:
            if r.status != 200:
                raise ApiError(f"Videoliste nicht abrufbar (Fehler {r.status})")
            return parse_playlist(await r.text(), url)

    async def hls(self, site, job, url, path):
        cookies = hls_cookies(url)
        pl, sound = await self.playlist(site, url, cookies), None
        if pl["variants"]:
            _, best, sound = max(pl["variants"], key=lambda v: v[0])
            pl = await self.playlist(site, best, cookies)
        tracks = [pl] + ([await self.playlist(site, sound, cookies)] if sound else [])
        if any(t["encrypted"] for t in tracks):
            raise ApiError("Video ist kopiergeschützt – wird nicht geladen")
        if not pl["segments"]:
            raise ApiError("Videoliste ist leer")
        total, done = sum(len(t["segments"]) for t in tracks), 0
        sem, folder, inputs = asyncio.Semaphore(4), os.path.dirname(path), []

        async def one(seg, dest):
            nonlocal done
            async with sem:
                await self.fetch_to(site, seg, dest, cookies)
            done += 1
            job["pct"] = round(100 * done / total)

        for no, track in enumerate(tracks):
            parts = [os.path.join(folder, f"{no}-{i:05d}") for i in range(len(track["segments"]))]
            tasks = [asyncio.ensure_future(one(s, p)) for s, p in zip(track["segments"], parts)]
            try:
                await asyncio.gather(*tasks)
            finally:
                for t in tasks:
                    t.cancel()
            joined = os.path.join(folder, f"spur{no}")
            await asyncio.to_thread(self.join, parts, joined)
            inputs += ["-i", joined]
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-v", "error", "-y", *inputs, "-c", "copy", "-movflags", "+faststart", path,
            stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await proc.communicate()
        except asyncio.CancelledError:
            proc.kill()
            raise
        if proc.returncode:
            raise ApiError("Video konnte nicht zusammengesetzt werden: " + err.decode(errors="replace")[-200:])

    @staticmethod
    def join(parts, dest):
        with open(dest, "wb") as out:
            for p in parts:
                with open(p, "rb") as fh:
                    shutil.copyfileobj(fh, out, 1 << 20)
                os.unlink(p)

    # ------------------------------------------------------------ Import und Verschieben
    async def do_import(self, job):
        """Ordner unverändert übernehmen – nichts wird umbenannt, verschoben oder gelöscht."""
        folder, o, deep = config.safe_path(job["args"]["path"]), self.db.owner(job["creator_id"]), job["args"].get("deep")
        cid, lib = o["id"], self.app.library
        info = read_info(folder)
        if info and info["id"] != o["uid"] and self.db.one("SELECT 1 x FROM creators WHERE uid=?", info["id"]):
            raise ValueError("Dieser Ordner gehört schon zu einem anderen Darsteller")
        if o["folder"] and o["folder"] != folder and self.db.one(
                "SELECT 1 x FROM media WHERE creator_id=? AND path IS NOT NULL LIMIT 1", cid):
            raise ValueError("Dieser Darsteller hat schon einen Ordner mit Dateien. Bitte „Einsortieren“ benutzen")
        job["phase"] = "Dateien einlesen"
        files = await asyncio.to_thread(list_media, folder)
        have = {r["path"] for r in self.db.all("SELECT path FROM media WHERE creator_id=?", cid)}
        ids = self.db.known_ids(cid)
        old = (info or {}).get("dateien") or {}
        for n, path in enumerate(files):
            name = os.path.basename(path)
            job.update(file=name, pct=round(100 * n / len(files)))
            if n % 200 == 0:
                await asyncio.sleep(0)
            if path in have:
                job["skipped"] += 1
                continue
            mid, digest, kind = lib.media_key(cid, hashing.media_id_of(name)), hashing.hash_of_name(name), hashing.kind_of(name)
            if not digest and deep:
                try:
                    digest = await asyncio.to_thread(hashing.digest, path, kind)
                except Exception as err:  # noqa: BLE001 – beschädigte Dateien nur melden
                    log.info("Prüfsumme für %s nicht möglich: %s", name, err)
                    job["failed"] += 1
            size, note = os.path.getsize(path), old.get(os.path.relpath(path, folder))
            orig = note.get("originalname") if isinstance(note, dict) else None
            # Zweitkopie derselben Datei: ohne Kennung führen, damit der erste Eintrag erhalten bleibt
            self.db.add_media(cid, None if mid in ids else mid, digest, path, kind, size, "importiert", taken_of(path),
                              str(orig)[:300] if orig else None)
            if mid:
                ids.add(mid)
            job["new"] += 1
            job["bytes"] += size
        opts, subs = o["opts"], {e.lower() for e in os.listdir(folder)}
        if subs & {"pictures", "videos"}:
            opts["separate_timeline"] = False
        elif "timeline" in subs:
            opts["separate_timeline"] = True
        self.db.save_creator(cid, folder=folder, opts=opts, uid=(info or {}).get("id") or o["uid"] or uuid.uuid4().hex)
        lib.write_info(cid)
        self.add("index", title="Medien-Index", site="lokal")
        return f"Ordner übernommen: {len(files)} Dateien"

    async def do_check(self, job):
        msg = await self.app.importer.check(job, job["args"]["import_id"], bool(job["args"].get("resume")))
        if job["args"].get("auto"):         # von einer anderen App übergeben: gleich einsortieren
            imp = self.app.importer.need(job["args"]["import_id"])
            o = self.db.owner(imp["creator_id"])
            self.add("apply", o["id"], self.app.library.name(o), o["site"], import_id=imp["id"])
        return msg

    async def do_apply(self, job):
        return await self.app.importer.apply(job, job["args"]["import_id"])

    async def do_undo(self, job):
        return await self.app.importer.undo(job, job["args"]["import_id"])

    async def do_restore(self, job):
        """Vorhandene Sammlung anhand der Info-Dateien einlesen; auf der Platte ändert sich nichts."""
        lib, folder = self.app.library, job["args"]["folder"]
        job["phase"] = "Info-Dateien suchen"
        found, plain = await asyncio.to_thread(lib.find_infos, folder)
        problems, people = [], 0
        for n, (path, info) in enumerate(found):
            job.update(phase="Ordner einlesen", file=os.path.basename(path), pct=round(100 * n / len(found)))
            try:
                oid = lib.restore_entry(path, info)
            except ValueError as err:
                problems.append(str(err))
                job["failed"] += 1
                continue
            async with self.syncing:
                res = await asyncio.to_thread(lib.sync, self.db.creator(oid))
            people += 1
            job["new"] += res["new"]
        for site in self.app.sites.values():
            job["new"] += await asyncio.to_thread(lib.restore_purchases, site, os.path.join(folder, "Collections", site.label))
        self.add("index", title="Medien-Index", site="lokal")
        text = f"{people} Darsteller und {job['new']} Dateien eingelesen"
        if plain:
            text += f"; ohne Info-Datei: {', '.join(plain[:10])}"
        return "; ".join([text, *problems[:10]])

    async def do_index(self, job):
        """Umbenannte Ordner und veränderte Dateien erkennen, danach fehlende Vorschaubilder erzeugen."""
        job["phase"] = "Ordner abgleichen"
        lib, sums = self.app.library, {"new": 0, "gone": 0, "moved": 0, "dated": 0}
        await asyncio.to_thread(lib.check_all, 0)
        for r in self.db.all("SELECT id FROM creators WHERE owner IS NULL AND folder IS NOT NULL"):
            async with self.syncing:
                if r["id"] in lib.busy():           # wird gerade geladen und dabei selbst abgeglichen
                    continue
                res = await asyncio.to_thread(lib.sync, self.db.creator(r["id"]))
            for k in res:
                sums[k] += res[k]
            if any(res.values()):
                lib.write_info(r["id"])
        job["phase"] = "Daten bestimmen"
        for oid, n in (await asyncio.to_thread(dates.fill, self.db)).items():
            sums["dated"] += n
            await asyncio.to_thread(lib.write_info, oid)
        msg = await self.app.gallery.index(job)
        extra = [f"{sums[k]} {t}" for k, t in (("new", "neu gefunden"), ("moved", "verschoben"), ("gone", "nicht mehr da"), ("dated", "Daten geschätzt")) if sums[k]]
        return ", ".join([msg, *extra])

    async def do_move(self, job):
        """Bereits vorhandene Dateien in den neuen Ordner mitnehmen; nie überschreiben."""
        old, new = job["args"]["old"], config.safe_path(job["args"]["new"])
        job["phase"] = "Dateien verschieben"
        rows = self.db.all("SELECT id, path, size FROM media WHERE creator_id=? AND path IS NOT NULL",
                           job["creator_id"])
        rows = [r for r in rows if r["path"].startswith(old + os.sep)]
        for n, r in enumerate(rows):
            dest = os.path.join(new, os.path.relpath(r["path"], old))
            job.update(file=os.path.basename(dest), pct=round(100 * n / len(rows)))
            if not os.path.exists(r["path"]):
                job["skipped"] += 1
                continue
            dest = free_path(dest)
            await asyncio.to_thread(place, r["path"], dest, False)
            self.db.run("UPDATE media SET path=? WHERE id=?", dest, r["id"])
            job["new"] += 1
            job["bytes"] += r["size"]
        if not await asyncio.to_thread(list_media, old):
            for name in (INFO, OLD_INFO, PICTURE):      # Kennung zieht mit um
                try:
                    os.unlink(os.path.join(old, name))
                except FileNotFoundError:
                    pass
        for base, _, _ in sorted(os.walk(old), key=lambda x: -len(x[0])):
            try:
                os.rmdir(base)              # nur leere Ordner
            except OSError:
                pass
        self.app.library.write_info(job["creator_id"])
        return f"{job['new']} Dateien verschoben"
