"""Nachgebildeter Fansly-Server mit erfundenen Daten für Tests und Vorschaubilder."""
import io
import json
import os
import subprocess
import sys
import tempfile
import time

import numpy as np
from aiohttp import WSMsgType, web
from PIL import Image, ImageFilter

TOKEN = "TESTTOKEN-abcdefghijklmnopqrstuvwxyz"
DAY = 86400
NOW = int(time.time())
PEOPLE = [  # id, name, Anzeigename, Listenpreis, Abo (Preis, Restzeit in Tagen, verlängert)
    ("1001", "luna_beispiel", "Luna Beispiel", 9990, (9990, 2, True)),
    ("1002", "mia.muster", "Mia Muster", 14990, (7490, 19, False)),
    ("1003", "test_nova", "Nova", 5000, (5000, 26, True)),
    ("1004", "demo_kira", "Kira Demo", 12000, (12000, -40, False)),
    ("1005", "beispiel_ivy", "Ivy", 0, None),
    ("1006", "sample_zoe", "Zoe Sample", 7990, None),
    ("1007", "muster_ella", "Ella", 0, None),
    ("1008", "demo_ruby", "Ruby", 4990, (4990, -3, False)),
    ("1009", "test_skye", "Skye", 19990, None),
]
STATE = {"page_hits": 0, "bad_checks": 0, "expired": False}


def picture(seed, size=(400, 300)):
    rng = np.random.default_rng(seed)
    img = Image.fromarray(rng.integers(30, 230, (12, 16, 3), dtype=np.uint8)).resize(size, Image.Resampling.BICUBIC)
    buf = io.BytesIO()
    img.filter(ImageFilter.GaussianBlur(2)).save(buf, "JPEG", quality=88)
    return buf.getvalue()


def app(base):
    def ok(data):
        return web.json_response({"success": True, "response": data})

    def loc(name, signed=True):
        return [{"locationId": "1", "location": f"{base}/cdn/{name}" + ("?Key-Pair-Id=K&Policy=P&Signature=S" if signed else ""),
                 "metadata": {} if signed else {"Policy": "P_~", "Key-Pair-Id": "K", "Signature": "S-~"}}]

    def media(cid, n, kind="image", locked=False):
        mid = int(cid) * 10000 + n
        created = NOW - n * DAY
        if kind == "video":
            src = {"id": str(mid), "mimetype": "video/mp4", "width": 320, "height": 180, "createdAt": created,
                   "locations": [], "variants": [{"id": str(mid + 5000), "mimetype": "application/vnd.apple.mpegurl",
                                                  "width": 640, "height": 360, "updatedAt": created,
                                                  "locations": loc("v/master.m3u8", False)}]}
        else:
            src = {"id": str(mid), "mimetype": "image/jpeg", "width": 400, "height": 300, "createdAt": created,
                   "locations": [] if locked else loc(f"p/{mid}.jpg"),
                   "variants": [{"id": str(mid + 3000), "mimetype": "image/jpeg", "width": 100, "height": 75,
                                 "locations": [] if locked else loc(f"p/{mid}.jpg")}]}
        out = {"id": f"9{mid}", "accountId": cid, "access": not locked, "previewId": None, "media": src}
        if locked:
            out.update(previewId="7", preview={"id": str(mid + 7000), "mimetype": "image/jpeg", "width": 60, "height": 40,
                                               "createdAt": created, "locations": loc(f"p/{mid + 7000}.jpg"), "variants": []})
        return out

    def account(p):
        cid, name, display, price, _ = p
        tiers = [{"id": "5", "name": "Fan", "price": price, "plans": [{"billingCycle": 30, "price": price, "promos": []}]}] if price else []
        return {"id": cid, "username": name, "displayName": display, "subscriptionTiers": tiers,
                "timelineStats": {"imageCount": 40 + int(cid) % 7 * 31, "videoCount": 5 + int(cid) % 5 * 4},
                "avatar": {"id": "1", "mimetype": "image/jpeg", "width": 400, "locations": loc(f"p/{cid}.jpg"), "variants": []}}

    async def api(request):
        path = request.match_info["path"]
        q = request.query
        if path == "device/id":
            return ok("424242")
        from sd.fansly import cyrb53  # noqa: PLC0415
        want = f"{cyrb53(f'aaa-bbb-ccc_{request.path}_424242'):x}"
        if request.headers.get("fansly-client-check") != want:
            STATE["bad_checks"] += 1
        if request.headers.get("authorization") != TOKEN or STATE["expired"]:
            return web.json_response({"success": False}, status=401)
        if path == "account/me":
            return ok({"account": {"id": "77", "username": "demo_konto"}})
        if path.endswith("/following"):
            return ok([{"accountId": p[0]} for p in PEOPLE if p[0] != "1004"][int(q["offset"]):int(q["offset"]) + 100])
        if path == "subscriptions":
            return ok({"subscriptions": [{"accountId": p[0], "price": p[4][0], "endsAt": (NOW + p[4][1] * DAY) * 1000,
                                          "autoRenew": p[4][2], "subscriptionTierName": "Fan", "status": 3}
                                         for p in PEOPLE if p[4]]})
        if path == "account":
            if "ids" in q:
                return ok([account(p) for p in PEOPLE if p[0] in q["ids"].split(",")])
            return ok([account(p) for p in PEOPLE if p[1] == q["usernames"]])
        if path.startswith("timelinenew/"):
            STATE["page_hits"] += 1
            cid, before = path.split("/")[1], int(q["before"]) or 10 ** 9
            posts = [n for n in range(12, 0, -1) if int(cid) * 100 + n < before][:3]
            if not posts:
                return ok({"posts": [], "accountMedia": [], "accountMediaBundles": []})
            return ok({"posts": [{"id": str(int(cid) * 100 + n)} for n in posts],
                       "accountMedia": [{"id": f"m{cid}-{n}"} for n in posts if n % 4],
                       "accountMediaBundles": [{"accountMediaIds": [f"m{cid}-{n}", f"m{cid}-{n + 50}"]} for n in posts if n % 4 == 0]})
        if path == "account/media":
            out = []
            for x in q["ids"].split(","):
                cid, n = x[1:].split("-")
                out.append(media(cid, int(n), "video" if int(n) == 5 else "image", locked=int(n) % 6 == 0))
            return ok(out)
        if path == "group":
            return ok({"groups": [{"id": "g1", "users": [{"userId": "77"}, {"userId": "1001"}]}]})
        if path == "message":
            return ok({"messages": [], "accountMedia": []} if "before" in q else
                      {"messages": [{"id": "5"}], "accountMedia": [{"id": "m1001-71"}]})
        if path == "account/media/orders/":
            return ok({"accountMediaOrders": [{"accountMediaId": "m1006-80"}]})
        if path == "post":
            return ok({"posts": [{"id": q["ids"]}], "accounts": [account(PEOPLE[8])], "accountMediaBundles": [],
                       "accountMedia": [{"id": "m1009-3", "accountId": "1009"}]})
        return web.json_response({"success": False}, status=404)

    async def ws(request):
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        async for m in sock:
            if m.type == WSMsgType.TEXT and json.loads(json.loads(m.data)["d"])["token"] == TOKEN:
                await sock.send_json({"t": 1, "d": json.dumps({"session": {"id": "s1"}})})
            else:
                await sock.send_json({"t": 0, "d": "{}"})
        return sock

    async def index(_):
        return web.Response(content_type="text/html", text=f"""<!doctype html><meta charset=utf-8><title>Testseite</title>
<style>body{{font:18px system-ui;margin:0;background:#f4f5f8;display:grid;place-items:center;height:100vh}}form{{background:#fff;padding:32px;border-radius:18px;width:280px;display:grid;gap:12px;box-shadow:0 8px 30px #0002}}input,button{{font:inherit;padding:10px;border-radius:10px;border:1px solid #ccc}}button{{background:#3d9df3;color:#fff;border:0}}</style>
<form onsubmit="event.preventDefault();if(u.value=='demo'&&p.value=='geheim')localStorage.setItem('session_active_session',JSON.stringify({{token:'{TOKEN}'}}))"><b>Anmeldung (Testseite)</b><input id=u placeholder=Benutzername><input id=p type=password placeholder=Passwort><button>Anmelden</button></form>
<script src="main.abc.js"></script>""")

    async def mainjs(_):
        return web.Response(content_type="text/javascript", text='let i=[];i.push("aaa"),i.push("bbb"),i.push("ccc"),this_=0;/*let i=[];i.push("aaa"),i.push("bbb"),i.push("ccc"),this.checkKey_=i.join("-")*/')

    tmp = tempfile.mkdtemp()
    for h in (180, 360):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=s={h * 16 // 9}x{h}:d=4:r=10", "-f", "lavfi",
                        "-i", "sine=d=4", "-pix_fmt", "yuv420p", "-g", "10", "-hls_time", "1", "-hls_playlist_type", "vod",
                        f"{tmp}/{h}.m3u8"], check=True)

    async def cdn(request):
        name = request.match_info["name"]
        if name.startswith("p/"):
            assert "Key-Pair-Id" in request.query_string
            await __import__("asyncio").sleep(float(os.environ.get("MOCK_SLOW", 0)))
            return web.Response(body=picture(int(name[2:-4])), content_type="image/jpeg")
        assert "CloudFront-Policy=P_~" in request.headers.get("Cookie", ""), request.headers.get("Cookie")
        if name == "v/master.m3u8":
            return web.Response(text="#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=320x180\n180.m3u8\n"
                                     "#EXT-X-STREAM-INF:BANDWIDTH=2,RESOLUTION=640x360\n360.m3u8\n")
        return web.FileResponse(os.path.join(tmp, os.path.basename(name)))

    a = web.Application()
    a.router.add_get("/api/v1/{path:.+}", api)
    a.router.add_get("/ws", ws)
    a.router.add_get("/", index)
    a.router.add_get("/main.abc.js", mainjs)
    a.router.add_get("/cdn/{name:.+}", cdn)
    return a


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8800
    web.run_app(app(f"http://127.0.0.1:{port}"), host="127.0.0.1", port=port, print=None)
