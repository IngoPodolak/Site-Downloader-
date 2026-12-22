# Site Downloader

## Anmelden
In der App auf „Bei Fansly anmelden“ tippen. Es öffnet sich ein Fenster mit der echten Fansly-Seite, die in einem Browser
innerhalb der App läuft. Nach der Anmeldung liest die App das Anmelde-Token selbst aus und schließt das Fenster.
Benutzername und Passwort werden nicht gespeichert. Läuft das Token ab, versucht die App es zuerst mit dem gespeicherten
Browser-Profil und meldet sich sonst in Home Assistant.

Klappt das Fenster nicht, lässt sich das Token von Hand eintragen („Token eintragen“, mit Anleitung).
Die Anmeldung mit Google oder X kann der jeweilige Anbieter in eingebauten Browsern ablehnen.

## Darsteller
| Status | Bedeutung |
| --- | --- |
| Abonniert | Abo läuft, mit bezahltem Preis und Datum |
| Abgelaufen | früheres Abo ist zu Ende, mit aktuellem Preis |
| Kostenlos | bietet kein Bezahl-Abo an |
| Nicht abonniert | du folgst, das Bezahl-Abo läuft nicht; mit aktuellem Preis |

Liste, Preise und Abos werden alle 12 Stunden und vor jedem geplanten Lauf abgerufen. Ein Klick auf eine Karte öffnet
Ordner und Lade-Optionen. Die Uhr auf der Karte schaltet die Automatik.

Geladen wird nur, was dein Konto selbst ansehen darf. Kopiergeschützte Videos werden übersprungen.

## Ordner
Standard ist `/media/site-downloader/<name>_fansly`. Erlaubt sind Ordner unter `/media` und `/share`.
Ein geänderter Standard-Ordner gilt für Darsteller, von denen noch nichts geladen wurde.

## Import
Vorhandene Dateien bleiben an Ort und Stelle und werden nicht umbenannt. Dateien von Fansly Downloader (NG) erkennt die App
an der Kennung im Namen (`_id_123…`). Andere Dateien erkennt sie auf Wunsch am Inhalt.

## Entitäten (MQTT)
Angemeldet, Lädt, Bezahlte Abos, Abo-Kosten, Nächstes Abo-Datum, Dateien, Neue Dateien (24 h), Nächste Aktualisierung sowie die
Tasten „Jetzt aktualisieren“ und „Downloads abbrechen“. Namen erscheinen nur, wenn es in den Einstellungen erlaubt ist.
