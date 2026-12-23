# Änderungen

## 0.8.2
- Profilbild änderbar: in den Medien „Als Profilbild“ (auch aus einem Video) oder in den Einstellungen des Darstellers ein Bild vom Gerät wählen, mit frei wählbarem Ausschnitt. „Zurücksetzen“ nimmt wieder das Bild der Seite

## 0.8.1
- Importierte OnlyFans-Dateien ohne bekanntes Datum stehen in der Medienansicht nicht mehr beim Tag des Herunterladens: Die App schätzt das Datum anhand der fortlaufenden Mediennummer im Dateinamen und kennzeichnet es mit „ca.“

## 0.8.0
- Neu: Andere Apps (z. B. RAIDPool) können Dateien an einen Darsteller übergeben. Sie legen die Dateien in den Eingangsordner, Siteloader prüft sie wie beim Hochladen und sortiert sie ohne Rückfrage ein. Doppelte werden gelöscht, Ähnliches bleibt im Import zur Entscheidung
- Schnittstelle: `info` nennt Sammlungs- und Eingangsordner, `imports/{id}` zeigt den Stand eines Imports


## 0.7.0
- Die App heißt jetzt durchgehend Siteloader, auch intern. Home Assistant führt sie deshalb als neue App: alte App stoppen, Siteloader installieren, „Sammlung einlesen“, neu anmelden
- Neu: „Sammlung einlesen“ stellt Darsteller und Dateien anhand der Info-Dateien in den Ordnern wieder her, ohne etwas zu verschieben. Der Sammlungsordner lässt sich dabei umbenennen
- Import versucht es erneut, wenn der Speicher kurz nicht antwortet, und die Oberfläche bleibt dabei bedienbar

## 0.5.1
- Behoben: Beim Beenden der App ging die Warteschlange trotzdem verloren
- Beim Abbrechen eines Imports wird die angefangene Datei noch vollständig einsortiert

## 0.5.0
- Laden von der Seite und Import laufen gleichzeitig (am selben Darsteller weiterhin nacheinander)
- Übersicht zeigt die laufenden Vorgänge und was als Nächstes kommt
- „Übernehmen“ wartet nicht mehr auf die übrigen Prüfungen
- Die Warteschlange bleibt bei einem Neustart oder Update erhalten

## 0.4.6
- Import: Ordner, die schon in der Liste stehen oder ohne neue Dateien schon importiert sind, werden bei der Zuordnung gekennzeichnet und nicht noch einmal aufgenommen, auch nach einer Unterbrechung
- Laufende Prüfungen gehen nach einem Neustart oder Update von selbst weiter, schon Geprüftes bleibt erhalten; doppelte Einträge werden dabei zusammengeführt
- Erledigte Importe sind in der Liste eingeklappt

## 0.4.5
- Import erkennt „GIFs“, die in Wahrheit MP4-Videos sind, und legt sie als .mp4 ab (bisher „cannot identify image file“)
- App bleibt bei sehr großen Import-Ordnern bedienbar
- Import-Liste zeigt alle offenen Importe, auch wenn es mehr als 30 sind

## 0.4.4
- Import: Derselbe Ordner wird nicht zweimal aufgenommen, auch wenn der erste Import noch auf „Übernehmen“ wartet; kurz vor dem Übernehmen wird noch einmal verglichen
- Verschiedene Ordner mit gleichem Namen bleiben beim Auswählen getrennt, statt sich zu überschreiben

## 0.4.3
- Importierte Dateien mit der Kennung der Seite im Namen (z. B. „1234567890_9876543210.jpg“) werden beim Laden wiedererkannt, ohne sie erneut herunterzuladen, und aus „Andere Quelle“ einsortiert
- Das gilt auch für gesperrte OnlyFans-Beiträge abgelaufener Abos, soweit die Seite sie noch auflistet
- Neu beim Darsteller: „Stammen von der Seite“ ordnet den Rest aus „Andere Quelle“ von Hand ein

## 0.4.2
- Import ordnet Ordner öfter selbst zu: auch bei anderer Schreibweise, Zusätzen im Ordnernamen und kleinen Tippfehlern, nach der Wahl beim letzten Import und anhand der Dateien
- In der Zuordnung steht, woran ein Darsteller erkannt wurde

## 0.4.1
- Behoben: Beim Zuordnen der Ordner sprang die Auswahl nach einigen Sekunden zurück, ebenso Einstellungen und Häkchen in der Prüfliste
- Die Zuordnung übersteht jetzt auch ein Neuladen der Seite, fertige Uploads lassen sich später weiter zuordnen

## 0.4.0
- Import: Ordner und Dateien vom eigenen Gerät ins Fenster ziehen oder auswählen, auch mehrere Darsteller-Ordner auf einmal
- Ordner auf dem Server: mehrere gleichzeitig anhaken, Sammelordner werden erkannt oder lassen sich aufteilen
- Sammelknöpfe „Unbekannte neu anlegen“ und „Alle übernehmen“

## 0.3.1
- Anmelde-Fenster ließ sich nur einmal öffnen

## 0.3.0
- Versteckte Info-Datei in jedem Darsteller-Ordner; umbenannte und verschobene Ordner werden daran wiedererkannt
- Pseudonyme je Darsteller, auch im Ordnernamen und in der Info-Datei
- Eigene Darsteller ohne Profil, nachträglich mit Fansly und OnlyFans verknüpfbar
- Import mit Prüfliste: genauer Dateivergleich, einheitliche Namen, Ordner „Andere Quelle“, Doppelte auf Wunsch löschen,
  Rückgängig
- Neuer Bereich „Medien“ mit Zeitachse, Vorschaubildern und Betrachter
- Lesende Schnittstelle für andere Apps

## 0.2.1
- Grundsystem fest im Dockerfile statt in der veralteten build.yaml

## 0.2.0
- OnlyFans als zweite Seite: eigene Anmeldung im Popup, Darsteller mit Status und Preis, Beiträge, Archiv, Livestreams,
  Storys, Nachrichten, Käufe und einzelne Beiträge
- Kopiergeschützte Videos werden übersprungen und im Verlauf gezählt

## 0.1.0
- Erste Version: Anmeldung im Popup, Darstellerliste mit Status und Preis, Ordner je Darsteller, Import, Zeitplan,
  Hinweise auf bezahlte Abos, Entitäten in Home Assistant
