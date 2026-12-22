"""Fehlende Daten schätzen: OnlyFans vergibt Mediennummern fortlaufend, das Datum lässt sich daran ablesen."""
import bisect
import os
import re

NAME = re.compile(r"(?<!\d)\d{6,11}_(\d{6,11})(?!\d)")      # „Beitragsnummer_Mediennummer“
ENOUGH = 20


class Curve:
    """Nummer -> Zeitpunkt des Hochladens."""

    def __init__(self, known):
        # Wird Altes erneut verschickt, ist sein Datum zu spät: gültig ist das früheste Datum aller höheren Nummern
        self.points, low = [], None
        for num, when in sorted(known, reverse=True):
            low = when if low is None else min(low, when)
            self.points.append((num, low))
        self.points.reverse()

    def at(self, num):
        k = bisect.bisect(self.points, (num, 0))
        if k == 0 or k == len(self.points):
            return self.points[min(k, len(self.points) - 1)][1]
        (a, s), (b, t) = self.points[k - 1], self.points[k]
        return int(s + (t - s) * (num - a) / max(1, b - a))


def number(row):
    m = NAME.search(os.path.splitext(row["orig"] or os.path.basename(row["path"]))[0])
    return int(m[1]) if m else None


def fill(db):
    """Dateien, die nur das Datum ihres Herunterladens tragen, neu datieren. Liefert die betroffenen Darsteller."""
    known = [(int(r["media_id"][3:]), r["taken"]) for r in db.all(
        "SELECT media_id, taken FROM media WHERE source='geladen' AND media_id LIKE 'of-%' AND taken>0") if r["media_id"][3:].isdigit()]
    if len(known) < ENOUGH:
        return {}
    curve, changes, sure, people = Curve(known), [], [], {}
    for r in db.all("SELECT m.* FROM media m WHERE m.path IS NOT NULL AND m.source!='geladen' AND COALESCE(m.guessed,1)=1 "
                    "AND EXISTS(SELECT 1 FROM creators c WHERE (c.id=m.creator_id OR c.owner=m.creator_id) AND c.site='onlyfans')"):
        num = number(r)
        if not num:
            continue
        try:
            saved = int(os.path.getmtime(r["path"]))
        except OSError:
            continue
        if not r["guessed"] and abs(r["taken"] - saved) > 2:
            sure.append((r["id"],))                 # Datum stammt von der Seite oder aus dem Dateinamen
            continue
        when = min(curve.at(num), saved)            # hochgeladen wurde vor dem Herunterladen
        if not r["guessed"] or abs(when - r["taken"]) > 86400:
            changes.append((when, r["id"]))
            people[r["creator_id"]] = people.get(r["creator_id"], 0) + 1
    db.many("UPDATE media SET guessed=0 WHERE id=?", sure)
    db.many("UPDATE media SET taken=?, guessed=1 WHERE id=?", changes)
    return people
