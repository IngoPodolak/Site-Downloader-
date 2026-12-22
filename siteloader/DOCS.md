# Siteloader

## Anmelden
In der App „Bei Fansly anmelden“ oder „Bei OnlyFans anmelden“ wählen; beides zusammen geht auch. Es öffnet sich ein Fenster
mit der echten Seite, die in einem Browser innerhalb der App läuft. Nach der Anmeldung liest die App die Sitzung selbst aus und schließt das Fenster.
Benutzername und Passwort werden nicht gespeichert. Läuft die Sitzung ab, versucht die App es zuerst mit dem gespeicherten
Browser-Profil und meldet sich sonst in Home Assistant.

Klappt das Fenster nicht, lassen sich die Werte in den Einstellungen unter „Von Hand“ eintragen, mit Anleitung.
Die Anmeldung mit Google oder X kann der jeweilige Anbieter in eingebauten Browsern ablehnen.

## Darsteller
| Status | Bedeutung |
| --- | --- |
| Abonniert | Abo läuft, mit bezahltem Preis und Datum |
| Abgelaufen | früheres Abo ist zu Ende, mit aktuellem Preis |
| Kostenlos | kein Bezahl-Abo nötig bzw. gratis abonniert |
| Nicht abonniert | du folgst, das Bezahl-Abo läuft nicht; mit aktuellem Preis |

Liste, Preise und Abos werden alle 12 Stunden und vor jedem geplanten Lauf abgerufen. Ein Klick auf eine Karte öffnet
Ordner und Lade-Optionen. Die Uhr auf der Karte schaltet die Automatik.

Geladen wird nur, was dein Konto selbst ansehen darf. Kopiergeschützte Videos (bei OnlyFans häufig) werden
übersprungen und im Verlauf gezählt.

## Ordner
Standard ist `/media/siteloader/<name>_fansly` bzw. `<name>_onlyfans`, Käufe liegen unter `Collections/<Seite>`. Erlaubt sind Ordner unter `/media` und `/share`.
Ein geänderter Standard-Ordner gilt für Darsteller, von denen noch nichts geladen wurde.

Pseudonyme stehen in Klammern hinter dem Ordnernamen, z. B. `name_fansly (Alias 1, Alias 2)`.

### Info-Datei
In jedem Ordner liegt die versteckte Datei `.siteloader.json` mit einer festen Kennung, dem Namen, den Pseudonymen, den
verknüpften Profilen und dem ursprünglichen Namen jeder importierten Datei. Wird ein Ordner umbenannt oder verschoben (im
bisherigen oder im Standard-Ordner, bis zwei Ebenen tief), findet die App ihn daran wieder. Namen in Klammern übernimmt sie
als Pseudonyme, bei eigenen Darstellern auch den Namen selbst. Ist ein Ordner gar nicht auffindbar, lädt die App nichts
erneut, sondern meldet es.

### Eigene Darsteller und Verknüpfung
„Hinzufügen“ → „Eigener Darsteller“ legt jemanden an, den es auf keiner Seite gibt. Im Fenster des Darstellers lassen sich
später Profile verknüpfen. Dateien, Pseudonyme und Profile werden dabei zusammengeführt.

## Import
1. Ordner oder Dateien vom eigenen Gerät ins Fenster ziehen, dort auswählen oder Ordner auf dem Server anhaken. Mehrere
   Darsteller-Ordner auf einmal sind möglich. Danach jeden Ordner einem Darsteller zuordnen (oder neu anlegen lassen);
   „Aufteilen“ ordnet die Unterordner einzeln zu.
2. Die App vergleicht jede Datei: gleich große Dateien Byte für Byte, Bilder zusätzlich nach dem Motiv.
3. In der Prüfliste steht je Datei: **Neu**, **Schon vorhanden**, **Gleiches Motiv** (andere Größe oder Qualität) oder Fehler.
   Erst „Übernehmen“ verändert etwas.

Übernommene Dateien heißen `Darstellername - Originalname`; ein schon enthaltener Darstellername oder ein Pseudonym wird
entfernt. Was nicht von der Seite stammt, kommt nach `Andere Quelle`. Taucht es später doch auf der Seite auf, zieht die
Datei von selbst an den richtigen Platz. Erkannt wird sie an der Kennung im Dateinamen (ohne neues Laden) oder am
gleichen Inhalt. Bei abgelaufenen Abos geht das nur, soweit die Seite gesperrte Beiträge noch auflistet; den Rest ordnet
„Stammen von der Seite“ in den Einstellungen des Darstellers ein. Gelöscht werden nur Dateien, die Byte für Byte schon vorhanden sind, und nur wenn
der Haken gesetzt ist. „Rückgängig“ stellt Namen, Ort und gelöschte Doppelte wieder her.

Vom eigenen Gerät werden Kopien hochgeladen, dort ändert sich nichts. Bis zum Übernehmen liegen sie im versteckten Ordner
`.siteloader-eingang` im Standard-Ordner. „Aus der Liste nehmen“ räumt Reste auf, vergessene Uploads löscht die App nach
zwei Tagen. Das Fenster muss während des Hochladens offen bleiben.

„Ordner unverändert übernehmen“ (nur Server-Ordner) macht einen vorhandenen Ordner ohne Änderung zum Ordner des Darstellers.

## Medien
Zeitachse aller gesicherten Bilder und Videos mit Filtern und Betrachter. Der Index aktualisiert sich nach Downloads und
Importen; für von Hand geänderte Dateien gibt es in den Einstellungen „Ordner abgleichen und Index aktualisieren“.
Andere Apps können über die [Schnittstelle](https://github.com/IngoPodolak/Siteloader/blob/main/docs/API.md) lesen.

## OnlyFans-Zugriffsregeln
OnlyFans verlangt signierte Anfragen und ändert die Regeln dafür regelmäßig. Die App lädt sie aus drei öffentlich gepflegten
GitHub-Listen und wechselt bei Ablehnung zur nächsten. Dorthin werden keine Anmeldedaten gesendet.

## Entitäten (MQTT)
Angemeldet, Lädt, Bezahlte Abos, Abo-Kosten, Nächstes Abo-Datum, Dateien, Neue Dateien (24 h), Nächste Aktualisierung sowie die
Tasten „Jetzt aktualisieren“ und „Downloads abbrechen“. Namen erscheinen nur, wenn es in den Einstellungen erlaubt ist.

## Sammlung wieder einlesen
Nach einer Neuinstallation: **Einstellungen → Sammlung einlesen** und den Ordner der Sammlung wählen. Die App erkennt jeden
Darsteller an seiner Info-Datei und stellt Profile, Pseudonyme, Herkunft, Prüfsummen und ursprüngliche Dateinamen wieder her.
Keine Datei wird verschoben. Nur die Anmeldung bei den Seiten, der Verlauf und die Import-Liste sind danach neu.
