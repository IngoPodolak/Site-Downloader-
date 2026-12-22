"""Import mit Prüfliste: erst jede Datei genau vergleichen, dann einsortieren – mit Rückgängig."""
import asyncio
import logging
import os
import re
import shutil
import time

from . import config, hashing
from .library import OTHER, list_media, safe_name, taken_of
from .upload import is_upload

log = logging.getLogger("sd.import")


def same_bytes(a, b):
    """Byte für Byte vergleichen."""
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    with open(a, "rb") as x, open(b, "rb") as y:
        while True:
            p, q = x.read(1 << 20), y.read(1 << 20)
            if p != q:
                return False
            if not p:
                return True


def new_name(path, person, names):
    """„Darstellername - Originalname“, ohne den Namen doppelt zu führen."""
    stem, ext = os.path.splitext(os.path.basename(path))
    for n in sorted({x for x in names if x}, key=len, reverse=True):
        words = re.findall(r"[^\W_]+", n)
        if len("".join(words)) < 3:
            continue
        pattern = r"(?<![^\W_])" + r"[\W_]*".join(map(re.escape, words)) + r"(?![^\W_])"

        def gap(m):
            left, right = stem[:m.start()], stem[m.end():]
            around = re.search(r"[\s_\-.,()\[\]]*$", left)[0] + re.match(r"[\s_\-.,()\[\]]*", right)[0]
            return "\0" if left.strip() and right.strip() and around else ""
        stem = re.sub(pattern, gap, stem, flags=re.I)
        stem = re.sub(r"[\s_\-.,()\[\]]*\0[\s_\-.,()\[\]]*",
                      lambda m: " - " if " - " in m[0] else "_" if "_" in m[0] else " ", stem)
    stem = safe_name(stem, 150).strip(" _-.,")
    return f"{person} - {stem}{ext.lower()}" if stem else f"{person}{ext.lower()}"


def free_path(path):
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{stem} ({n}){ext}"
        n += 1
    return path


def place(src, dest, copy):
    """Datei sicher an ihren neuen Ort bringen; die Quelle verschwindet erst nach vollständiger Kopie."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if not copy:
        try:
            os.rename(src, dest)
            return
        except OSError:
            pass                                    # anderes Laufwerk
    tmp = os.path.join(os.path.dirname(dest), ".import-" + os.path.basename(dest)[-80:])
    try:
        shutil.copy2(src, tmp)
        if not same_bytes(src, tmp):
            raise OSError("Kopie stimmt nicht mit der Quelle überein")
        os.rename(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    if not copy:
        os.unlink(src)


async def whole(step):
    """Eine angefangene Datei immer zu Ende bringen, auch wenn der Auftrag gerade abgebrochen wird."""
    task = asyncio.ensure_future(step)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.wait([task])
        raise


class Importer:
    def __init__(self, app):
        self.app = app
        self.db = app.db

    # ------------------------------------------------------------ Was schon in der Liste steht
    def busy(self):
        jobs = self.app.jobs
        return {j["args"].get("import_id") for j in [*jobs.queue, *jobs.running]}

    def applied(self, iid):
        return self.db.one("SELECT 1 x FROM import_files WHERE import_id=? AND state IN ('übernommen','gelöscht') LIMIT 1", iid)

    def open_import(self, path, flat=False):
        return self.db.one("SELECT * FROM imports WHERE source=? AND flat=? AND state NOT IN ('fertig','rückgängig') ORDER BY id DESC",
                           path, int(bool(flat)))

    def listed(self, path, flat=False):
        """„offen“: wartet schon in der Liste. „fertig“: schon importiert und seitdem nichts Neues im Ordner."""
        if self.open_import(path, flat):
            return "offen"
        done = self.db.one("SELECT * FROM imports WHERE source=? AND flat=? AND state='fertig' ORDER BY id DESC", path, int(bool(flat)))
        if not done:
            return None
        states = ["vorhanden", *(["übernommen"] if done["action"] == "copy" else [])]
        known = {(r["path"], r["size"]) for r in self.db.all(
            f"SELECT path, size FROM import_files WHERE import_id=? AND state IN ({','.join('?' * len(states))})", done["id"], *states)}
        return "fertig" if all((f, os.path.getsize(f)) in known for f in list_media(path, bool(flat))) else None

    def remove(self, iid):
        self.db.run("DELETE FROM import_files WHERE import_id=?", iid)
        self.db.run("DELETE FROM imports WHERE id=?", iid)

    def resume(self, imp):
        o = self.db.owner(imp["creator_id"])
        if o:
            self.set(imp["id"], state="prüfen")
            self.app.jobs.add("check", o["id"], self.app.library.name(o), o["site"], import_id=imp["id"], resume=True)

    def startup(self):
        """Nach einem Neustart: doppelt gelistete Ordner zusammenführen und offene Prüfungen fortsetzen."""
        seen = {}
        for r in self.db.all("SELECT i.*, (SELECT COUNT(*) FROM import_files f WHERE f.import_id=i.id AND f.state!='wartet') done "
                             "FROM imports i WHERE state IN ('prüfen','bereit','unterbrochen') ORDER BY done DESC, id"):
            key = (r["source"], r["flat"])
            if key in seen and not self.applied(r["id"]):
                if r["state"] == "prüfen" and seen[key]["state"] == "unterbrochen":
                    self.set(seen[key]["id"], state="prüfen")
                self.remove(r["id"])
            else:
                seen.setdefault(key, r)
        for r in self.db.all("SELECT * FROM imports WHERE state='prüfen' ORDER BY id"):
            self.resume(r)

    def create(self, item, action, del_dupes, auto=False):
        c = self.db.owner(item["creator_id"])
        path = config.safe_path(item["path"])
        if is_upload(path):             # nur eine Kopie: das Original liegt weiter auf dem Gerät
            action, del_dupes = "move", True
        old = self.open_import(path, item.get("flat"))
        if old:
            # Derselbe Ordner steht schon in der Liste: nicht noch einmal aufnehmen, bei anderer Zuordnung ersetzen
            if old["creator_id"] == c["id"] or self.applied(old["id"]):
                if old["state"] != "bereit" and old["id"] not in self.busy() and not self.applied(old["id"]):
                    self.resume(old)
                return None
            if old["id"] in self.busy():
                raise ValueError(f"„{os.path.basename(path)}“ wird gerade schon für einen anderen Darsteller geprüft")
            self.remove(old["id"])
        iid = self.db.run("INSERT INTO imports(creator_id,source,flat,action,del_dupes,state,created) VALUES(?,?,?,?,?,'prüfen',?)",
                          c["id"], path, int(bool(item.get("flat"))), action, int(bool(del_dupes)), int(time.time())).lastrowid
        self.app.jobs.add("check", c["id"], self.app.library.name(c), c["site"], import_id=iid, **({"auto": True} if auto else {}))
        return iid

    def need(self, iid, *states):
        imp = self.db.one("SELECT * FROM imports WHERE id=?", int(iid))
        if not imp or (states and imp["state"] not in states):
            raise ValueError("Dieser Import ist dafür gerade nicht bereit")
        return imp

    def set(self, iid, **vals):
        self.db.run(f"UPDATE imports SET {','.join(k + '=?' for k in vals)} WHERE id=?", *vals.values(), iid)

    def mark(self, fid, **vals):
        self.db.run(f"UPDATE import_files SET {','.join(k + '=?' for k in vals)} WHERE id=?", *vals.values(), fid)

    def overview(self):
        # Offene Importe immer zeigen, von den erledigten nur die letzten
        rows = self.db.all("SELECT * FROM imports WHERE state NOT IN ('fertig','rückgängig') OR id IN "
                           "(SELECT id FROM imports WHERE state IN ('fertig','rückgängig') ORDER BY id DESC LIMIT 30) ORDER BY id DESC")
        for r in rows:
            r["upload"] = is_upload(r["source"])
            r["counts"] = {x["state"]: x["n"] for x in self.db.all(
                "SELECT state, COUNT(*) n FROM import_files WHERE import_id=? GROUP BY state", r["id"])}
        return rows

    def files(self, iid, state="", offset=0):
        where, args = "import_id=?", [int(iid)]
        if state:
            where, args = where + " AND state=?", args + [state]
        return self.db.all(f"SELECT * FROM import_files WHERE {where} ORDER BY id LIMIT 200 OFFSET ?", *args, int(offset))

    # ------------------------------------------------------------ Schritt 1: Prüfen
    async def check(self, job, iid, resume=False):
        """Alle Dateien vergleichen; „resume“ behält, was vor einer Unterbrechung schon geprüft war."""
        imp = self.need(iid)
        if self.applied(iid):
            raise ValueError("Dieser Import wurde schon übernommen")
        self.set(iid, state="prüfen", message=None)
        self.db.run("DELETE FROM import_files WHERE import_id=?" + (" AND state IN ('wartet','fehler')" if resume else ""), iid)
        o = self.db.owner(imp["creator_id"])
        def collect():
            found = list_media(imp["source"], bool(imp["flat"]))
            have = {r["path"] for r in self.db.all("SELECT path FROM import_files WHERE import_id=?", iid)}
            self.db.many("INSERT INTO import_files(import_id,path,size,kind,state) VALUES(?,?,?,?,'wartet')",
                         [(iid, f, os.path.getsize(f), hashing.kind_of(f)) for f in found if f not in have])
            return found
        files = await asyncio.to_thread(collect)
        job["phase"] = "Dateien vergleichen"
        try:
            todo = self.db.all("SELECT * FROM import_files WHERE import_id=? AND state='wartet' ORDER BY id", iid)
            for n, f in enumerate(todo, max(0, len(files) - len(todo))):
                job.update(file=os.path.basename(f["path"]), pct=round(100 * n / max(1, len(files))))
                try:
                    vals = await asyncio.to_thread(self.examine, o, iid, f)
                except Exception as err:  # noqa: BLE001 – eine kaputte Datei hält die Liste nicht auf
                    vals = {"state": "fehler", "message": str(err)[:200] or type(err).__name__}
                    job["failed"] += 1
                self.mark(f["id"], **vals)
                job["new" if vals["state"] == "neu" else "skipped"] += 1
        except asyncio.CancelledError:
            if job.get("cancel"):                   # beim Beenden der App bleibt die Prüfung offen und läuft danach weiter
                self.set(iid, state="unterbrochen")
            raise
        self.set(iid, state="bereit")
        return f"{len(files)} Dateien geprüft"

    def same_file(self, o, f):
        """Gleich große Dateien Byte für Byte vergleichen, über alle Darsteller hinweg."""
        path = f["path"]
        for m in self.db.all("SELECT m.path, c.display, c.username, m.creator_id FROM media m LEFT JOIN creators c ON c.id=m.creator_id "
                             "WHERE m.size=? AND m.path IS NOT NULL", f["size"]):
            if os.path.exists(m["path"]) and not os.path.samefile(path, m["path"]) and same_bytes(path, m["path"]):
                where = "" if m["creator_id"] == o["id"] else f"bei {m['display'] or m['username']}"
                return {"state": "vorhanden", "twin": m["path"], "message": where or None}
        return None

    def examine(self, o, iid, f):
        path = f["path"]
        if self.db.one("SELECT 1 x FROM media WHERE path=?", path):
            return {"state": "eigene", "message": "gehört schon zur Sammlung"}
        same = self.same_file(o, f)
        if same:
            return same
        # 2. Doppelte innerhalb der Importliste
        for x in self.db.all("SELECT id, path FROM import_files WHERE import_id=? AND size=? AND id<? AND state IN ('neu','aehnlich')",
                             iid, f["size"], f["id"]):
            if same_bytes(path, x["path"]):
                return {"state": "vorhanden", "twin": x["path"], "twin_file": x["id"], "message": "doppelt in dieser Liste"}
        # 3. Gleicher Inhalt in anderer Datei (z. B. andere Qualität): melden, nie automatisch löschen
        digest, more = hashing.digest(path, f["kind"]), {}
        if path.lower().endswith(".gif") and hashing.is_mp4(path):
            more = {"kind": "video"}
        m = self.db.by_hash(o["id"], digest) or (self.near(o["id"], digest) if f["kind"] == "image" and not more else None)
        if m:
            return {"state": "aehnlich", "twin": m["path"], "hash": digest, "message": "gleiches Motiv, andere Datei", **more}
        return {"state": "neu", "take": 1, "hash": digest, "target": self.target(o, path), **more}

    def near(self, oid, digest):
        """Fast gleiches Bild (andere Größe oder Qualität): höchstens 8 von 256 Merkmalen verschieden."""
        want = int(digest, 16)
        for m in self.db.all("SELECT path, hash FROM media WHERE creator_id=? AND kind='image' AND path IS NOT NULL AND hash IS NOT NULL", oid):
            if len(m["hash"]) == 64 and (int(m["hash"], 16) ^ want).bit_count() <= 8:
                return m
        return None

    def target(self, o, path):
        """Zielordner relativ zum Darsteller-Ordner samt neuem Dateinamen."""
        lib, name = self.app.library, os.path.basename(path)
        if name.lower().endswith(".gif") and os.path.isfile(path) and hashing.is_mp4(path):
            name = name[:-4] + ".mp4"                   # ist in Wahrheit ein Video
        names = [o["display"], o["username"], *o["aliases"], *(p[k] for p in self.db.profiles(o["id"]) for k in ("username", "display"))]
        key = lib.media_key(o["id"], hashing.media_id_of(name)) or lib.site_key(o["id"], name)
        folder = OTHER
        # Mit Kennung der Seite: nur dann „Andere Quelle“, wenn die Seite sie nachweislich nicht (mehr) hat
        if key and lib.on_site(o["id"], key) is not False:
            folder = lib.site_folder(o, hashing.kind_of(name))
        return os.path.join(folder, new_name(name, lib.name(o), names))

    # ------------------------------------------------------------ Schritt 2: Übernehmen
    async def apply(self, job, iid):
        imp = self.need(iid)
        lib, o = self.app.library, self.db.owner(imp["creator_id"])
        folder = await asyncio.to_thread(lib.ready, o)
        self.set(iid, state="läuft")
        job["phase"] = "Einsortieren"
        copy = imp["action"] == "copy"
        rows = self.db.all("SELECT * FROM import_files WHERE import_id=? AND take=1 AND state IN ('neu','aehnlich') ORDER BY id", iid)
        find_dupes = lambda: self.db.all("SELECT * FROM import_files WHERE import_id=? AND state='vorhanden' ORDER BY id", iid) if imp["del_dupes"] else []  # noqa: E731
        dupes = find_dupes()
        try:
            for n, f in enumerate(rows):
                job.update(file=os.path.basename(f["path"]), pct=round(100 * n / max(1, len(rows) + len(dupes))))
                if copy and shutil.disk_usage(folder).free - f["size"] < self.app.settings.get("min_free_gb") * 1e9:
                    raise ValueError("Nicht genug freier Speicher zum Kopieren")
                try:
                    if os.path.getsize(f["path"]) != f["size"]:
                        raise OSError("Datei hat sich seit der Prüfung geändert")
                    # Seit der Prüfung dazugekommen, z. B. derselbe Ordner in einem zweiten Import
                    same = await asyncio.to_thread(self.same_file, o, f)
                    if same:
                        self.mark(f["id"], take=0, target=None, **same)
                        continue
                    rel = f["target"] or self.target(o, f["path"])
                    dest, taken = free_path(os.path.join(folder, rel)), taken_of(f["path"])
                    await whole(self.store(job, o, f, dest, rel, folder, taken, copy))
                except OSError as err:
                    self.mark(f["id"], state="fehler", message=str(err)[:200])
                    job["failed"] += 1
            dupes = find_dupes()
            for f in dupes:
                job.update(file=os.path.basename(f["path"]))
                try:
                    await asyncio.to_thread(self.drop, f)
                    self.mark(f["id"], state="gelöscht")
                    job["skipped"] += 1
                except OSError as err:
                    self.mark(f["id"], message=str(err)[:200])
                    job["failed"] += 1
            if not copy:
                for base, _, _ in sorted(os.walk(imp["source"]), key=lambda x: -len(x[0])):
                    if base != imp["source"] and not base.startswith(folder):
                        try:
                            os.rmdir(base)          # nur leere Unterordner
                        except OSError:
                            pass
                if is_upload(imp["source"]):
                    try:
                        os.rmdir(imp["source"])     # leerer Eingangsordner (Ähnliches bliebe liegen)
                    except OSError:
                        pass
        except BaseException:
            self.set(iid, state="unterbrochen")
            lib.write_info(o["id"])
            raise
        self.set(iid, state="fertig")
        await asyncio.to_thread(lib.write_info, o["id"])
        self.app.jobs.add("index", title="Medien-Index", site="lokal")
        return f"{job['new']} übernommen, {job['skipped']} Doppelte gelöscht" if dupes else f"{job['new']} übernommen"

    async def store(self, job, o, f, dest, rel, folder, taken, copy):
        """Eine Datei einsortieren und eintragen."""
        lib = self.app.library
        for wait in (2, 5, 15, 30, None):
            try:
                await asyncio.to_thread(place, f["path"], dest, copy)
                break
            except BlockingIOError:                 # Speicher gerade überlastet: später noch einmal
                if wait is None or job.get("cancel"):
                    raise
                await asyncio.sleep(wait)
        key = lib.media_key(o["id"], hashing.media_id_of(os.path.basename(f["path"]))) or lib.site_key(o["id"], f["path"])
        if key and self.db.one("SELECT 1 x FROM media WHERE creator_id=? AND media_id=?", o["id"], key):
            key = None
        ref = self.db.add_media(o["id"], key, f["hash"], dest, f["kind"], f["size"],
                                "andere" if rel.startswith(OTHER + os.sep) else "importiert", taken,
                                os.path.basename(f["path"]))
        self.mark(f["id"], state="übernommen", media_ref=ref, target=os.path.relpath(dest, folder), message=None)
        job["new"] += 1
        job["bytes"] += f["size"]

    def twin_path(self, f):
        """Aktueller Ort der Datei, mit der ein Doppelter übereinstimmt."""
        if f["twin_file"]:
            x = self.db.one("SELECT media_ref FROM import_files WHERE id=?", f["twin_file"])
            m = self.db.one("SELECT path FROM media WHERE id=?", x["media_ref"]) if x and x["media_ref"] else None
            return m["path"] if m else None
        return f["twin"]

    def drop(self, f):
        """Doppelten löschen – aber nur, wenn die andere Datei jetzt wirklich da und Byte für Byte gleich ist."""
        twin = self.twin_path(f)
        if not twin or not os.path.isfile(twin):
            raise OSError("Vergleichsdatei nicht gefunden, nicht gelöscht")
        if os.path.samefile(f["path"], twin) or not same_bytes(f["path"], twin):
            raise OSError("Dateien stimmen nicht mehr überein, nicht gelöscht")
        os.unlink(f["path"])

    # ------------------------------------------------------------ Rückgängig
    async def undo(self, job, iid):
        imp = self.need(iid)
        job["phase"] = "Import zurücknehmen"
        self.set(iid, state="läuft")
        rows = self.db.all("SELECT * FROM import_files WHERE import_id=? AND state IN ('gelöscht','übernommen') "
                           "ORDER BY state='übernommen', id", iid)       # zuerst Gelöschte aus ihrem Zwilling wiederherstellen
        for n, f in enumerate(rows):
            job.update(file=os.path.basename(f["path"]), pct=round(100 * n / len(rows)))
            try:
                await asyncio.to_thread(self.revert, imp, f)
                self.mark(f["id"], state="zurück", message=None)
                job["new"] += 1
            except OSError as err:
                self.mark(f["id"], message=str(err)[:200])
                job["failed"] += 1
        self.set(iid, state="unterbrochen" if job["failed"] else "rückgängig")
        await asyncio.to_thread(self.app.library.write_info, imp["creator_id"])
        return f"{job['new']} Dateien zurückgenommen"

    def revert(self, imp, f):
        if f["state"] == "gelöscht":
            twin = self.twin_path(f)
            if os.path.exists(f["path"]):
                raise OSError("Am alten Ort liegt schon eine Datei")
            if not twin or not os.path.isfile(twin):
                raise OSError("Vergleichsdatei nicht gefunden")
            place(twin, f["path"], True)
            return
        m = self.db.one("SELECT * FROM media WHERE id=?", f["media_ref"])
        if not m or not m["path"] or not os.path.isfile(m["path"]):
            raise OSError("Importierte Datei nicht mehr gefunden")
        if imp["action"] == "copy":
            if not os.path.isfile(f["path"]) or not same_bytes(f["path"], m["path"]):
                raise OSError("Ursprüngliche Datei fehlt oder ist anders – Kopie bleibt")
            os.unlink(m["path"])
        else:
            if os.path.exists(f["path"]):
                raise OSError("Am alten Ort liegt schon eine Datei")
            place(m["path"], f["path"], False)
        self.db.run("DELETE FROM media WHERE id=?", m["id"])
