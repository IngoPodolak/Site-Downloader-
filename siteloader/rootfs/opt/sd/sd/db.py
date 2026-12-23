"""Datenbank: Darsteller, Medien-Index, Importe und Verlauf."""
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
  id INTEGER PRIMARY KEY, creator_id TEXT, media_id TEXT, hash TEXT, path TEXT, kind TEXT, size INTEGER DEFAULT 0,
  source TEXT, added INTEGER, taken INTEGER, width INTEGER, height INTEGER, duration REAL, orig TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS media_id ON media(creator_id, media_id) WHERE media_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS media_hash ON media(creator_id, hash);
CREATE INDEX IF NOT EXISTS media_path ON media(path);
CREATE INDEX IF NOT EXISTS media_size ON media(size);
CREATE INDEX IF NOT EXISTS media_taken ON media(taken, id);
CREATE TABLE IF NOT EXISTS remote(creator_id TEXT, media_id TEXT, PRIMARY KEY(creator_id, media_id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS remote_id ON remote(media_id);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, creator_id TEXT, title TEXT, state TEXT,
  started INTEGER, finished INTEGER, new INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
  failed INTEGER DEFAULT 0, locked INTEGER DEFAULT 0, protected INTEGER DEFAULT 0, site TEXT, bytes INTEGER DEFAULT 0, message TEXT);
CREATE TABLE IF NOT EXISTS imports(
  id INTEGER PRIMARY KEY AUTOINCREMENT, creator_id TEXT, source TEXT, flat INTEGER DEFAULT 0, action TEXT,
  del_dupes INTEGER DEFAULT 0, state TEXT, created INTEGER, message TEXT);
CREATE TABLE IF NOT EXISTS import_files(
  id INTEGER PRIMARY KEY, import_id INTEGER, path TEXT, size INTEGER, kind TEXT, state TEXT, take INTEGER DEFAULT 0,
  twin TEXT, twin_file INTEGER, hash TEXT, media_ref INTEGER, target TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS import_file ON import_files(import_id, state);
"""
# Spalten, die in späteren Versionen dazugekommen sind
ADDED = {"media": {"guessed": "INTEGER"},
         "jobs": {"args": "TEXT", "tries": "INTEGER DEFAULT 0"},
         "creators": {"owner": "TEXT", "aliases": "TEXT DEFAULT '[]'", "uid": "TEXT", "missing": "INTEGER DEFAULT 0",
                      "portrait": "INTEGER"}}


class Db:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.lock = threading.RLock()
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")     # nicht nach jeder Zeile auf die Platte warten
        old = {r["name"] for r in self.con.execute("PRAGMA table_info(media)")}
        if old and "id" not in old:                 # Medien-Tabelle aus Version 0.2
            self.con.executescript("DROP INDEX IF EXISTS media_id; DROP INDEX IF EXISTS media_hash; "
                                   "DROP INDEX IF EXISTS media_path; ALTER TABLE media RENAME TO media_alt;")
        self.con.executescript(SCHEMA)
        if old and "id" not in old:
            self.con.executescript("""INSERT INTO media(creator_id,media_id,hash,path,kind,size,source,added,taken)
                SELECT creator_id, CASE WHEN creator_id LIKE 'of-%' THEN 'of-'||media_id ELSE media_id END, hash, path, kind,
                size, source, added, added FROM media_alt; DROP TABLE media_alt;""")
        for table, cols in ADDED.items():
            have = {r["name"] for r in self.con.execute(f"PRAGMA table_info({table})")}
            for name, kind in cols.items():
                if name not in have:
                    self.con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        # Beim letzten Beenden unterbrochene Aufträge
        self.run("UPDATE jobs SET state='abgebrochen', message='App wurde beendet', finished=? "
                 "WHERE state IN ('läuft','wartet') AND (args IS NULL OR tries>=3)", int(time.time()))
        self.run("UPDATE imports SET state='unterbrochen' WHERE state='läuft'")       # Prüfungen laufen von selbst weiter

    def run(self, sql, *args):
        with self.lock, self.con:
            return self.con.execute(sql, args)

    def many(self, sql, rows):
        with self.lock, self.con:
            self.con.executemany(sql, rows)

    def all(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.con.execute(sql, args).fetchall()]

    def one(self, sql, *args):
        with self.lock:
            row = self.con.execute(sql, args).fetchone()
            return dict(row) if row else None

    # ---- Darsteller. Ein Eintrag ist ein Profil auf einer Seite oder ein eigener Darsteller (site = lokal).
    #      Verknüpfte Profile zeigen mit „owner“ auf ihren Haupteintrag; ihm gehören Ordner und Medien.
    @staticmethod
    def _row(row):
        if row:
            row["opts"] = json.loads(row["opts"] or "{}")
            row["aliases"] = json.loads(row["aliases"] or "[]")
        return row

    def creator(self, cid):
        return self._row(self.one("SELECT * FROM creators WHERE id=?", str(cid)))

    def owner(self, cid):
        row = self.creator(cid)
        return self.creator(row["owner"]) if row and row["owner"] else row

    def profiles(self, oid):
        """Alle Seiten-Profile eines Haupteintrags."""
        return [self._row(r) for r in self.all(
            "SELECT * FROM creators WHERE (id=? OR owner=?) AND site!='lokal' ORDER BY site", oid, oid)]

    def save_creator(self, cid, **vals):
        """Anlegen oder ändern (Spaltennamen kommen nur aus dem eigenen Code)."""
        for key in ("opts", "aliases"):
            if key in vals and not isinstance(vals[key], str):
                vals[key] = json.dumps(vals[key], ensure_ascii=False)
        cols = list(vals)
        with self.lock:
            self.run("INSERT OR IGNORE INTO creators(id) VALUES(?)", str(cid))
            if cols:
                self.run(f"UPDATE creators SET {','.join(c + '=?' for c in cols)} WHERE id=?",
                         *vals.values(), str(cid))

    def owners(self):
        """Haupteinträge mit ihren Profilen und Dateizahlen."""
        rows = [self._row(r) for r in self.all("""SELECT c.*, COALESCE(m.files,0) files, COALESCE(m.bytes,0) bytes, COALESCE(m.other,0) other
            FROM creators c LEFT JOIN (SELECT creator_id, COUNT(*) files, SUM(size) bytes, SUM(source='andere') other FROM media WHERE path IS NOT NULL
            GROUP BY creator_id) m ON m.creator_id=c.id""")]
        linked = {}
        for r in rows:
            if r["owner"]:
                linked.setdefault(r["owner"], []).append(r)
        out = []
        for r in rows:
            if r["owner"]:
                continue
            r["profiles"] = ([dict(r)] if r["site"] != "lokal" else []) + linked.get(r["id"], [])
            if r["site"] == "lokal" or r["files"] or any(p["listed"] for p in r["profiles"]):
                out.append(r)
        return sorted(out, key=lambda r: (r["display"] or r["username"] or "").lower())

    # ---- Medien
    def known_ids(self, cid):
        return {r["media_id"] for r in self.all(
            "SELECT media_id FROM media WHERE creator_id=? AND media_id IS NOT NULL", str(cid))}

    def by_hash(self, cid, digest):
        return self.one("SELECT * FROM media WHERE creator_id=? AND hash=? AND path IS NOT NULL LIMIT 1",
                        str(cid), digest)

    def add_media(self, cid, media_id, digest, path, kind, size, source, taken=None, orig=None):
        now = int(time.time())
        return self.run("INSERT OR REPLACE INTO media(creator_id,media_id,hash,path,kind,size,source,added,taken,orig) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)", str(cid), str(media_id) if media_id else None, digest, path, kind,
                        size, source, now, taken or now, orig).lastrowid
