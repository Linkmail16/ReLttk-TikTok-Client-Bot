import asyncio

import pytest
from conftest import mod
from helpers import PRIVATE, SERVER_ID, body

pytest.importorskip("aiohttp")
from aiohttp.test_utils import TestClient, TestServer

apiserver, messages, log = mod("apiserver"), mod("core.messages"), mod("log")
AUTH = {"Authorization": "Bearer secret"}


class Manager:
    def __init__(self, bot):
        self.clients = {"me": bot}

    def status(self):
        return [{"running": True, **c.status()} for c in self.clients.values()]

    def start(self, name):
        return name == "me"

    def stop(self, name):
        return name in self.clients


def serve(bot, scenario):
    async def go():
        server = apiserver.ApiServer(Manager(bot), "secret")
        async with TestClient(TestServer(server.app())) as c:
            await scenario(server, c)
    asyncio.run(go())


def test_token_is_required(bot):
    async def scenario(server, c):
        assert (await c.get("/health")).status == 200
        for path in ("/api/sessions", "/api/messages", "/api/sessions?token=secret", "/api/events", "/api/events?token=no"):
            assert (await c.get(path)).status == 401, path
        assert (await c.get("/api/sessions", headers={"Authorization": "Bearer no"})).status == 401
        assert (await c.options("/api/sessions")).status == 204
        r = await c.get("/api/sessions", headers=AUTH)
        assert r.status == 200 and (await r.json())["sessions"][0]["running"] is True
    serve(bot, scenario)


def test_messages_and_send(bot):
    calls = []

    async def send_message(conv_id, text, msg=None, mentions=None):
        calls.append((conv_id, text, msg and msg["server_id"]))
        return SERVER_ID, "cid"
    bot.send_message = send_message
    bot._store_msg(messages.parse_message(body({"text": "hi"}), "100"))

    async def scenario(server, c):
        r = await (await c.get("/api/messages", headers=AUTH, params={"conv_id": PRIVATE})).json()
        m = r["messages"][0]
        assert m["text"] == "hi" and m["msg_type"] == str(SERVER_ID) and "proto" not in m
        r = await c.post("/api/messages/send", headers=AUTH, json={"conv_id": PRIVATE, "text": "yo", "reply_to": str(SERVER_ID)})
        assert await r.json() == {"ok": True, "server_id": str(SERVER_ID), "client_id": "cid", "confirmed": True}
        for bad in ({"conv_id": PRIVATE, "text": "@a", "mentions": ["a"]}, {"conv_id": PRIVATE}, {"text": "x"}, {"conv_id": PRIVATE, "text": "x", "video_id": "1"}, []):
            assert (await c.post("/api/messages/send", headers=AUTH, json=bad)).status == 400
        assert (await c.post("/api/messages/send", headers=AUTH, data="{")).status == 400
        r = await c.post("/api/messages/send", headers=AUTH, json={"conv_id": PRIVATE, "text": "x", "reply_to": "404"})
        assert r.status == 404
        assert (await c.get("/api/messages?limit=x", headers=AUTH)).status == 400
        assert (await c.get("/api/messages?session=other", headers=AUTH)).status == 404
    serve(bot, scenario)
    assert calls == [(PRIVATE, "yo", str(SERVER_ID))]


def test_photo_and_gif(bot):
    calls = []

    async def send_photo(conv_id, data):
        calls.append((conv_id, data))
        return 5, "cid"

    async def send_gif(conv_id, url):
        calls.append((conv_id, url))
        return 0, "cid"
    bot.send_photo, bot.send_gif = send_photo, send_gif

    async def scenario(server, c):
        r = await c.post("/api/messages/photo?conv_id=7", headers=AUTH, data=b"\x89PNG" + b"0" * 2**21)
        assert (await r.json())["server_id"] == "5"
        assert (await c.post("/api/messages/photo?conv_id=7", headers=AUTH)).status == 400
        r = await c.post("/api/messages/send", headers=AUTH, json={"conv_id": "7", "gif": "https://x/a.webp"})
        assert await r.json() == {"ok": True, "server_id": "", "client_id": "cid", "confirmed": False}
    serve(bot, scenario)
    assert [len(x) for _, x in calls] == [2**21 + 4, len("https://x/a.webp")]


def test_group_members(bot):
    calls = []

    async def add(conv_id, uids):
        calls.append(("add", conv_id, uids))
        return ["2"]

    async def remove(conv_id, uids):
        calls.append(("remove", conv_id, uids))
        return []

    async def closed(conv_id):
        calls.append(("dissolve", conv_id))
    bot.add_members, bot.remove_members, bot.dissolve_group = add, remove, closed

    async def scenario(server, c):
        url = "/api/conversations/members"
        r = await c.post(url, headers=AUTH, json={"conv_id": "7", "add": ["1", 2], "remove": ["3"]})
        assert await r.json() == {"ok": True, "failed": ["2"]}
        for bad in ({"conv_id": "7"}, {"conv_id": "7", "add": "1"}, {"conv_id": "7", "add": ["x"]}):
            assert (await c.post(url, headers=AUTH, json=bad)).status == 400
        assert (await c.post("/api/conversations/dissolve", headers=AUTH, json={"conv_id": "7"})).status == 200
        assert (await c.post("/api/conversations/explode", headers=AUTH, json={"conv_id": "7"})).status in (404, 405)
        assert (await c.post("/api/conversations/open", headers=AUTH, json={"user_id": "x"})).status == 400
    serve(bot, scenario)
    assert calls == [("remove", "7", ["3"]), ("add", "7", ["1", "2"]), ("dissolve", "7")]


def test_errors_dont_leak(bot):
    async def boom():
        raise RuntimeError("C:\\secret\\path")

    async def refused():
        raise mod("client").SendError("not connected to TikTok")
    bot.get_conversations = boom
    bot.get_groups = refused

    async def scenario(server, c):
        r = await c.get("/api/conversations", headers=AUTH)
        assert r.status == 500 and "secret" not in await r.text()
        r = await c.get("/api/conversations?type=groups", headers=AUTH)
        assert r.status == 502 and "not connected" in (await r.json())["error"]
    serve(bot, scenario)


def test_events(bot):
    async def scenario(server, c):
        async with c.ws_connect("/api/events?token=secret&events=message,log,status") as ws:
            assert (await ws.receive_json(timeout=2))["event"] == "status"
            server.publish("me", "typing", {})
            server.publish("me", "message", {"msg_type": SERVER_ID})
            got = await ws.receive_json(timeout=2)
            assert got == {"event": "message", "session": "me", "data": {"msg_type": str(SERVER_ID)}}
            await asyncio.to_thread(server._on_log, "info", "lttk", "hello")
            assert (await ws.receive_json(timeout=2))["data"]["text"] == "hello"
        await asyncio.sleep(0.05)
        assert not server._queues
        assert (await c.get("/api/events?token=secret&events=nope")).status == 400
    serve(bot, scenario)


def test_generated_token_is_kept(tmp_path, monkeypatch):
    monkeypatch.delenv("RELTTK_API_TOKEN", raising=False)
    monkeypatch.setattr(apiserver, "_TOKEN_FILE", str(tmp_path / "t"))
    token = apiserver.load_token()
    assert len(token) > 30 and apiserver.load_token() == token
    monkeypatch.setenv("RELTTK_API_TOKEN", "mine")
    assert apiserver.load_token() == "mine"


def test_booleans_and_ids_are_checked(bot):
    calls = []

    async def record(*args):
        calls.append(args)
    bot.set_admin = bot.answer_join_request = bot.transfer_group = record
    bot._store_msg(messages.parse_message(body({"text": "hi"}), "100"))

    async def scenario(server, c):
        async def post(path, **data):
            return (await c.post("/api/" + path, headers=AUTH, json=data)).status
        assert await post("conversations/admin", conv_id="7", user_id="5", value="false") == 400
        assert await post("conversations/admin", conv_id="7", user_id=-1) == 400
        assert await post("conversations/transfer", conv_id="7", user_id="-1") == 400
        assert await post("conversations/join-requests", request_id="-1") == 400
        assert await post("messages/delete", id=str(SERVER_ID), everyone="false") == 400
        assert not calls
        assert await post("conversations/admin", conv_id="7", user_id=5, value=False) == 200
    serve(bot, scenario)
    assert calls == [("7", "5", False)]


def test_half_emoji_doesnt_stop_the_events(bot):
    async def scenario(server, c):
        async with c.ws_connect("/api/events?token=secret&events=message") as ws:
            await asyncio.sleep(0.05)
            server.publish("me", "message", {"text": "cut \ud83d"})
            server.publish("me", "message", {"text": "fine"})
            assert [(await ws.receive_json(timeout=2))["data"]["text"] for _ in range(2)] == ["cut \ud83d", "fine"]
    serve(bot, scenario)


def test_stop_with_a_dashboard_open(bot):
    import time

    import aiohttp

    async def go():
        server = apiserver.ApiServer(Manager(bot), "secret")
        await server.start("127.0.0.1", 0)
        port = server._runner.addresses[0][1]
        async with aiohttp.ClientSession() as s:
            ws = await s.ws_connect(f"http://127.0.0.1:{port}/api/events?token=secret")
            started = time.monotonic()
            await server.stop()
            assert time.monotonic() - started < 4
            await ws.close()
    asyncio.run(go())


def test_missing_and_unreachable_items(bot):
    async def missing(item_id):
        return {"statusCode": 10204}

    async def unreachable(music_id):
        return None
    bot.get_item, bot.get_music = missing, unreachable

    async def scenario(server, c):
        assert (await c.get("/api/items/1", headers=AUTH)).status == 404
        assert (await c.get("/api/music/1", headers=AUTH)).status == 502
    serve(bot, scenario)


def test_download_background(bot):
    async def download(conv_id):
        return (b"img", "7.jpg") if conv_id == "7" else None
    bot.download_background = download

    async def scenario(server, c):
        r = await c.get("/api/conversations/background?conv_id=7", headers=AUTH)
        assert await r.read() == b"img" and "7.jpg" in r.headers["Content-Disposition"]
        assert (await c.get("/api/conversations/background?conv_id=8", headers=AUTH)).status == 404
    serve(bot, scenario)


def test_avatars(bot):
    calls = []

    async def download_avatar(conv_id="", *, user_id=""):
        calls.append((conv_id, user_id))
        return (b"img", "a.jpg") if conv_id != "8" else None
    bot.download_avatar = download_avatar

    async def scenario(server, c):
        r = await c.get("/api/conversations/avatar?conv_id=7", headers=AUTH)
        assert await r.read() == b"img" and "a.jpg" in r.headers["Content-Disposition"]
        assert (await c.get("/api/users/200/avatar", headers=AUTH)).status == 200
        assert (await c.get("/api/conversations/avatar?conv_id=8", headers=AUTH)).status == 404
        assert (await c.get("/api/conversations/avatar", headers=AUTH)).status == 400
    serve(bot, scenario)
    assert calls == [("7", ""), ("", "200"), ("8", "")]


def test_helpers(bot):
    def returns(value):
        async def call(*args):
            return value
        return call
    bot.get_unread, bot.mark_all_read = returns([{"conv_id": "7"}]), returns(3)
    bot.get_user_videos, bot.get_comments = returns([{"id": "1"}]), returns([{"id": "2"}])
    bot.get_chat_by_username, bot.download_music = returns("0:1:1:2"), returns((b"song", "5.m4a"))
    bot.send_video_url = returns((5, "cid"))

    async def scenario(server, c):
        for path, key, expected in (("conversations?type=unread", "conversations", [{"conv_id": "7"}]),
                                    ("profiles/ann/videos?count=5", "videos", [{"id": "1"}]),
                                    ("items/9/comments", "comments", [{"id": "2"}])):
            assert (await (await c.get(f"/api/{path}", headers=AUTH)).json())[key] == expected
        assert await (await c.get("/api/music/5/download", headers=AUTH)).read() == b"song"
        assert (await (await c.post("/api/conversations/read-all", headers=AUTH)).json())["done"] == 3
        r = await c.post("/api/conversations/open", headers=AUTH, json={"username": "ann"})
        assert (await r.json())["conv_id"] == "0:1:1:2"
        assert (await c.post("/api/conversations/open", headers=AUTH, json={})).status == 400
        r = await c.post("/api/messages/send", headers=AUTH, json={"conv_id": "7", "video_url": "https://vm.tiktok.com/a/"})
        assert (await r.json())["server_id"] == "5"
    serve(bot, scenario)


def test_whispers_and_stickers(bot):
    calls = []

    def record(name, result=(5, "cid")):
        async def call(*args, **kw):
            calls.append((name, args[1:], {k: v for k, v in kw.items() if v is not None}))
            return result
        return call
    bot.send_message, bot.send_sticker, bot.send_group_invite = record("text"), record("sticker"), record("invite")
    bot.get_readers, bot.translate, bot.get_subtitles = record("readers", ["200"]), record("translate", "hi"), record("subs", None)
    bot.search_videos = bot.get_reposts = record("videos", [{"id": "1"}])
    bot._store_msg(messages.parse_message(body({"text": "hi"}), "100"))

    async def scenario(server, c):
        async def send(**data):
            return (await c.post("/api/messages/send", headers=AUTH, json={"conv_id": "7", **data})).status
        assert await send(text="psst", visible_to=["200", 300]) == 200
        assert await send(text="psst", visible_to="200") == 400
        assert await send(sticker="sticker:YQ==", hidden_from=["1"]) == 200
        assert await send(sticker="404") == 404
        assert await send(invite="https://tiktok.me/group/x/") == 200

        async def get(path):
            return await (await c.get("/api/" + path, headers=AUTH)).json()
        assert (await get(f"messages/readers?id={SERVER_ID}"))["readers"] == ["200"]
        assert (await get("search/videos?q=cats"))["videos"] == (await get("profiles/ann/reposts"))["videos"] == [{"id": "1"}]
        assert (await c.get("/api/items/5/subtitles", headers=AUTH)).status == 404
        r = await c.post("/api/translate", headers=AUTH, json={"text": "hola"})
        assert (await r.json())["text"] == "hi"
    serve(bot, scenario)
    assert calls[:3] == [("text", ("psst",), {"visible_to": ["200", "300"]}), ("sticker", ("sticker:YQ==",), {"hidden_from": ["1"]}),
                         ("invite", ("https://tiktok.me/group/x/",), {})]


def test_join_approval(bot):
    calls = []

    async def approval(*args):
        calls.append(args)
    bot.set_join_approval = approval

    async def scenario(server, c):
        for value, status in ((False, 200), ("false", 400)):
            r = await c.post("/api/conversations/join-approval", headers=AUTH, json={"conv_id": "7", "value": value})
            assert r.status == status
    serve(bot, scenario)
    assert calls == [("7", False)]


def test_polls(bot):
    calls = []

    async def send_poll(*args, **kw):
        calls.append((args, kw))
        return 5, "cid"
    bot.send_poll = send_poll

    async def scenario(server, c):
        async def post(**data):
            return (await c.post("/api/messages/send", headers=AUTH, json={"conv_id": "7", "poll": "lunch?", **data})).status
        assert await post(options=["a", "b"], multiple=True, hours=2) == 200
        for bad in ({}, {"options": "ab"}, {"options": ["a", "b"], "hours": "2"}, {"options": ["a", "b"], "multiple": "no"}):
            assert await post(**bad) == 400
    serve(bot, scenario)
    assert calls == [(("7", "lunch?", ["a", "b"]), {"multiple": True, "hours": 2})]


def test_cards_and_pins(bot):
    calls = []

    def record(name, result=None):
        async def call(*args, **kw):
            calls.append((name, *args, *kw.values()))
            return result
        return call
    bot.send_card, bot.pin_message = record("card", (5, "cid")), record("pin")
    bot.unpin_message, bot.get_pinned_messages = record("unpin"), record("list", [{"text": "hi"}])

    async def scenario(server, c):
        r = await c.post("/api/messages/send", headers=AUTH, json={"conv_id": "7", "card": "enjoy", "title": "Ann", "design": "newyear"})
        assert (await r.json())["server_id"] == "5"
        for extra in ({}, {"value": False}):
            assert (await c.post("/api/messages/pin", headers=AUTH, json={"conv_id": "7", "id": "9", **extra})).status == 200
        assert (await c.post("/api/messages/pin", headers=AUTH, json={"conv_id": "7", "id": "x"})).status == 400
        r = await c.get("/api/messages/pinned?conv_id=7", headers=AUTH)
        assert (await r.json())["messages"] == [{"text": "hi"}]
    serve(bot, scenario)
    assert calls == [("card", "7", "enjoy", "Ann", "", "newyear"), ("pin", "7", "9"), ("unpin", "7", "9"), ("list", "7")]


def test_last_seen(bot):
    bot._saw("200", "7", "read", 5)

    async def scenario(server, c):
        async def get(uid):
            return (await (await c.get(f"/api/users/{uid}/last_seen", headers=AUTH)).json())["last_seen"]
        assert await get(200) == {"user_id": "200", "time": 5, "conv_id": "7", "action": "read"}
        assert await get(300) is None
    serve(bot, scenario)


def test_send_a_generated_message(bot):
    sent = []

    async def relay(conv_id, message, check, **who):
        sent.append((conv_id, message["type"], message["proto"][15][2][1], check, who))
        return 5, "cid"
    bot.relay_message = relay

    async def scenario(server, c):
        async def post(message, **extra):
            return await c.post("/api/messages/send", headers=AUTH, json={"conv_id": "7", "message": message, **extra})
        r = await (await post({"proto": {"15": {"2": {"1": "hi"}}}}, visible_to=["200"])).json()
        assert r["server_id"] == "5" and "type: 1814 added" in r["fixes"]
        for bad in ("hi", {"photo": "a.jpg"}, {"phto": "a.jpg"}, {"video_file": "a.mp4"}, {"card": ""}, {"type": 2000}):
            assert (await post(bad)).status == 400
    serve(bot, scenario)
    assert sent == [("7", 1814, "hi", False, {"visible_to": ["200"]})]


def test_bubbles_banners_and_background(bot):
    calls = []

    def record(name):
        async def call(*args, **kw):
            calls.append((name, args, kw))
            return 5, "cid"
        return call
    bot.send_message, bot.send_comment, bot.send_banner = record("text"), record("comment"), record("banner")
    bot.send_pet_invite, bot.set_background = record("pet"), record("background")

    async def scenario(server, c):
        async def send(**data):
            return (await c.post("/api/messages/send", headers=AUTH, json={"conv_id": "7", **data})).status

        async def background(query, data=None):
            return (await c.post("/api/conversations/background?" + query, headers=AUTH, data=data)).status
        assert await send(text="hi", bubble="mexico") == await send(pet_invite=True) == 200
        assert await send(comment={"video_id": 1, "comment_id": 2}) == await send(banner="Menu", subtitle="b") == 200
        for bad in ({"card": "hi", "bubble": "mexico"}, {"comment": "1"}, {"comment": {"video_id": 1}}, {"banner": "a", "images": "b"}):
            assert await send(**bad) == 400
        assert await background("conv_id=7", b"jpg") == await background("conv_id=7&remove=true") == 200
        assert await background("conv_id=7") == await background("conv_id=7&remove=true", b"jpg") == 400
        r = await (await c.get("/api/bubbles", headers=AUTH)).json()
        assert {"name", "id", "expires", "expired"} == set(r["bubbles"][0])
    serve(bot, scenario)
    assert calls == [("text", ("7", "hi"), {"msg": None, "mentions": None, "bubble": "mexico"}), ("pet", ("7",), {}),
                     ("comment", ("7", "1", "2"), {}), ("banner", ("7", "Menu", "b", None, "1"), {}),
                     ("background", ("7", b"jpg"), {}), ("background", ("7", None), {})]
