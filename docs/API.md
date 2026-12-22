# Schnittstelle für andere Apps

Nur lesend, aufgebaut nach dem Vorbild von Immich. Jede Anfrage braucht die Kopfzeile `x-api-key`.

- **Adresse** im Netz der Home-Assistant-Apps: `http://<slug mit Bindestrichen>:8099/api/v1/`
- **Schlüssel**: Einstellungen → „Medien-Index und andere Apps“. Er liegt außerdem in `api_key.txt` im App-Ordner
  (`addon_configs/<slug>/`), damit Apps mit Zugriff darauf ihn selbst finden.

| Abfrage | Ergebnis |
| --- | --- |
| `info` | Version, Anzahl Medien, `newest` (Unix-Zeit der letzten Ergänzung, für den Abgleich) |
| `people` | Darsteller: `id`, `name`, `aliases`, `folder`, `files`, `bytes`, `profiles` |
| `people/{id}/thumbnail` | Profilbild |
| `timeline/buckets` | Anzahl je Monat: `month`, `count`, `newest` |
| `assets` | Medien, neueste zuerst: `{"items": [...], "next": "<cursor>"}` |
| `assets/{id}` | ein Medium |
| `assets/by-path?path=/media/...` | Medium zu einem Dateipfad, 404 wenn unbekannt |
| `assets/{id}/thumbnail` | Vorschaubild (WebP, höchstens 480 px) |
| `assets/{id}/original` | Originaldatei, unterstützt `Range` |

Filter für `assets` und `timeline/buckets`: `person`, `kind` (`image`, `video`, `audio`), `source` (`geladen`, `importiert`,
`andere`, `gefunden`), `q` (Name, Pseudonym, Dateiname). `assets` kennt zusätzlich `limit` (höchstens 1000) und `cursor`.

Felder eines Mediums: `id`, `kind`, `person_id`, `person`, `taken`, `taken_iso`, `added`, `name`, `path`, `original_name`,
`source`, `media_id`, `size`, `width`, `height`, `duration`.

Die Pfade beginnen mit `/media` oder `/share`, so wie sie alle Home-Assistant-Apps sehen.
