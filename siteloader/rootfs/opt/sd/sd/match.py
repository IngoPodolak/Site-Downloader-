"""Ordner automatisch einem Darsteller zuordnen: über Namen, frühere Importe und die Dateien selbst."""
import difflib
import os
import re
import unicodedata

from . import hashing

# Zusätze, die in Ordnernamen üblich sind, aber nicht zum Namen gehören
NOISE = {"onlyfans", "onlyfan", "fansly", "of", "vip", "free", "paid", "ppv", "leak", "leaks", "leaked", "siterip", "rip", "pack",
         "megapack", "mega", "collection", "sammlung", "videos", "video", "pics", "bilder", "fotos", "photos", "images", "media",
         "neu", "new", "alt", "old", "kopie", "copy", "und", "and", "the", "aka", "alias"}
SAMPLE = 60


def words(text):
    """Kleinbuchstaben ohne Akzente, Emojis und Trennzeichen; „LunaBeispiel“ und „luna_beispiel“ werden vergleichbar."""
    text = unicodedata.normalize("NFKD", str(text or "").casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.findall(r"[^\W_]+", text)


def core(text):
    """Name ohne Zusätze, Jahreszahlen und Zähler."""
    w = words(text)
    kept = [x for x in w if x not in NOISE and not re.fullmatch(r"(19|20)\d\d|\d{1,2}", x)]
    return "".join(kept or w)


class Matcher:
    def __init__(self, db, owners):
        self.db, self.owners = db, owners
        self.uids = {o["uid"]: o["id"] for o in owners if o["uid"]}
        self.exact, self.cores, self.full = {}, {}, {}
        for o in sorted(owners, key=lambda o: o["site"] != "fansly"):
            for p in o["profiles"]:
                self.exact[f"{p['username']}_{p['site']}".lower()] = o["id"]
                self._name(p["username"], o["id"])
                self._name(p["display"], o["id"])
            for n in [o["display"], *o["aliases"]]:
                self._name(n, o["id"])
        ids = {o["id"] for o in owners}
        self.before = {}                            # Ordnername -> Darsteller beim letzten Import
        for r in db.all("SELECT source, creator_id FROM imports WHERE flat=0 ORDER BY id"):
            if r["creator_id"] in ids:
                self.before[core(os.path.basename(r["source"]))] = r["creator_id"]

    def _name(self, name, oid):
        if not name:
            return
        self.exact.setdefault(name.lower(), oid)
        if len(core(name)) >= 3:
            self.cores.setdefault(core(name), oid)
        if len("".join(words(name))) >= 6:
            self.full.setdefault("".join(words(name)), oid)

    def by_name(self, base):
        """(Kennung, Grund, sicher) nach dem Ordnernamen."""
        plain = re.sub(r" \([^()]*\)$", "", base)
        hit = self.exact.get(base.lower()) or self.exact.get(plain.lower())
        if hit:
            return hit, "Name", True
        c = core(base)
        if c in self.before:
            return self.before[c], "wie beim letzten Import", True
        if c in self.cores:
            return self.cores[c], "Name", True
        # „Luna Beispiel - Urlaub“, „@luna.b (Luna Beispiel)“: Teile und enthaltene Namen
        parts = {self.cores.get(core(p)) for p in re.split(r"\s-\s|\s_\s|[()\[\],;|&+/]|\baka\b|\balias\b", base, flags=re.I) if core(p)} - {None}
        w = words(base)
        spans = {"".join(w[i:j]) for i in range(len(w)) for j in range(i + 1, min(len(w), i + 6) + 1)}
        inside = {i for n, i in self.full.items() if n in spans}
        for hits in (parts, inside):
            if len(hits) == 1:
                return hits.pop(), "Name im Ordnernamen", True
            if hits:
                return None, "", False              # mehrere Darsteller im Namen: nicht raten
        if len(c) >= 6:                             # Tippfehler: nur bei klarem Abstand zum Nächstbesten
            best = {}
            for n, i in self.cores.items():
                if len(n) >= 6:
                    best[i] = max(best.get(i, 0), difflib.SequenceMatcher(None, c, n).ratio())
            top = sorted(best.items(), key=lambda x: -x[1])[:2]
            if top and top[0][1] >= .88 and (len(top) < 2 or top[0][1] - top[1][1] >= .08):
                return top[0][0], "ähnlicher Name, bitte prüfen", False
        return None, "", False

    def by_files(self, files, strict=False):
        """Wem gehören die Dateien? Zählt Kennungen im Namen, schon vorhandene gleiche Dateien und Namen am Dateianfang."""
        step = max(1, len(files) // SAMPLE)
        sample, votes, owner_of = files[::step][:SAMPLE], {}, {}
        for o in self.owners:
            owner_of.update({p["id"]: o["id"] for p in o["profiles"]} | {o["id"]: o["id"]})
        for f in sample:
            hits, mid = set(), hashing.media_id_of(os.path.basename(f))
            if mid:
                for t in ("remote", "media"):
                    hits |= {r["creator_id"] for r in self.db.all(f"SELECT DISTINCT creator_id FROM {t} WHERE media_id IN (?,?)", mid, "of-" + mid)}
            if not hits:
                hits = self._twin(f)
            if not hits:
                w = words(os.path.splitext(os.path.basename(f))[0])
                hits = {self.full[n] for n in ("".join(w[:k]) for k in range(1, 6)) if n in self.full}
            hits = {owner_of[h] for h in hits if h in owner_of}
            if len(hits) == 1:
                h = hits.pop()
                votes[h] = votes.get(h, 0) + 1
        if not votes:
            return None
        oid, n = max(votes.items(), key=lambda x: x[1])
        # Lose Dateien können von verschiedenen Personen sein, deshalb dort alle verlangen
        ok = n == len(sample) if strict else n >= .8 * sum(votes.values()) and (n >= 2 or n == len(sample))
        return oid if ok else None

    @staticmethod
    def _ends(path, size):
        """Anfang und Ende genügen hier; der genaue Vergleich folgt beim Prüfen."""
        with open(path, "rb") as fh:
            head = fh.read(1 << 18)
            fh.seek(max(0, size - (1 << 18)))
            return head, fh.read(1 << 18)

    def _twin(self, path):
        try:
            size = os.path.getsize(path)
            rows = self.db.all("SELECT creator_id, path FROM media WHERE size=? AND path IS NOT NULL LIMIT 5", size) if size else []
            return {r["creator_id"] for r in rows if os.path.exists(r["path"]) and self._ends(path, size) == self._ends(r["path"], size)}
        except OSError:
            return set()

    def find(self, path, files, info, flat, named=True):
        """(Kennung, Grund) oder (None, "")."""
        if info and self.uids.get(info["id"]):
            return self.uids[info["id"]], "Info-Datei"
        oid, why, sure = self.by_name(os.path.basename(path)) if named else (None, "", False)
        if sure:
            return oid, why
        seen = self.by_files(files, flat)
        return (seen, "gleiche Dateien") if seen else (oid, why)
