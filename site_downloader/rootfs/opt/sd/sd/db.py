"""Datenbank: Darsteller, bekannte Medien und Verlauf."""
import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS creators(
  id TEXT PRIMARY KEY, site TEXT DEFAULT 'fansly', username TEXT, display TEXT, avatar TEXT, status TEXT DEFAULT 'gefolgt',
  price INTEGER, sub_price INTEGER, tier TEXT, ends_at INTEGER, auto_renew INTEGER,
  following INTEGER DEFAULT 0, manual INTEGER DEFAULT 0, listed INTEGER DEFAULT 1,
  images INTEGER DEFAULT 0, videos INTEGER DEFAULT 0,
  folder TEXT, auto INTEGER DEFAULT 0, opts TEXT DEFAULT '{}', complete INTEGER DEFAULT 0,
  last_run INTEGER, last_new INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS media(
  creator_id TEXT, media_id TEXT, hash TEXT, path TEXT, kind TEXT, size INTEGER DEFAULT 0,
  source TEXT, added INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS media_id ON media(creator_id, media_id) WHERE media_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS media_hash ON media(creator_id, hash);
CREATE INDEX IF NOT EXISTS media_path ON media(path);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, creator_id TEXT, title TEXT, state TEXT,
  started INTEGER, finished INTEGER, new INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
  failed INTEGER DEFAULT 0, locked INTEGER DEFAULT 0, protected INTEGER DEFAULT 0, site TEXT, bytes INTEGER DEFAULT 0, message TEXT);
"""


class Db:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        # Beim letzten Beenden unterbrochene Aufträge
        self.run("UPDATE jobs SET state='abgebrochen', message='App wurde beendet', finished=? WHERE state='läuft'",
                 int(time.time()))

    def run(self, sql, *args):
        with self.lock, self.con:
            return self.con.execute(sql, args)

    def all(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def one(self, sql, *args):
        with self.lock:
            row = self.con.execute(sql, args).fetchone()
            return dict(row) if row else None

    # ---- Darsteller
    def creator(self, cid):
        row = self.one("SELECT * FROM creators WHERE id=?", str(cid))
        if row:
            row["opts"] = json.loads(row["opts"] or "{}")
        return row

    def save_creator(self, cid, **vals):
        """Anlegen oder ändern (Spaltennamen kommen nur aus dem eigenen Code)."""
        if isinstance(vals.get("opts"), dict):
            vals["opts"] = json.dumps(vals["opts"])
        cols = list(vals)
        with self.lock:
            self.run("INSERT OR IGNORE INTO creators(id) VALUES(?)", str(cid))
            if cols:
                self.run(f"UPDATE creators SET {','.join(c + '=?' for c in cols)} WHERE id=?",
                         *vals.values(), str(cid))

    def creators(self):
        return self.all("""SELECT c.*, COALESCE(m.files,0) files, COALESCE(m.bytes,0) bytes FROM creators c
            LEFT JOIN (SELECT creator_id, COUNT(*) files, SUM(size) bytes FROM media WHERE path IS NOT NULL
                       GROUP BY creator_id) m ON m.creator_id=c.id
            WHERE c.listed=1 OR m.files>0 ORDER BY LOWER(c.username)""")

    # ---- Medien
    def known_ids(self, cid):
        return {r["media_id"] for r in self.all(
            "SELECT media_id FROM media WHERE creator_id=? AND media_id IS NOT NULL", str(cid))}

    def by_hash(self, cid, digest):
        return self.one("SELECT * FROM media WHERE creator_id=? AND hash=? AND path IS NOT NULL LIMIT 1",
                        str(cid), digest)

    def add_media(self, cid, media_id, digest, path, kind, size, source):
        self.run("INSERT OR REPLACE INTO media VALUES(?,?,?,?,?,?,?,?)", str(cid),
                 str(media_id) if media_id else None, digest, path, kind, size, source, int(time.time()))
