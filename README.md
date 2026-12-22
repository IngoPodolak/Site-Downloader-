# Site Downloader

Home-Assistant-App, die Inhalte des eigenen Fansly-Kontos sichert. Funktionsumfang nach
[Fansly Downloader NG](https://github.com/prof79/fansly-downloader-ng), mit Weboberfläche im Bubble-Card-Stil.

- Anmeldung in einem Popup-Fenster, das Token übernimmt die App selbst
- Darstellerliste mit Status (kostenlos, abonniert, abgelaufen) und aktuellem Preis
- eigener Download-Ordner je Darsteller, vorhandene Downloads importieren
- Beiträge, Nachrichten, Käufe und einzelne Beiträge laden, ohne Doppelte
- Zeitplan und Hinweise auf laufende bezahlte Abos

Anleitung: [DOCS.md](site_downloader/DOCS.md)

## Entwicklung
```
pip install aiohttp "paho-mqtt<2" pillow numpy imagehash pytest
python -m pytest tests          # nutzt einen nachgebildeten Fansly-Server
```

## Lizenz und Hinweise
GPL-3.0, weil die Fansly-Anbindung auf Fansly Downloader NG (prof79 und Mitwirkende) aufbaut. Das Projekt steht in keiner
Verbindung zu Fansly. Es umgeht keine Bezahlschranken. Die Inhalte gehören den Darstellern und sind nur für den eigenen
Gebrauch bestimmt, nicht zum Weitergeben.
