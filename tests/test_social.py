import asyncio
import base64
import gzip
import hashlib
import json

import pytest
from conftest import mod
from helpers import GROUP, SHORT, f_bytes, f_str, f_varint, pb

http, api, social, live, im = (mod(f"core.{m}") for m in ("http", "api", "social", "live", "im"))
client_mod = mod("client")


def run(coro):
    return asyncio.run(coro)


def answers(monkeypatch, reply):
    asked = []

    def request(method, url, headers=None, body=None, cookies=None, **kw):
        asked.append((method, url, dict(cookies or {}), body, headers or {}))
        out = reply(method, url, cookies)
        out = out if isinstance(out, tuple) else (200, {}, out)
        return out[0], out[1], out[2] if isinstance(out[2], bytes) else json.dumps(out[2]).encode()
    monkeypatch.setattr(http, "request", request)
    return asked


def test_spent_token_is_replaced(monkeypatch):
    def reply(method, url, cookies):
        if cookies.get("msToken") == "old":
            return b""
        if "msToken" not in cookies:
            cookies["msToken"] = "new"
            return b""
        return {"ok": 1}
    asked, cookies = answers(monkeypatch, reply), {"sessionid": "s", "msToken": "old"}
    assert http.signed_get("/api/x/", {}, cookies) == {"ok": 1}
    assert cookies["msToken"] == "new" and [a[2].get("msToken") for a in asked] == ["old", None, "new"]
    assert "msToken=new" in asked[-1][1] and "msToken=&" in asked[1][1]


def test_empty_answers_dont_loop(monkeypatch):
    asked, cookies = answers(monkeypatch, lambda *a: b""), {"msToken": "old"}
    with pytest.raises(http.EmptyResponse):
        http.signed_get("/api/x/", {}, cookies)
    assert len(asked) == 2
    asked = answers(monkeypatch, lambda *a: (200, {"bdturing-verify": "x"}, b""))
    with pytest.raises(http.CaptchaError):
        http.signed_get("/api/x/", {}, {"msToken": "old"})
    assert len(asked) == 1


def test_actions_are_sent_once(monkeypatch):
    def reply(method, url, cookies):
        return (200, {"x-ware-csrf-token": "0,WARE,1"}, b"") if method == "HEAD" else b""
    asked = answers(monkeypatch, reply)
    with pytest.raises(http.EmptyResponse):
        social.post_comment("5", "hi", cookies={"msToken": "old", "tt_csrf_token": "c"})
    assert [a[0] for a in asked] == ["HEAD", "POST"]
    assert asked[1][4]["x-secsdk-csrf-token"] == "WARE" and asked[1][4]["tt-csrf-token"] == "c"


@pytest.mark.parametrize("cookies, im_api, region", [
    ({}, "https://im-api-sg.tiktok.com", "CO"),
    ({"store-country-code": "us"}, "https://im-api.tiktok.com", "US"),
    ({"store-country-code": "de", "tt-target-idc": "no1a"}, "https://im-api.tiktok.com", "DE"),
    ({"store-country-code": "us", "tt-target-idc": "alisg"}, "https://im-api-sg.tiktok.com", "US"),
])
def test_servers_by_region(cookies, im_api, region):
    assert http.servers(cookies)["im_api"] == im_api and http.region_of(cookies) == region
    assert f"&region={region}&" in http.web_query(cookies)


def page(scope):
    data = json.dumps({"__DEFAULT_SCOPE__": scope}).replace("/", "\\u002F")
    return f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">{data}</script>'.encode()


def test_servers_from_the_page():
    def read(im_api):
        return http.servers_in_page(page({"webapp.app-context": {"region": "US"}, "webapp.biz-context": {"domains": {
            "imApi": im_api, "imFrontier": "wss://im-ws.tiktok.com/ws/v2", "webcastApi": "https://webcast.us.tiktok.com"}}}))
    assert read("https://im-api.tiktok.com/") == {"region": "US", "servers": {
        "im_api": "https://im-api.tiktok.com", "im_ws": "wss://im-ws.tiktok.com/ws/v2", "webcast": "https://webcast.us.tiktok.com"}}
    for bad in ("https://evil-tiktok.com", "https://tiktok.com.evil.com", "https://tiktok.com@evil.com", "http://im-api.tiktok.com",
                "https://evil.com/.tiktok.com", "https://im-api.tiktok.com:8443", "", None, 5):
        assert read(bad) is None, bad
    assert http.servers_in_page(b"<html>") is None


def test_browser_check():
    digest = hashlib.sha256(b"seed4321").digest()
    puzzle = base64.b64encode(json.dumps({"v": {"a": base64.b64encode(b"seed").decode(), "c": base64.b64encode(digest).decode()}}).encode())
    name, value = http.solve_check(b'<p id="wci" class="_waf"></p><p id="cs" class="' + puzzle.rstrip(b"=") + b'"></p>')
    assert name == "_waf" and base64.b64decode(json.loads(base64.b64decode(value))["d"]) == b"4321"
    assert http.solve_check(b"<html>") is None


def test_profile_from_its_page(monkeypatch):
    info = {"user": {"id": "7", "uniqueId": "ann", "secUid": "s"}}
    asked = answers(monkeypatch, lambda m, url, c: page({"webapp.user-detail": {"statusCode": 0, "userInfo": info}})
                    if "/@ann" in url.split("?")[0] else b"")
    assert api.get_profile("@ann", {"sessionid": "s"}) == info
    assert len(asked) == 2
    asked = answers(monkeypatch, lambda *a: {"statusCode": 10202})
    with pytest.raises(http.ApiError, match="not found"):
        api.get_profile("nobody", {})
    assert len(asked) == 1
    answers(monkeypatch, lambda *a: {"statusCode": 10222, "userInfo": info})
    assert api.get_profile("ann", {}) == info


def signed(monkeypatch, replies):
    asked = []

    def signed_get(path, extra, cookies, referer=""):
        asked.append((path, extra))
        found = next(v for k, v in replies.items() if k in path)
        found = found(extra) if callable(found) else found
        if isinstance(found, Exception):
            raise found
        return found
    monkeypatch.setattr(http, "signed_get", signed_get)
    return asked


PROFILE = {"userInfo": {"user": {"id": "7", "uniqueId": "ann", "secUid": "s", "nickname": "Ann"}, "stats": {"followerCount": 3}}}


def test_videos_have_a_second_way(monkeypatch):
    times = {0: [30, 20], 20000: [20, 10]}

    def creator(extra):
        assert extra["count"] == 15
        return {"itemList": [{"id": str(t), "createTime": t} for t in times.get(extra["cursor"], times[0])],
                "hasMorePrevious": extra["cursor"] != 20000}
    signed(monkeypatch, {"/user/detail/": PROFILE, "/post/item_list/": http.EmptyResponse("empty"), "/creator/": creator})
    assert [v["id"] for v in api.get_user_videos("ann", {}, 9)] == ["30", "20", "10"]


def test_user_search_has_a_second_way(monkeypatch):
    signed(monkeypatch, {
        "/search/user/": http.EmptyResponse("empty"), "/user/detail/": PROFILE,
        "/general/full/": {"data": [{"type": 1}, {"type": 4, "user_list": [{"user_info": {"unique_id": "bob"}}]}]},
        "/general/preview/": {"sug_list": [{"sug_type": "account", "content": "BOB"}, {"content": "ann song"}]},
    })
    assert [(u["unique_id"], u.get("follower_count")) for u in api.search_users("ann", {})] == [("bob", None), ("ann", 3)]
    with pytest.raises(http.EmptyResponse):
        api.search_users("ann", {}, 12)


def test_reposts_of_a_private_friend(monkeypatch):
    video = {"aweme_id": "1", "desc": "hi", "create_time": 5, "author": {"uid": "9", "unique_id": "eve"}, "statistics": {"digg_count": 3},
             "video": {"duration": 9776, "play_addr": {"url_list": ["https://cdn/x", "https://www.tiktok.com/aweme/v1/play/?a"]}}}
    photo = {"aweme_id": "2", "image_post_info": {"images": [{"display_image": {"url_list": ["https://p/1.jpeg"]}}]}}
    asked = signed(monkeypatch, {
        "/user/detail/": PROFILE, "/api/repost/": {"statusCode": 10222},
        "/upvote/": lambda e: {"status_code": 0, "has_more": e["offset"] < 20, "aweme_list": [video, photo, {"aweme_id": "3", "is_ads": True}] if not e["offset"] else []},
    })
    found = api.get_reposts("ann", {})
    assert [v["id"] for v in found] == ["1", "2"] and [e["offset"] for p, e in asked if "upvote" in p] == [0, 20]
    assert (found[0]["author"]["uniqueId"], found[0]["stats"]["diggCount"], found[0]["video"]["duration"]) == ("eve", 3, 9)
    assert found[0]["video"]["playAddr"].endswith("/play/?a")
    assert found[1]["imagePost"]["images"][0]["imageURL"]["urlList"] == ["https://p/1.jpeg"]


def test_feeds_and_lists(monkeypatch):
    pages = []

    def feed(extra):
        pages.append(extra)
        n = len(pages)
        return {"itemList": [{"id": f"{n}"}, {"id": "1"}, {"id": f"ad{n}", "isAd": True}], "hasMore": n < 3, "level": 2, "cursor": n}
    signed(monkeypatch, {"/recommend/": feed, "/api/following/": feed, "/user/detail/": PROFILE,
                         "/user/list/": lambda e: {"userList": [{"user": {"id": "1"}, "stats": {"a": 1}}, {"user": {"id": str(e["minCursor"])}}],
                                                   "hasMore": True, "minCursor": min(e["minCursor"] + 5, 10)}})
    assert [v["id"] for v in social.get_feed({}, 9)] == ["1", "2", "3"]
    assert [p["count"] for p in pages] == [6, 14, 14] and pages[0]["user_is_login"] is None
    pages.clear()
    assert len(social.get_following_feed({}, 2)) == 2
    assert [(p["cursor"], p["level"]) for p in pages] == [(0, 1), (1, 2)]
    assert [u["id"] for u in social.get_people("ann", True, {})] == ["1", "0", "5", "10"]
    signed(monkeypatch, {"/recommend/": {"statusCode": 8, "statusMsg": "no"}})
    with pytest.raises(http.ApiError, match="no"):
        social.get_feed({})
    assert "user_is_login" not in http.web_query({}, {"user_is_login": None}) and "a=false" in http.web_query({}, {"a": False})


def test_notifications(monkeypatch):
    who = {"uid": 5, "unique_id": "bob", "avatar_thumb": {"url_list": ["https://p/a.heic", "https://p/a.jpg"]}}
    rows = [
        {"nid_str": "1", "type": 41, "digg": {"from_user": [who], "merge_count": 4, "aweme": {"aweme_id": "9"}}, "create_time": 1},
        {"nid_str": "2", "type": 31, "comment": {"comment": {"cid": "7", "text": "hey", "user": who}, "aweme": {"aweme_id": "9"}}, "has_read": True},
        {"nid": 3, "type": 45, "at": {"user_info": who, "content": "look"}},
        {"nid": 4, "type": 33, "follow": {"from_user": who}},
        {"nid": 5, "type": 999, "template_notice": {"notice": {"title": {"title": "T"}, "content": "C"}}},
        {"nid": 6, "type": 41, "digg": None},
    ]
    asked = signed(monkeypatch, {"/notice/multi/": {"notice_lists": [{"notice_list_v2": rows, "has_more": 0}]},
                                 "/notice_count/": {"notice_count": [{"group": 505, "count": 2}, {"group": 5, "count": 99}]}})
    found = social.get_notifications("likes", {})
    assert [(n["kind"], n["user"]["username"], n["text"]) for n in found] == [
        ("like", "bob", ""), ("comment", "bob", "hey"), ("mention", "bob", "look"), ("follow", "bob", ""), ("system", "", "T\nC"), ("like", "", "")]
    assert (found[0]["people"], found[0]["video_id"], found[1]["comment_id"], found[1]["read"]) == (4, "9", "7", True)
    assert found[0]["user"]["avatar"] == "https://p/a.jpg"
    assert json.loads(asked[0][1]["group_list"])[0]["is_mark_read"] == 0
    assert social.get_notification_counts({})["likes"] == 2
    with pytest.raises(ValueError):
        social.get_notifications("nothing", {})


def test_found_stickers_can_be_sent(monkeypatch):
    image = {"uri": "tos/x", "width": 300, "height": 200, "url_list": ["https://p/x.png", "https://p/x.awebp?a=1"]}
    signed(monkeypatch, {"/typing_recommendation": {"stickers": [
        {"base": {"id": "71", "sticker_type": 14, "image": image, "third_party_str_id": "T"}, "set_id": 0},
        {"base": {"id": "x", "image": image}}, {"base": {"id": "72", "image": {}}}]}})
    [found] = social.search_stickers("cat", {})
    assert found["sticker_url"].endswith(".awebp?a=1")
    scene, _, card = found["sticker_card"].partition(":")
    card = pb.parse(base64.b64decode(card))
    details = card.msg(200, 1).kv(2)
    assert scene == "sticker" and card.msg(1).str(1) == "tos/x" and card.msg(1, 5).int(1) == 300
    assert card.msg(2, 3).str(1) == "[sticker]"
    assert (details["a:sticker_id"], details["a:typing_reco_id"]) == ("71", "T")


def test_restoring_streaks(monkeypatch):
    asked = answers(monkeypatch, lambda *a: {"status_code": 200008, "status_msg": "x"})
    with pytest.raises(http.ApiError, match="restores of the month"):
        social.restore_streak({}, user_id="5")
    assert asked[0][3] == b"peer_user_id=5" and asked[0][1].startswith("https://api16-normal-c-useast1a.tiktokv.com/")


def test_pictures(bot, monkeypatch):
    def reply(method, url, cookies):
        return (200, {"x-ware-csrf-token": "0,WARE,1"}, b"") if method == "HEAD" else {"status_code": 0, "data": {"uri": "tos/new"}}
    asked, sent = answers(monkeypatch, reply), []

    async def ws_request(cmd, conv, body, timeout=10):
        sent.append(pb.parse(body))
        return pb.parse(f_varint(2, 0))
    bot._ws_request = ws_request
    bot._convs[GROUP] = {"conv_id": GROUP, "short_id": SHORT, "inbox": 1}
    run(bot.set_group_photo(GROUP, b"\xff\xd8\xffdata"))
    assert (sent[0].str(6), sent[0].int(10)) == ("tos/new", 1) and b"\xff\xd8\xffdata\r\n--" in asked[1][3]
    monkeypatch.setattr(api, "get_account", lambda ck: {"username": "ann"})
    run(bot.edit_profile(bio="hi", photo=b"\xff\xd8\xff"))
    assert b"signature=hi" in asked[-1][3] and b"avatar_uri=tos%2Fnew" in asked[-1][3]
    with pytest.raises(ValueError, match="JPG"):
        run(bot.set_group_photo(GROUP, b"png"))


def chat(method, payload, msg_id, common=b""):
    return f_bytes(1, f_str(1, method) + f_bytes(2, f_bytes(1, common) + payload) + f_varint(3, msg_id))


def test_live_chat():
    who = f_varint(1, 5) + f_str(3, "Bob") + f_str(38, "bob") + f_bytes(64, f_varint(3, 8) + f_bytes(23, f_str(4, "12")))
    body = (chat("WebcastChatMessage", f_bytes(2, who) + f_str(3, "hello"), 1, f_varint(4, 99)) +
            chat("WebcastGiftMessage", f_varint(2, 5655) + f_varint(5, 3) + f_bytes(7, who) + f_varint(9, 1) + f_varint(11, 4) +
                 f_bytes(15, f_varint(11, 1) + f_varint(12, 1) + f_str(16, "Rose")), 2) +
            chat("WebcastMemberMessage", f_bytes(2, who) + f_varint(3, 40) + f_varint(10, 1), 3) +
            chat("WebcastSomethingNew", b"", 4) + chat("WebcastControlMessage", f_varint(2, 3), 5) + f_str(2, "cur") + f_str(5, "ext"))
    room = live.Room("77")
    raw = f_varint(2, 9) + f_str(7, "msg") + f_bytes(8, gzip.compress(body))
    events, answer = room.on_frame(raw)
    assert [e["kind"] for e in events] == ["comment", "gift", "join", "ended"] and room.ended and room.viewers == 40
    assert (events[0]["text"], events[0]["time"], events[0]["user"]["username"], events[0]["user"]["level"]) == ("hello", 99, "bob", "12")
    assert (events[1]["gift"], events[1]["count"], events[1]["done"]) == ("Rose", 3, True)
    ack = pb.parse(answer)
    assert (ack.int(2), ack.str(7), ack.bytes(8)) == (9, "ack", b"ext")
    assert room.on_frame(raw)[0] == [] and room.on_frame(b"garbage") == ([], b"")
    assert room.on_frame(f_str(7, "msg") + f_bytes(8, b"\x1f\x8bbroken")) == ([], b"")
    enter = pb.parse(pb.parse(room.hello()[0]).bytes(8))
    assert (enter.int(1), enter.str(6)) == (77, "cur")


def test_live_rooms(monkeypatch):
    stream = json.dumps({"data": {"hd": {"main": {"flv": "https://f", "hls": ""}}}})
    data = {"data": {"user": {"roomId": "77", "id": "5", "uniqueId": "ann"},
                     "liveRoom": {"status": 2, "title": "T", "streamData": {"pull_data": {"stream_data": stream}}}}}
    monkeypatch.setattr(http, "webcast", lambda *a, **k: data)
    room = live.get_live("@ann", {})
    assert (room["room_id"], room["owner"]["username"], room["streams"]) == ("77", "ann", {"hd": {"flv": "https://f", "hls": ""}})
    data["data"]["liveRoom"]["status"] = 4
    assert live.get_live("ann", {}) is None
    data["data"] = None
    assert live.get_live("ann", {}) is None


def test_watching_a_live(bot, monkeypatch):
    monkeypatch.setattr(live, "get_live", lambda *a: {"room_id": "77"})
    seen, events = [], []
    bot.add_listener(lambda e, d: events.append((e, d["kind"])))

    async def read(username, room):
        seen.append(username)
        await asyncio.wait_for(release.wait(), 5)
        room.ended = True
        bot._publish_live(username, room, [{"id": "1", "time": 1, "text": "", "user": None, "kind": "ended"}])
        return True
    bot._read_live = read

    release = asyncio.Event()

    async def go():
        assert await bot.watch_live("@Ann") and await bot.watch_live("ann") and bot.watched_lives() == ["ann"]
        release.set()
        while bot._tasks:
            await asyncio.gather(*bot._tasks)
        assert bot.watched_lives() == [] and bot.stop_live("ann") is False
    run(go())
    assert seen == ["ann"] and events == [("live", "ended")]


@pytest.mark.parametrize("members, deleted", [(None, True), (["200"], True), (["100", "200"], False), ([], False)])
def test_leaving_a_group_the_bot_is_not_in(bot, monkeypatch, members, deleted):
    bot._convs[GROUP] = {"conv_id": GROUP, "short_id": SHORT, "inbox": 1, "last_index": 3, "badge": 1}
    sent = []

    async def ws_request(cmd, conv, body, timeout=10):
        sent.append(cmd)
        if cmd == im.CMD_GROUP_LEAVE:
            raise im.ImError("not in the group")
    bot._ws_request = ws_request
    group = None if members is None else {"members": [{"uid": u} for u in members], "member_count": len(members)}
    monkeypatch.setattr(im, "fetch_conversation", lambda *a: group)
    if deleted:
        run(bot.leave_group(GROUP))
    else:
        with pytest.raises(im.ImError):
            run(bot.leave_group(GROUP))
    assert (GROUP not in bot._convs) == deleted and (im.CMD_DELETE_CHAT in sent) == deleted


def test_joining_a_group(bot, monkeypatch):
    joined = []
    monkeypatch.setattr(social, "join_group", lambda invite, ck: joined.append(invite))
    monkeypatch.setattr(api, "read_group_link", lambda url: {"conv_id": GROUP, "invite_id": "i1", "name": "Team"})
    bot._convs[GROUP] = {}
    assert run(bot.join_group("https://vm.tiktok.com/a/")) is True and joined == ["i1"]
    with pytest.raises(ValueError):
        run(bot.join_group({}))


def test_api_routes(bot):
    pytest.importorskip("aiohttp")
    from test_apiserver import AUTH, serve
    calls = []

    def fake(name, result):
        async def fn(*args, **kw):
            calls.append((name, *args, *kw.values()))
            return result
        setattr(bot, name, fn)
    for name in ("get_feed", "get_followers", "get_replies", "search_lives", "get_blocked", "get_notifications"):
        fake(name, [{"id": "1"}])
    for name in ("like_video", "post_comment", "unfollow_user", "watch_live", "join_group", "delete_comment"):
        fake(name, None)

    async def scenario(server, c):
        for path, field in (("/api/feed?count=3", "videos"), ("/api/profiles/ann/followers", "users"), ("/api/items/5/comments/6/replies", "comments"),
                            ("/api/search/lives?q=a", "lives"), ("/api/me/blocked", "users"), ("/api/notifications?type=likes", "notifications")):
            r = await c.get(path, headers=AUTH)
            assert r.status == 200 and (await r.json())[field] == [{"id": "1"}], path
        for path, body, status in (("/api/items/5/like", {"value": False}, 200), ("/api/items/5/comments", {"text": "hi"}, 200),
                                   ("/api/items/5/comments", {}, 400), ("/api/items/5/comments/6/delete", {}, 200),
                                   ("/api/profiles/ann/follow", {"value": False}, 200), ("/api/conversations/join", {"invite": "u"}, 200),
                                   ("/api/lives/ann/watch", {}, 404), ("/api/lives/ann/stop", {}, 200)):
            assert (await c.post(path, headers=AUTH, json=body)).status == status, path
        assert (await c.get("/api/feed?type=x", headers=AUTH)).status == 400
        assert (await c.get("/api/search/photos", headers=AUTH)).status == 400
    serve(bot, scenario)
    assert ("like_video", "5", False) in calls and ("get_notifications", "likes", 20, False) in calls
