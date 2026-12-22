"""Entitäten in Home Assistant über MQTT-Discovery."""
import asyncio
import json
import logging
import os
import threading
import urllib.request

log = logging.getLogger("sd.mqtt")
BASE, PREFIX = "siteloader", "homeassistant"
AVAIL = f"{BASE}/available"
OLD = [("binary_sensor", "angemeldet"), ("binary_sensor", "laedt"), ("sensor", "bezahlte_abos"), ("sensor", "abo_kosten"),
       ("sensor", "naechstes_abo_ende"), ("sensor", "dateien"), ("sensor", "neu_letzter_lauf"), ("sensor", "naechster_lauf"),
       ("button", "aktualisieren"), ("button", "abbrechen")]


def supervisor(path, data=None):
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None
    req = urllib.request.Request("http://supervisor/" + path, headers={"Authorization": f"Bearer {token}",
                                 "Content-Type": "application/json"},
                                 data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"{}")


class Mqtt:
    def __init__(self, app):
        self.app = app
        self.client = self.loop = None
        self.connected = False
        self.error = None
        self.last = {}

    def start(self, loop):
        self.loop = loop
        if self.app.opts.get("publish_entities", True) and os.environ.get("SUPERVISOR_TOKEN"):
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import time  # noqa: PLC0415
        import paho.mqtt.client as mqtt  # noqa: PLC0415
        while True:
            try:
                info = (supervisor("services/mqtt") or {}).get("data") or {}
                if not info.get("host"):
                    raise OSError("Kein MQTT-Broker gefunden")
                ver = getattr(mqtt, "CallbackAPIVersion", None)
                c = mqtt.Client(ver.VERSION2, client_id="ha-siteloader") if ver else \
                    mqtt.Client(client_id="ha-siteloader")
                if info.get("username"):
                    c.username_pw_set(info["username"], info.get("password") or "")
                if info.get("ssl"):
                    c.tls_set()
                c.will_set(AVAIL, "offline", retain=True)
                c.on_connect, c.on_disconnect, c.on_message = self._up, self._down, self._msg
                self.client = c
                c.connect(info["host"], int(info.get("port", 1883)), 60)
                c.loop_forever(retry_first_connection=True)
            except Exception as err:  # noqa: BLE001
                self.error = str(err)
                time.sleep(120)

    def _up(self, client, _u, _f, rc, *_):
        if (rc if isinstance(rc, int) else getattr(rc, "is_failure", False)):
            self.error = f"MQTT-Anmeldung abgelehnt ({rc})"
            return
        self.connected, self.error, self.last = True, None, {}
        client.subscribe([(f"{BASE}/cmd/#", 0), (f"{PREFIX}/status", 0)])
        client.publish(AVAIL, "online", retain=True)
        # Entitäten aus der Zeit als „Site Downloader“ entfernen
        for comp, oid in OLD:
            client.publish(f"{PREFIX}/{comp}/sd_{oid}/config", "", retain=True)
        self.loop.call_soon_threadsafe(self.publish)

    def _down(self, *_):
        self.connected = False

    def _msg(self, _c, _u, msg):
        text = msg.payload.decode("utf-8", "replace")
        if msg.topic == f"{PREFIX}/status":
            if text == "online":
                self.last = {}
                self.loop.call_soon_threadsafe(self.publish)
        elif not msg.retain:
            self.loop.call_soon_threadsafe(self.app.command, msg.topic.rsplit("/", 1)[1], text)

    def publish(self):
        if not self.connected:
            return
        o = self.app.overview()
        paid = o["paid"]
        dev = {"identifiers": ["siteloader"], "name": "Siteloader", "manufacturer": "Podolan",
               "model": "HA-App", "sw_version": self.app.version}
        # Namen erscheinen in Home Assistant nur, wenn das ausdrücklich eingeschaltet ist
        attrs = {"abos": [{"name": p["username"], "seite": p["site"], "preis_usd": p["usd"], "bis": p["ends_iso"]} for p in paid]} \
            if self.app.settings.get("names_in_ha") else {}
        usd = {"unit_of_measurement": "USD", "device_class": "monetary", "suggested_display_precision": 2}
        nxt = next((p["ends_iso"] for p in paid if p["ends_iso"]), None)
        ents = [
            ("binary_sensor", "angemeldet", "Angemeldet", "ON" if any(a["ok"] for a in o["accounts"].values())
             and not any(a["expired"] for a in o["accounts"].values()) else "OFF",
             {"device_class": "connectivity", "entity_category": "diagnostic"}),
            ("binary_sensor", "laedt", "Lädt", "ON" if o["jobs"]["current"] else "OFF", {"device_class": "running"}),
            ("sensor", "bezahlte_abos", "Bezahlte Abos", len(paid), {"icon": "mdi:credit-card-clock",
             "json_attributes_topic": f"{BASE}/attr/abos", "state_class": "measurement"}),
            ("sensor", "abo_kosten", "Abo-Kosten", o["paid_sum"], usd),
            ("sensor", "naechstes_abo_ende", "Nächstes Abo-Datum", nxt or "None", {"device_class": "timestamp"}),
            ("sensor", "dateien", "Dateien", o["files"], {"icon": "mdi:file-multiple", "state_class": "measurement"}),
            ("sensor", "neu_letzter_lauf", "Neue Dateien (24 h)", o["new_24h"], {"icon": "mdi:download"}),
            ("sensor", "naechster_lauf", "Nächste Aktualisierung", o["next_run_iso"] or "None",
             {"device_class": "timestamp"}),
            ("button", "aktualisieren", "Jetzt aktualisieren", None, {"icon": "mdi:refresh"}),
            ("button", "abbrechen", "Downloads abbrechen", None, {"icon": "mdi:stop"}),
        ]
        out = {f"{BASE}/attr/abos": json.dumps(attrs, ensure_ascii=False)}
        for comp, oid, name, state, extra in ents:
            cfg = {"name": name, "unique_id": f"siteloader_{oid}", "default_entity_id": f"{comp}.siteloader_{oid}",
                   "has_entity_name": True, "device": dev, "availability_topic": AVAIL, **extra}
            if comp == "button":
                cfg["command_topic"] = f"{BASE}/cmd/{oid}"
            else:
                cfg["state_topic"] = f"{BASE}/state/{oid}"
                out[cfg["state_topic"]] = str(state)
            out[f"{PREFIX}/{comp}/siteloader_{oid}/config"] = json.dumps(cfg, ensure_ascii=False)
        for topic, val in out.items():
            if self.last.get(topic) != val:
                self.last[topic] = val
                self.client.publish(topic, val, retain=True)


class Notifier:
    """Meldungen in Home Assistant (Glocke und optional ein Handy-Dienst)."""

    def __init__(self, app):
        self.app = app

    def send(self, key, title, text):
        async def run():
            try:
                await asyncio.to_thread(supervisor, "core/api/services/persistent_notification/create",
                                        {"title": f"Siteloader: {title}", "message": text,
                                         "notification_id": f"siteloader_{key}"})
                svc = self.app.settings.get("notify_service", "").removeprefix("notify.")
                if svc.replace("_", "").isalnum():
                    await asyncio.to_thread(supervisor, f"core/api/services/notify/{svc}",
                                            {"title": "Siteloader", "message": f"{title}: {text}"})
            except Exception as err:  # noqa: BLE001
                log.warning("Meldung nicht gesendet: %s", err)
        self.app.bg(run())
