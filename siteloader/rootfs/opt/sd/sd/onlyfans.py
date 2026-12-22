"""Anbindung an OnlyFans.

Schnittstelle und Signierung nach OF-Scraper (datawhores und Mitwirkende, GPL-3.0).
Geladen wird nur, was das angemeldete Konto selbst ansehen darf. Kopiergeschützte Videos (DRM) werden übersprungen
und gezählt, nicht entschlüsselt.
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

import aiohttp

from .site import LOCKED, PROTECTED, ApiError, AuthError, Closed, Item, Site

log = logging.getLogger("sd.onlyfans")
HOME = os.environ.get("SD_OF_SITE", "https://onlyfans.com")
API = "/api2/v2/"
APP_TOKEN = "33d57ade8c02dbc5a333db99ff9ae26a"
# Öffentlich gepflegte Signier-Regeln; OnlyFans ändert sie immer wieder. Dorthin gehen keine Anmeldedaten.
RULES = os.environ.get("SD_OF_RULES", " ".join(
    "https://raw.githubusercontent.com/" + p for p in (
        "DATAHOARDERS/dynamic-rules/main/onlyfans.json", "rafa-9/dynamic-rules/main/rules.json",
        "xagler/dynamic-rules/main/onlyfans.json"))).split()
FEED = {"limit": "50", "order": "publish_date_desc", "skip_users": "all", "skip_users_dups": "1", "format": "infinite"}


def read_rule(raw):
    """Regel streng prüfen – sie kommt von fremden Servern."""
    if raw.get("suffix"):
        start, end = str(raw["prefix"]), str(raw["suffix"])
    else:
        m = re.fullmatch(r"(\w+):\{\}:\{:x\}:(\w+)", str(raw["format"]))
        if not m:
            raise ValueError("unbekanntes Format")
        start, end = m.groups()
    idx = [int(i) for i in raw["checksum_indexes"]]
    if not idx or not all(0 <= i < 40 for i in idx) or not re.fullmatch(r"\w+", start + end):
        raise ValueError("ungültige Werte")
    token = str(raw.get("app_token") or raw.get("app-token") or APP_TOKEN)
    return {"param": str(raw["static_param"]), "start": start, "end": end, "idx": idx,
            "const": int(raw["checksum_constant"]), "app": token if re.fullmatch(r"\w{16,64}", token) else APP_TOKEN}


def sign(rule, path, user, now=None):
    stamp = str(now or int(time.time() * 1000))
    digest = hashlib.sha1("\n".join([rule["param"], stamp, path, str(user)]).encode(), usedforsecurity=False).hexdigest()
    check = abs(sum(ord(digest[i]) for i in rule["idx"]) + rule["const"])
    return {"time": stamp, "sign": f"{rule['start']}:{digest}:{check:x}:{rule['end']}"}


def stamp(text):
    """ISO-Zeit in Unix-Zeit."""
    if not text:
        return 0
    try:
        t = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return 0
    return int((t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp())


def mill(usd):
    return None if usd is None else round(float(usd) * 1000)


class OnlyFans(Site):
    key, label, home = "onlyfans", "OnlyFans", HOME
    suffix, prefix = "_onlyfans", "of-"
    hosts = ("onlyfans.com", urlsplit(HOME).hostname)
    pause = (1.0, 2.0)

    def __init__(self, account, settings):
        super().__init__(account, settings)
        self.rule, self.rule_no, self.rule_time = None, 0, 0
        self.checked = False

    def reset(self):
        self.checked = False

    def headers(self, url=None):
        h = {"Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
             "Referer": HOME + "/", "User-Agent": self.agent()}
        if self.trusted(url or HOME):
            h["Cookie"] = f"auth_id={self.cred.get('auth_id', '')}; sess={self.cred.get('sess', '')}"
        return h

    # ------------------------------------------------------------ Signierte Anfragen
    async def load_rule(self, skip=False):
        if skip:
            self.rule_no += 1
        elif self.rule and time.time() - self.rule_time < 6 * 3600:
            return
        http, problems = await self.client(), []
        for n in range(len(RULES)):
            url = RULES[(self.rule_no + n) % len(RULES)]
            try:
                async with http.get(url, timeout=aiohttp.ClientTimeout(total=20)) as r:
                    if r.status != 200:
                        raise ValueError(f"Fehler {r.status}")
                    self.rule = read_rule(json.loads(await r.text()))
                self.rule_no, self.rule_time = (self.rule_no + n) % len(RULES), time.time()
                return
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError) as err:
                problems.append(str(err) or type(err).__name__)
        if not self.rule:
            raise ApiError("Keine gültigen OnlyFans-Zugriffsregeln gefunden: " + "; ".join(problems))

    async def _raw(self, path, params=None):
        query = "?" + urlencode(params) if params else ""
        target = API + path + query
        await self.load_rule()
        http, tries, waits = await self.client(), 0, 0
        while True:
            await self.slow()
            headers = {**self.headers(HOME), "app-token": self.rule["app"], "user-id": str(self.cred.get("auth_id", "")),
                       "x-bc": self.cred.get("xbc", ""), **sign(self.rule, target, self.cred.get("auth_id", ""))}
            from yarl import URL  # noqa: PLC0415
            async with http.get(URL(HOME + target, encoded=True), headers=headers, allow_redirects=False) as r:
                if r.status == 429 and waits < 4:
                    waits += 1
                    await asyncio.sleep(min(300, 20 * 2 ** waits))
                    continue
                if r.status in (400, 401):
                    # Abgelehnte Signatur oder abgelaufene Anmeldung: erst die anderen Regeln versuchen
                    tries += 1
                    if tries < len(RULES):
                        await self.load_rule(skip=True)
                        continue
                    raise AuthError("OnlyFans nimmt die Anfrage nicht an – bitte neu anmelden. Hilft das nicht, "
                                    "hat OnlyFans etwas umgestellt und die App braucht ein Update")
                if r.status == 404:
                    return None
                if r.status != 200:
                    raise ApiError(f"OnlyFans antwortet mit Fehler {r.status} ({path})")
                return await r.json(content_type=None)

    async def connect(self):
        if not self.cred.get("auth_id"):
            raise AuthError("Nicht bei OnlyFans angemeldet")
        if self.checked:
            return
        me = await self._raw("users/me")
        if not me or not me.get("isAuth", True) or not me.get("id"):
            raise AuthError("OnlyFans-Anmeldung ist abgelaufen – bitte neu anmelden")
        self.account.update(account_id=str(me["id"]), username=me.get("username") or me.get("name") or "")
        self.checked = True

    async def get(self, path, params=None):
        await self.connect()
        return await self._raw(path, params)

    async def read_login(self, browser, session):
        """Anmelde-Cookies und Gerätekennung der OnlyFans-Seite lesen."""
        jar = await browser.cmd("Network.getCookies", {"urls": [HOME + "/"]}, session=session)
        cookies = {c["name"]: c["value"] for c in jar.get("cookies") or []}
        res = await browser.cmd("Runtime.evaluate", {"expression": "localStorage.getItem('bcTokenSha')",
                                                     "returnByValue": True}, session=session)
        cred = {"auth_id": cookies.get("auth_id"), "sess": cookies.get("sess"), "xbc": res["result"].get("value")}
        return cred if all(cred.values()) and cred["auth_id"] != "0" else None

    # ------------------------------------------------------------ Darsteller
    async def creators(self, manual):
        found, offset = {}, 0
        while True:
            page = await self.get("subscriptions/subscribes", {"offset": str(offset), "limit": "10", "type": "all",
                                                               "format": "infinite"}) or {}
            for u in page.get("list") or []:
                found[str(u["id"])] = u
            if not page.get("hasMore") or offset > 20000:
                break
            offset += 10
        for cid in manual:
            if cid not in found and (u := await self.get(f"users/{cid}")):
                found[cid] = u
        return [normal(u) for u in found.values()]

    async def lookup(self, name):
        u = await self.get(f"users/{name}")
        return normal(u) if u and u.get("id") else None

    # ------------------------------------------------------------ Inhalte
    def areas(self, c, opt):
        uid = self.raw_id(c["id"])
        if opt["get_timeline"]:
            yield "Timeline", "Angeheftete Beiträge", self.single(f"users/{uid}/posts", {**FEED, "pinned": "1"}, uid)
            yield "Timeline", "Beiträge", self.feed(f"users/{uid}/posts", uid, pinned="0")
            yield "Timeline", "Archivierte Beiträge", self.feed(f"users/{uid}/posts/archived", uid)
            yield "Timeline", "Livestreams", self.feed(f"users/{uid}/posts/streams", uid)
        if opt["get_stories"]:
            yield "Stories", "Storys", self.single(f"users/{uid}/stories", {"unf": "1"}, uid)
        if opt["get_messages"]:
            yield "Messages", "Nachrichten", self.message_pages(uid)

    @staticmethod
    def rows(page):
        return (page if isinstance(page, list) else (page or {}).get("list")) or []

    async def single(self, path, params, uid):
        yield [m for p in self.rows(await self.get(path, params)) for m in parse_post(p, uid)]

    async def feed(self, path, uid, **extra):
        before = None
        while True:
            page = await self.get(path, {**FEED, **extra, **({"beforePublishTime": before} if before else {})})
            posts = self.rows(page)
            if posts:
                yield [m for p in posts for m in parse_post(p, uid)]
            nxt = str(page.get("tailMarker") or posts[-1].get("postedAtPrecise") or "") if posts else ""
            if not posts or not page.get("hasMore") or not nxt or nxt == before:
                return
            before = nxt

    async def message_pages(self, uid):
        last = None
        while True:
            page = await self.get(f"chats/{uid}/messages", {"limit": "50", **({"id": last} if last else {}),
                                                            "order": "desc", "skip_users": "all", "skip_users_dups": "1"})
            rows = self.rows(page)
            if not rows:
                return
            # Eigene, selbst verschickte Medien gehören nicht zum Darsteller
            yield [m for p in rows if str((p.get("fromUser") or {}).get("id") or uid) == uid for m in parse_post(p, uid)]
            if not page.get("hasMore") or str(rows[-1]["id"]) == last:
                return
            last = str(rows[-1]["id"])

    async def purchases(self):
        offset = 0
        while True:
            page = await self.get("posts/paid/all", {"limit": "50", "skip_users": "all", "format": "infinite",
                                                     "offset": str(offset)}) or {}
            rows = self.rows(page)
            yield [m for p in rows for m in parse_post(p, str((p.get("author") or p.get("fromUser") or {}).get("id") or ""))]
            offset += len(rows)
            if not rows or not page.get("hasMore"):
                return

    async def post(self, post_id):
        p = await self.get(f"posts/{post_id}")
        uid = str(((p or {}).get("author") or {}).get("id") or "")
        if not uid:
            return None, []
        u = await self.get(f"users/{uid}") or {"id": uid}
        return normal(u), parse_post(p, uid)


# ---------------------------------------------------------------- Auswertung
def parse_post(post, uid):
    """Alle Medien eines Beitrags, einer Nachricht oder Story."""
    out = []
    for m in post.get("media") or []:
        kind = {"photo": "image", "video": "video", "gif": "video", "audio": "audio"}.get(m.get("type"))
        files = m.get("files") or {}
        if not kind or not m.get("canView", True):
            out.append(Closed(LOCKED, m.get("id")))
            continue
        full = files.get("full") or {}
        url = full.get("url") or (files.get("source") or {}).get("url") or (m.get("source") or {}).get("source")
        if not url:
            sizes = {int(k): v for k, v in (m.get("videoSources") or {}).items() if str(k).isdigit() and v}
            url = sizes[max(sizes)] if sizes else None
        if not url:
            out.append(Closed(PROTECTED if files.get("drm") else LOCKED, m.get("id")))
            continue
        ext = urlsplit(url).path.rsplit(".", 1)[-1].lower()
        if not re.fullmatch(r"[a-z0-9]{2,5}", ext):
            ext = {"image": "jpg", "video": "mp4", "audio": "mp3"}[kind]
        when = m.get("createdAt") or post.get("postedAt") or post.get("createdAt")
        out.append(Item(id=str(int(m["id"])), creator_id=f"of-{uid}", url=url, kind=kind, ext=ext,
                        created=stamp(when) or int(time.time())))
    return out


def normal(u):
    """Einheitliche Angaben zu einem Darsteller, Preise in 1/1000 US-Dollar."""
    data, now = u.get("subscribedByData") or {}, time.time()
    # Günstigster Preis, den das Konto jetzt bekommen würde
    promos = [p["price"] for p in u.get("promotions") or [] if p.get("canClaim") and p.get("price") is not None]
    listed = u.get("currentSubscribePrice")
    if listed is None or data:
        listed = data.get("regularPrice", u.get("subscribePrice"))
    prices = [p for p in [listed, *promos] if p is not None]
    price = mill(min(prices)) if prices else None
    ends = stamp(data.get("expiredAt") or u.get("subscribedByExpireDate"))
    active = bool(u.get("subscribedBy")) or ends > now
    out = {"id": f"of-{u['id']}", "username": u.get("username") or str(u["id"]), "display": u.get("name") or "",
           "avatar": (u.get("avatarThumbs") or {}).get("c144") or u.get("avatar"), "following": 0,
           "images": u.get("photosCount") or 0, "videos": u.get("videosCount") or 0, "price": price,
           "sub_price": None, "tier": None, "ends_at": None, "auto_renew": None}
    if active:
        paid = mill(data.get("price"))
        if paid is None:
            paid = mill(u.get("currentSubscribePrice")) or 0
        renew = u.get("subscribedByAutoprolong")
        out.update(sub_price=paid, ends_at=ends or None, auto_renew=None if renew is None else int(bool(renew)))
        # Kostenlos abonniert, kostet auch bei der Verlängerung nichts
        out["status"] = "abo" if paid or (price and renew) else "kostenlos"
    elif ends:
        out.update(status="abgelaufen", ends_at=ends)
    else:
        out["status"] = "kostenlos" if price == 0 else "gefolgt"
    return out
