import asyncio
import glob
import os
import shutil
import subprocess
import time
from datetime import datetime

import pytest
from aiohttp import web
from PIL import Image

import mock_fansly as mock
import mock_onlyfans as ofmock
from conftest import OF_PORT, PORT, ROOT
from sd import config, downloader, fansly, hashing, onlyfans, site
from sd.__main__ import App, next_run

MEDIA = ROOT + "/media"


def media_files(folder):
    return sorted(p for p in glob.glob(folder + "/**/*.*", recursive=True) if os.path.isfile(p))


async def idle(app):
    for _ in range(1200):
        if not app.jobs.current and not app.jobs.queue:
            return
        await asyncio.sleep(0.05)
    raise TimeoutError(app.jobs.state())


def run(coro_fn):
    """App und nachgebildeten Server starten, Testablauf ausführen."""
    async def outer():
        for d in ("data", "media"):
            shutil.rmtree(f"{ROOT}/{d}", ignore_errors=True)
            os.makedirs(f"{ROOT}/{d}")
        mock.STATE.update(page_hits=0, bad_checks=0, expired=False)
        runner = web.AppRunner(mock.app(f"http://127.0.0.1:{PORT}"))
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", PORT).start()
        ofrunner = web.AppRunner(ofmock.app(f"http://127.0.0.1:{OF_PORT}"))
        ofmock.STATE.update(expired=False, bad_rule=0, cdn_cookies=[])
        await ofrunner.setup()
        await web.TCPSite(ofrunner, "127.0.0.1", OF_PORT).start()
        app = App()
        app.settings.update(min_free_gb=0)
        app.sent = []
        app.notifier.send = lambda *a: app.sent.append(a)
        loop = asyncio.ensure_future(app.jobs.loop())
        try:
            await coro_fn(app)
        finally:
            loop.cancel()
            await app.browser.stop()
            for s in app.sites.values():
                await s.close()
            await runner.cleanup()
            await ofrunner.cleanup()
    asyncio.run(outer())


async def until(ok, seconds=20):
    """Auf langsamen Rechnern braucht der Browser unterschiedlich lange."""
    for _ in range(seconds * 10):
        if ok():
            await asyncio.sleep(1)
            return
        await asyncio.sleep(0.1)
    raise TimeoutError


async def login(app):
    await app.api_post("login/token", {"site": "fansly", "token": mock.TOKEN})
    await idle(app)


def test_status_und_preise():
    async def flow(app):
        await login(app)
        c = {x["username"]: x for x in app.creators()}
        assert len(c) == 9 and mock.STATE["bad_checks"] <= 1
        assert (c["luna_beispiel"]["status"], c["luna_beispiel"]["sub_price"], c["luna_beispiel"]["auto_renew"]) == ("abo", 9990, 1)
        assert c["demo_kira"]["status"] == "abgelaufen" and c["demo_kira"]["price"] == 12000
        assert c["beispiel_ivy"]["status"] == "kostenlos"
        assert c["sample_zoe"]["status"] == "gefolgt" and c["sample_zoe"]["price"] == 7990
        o = app.overview()
        assert len(o["paid"]) == 3 and o["paid_sum"] == 22.48
        assert "TESTTOKEN" not in str(o) + str(app.settings.data)
        # Hinweis genau einmal je Abo-Zeitraum, ohne Namen
        renew = [s for s in app.sent if s[0] == "renew"]
        assert len(renew) == 1 and "luna" not in renew[0][2]
        app.check_renewals()
        assert len([s for s in app.sent if s[0] == "renew"]) == 1
    run(flow)


def test_laden_und_inkrementell():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1001"]})
        await idle(app)
        base = f"{MEDIA}/site-downloader/luna_beispiel_fansly"
        files = media_files(base)
        # 12 Beiträge + 3 Paket-Zusätze, davon 6 und 12, 54 gesperrt; dazu 1 Nachricht
        assert len(files) == 13, files
        assert len([f for f in files if "/Messages/Pictures/" in f]) == 1
        video = [f for f in files if f.endswith(".mp4")]
        assert len(video) == 1 and "/Timeline/Videos/" in video[0]
        info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,height", "-of", "csv=p=0", video[0]],
                              capture_output=True, text=True, check=True).stdout
        assert "360" in info and "audio" in info
        assert all(hashing.media_id_of(f) and hashing.hash_of_name(f) for f in files)
        assert not glob.glob(base + "/**/.laden*", recursive=True)
        job = app.db.one("SELECT * FROM jobs WHERE kind='creator'")
        assert (job["state"], job["new"], job["failed"]) == ("fertig", 13, 0)
        hits = mock.STATE["page_hits"]
        await app.api_post("download", {"ids": ["1001"]})
        await idle(app)
        job = app.db.one("SELECT * FROM jobs WHERE kind='creator' ORDER BY id DESC")
        assert job["new"] == 0 and job["skipped"] > 0
        assert mock.STATE["page_hits"] - hits == 3        # hört nach drei bekannten Seiten auf
        assert media_files(base) == files
    run(flow)


def test_ordner_aendern_mit_umzug():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1002"]})
        await idle(app)
        new = f"{MEDIA}/anders/Mia"
        await app.api_post("creator/save", {"id": "1002", "folder": new, "move": True, "auto": True})
        await idle(app)
        assert len(media_files(new)) == 12 and not os.path.exists(f"{MEDIA}/site-downloader/mia.muster_fansly")
        await app.api_post("download", {"ids": ["1002"], "full": True})
        await idle(app)
        assert len(media_files(new)) == 12
        for bad in ("/etc", f"{MEDIA}/../../etc/x", MEDIA, "relativ"):
            with pytest.raises(ValueError):
                await app.api_post("creator/save", {"id": "1002", "folder": bad})
    run(flow)


def test_import_laesst_dateien_unveraendert():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1003"]})
        await idle(app)
        src = f"{MEDIA}/site-downloader/test_nova_fansly"
        old = f"{MEDIA}/alt/Test_Nova"
        shutil.copytree(src, old)
        shutil.rmtree(src)
        # Zwei Dateien ohne Kennung: nur am Inhalt erkennbar
        for i, f in enumerate([f for f in media_files(old) if f.endswith((".jpg", ".mp4"))][-2:]):
            os.rename(f, os.path.join(os.path.dirname(f), f"urlaub{i}{os.path.splitext(f)[1]}"))
        before = media_files(old)
        app.db.run("DELETE FROM media")
        app.db.save_creator("1003", folder=None, complete=0)
        found = await app.api_post("import/scan", {"path": f"{MEDIA}/alt"})
        assert [(f["creator_id"], f["files"], f["with_id"]) for f in found] == [("1003", 12, 10)]
        await app.api_post("import/apply", {"items": [{"path": found[0]["path"], "creator_id": "1003"}], "deep": True})
        await idle(app)
        assert media_files(old) == before
        assert app.db.creator("1003")["folder"] == old
        await app.api_post("download", {"ids": ["1003"]})
        await idle(app)
        assert media_files(old) == before                  # nichts doppelt geladen
    run(flow)


def test_einzelner_beitrag_kaeufe_und_abgelaufene_anmeldung():
    async def flow(app):
        await login(app)
        await app.api_post("download/post", {"post": "https://fansly.com/post/1283998432982"})
        await app.api_post("download/purchases", {})
        await idle(app)
        assert len(media_files(f"{MEDIA}/site-downloader/test_skye_fansly/Timeline/Pictures")) == 1
        assert len(media_files(f"{MEDIA}/site-downloader/Collections/Fansly")) == 1
        mock.STATE["expired"] = True
        await app.api_post("download", {"ids": ["1005", "1007"]})
        await idle(app)
        assert not app.sites["fansly"].ok and [s for s in app.sent if s[0] == "login_fansly"]
        assert app.db.one("SELECT COUNT(*) n FROM jobs WHERE state='fehler'")["n"] == 2
        with pytest.raises(ValueError):
            await app.api_post("download", {"ids": ["1005"]})
        assert len(app.creators()) == 9                    # Liste bleibt erhalten
    run(flow)


def test_speicher_voll_haelt_an():
    async def flow(app):
        await login(app)
        app.settings.update(min_free_gb=99999999)
        await app.api_post("download", {"ids": ["1001", "1002"]})
        await idle(app)
        assert not media_files(f"{MEDIA}/site-downloader") and any(s[0] == "space" for s in app.sent)
    run(flow)


def test_zeitplan():
    mon = int(datetime(2026, 12, 21, 12, 0).timestamp())
    sch = {"mode": "daily", "time": "03:30", "hours": 6, "days": [0, 2]}
    assert datetime.fromtimestamp(next_run(sch, mon)) == datetime(2026, 12, 23, 3, 30)
    assert next_run({**sch, "mode": "interval"}, mon, mon - 3600) == mon + 5 * 3600
    assert next_run({**sch, "mode": "interval"}, mon, mon - 90000) == mon
    assert next_run({**sch, "mode": "off"}, mon) is None


def test_pruefwert_wie_im_browser():
    js = """function c(m){let a=0xdeadbeef,b=0x41c6ce57;for(let i=0;i<m.length;i++){const x=m.charCodeAt(i);a=Math.imul(a^x,2654435761);b=Math.imul(b^x,1597334677)}
    a=Math.imul(a^a>>>16,2246822507);a^=Math.imul(b^b>>>13,3266489909);b=Math.imul(b^b>>>16,2246822507);b^=Math.imul(a^a>>>13,3266489909);
    return(4294967296*(2097151&b)+(a>>>0)).toString(16)}console.log(process.argv.slice(1).map(c).join())"""
    texts = ["", "aaa-bbb-ccc_/api/v1/account/me_424242", "Hallo Welt", "x" * 90]
    out = subprocess.run(["node", "-e", js, *texts], capture_output=True, text=True, check=True).stdout.strip()
    assert out == ",".join(f"{fansly.cyrb53(t):x}" for t in texts)


def test_bild_pruefsumme_wie_original(tmp_path):
    imagehash = pytest.importorskip("imagehash")
    for seed in range(6):
        p = tmp_path / f"{seed}.jpg"
        p.write_bytes(mock.picture(seed, (733, 500 + seed)))
        assert hashing.phash(p) == str(imagehash.phash(Image.open(p), hash_size=16))


def test_medien_auswahl():
    assert fansly.parse_media({"id": "1", "access": False, "previewId": None, "media": {
        "id": "2", "mimetype": "image/jpeg", "locations": [], "variants": []}}) == site.LOCKED
    pl = site.parse_playlist('#EXTM3U\n#EXT-X-KEY:METHOD=SAMPLE-AES,URI="x"\na.ts?z=1', "https://h/p/m.m3u8?Policy=1")
    assert pl["encrypted"] and pl["segments"] == ["https://h/p/a.ts?z=1"]
    f, o = fansly.Fansly(None, None), onlyfans.OnlyFans(None, None)
    assert not f.trusted("https://fansly.com.example.com/x") and f.trusted("https://cdn3.fansly.com/x")
    assert o.trusted("https://cdn2.onlyfans.com/x") and not o.trusted("https://evil-onlyfans.com/x") and not o.trusted(onlyfans.RULES[0].replace("127.0.0.1", "h"))
    assert fansly.list_price({"subscriptionTiers": [{"price": 10000, "plans": [{"billingCycle": 30, "price": 10000, "promos": [
        {"price": 5000, "startsAt": 1, "endsAt": (time.time() + 99) * 1000, "status": 1}]}]}]}) == 5000


def test_einstellungen_pruefen():
    for bad in ({"base_folder": "/data"}, {"schedule": {"mode": "daily", "time": "25:00"}}, {"auto_new": "x"}):
        with pytest.raises(ValueError):
            config.clean_settings(bad)
    assert "unbekannt" not in config.clean_settings({"unbekannt": 1})
    assert downloader.list_media(ROOT + "/share") == []


OF_CRED = {"site": "onlyfans", "auth_id": "501", "sess": "geheime-sitzung", "xbc": "abcdef0123"}


def test_onlyfans_status_preise_und_laden():
    async def flow(app):
        await login(app)
        await app.api_post("login/token", OF_CRED)
        await idle(app)
        c = {x["username"]: x for x in app.creators() if x["site"] == "onlyfans"}
        assert len(app.creators()) == 13 and set(c) == {"luna_beispiel", "of_gratis", "of_alt", "of_rabatt"}
        assert (c["luna_beispiel"]["status"], c["luna_beispiel"]["sub_price"], c["luna_beispiel"]["auto_renew"]) == ("abo", 9990, 1)
        assert c["of_gratis"]["status"] == "kostenlos"
        assert (c["of_alt"]["status"], c["of_alt"]["price"]) == ("abgelaufen", 15000)
        assert (c["of_rabatt"]["sub_price"], c["of_rabatt"]["price"], c["of_rabatt"]["auto_renew"]) == (5000, 12000, 0)
        assert len(app.overview()["paid"]) == 5 and "geheime-sitzung" not in str(app.overview())
        # gleicher Name auf beiden Seiten: getrennte Ordner
        cid = c["luna_beispiel"]["id"]
        await app.api_post("download", {"ids": [cid, "1001"]})
        await idle(app)
        base = f"{MEDIA}/site-downloader/luna_beispiel_onlyfans"
        files = media_files(base)
        job = app.db.one("SELECT * FROM jobs WHERE creator_id=? ORDER BY id DESC", cid)
        # 1 angeheftet, 7 Beiträge, 1 Archiv, 1 Story, 1 Nachricht; 1 gesperrt, 1 kopiergeschützt
        assert (job["state"], job["new"], job["locked"], job["protected"], job["failed"]) == ("fertig", 11, 1, 1, 0), job
        assert len(files) == 11 and len([f for f in files if "/Stories/" in f]) == 1
        assert len([f for f in files if "/Messages/" in f]) == 1 and len([f for f in files if f.endswith(".mp4")]) == 1
        assert len(media_files(f"{MEDIA}/site-downloader/luna_beispiel_fansly")) == 13
        assert ofmock.STATE["bad_rule"] >= 1                      # veraltete Regel wurde übersprungen
        assert "leck" not in ofmock.STATE["cdn_cookies"]          # Weiterleitung nach außen ohne Anmeldung
        await app.api_post("download", {"ids": [cid]})
        await idle(app)
        assert media_files(base) == files
        # Käufe: was schon in den Nachrichten war, kommt nicht doppelt
        await app.api_post("download/purchases", {})
        await idle(app)
        assert len(media_files(f"{MEDIA}/site-downloader/Collections/OnlyFans")) == 1
        found = await app.api_post("import/scan", {"path": f"{MEDIA}/site-downloader"})
        assert {f["name"]: f["creator_id"] for f in found} == {"luna_beispiel_fansly": "1001", "luna_beispiel_onlyfans": cid}
        await app.api_post("download/post", {"post": "https://onlyfans.com/7001001/luna_beispiel"})
        await app.api_post("creators/add", {"name": "https://onlyfans.com/of_neu"})
        await idle(app)
        assert any(x["username"] == "of_neu" and x["status"] == "gefolgt" for x in app.creators())
    run(flow)


def test_seiten_sind_unabhaengig():
    async def flow(app):
        await login(app)
        await app.api_post("login/token", OF_CRED)
        await idle(app)
        with pytest.raises(ValueError):
            await app.api_post("login/token", {**OF_CRED, "sess": "falsch"})
        assert app.sites["onlyfans"].ok                           # die gültige Anmeldung bleibt
        ofmock.STATE["expired"] = True
        await app.api_post("download", {"ids": ["of-9001", "of-9002", "1005"]})
        await idle(app)
        assert not app.sites["onlyfans"].ok and app.sites["fansly"].ok
        assert app.db.one("SELECT state FROM jobs WHERE creator_id='1005'")["state"] == "fertig"
        assert app.db.one("SELECT COUNT(*) n FROM jobs WHERE state='fehler' AND site='onlyfans'")["n"] == 2
    run(flow)


def test_zugriffsregeln_streng():
    good = {"static_param": "x", "format": "12:{}:{:x}:ab", "checksum_indexes": [1, 39], "checksum_constant": -5}
    r = onlyfans.read_rule(good)
    assert onlyfans.sign(r, "/api2/v2/users/me", "5", 1700000000000)["sign"].startswith("12:")
    for bad in ({**good, "format": "{0.__class__}:{}:{:x}:a"}, {**good, "checksum_indexes": [40]}, {**good, "checksum_indexes": []}):
        with pytest.raises(ValueError):
            onlyfans.read_rule(bad)


@pytest.mark.skipif(not (shutil.which("Xvfb") and (os.environ.get("SD_CHROMIUM") or shutil.which("chromium"))), reason="kein Browser")
def test_anmeldung_im_popup():
    async def flow(app):
        frames = []

        async def frame(data):
            frames.append(data)
        await app.browser.start(app.sites["fansly"], frame, (800, 600))
        task = asyncio.ensure_future(app.browser.watch(None, 30))
        await until(lambda: frames)
        assert frames and frames[-1][:2] == b"\xff\xd8"
        for m in ({"t": "key", "v": "Tab"}, {"t": "text", "v": "demo"}, {"t": "key", "v": "Tab"}, {"t": "text", "v": "geheim"},
                  {"t": "key", "v": "Enter"}):
            await app.browser.input(m)
        assert await task
        acc = app.sites["fansly"].account
        assert app.sites["fansly"].ok and acc.get("cred") == {"token": mock.TOKEN} and "Mozilla" in acc.get("user_agent")
        await app.browser.stop()
        # Abgelaufenes Token: das gespeicherte Browser-Profil liefert die aktuelle Anmeldung ohne Zutun
        assert await app.browser.silent(app.sites["fansly"], {"token": "altes-token"})
        # OnlyFans: Sitzung steckt in Cookies; Abmelden löscht nur die eigene Seite
        frames.clear()
        await app.browser.start(app.sites["onlyfans"], frame, (800, 600))
        task = asyncio.ensure_future(app.browser.watch(None, 30))
        await until(lambda: frames)
        for m in ({"t": "key", "v": "Tab"}, {"t": "text", "v": "demo"}, {"t": "key", "v": "Enter"}):
            await app.browser.input(m)
        assert await task and app.sites["onlyfans"].cred == {k: v for k, v in OF_CRED.items() if k != "site"}
        await app.browser.stop()
        await app.api_post("login/logout", {"site": "onlyfans"})
        assert not app.sites["onlyfans"].cred and app.sites["fansly"].ok
        assert not await app.browser.silent(app.sites["onlyfans"], None)
        assert await app.browser.silent(app.sites["fansly"], None)
    run(flow)
