"""Medien-Index und Vorschaubilder – für die Zeitachse der Oberfläche und die Schnittstelle für andere Apps."""
import asyncio
import json
import logging
import os
import subprocess
from datetime import datetime

from PIL import Image, ImageOps

from . import config, hashing

log = logging.getLogger("sd.gallery")
SIZE = 480
TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp",
         ".avif": "image/avif", ".heic": "image/heic", ".bmp": "image/bmp", ".mp4": "video/mp4", ".m4v": "video/mp4",
         ".mov": "video/quicktime", ".webm": "video/webm", ".mkv": "video/x-matroska", ".ts": "video/mp2t",
         ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav", ".ogg": "audio/ogg"}


class Gallery:
    def __init__(self, app):
        self.app = app
        self.db = app.db
        self.slots = asyncio.Semaphore(2)

    # ------------------------------------------------------------ Vorschaubilder
    @staticmethod
    def thumb_path(mid):
        return f"{config.DATA_DIR}/thumbs/{mid % 100:02d}/{mid}.webp"

    def build(self, row):
        """Vorschaubild erzeugen und Maße, Länge und Prüfsumme nachtragen."""
        out, src = self.thumb_path(row["id"]), row["path"]
        os.makedirs(os.path.dirname(out), exist_ok=True)
        vals = {"width": 0, "height": 0}
        if row["kind"] == "image":
            try:
                with Image.open(src) as img:
                    img = ImageOps.exif_transpose(img)
                    vals.update(width=img.width, height=img.height)
                    img.thumbnail((SIZE, SIZE))
                    img.convert("RGB").save(out + ".tmp", "WEBP", quality=78)
                if not row["hash"]:
                    vals["hash"] = hashing.phash(src)
            except OSError:                         # Formate, die Pillow nicht kennt
                self.frame(src, out, 0)
        elif row["kind"] == "video":
            res = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=width,height:format=duration", "-of", "json", src], capture_output=True, timeout=60, check=True)
            data = json.loads(res.stdout)
            s = (data.get("streams") or [{}])[0]
            length = float((data.get("format") or {}).get("duration") or 0)
            vals.update(width=s.get("width") or 0, height=s.get("height") or 0, duration=round(length, 1))
            self.frame(src, out, min(3.0, length * 0.1))
        if os.path.exists(out + ".tmp"):
            os.replace(out + ".tmp", out)
        self.db.run(f"UPDATE media SET {','.join(k + '=?' for k in vals)} WHERE id=?", *vals.values(), row["id"])

    @staticmethod
    def frame(src, out, at):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(at), "-i", src, "-frames:v", "1", "-vf",
                        f"scale='min({SIZE},iw)':-2", "-f", "webp", out + ".tmp"], capture_output=True, timeout=90, check=True)

    async def thumb(self, mid):
        row = self.db.one("SELECT * FROM media WHERE id=? AND path IS NOT NULL", mid)
        if not row or row["kind"] == "audio":
            return None
        out = self.thumb_path(mid)
        if not os.path.exists(out):
            async with self.slots:
                if not os.path.exists(out):
                    try:
                        await asyncio.to_thread(self.build, row)
                    except (OSError, ValueError, subprocess.SubprocessError) as err:
                        log.info("Kein Vorschaubild für %s: %s", mid, err)
                        self.db.run("UPDATE media SET width=0, height=0 WHERE id=?", mid)
        return out if os.path.exists(out) else None

    async def index(self, job):
        """Fehlende Vorschaubilder und Angaben im Hintergrund nachtragen."""
        job["phase"] = "Medien-Index aufbauen"
        rows = self.db.all("SELECT id, path FROM media WHERE path IS NOT NULL AND kind!='audio' AND width IS NULL ORDER BY path")
        for n, r in enumerate(rows):
            job.update(file=os.path.basename(r["path"]), pct=round(100 * n / len(rows)))
            await self.thumb(r["id"])
            job["new"] += 1
        return f"{len(rows)} Medien eingelesen"

    # ------------------------------------------------------------ Abfragen
    @staticmethod
    def where(q):
        sql, args = ["m.path IS NOT NULL"], []
        if q.get("person"):
            sql.append("m.creator_id=(SELECT COALESCE(owner,id) FROM creators WHERE id=?)")
            args.append(q["person"])
        if q.get("kind") in ("image", "video", "audio"):
            sql.append("m.kind=?")
            args.append(q["kind"])
        if q.get("source") in ("geladen", "importiert", "andere", "gefunden"):
            sql.append("m.source=?")
            args.append(q["source"])
        if q.get("q"):
            sql.append("(m.path LIKE ? ESCAPE '\\' OR m.orig LIKE ? ESCAPE '\\' OR c.display LIKE ? ESCAPE '\\' OR c.aliases LIKE ? ESCAPE '\\')")
            text = str(q["q"]).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            args += [f"%{text}%"] * 4
        return " AND ".join(sql), args

    def buckets(self, q):
        """Anzahl je Monat, neueste zuerst."""
        where, args = self.where(q)
        return self.db.all(f"""SELECT strftime('%Y-%m', m.taken, 'unixepoch', 'localtime') month, COUNT(*) count, MAX(m.taken) newest
            FROM media m LEFT JOIN creators c ON c.id=m.creator_id WHERE {where} GROUP BY month ORDER BY month DESC""", *args)

    def assets(self, q):
        """Eine Seite Medien, neueste zuerst. „cursor“ ist Zeit,ID des letzten Eintrags."""
        where, args = self.where(q)
        if q.get("cursor"):
            taken, mid = (int(x) for x in str(q["cursor"]).split(","))
            where += " AND (m.taken<? OR (m.taken=? AND m.id<?))"
            args += [taken, taken, mid]
        limit = max(1, min(1000, int(q.get("limit") or 200)))
        rows = self.db.all(f"""SELECT m.*, c.display, c.username FROM media m LEFT JOIN creators c ON c.id=m.creator_id
            WHERE {where} ORDER BY m.taken DESC, m.id DESC LIMIT ?""", *args, limit)
        nxt = f"{rows[-1]['taken']},{rows[-1]['id']}" if len(rows) == limit else None
        return {"items": [self.public(r) for r in rows], "next": nxt}

    def asset(self, mid=None, path=None):
        row = self.db.one("""SELECT m.*, c.display, c.username FROM media m LEFT JOIN creators c ON c.id=m.creator_id
            WHERE m.path IS NOT NULL AND """ + ("m.id=?" if mid else "m.path=?"), mid or path)
        return self.public(row) if row else None

    @staticmethod
    def public(r):
        return {"id": r["id"], "kind": r["kind"], "person_id": r["creator_id"], "person": r["display"] or r["username"] or "",
                "taken": r["taken"], "taken_iso": datetime.fromtimestamp(r["taken"]).astimezone().isoformat(), "added": r["added"],
                "taken_estimated": bool(r["guessed"]),
                "name": os.path.basename(r["path"]), "path": r["path"], "original_name": r["orig"], "source": r["source"],
                "media_id": r["media_id"], "size": r["size"], "width": r["width"], "height": r["height"], "duration": r["duration"]}

    def persons(self):
        return [{"id": o["id"], "name": o["display"] or o["username"], "aliases": o["aliases"], "folder": o["folder"],
                 "files": o["files"], "bytes": o["bytes"],
                 "profiles": [{"site": p["site"], "username": p["username"], "status": p["status"]} for p in o["profiles"]]}
                for o in self.db.owners() if o["files"]]
