"""Anbindung an Fansly.

Schnittstelle, Kopfzeilen und Medien-Auswahl nach Fansly Downloader NG (prof79 und Mitwirkende, GPL-3.0).
Es wird nur geladen, was das angemeldete Konto selbst ansehen darf; Bezahlschranken werden nicht umgangen.
"""
import asyncio
import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import aiohttp

log = logging.getLogger("sd.fansly")
API = os.environ.get("SD_API", "https://apiv3.fansly.com") + "/api/v1/"
WS = os.environ.get("SD_WS", "wss://wsv3.fansly.com")
SITE = os.environ.get("SD_SITE", "https://fansly.com")
FALLBACK_KEY = "necvac-govry3-tybkYz"
KEY_PATTERNS = [
    (r'this\.checkKey_\s*=\s*["\']([^"\']+)["\']', lambda m: m[1]),
    (r'i\.push\s*\(\s*"([^"]+)"\s*\)\s*,\s*i\.push\s*\(\s*"([^"]+)"\s*\)\s*,\s*i\.push\s*\(\s*"([^"]+)"\s*\)\s*,'
     r'\s*this\.checkKey_\s*=\s*i\.join\s*\(\s*"-"\s*\)', lambda m: "-".join(m.groups())),
    (r'this\.checkKey_\s*=\s*\["([^"]+)","([^"]+)"\]\.reverse\(\)\.join\("-"\)\+"([^"]+)"',
     lambda m: f"{m[2]}-{m[1]}{m[3]}"),
]


class ApiError(Exception):
    pass


class AuthError(ApiError):
    """Anmeldung fehlt oder ist abgelaufen."""


def cyrb53(text):
    m = 0xFFFFFFFF
    h1, h2 = 0xDEADBEEF, 0x41C6CE57
    for ch in text:
        h1 = ((h1 ^ ord(ch)) * 2654435761) & m
        h2 = ((h2 ^ ord(ch)) * 1597334677) & m
    h1 = ((h1 ^ (h1 >> 16)) * 2246822507) & m
    h1 ^= ((h2 ^ (h2 >> 13)) * 3266489909) & m
    h2 = ((h2 ^ (h2 >> 16)) * 2246822507) & m
    h2 ^= ((h1 ^ (h1 >> 13)) * 3266489909) & m
    return 4294967296 * (2097151 & h2) + h1


def find_key(js):
    for pattern, build in KEY_PATTERNS:
        m = re.search(pattern, js)
        if m:
            return build(m)
    return None


def seconds(ts):
    """Zeitangaben kommen teils in Sekunden, teils in Millisekunden."""
    ts = int(ts or 0)
    return ts // 1000 if ts > 100_000_000_000 else ts


class Fansly:
    def __init__(self, account, settings):
        self.account = account          # JsonStore: token, user_agent, device_id, check_key …
        self.settings = settings
        self.http = None
        self.session_id = None
        self._key_time = 0
        self._last = 0
        self._lock = asyncio.Lock()

    @property
    def token(self):
        return self.account.get("token") or ""

    async def client(self):
        if self.http is None or self.http.closed:
            self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=30, sock_read=90))
        return self.http

    async def close(self):
        if self.http:
            await self.http.close()

    def reset(self):
        self.session_id = None

    def headers(self, url=None):
        h = {"Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
             "Origin": "https://fansly.com", "Referer": "https://fansly.com/",
             "User-Agent": self.account.get("user_agent") or "Mozilla/5.0"}
        if self.trusted(url or API):
            h["authorization"] = self.token
        return h

    @staticmethod
    def trusted(url):
        """Das Anmelde-Token geht ausschließlich an Fansly selbst."""
        host = urlsplit(url).hostname or ""
        return host == "fansly.com" or host.endswith(".fansly.com") or host == urlsplit(API).hostname

    async def _raw(self, path, params=None, signed=True):
        url = API + path
        # Anfragen nacheinander und mit Abstand, damit Fansly nicht drosselt
        async with self._lock:
            wait = self._last + random.uniform(0.5, 1.0) * float(os.environ.get("SD_PACE", "1")) - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.time()
        headers = self.headers(url)
        if signed:
            device = self.account.get("device_id") or ""
            check = f"{self.check_key()}_{urlsplit(url).path}_{device}"
            headers.update({"fansly-client-id": device, "fansly-client-check": f"{cyrb53(check):x}",
                            "fansly-client-ts": str(int(time.time() * 1000) + random.randint(-5000, 5000))})
            if self.session_id:
                headers["fansly-session-id"] = self.session_id
        http = await self.client()
        for attempt in range(5):
            async with http.get(url, params={**(params or {}), "ngsw-bypass": "true"}, headers=headers) as r:
                if r.status == 429:
                    pause = min(300, 15 * 2 ** attempt)
                    log.info("Fansly drosselt – warte %s s", pause)
                    await asyncio.sleep(pause)
                    continue
                if r.status == 401:
                    raise AuthError("Fansly-Anmeldung ist abgelaufen – bitte neu anmelden")
                if r.status != 200:
                    raise ApiError(f"Fansly antwortet mit Fehler {r.status} ({path.split('?')[0]})")
                data = await r.json(content_type=None)
                if not data.get("success"):
                    raise ApiError(f"Fansly meldet einen Fehler ({path.split('?')[0]})")
                return data["response"]
        raise ApiError("Fansly drosselt die Anfragen – bitte später erneut versuchen")

    def check_key(self):
        return self.settings.get("check_key") or self.account.get("check_key") or FALLBACK_KEY

    async def _refresh_key(self):
        """Den Prüfschlüssel aus der Fansly-Seite lesen (ändert sich gelegentlich)."""
        if time.time() - self._key_time < 86400:
            return
        self._key_time = time.time()
        try:
            http = await self.client()
            async with http.get(SITE + "/", headers=self.headers("https://x")) as r:
                m = re.search(r'\ssrc\s*=\s*"(main\..*?\.js)"', await r.text())
            if not m or m[1] == self.account.get("main_js"):
                return
            async with http.get(f"{SITE}/{m[1]}", headers=self.headers("https://x")) as r:
                key = find_key(await r.text())
            if key:
                self.account.update(check_key=key, main_js=m[1])
            else:
                log.warning("Prüfschlüssel nicht gefunden – bisheriger wird weiter benutzt")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            log.warning("Prüfschlüssel nicht abrufbar: %s", err)

    async def connect(self):
        """Gerätekennung und Sitzung vorbereiten."""
        if not self.token:
            raise AuthError("Nicht bei Fansly angemeldet")
        await self._refresh_key()
        if time.time() - (self.account.get("device_time") or 0) > 3 * 3600 or not self.account.get("device_id"):
            self.account.update(device_id=str(await self._raw("device/id", signed=False)), device_time=time.time())
        if self.session_id:
            return
        me = (await self._raw("account/me"))["account"]
        self.account.update(account_id=str(me["id"]), username=me.get("username") or "")
        http = await self.client()
        async with http.ws_connect(WS, origin="https://fansly.com", timeout=aiohttp.ClientWSTimeout(ws_close=10),
                                   headers={"User-Agent": self.account.get("user_agent") or "Mozilla/5.0"}) as ws:
            await ws.send_str(json.dumps({"t": 1, "d": json.dumps({"token": self.token})}))
            msg = json.loads(await ws.receive_str(timeout=20))
            if int(msg.get("t", 0)) == 0:
                raise AuthError("Fansly hat die Sitzung abgelehnt – bitte neu anmelden")
            self.session_id = json.loads(msg["d"])["session"]["id"]

    async def get(self, path, params=None):
        await self.connect()
        return await self._raw(path, params)

    # ------------------------------------------------------------ Konto und Darsteller
    async def following(self):
        out, offset = [], 0
        while True:
            page = await self.get(f"account/{self.account.get('account_id')}/following",
                                  {"before": "0", "after": "0", "limit": "100", "offset": str(offset)})
            if not page:
                return out
            out += [str(x["accountId"]) for x in page]
            offset += len(page)

    async def subscriptions(self):
        return (await self.get("subscriptions")).get("subscriptions") or []

    async def accounts(self, ids):
        out = []
        for i in range(0, len(ids), 50):
            out += await self.get("account", {"ids": ",".join(ids[i:i + 50])})
        return out

    async def account_by_name(self, name):
        found = await self.get("account", {"usernames": name})
        return found[0] if found else None

    # ------------------------------------------------------------ Inhalte
    async def media_infos(self, ids):
        out = []
        for i in range(0, len(ids), 100):
            out += [m for m in await self.get("account/media", {"ids": ",".join(ids[i:i + 100])}) if m]
        return out

    async def timeline(self, cid, cursor):
        return await self.get(f"timelinenew/{cid}", {"before": str(cursor), "after": "0", "wallId": "",
                                                     "contentSearch": ""})

    async def message_group(self, cid):
        for g in (await self.get("group")).get("groups") or []:
            if any(str(u.get("userId")) == str(cid) for u in g.get("users") or []):
                return g["id"]
        return None

    async def messages(self, group, cursor):
        params = {"groupId": str(group), "limit": "25"}
        if cursor != "0":
            params["before"] = str(cursor)
        return await self.get("message", params)

    async def purchases(self):
        orders = (await self.get("account/media/orders/", {"limit": "9999", "offset": "0"}))
        return [str(o["accountMediaId"]) for o in orders.get("accountMediaOrders") or []]

    async def post(self, post_id):
        return await self.get("post", {"ids": str(post_id)})


# ---------------------------------------------------------------- Auswertung
def media_ids(obj):
    """Alle Medien-IDs eines Beitrags/einer Seite, Pakete aufgelöst, Reihenfolge erhalten."""
    ids = [str(m["id"]) for m in obj.get("accountMedia") or [] if m]
    for bundle in obj.get("accountMediaBundles") or []:
        ids += [str(i) for i in (bundle or {}).get("accountMediaIds") or []]
    return list(dict.fromkeys(ids))


@dataclass
class Item:
    id: str
    account_media_id: str
    creator_id: str
    url: str
    kind: str
    ext: str
    created: int
    preview: bool


def _mime(m):
    return {"application/vnd.apple.mpegurl": "video/mp4", "audio/mp4": "audio/mp3"}.get(m, m or "")


def _signed(loc):
    url, meta = loc["location"], loc.get("metadata") or {}
    if "Key-Pair-Id" not in url and meta.get("Key-Pair-Id"):
        url += ("&" if "?" in url else "?") + urlencode(
            {k: meta[k] for k in ("Policy", "Key-Pair-Id", "Signature") if k in meta}, safe="~-_")
    return url


def parse_media(info):
    """Beste für das Konto freigeschaltete Fassung wählen. None = gesperrt."""
    preview = info.get("previewId") is not None and not info.get("access")
    src = info.get("preview" if preview else "media") or {}
    want = _mime(src.get("mimetype"))
    best = None
    for c in [src, *(src.get("variants") or [])]:
        if not c.get("locations") or _mime(c.get("mimetype")) != want:
            continue
        url = _signed(c["locations"][0])
        ext = urlsplit(url).path.rsplit(".", 1)[-1].lower()
        # Größte Auflösung; bei Gleichstand die direkte Datei statt des Streams
        rank = ((c.get("width") or 0) * (c.get("height") or 0), ext != "m3u8")
        if best is None or rank > best[0]:
            best = (rank, c, url, ext)
    if not best:
        return None
    _, c, url, ext = best
    kind = want.split("/")[0]
    if kind not in ("image", "video", "audio") or not re.fullmatch(r"[a-z0-9]{2,5}", ext):
        return None
    if kind == "audio" and ext == "mp4":
        ext = "mp3"
    return Item(id=str(int(c["id"])), account_media_id=str(info["id"]), creator_id=str(info.get("accountId") or ""),
                url=url, kind=kind, ext=ext, preview=preview,
                created=seconds(c.get("updatedAt") or c.get("createdAt") or info.get("createdAt") or time.time()))


def avatar_url(acc):
    av = acc.get("avatar") or {}
    best = None
    for v in [*(av.get("variants") or []), av]:
        if v.get("locations") and str(v.get("mimetype", "")).startswith("image"):
            w = v.get("width") or 9999
            if best is None or abs(w - 300) < abs(best[0] - 300):
                best = (w, _signed(v["locations"][0]))
    return best[1] if best else None


def list_price(acc):
    """Günstigster Monatspreis der Abo-Stufen in 1/1000 US-Dollar; 0 = kein Bezahl-Abo, None = unbekannt."""
    if "subscriptionTiers" not in acc:
        return None
    now, prices = time.time(), []
    for tier in acc.get("subscriptionTiers") or []:
        base = int(tier.get("price") or 0)
        month = [p for p in tier.get("plans") or [] if int(p.get("billingCycle") or 30) <= 31]
        for plan in month:
            base = int(plan.get("price") or base)
            for promo in plan.get("promos") or []:
                start, end = seconds(promo.get("startsAt")), seconds(promo.get("endsAt"))
                if promo.get("price") is not None and start <= now and (not end or end > now) \
                        and int(promo.get("status", 1)) == 1:
                    base = min(base, int(promo["price"]))
        prices.append(base)
    return min(prices) if prices else 0


def classify(acc, sub, now=None):
    """Status und Preise eines Darstellers aus Konto- und Abo-Daten."""
    now = now or time.time()
    price = list_price(acc)
    out = {"price": price, "sub_price": None, "tier": None, "ends_at": None, "auto_renew": None}
    if sub:
        ends = seconds(sub.get("endsAt"))
        renew = sub.get("autoRenew")
        out.update(sub_price=int(sub.get("renewPrice") or sub.get("price") or 0), ends_at=ends or None,
                   tier=sub.get("subscriptionTierName"), auto_renew=None if renew is None else int(bool(renew)))
        out["status"] = "abo" if ends > now else "abgelaufen"
    elif acc.get("subscribed"):
        out["status"] = "abo"
    elif price == 0:
        out["status"] = "kostenlos"
    else:
        out["status"] = "gefolgt"
    return out


def newest_subs(subs):
    """Je Darsteller das am längsten laufende Abo."""
    out = {}
    for s in subs:
        cid = str(s.get("accountId"))
        if cid not in out or seconds(s.get("endsAt")) > seconds(out[cid].get("endsAt")):
            out[cid] = s
    return out


# ---------------------------------------------------------------- Videostreams (HLS)
def hls_cookies(url):
    q = parse_qs(urlsplit(url).query)
    vals = {f"CloudFront-{k}": q[k][0] for k in ("Key-Pair-Id", "Policy", "Signature") if k in q}
    return "; ".join(f"{k}={v}" for k, v in vals.items())


def absolute(base, ref):
    if ref.startswith(("http://", "https://")):
        return ref
    p = urlsplit(base)
    path = ref if ref.startswith("/") else p.path.rsplit("/", 1)[0] + "/" + ref
    return urlunsplit((p.scheme, p.netloc, path.split("?")[0], path.partition("?")[2], ""))


def parse_playlist(text, base):
    """Liefert {'variants': [(pixel, url, ton_url)], 'segments': [...], 'encrypted': bool}."""
    variants, segments, audio, encrypted, pending = [], [], {}, False, None
    for line in (x.strip() for x in text.splitlines()):
        attrs = dict((k, v.strip('"')) for k, v in re.findall(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', line))
        if line.startswith("#EXT-X-MEDIA:") and attrs.get("TYPE") == "AUDIO" and attrs.get("URI"):
            audio.setdefault(attrs.get("GROUP-ID"), absolute(base, attrs["URI"]))
        elif line.startswith("#EXT-X-STREAM-INF:"):
            w, _, h = attrs.get("RESOLUTION", "0x0").partition("x")
            pending = (int(w) * int(h), attrs.get("AUDIO"))
        elif line.startswith("#EXT-X-KEY:") and attrs.get("METHOD") != "NONE":
            encrypted = True
        elif line.startswith("#EXT-X-MAP:"):
            segments.append(absolute(base, attrs["URI"]))
        elif line and not line.startswith("#"):
            if pending:
                variants.append((pending[0], absolute(base, line), pending[1]))
                pending = None
            else:
                segments.append(absolute(base, line))
    return {"variants": [(p, u, audio.get(a)) for p, u, a in variants], "segments": segments, "encrypted": encrypted}
