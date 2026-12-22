# Site Downloader

Home-Assistant-App, die Inhalte der eigenen Konten bei Fansly und OnlyFans sichert. Funktionsumfang nach
[Fansly Downloader NG](https://github.com/prof79/fansly-downloader-ng), mit Weboberfläche im Bubble-Card-Stil.

- Anmeldung in einem Popup-Fenster, die Sitzung übernimmt die App selbst
- Darstellerliste mit Status (kostenlos, abonniert, abgelaufen) und aktuellem Preis
- eigener Download-Ordner je Darsteller, vorhandene Downloads importieren
- Import mit genauem Dateivergleich, Prüfliste und Rückgängig
- Medien-Zeitachse mit Vorschaubildern, lesende [Schnittstelle](docs/API.md) für andere Apps
- Beiträge, Nachrichten, Käufe und einzelne Beiträge laden, ohne Doppelte
- Zeitplan und Hinweise auf laufende bezahlte Abos

Anleitung: [DOCS.md](site_downloader/DOCS.md)

## Entwicklung
```
pip install aiohttp "paho-mqtt<2" pillow numpy imagehash pytest
python -m pytest tests          # nutzt einen nachgebildete Server
```

## Lizenz und Hinweise
GPL-3.0, weil die Anbindungen auf Fansly Downloader NG (prof79 und Mitwirkende) und
[OF-Scraper](https://github.com/datawhores/OF-Scraper) (datawhores und Mitwirkende) aufbauen. Das Projekt steht in keiner
Verbindung zu Fansly oder OnlyFans. Es umgeht weder Bezahlschranken noch Kopierschutz. Die Inhalte gehören den Darstellern und sind nur für den eigenen
Gebrauch bestimmt, nicht zum Weitergeben.
