"""Sammlung auf der Platte: Ordner je Darsteller, versteckte Info-Datei, umbenannte Ordner und Abgleich.

In jedem Darsteller-Ordner liegt die versteckte Datei „.siteloader.json“. Sie enthält eine feste Kennung, Name,
Pseudonyme, verknüpfte Profile und zu jeder Datei Herkunft und ursprünglichen Namen. An der Kennung erkennt die App
einen Ordner wieder, auch wenn er umbenannt oder verschoben wurde.
"""
import io
import json
import logging
import os
import re
import shutil
import threading
import time
import unicodedata
import uuid

from PIL import Image, ImageOps

from . import config, hashing

log = logging.getLogger("sd.library")
INFO = ".siteloader.json"
PICTURE = ".siteloader-bild.webp"        # selbst gewähltes Profilbild, übersteht so eine Neuinstallation
OLD_INFO = ".site-downloader.json"      # Name bis Version 0.5, wird beim nächsten Schreiben ersetzt
OTHER = "Andere Quelle"
SUBDIRS = {"timeline", "messages", "stories", "pictures", "videos", "audio", "collections", OTHER.lower()}


def safe_name(text, limit=80):
    """Als Datei- oder Ordnername unter Windows und Linux erlaubt, ohne Emojis und Steuerzeichen."""
    text = unicodedata.normalize("NFC", str(text or ""))
    text = "".join(ch for ch in text if unicodedata.category(ch)[0] in "LNPZ" or unicodedata.category(ch) == "Mn")
    text = re.sub(r'[<>:"/\\|?*]', "", text)
    return re.sub(r"\s+", " ", text)[:limit].strip(" .")


def alias_text(aliases):
    names = [n for n in (re.sub(r"[(),]", "", safe_name(a, 40)).strip() for a in aliases) if n]
    text = ""
    for n in names:                                 # sehr lange Listen kürzen; vollständig stehen sie in der Info-Datei
        if len(text) + len(n) > 100:
            break
        text += (", " if text else "") + n
    return f" ({text})" if text else ""


def list_media(folder, flat=False):
    out = []
    for base, dirs, names in os.walk(folder):
        dirs[:] = [] if flat else [d for d in dirs if not d.startswith(".")]
        out += [os.path.join(base, n) for n in names if not n.startswith(".") and hashing.kind_of(n)]
    return sorted(out)


def read_info(folder):
    for name in (INFO, OLD_INFO):
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("id"), str):
                return data
        except (OSError, ValueError):
            pass
    return None


def taken_of(path):
    """Aufnahmedatum aus dem Dateinamen, sonst Änderungsdatum."""
    m = re.search(r"(?<!\d)(20[0-3]\d)[-_.]?([01]\d)[-_.]?([0-3]\d)(?!\d)", os.path.basename(path))
    if m:
        try:
            return int(time.mktime((int(m[1]), int(m[2]), int(m[3]), 12, 0, 0, 0, 0, -1)))
        except (ValueError, OverflowError):
            pass
    return int(os.path.getmtime(path))


class Library:
    def __init__(self, app):
        self.app = app
        self.db = app.db
        self.checked = 0
        self.making = threading.Lock()

    # ------------------------------------------------------------ Namen und Ordner
    def name(self, o):
        """Darstellername für Dateien und Anzeige."""
        return safe_name(o["display"]) or safe_name(o["username"]) or o["id"]

    def default_folder(self, o):
        site = self.app.sites.get(o["site"])
        if site:
            name = re.sub(r"[^\w.-]", "_", o["username"] or o["id"]).strip(".") or o["id"]
            # Ohne Zusatz könnten zwei Seiten denselben Ordner benutzen, deshalb hat OnlyFans ihn immer
            if self.app.settings.get("folder_suffix") or site.key != "fansly":
                name += site.suffix
        else:
            name = self.name(o)
        return os.path.join(self.app.settings.get("base_folder"), name + alias_text(o["aliases"]))

    def folder(self, o):
        return o["folder"] or self.default_folder(o)

    def base(self):
        """Standard-Ordner anlegen – aber nicht, wenn sein Speicher gerade fehlt."""
        with self.making:                           # Download und Import können gleichzeitig hier ankommen
            base = self.app.settings.get("base_folder")
            if not os.path.isdir(base):
                if self.app.state.get("base_seen") == base or not os.path.isdir(os.path.dirname(base)):
                    raise ValueError(f"Der Standard-Ordner {base} ist nicht erreichbar – ist der Speicher verbunden?")
                os.mkdir(base)
            if self.app.state.get("base_seen") != base:
                self.app.state.update(base_seen=base)
        return base

    def ready(self, o):
        """Ordner für neue Dateien vorbereiten; niemals an einen verschwundenen Ort schreiben."""
        o = self.locate(o)
        has = self.db.one("SELECT 1 x FROM media WHERE creator_id=? AND path IS NOT NULL LIMIT 1", o["id"])
        if o["folder"] and has and not os.path.isdir(o["folder"]):
            raise ValueError(f"Ordner nicht gefunden: {o['folder']}. Wurde er verschoben, oder ist der Speicher nicht verbunden?")
        path = config.safe_path(self.folder(o))
        if path.startswith(self.app.settings.get("base_folder") + os.sep):
            self.base()
        os.makedirs(path, exist_ok=True)
        if o["folder"] != path or not o["uid"]:
            self.db.save_creator(o["id"], folder=path, uid=o["uid"] or uuid.uuid4().hex)
        self.write_info(o["id"], with_files=False)
        return path

    # ------------------------------------------------------------ Info-Datei
    # ------------------------------------------------------------ Eigenes Profilbild
    @staticmethod
    def portrait_path(oid):
        return f"{config.DATA_DIR}/portraits/{oid}.webp"

    def set_portrait(self, o, data):
        """Eigenes Bild speichern; ohne Bild gilt wieder das der Seite."""
        path = self.portrait_path(o["id"])
        if data is None:
            for p in (path, os.path.join(o["folder"] or "", PICTURE) if o["folder"] else path):
                if os.path.exists(p):
                    os.unlink(p)
            self.db.save_creator(o["id"], portrait=None)
            return
        try:
            with Image.open(io.BytesIO(data)) as img:
                if img.width * img.height > 40_000_000:
                    raise ValueError("Das Bild ist zu groß")
                img = ImageOps.fit(ImageOps.exif_transpose(img).convert("RGB"), (400, 400))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                img.save(path + ".tmp", "WEBP", quality=85)
        except OSError as err:
            raise ValueError("Das ist kein lesbares Bild") from err
        os.replace(path + ".tmp", path)
        self.db.save_creator(o["id"], portrait=int(time.time()))
        self.keep_portrait(self.db.creator(o["id"]), True)

    def keep_portrait(self, o, fresh=False):
        """Kopie im Ordner des Darstellers ablegen."""
        if o["portrait"] and o["folder"] and os.path.isdir(o["folder"]):
            dest = os.path.join(o["folder"], PICTURE)
            if fresh or not os.path.exists(dest):
                try:
                    shutil.copyfile(self.portrait_path(o["id"]), dest)
                except OSError as err:
                    log.warning("Profilbild in %s nicht gespeichert: %s", o["folder"], err)

    def write_info(self, oid, with_files=True):
        o = self.db.creator(oid)
        if not o or not o["folder"] or not os.path.isdir(o["folder"]):
            return
        self.keep_portrait(o)
        old = read_info(o["folder"])
        if not with_files and old and old["id"] == o["uid"]:
            return
        files = {}
        for r in self.db.all("SELECT * FROM media WHERE creator_id=? AND path IS NOT NULL ORDER BY path", oid):
            if r["path"].startswith(o["folder"] + os.sep):
                files[os.path.relpath(r["path"], o["folder"])] = {k: v for k, v in {
                    "herkunft": r["source"], "medien_id": r["media_id"], "originalname": r["orig"],
                    "pruefsumme": r["hash"], "groesse": r["size"], "aufgenommen": r["taken"], "geschaetzt": True if r["guessed"] else None}.items() if v is not None}
        data = {"hinweis": "Von der App Siteloader. An dieser Datei wird der Ordner erkannt, bitte nicht löschen.",
                "id": o["uid"], "eintrag": o["id"], "automatik": bool(o["auto"]), "optionen": o["opts"], "name": o["display"] or o["username"], "pseudonyme": o["aliases"],
                "profile": [{"seite": p["site"], "id": self.app.sites[p["site"]].raw_id(p["id"]), "name": p["username"]}
                            for p in self.db.profiles(oid)], "dateien": files}
        path = os.path.join(o["folder"], INFO)
        if old == data and os.path.exists(path):
            return
        try:
            with open(path + ".neu", "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1)
            os.replace(path + ".neu", path)
            if os.path.exists(os.path.join(o["folder"], OLD_INFO)):
                os.unlink(os.path.join(o["folder"], OLD_INFO))
        except OSError as err:
            log.warning("Info-Datei in %s nicht geschrieben: %s", o["folder"], err)

    # ------------------------------------------------------------ Vorhandene Sammlung einlesen
    @staticmethod
    def find_infos(base):
        """Darsteller-Ordner mit Info-Datei bis vier Ebenen tief und Ordner der ersten Ebene ohne eine."""
        found, plain = [], []

        def walk(folder, depth):
            info, hit = read_info(folder), False
            if info:
                found.append((folder, info))
                return True
            if depth < 4:
                for e in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
                    if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name != "Collections":
                        inner = walk(e.path, depth + 1)
                        hit = hit or inner
                        if not inner and depth == 0 and list_media(e.path):
                            plain.append(e.name)
            return hit
        walk(base, 0)
        return found, plain

    def restore_entry(self, path, info):
        """Darsteller samt Profilen, Pseudonymen und Einstellungen aus der Info-Datei anlegen oder ergänzen."""
        label = os.path.basename(path)
        profiles = [(self.app.sites[p["seite"]].prefix + str(p["id"]), p["seite"], str(p.get("name") or ""))
                    for p in info.get("profile") or [] if isinstance(p, dict) and p.get("seite") in self.app.sites
                    and str(p.get("id") or "").isdigit()]
        ids = [p[0] for p in profiles]
        used = self.db.one("SELECT * FROM creators WHERE uid=?", info["id"])
        main = str(info.get("eintrag") or "")
        if used:
            main = used["id"]
        elif main not in ids and not re.fullmatch(r"lokal-[0-9a-f]{12}", main):
            main = ids[0] if ids else "lokal-" + uuid.uuid4().hex[:12]
        o = self.db.creator(main)
        if o and o["owner"]:
            raise ValueError(f"{label}: Profil ist schon mit einem anderen Darsteller verknüpft")
        if o and o["folder"] and o["folder"] != path and os.path.isdir(o["folder"]):
            raise ValueError(f"{label}: Dieser Darsteller hat schon einen anderen Ordner")
        name = str(info.get("name") or label)[:80]
        with self.db.lock:
            for cid, site, user in profiles:
                p = self.db.creator(cid)
                if not p:
                    self.db.save_creator(cid, site=site, username=user, display=name if cid == main and name != user else "", listed=0)
                if cid != main and not (p and (p["owner"] or p["folder"])):
                    self.db.save_creator(cid, owner=main)
            if main.startswith("lokal-") and not o:
                self.db.save_creator(main, site="lokal", username="", display=name, status="lokal", manual=1)
            opts = {k: v for k, v in (info.get("optionen") or {}).items() if isinstance(v, bool)} if isinstance(info.get("optionen"), dict) else {}
            self.db.save_creator(main, folder=path, uid=info["id"], missing=0, aliases=clean_aliases(info.get("pseudonyme")),
                                 **({"opts": opts} if opts else {}), **({"auto": 1} if info.get("automatik") is True else {}))
        try:
            with open(os.path.join(path, PICTURE), "rb") as fh:
                self.set_portrait(self.db.creator(main), fh.read(5 << 20))
        except (OSError, ValueError):
            pass
        return main

    def restore_purchases(self, site, folder):
        if not os.path.isdir(folder):
            return 0
        cid, n = site.prefix + "collections", 0
        have, ids = {r["path"] for r in self.db.all("SELECT path FROM media WHERE creator_id=? AND path IS NOT NULL", cid)}, self.db.known_ids(cid)
        for p in list_media(folder):
            if p not in have:
                raw = hashing.media_id_of(os.path.basename(p))
                key = site.prefix + raw if raw else None
                self.db.add_media(cid, None if key in ids else key, hashing.hash_of_name(p), p, hashing.kind_of(p), os.path.getsize(p),
                                  "geladen", taken_of(p))
                ids.add(key)
                n += 1
        return n

    # ------------------------------------------------------------ Umbenannte Ordner wiederfinden
    def locate(self, o):
        """Prüfen, ob der Ordner noch da ist; umbenannte oder verschobene anhand der Info-Datei finden."""
        if not o["folder"] or not o["uid"]:
            return o
        if os.path.isdir(o["folder"]):
            info = read_info(o["folder"])
            if not info or info["id"] == o["uid"]:
                if o["missing"]:
                    self.db.save_creator(o["id"], missing=0)
                return self.db.creator(o["id"])
        found = self.search({o["uid"]}, [os.path.dirname(o["folder"]), self.app.settings.get("base_folder")])
        if o["uid"] in found:
            self.relocate(o, found[o["uid"]])
        elif not o["missing"]:
            self.db.save_creator(o["id"], missing=1)
        return self.db.creator(o["id"])

    @staticmethod
    def search(uids, bases):
        """Info-Dateien in den Ordnern und eine Ebene darunter suchen."""
        found, seen, left = {}, set(), 5000
        for base in bases:
            todo = [(base, 0)]
            while todo and left > 0 and set(found) != set(uids):
                folder, depth = todo.pop(0)
                if folder in seen:
                    continue
                seen.add(folder)
                try:
                    subs = [e.path for e in os.scandir(folder) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
                except OSError:
                    continue
                for sub in subs:
                    left -= 1
                    info = read_info(sub)
                    if info:
                        if info["id"] in uids:
                            found.setdefault(info["id"], sub)
                    elif depth < 1:
                        todo.append((sub, depth + 1))
        return found

    def relocate(self, o, new):
        """Neuen Ordner übernehmen; Pseudonyme (und bei eigenen Darstellern der Name) kommen aus dem Ordnernamen."""
        old = o["folder"]
        config.safe_path(new)
        log.info("Ordner umbenannt erkannt: %s → %s", os.path.basename(old), os.path.basename(new))
        self.repath(o["id"], old, new)
        vals = {"folder": new, "missing": 0}
        if os.path.basename(new) != os.path.basename(old):
            m = re.fullmatch(r"(.*?)(?: \(([^()]*)\))?", os.path.basename(new))
            if m[2] is not None and f" ({m[2]})" != alias_text(o["aliases"]):
                vals["aliases"] = clean_aliases(m[2].split(","))
            if o["site"] == "lokal" and m[1].strip() and m[1].strip() != self.name(o):
                vals["display"] = m[1].strip()
        self.db.save_creator(o["id"], **vals)
        self.write_info(o["id"])

    def repath(self, oid, old, new):
        self.db.run("UPDATE media SET path=? || substr(path, ?) WHERE creator_id=? AND substr(path,1,?)=?",
                    new, len(old) + 1, oid, len(old) + 1, old + os.sep)

    def check_all(self, every=60):
        """Alle Ordner prüfen – nur Verzeichnis-Abfragen, keine Dateien lesen."""
        if time.time() - self.checked < every:
            return
        self.checked = time.time()
        busy = self.busy()
        for r in self.db.all("SELECT id, folder FROM creators WHERE owner IS NULL AND folder IS NOT NULL AND uid IS NOT NULL"):
            if r["id"] not in busy and not os.path.isdir(r["folder"]):
                self.locate(self.db.creator(r["id"]))

    def busy(self):
        """Darsteller, an denen gerade gearbeitet wird."""
        return {self.app.jobs.owner_of(j) for j in self.app.jobs.running} - {None}

    def set_aliases(self, o, aliases, display=None):
        """Pseudonyme (und Namen) speichern und den Ordnernamen anpassen."""
        aliases = clean_aliases(aliases)
        vals = {"aliases": aliases}
        old_text, new_text = alias_text(o["aliases"]), alias_text(aliases)
        folder = o["folder"]
        if display is not None and o["site"] == "lokal":
            if not safe_name(display):
                raise ValueError("Bitte einen Namen eingeben")
            vals["display"] = str(display).strip()[:80]
        if folder and os.path.isdir(folder):
            base = os.path.basename(folder)
            if old_text and base.endswith(old_text):
                base = base[:-len(old_text)]
            if "display" in vals and base == self.name(o):
                base = safe_name(vals["display"])
            new = os.path.join(os.path.dirname(folder), base + new_text)
            if new != folder:
                if o["id"] in self.busy():
                    raise ValueError("Für diesen Darsteller läuft gerade ein Auftrag – bitte danach noch einmal speichern")
                if os.path.exists(new):
                    raise ValueError(f"Den Ordner „{os.path.basename(new)}“ gibt es schon")
                os.rename(folder, new)
                self.repath(o["id"], folder, new)
                vals["folder"] = new
        self.db.save_creator(o["id"], **vals)
        self.write_info(o["id"])

    # ------------------------------------------------------------ Kennungen
    def media_key(self, oid, raw):
        """Medien-Kennung aus einem Dateinamen der passenden Seite zuordnen."""
        if not raw:
            return None
        keys = [self.app.sites[p["site"]].prefix + raw for p in self.db.profiles(oid)]
        for k in keys:
            if self.db.one("SELECT 1 x FROM remote WHERE creator_id=? AND media_id=?", oid, k):
                return k
        return keys[0] if keys else None

    def site_key(self, oid, name):
        """Kennung, die im Dateinamen steht und die es laut Seite bei diesem Darsteller gibt."""
        prefixes = [self.app.sites[p["site"]].prefix for p in self.db.profiles(oid)]
        for n in hashing.numbers_of(name):
            for k in prefixes:
                if self.db.one("SELECT 1 x FROM remote WHERE creator_id=? AND media_id=?", oid, k + n):
                    return k + n
        return None

    def site_folder(self, o, kind):
        sub = {"image": "Pictures", "video": "Videos", "audio": "Audio"}[kind]
        return os.path.join("Timeline", sub) if {**self.app.settings.data, **o["opts"]}["separate_timeline"] else sub

    def loose(self, oid):
        """Dateien ohne Kennung, nach den Nummern in ihrem ursprünglichen Namen."""
        out = {}
        for r in self.db.all("SELECT * FROM media WHERE creator_id=? AND media_id IS NULL AND path IS NOT NULL ORDER BY id", oid):
            for n in hashing.numbers_of(r["orig"] or r["path"]):
                out.setdefault(n, r)
        return out

    def claim(self, row, key, folder, created=None):
        """Vorhandene Datei gehört zur Seite: Kennung merken und aus „Andere Quelle“ einsortieren."""
        from .importer import free_path, place  # noqa: PLC0415
        path, source = row["path"], row["source"]
        if not os.path.isfile(path):
            return False
        if source == "andere":
            dest = free_path(os.path.join(folder, os.path.basename(path)))
            config.safe_path(dest)
            place(path, dest, False)
            path, source = dest, "importiert"
        self.db.run("UPDATE media SET path=?, source=?, media_id=COALESCE(?,media_id), taken=COALESCE(?,taken), "
                    "guessed=CASE WHEN ? THEN 0 ELSE guessed END WHERE id=?", path, source, key, created, created is not None, row["id"])
        return True

    def claim_all(self, o):
        """Alles aus „Andere Quelle“ als Datei der Seite einordnen (vom Nutzer bestätigt)."""
        folder, n = self.ready(o), 0
        for r in self.db.all("SELECT * FROM media WHERE creator_id=? AND source='andere' AND path IS NOT NULL", o["id"]):
            n += self.claim(r, None, os.path.join(folder, self.site_folder(o, r["kind"])))
        self.write_info(o["id"])
        return n

    def on_site(self, oid, key):
        """True/False: Datei auf der Seite vorhanden; None: noch nicht vollständig geprüft."""
        if not key:
            return False
        if self.db.one("SELECT 1 x FROM remote WHERE creator_id=? AND media_id=?", oid, key):
            return True
        return False if all(p["complete"] for p in self.db.profiles(oid)) else None

    # ------------------------------------------------------------ Abgleich mit der Platte
    def sync(self, o):
        """Von Hand verschobene, gelöschte oder dazugelegte Dateien in den Index übernehmen."""
        folder = o["folder"]
        if not folder or not os.path.isdir(folder):
            return {"new": 0, "gone": 0, "moved": 0}
        disk = set(list_media(folder))
        rows = self.db.all("SELECT * FROM media WHERE creator_id=? AND path IS NOT NULL", o["id"])
        known = {r["path"] for r in rows}
        fresh, out = disk - known, {"new": 0, "gone": 0, "moved": 0}
        by_name, by_size = {}, {}
        for p in fresh:
            by_name.setdefault(os.path.basename(p), []).append(p)
            by_size.setdefault(os.path.getsize(p), []).append(p)
        for r in rows:
            if r["path"] in disk or not r["path"].startswith(folder + os.sep) or os.path.exists(r["path"]):
                continue
            # gleicher Name, sonst eindeutig gleiche Größe: verschoben bzw. umbenannt
            hits = [p for p in by_name.get(os.path.basename(r["path"]), []) if p in fresh and os.path.getsize(p) == r["size"]] \
                or [p for p in by_size.get(r["size"], []) if p in fresh and hashing.kind_of(p) == r["kind"]]
            if len(hits) == 1:
                fresh.discard(hits[0])
                self.db.run("UPDATE media SET path=? WHERE id=?", hits[0], r["id"])
                out["moved"] += 1
            else:
                self.forget(r)
                out["gone"] += 1
        ids = self.db.known_ids(o["id"])
        old = (read_info(folder) or {}).get("dateien") or {}
        for p in sorted(fresh):
            name, note = os.path.basename(p), old.get(os.path.relpath(p, folder)) or {}
            note = note if isinstance(note, dict) else {}
            size = os.path.getsize(p)
            same = note.get("groesse") == size           # Angaben gelten nur für die unveränderte Datei
            key = (same and note.get("medien_id")) or self.media_key(o["id"], hashing.media_id_of(name))
            key = str(key) if key else None
            digest = (same and note.get("pruefsumme")) or hashing.hash_of_name(name)
            ref = self.db.add_media(o["id"], None if key in ids else key, digest, p, hashing.kind_of(name), size, str(note.get("herkunft") or ("andere" if OTHER in p else "gefunden"))[:20],
                              (same and note.get("aufgenommen")) or taken_of(p), str(note["originalname"])[:300] if note.get("originalname") else None)
            if same and note.get("geschaetzt"):
                self.db.run("UPDATE media SET guessed=1 WHERE id=?", ref)
            ids.add(key)
            out["new"] += 1
        return out

    def forget(self, r):
        """Datei ist weg: Seiten-Medien merken (sonst würden sie neu geladen), andere aus dem Index nehmen."""
        if r["media_id"]:
            self.db.run("UPDATE media SET path=NULL, size=0 WHERE id=?", r["id"])
        else:
            self.db.run("DELETE FROM media WHERE id=?", r["id"])

    # ------------------------------------------------------------ Eigene Darsteller und Verknüpfung
    def create(self, display, aliases=()):
        if not safe_name(display):
            raise ValueError("Bitte einen Namen eingeben")
        cid = "lokal-" + uuid.uuid4().hex[:12]
        self.db.save_creator(cid, site="lokal", username="", display=str(display).strip()[:80], status="lokal", manual=1,
                             aliases=clean_aliases(aliases), uid=uuid.uuid4().hex, updated=int(time.time()))
        return cid

    def link(self, oid, other_id):
        """„other“ mit dem Haupteintrag verknüpfen: Pseudonyme, Profile und Medien zusammenführen."""
        o, other = self.db.creator(oid), self.db.creator(other_id)
        if not o or not other or o["owner"] or other["owner"] or oid == other_id:
            raise ValueError("Diese beiden Einträge lassen sich nicht verknüpfen")
        if self.busy() & {oid, other_id}:
            raise ValueError("Für einen der beiden läuft gerade ein Auftrag")
        for x in (o, other):
            if x["folder"] and not os.path.isdir(x["folder"]) and self.locate(x)["missing"] and \
                    self.db.one("SELECT 1 x FROM media WHERE creator_id=? AND path IS NOT NULL LIMIT 1", x["id"]):
                raise ValueError(f"Der Ordner von {self.name(x)} ist gerade nicht erreichbar")
        o, other = self.db.creator(oid), self.db.creator(other_id)
        names = [*o["aliases"], other["display"] or other["username"], *other["aliases"]]
        with self.db.lock:
            self.db.run("UPDATE creators SET owner=? WHERE owner=?", oid, other_id)
            self.db.run("UPDATE OR IGNORE media SET creator_id=? WHERE creator_id=?", oid, other_id)
            self.db.run("UPDATE media SET creator_id=?, media_id=NULL WHERE creator_id=?", oid, other_id)
            self.db.run("UPDATE OR IGNORE remote SET creator_id=? WHERE creator_id=?", oid, other_id)
            self.db.run("DELETE FROM remote WHERE creator_id=?", other_id)
            self.db.run("UPDATE imports SET creator_id=? WHERE creator_id=?", oid, other_id)
            old = other["folder"] if other["folder"] and os.path.isdir(other["folder"]) else None
            take_over = old and not (o["folder"] and os.path.isdir(o["folder"]))
            if take_over:                           # Haupteintrag hatte noch keinen Ordner
                self.db.save_creator(oid, folder=old, uid=other["uid"] or uuid.uuid4().hex)
            if other["site"] == "lokal":
                self.db.run("DELETE FROM creators WHERE id=?", other_id)
            else:
                self.db.save_creator(other_id, owner=oid, folder=None, uid=None, aliases=[], auto=0)
            if other["auto"]:
                self.db.save_creator(oid, auto=1)
        self.set_aliases(self.db.creator(oid), [n for n in names if n and n.lower() != (o["display"] or o["username"]).lower()])
        o = self.db.creator(oid)
        if old and not take_over:
            self.app.jobs.add("move", oid, self.name(o), o["site"], old=old, new=o["folder"])

    def unlink(self, pid):
        p = self.db.creator(pid)
        if not p or not p["owner"]:
            raise ValueError("Dieses Profil ist nicht verknüpft")
        if p["owner"] in self.busy():
            raise ValueError("Für diesen Darsteller läuft gerade ein Auftrag")
        self.db.save_creator(pid, owner=None, complete=0)
        self.write_info(p["owner"])


def clean_aliases(names):
    out = []
    for n in names or []:
        n = re.sub(r"\s+", " ", str(n)).strip(" ,;")[:60]
        if safe_name(n) and n.lower() not in [x.lower() for x in out]:
            out.append(n)
    return out[:30]


def scan(folder, matcher, how="", inbox=""):
    """Ordner den Darstellern zuordnen: über Info-Datei, Namen und Pseudonyme, frühere Importe und Dateien.

    how: „whole“ = der Ordner gehört einem Darsteller, „split“ = jeder Unterordner einzeln, sonst selbst erkennen."""
    def entry(path, flat=False):
        files = list_media(path, flat)
        base = os.path.basename(path)
        plain = re.sub(r" \([^()]*\)$", "", base).lower()
        loose = os.path.basename(os.path.dirname(path)) == inbox        # lose Dateien eines Uploads haben keinen Ordnernamen
        cid, why = matcher.find(path, files, None if flat else read_info(path), flat, not loose) if files else (None, "")
        return {"path": path, "name": base, "flat": flat, "creator_id": cid, "why": why,
                "suggest": plain and re.sub(r"_(fansly|onlyfans)$", "", re.sub(r" \([^()]*\)$", "", base)),
                "subs": 0 if flat else sum(1 for e in os.scandir(path) if e.is_dir() and not e.name.startswith(".")),
                "files": len(files), "with_id": sum(1 for f in files if hashing.media_id_of(os.path.basename(f)))}

    subs = [e.path for e in os.scandir(folder) if e.is_dir() and not e.name.startswith(".")]
    own = read_info(folder) or any(os.path.basename(s).lower() in SUBDIRS - {"collections"} for s in subs)
    if how == "whole" or (how != "split" and (not subs or own)):
        found = [entry(folder)]                     # der Ordner gehört selbst zu einem Darsteller
    else:
        found = [entry(s) for s in subs if os.path.basename(s).lower() != "collections"] + [entry(folder, True)]
    if not how and len([f for f in found if f["files"]]) == 1 and not found[0]["flat"] and not found[0]["creator_id"] \
            and not list_media(found[0]["path"], True) and not read_info(found[0]["path"]):
        # Ein einzelner unbekannter Ordner, der selbst nur Ordner enthält: vermutlich eine Sammlung
        inner = scan(found[0]["path"], matcher, "", inbox)
        if len(inner) > 1 or any(f["creator_id"] for f in inner):
            return inner
    return sorted((f for f in found if f["files"]), key=lambda f: (f["creator_id"] is None, f["name"].lower()))
