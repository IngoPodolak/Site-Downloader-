"""Pfade, App-Optionen und gespeicherte Einstellungen."""
import json
import logging
import os
import threading

DEV = os.environ.get("SD_DEV") == "1"
ROOT = os.environ.get("SD_ROOT", "/tmp/sddev" if DEV else "")
DATA_DIR = ROOT + "/data"
OPTIONS_FILE = DATA_DIR + "/options.json"
SETTINGS_FILE = DATA_DIR + "/settings.json"
STATE_FILE = DATA_DIR + "/state.json"
# Nur innerhalb dieser Ordner darf die App lesen und schreiben
APP_CONFIG = ROOT + "/config"
MEDIA_ROOTS = [ROOT + "/media", ROOT + "/share"]

log = logging.getLogger("sd")

DEFAULTS = {
    # Vor der Umbenennung hieß der Standard-Ordner „site-downloader“; wer ihn benutzt, behält ihn
    "base_folder": ROOT + ("/media/site-downloader" if os.path.isdir(ROOT + "/media/site-downloader") else "/media/siteloader"),
    "folder_suffix": True,          # Ordner heißen „name_fansly“ bzw. „name_onlyfans“
    "separate_timeline": True,
    "separate_messages": True,
    "separate_previews": False,
    "previews": False,
    "get_timeline": True,
    "get_messages": True,
    "get_stories": True,
    "hash_dedupe": True,
    "min_free_gb": 20,
    "auto_new": "none",             # none | abo | all: neue Darsteller automatisch in den Zeitplan
    "schedule": {"mode": "off", "hours": 12, "time": "03:30", "days": [0, 1, 2, 3, 4, 5, 6]},
    "notify_days": 3,
    "notify_renew": True,
    "notify_new": False,
    "notify_login": True,
    "notify_service": "",
    "names_in_ha": False,
    "check_key": "",
}


def load_options():
    opts = {"log_level": "info", "publish_entities": True}
    try:
        with open(OPTIONS_FILE, encoding="utf-8") as fh:
            opts.update(json.load(fh))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as err:
        log.warning("options.json nicht lesbar: %s", err)
    return opts


def write_json(path, data):
    """Atomar und nur für die App lesbar speichern."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


class JsonStore:
    def __init__(self, path, defaults=None):
        self.path = path
        self.lock = threading.RLock()
        self.data = json.loads(json.dumps(defaults or {}))
        try:
            with open(path, encoding="utf-8") as fh:
                self.data.update(json.load(fh))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as err:
            log.warning("%s nicht lesbar: %s", os.path.basename(path), err)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def update(self, **values):
        with self.lock:
            self.data.update(values)
            write_json(self.path, self.data)


def clean_settings(new):
    """Eingaben aus der Oberfläche prüfen; unbekannte Schlüssel werden verworfen."""
    out = {}
    for key, default in DEFAULTS.items():
        if key not in new:
            continue
        val = new[key]
        if key == "schedule":
            mode = val.get("mode")
            if mode not in ("off", "interval", "daily"):
                raise ValueError("Ungültiger Zeitplan")
            hh, mm = (int(x) for x in str(val.get("time") or "03:30").split(":")[:2])
            if not (0 <= hh < 24 and 0 <= mm < 60):
                raise ValueError("Ungültige Uhrzeit")
            days = sorted({int(d) for d in val.get("days") or [] if 0 <= int(d) <= 6})
            if mode == "daily" and not days:
                raise ValueError("Bitte mindestens einen Wochentag wählen")
            val = {"mode": mode, "hours": max(1, min(168, int(val.get("hours") or 12))),
                   "time": f"{hh:02d}:{mm:02d}", "days": days or list(range(7))}
        elif key == "base_folder":
            val = safe_path(val)
        elif key == "auto_new":
            if val not in ("none", "abo", "all"):
                raise ValueError("Ungültige Auswahl")
        elif isinstance(default, bool):
            val = bool(val)
        elif isinstance(default, int):
            val = max(0, min(100000, int(val or 0)))
        else:
            val = str(val or "").strip()[:200]
        out[key] = val
    return out


def safe_path(path, allow_root=False):
    """Pfad prüfen: muss (auch nach Auflösen von Links) in /media oder /share liegen."""
    path = str(path or "").strip()
    if not path.startswith("/") or "\0" in path:
        raise ValueError("Bitte einen Ordner unter /media oder /share wählen")
    full = os.path.realpath(path)
    for root in MEDIA_ROOTS:
        real = os.path.realpath(root)
        if full.startswith(real + os.sep) or (allow_root and full == real):
            return full
    raise ValueError("Der Ordner muss unter /media oder /share liegen")
