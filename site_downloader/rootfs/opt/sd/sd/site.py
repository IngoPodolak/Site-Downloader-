"""Gemeinsame Basis aller Seiten: HTTP, Tempo, Fehlerarten, Medien und Videostreams."""
import asyncio
import os
import random
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit, urlunsplit

import aiohttp

PACE = float(os.environ.get("SD_PACE", "1"))
LOCKED, PROTECTED = "gesperrt", "kopiergeschützt"


class Closed(str):
    """Nicht ladbares Medium. Kennt die Seite seine Nummer, lassen sich vorhandene Dateien trotzdem zuordnen."""
    id = None

    def __new__(cls, reason, mid=None):
        self = super().__new__(cls, reason)
        self.id = str(mid) if mid else None
        return self


class ApiError(Exception):
    pass


class AuthError(ApiError):
    """Anmeldung fehlt oder ist abgelaufen."""


@dataclass
class Item:
    id: str
    creator_id: str
    url: str
    kind: str
    ext: str
    created: int
    preview: bool = False


def seconds(ts):
    """Zeitangaben kommen teils in Sekunden, teils in Millisekunden."""
    ts = int(ts or 0)
    return ts // 1000 if ts > 100_000_000_000 else ts


class Site:
    key = label = home = suffix = prefix = ""
    hosts = ()                          # nur diese Adressen (und Unteradressen) bekommen die Anmeldung zu sehen
    pause = (0.5, 1.0)

    def __init__(self, account, settings):
        self.account = account          # JsonStore: cred, user_agent, username …
        self.settings = settings
        self.http = None
        self._last = 0
        self._lock = asyncio.Lock()

    # Von jeder Seite umgesetzt:
    #   connect(), headers(url), creators(manual), lookup(name), areas(creator, opt), purchases(), post(ref),
    #   read_login(browser, session)

    @property
    def cred(self):
        return self.account.get("cred") or {}

    @property
    def ok(self):
        return bool(self.cred) and not self.account.get("expired")

    def raw_id(self, cid):
        return str(cid).removeprefix(self.prefix)

    def reset(self):
        pass

    async def client(self):
        if self.http is None or self.http.closed:
            self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=30, sock_read=90),
                                              cookie_jar=aiohttp.DummyCookieJar())
        return self.http

    async def close(self):
        if self.http:
            await self.http.close()

    def trusted(self, url):
        host = urlsplit(url).hostname or ""
        return any(host == h or host.endswith("." + h) for h in self.hosts)

    async def slow(self):
        """Anfragen nacheinander und mit Abstand, damit die Seite nicht drosselt."""
        async with self._lock:
            wait = self._last + random.uniform(*self.pause) * PACE - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.time()

    def agent(self):
        return self.account.get("user_agent") or "Mozilla/5.0"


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
