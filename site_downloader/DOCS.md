# Site Downloader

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
Standard ist `/media/site-downloader/<name>_fansly` bzw. `<name>_onlyfans`, Käufe liegen unter `Collections/<Seite>`. Erlaubt sind Ordner unter `/media` und `/share`.
Ein geänderter Standard-Ordner gilt für Darsteller, von denen noch nichts geladen wurde.

## Import
Vorhandene Dateien bleiben an Ort und Stelle und werden nicht umbenannt. Dateien von Fansly Downloader (NG) erkennt die App
an der Kennung im Namen (`_id_123…`). Andere Dateien erkennt sie auf Wunsch am Inhalt.

## OnlyFans-Zugriffsregeln
OnlyFans verlangt signierte Anfragen und ändert die Regeln dafür regelmäßig. Die App lädt sie aus drei öffentlich gepflegten
GitHub-Listen und wechselt bei Ablehnung zur nächsten. Dorthin werden keine Anmeldedaten gesendet.

## Entitäten (MQTT)
Angemeldet, Lädt, Bezahlte Abos, Abo-Kosten, Nächstes Abo-Datum, Dateien, Neue Dateien (24 h), Nächste Aktualisierung sowie die
Tasten „Jetzt aktualisieren“ und „Downloads abbrechen“. Namen erscheinen nur, wenn es in den Einstellungen erlaubt ist.
