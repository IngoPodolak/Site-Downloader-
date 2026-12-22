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
from urllib.parse import urlencode, urlsplit

import aiohttp

from .site import LOCKED, PACE, ApiError, AuthError, Item, Site, seconds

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


class Fansly(Site):
    key, label, home = "fansly", "Fansly", SITE
    suffix, prefix = "_fansly", ""
    hosts = ("fansly.com", urlsplit(API).hostname)

    def __init__(self, account, settings):
        super().__init__(account, settings)
        self.session_id = None
        self._key_time = 0

    @property
    def token(self):
        return self.cred.get("token") or ""

    def reset(self):
        self.session_id = None
        self.account.data["device_id"] = None

    def headers(self, url=None):
        h = {"Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
             "Origin": "https://fansly.com", "Referer": "https://fansly.com/",
             "User-Agent": self.agent()}
        if self.trusted(url or API):
            h["authorization"] = self.token
        return h

    async def _raw(self, path, params=None, signed=True):
        url = API + path
        await self.slow()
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
                                   headers={"User-Agent": self.agent()}) as ws:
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

    # ------------------------------------------------------------ gemeinsame Schnittstelle
    async def creators(self, manual):
        follow = await self.following()
        subs = newest_subs(await self.subscriptions())
        accounts = await self.accounts(list(dict.fromkeys([*follow, *subs, *manual])))
        fset = set(follow)
        return [normal(a, subs.get(str(a["id"])), str(a["id"]) in fset) for a in accounts]

    async def lookup(self, name):
        acc = await self.account_by_name(name)
        if not acc:
            return None
        subs = newest_subs(await self.subscriptions())
        return normal(acc, subs.get(str(acc["id"])), bool(acc.get("following")))

    def areas(self, c, opt):
        """Bereiche als (Ordner, Beschreibung, Seiten); jede Seite ist eine Liste von Medien."""
        if opt["get_timeline"]:
            yield "Timeline", "Beiträge", self.timeline_pages(c)
        if opt["get_messages"]:
            yield "Messages", "Nachrichten", self.message_pages(c["id"])

    async def page_items(self, page):
        return [parse_media(i) for i in await self.media_infos(media_ids(page))]

    async def timeline_pages(self, c):
        cursor, retry = "0", True
        while True:
            page = await self.timeline(c["id"], cursor)
            posts = page.get("posts") or []
            if not posts:
                # Drosselung sieht manchmal wie „keine Beiträge“ aus – am Anfang einmal nachfragen
                if cursor == "0" and retry and (c["images"] or c["videos"]):
                    retry = False
                    await asyncio.sleep(30 * PACE)
                    continue
                return
            yield await self.page_items(page)
            if str(posts[-1]["id"]) == cursor:
                return
            cursor = str(posts[-1]["id"])

    async def message_pages(self, cid):
        group, cursor = await self.message_group(cid), "0"
        while group:
            page = await self.messages(group, cursor)
            entries = page.get("messages") or []
            if not entries:
                return
            yield await self.page_items(page)
            if str(entries[-1]["id"]) == cursor:
                return
            cursor = str(entries[-1]["id"])

    async def purchases(self):
        orders = await self.get("account/media/orders/", {"limit": "9999", "offset": "0"})
        ids = [str(o["accountMediaId"]) for o in orders.get("accountMediaOrders") or []]
        yield [parse_media(i) for i in await self.media_infos(ids)]

    async def post(self, post_id):
        """Einzelner Beitrag: (Darsteller, Medien)."""
        post = await self.get("post", {"ids": str(post_id)})
        if not media_ids(post):
            return None, []
        src = (post.get("accountMediaBundles") or post.get("accountMedia"))[0]
        cid = str(src["accountId"])
        acc = next((a for a in post.get("accounts") or [] if str(a["id"]) == cid), {"id": cid, "username": cid})
        return normal(acc, None, False), await self.page_items(post)

    async def read_login(self, browser, session):
        """Token aus dem Speicher der Fansly-Seite lesen."""
        res = await browser.cmd("Runtime.evaluate", {"expression": "localStorage.getItem('session_active_session')",
                                                     "returnByValue": True}, session=session)
        raw = res["result"].get("value")
        token = json.loads(raw).get("token") if raw else None
        return {"token": token} if token else None


# ---------------------------------------------------------------- Auswertung
def media_ids(obj):
    """Alle Medien-IDs eines Beitrags/einer Seite, Pakete aufgelöst, Reihenfolge erhalten."""
    ids = [str(m["id"]) for m in obj.get("accountMedia") or [] if m]
    for bundle in obj.get("accountMediaBundles") or []:
        ids += [str(i) for i in (bundle or {}).get("accountMediaIds") or []]
    return list(dict.fromkeys(ids))


def _mime(m):
    return {"application/vnd.apple.mpegurl": "video/mp4", "audio/mp4": "audio/mp3"}.get(m, m or "")


def _signed(loc):
    url, meta = loc["location"], loc.get("metadata") or {}
    if "Key-Pair-Id" not in url and meta.get("Key-Pair-Id"):
        url += ("&" if "?" in url else "?") + urlencode(
            {k: meta[k] for k in ("Policy", "Key-Pair-Id", "Signature") if k in meta}, safe="~-_")
    return url


def parse_media(info):
    """Beste für das Konto freigeschaltete Fassung wählen."""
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
        return LOCKED
    _, c, url, ext = best
    kind = want.split("/")[0]
    if kind not in ("image", "video", "audio") or not re.fullmatch(r"[a-z0-9]{2,5}", ext):
        return LOCKED
    if kind == "audio" and ext == "mp4":
        ext = "mp3"
    return Item(id=str(int(c["id"])), creator_id=str(info.get("accountId") or ""),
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


def normal(acc, sub, following):
    """Einheitliche Angaben zu einem Darsteller."""
    stats = acc.get("timelineStats") or {}
    return {"id": str(acc["id"]), "username": acc.get("username") or str(acc["id"]),
            "display": acc.get("displayName") or "", "avatar": avatar_url(acc), "following": int(following),
            "images": stats.get("imageCount") or 0, "videos": stats.get("videoCount") or 0, **classify(acc, sub)}
