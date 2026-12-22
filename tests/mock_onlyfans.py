"""Nachgebildeter OnlyFans-Server mit erfundenen Daten."""
import hashlib
import sys
import time
from datetime import datetime, timezone

from aiohttp import web

from mock_fansly import picture

RULE = {"static_param": "neu", "format": "77:{}:{:x}:beef", "checksum_indexes": [0, 5, 39], "checksum_constant": 11}
STATE = {"expired": False, "bad_rule": 0, "cdn_cookies": []}
DAY = 86400


def iso(days):
    return datetime.fromtimestamp(time.time() + days * DAY, timezone.utc).isoformat(timespec="seconds")


def app(base):
    outside = base.replace("127.0.0.1", "localhost")

    def user(uid, name, display, **extra):
        return {"id": uid, "username": name, "name": display, "avatar": f"{base}/cdn/{uid}.jpg", "photosCount": 40 + uid % 9 * 12,
                "videosCount": 3 + uid % 5 * 4, "promotions": [], **extra}

    users = [
        user(9001, "luna_beispiel", "Luna Beispiel", subscribePrice=9.99, currentSubscribePrice=9.99, subscribedBy=True,
             subscribedByAutoprolong=True, subscribedByExpireDate=iso(9),
             subscribedByData={"price": 9.99, "regularPrice": 9.99, "expiredAt": iso(9), "status": None}),
        user(9002, "of_gratis", "Gratis Muster", subscribePrice=0, currentSubscribePrice=0, subscribedBy=True,
             subscribedByAutoprolong=True, subscribedByData={"price": 0, "regularPrice": 0, "expiredAt": iso(20)}),
        user(9003, "of_alt", "Alma Muster", subscribePrice=15, currentSubscribePrice=None, subscribedBy=False,
             subscribedByExpireDate=iso(-12), subscribedByData={"price": 10, "regularPrice": 15, "expiredAt": iso(-12)}),
        user(9004, "of_rabatt", "Rita Beispiel", subscribePrice=12, subscribedBy=True, subscribedByAutoprolong=False,
             subscribedByData={"price": 5, "regularPrice": 12, "expiredAt": iso(4), "status": "Set to Expire"}),
    ]
    extra = user(9005, "of_neu", "Neu", subscribePrice=20, subscribedBy=False)

    def media(mid, kind="photo", url=True, view=True, drm=False, host=base):
        ext = "mp4" if kind == "video" else "jpg"
        files = {"full": {"url": f"{host}/cdn/{mid}.{ext}?Policy=a~b&Signature=c" if url else None}}
        if drm:
            files["drm"] = {"manifest": {"dash": f"{base}/x.mpd"}}
        return {"id": mid, "type": kind, "canView": view, "createdAt": iso(-(mid % 50)), "files": files}

    def post(pid, *items):
        return {"id": pid, "postedAtPrecise": f"{pid}.000000", "postedAt": iso(-1), "media": list(items), "author": {"id": 9001}}

    feed = [post(7010, media(810)), post(7009, media(809)), post(7008, media(808, "video", url=False, drm=True)),
            post(7007, media(807, "video")), post(7006, media(806, view=False, url=False)), post(7005, media(805)),
            post(7004, media(804), media(803, host=base + "/weiter")), post(7003, media(802))]

    async def api(request):
        path, q = request.match_info["path"], request.query
        h = request.headers
        digest = hashlib.sha1("\n".join([RULE["static_param"], h.get("time", ""), request.raw_path,
                                         h.get("user-id", "")]).encode()).hexdigest()
        want = RULE["format"].format(digest, abs(sum(ord(digest[i]) for i in RULE["checksum_indexes"]) + RULE["checksum_constant"]))
        if h.get("sign") != want:
            STATE["bad_rule"] += 1
            return web.json_response({"error": {"code": 401, "message": "Please refresh the page"}}, status=400)
        if STATE["expired"] or h.get("x-bc") != "abcdef0123" or "sess=geheime-sitzung" not in h.get("Cookie", ""):
            return web.json_response({"error": {"code": 101, "message": "Access denied."}}, status=401)
        empty = {"list": [], "hasMore": False}
        if path == "users/me":
            return web.json_response({"id": 501, "username": "demo_konto", "isAuth": True})
        if path == "subscriptions/subscribes":
            off = int(q["offset"])
            return web.json_response({"list": users[:3] if off == 0 else users[3:], "hasMore": off == 0})
        if path.startswith("users/") and path.count("/") == 1:
            u = next((u for u in [*users, extra] if path[6:] in (u["username"], str(u["id"]))), None)
            return web.json_response(u, status=200 if u else 404)
        uid = path.split("/")[1]
        if path.startswith("posts/70"):
            return web.json_response(post(7001, media(890)))
        if path == "posts/paid/all":
            return web.json_response({"list": [{"id": 1, "fromUser": {"id": 9001}, "media": [media(880)]},
                                               {"id": 2, "author": {"id": 9003}, "media": [media(881)]}], "hasMore": False})
        if uid != "9001":
            return web.json_response([] if path.endswith("/stories") else empty)
        if path.endswith("/stories"):
            return web.json_response([{"id": 5, "createdAt": iso(-1), "media": [media(850)]}])
        if path.endswith("/messages"):
            return web.json_response(empty if "id" in q else {"list": [
                {"id": 31, "fromUser": {"id": 9001}, "media": [media(880)]}, {"id": 30, "fromUser": {"id": 501}, "media": [media(999)]}],
                "hasMore": True})
        if path.endswith("/archived"):
            return web.json_response({"list": [post(6000, media(860))], "hasMore": False})
        if path.endswith("/streams"):
            return web.json_response(empty)
        if q.get("pinned") == "1":
            return web.json_response({"list": [post(6900, media(870))], "hasMore": False})
        before = float(q.get("beforePublishTime", 1e12))
        page = [p for p in feed if p["id"] < before][:3]
        return web.json_response({"list": page, "hasMore": page[-1]["id"] > 7003, "tailMarker": page[-1]["postedAtPrecise"]})

    async def cdn(request):
        mid, _, ext = request.match_info["name"].partition(".")
        STATE["cdn_cookies"].append("ok")
        if ext == "mp4":
            return web.Response(body=b"\x00\x00\x00\x10ftypisom\x00\x00\x02\x00" + b"\x00\x00\x03\xf0mdat" + bytes(1000), content_type="video/mp4")
        return web.Response(body=picture(int(mid)), content_type="image/jpeg")

    async def forward(request):
        raise web.HTTPFound(f"{outside}/fremd/{request.match_info['name']}")

    async def foreign(request):
        if "sess" in request.headers.get("Cookie", ""):
            STATE["cdn_cookies"].append("leck")
        return await cdn(request)

    async def index(_):
        return web.Response(content_type="text/html", text="""<!doctype html><meta charset=utf-8><body style="font:18px system-ui;background:#eef7fc;display:grid;place-items:center;height:100vh;margin:0">
<form style="background:#fff;padding:32px;border-radius:18px;display:grid;gap:12px" onsubmit="event.preventDefault();localStorage.setItem('bcTokenSha','abcdef0123');location='/anmelden'"><b>Anmeldung (Testseite)</b><input placeholder=Benutzername style="font:inherit;padding:10px"><button style="font:inherit;padding:10px">Anmelden</button></form>""")

    async def signin(_):
        r = web.HTTPFound("/")
        r.set_cookie("sess", "geheime-sitzung", httponly=True, max_age=9999)
        r.set_cookie("auth_id", "501", httponly=True, max_age=9999)
        raise r

    async def rules(request):
        return web.json_response({**RULE, "static_param": "veraltet"} if "alt" in request.path else RULE)

    a = web.Application()
    a.router.add_get("/api2/v2/{path:.+}", api)
    a.router.add_get("/cdn/{name}", cdn)
    a.router.add_get("/weiter/cdn/{name}", forward)
    a.router.add_get("/fremd/{name}", foreign)
    a.router.add_get("/alt.json", rules)
    a.router.add_get("/regel.json", rules)
    a.router.add_get("/anmelden", signin)
    a.router.add_get("/", index)
    return a


if __name__ == "__main__":
    port = int(sys.argv[1])
    web.run_app(app(f"http://127.0.0.1:{port}"), host="127.0.0.1", port=port, print=None)
