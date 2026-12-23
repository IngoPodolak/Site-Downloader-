import asyncio
import glob
import json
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
from sd import config, fansly, hashing, importer, library, onlyfans, site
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
        base = f"{MEDIA}/siteloader/luna_beispiel_fansly"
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
        assert len(media_files(new)) == 12 and not os.path.exists(f"{MEDIA}/siteloader/mia.muster_fansly")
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
        src = f"{MEDIA}/siteloader/test_nova_fansly"
        old = f"{MEDIA}/alt/Test_Nova"
        shutil.copytree(src, old)
        shutil.rmtree(src)
        # Zwei Dateien ohne Kennung: nur am Inhalt erkennbar
        for i, f in enumerate([f for f in media_files(old) if f.endswith((".jpg", ".mp4"))][-2:]):
            os.rename(f, os.path.join(os.path.dirname(f), f"urlaub{i}{os.path.splitext(f)[1]}"))
        before = media_files(old)
        os.unlink(old + "/.siteloader.json")
        app.db.run("DELETE FROM media")
        app.db.save_creator("1003", folder=None, uid=None, complete=0)
        found = await app.api_post("import/scan", {"path": f"{MEDIA}/alt"})
        assert [(f["creator_id"], f["files"], f["with_id"]) for f in found] == [("1003", 12, 10)]
        await app.api_post("import/start", {"mode": "adopt", "action": "move", "items": [{"path": found[0]["path"], "creator_id": "1003"}], "deep": True})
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
        assert len(media_files(f"{MEDIA}/siteloader/test_skye_fansly/Timeline/Pictures")) == 1
        assert len(media_files(f"{MEDIA}/siteloader/Collections/Fansly")) == 1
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
        assert not media_files(f"{MEDIA}/siteloader") and any(s[0] == "space" for s in app.sent)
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
    assert library.list_media(ROOT + "/share") == []


def put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def test_namen_ohne_doppelten_darstellernamen():
    names = ["Luna Beispiel", "luna_beispiel", "Lu B."]
    for old, new in {
        "strand.jpg": "Luna Beispiel - strand.jpg", "Luna Beispiel - Strand.MP4": "Luna Beispiel - Strand.mp4",
        "2024_luna_beispiel_pool.jpg": "Luna Beispiel - 2024_pool.jpg", "luna-beispiel.png": "Luna Beispiel.png",
        "clip - LunaBeispiel - beach.mov": "Luna Beispiel - clip - beach.mov", "Balunabeispiels.jpg": "Luna Beispiel - Balunabeispiels.jpg",
        "x_id_12345678_luna_beispiel_hash2_ab.jpg": "Luna Beispiel - x_id_12345678_hash2_ab.jpg", "Lu.jpg": "Luna Beispiel - Lu.jpg",
    }.items():
        assert importer.new_name("/x/" + old, "Luna Beispiel", names) == new, old
    assert library.safe_name('A/B:C* "x" 🔥.') == "ABC x"


def test_import_mit_pruefliste_und_rueckgaengig():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1001"]})
        await idle(app)
        own = f"{MEDIA}/siteloader/luna_beispiel_fansly"
        site_pic = next(f for f in media_files(own) if f.endswith(".jpg"))
        src = f"{MEDIA}/eingang/Luna Beispiel"
        same = open(site_pic, "rb").read()
        put(f"{src}/ganz_anders.jpg", same)                         # gleicher Inhalt, anderer Name
        put(f"{src}/sub/{os.path.basename(site_pic)}", mock.picture(5001, (500, 400)))      # gleicher Name, anderer Inhalt
        put(f"{src}/Luna Beispiel Strand.jpg", mock.picture(5002))
        put(f"{src}/kopie.jpg", mock.picture(5002))                 # doppelt innerhalb der Liste
        with Image.open(site_pic) as im:
            im.save(f"{src}/schlechter.jpg", quality=92)            # gleiches Motiv, andere Datei
        put(f"{src}/kaputt.jpg", b"kein bild")
        before = {f: open(f, "rb").read() for f in media_files(src)}
        lib_before = media_files(own)
        found = await app.api_post("import/scan", {"path": f"{MEDIA}/eingang"})
        assert found[0]["creator_id"] == "1001"
        await app.api_post("import/start", {"mode": "sort", "action": "move", "items": found})
        await idle(app)
        imp = app.importer.overview()[0]
        assert imp["state"] == "bereit" and imp["counts"] == {"vorhanden": 2, "neu": 2, "aehnlich": 1, "fehler": 1}, imp
        assert {f: open(f, "rb").read() for f in media_files(src)} == before      # Prüfen verändert nichts
        await app.api_post("import/apply", {"id": imp["id"], "del_dupes": True, "action": "move"})
        await idle(app)
        assert sorted(os.path.basename(f) for f in media_files(src)) == ["kaputt.jpg", "schlechter.jpg"]
        new = sorted(set(media_files(own)) - set(lib_before))
        assert len(new) == 2 and any(f.endswith("/Andere Quelle/Luna Beispiel - Strand.jpg") for f in new), new
        assert sum("/Timeline/Pictures/Luna Beispiel - 20" in f for f in new) == 1    # Kennung gibt es auf der Seite
        info = library.read_info(own)
        assert info["dateien"]["Andere Quelle/Luna Beispiel - Strand.jpg"]["originalname"] == "Luna Beispiel Strand.jpg" or \
            info["dateien"]["Andere Quelle/Luna Beispiel - Strand.jpg"]["originalname"] == "kopie.jpg"
        await app.api_post("import/undo", {"id": imp["id"]})
        await idle(app)
        assert {f: open(f, "rb").read() for f in media_files(src)} == before
        assert media_files(own) == lib_before
    run(flow)


def test_andere_quelle_zieht_um_wenn_die_seite_sie_doch_hat():
    async def flow(app):
        await login(app)
        put(f"{MEDIA}/eingang/bild.jpg", mock.picture(10050010))     # Beitrag 10 von Ivy, noch nicht geladen
        await app.api_post("import/start", {"mode": "sort", "action": "copy", "items": [{"path": f"{MEDIA}/eingang", "creator_id": "1005"}]})
        await idle(app)
        await app.api_post("import/apply", {"id": 1, "action": "copy"})
        await idle(app)
        base = f"{MEDIA}/siteloader/beispiel_ivy_fansly"
        assert media_files(base) == [f"{base}/Andere Quelle/Ivy - bild.jpg"] and os.path.exists(f"{MEDIA}/eingang/bild.jpg")
        await app.api_post("download", {"ids": ["1005"]})
        await idle(app)
        files = media_files(base)
        assert len(files) == 12 and not [f for f in files if "Andere Quelle" in f] and [f for f in files if "_id_10050010_" in f]
    run(flow)


def test_fremde_namen_mit_kennung_ohne_neues_laden():
    async def flow(app):
        await login(app)
        await app.api_post("login/token", OF_CRED)
        await idle(app)
        src = f"{MEDIA}/eingang"
        # 810 frei, 806 gesperrt, 808 kopiergeschützt; Kennungen im Test künstlich verlängert
        old = onlyfans.parse_post
        long = lambda p, u: old({**p, "media": [{**m, "id": 1000000 + m["id"]} for m in p.get("media") or []]}, u)
        onlyfans.parse_post = long
        try:
            for n, (name, ext) in enumerate({"55550001_1000810": "jpg", "55550002_1000806": "jpg", "55550003_1000808": "mp4",
                                             "55550004_1999999": "jpg", "ohne": "jpg"}.items()):
                put(f"{src}/{name}.{ext}", mock.picture(8800 + n))
            async def take(folder):
                await app.api_post("import/start", {"mode": "sort", "action": "copy", "items": [{"path": folder, "creator_id": "of-9001"}]})
                await idle(app)
                await app.api_post("import/apply", {"id": app.importer.overview()[0]["id"], "action": "copy"})
                await idle(app)
            await take(src)
            row = lambda k: app.db.one("SELECT * FROM media WHERE media_id=?", f"of-{k}")
            other = lambda: next(c for c in app.creators() if c["id"] == "of-9001")["other"]
            assert other() == 5
            await app.api_post("download", {"ids": ["of-9001"]})
            await idle(app)
            for k in (1000810, 1000806, 1000808):
                assert row(k)["source"] == "importiert" and "/Timeline/" in row(k)["path"] and str(k) in row(k)["path"], k
                assert os.path.isfile(row(k)["path"])
            assert other() == 2
            job = app.db.one("SELECT * FROM jobs WHERE kind='creator' ORDER BY id DESC LIMIT 1")
            assert not job["locked"] and not job["protected"] and not job["failed"]
            # der Rest von Hand
            await app.api_post("creator/claim", {"id": "of-9001"})
            assert other() == 0 and app.db.one("SELECT COUNT(*) n FROM media WHERE source='importiert' AND path IS NOT NULL")["n"] == 5
            with pytest.raises(ValueError):
                await app.api_post("creator/claim", {"id": app.library.create("Ohne Profil")})
        finally:
            onlyfans.parse_post = old
    run(flow)


def test_gif_das_ein_video_ist():
    async def flow(app):
        await login(app)
        clip = b"\x00\x00\x00\x10ftypisom\x00\x00\x02\x00" + b"\x00\x00\x03\xf0mdat" + bytes(1000)
        put(f"{MEDIA}/eingang/111111_222222.gif", clip)
        await app.api_post("import/start", {"mode": "sort", "action": "copy", "items": [{"path": f"{MEDIA}/eingang", "creator_id": "1001"}]})
        await idle(app)
        assert app.importer.overview()[0]["counts"] == {"neu": 1}
        await app.api_post("import/apply", {"id": 1, "action": "copy"})
        await idle(app)
        m = app.db.one("SELECT * FROM media WHERE creator_id='1001' AND path IS NOT NULL")
        assert m["kind"] == "video" and m["path"].endswith("111111_222222.mp4") and m["orig"] == "111111_222222.gif"
        assert open(m["path"], "rb").read() == clip
    run(flow)


def test_gleicher_ordner_zweimal():
    async def flow(app):
        await login(app)
        for d in ("eins", "zwei"):                                      # gleicher Inhalt an zwei Orten
            for n in range(3):
                put(f"{MEDIA}/{d}/bild{n}.jpg", mock.picture(9300 + n))
        go = lambda d, c="1001": app.api_post("import/start", {"mode": "sort", "action": "copy", "items": [{"path": f"{MEDIA}/{d}", "creator_id": c}]})
        await go("eins")
        await go("eins")
        await idle(app)
        await go("eins")
        assert len(app.importer.overview()) == 1
        await go("eins", "1002")                                       # umentschieden: ersetzt, nicht doppelt
        await go("zwei", "1002")
        await idle(app)
        imps = app.importer.overview()
        assert [i["creator_id"] for i in imps] == ["1002", "1002"] and all(i["counts"] == {"neu": 3} for i in imps)
        for i in imps:
            await app.api_post("import/apply", {"id": i["id"], "action": "copy"})
        await idle(app)
        assert sorted(list(i["counts"].items())[0] for i in app.importer.overview()) == [("vorhanden", 3), ("übernommen", 3)]
        assert app.db.one("SELECT COUNT(*) n FROM media WHERE creator_id='1002' AND path IS NOT NULL")["n"] == 3
        assert len(media_files(f"{MEDIA}/zwei")) == 3
        await app.api_post("import/start", {"mode": "sort", "action": "copy", "items": [
            {"path": f"{MEDIA}/{d}", "new": "Neue Person"} for d in ("eins", "zwei")]})
        assert len([c for c in app.db.owners() if c["display"] == "Neue Person"]) == 1
        await idle(app)
    run(flow)


def test_import_liste_nach_neustart():
    async def flow(app):
        await login(app)
        for d in ("eins", "zwei"):
            for n in range(4):
                put(f"{MEDIA}/{d}/bild{n}.jpg", mock.picture(9400 + n + 10 * (d == "zwei")))
        body = lambda d: {"mode": "sort", "action": "copy", "items": [{"path": f"{MEDIA}/{d}", "creator_id": "1001"}]}
        await app.api_post("import/start", body("eins"))
        await app.api_post("import/start", body("zwei"))
        await idle(app)
        # wie nach einem Update mitten in der Prüfung; dazu ein doppelter Eintrag aus einer älteren Version
        db, one, two = app.db, 1, 2
        db.run("UPDATE imports SET state='unterbrochen' WHERE id=?", one)
        db.run("UPDATE import_files SET state='wartet' WHERE id IN (SELECT id FROM import_files WHERE import_id=? LIMIT 2)", one)
        db.run("INSERT INTO imports(creator_id,source,flat,action,del_dupes,state,created) SELECT creator_id,source,flat,action,del_dupes,'prüfen',created FROM imports WHERE id=?", one)
        db.run("UPDATE imports SET state='prüfen' WHERE id=?", two)
        app.importer.startup()
        await idle(app)
        assert [(i["id"], i["state"], i["counts"]) for i in app.importer.overview()] == [(2, "bereit", {"neu": 4}), (1, "bereit", {"neu": 4})]
        # abgebrochen: beim erneuten Auswählen geht derselbe Eintrag weiter
        db.run("UPDATE imports SET state='unterbrochen' WHERE id=?", one)
        assert (await app.api_post("import/scan", {"path": f"{MEDIA}/eins"}))[0]["listed"] == "offen"
        assert (await app.api_post("import/start", body("eins")))["listed"] == 1
        await idle(app)
        assert len(app.importer.overview()) == 2 and app.importer.overview()[1]["state"] == "bereit"
        # erledigt: gekennzeichnet, bis etwas Neues im Ordner liegt
        await app.api_post("import/apply", {"id": one, "action": "copy"})
        await idle(app)
        assert (await app.api_post("import/scan", {"path": f"{MEDIA}/eins"}))[0]["listed"] == "fertig"
        put(f"{MEDIA}/eins/neu.jpg", mock.picture(9500))
        assert (await app.api_post("import/scan", {"path": f"{MEDIA}/eins"}))[0]["listed"] is None
    run(flow)


def test_laden_und_import_gleichzeitig():
    async def flow(app):
        await login(app)
        both, clash, order = [], [], []

        def slow(name):
            old = getattr(app.jobs, name)

            async def run_(job):
                order.append(job["kind"])
                await asyncio.sleep(0.3)
                owners = [app.jobs.owner_of(j) for j in app.jobs.running]
                both.append(len(app.jobs.running))
                clash.append(len(owners) != len(set(owners)))
                return await old(job)
            setattr(app.jobs, name, run_)
        slow("do_creator"), slow("do_check"), slow("do_apply")
        for d, c in (("a", "1001"), ("b", "1002"), ("c", "1003")):
            for n in range(3):
                put(f"{MEDIA}/{d}/{d}{n}.jpg", mock.picture(9600 + n + ord(d) * 10))
            await app.api_post("import/start", {"mode": "sort", "action": "copy", "items": [{"path": f"{MEDIA}/{d}", "creator_id": c}]})
        await app.api_post("download", {"ids": ["1001", "1002"]})
        await idle(app)
        assert max(both) == 2 and not any(clash) and set(order) == {"check", "creator"}
        assert len(media_files(f"{MEDIA}/siteloader/luna_beispiel_fansly")) == 13
        # Übernehmen und Index neben einem laufenden Download: nichts doppelt im Index
        for i in app.importer.overview():
            await app.api_post("import/apply", {"id": i["id"], "action": "copy"})
        app.jobs.add("index", title="Medien-Index", site="lokal")
        await app.api_post("download", {"ids": ["1003", "1005"]})
        await idle(app)
        assert all(i["state"] == "fertig" and i["counts"] == {"übernommen": 3} for i in app.importer.overview())
        assert not app.db.all("SELECT path FROM media WHERE path IS NOT NULL GROUP BY path HAVING COUNT(*)>1") and not any(clash)
        # Einsortieren wird vor wartende Prüfungen gestellt
        app.jobs.queue.append({"id": 0, "kind": "check", "creator_id": "x", "title": "", "site": "lokal", "args": {}})
        jid = app.jobs.add("move", "1001", "", "lokal", old="/a", new="/b")
        assert [j["kind"] for j in app.jobs.queue] == ["move", "check"]
        app.jobs.cancel(jid)
        app.jobs.queue.clear()
        # Abbrechen trifft beide Spuren
        await app.api_post("download", {"ids": ["1002"], "full": True})
        await app.api_post("import/undo", {"id": 1})
        await asyncio.sleep(0.1)
        app.jobs.cancel()
        await idle(app)
        assert app.db.one("SELECT state FROM jobs WHERE kind='creator' ORDER BY id DESC")["state"] == "abgebrochen"
    run(flow)


def test_umbenennung_uebernimmt_alten_stand():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1002"]})
        await idle(app)
        own = f"{MEDIA}/siteloader/mia.muster_fansly"
        os.rename(f"{own}/.siteloader.json", f"{own}/.site-downloader.json")
        info = library.read_info(own)
        assert info and info["id"] == app.db.creator("1002")["uid"]
        app.library.write_info("1002")
        assert os.path.exists(f"{own}/.siteloader.json") and not os.path.exists(f"{own}/.site-downloader.json")
        put(f"{MEDIA}/ein/x.jpg", mock.picture(9900))
        await app.api_post("import/start", {"mode": "sort", "action": "move", "items": [{"path": f"{MEDIA}/ein", "creator_id": "1002"}]})
        await idle(app)
        # kurz überlasteter Speicher
        real, calls = importer.place, []

        def busy(*a):
            calls.append(1)
            if len(calls) == 1:
                raise BlockingIOError(11, "Resource temporarily unavailable")
            return real(*a)
        importer.place = busy
        try:
            await app.api_post("import/apply", {"id": 1})
            await idle(app)
        finally:
            importer.place = real
        assert len(calls) == 2 and app.importer.overview()[0]["counts"] == {"übernommen": 1}
    run(flow)


def test_sammlung_nach_neuinstallation_einlesen():
    async def flow(app):
        from sd.__main__ import App
        await login(app)
        await app.api_post("login/token", OF_CRED)
        await idle(app)
        put(f"{MEDIA}/ein/222.jpg", mock.picture(9950))
        await app.api_post("import/start", {"mode": "sort", "action": "move", "items": [{"path": f"{MEDIA}/ein", "new": "Kira"}]})
        await idle(app)
        await app.api_post("import/apply", {"id": 1})
        kira = next(c["id"] for c in app.creators() if c["display"] == "Kira")
        await app.api_post("creator/link", {"id": "1001", "other": "of-9001"})
        await app.api_post("creator/save", {"id": "1002", "aliases": ["Mimi"], "auto": True, "opts": {"get_messages": False}})
        await app.api_post("download", {"ids": ["1001", "1002"]})
        await app.api_post("download/purchases", {})
        await idle(app)
        cols = "creator_id, media_id, hash, kind, size, source, taken, orig"
        base, new = f"{MEDIA}/siteloader", f"{MEDIA}/Neuer Name"
        rows = lambda a, root: sorted((str(sorted({**r, "path": r["path"].replace(root, ""), "taken": 0 if "collections" in r["creator_id"] else r["taken"]}.items(), key=str)) for r in a.db.all(
            f"SELECT path, {cols} FROM media WHERE path IS NOT NULL")))
        before, files = rows(app, base), [f.replace(base, "") for f in media_files(base)]
        assert len(before) == len(files) > 30
        # wie in 0.5: alter Dateiname, ohne die neuen Angaben
        one = json.load(open(f"{base}/Kira/.siteloader.json"))
        json.dump({k: v for k, v in one.items() if k not in ("eintrag", "automatik", "optionen")}, open(f"{base}/Kira/.site-downloader.json", "w"))
        os.unlink(f"{base}/Kira/.siteloader.json")
        put(f"{base}/Ohne Info/a.jpg", mock.picture(9951))

        shutil.rmtree(f"{ROOT}/data")
        os.makedirs(f"{ROOT}/data")
        two = App()
        two.settings.update(min_free_gb=0)
        loop = asyncio.ensure_future(two.jobs.loop())
        try:
            with pytest.raises(ValueError):
                await two.api_post("library/restore", {"folder": f"{MEDIA}/gibt es nicht"})
            r = await two.api_post("library/restore", {"folder": base, "rename": "Neuer Name"})
            await idle(two)
            assert r["folder"] == new == two.settings.get("base_folder") and not os.path.exists(base)
            assert [f.replace(new, "") for f in media_files(new) if "Ohne Info" not in f] == files
            job = two.db.one("SELECT * FROM jobs WHERE kind='restore'")
            assert job["state"] == "fertig" and "Ohne Info" in job["message"] and job["new"] == len(files), job
            swap = next(c["id"] for c in two.creators() if c["display"] == "Kira")
            assert [x.replace(swap, kira) for x in rows(two, new)] == before
            c = {x["id"]: x for x in two.creators()}
            assert c["1002"]["aliases"] == ["Mimi"] and c["1002"]["auto"] and c["1002"]["opts"] == {"get_messages": False}
            assert sorted(p["id"] for p in c["1001"]["profiles"]) == ["1001", "of-9001"] and len(c) == 3
            # noch einmal einlesen ändert nichts, nach der Anmeldung wird nichts neu geladen
            await two.api_post("library/restore", {"folder": new})
            await idle(two)
            assert len(two.creators()) == 3 and len(rows(two, new)) == len(before)
            with pytest.raises(ValueError):
                await two.api_post("library/restore", {"folder": new, "rename": "Anders"})
            await login(two)
            await two.api_post("download", {"ids": ["1002"]})
            await idle(two)
            job = two.db.one("SELECT * FROM jobs WHERE kind='creator' ORDER BY id DESC")
            assert job["state"] == "fertig" and not job["new"] and job["skipped"], job
        finally:
            loop.cancel()
            for s in two.sites.values():
                await s.close()
    run(flow)


def test_datum_aus_der_mediennummer():
    async def flow(app):
        from sd import dates
        await login(app)
        await app.api_post("login/token", OF_CRED)
        await idle(app)
        start, day = 1600000000, 86400
        own = f"{MEDIA}/siteloader/luna_beispiel_onlyfans"
        os.makedirs(own)
        app.db.save_creator("of-9001", folder=own, uid="u1")
        for n in range(40):                                                # jeden Tag 1000 Nummern, eine davon später erneut verschickt
            app.db.add_media("of-9001", f"of-{2000000 + n * 1000}", None, None, "image", 1, "geladen", start + n * day + (900 * day if n == 20 else 0))
        saved = start + 1000 * day
        for name in ("Luna - 777777777_2020500.jpg", "Luna - 777777778_2030000.jpg", "ohne nummer.jpg"):
            put(f"{own}/Andere Quelle/{name}", mock.picture(len(name) + 400))
            os.utime(f"{own}/Andere Quelle/{name}", (saved, saved))
        app.jobs.add("index", title="Medien-Index", site="lokal")
        await idle(app)
        row = lambda n: app.db.one("SELECT * FROM media WHERE path LIKE ?", f"%{n}")
        assert abs(row("2020500.jpg")["taken"] - (start + 20.5 * day)) < day and row("2020500.jpg")["guessed"] == 1
        assert abs(row("2030000.jpg")["taken"] - (start + 30 * day)) < day and row("ohne nummer.jpg")["taken"] == saved
        assert app.gallery.assets({"q": "2020500"})["items"][0]["taken_estimated"]
        assert dates.fill(app.db) == {}                                    # nichts mehr zu tun
        # Schätzung übersteht das erneute Einlesen, ein echtes Datum der Seite ersetzt sie
        note = library.read_info(own)["dateien"]["Andere Quelle/Luna - 777777777_2020500.jpg"]
        assert note["geschaetzt"] and note["aufgenommen"] == row("2020500.jpg")["taken"]
        app.library.claim(row("2020500.jpg"), "of-2020500", f"{own}/Timeline/Pictures", start + 5)
        assert row("2020500.jpg")["taken"] == start + 5 and row("2020500.jpg")["guessed"] == 0 and dates.fill(app.db) == {}
    run(flow)


def test_eigenes_profilbild():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1001"]})
        await idle(app)
        own = f"{MEDIA}/siteloader/luna_beispiel_fansly"
        o = app.db.creator("1001")
        with pytest.raises(ValueError):
            app.library.set_portrait(o, b"kein bild")
        app.library.set_portrait(o, mock.picture(1, (300, 500)))
        c = next(x for x in app.creators() if x["id"] == "1001")
        assert c["portrait"] and c["avatar"].startswith("avatar/1001?eigen") and os.path.isfile(f"{own}/.siteloader-bild.webp")
        assert not any("bild.webp" in f for f in media_files(own))
        # Kopie im Ordner stellt es beim Einlesen wieder her
        info = library.read_info(own)
        os.unlink(app.library.portrait_path("1001"))
        app.db.save_creator("1001", portrait=None)
        app.library.restore_entry(own, info)
        assert app.db.creator("1001")["portrait"] and os.path.isfile(app.library.portrait_path("1001"))
        await app.api_post("creator/portrait", {"id": "1001"})
        c = next(x for x in app.creators() if x["id"] == "1001")
        assert not c["portrait"] and "eigen" not in c["avatar"] and not os.path.exists(f"{own}/.siteloader-bild.webp")
    run(flow)


def test_warteschlange_nach_neustart():
    async def flow(app):
        from sd.__main__ import App
        await login(app)
        add = lambda kind, state, tries=0, args="{}": app.db.run(
            "INSERT INTO jobs(kind,creator_id,title,site,state,args,tries) VALUES(?,'1001','x','fansly',?,?,?)", kind, state, args, tries)
        add("index", "wartet"), add("check", "wartet"), add("apply", "läuft", 0, '{"import_id": 7}')
        add("creator", "wartet", 0, '{"full": true}'), add("post", "läuft", 3), add("refresh", "wartet", 0, None)
        two = App()
        two.jobs.restore()
        assert [(j["kind"], j["args"]) for j in two.jobs.queue] == [("apply", {"import_id": 7}), ("creator", {"full": True}), ("index", {})]
        assert two.db.one("SELECT state FROM jobs WHERE kind='post'")["state"] == "abgebrochen"
    run(flow)


def test_ordner_umbenannt_und_pseudonyme():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1002"]})
        await idle(app)
        base = f"{MEDIA}/siteloader"
        n = len(media_files(f"{base}/mia.muster_fansly"))
        await app.api_post("creator/save", {"id": "1002", "aliases": ["Mimi", "M. Muster", "mimi", ""]})
        named = f"{base}/mia.muster_fansly (Mimi, M. Muster)"
        assert len(media_files(named)) == n and not os.path.exists(f"{base}/mia.muster_fansly")
        assert library.read_info(named)["pseudonyme"] == ["Mimi", "M. Muster"]
        # im Explorer umbenannt und verschoben
        moved = f"{base}/Sammlung/Mia (Mimi, Neu)"
        os.makedirs(os.path.dirname(moved))
        os.rename(named, moved)
        app.library.checked = 0
        c = next(x for x in await app.api_get("creators", {}) if x["id"] == "1002")
        assert c["path"] == moved and c["aliases"] == ["Mimi", "Neu"] and not c["missing"]
        await app.api_post("download", {"ids": ["1002"], "full": True})
        await idle(app)
        assert len(media_files(base)) == n                           # nichts erneut geladen
        # Speicher weg: nicht an den alten Ort neu herunterladen
        os.rename(moved, f"{ROOT}/share/weg")
        await app.api_post("download", {"ids": ["1002"]})
        await idle(app)
        assert "nicht gefunden" in app.db.one("SELECT message FROM jobs ORDER BY id DESC")["message"] and not os.path.exists(moved)
        shutil.rmtree(f"{ROOT}/share/weg")
    run(flow)


def test_eigene_darsteller_verknuepfen():
    async def flow(app):
        await login(app)
        await app.api_post("login/token", OF_CRED)
        await idle(app)
        put(f"{MEDIA}/eingang/Kira/tanz.jpg", mock.picture(6001))
        await app.api_post("import/start", {"mode": "sort", "action": "move", "items": [{"path": f"{MEDIA}/eingang/Kira", "new": "Kira"}]})
        await idle(app)
        await app.api_post("import/apply", {"id": 1})
        await idle(app)
        c = next(x for x in app.creators() if x["display"] == "Kira")
        assert c["status"] == "lokal" and media_files(c["path"]) == [f"{MEDIA}/siteloader/Kira/Andere Quelle/Kira - tanz.jpg"]
        with pytest.raises(ValueError):
            await app.api_post("download", {"ids": [c["id"]]})
        # nachträglich mit Profilen beider Seiten verknüpfen; eins davon hat schon Dateien
        await app.api_post("download", {"ids": ["1001"]})
        await idle(app)
        await app.api_post("creator/link", {"id": c["id"], "other": "1001"})
        await app.api_post("creator/link", {"id": c["id"], "other": "of-9001"})
        await idle(app)
        assert not os.path.exists(f"{MEDIA}/siteloader/luna_beispiel_fansly")
        k = next(x for x in app.creators() if x["id"] == c["id"])
        assert k["path"].endswith("/Kira (Luna Beispiel)") and k["files"] == 14 and k["status"] == "abo"
        assert sorted(p["site"] for p in k["profiles"]) == ["fansly", "onlyfans"] and len(app.creators()) == 12
        await app.api_post("download", {"ids": [c["id"]]})
        await idle(app)
        assert len(media_files(k["path"])) == 14 + 11 == len(media_files(f"{MEDIA}/siteloader"))
        await app.api_post("creator/unlink", {"id": "of-9001"})
        assert len(app.creators()) == 13
        with pytest.raises(ValueError):
            await app.api_post("creator/delete", {"id": c["id"]})
    run(flow)


def test_hochladen_mehrerer_ordner():
    async def flow(app):
        from aiohttp.test_utils import TestClient, TestServer
        from sd.__main__ import build_web
        await login(app)
        pics = {"Luna Beispiel/a.jpg": mock.picture(8001), "Luna Beispiel/tief/b.jpg": mock.picture(8002),
                "Neue Person/c.jpg": mock.picture(8003), "Rest/d.jpg": mock.picture(8004), "lose.jpg": mock.picture(8005)}
        async with TestClient(TestServer(build_web(app))) as http:
            async def send(uid, path, data, offset=0, size=None):
                return await http.post(f"/upload/{uid}", params={"path": path, "offset": offset, "size": size or len(data), "mtime": 1700000000},
                                       data=data, headers={"X-SD": "1"})
            uid = (await app.api_post("upload/start", {"total": 1000}))["id"]
            for path, data in pics.items():
                half = len(data) // 2
                assert (await send(uid, path, data[:half], 0, len(data))).status == 200
                assert (await send(uid, path, data[:half], 0, len(data))).status == 200        # Wiederholung nach Aussetzer
                assert (await send(uid, path, data[half:], half + 5, len(data))).status == 400  # Lücke
                assert (await send(uid, path, data[half:], half, len(data))).status == 200
            for bad in ("../x.jpg", "/etc/x.jpg", "a/../../x.jpg", ".versteckt/x.jpg", "x.sh", "x.html"):
                assert (await send(uid, bad, b"1")).status == 400, bad
            assert (await send("0" * 16, "x.jpg", b"1")).status == 400 and (await send("..", "x.jpg", b"1")).status in (400, 404, 405)
            assert (await http.post(f"/upload/{uid}", params={"path": "x.jpg", "offset": 0, "size": 1}, data=b"1")).status == 403
        assert not app.creators()[0]["files"]
        found = {f["name"]: f for f in await app.api_post("import/scan", {"upload": uid})}
        assert set(found) == {"Luna Beispiel", "Neue Person", "Rest", "Einzelne Dateien"} and found["Luna Beispiel"]["creator_id"] == "1001"
        assert [(w["id"], w["files"], w["active"]) for w in await app.api_get("upload/waiting", {})] == [(uid, 5, True)]
        items = [found["Luna Beispiel"], {**found["Neue Person"], "new": "Neue Person"}, {**found["Einzelne Dateien"], "creator_id": "1003"}]
        with pytest.raises(ValueError):
            await app.api_post("import/start", {"mode": "adopt", "action": "move", "items": items, "upload": uid})
        await app.api_post("import/start", {"mode": "sort", "action": "copy", "items": items, "upload": uid})
        await idle(app)
        inbox = os.path.dirname(app.uploads.folder(uid))
        assert len(media_files(app.uploads.folder(uid))) == 4             # „Rest“ wurde nicht zugeordnet
        with pytest.raises(ValueError):
            await app.api_post("upload/cancel", {"id": uid})
        assert not await app.api_get("upload/waiting", {})                  # gehört jetzt zu Importen
        imps = app.importer.overview()
        assert len(imps) == 3 and all(i["upload"] and i["state"] == "bereit" for i in imps)
        for i in imps:
            await app.api_post("import/apply", {"id": i["id"]})
        await idle(app)
        base = f"{MEDIA}/siteloader"
        own = {os.path.relpath(f, base) for f in media_files(base) if "/." not in f}
        assert own == {"luna_beispiel_fansly/Andere Quelle/Luna Beispiel - a.jpg", "luna_beispiel_fansly/Andere Quelle/Luna Beispiel - b.jpg",
                       "Neue Person/Andere Quelle/Neue Person - c.jpg", "test_nova_fansly/Andere Quelle/Nova - lose.jpg"}
        assert {a["taken"] for a in app.gallery.assets({})["items"]} == {1700000000}
        for i in imps:
            await app.api_post("import/delete", {"id": i["id"]})
        assert not os.path.exists(inbox) or not os.listdir(inbox)
        assert len(app.gallery.assets({})["items"]) == 4
        app.settings.update(min_free_gb=99999999)
        with pytest.raises(ValueError):
            await app.api_post("upload/start", {"total": 1})
    run(flow)


def test_ordner_aufteilen_und_mehrfachauswahl():
    async def flow(app):
        await login(app)
        for p in ("Sammlung/Luna Beispiel/a.jpg", "Sammlung/Mia Muster/b.jpg", "Solo/Urlaub/c.jpg"):
            put(f"{MEDIA}/pc/{p}", mock.picture(len(p)))
        names = lambda r: sorted(f["name"] for f in r)
        scan = lambda **q: app.api_post("import/scan", q)
        put(f"{MEDIA}/up/Sammlung/Luna Beispiel/a.jpg", b"x")
        put(f"{MEDIA}/up/Sammlung/Mia Muster/b.jpg", b"x")
        assert names(await scan(path=f"{MEDIA}/up")) == ["Luna Beispiel", "Mia Muster"]       # Sammelordner selbst erkannt
        both = await scan(paths=[f"{MEDIA}/pc/Sammlung", f"{MEDIA}/pc/Solo"])
        assert names(both) == ["Sammlung", "Solo"]
        assert names(await scan(path=f"{MEDIA}/pc/Sammlung", how="split")) == ["Luna Beispiel", "Mia Muster"]
    run(flow)


def test_ordner_automatisch_zuordnen():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1002"]})
        await idle(app)
        for n, d in enumerate(("LunaBeispiel", "luna.beispiel - OnlyFans 2024", "@Luna Beispiel Urlaub", "Luna Beispeil", "Fremde Frau",
                               "Luna Beispiel & Mia Muster")):
            put(f"{MEDIA}/auto/{d}/{n}.jpg", mock.picture(9100 + n))
        have = media_files(f"{MEDIA}/siteloader")[:3]
        for n, f in enumerate(have):                                        # nichtssagender Ordner, aber bekannte Dateien
            put(f"{MEDIA}/auto/Handy/{n}.{f.rsplit('.', 1)[1]}", open(f, "rb").read())
        got = {f["name"]: (f["creator_id"], f["why"]) for f in await app.api_post("import/scan", {"path": f"{MEDIA}/auto"})}
        for d in ("LunaBeispiel", "luna.beispiel - OnlyFans 2024", "@Luna Beispiel Urlaub", "Luna Beispeil"):
            assert got[d][0] == "1001", (d, got[d])
        assert "prüfen" in got["Luna Beispeil"][1] and got["Handy"] == ("1002", "gleiche Dateien")
        assert got["Fremde Frau"][0] is None and got["Luna Beispiel & Mia Muster"][0] is None
        item = {"path": f"{MEDIA}/auto/Fremde Frau", "creator_id": "1003"}
        await app.api_post("import/start", {"mode": "sort", "action": "copy", "items": [item]})
        await idle(app)
        got = {f["name"]: f for f in await app.api_post("import/scan", {"path": f"{MEDIA}/auto"})}
        assert got["Fremde Frau"]["creator_id"] == "1003" and "letzten" in got["Fremde Frau"]["why"]
    run(flow)


def test_index_und_schnittstelle():
    async def flow(app):
        await login(app)
        await app.api_post("download", {"ids": ["1001"]})
        await idle(app)
        own = f"{MEDIA}/siteloader/luna_beispiel_fansly"
        put(f"{own}/von hand.jpg", mock.picture(7001))
        gone, moved = media_files(own + "/Timeline/Pictures")[:2]
        os.unlink(gone)
        os.rename(moved, own + "/umbenannt.jpg")
        await app.api_post("index/run", {})
        await idle(app)
        rows = app.gallery.assets({"person": "1001"})["items"]
        assert len(rows) == 13 and all(r["width"] for r in rows) and own + "/umbenannt.jpg" in [r["path"] for r in rows]
        assert [r["duration"] for r in rows if r["kind"] == "video"][0] > 3
        await app.api_post("download", {"ids": ["1001"], "full": True})
        await idle(app)
        assert not os.path.exists(gone)                              # bewusst Gelöschtes kommt nicht zurück
        from aiohttp.test_utils import TestClient, TestServer
        from sd.__main__ import build_web
        async with TestClient(TestServer(build_web(app))) as http:
            assert (await http.get("/api/v1/people")).status == 401
            app.set_api_key("schluessel")
            assert open(ROOT + "/config/api_key.txt").read().strip() == "schluessel"
            h = {"x-api-key": "schluessel"}
            assert (await (await http.get("/api/v1/info", headers=h)).json())["assets"] == 13
            people = await (await http.get("/api/v1/people", headers=h)).json()
            assert people[0]["name"] == "Luna Beispiel" and people[0]["files"] == 13
            page = await (await http.get("/api/v1/assets?limit=5", headers=h)).json()
            seen, cur = [x["id"] for x in page["items"]], page["next"]
            while cur:
                page = await (await http.get(f"/api/v1/assets?limit=5&cursor={cur}", headers=h)).json()
                seen, cur = seen + [x["id"] for x in page["items"]], page["next"]
            assert len(seen) == len(set(seen)) == 13
            assert sum(b["count"] for b in await (await http.get("/api/v1/timeline/buckets", headers=h)).json()) == 13
            vid = next(r for r in rows if r["kind"] == "video")
            r = await http.get(f"/api/v1/assets/{vid['id']}/original", headers={**h, "Range": "bytes=0-99"})
            assert r.status == 206 and len(await r.read()) == 100
            r = await http.get(f"/api/v1/assets/{vid['id']}/thumbnail", headers=h)
            assert r.status == 200 and (await r.read())[8:12] == b"WEBP"
            assert (await (await http.get("/api/v1/assets/by-path", params={"path": vid["path"]}, headers=h)).json())["id"] == vid["id"]
            assert (await http.post("/api/v1/info", headers={**h, "X-SD": "1"})).status == 405
            assert (await http.get("/api/v1/assets/99999", headers=h)).status == 404
            # Übergabe neuer Dateien durch eine andere App: Eingangsordner anlegen, Import ohne Rückfrage
            info = await (await http.get("/api/v1/info", headers=h)).json()
            uid = "0123456789abcdef"
            put(f"{info['base']}/{info['inbox']}/{uid}/neu von raidpool.jpg", mock.picture(7002))
            put(f"{info['base']}/{info['inbox']}/{uid}/doppelt.jpg", open(own + "/von hand.jpg", "rb").read())
            assert (await http.post("/api/v1/import", json={"person": "1001", "upload": uid})).status == 401
            r = await (await http.post("/api/v1/import", json={"person": "1001", "upload": uid}, headers=h)).json()
            assert r["ok"] and r["person"] == "Luna Beispiel"
            await idle(app)
            st = await (await http.get(f"/api/v1/imports/{r['import_id']}", headers=h)).json()
            assert st["state"] == "fertig" and st["counts"].get("übernommen") == 1 and st["counts"].get("gelöscht") == 1
            assert any(x["name"].endswith("neu von raidpool.jpg") for x in app.gallery.assets({"person": "1001"})["items"])
            assert not os.path.exists(f"{info['base']}/{info['inbox']}/{uid}")
            assert (await http.post("/api/v1/import", json={"person": "1001", "upload": "kaputt"}, headers=h)).status == 400
    run(flow)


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
        base = f"{MEDIA}/siteloader/luna_beispiel_onlyfans"
        files = media_files(base)
        job = app.db.one("SELECT * FROM jobs WHERE creator_id=? ORDER BY id DESC", cid)
        # 1 angeheftet, 7 Beiträge, 1 Archiv, 1 Story, 1 Nachricht; 1 gesperrt, 1 kopiergeschützt
        assert (job["state"], job["new"], job["locked"], job["protected"], job["failed"]) == ("fertig", 11, 1, 1, 0), job
        assert len(files) == 11 and len([f for f in files if "/Stories/" in f]) == 1
        assert len([f for f in files if "/Messages/" in f]) == 1 and len([f for f in files if f.endswith(".mp4")]) == 1
        assert len(media_files(f"{MEDIA}/siteloader/luna_beispiel_fansly")) == 13
        assert ofmock.STATE["bad_rule"] >= 1                      # veraltete Regel wurde übersprungen
        assert "leck" not in ofmock.STATE["cdn_cookies"]          # Weiterleitung nach außen ohne Anmeldung
        await app.api_post("download", {"ids": [cid]})
        await idle(app)
        assert media_files(base) == files
        # Käufe: was schon in den Nachrichten war, kommt nicht doppelt
        await app.api_post("download/purchases", {})
        await idle(app)
        assert len(media_files(f"{MEDIA}/siteloader/Collections/OnlyFans")) == 1
        found = await app.api_post("import/scan", {"path": f"{MEDIA}/siteloader"})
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
