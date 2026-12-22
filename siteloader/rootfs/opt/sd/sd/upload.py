"""Dateien vom eigenen Gerät: stückweise hochladen und bis zum Import in einem versteckten Eingangsordner ablegen.

Der Eingang liegt im Standard-Ordner, damit das Einsortieren danach nur noch ein Umbenennen auf derselben Platte ist.
"""
import os
import re
import secrets
import shutil
import time

from . import config, hashing
from .library import list_media

INBOX, OLD_INBOX = ".siteloader-eingang", ".site-downloader-eingang"
CHUNK = 32 << 20                    # größtes erlaubtes Stück


def is_upload(path):
    return f"{os.sep}{INBOX}{os.sep}" in path + os.sep


def clean_rel(rel):
    """Relativen Pfad aus dem Browser prüfen und für die Platte zulässig machen."""
    parts = []
    for p in str(rel).replace("\\", "/").split("/"):
        p = re.sub(r'[<>:"|?*\x00-\x1f]', "_", p).rstrip(" .")
        if not p or p.startswith("."):
            raise ValueError("Ungültiger Dateipfad")
        parts.append(p[:200])
    if len(parts) > 30 or not hashing.kind_of(parts[-1]):
        raise ValueError("Nur Bilder, Videos und Audiodateien")
    return os.path.join(*parts)


class Uploads:
    def __init__(self, app):
        self.app = app
        self.cleaned = 0
        self.active = {}                # Upload -> letztes Lebenszeichen

    def adopt_old(self):
        """Eingang aus der Zeit vor der Umbenennung übernehmen, samt wartender Importe."""
        base = self.app.settings.get("base_folder")
        old, new = os.path.join(base, OLD_INBOX), os.path.join(base, INBOX)
        if os.path.isdir(old) and not os.path.exists(new):
            os.rename(old, new)
            for table, col in (("imports", "source"), ("import_files", "path"), ("import_files", "twin")):
                self.app.db.run(f"UPDATE {table} SET {col}=? || substr({col}, ?) WHERE substr({col},1,?)=?",
                                new, len(old) + 1, len(old) + 1, old + os.sep)

    def folder(self, uid):
        if not re.fullmatch(r"[a-f0-9]{16}", str(uid)):
            raise ValueError("Unbekannter Upload")
        return os.path.join(self.app.settings.get("base_folder"), INBOX, uid)

    def start(self, total):
        base = self.app.library.base()
        free = shutil.disk_usage(base).free - self.app.settings.get("min_free_gb") * 1e9
        if total > free:
            raise ValueError(f"Zu wenig Speicher: {total / 1e9:.1f} GB ausgewählt, {max(0, free) / 1e9:.1f} GB verfügbar")
        uid = secrets.token_hex(8)
        os.makedirs(self.folder(uid))
        self.active[uid] = time.time()
        return uid

    async def write(self, uid, q, content, length):
        """Ein Stück schreiben. Wiederholte Stücke überschreiben sich selbst, Lücken werden abgelehnt."""
        root = self.folder(uid)
        if not os.path.isdir(root):
            raise ValueError("Dieser Upload wurde beendet")
        rel, offset, size = clean_rel(q["path"]), int(q["offset"]), int(q["size"])
        dest = os.path.join(root, rel)
        if not os.path.realpath(dest).startswith(os.path.realpath(root) + os.sep):
            raise ValueError("Ungültiger Dateipfad")
        if length is not None and length > CHUNK:
            raise ValueError("Stück zu groß")
        # Bis zum letzten Stück versteckt, damit unvollständige Dateien nie importiert werden
        part = os.path.join(os.path.dirname(dest), ".teil-" + os.path.basename(dest))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if offset == size and not have and os.path.exists(dest) and os.path.getsize(dest) == size:
            return size
        if offset < 0 or offset > have:
            raise ValueError("Ein Teil der Datei fehlt")
        done = offset
        self.active[uid] = time.time()
        with open(part, "r+b" if os.path.exists(part) else "wb") as fh:
            fh.seek(offset)
            fh.truncate()
            async for chunk in content.iter_chunked(1 << 20):
                done += len(chunk)
                if done > size or done - offset > CHUNK:
                    raise ValueError("Mehr Daten als angekündigt")
                fh.write(chunk)
        if done == size:
            os.replace(part, dest)
            when = int(q.get("mtime") or 0)
            if 0 < when < time.time() + 86400:
                os.utime(dest, (when, when))
        return done

    # ------------------------------------------------------------ Aufräumen (betrifft nur hochgeladene Kopien)
    def drop(self, path, flat=False):
        """Hochgeladenen Ordner oder nur die losen Dateien darin entfernen."""
        if not is_upload(path) or os.path.basename(path) == INBOX:
            return
        if flat:
            for f in list_media(path, True):
                os.unlink(f)
        else:
            shutil.rmtree(path, ignore_errors=True)
        while is_upload(path) and os.path.basename(path) != INBOX:
            try:
                if os.path.isdir(path):
                    os.rmdir(path)
            except OSError:
                break
            path = os.path.dirname(path)

    def keep_only(self, uid, items):
        """Nicht zugeordnete Teile eines Uploads entfernen."""
        root = self.folder(uid)
        keep = set()
        for it in items:
            keep |= set(list_media(it["path"], bool(it.get("flat"))))
        for f in list_media(root):
            if f not in keep:
                os.unlink(f)

    def waiting(self):
        """Fertig hochgeladenes, das noch niemand zugeordnet hat (z. B. nach dem Neuladen der Seite)."""
        inbox, out = os.path.join(self.app.settings.get("base_folder"), INBOX), []
        if not os.path.isdir(inbox):
            return out
        used = [r["source"] + os.sep for r in self.app.db.all("SELECT source FROM imports")]
        for e in os.scandir(inbox):
            if re.fullmatch(r"[a-f0-9]{16}", e.name) and e.is_dir(follow_symlinks=False) \
                    and not any(u.startswith(e.path + os.sep) for u in used):
                files = len(list_media(e.path))
                if files:
                    out.append({"id": e.name, "files": files, "active": time.time() - self.active.get(e.name, 0) < 60})
        return out

    def cleanup(self):
        """Vergessene Uploads nach zwei Tagen löschen, sofern kein Import mehr darauf verweist."""
        if time.time() - self.cleaned < 3600:
            return
        self.cleaned = time.time()
        inbox = os.path.join(self.app.settings.get("base_folder"), INBOX)
        if not os.path.isdir(inbox):
            return
        used = [r["source"] + os.sep for r in self.app.db.all("SELECT source FROM imports")]
        for e in os.scandir(inbox):
            if re.fullmatch(r"[a-f0-9]{16}", e.name) and e.is_dir(follow_symlinks=False) \
                    and time.time() - e.stat().st_mtime > 2 * 86400 and not any(u.startswith(e.path + os.sep) for u in used):
                config.safe_path(e.path)
                shutil.rmtree(e.path, ignore_errors=True)
