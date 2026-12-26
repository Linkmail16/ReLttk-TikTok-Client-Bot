import asyncio
import json
import time
import types

import pytest
from conftest import mod
from helpers import GROUP, INDEX, PRIVATE, SERVER_ID, SHORT, body, f_str, f_varint, frame, im, pb, push

client_mod, api = mod("client"), mod("core.api")


class FakeSocket:
    def __init__(self, bot, reply=None):
        self.bot, self.reply, self.sent = bot, reply, []

    async def send(self, raw):
        req = pb.parse(pb.parse(raw).bytes(8))
        self.sent.append(req)
        if self.reply:
            asyncio.get_running_loop().call_soon(self.bot._handle_frame, self.reply(req))


def ack(req):
    return frame(100, f_varint(1, SERVER_ID) + f_str(4, req.msg(8, 100).str(8)))


def refuse(req):
    return frame(100, f_str(4, req.msg(8, 100).str(8)) + f_varint(5, 7) + f_str(6, "not allowed"))


@pytest.fixture
def online(bot, monkeypatch):
    bot.connected = True
    bot.websocket = FakeSocket(bot, ack)
    bot.events = []
    bot.add_listener(lambda e, d: bot.events.append((e, d)))

    async def user(uid):
        return {"nick_name": "N", "unique_id": "n" + uid}
    bot.get_user = user
    bot._convs[GROUP] = {"conv_id": GROUP, "name": "Team", "short_id": SHORT, "inbox": 1, "last_index": 0, "badge": 0}
    monkeypatch.setattr(api, "accept_stranger", lambda *a, **k: True)
    monkeypatch.setattr(api, "get_conversations", lambda *a, **k: [])
    monkeypatch.setattr(im, "fetch_streaks", lambda *a, **k: [])
    return bot


async def settle(bot):
    while bot._tasks:
        await asyncio.gather(*bot._tasks)


def run(coro):
    return asyncio.run(coro)


def load(name):
    import importlib.util
    path = mod().__path__[0] + f"/plugins/{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_message_reaches_plugins_and_cache(online):
    seen = []

    async def on_message(b, m):
        seen.append(m["text"])
    online._plugins = {"broken": types.SimpleNamespace(on_message=lambda b, m: 1 / 0), "p": types.SimpleNamespace(on_message=on_message)}

    async def go():
        online._handle_frame(push(body({"text": "hi"}), lz4=True))
        online._handle_frame(b"garbage")
        await settle(online)
    run(go())
    assert seen == ["hi"] and [e for e, _ in online.events] == ["message"]
    for key in (SERVER_ID, INDEX, "cid-1"):
        assert online.get_message(str(key))["text"] == "hi"
    assert online._convs[PRIVATE]["short_id"] == SHORT and online._convs[PRIVATE]["badge"] == 5


def test_send_waits_for_confirmation(online):
    async def go():
        online._handle_frame(push(body({"text": "hi"})))
        await settle(online)
        msg = online.get_message(str(SERVER_ID))
        return await online.send_message(text="yo", msg=msg)
    server_id, client_id = run(go())
    assert server_id == SERVER_ID and online.get_message(client_id)["server_id"] == str(SERVER_ID)
    req = online.websocket.sent[-1]
    sent = req.msg(8, 100)
    assert (sent.str(1), sent.int(2), sent.int(3), sent.int(6)) == (PRIVATE, 1, SHORT, 7)
    assert sent.msg(11).int(1) == SERVER_ID


def test_send_refused_ban_and_timeout(online):
    async def go(reply, wait=5):
        online.websocket.reply = reply
        return await online.send_message(PRIVATE, "yo", wait=wait)
    with pytest.raises(client_mod.SendError, match="not allowed"):
        run(go(refuse))
    with pytest.raises(client_mod.SendError, match="restricted"):
        run(go(lambda r: frame(100, f_str(6, "sending_ban"))))
    assert run(go(None, 0.05))[0] == 0
    assert not online._pending
    online.connected = False
    with pytest.raises(client_mod.SendError, match="not connected"):
        run(go(ack))


def test_text_saying_sending_ban_is_just_text(online):
    async def go():
        online._handle_frame(push(body({"text": "sending_ban"})))
        await settle(online)
    run(go())
    assert online.events[0][1]["text"] == "sending_ban"


def test_own_echo_confirms_and_is_not_dispatched(online):
    async def go():
        online.websocket.reply = lambda r: push(body({"text": "yo"}, sender=100, ext={"s:client_message_id": r.msg(8, 100).str(8)}))
        r = await online.send_message(PRIVATE, "yo")
        await settle(online)
        return r
    assert run(go())[0] == SERVER_ID
    assert [e for e, _ in online.events] == ["sent"]


def test_group_reaction_recall_typing_read(online):
    change = json.dumps({"UserId": 200, "ServerMessageId": 1, "Modifys": [{"Key": "e:👍", "Op": 0}]})

    async def go():
        online._handle_frame(push(body(conv=GROUP, ctype=70002, ext={"s:property_modify": change})))
        online._handle_frame(push(body(conv=GROUP, ctype=50021, ext={"s:recall_uid": "200"})))
        online._handle_frame(frame(510, f_varint(1, 200) + f_str(2, PRIVATE) + f_varint(5, 3)))
        online._handle_frame(frame(501, f_str(1, PRIVATE) + f_varint(3, 9) + f_varint(5, 200)))
        online._handle_frame(frame(501, f_str(1, PRIVATE) + f_varint(3, 9) + f_varint(5, 100)))
        await settle(online)
    run(go())
    assert sorted(e for e, _ in online.events) == ["delete", "reaction", "read", "typing"]


def test_typing_throttle_and_mark_read(online):
    async def go():
        online._handle_frame(push(body({"text": "hi"}), badge=8))
        await settle(online)
        online.websocket.reply = None
        await online.send_typing(PRIVATE)
        await online.send_typing(PRIVATE)
        await online.mark_read(PRIVATE)
    run(go())
    typing, read = online.websocket.sent
    assert typing.int(1) == 411 and typing.msg(8, 411).int(4) == 3
    assert read.int(1) == 2002
    r = read.msg(8, 604)
    assert (r.int(2), r.int(3), r.int(4), r.int(11)) == (SHORT, 1, INDEX, 8)


def test_cache_limit_and_old_database(tmp_path, monkeypatch):
    import sqlite3
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE messages (msg_id TEXT PRIMARY KEY, conv_id TEXT, sender_id TEXT, awe_type INTEGER, ts INTEGER, data TEXT)")
    db.execute("INSERT INTO messages VALUES ('5', 'c', 's', 0, 1, '{\"text\": \"old\"}')")
    db.commit()
    db.close()
    monkeypatch.setattr(client_mod, "_DB_PATH", path)
    monkeypatch.setattr(client_mod, "_CACHE_LIMIT", 3)
    b = client_mod.LttkClient()
    assert b.get_message("5")["text"] == "old"
    for i in range(1, 6):
        b._store_msg(mod("core.messages").parse_message(body({"text": str(i)}, server_id=1000 + i)))
    assert b._msg_db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 3
    assert b.get_message("1005")["text"] == "5" and b.get_message("1001") is None
    b._msg_db.close()


def deliver(bot, message):
    plugin = load("download")
    plugin._save = lambda data, name: bot.events.append(("saved", name))
    bot._plugins = {"download": plugin}
    calls = []

    async def item(item_id):
        calls.append(item_id)
        if item_id == "bad":
            raise OSError("getaddrinfo failed C:\\secret")
        return b"data", f"{item_id}.mp4"
    bot.download_item = item

    async def go():
        bot._handle_frame(push(message))
        await settle(bot)
    run(go())
    texts = [json.loads(r.msg(8, 100).str(4))["text"] for r in bot.websocket.sent if r.int(1) == 100]
    reactions = [r.msg(8, 705, 1, 6).int(1) for r in bot.websocket.sent if r.int(1) == 705]
    return calls, texts, reactions


@pytest.mark.parametrize("conv", [PRIVATE, GROUP])
def test_shared_video_is_ignored(online, conv):
    assert deliver(online, body({"aweType": 800, "itemId": "9"}, ctype=8, conv=conv)) == ([], [], [])


def dl(item_id):
    q = {"awe_type": 800, "content": json.dumps({"aweType": 800, "itemId": item_id}), "server_id": "1"}
    ref = pb.parse(im.text_body(PRIVATE, 1, "/dl", "c", q)).bytes(11)
    return body({"aweType": 703, "text": "/dl"}, tail=pb.f_bytes(18, ref))


def test_dl_command_downloads(online):
    calls, texts, reactions = deliver(online, dl("9"))
    assert calls == ["9"] and texts == ["saved: 9.mp4"] and reactions == [0, 1]
    assert ("saved", "9.mp4") in online.events


def test_video_message_is_looked_up_in_the_history(online, monkeypatch):
    play = pb.f_bytes(24, pb.f_bytes(20, f_str(1, "play") + f_str(2, "https://webapp-sg.tiktok.com/v")))
    monkeypatch.setattr(im, "fetch_message", lambda conv, short, server_id, index, *a: body(ctype=1803, tail=play)
                        if (conv, short, server_id, index) == (PRIVATE, SHORT, SERVER_ID, INDEX) else b"")
    got = []

    async def get_file(url, cookies=None):
        got.append(url)
        return b"mp4"
    online._get_file = get_file
    receive(online, push(body(ctype=1803)))
    assert run(online.download(online.get_message(str(SERVER_ID)))) == (b"mp4", f"{SERVER_ID}.mp4")
    assert got == ["https://webapp-sg.tiktok.com/v"]


def test_dl_failure_hides_details_and_clears_reaction(online):
    calls, texts, reactions = deliver(online, dl("bad"))
    assert texts == ["couldn't download it, try again later"] and reactions == [0, 1]


def test_ping_unsends_the_real_message(online, monkeypatch):
    removed = []
    monkeypatch.setattr(im, "recall_message", lambda conv, short, sid, *a: removed.append((conv, short, sid)))
    ping = load("ping")

    async def no_sleep(_):
        pass
    ping.asyncio = types.SimpleNamespace(sleep=no_sleep)
    online._plugins = {"ping": ping}

    async def go():
        online._handle_frame(push(body({"text": "/ping"}, server_id=1)))
        await settle(online)
    run(go())
    assert removed == [(PRIVATE, SHORT, SERVER_ID)]


def receive(bot, *frames):
    async def go():
        for f in frames:
            bot._handle_frame(f)
        await settle(bot)
    run(go())


@pytest.fixture
def actions(monkeypatch):
    done = []
    monkeypatch.setattr(im, "recall_message", lambda conv, short, sid, ck, inbox: done.append(("recall", conv, short, sid, inbox)))
    monkeypatch.setattr(im, "delete_message", lambda conv, short, sid, ck, inbox: done.append(("delete", conv, short, sid, inbox)))
    return done


def test_unsend_own_message(online, actions):
    receive(online, push(body({"text": "oops"}, sender=100)))
    run(online.delete_message_everyone(msg=online.get_message(str(SERVER_ID))))
    assert actions == [("recall", PRIVATE, SHORT, SERVER_ID, 0)]
    m = online.get_message(str(SERVER_ID))
    assert (m["kind"], m["text"], m["content"]) == ("recalled", "", "")
    assert online._convs[PRIVATE]["last_message"]["kind"] == "recalled"


def test_cannot_unsend_what_others_wrote(online, actions):
    receive(online, push(body({"text": "theirs"})))
    with pytest.raises(ValueError, match="own messages"):
        run(online.delete_message_everyone(msg=online.get_message(str(SERVER_ID))))
    with pytest.raises(ValueError, match="own messages"):
        run(online.delete_message_everyone(PRIVATE, SERVER_ID))
    assert actions == []


def test_delete_for_me_drops_it_from_the_cache(online, actions):
    receive(online, push(body({"text": "theirs"}, conv=GROUP, sender=300)))
    run(online.delete_message(msg=online.get_message(str(SERVER_ID))))
    assert actions == [("delete", GROUP, SHORT, SERVER_ID, 1)] and online.get_message(str(SERVER_ID)) is None


def test_failed_unsend_keeps_the_message(online, monkeypatch):
    def refused(*a):
        raise im.ImError("too late")
    monkeypatch.setattr(im, "recall_message", refused)
    receive(online, push(body({"text": "old"}, sender=100)))
    with pytest.raises(im.ImError):
        run(online.delete_message_everyone(msg=online.get_message(str(SERVER_ID))))
    assert online.get_message(str(SERVER_ID))["text"] == "old"


def test_actions_never_guess_the_chat(online, actions):
    for call in (online.delete_message(PRIVATE, 5), online.delete_message_everyone(PRIVATE, 5),
                 online.set_pinned(PRIVATE), online.set_muted(PRIVATE), online.mark_read(PRIVATE)):
        with pytest.raises(ValueError, match="unknown chat"):
            run(call)
    assert actions == [] and online.websocket.sent == []


@pytest.mark.parametrize("author,events", [(200, ["message", "delete"]), (100, ["sent"])])
def test_unsent_by_someone_or_from_the_phone(online, author, events):
    recall = body(ctype=50021, server_id=9, ext={"s:recall_uid": str(author), "s:server_message_id": str(SERVER_ID)})
    receive(online, push(body({"text": "secret"}, sender=author)), push(recall))
    assert sorted(e for e, _ in online.events) == sorted(events)
    assert online.get_message(str(SERVER_ID))["kind"] == "recalled"
    if author == 200:
        assert dict(online.events)["delete"]["message"]["text"] == "secret"


def test_requests_are_left_untouched(online):
    receive(online, push(body({"text": "hi"})))
    online._convs[PRIVATE]["is_request"] = True
    msg = online.get_message(str(SERVER_ID))
    for call in (online.send_reaction(msg=msg), online.send_typing(PRIVATE), online.mark_read(PRIVATE)):
        with pytest.raises(ValueError, match="request"):
            run(call)
    assert online.websocket.sent == [] and run(online.accept_request(PRIVATE))
    run(online.send_typing(PRIVATE))
    assert len(online.websocket.sent) == 1


def test_seen(online, monkeypatch):
    monkeypatch.setattr(im, "read_index", lambda *a: INDEX - 1)
    receive(online, push(body({"text": "hey"}, sender=100)))
    msg = online.get_message(str(SERVER_ID))
    assert run(online.is_seen(msg)) is False
    receive(online, frame(501, f_str(1, PRIVATE) + f_varint(3, INDEX) + f_varint(5, 200)))
    assert run(online.is_seen(msg)) is True


def streak(days, lit_until, deadline, time=0, conv=PRIVATE):
    value = f_varint(3, days) + f_varint(11, int(lit_until)) + f_varint(12, int(deadline)) + f_str(101, conv)
    return pb.f_bytes(20, pb.f_bytes(200, f_varint(1, 3) + pb.f_bytes(2, value)))


def test_live_streak_and_expiry_alerts(online):
    import time
    now, got = time.time(), []

    async def on_streak(b, s):
        got.append((s["days"], s["status"]))

    async def on_streak_expiring(b, s):
        got.append(("expiring", s["days"]))
    online._plugins = {"p": types.SimpleNamespace(on_streak=on_streak, on_streak_expiring=on_streak_expiring)}

    async def go():
        online._handle_frame(push(body(ctype=100001, tail=streak(12, now - 60, now + 7200))))
        await settle(online)
        for _ in range(2):
            loop = asyncio.create_task(online._streak_loop())
            await asyncio.sleep(0.1)
            loop.cancel()
        await settle(online)
        return await online.get_streaks()
    s, = run(go())
    assert got == [(12, "at_risk"), ("expiring", 12)]
    assert s["conv_id"] == PRIVATE and 7100 < s["seconds_left"] <= 7200
    assert [e for e, _ in online.events] == ["streak", "streak_expiring"]


@pytest.mark.parametrize("days,lit,deadline,expected", [
    (12, 3600, 90000, "today is done"), (12, -60, 7260, "nobody has kept it today"), (0, 0, 0, "no streak"),
])
def test_streak_command(online, days, lit, deadline, expected):
    import time
    now = time.time()
    online._plugins = {"streak": load("streak")}
    receive(online, push(body(ctype=100001, tail=streak(days, now + lit, now + deadline))),
            push(body({"text": "/streak"})))
    assert expected in json.loads(online.websocket.sent[-1].msg(8, 100).str(4))["text"]


def group_notice(code, subject=200, target=None, **extra):
    obj = {"aweType": code, "subject_users": [{"uid": str(subject), "nickname": "Ann"}], **extra}
    if target:
        obj["object_users"] = [{"uid": str(target), "nickname": "Bob"}]
    return push(body(obj, conv=GROUP, sender=subject, ctype=1031))


@pytest.mark.parametrize("subject", [200, 100])
def test_group_event_hook(online, subject):
    got, texts = [], []

    async def on_group_event(b, e):
        got.append((e["type"], e["conv_id"], e["about_me"]))

    async def on_message(b, m):
        texts.append(m["text"])
    online._plugins = {"p": types.SimpleNamespace(on_group_event=on_group_event, on_message=on_message)}
    receive(online, group_notice(103105, subject, 300))
    assert got == [("added", GROUP, False)]
    assert texts == (["Ann added Bob to the group"] if subject == 200 else [])


def test_group_details_follow_the_events(online, monkeypatch):
    loop_calls = []
    monkeypatch.setattr(online, "_refresh_later", loop_calls.append)
    receive(online, group_notice(103106, group_name="New name"))
    assert run(online.get_group_name(GROUP)) == "New name" and loop_calls == [GROUP]
    receive(online, group_notice(103102, target=100))
    assert loop_calls == [GROUP]


def test_added_in_an_unknown_language(online, monkeypatch):
    monkeypatch.setattr(online, "_refresh_later", lambda conv_id: None)
    online._convs[GROUP]["members"] = [{"uid": "100", "role": "member"}, {"uid": "200", "role": "owner"}]
    link = "aweme://user/profile/%d?x"
    notice = {"tips": "{{1}} が {{2}} を追加しました", "template": [
        {"key": "1", "name": "Ann", "link": link % 200}, {"key": "2", "name": "Bob", "link": link % 300}]}
    receive(online, push(body(notice, conv=GROUP, ctype=1)))
    assert dict(online.events)["group_event"]["type"] == "added"


def test_settings_changed_elsewhere(online, monkeypatch):
    refreshed = []
    monkeypatch.setattr(online, "_refresh_later", refreshed.append)
    receive(online, push(body({"text": "hi"}), badge=9))
    assert online._convs[PRIVATE]["unread"] == 1
    command = {"conversation_id": PRIVATE, "command_type": 1, "read_badge_count_v2": 9}
    receive(online, push(body(command, sender=100, ctype=50001)))
    assert online._convs[PRIVATE]["unread"] == 0 and refreshed == []
    receive(online, push(body({**command, "command_type": 4}, sender=100, ctype=50001)))
    assert refreshed == [PRIVATE] and [e for e, _ in online.events] == ["message"]


def test_silent_changes_become_group_events(online, monkeypatch):
    monkeypatch.setattr(online, "_refresh_later", lambda conv_id: None)
    online._convs[GROUP]["members"] = [{"uid": "100", "role": "admin"}, {"uid": "200", "role": "owner"}]

    def sync(command, **ext):
        return push(body({"command_type": command, "conversation_id": GROUP}, conv=GROUP, ctype=50001,
                         ext={k.replace("_", ":", 1): v for k, v in ext.items()}))
    receive(online, sync(7, s_sync_update_mbr_info_list='[{"MemberId":100,"Privilege":0}]'),
            sync(6, s_sync_update_core_ext='{"a:audit_switch":"0"}'),
            sync(7, s_sync_update_mbr_info_list='[{"MemberId":100,"Privilege":1},{"MemberId":200,"Privilege":0}]'))
    events = [d for e, d in online.events if e == "group_event"]
    assert [(e["type"], e["about_me"]) for e in events] == [("demoted", True), ("settings", False)]
    assert events[0]["text"] == "N no longer an admin" and events[1]["changes"] == {"join_approval": False}
    assert {m["uid"]: m["role"] for m in online._convs[GROUP]["members"]} == {"100": "owner", "200": "member"}


def test_bot_out_of_the_group_and_join_requests(online, monkeypatch):
    refreshed = []
    monkeypatch.setattr(online, "_refresh_later", refreshed.append)
    receive(online, push(body({"command_type": 7, "conversation_id": GROUP, "removed_participant": [100]}, conv=GROUP, ctype=50001)),
            push(body({"apply_id": 7, "apply_status": 1, "user_id": 300}, conv=GROUP, ctype=90001)),
            *[push(body({"poll_id": 5}, conv=GROUP, ctype=50023))] * 2)
    events = [(e, d.get("type"), d.get("text"), d.get("about_me")) for e, d in online.events]
    assert events == [("poll_vote", None, None, None), ("group_event", "removed", "N is no longer in the group", True),
                      ("group_event", "join_request", "N asked to join the group", False)] and refreshed == []


@pytest.mark.parametrize("conv", [PRIVATE, GROUP])
def test_pinned_message(online, conv):
    receive(online, push(body({"text": "keep this"}, conv=conv)))
    notice = {"tips": "{{s_nickname}} ha anclado un mensaje.", "target_message_id": SERVER_ID, "template": [{
        "key": "s_nickname", "name": "Ann", "link": "aweme://user/profile/200?x",
        "extra": {"starling_key": "dm_pin_inline_nickPinnedMessage"}}]}
    receive(online, *[push(body(notice, conv=conv, sender=1, ctype=1, ext=ext))
                      for ext in ({"s:invisible": "200,100"}, {"s:visible": "100"})])
    (name, event), = [e for e in online.events if e[0] != "message"]
    assert (name, event["sender_id"], event["server_id"], event["message"]["text"]) == ("pin", "200", str(SERVER_ID), "keep this")


def answer(cmd, inner, status=0, reason="OK"):
    def reply(req):
        payload = f_varint(1, cmd) + f_varint(2, req.int(2)) + f_varint(3, status) + f_str(4, reason) + pb.f_bytes(6, pb.f_bytes(cmd, inner))
        return f_varint(1, 1) + pb.f_bytes(8, payload)
    return reply


def test_edit_group(online):
    online.websocket.reply = answer(902, f_varint(2, 0))
    run(online.edit_group(GROUP, name="New", description=""))
    sent = online.websocket.sent[-1].msg(8, 902)
    assert (sent.str(1), sent.int(2), sent.int(3), sent.str(4), sent.int(8), sent.str(5), sent.int(9)) == (GROUP, SHORT, 2, "New", 1, "", 1)
    assert not online._requests
    with pytest.raises(ValueError):
        run(online.edit_group(GROUP))
    with pytest.raises(ValueError, match="not a group"):
        run(online.edit_group(PRIVATE, name="x"))


def test_edit_group_refused(online):
    online.websocket.reply = answer(902, f_varint(4, 2) + f_str(5, json.dumps({"status_msg": "not an admin"})))
    with pytest.raises(im.ImError, match="not an admin"):
        run(online.edit_group(GROUP, name="New"))
    for status, reason, shown in ((200001, "200001", "200001"), (11, "USER_FORBIDDEN : permission deny", "permission deny")):
        online.websocket.reply = answer(902, b"", status, reason)
        with pytest.raises(im.ImError, match=shown):
            run(online.edit_group(GROUP, name="New"))


def test_join_requests(online):
    waiting = pb.f_bytes(1, f_varint(1, 300) + f_varint(4, 1) + f_varint(5, 7) + f_varint(10, 200))
    done = pb.f_bytes(1, f_varint(1, 400) + f_varint(4, 2) + f_varint(5, 8))
    online.websocket.reply = answer(2027, waiting + done)
    r, = run(online.get_join_requests(GROUP))
    assert (r["uid"], r["request_id"], r["invited_by"]) == ("300", "7", "200")


def test_members_roles_and_leaving(online):
    ws = online.websocket
    ws.reply = answer(650, f_varint(1, 300) + f_varint(2, 400) + f_varint(3, 0))
    assert run(online.add_members(GROUP, ["300", "400"])) == ["400"]
    assert ws.sent[-1].msg(8, 650).ints(4) == [300, 400]
    ws.reply = answer(651, f_varint(2, 0))
    assert run(online.remove_members(GROUP, [300])) == [] and ws.sent[-1].msg(8, 651).ints(4) == [300]
    ws.reply = answer(655, f_varint(2, 0))
    for admin, role in ((True, 2), (False, 0)):
        run(online.set_admin(GROUP, "300", admin))
        sent = ws.sent[-1].msg(8, 655)
        assert (sent.int(4), sent.int(5, 9)) == (300, role)
    ws.reply = answer(655, f_varint(2, 0))
    run(online.transfer_group(GROUP, "300"))
    assert ws.sent[-1].msg(8, 655).int(5) == 1
    run(online.set_group_nickname(GROUP, "Botty"))
    sent = ws.sent[-1].msg(8, 655)
    assert (sent.int(4), sent.str(6), sent.int(7), sent.int(5, 9)) == (100, "Botty", 1, 9)
    ws.reply = answer(652, b"")
    run(online.leave_group(GROUP))
    assert ws.sent[-1].msg(8, 652).str(1) == GROUP
    ws.reply = answer(2025, f_varint(2, 0))
    run(online.answer_join_request("77", approve=False))
    assert [ws.sent[-1].msg(8, 2025).int(n) for n in (1, 2)] == [77, 3]
    with pytest.raises(ValueError):
        run(online.add_members(GROUP, []))


def test_open_and_delete_private_chats(online):
    other = "0:1:100:300"
    online.websocket.reply = answer(609, pb.f_bytes(1, f_str(1, other) + f_varint(2, 77) + f_varint(3, 1)))
    assert run(online.get_chat_with("300")) == other and online._convs[other]["short_id"] == 77
    created = online.websocket.sent[-1].msg(8, 609)
    assert created.int(1) == 1 and created.ints(2) == [100, 300]
    assert run(online.get_chat_with(300)) == other and len(online.websocket.sent) == 1

    receive(online, push(body({"text": "bye"})))
    online.websocket.reply = answer(603, b"")
    run(online.delete_conversation(PRIVATE))
    sent = online.websocket.sent[-1].msg(8, 603)
    assert (sent.str(1), sent.int(4)) == (PRIVATE, INDEX) and online.get_messages(PRIVATE) == [] and PRIVATE not in online._convs


def test_create_group(online):
    new = "7000000000000000009"
    replies = {609: answer(609, pb.f_bytes(1, f_str(1, new) + f_varint(2, int(new)) + f_varint(3, 2))), 902: answer(902, f_varint(2, 0))}
    online.websocket.reply = lambda req: replies[req.int(1)](req)
    assert run(online.create_group(["200", "100"], "Team")) == new
    created, renamed = online.websocket.sent
    assert created.msg(8, 609).ints(2) == [100, 200] and renamed.msg(8, 902).str(4) == "Team"
    with pytest.raises(ValueError):
        run(online.create_group([]))


def test_group_info_and_members(online, monkeypatch):
    fresh = {"conv_id": GROUP, "name": "Team", "short_id": SHORT, "inbox": 1, "peer_uid": "", "badge": 3, "last_index": 0,
             "last_time": 0, "last_message": None, "is_request": False,
             "members": [{"uid": "300", "role": "member"}, {"uid": "100", "role": "admin"}, {"uid": "200", "role": "owner"}]}
    monkeypatch.setattr(im, "fetch_conversation", lambda *a: dict(fresh))
    monkeypatch.setattr(api, "get_user_profiles", lambda uids, ck: [{"user_id_str": u, "unique_id": "n" + u, "nick_name": "N"} for u in uids])
    g = run(online.get_group(GROUP))
    assert [(m["username"], m["role"], m["me"]) for m in g["members"]] == \
        [("n200", "owner", False), ("n100", "admin", True), ("n300", "member", False)]
    assert online._convs[GROUP]["name"] == "Team"
    with pytest.raises(ValueError, match="not a group"):
        run(online.get_group(PRIVATE))
    monkeypatch.setattr(im, "fetch_conversation", lambda *a: None)
    with pytest.raises(im.http.TikTokError, match="not available"):
        run(online.get_group(GROUP))


def test_who_is_typing_in_a_group(online):
    def typing(uid, state=3):
        return frame(510, f_varint(1, uid) + f_str(2, GROUP) + f_varint(4, 2) + f_varint(5, state))

    async def go():
        for f in (typing(200), typing(200), typing(300)):
            online._handle_frame(f)
        both = online.who_is_typing(GROUP)
        online._handle_frame(typing(300, 4))
        online._handle_frame(push(body({"text": "done"}, conv=GROUP)))
        await settle(online)
        return both
    assert run(go()) == ["200", "300"] and online.who_is_typing(GROUP) == []
    changes = [(d["sender_id"], d["typing"]) for e, d in online.events if e == "typing"]
    assert changes == [("200", True), ("300", True), ("300", False), ("200", False)]


PNG = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (640).to_bytes(4, "big") + (480).to_bytes(4, "big")


def test_send_photo(online, monkeypatch, tmp_path):
    upload, stored, calls = mod("core.upload"), {}, []

    def request(method, url, headers=None, data=None, cookies=None, timeout=15):
        assert not cookies
        calls.append(url)
        if "ApplyImageUpload" in url:
            assert "Credential=AK/" in headers["Authorization"] and headers["x-amz-security-token"] == "ST"
            result = {"UploadAddress": {"StoreInfos": [{"StoreUri": "space/file", "Auth": "auth"}],
                                        "UploadHosts": ["up.tiktok.com"], "SessionKey": "sk"}}
        elif "/upload/v1/space/file" in url:
            stored["file"] = data
            return 200, {}, b'{"code": 2000}'
        else:
            assert json.loads(data) == {"SessionKey": "sk"}
            result = {"Results": []}
        return 200, {}, json.dumps({"Result": result}).encode()
    monkeypatch.setattr(upload.http, "request", request)
    config = f_varint(1, 1) + f_str(2, "space") + f_str(3, "imagex.tiktok.com") + f_str(6, "AK") + f_str(7, "ST") + f_str(8, "SK")
    monkeypatch.setattr(im, "im_post", lambda *a, **k: pb.parse(pb.f_bytes(1, config)))
    path = tmp_path / "a.png"
    path.write_bytes(PNG)
    assert run(online.send_photo(PRIVATE, str(path)))[0] == SERVER_ID and len(calls) == 3
    sent = online.websocket.sent[-1].msg(8, 100)
    media, card = sent.msg(17), sent.msg(13, 4)
    assert (sent.int(6), sent.str(4), media.str(2), media.msg(10).int(1), card.msg(1, 5).int(2)) == (1802, "", "space/file", 640, 480)
    assert mod("core.media").decrypt(media.str(3), stored["file"]) == PNG == PNG


def test_send_video_file(online, monkeypatch):
    upload, meta = mod("core.upload"), {"FileType": "video", "Width": 480, "Height": 640, "Duration": 4.024, "Codec": "h264"}

    def request(method, url, headers=None, data=None, cookies=None, timeout=15):
        if "ApplyUploadInner" in url:
            assert "/vod/aws4_request" in headers["Authorization"] and f"FileSize={len(b'movie')}" in url
            node = {"UploadHost": "up.tiktok.com", "SessionKey": "sk", "StoreInfos": [{"StoreUri": "s/f", "Auth": "a"}]}
            result = {"InnerUploadAddress": {"UploadNodes": [node]}}
        elif "/upload/v1/" in url:
            return 200, {}, b'{"code":2000}'
        else:
            assert json.loads(data)["Functions"][0]["name"] == "Snapshot"
            result = {"Results": [{"Vid": "v1", "PosterUri": "cover", "VideoMeta": meta}]}
        return 200, {}, json.dumps({"Result": result}).encode()
    monkeypatch.setattr(upload.http, "request", request)
    config = f_varint(1, 2) + f_str(2, "space") + f_str(3, "vod.tiktok.com") + f_str(6, "AK") + f_str(7, "ST") + f_str(8, "SK")
    monkeypatch.setattr(im, "im_post", lambda *a, **k: pb.parse(pb.f_bytes(1, config)))
    assert run(online.send_video_file(PRIVATE, b"movie"))[0] == SERVER_ID
    sent = online.websocket.sent[-1].msg(8, 100)
    assert (sent.int(6), sent.str(14), sent.msg(17).str(2), sent.msg(17, 10).int(3)) == (1803, "private_video", "v1", 4024)
    assert sent.msg(13, 5, 1, 3).str(1) == "cover"
    meta["FileType"] = "audio"
    with pytest.raises(ValueError, match="as a video"):
        run(online.send_video_file(PRIVATE, b"movie"))


def test_send_gif_and_music(online, monkeypatch):
    run(online.send_gif(PRIVATE, "https://media.tenor.com/a/b.webp"))
    sent = online.websocket.sent[-1].msg(8, 100)
    content = json.loads(sent.str(4))
    assert (sent.int(6), content["aweType"], content["image_type"], content["url"]["url_list"]) == \
        (5, 502, "webp", ["https://media.tenor.com/a/b.webp"])
    with pytest.raises(ValueError):
        run(online.send_gif(PRIVATE, "file:///c:/x.gif"))
    monkeypatch.setattr(api, "get_music_detail", lambda *a: {"musicInfo": {"music": {"id": "5", "title": "T"}}})
    run(online.send_music(PRIVATE, "5"))
    sent = online.websocket.sent[-1].msg(8, 100)
    assert sent.int(6) == 22 and json.loads(sent.str(4))["music_id"] == "5"
    monkeypatch.setattr(api, "get_music_detail", lambda *a: {})
    with pytest.raises(client_mod.SendError):
        run(online.send_music(PRIVATE, "6"))


def test_send_card(online):
    run(online.send_card(PRIVATE, "enjoy", title="Ann", signature="Botty"))
    sent = online.websocket.sent[-1].msg(8, 100)
    assert (sent.int(6), sent.str(14)) == (1814, "greeting_card")
    assert [sent.msg(13, 15, 2).str(n) for n in (1, 2, 3)] == ["enjoy", "Ann", "Botty"]
    with pytest.raises(ValueError):
        run(online.send_card(PRIVATE, ""))


def test_calls_reach_their_hook(online):
    seen = []

    def hook(name):
        async def fn(b, m):
            seen.append((name, m["own"], m["call_status"]))
        return fn
    online._plugins = {"p": types.SimpleNamespace(on_call=hook("call"), on_message=hook("message"))}
    call = pb.f_bytes(20, pb.f_bytes(23, f_varint(2, 11)))
    receive(online, push(body(ctype=1823, tail=call, server_id=1)), push(body(ctype=1823, sender=100, tail=call, server_id=2)))
    assert sorted(seen) == [("call", False, "missed"), ("call", True, "cancelled"), ("message", False, "missed")]
    assert [e for e, _ in online.events].count("call") == 2


def test_whispers(online):
    def audience():
        sent = online.websocket.sent[-1].msg(8, 100)
        return sent.ints(15), sent.ints(16)
    run(online.send_message(GROUP, "hi", visible_to=[200, "200"]))
    assert audience() == ([200, 100], [])
    run(online.send_card(GROUP, "hi", hidden_from=["200"]))
    assert audience() == ([], [200])
    run(online.send_message(GROUP, "hi"))
    assert audience() == ([], [])
    count = len(online.websocket.sent)
    for conv, who in ((PRIVATE, {"visible_to": ["200"]}), (GROUP, {"visible_to": []}), (GROUP, {"hidden_from": []}),
                      (GROUP, {"visible_to": ["1"], "hidden_from": ["2"]}), (GROUP, {"visible_to": ["ann"]})):
        with pytest.raises(ValueError):
            run(online.send_message(conv, "secret", **who))
    with pytest.raises(TypeError):
        run(online.send_message(GROUP, "secret", visible_too=["200"]))
    assert len(online.websocket.sent) == count


def test_whisper_to_the_sender(online):
    def last():
        sent = online.websocket.sent[-1].msg(8, 100)
        return sent.str(1), sent.ints(15)
    msg = {"conv_id": GROUP, "sender_id": "200", "server_id": "5"}
    run(online.send_message(text="psst", msg=msg, whisper=True))
    assert last() == (GROUP, [200, 100])
    run(online.send_message(text="hi", msg={**msg, "conv_id": PRIVATE}, whisper=True))
    assert last() == (PRIVATE, [])
    with pytest.raises(ValueError):
        run(online.send_message(GROUP, "psst", whisper=True))


@pytest.mark.parametrize("name", ["menu", "info", "streak"])
def test_commands_answer_in_a_whisper(online, name):
    online._plugins = {name: load(name)}
    receive(online, push(body({"text": f"/{name}"}, conv=GROUP)))
    assert online.websocket.sent[-1].msg(8, 100).ints(15) == [200, 100]


def test_join_approval_and_missing_members(online, monkeypatch, capsys):
    asked = []

    async def request(cmd, conv, inner, timeout=10):
        asked.append((cmd, [pb.parse(inner).int(i) for i in (1, 2, 3)]))
        return pb.Message()
    online._ws_request = request
    run(online.set_join_approval(GROUP, True))
    run(online.set_join_approval(GROUP, False))
    assert asked == [(2023, [SHORT, 2, 1]), (2023, [SHORT, 2, 0])]
    monkeypatch.setattr(im, "parse_conversation", lambda *a: {
        "conv_id": GROUP, "last_index": 0, "badge": 0, "members": [{"uid": "100"}, {"uid": "200"}]})
    run(online.create_group(["200", "300"]))
    assert "couldn't add" in capsys.readouterr().out


def test_sticker_again(online):
    card = pb.f_bytes(20, pb.f_bytes(7, pb.f_bytes(1, f_str(1, "uri") + f_str(2, "https://a.ibyteimg.com/x")) + f_varint(15, 3)))
    receive(online, push(body(ctype=1805, tail=card + f_str(21, "video_sticker"))))
    msg = online.get_message(str(SERVER_ID))
    for sticker in (msg, msg["sticker_card"]):
        run(online.send_sticker(PRIVATE, sticker))
        sent = online.websocket.sent[-1].msg(8, 100)
        assert (sent.int(6), sent.str(14), sent.msg(13, 7, 1).str(1), sent.msg(13, 7).int(15)) == (1805, "video_sticker", "uri", 0)
    for bad in ({"sticker_card": ""}, "hello"):
        with pytest.raises(ValueError):
            run(online.send_sticker(PRIVATE, bad))


def test_group_invitation(online):
    async def link(url):
        return {"conv_id": GROUP, "invite_id": "abc", "name": "Old name"}

    async def group(conv_id):
        return {"name": "Team", "avatar": "https://a", "member_count": 3}
    online.read_group_link, online.get_conversation = link, group
    run(online.send_group_invite(PRIVATE, "https://tiktok.me/group/x/"))
    sent = online.websocket.sent[-1].msg(8, 100)
    invite = mod("core.messages").parse_message(body(json.loads(sent.str(4)), ctype=1033))["group_invite"]
    assert sent.int(6) == 1033 and invite == {
        "invite_id": "abc", "conv_id": GROUP, "name": "Team", "member_count": 3, "avatar": "https://a", "inviter": "N"}


def test_readers(online, monkeypatch):
    monkeypatch.setattr(im, "read_indexes", lambda *a: {"100": 99, "200": 50, "300": 9, "400": 60})
    msg = {"conv_id": GROUP, "msg_id": "50", "sender_id": "100"}
    assert run(online.get_readers(msg)) == ["200", "400"]
    with pytest.raises(ValueError):
        run(online.get_readers({**msg, "msg_id": 0}))


def test_message_delivered_twice(online):
    receive(online, push(body({"text": "hi"})), push(body({"text": "hi"})), push(body({"text": "other"}, server_id=9)))
    assert [d["text"] for e, d in online.events if e == "message"] == ["hi", "other"]


def test_hidden_by_tiktok(online):
    online.websocket.reply = lambda req: frame(100, f_varint(1, SERVER_ID) + f_varint(3, 4) + f_str(4, req.msg(8, 100).str(8)))
    with pytest.raises(client_mod.SendError, match="only the bot"):
        run(online.send_message(PRIVATE, "hi"))


def test_subtitles_and_blocks(online, monkeypatch):
    monkeypatch.setattr(api, "get_subtitles", lambda *a: [
        {"language": "eng-US", "url": "mt", "translated": True}, {"language": "spa-ES", "url": "es", "translated": False},
        {"language": "eng-US", "url": "asr", "translated": False}])
    files = {"es": "hola", "asr": "hi &amp; bye", "mt": "bad"}
    monkeypatch.setattr(mod("core.http"), "download", lambda url, *a: (
        200, {}, f"WEBVTT\n\n1\n00:00:00.000 --> 00:00:01.000\n<b>{files[url]}</b>\n{files[url]}\n".encode()))
    assert [run(online.get_subtitles("5", lang)) for lang in ("", "eng", "fra")] == ["hola", "hi & bye", None]
    monkeypatch.setattr(api, "get_user_profiles", lambda ids, ck: [{"block_info": {"blocked_by": ids == ["7"]}}])
    assert run(online.blocked_me(7)) is True and run(online.blocked_me("8")) is False


def test_opened_cards(online):
    seen = []

    async def on_card_opened(b, event):
        seen.append((event["server_id"], event["sender_id"], (event["message"] or {}).get("greeting_card_text")))
    online._plugins = {"p": types.SimpleNamespace(on_card_opened=on_card_opened)}

    def card(server_id, conv, **ext):
        return push(body(ctype=1814, conv=conv, sender=100, server_id=server_id, ext=ext,
                         tail=pb.f_bytes(20, pb.f_bytes(15, pb.f_bytes(2, f_str(1, "hi"))))))

    def notice(server_id, target, conv, sender=100, **ext):
        return push(body({"tips": "opened", "target_message_id": target}, ctype=1, conv=conv, sender=sender, server_id=server_id,
                         ext={"s:visible": "100", **ext}, tail=f_str(21, "greeting_card_inline")))
    receive(online, card(1, PRIVATE), card(2, GROUP), card(3, GROUP, **{"s:visible": "300,100"}),
            notice(11, "1", PRIVATE), notice(11, "1", PRIVATE), notice(12, "2", GROUP), notice(13, "3", GROUP),
            notice(14, "2", GROUP, sender=200), notice(15, "2", GROUP, **{"s:visible": "300"}))
    assert sorted(seen) == [("1", "200", "hi"), ("2", "", "hi"), ("3", "300", "hi")]
    assert [e for e, _ in online.events].count("card_opened") == 3


def test_last_seen(online):
    assert online.last_seen("200") is None
    receive(online, push(body({"text": "hi"}, server_id=1)))
    first = online.last_seen("200")
    assert (first["conv_id"], first["action"]) == (PRIVATE, "message")
    receive(online, frame(501, f_str(1, GROUP) + f_varint(3, 9) + f_varint(5, 200)),
            frame(501, f_str(1, GROUP) + f_varint(3, 9) + f_varint(5, 100)))
    read = online.last_seen(200)
    assert (read["conv_id"], read["action"]) == (GROUP, "read") and read["time"] > first["time"]
    receive(online, push(body({"text": "old"}, server_id=2)))
    assert online.last_seen("200") == read
    assert online.last_seen("100") is None


def test_last_seen_from_saved_messages(online):
    def stored(sender, kind, ts):
        msg = mod("core.messages").parse_message(body({"text": "hi"}, sender=sender, server_id=ts), "100")
        online._store_msg({**msg, "kind": kind, "time": ts})
    stored(300, "text", 5)
    stored(300, "group_event", 9)
    stored(100, "text", 7)
    assert online.last_seen("100") is None
    assert online.last_seen("300") == {"user_id": "300", "time": 5, "conv_id": PRIVATE, "action": "message"}


def test_ask_card(online):
    async def go():
        ask = asyncio.create_task(online.ask_card(GROUP, "name?", design="valentines", sender_id="200", timeout=1))
        while not online._waiting:
            await asyncio.sleep(0.01)
        assert online.websocket.sent[-1].msg(8, 100).msg(13, 15, 2).str(5) == "valentines"
        answer = pb.f_bytes(20, pb.f_bytes(15, pb.f_bytes(2, f_str(1, "Ann"))))
        for frame_ in (push(body({"text": "hello"}, conv=GROUP, server_id=1)), push(body(ctype=1814, conv=GROUP, sender=300, tail=answer, server_id=2)),
                       push(body(ctype=1814, conv=GROUP, tail=answer, server_id=3))):
            online._handle_frame(frame_)
        return await ask
    answer = run(go())
    assert (answer["server_id"], answer["greeting_card_text"]) == ("3", "Ann")


def test_relay_message(online, monkeypatch):
    monkeypatch.setattr(api, "get_item_detail", lambda item_id, ck: {"itemInfo": {"itemStruct": {"id": item_id, "author": {"id": "9", "uniqueId": "ann"}}}})
    server_id, _ = run(online.relay_message(GROUP, {"proto": {15: {2: "hi"}}}, visible_to=["200"]))
    sent = online.websocket.sent[-1].msg(8, 100)
    assert server_id == SERVER_ID and (sent.int(6), sent.str(14), sent.msg(13, 15, 2).str(1)) == (1814, "greeting_card", "hi")
    assert sent.ints(15) == [200, 100] and sent.int(3) == SHORT

    for content in ({"type": 800, "content": {"itemId": "71"}}, {"video": "71"}):
        run(online.relay_message(GROUP, content))
        content = json.loads(online.websocket.sent[-1].msg(8, 100).str(4))
        assert (content["itemId"], content["uid"], content["content_name"]) == ("71", "9", "ann")

    msg = mod("core.messages").parse_message(body({"text": "question"}), "100")
    assert run(online.generate_message({"text": "answer", "quote": msg}))["reference"][1] == SERVER_ID


def test_relay_message_without_checks(online):
    run(online.relay_message(GROUP, {"type": 2000, "proto": {"1": "a"}}, check=False))
    sent = online.websocket.sent[-1].msg(8, 100)
    assert (sent.int(6), sent.str(14), sent.msg(13).str(1)) == (2000, "", "a")
    count = len(online.websocket.sent)
    for bad in ({"proto": {1: "a"}}, {"type": 7, "proto": {1: 1.5}}):
        with pytest.raises(ValueError):
            run(online.relay_message(GROUP, bad, check=False))
    assert len(online.websocket.sent) == count


def test_bubble(online):
    run(online.send_message(GROUP, "hi", bubble="mexico", visible_to=["200"]))
    sent = online.websocket.sent[-1].msg(8, 100)
    assert sent.msg(19, 7).int(1) == 7633319497956332033 and sent.ints(15) == [200, 100]
    run(online.relay_message(GROUP, "hi", bubble=5))
    assert online.websocket.sent[-1].msg(8, 100).msg(19, 7).int(1) == 5
    count = len(online.websocket.sent)
    with pytest.raises(ValueError, match="unknown bubble"):
        run(online.send_message(GROUP, "hi", bubble="nope"))
    assert len(online.websocket.sent) == count and online.get_bubbles()[0]["id"]


def test_comment_pet_and_banner(online, monkeypatch):
    def last():
        return online.websocket.sent[-1].msg(8, 100)
    run(online.send_comment(GROUP, 71, 72))
    assert last().int(6) == 40 and json.loads(last().str(4)) == {"aweme_id": "71", "comment_id": "72"}
    run(online.send_pet_invite(GROUP))
    assert last().int(6) == 2000 and last().str(14) == last().msg(13, 101, 1).str(1) == "streak_group_pet_egg_invitation"

    cover = "https://p16.tiktokcdn.com/tos-x-p-0068/%s~tplv-origin.image?x=1"
    monkeypatch.setattr(api, "get_item_detail", lambda item_id, ck: {"itemInfo": {"itemStruct": {"id": item_id, "video": {"cover": cover % "a"}}}})
    monkeypatch.setattr(api, "get_profile", lambda name, ck: {"user": {"avatarLarger": cover % name}})
    run(online.send_banner(GROUP, "Menu", "type /menu", ["71", "@ann", cover % "c"], "55"))
    card = last().msg(13, 2)
    assert (last().int(6), last().str(14), card.msg(1, 2).str(1), card.msg(1, 3).str(1)) == (1801, "collection", "Menu", "type /menu")
    assert [pb.parse(p).msg(3).str(1) for p in card.all(2)] == ["tos-x-p-0068/a", "tos-x-p-0068/ann", "tos-x-p-0068/c"]
    assert "collection_id=55&" in card.msg(3).str(1) and card.msg(200, 1).kv(2)["title_args"] == '["Menu"]'
    run(online.send_banner(GROUP, "Menu"))
    assert not last().msg(13, 2).all(2)
    for args in ((" ",), ("a", "", ["71"]), ("a", "", "abc"), ("a", "", ["1", "2", "https://a.b/c.png"]), ("a", "", None, "x")):
        with pytest.raises(ValueError):
            run(online.send_banner(GROUP, *args))


def test_background(online, monkeypatch):
    monkeypatch.setattr(mod("core.upload"), "upload_photo", lambda data, ck: {"uri": "tos/a", "key": "ab", "width": 720, "height": 1280, "size": 3})
    sent = []

    async def request(cmd, conv, inner, timeout=10):
        sent.append((cmd, pb.parse(inner)))
        return pb.parse(f_varint(2, answer))
    monkeypatch.setattr(online, "_ws_request", request)
    answer = 0
    run(online.set_background(GROUP, b"jpg"))
    run(online.set_background(GROUP, None))
    (cmd, put), (_, removed) = sent
    ext = pb.parse(put.msg(14, 1).bytes(2))
    assert cmd == im.CMD_GROUP_INFO and put.msg(14, 1).int(1) == 3 and ext.msg(1, 3, 2).str(2) == "tos/a"
    assert im.parse_background(ext)["set_by"] == "100"
    assert removed.msg(14, 1).int(1) == 3 and removed.msg(14, 1).bytes(2) == b""
    answer = 7
    with pytest.raises(im.ImError):
        run(online.set_background(GROUP, None))


def test_send_poll(online):
    run(online.send_poll(GROUP, "lunch?", ["pizza", "sushi"], multiple=True, hours=2))
    sent = online.websocket.sent[-1].msg(8, 100)
    poll = mod("core.messages").parse_message(body(ctype=1825, tail=pb.f_bytes(20, sent.bytes(13))))["poll"]
    assert (sent.int(6), sent.str(14), sent.msg(13, 25).int(5)) == (1825, "poll_card", 1)
    assert (poll["question"], [o["text"] for o in poll["options"]]) == ("lunch?", ["pizza", "sushi"])
    for bad in (("", ["a", "b"]), ("q", ["a"]), ("q", ["a", ""])):
        with pytest.raises(ValueError):
            run(online.send_poll(GROUP, *bad))


def test_pinned_messages(online, monkeypatch):
    receive(online, push(body({"text": "hi"})))
    asked = []

    async def request(cmd, conv, inner, timeout=10):
        asked.append((cmd, pb.parse(inner).int(1), pb.parse(inner).int(2)))
    online._ws_request = request
    msg = online.get_message(str(SERVER_ID))
    run(online.pin_message(msg=msg))
    run(online.unpin_message(PRIVATE, str(SERVER_ID)))
    assert asked == [(im.CMD_PIN, SHORT, SERVER_ID), (im.CMD_UNPIN, SHORT, SERVER_ID)]
    with pytest.raises(ValueError):
        run(online.pin_message(PRIVATE))
    monkeypatch.setattr(im, "fetch_pins", lambda short, ck, inbox: [body({"text": "hi"}), b"junk"])
    assert [m["text"] for m in run(online.get_pinned_messages(PRIVATE))] == ["hi"]


def account(uid):
    b = client_mod.LttkClient(managed=True)
    b._cookies, b._own_user_id = {"sessionid": "s" + uid, "multi_sids": uid + "%3As"}, uid
    return b


def test_each_account_has_its_own_cache(bot):
    one, two = account("100"), account("300")
    msg = mod("core.messages").parse_message(body({"text": "secret"}, sender=100), "100")
    one._store_msg(msg)
    assert two.get_messages() == [] and two.get_message(str(SERVER_ID)) is None
    two._store_msg({**msg, "own": False})
    two._forget("conv_id", PRIVATE)
    assert one.get_message(str(SERVER_ID))["own"] is True


def test_old_cache_goes_to_its_owner(tmp_path, monkeypatch):
    import sqlite3
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE messages (msg_id TEXT PRIMARY KEY, conv_id TEXT, sender_id TEXT, awe_type INTEGER, ts INTEGER, data TEXT)")
    db.execute("INSERT INTO messages VALUES ('5', '0:1:100:200', 's', 0, 1, '{}')")
    db.commit()
    db.close()
    monkeypatch.setattr(client_mod, "_DB_PATH", path)
    one, two = account("100"), account("300")
    one._claim_old_messages()
    two._claim_old_messages()
    assert one.get_messages() == [{}] and two.get_messages() == []


def test_locked_cache_doesnt_lose_messages(online):
    import sqlite3
    other = sqlite3.connect(client_mod._DB_PATH)
    other.execute("BEGIN EXCLUSIVE")
    receive(online, push(body({"text": "hi"})))
    other.rollback()
    other.close()
    assert [e for e, _ in online.events] == ["message"]


def test_own_id_is_known_without_network(bot, monkeypatch):
    def down(*a, **k):
        raise OSError("no network")
    monkeypatch.setattr(api, "session_expired", down)
    bot._own_user_id = ""
    assert run(bot._check_session()) and bot._own_user_id == "100"


def test_waits_while_the_own_id_is_unknown(bot, monkeypatch):
    answers = [OSError("no network"), ""]

    def expired(cookies):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def no_wait(seconds):
        waits.append(seconds)
    waits = []
    monkeypatch.setattr(api, "session_expired", expired)
    monkeypatch.setattr(api, "get_own_user_id", lambda ck: "77")
    monkeypatch.setattr(api, "get_user_profiles", lambda *a: [])
    monkeypatch.setattr(client_mod.asyncio, "sleep", no_wait)
    bot._own_user_id, bot._cookies = "", {"sessionid": "s"}
    assert run(bot._check_session()) and bot._own_user_id == "77" and waits == [5]


def test_accepting_is_retried(online, monkeypatch):
    calls = []

    async def accept(conv_id):
        calls.append(conv_id)
        return len(calls) > 1
    online.accept_request = accept
    receive(online, push(body({"text": "1"}, server_id=1)), push(body({"text": "2"}, server_id=2)))
    assert len(calls) == 1
    online._accept_retry[PRIVATE] = 0
    receive(online, push(body({"text": "3"}, server_id=3)))
    assert len(calls) == 2 and [d["text"] for e, d in online.events if e == "message"] == ["1", "2", "3"]


def test_accepting_by_hand(online, monkeypatch):
    monkeypatch.setattr(mod("config"), "AUTO_ACCEPT_REQUESTS", False)
    request = {"conv_id": PRIVATE, "short_id": SHORT, "inbox": im.INBOX_REQUESTS, "is_request": True, "last_index": 5, "badge": 1}
    monkeypatch.setattr(api, "get_conversations", lambda *a, requests=False, **k: [dict(request)] if requests else [])
    receive(online, push(body({"text": "hi"})))
    with pytest.raises(ValueError, match="request"):
        run(online.send_typing(PRIVATE))
    assert run(online.accept_request(PRIVATE))
    assert online._convs[PRIVATE]["inbox"] == im.INBOX_PRIVATE
    run(online.send_typing(PRIVATE))


def test_order_is_kept_while_accepting(online):
    async def accept(conv_id):
        await asyncio.sleep(0.05)
        online._accepted_strangers.add(conv_id)
        return True
    online.accept_request = accept
    receive(online, *(push(body({"text": str(i)}, server_id=i)) for i in (1, 2, 3)))
    assert [d["text"] for e, d in online.events if e == "message"] == ["1", "2", "3"]


def test_chats_are_loaded_once_at_the_start(online, monkeypatch):
    loads = []

    def inbox(*a, **k):
        loads.append(1)
        time.sleep(0.05)
        if len(loads) == 1:
            raise OSError("down")
        return [{"conv_id": PRIVATE, "short_id": SHORT, "inbox": 0, "last_index": 1, "badge": 0}]
    monkeypatch.setattr(api, "get_conversations", inbox)

    async def both():
        return await asyncio.gather(*(online._conv(PRIVATE, strict=True) for _ in range(2)), return_exceptions=True)

    async def go():
        assert all(isinstance(r, mod("core.http").TikTokError) for r in await both()) and len(loads) == 1
        assert [r["short_id"] for r in await both()] == [SHORT, SHORT] and len(loads) == 2
    run(go())


def test_refusal_goes_to_the_right_message(online):
    online.websocket.reply = None

    async def go():
        sends = [asyncio.create_task(online.send_message(PRIVATE, t, wait=1)) for t in ("a", "b")]
        while len(online.websocket.sent) < 2:
            await asyncio.sleep(0.01)
        seq = next(s.int(2) for s in online.websocket.sent if b'"b"' in s.msg(8, 100).bytes(4))
        payload = f_varint(1, 100) + f_varint(2, seq) + pb.f_bytes(6, pb.f_bytes(100, f_varint(5, 7) + f_str(6, "no")))
        online._handle_frame(pb.f_bytes(8, payload))
        return await asyncio.gather(*sends, return_exceptions=True)
    first, second = run(go())
    assert first[0] == 0 and isinstance(second, client_mod.SendError)


def test_lost_connection_while_sending(online):
    from websockets.exceptions import ConnectionClosedError

    class Closed:
        async def send(self, raw):
            raise ConnectionClosedError(None, None)
    online.websocket = Closed()
    with pytest.raises(client_mod.SendError):
        run(online.send_message(PRIVATE, "hi"))


def test_on_start_doesnt_pile_up(bot):
    alive, starts = set(), []

    async def on_start(b):
        starts.append(1)
        me = len(starts)
        while True:
            alive.add(me)
            await asyncio.sleep(0.01)

    async def drop():
        await asyncio.sleep(0.03)
        raise OSError("drop")

    async def forever():
        await asyncio.Event().wait()
    bot._plugins, bot._receiver = {"p": types.SimpleNamespace(on_start=on_start)}, drop
    for loop in ("_heartbeat", "_watch_plugins", "_stranger_loop", "_streak_loop", "_console"):
        setattr(bot, loop, forever)

    async def go():
        for _ in range(3):
            with pytest.raises(OSError):
                await bot._serve()
        await asyncio.sleep(0)
        alive.clear()
        await asyncio.sleep(0.05)
    run(go())
    assert len(starts) == 3 and not alive


def test_plugin_files_that_vanish_or_fail(bot, tmp_path, monkeypatch):
    for name, code in (("gone", ""), (".lock", ""), ("quits", "import sys\nsys.exit()"),
                       ("good", "from __future__ import annotations\nfrom dataclasses import dataclass\n@dataclass\nclass A:\n    x: int = 1\n")):
        (tmp_path / f"{name}.py").write_text(code)
    real = client_mod.os.path.getmtime

    def getmtime(path):
        if "gone" in path:
            raise FileNotFoundError(path)
        return real(path)
    monkeypatch.setattr(client_mod.os.path, "getmtime", getmtime)
    monkeypatch.setattr(bot, "_plugins_dir", lambda: str(tmp_path))
    bot._load_plugins()
    assert list(bot._plugins) == ["good"]
    monkeypatch.setattr(bot, "_plugins_dir", lambda: str(tmp_path / "nothing"))
    bot._load_plugins()


def test_expired_link_is_renewed(online, monkeypatch):
    http, asked = mod("core.http"), []

    def download(url, headers=None, cookies=None):
        asked.append(url)
        return (403, {}, b"") if url == "https://old" else (200, {}, b"video")

    async def fresh(msg):
        return {**msg, "video_url": "https://new"}
    monkeypatch.setattr(http, "download", download)
    online.fetch_message = fresh
    msg = {"awe_type": 1803, "server_id": "9", "video_url": "https://old"}
    assert run(online.download(msg)) == (b"video", "9.mp4") and asked == ["https://old", "https://new"]


def test_photo_posts_use_the_mirrors(online, monkeypatch):
    def download(url, headers=None, cookies=None):
        if url == "page":
            return 200, {"content-type": "text/html"}, b"<html>"
        return (403, {}, b"") if url == "bad" else (200, {}, b"GIF8")
    monkeypatch.setattr(mod("core.http"), "download", download)
    detail = {"itemInfo": {"itemStruct": {"imagePost": {"images": [{"imageURL": {"urlList": ["bad", "page", "ok"]}}]}}}}
    monkeypatch.setattr(api, "get_item_detail", lambda *a: detail)
    assert run(online.download_item("../5")) == (b"GIF8", ".._5.gif")
    sticker = {"awe_type": 1805, "sticker_url": "ok", "sticker_id": "a:b\n/c"}
    assert run(online.download(sticker))[1] == "a_b__c.awebp"


def test_wait_for_message(online):
    async def go():
        waits = [asyncio.create_task(online.wait_for_message(PRIVATE, sender_id=200, timeout=1)),
                 asyncio.create_task(online.wait_for_message(check=lambda m: m["text"] == "two", timeout=1)),
                 asyncio.create_task(online.wait_for_message(GROUP, timeout=0.2)),
                 asyncio.create_task(online.wait_for_message(check=lambda m: m["nothing"], timeout=1))]
        await asyncio.sleep(0)
        for i, text in enumerate(("one", "two"), 1):
            online._handle_frame(push(body({"text": text}, server_id=i)))
        online._handle_frame(push(body({"text": "mine"}, sender=100, server_id=3)))
        return await asyncio.gather(*waits, return_exceptions=True)
    first, second, nobody, broken = run(go())
    assert (first["text"], second["text"], nobody) == ("one", "two", None) and isinstance(broken, KeyError)
    assert online._waiting == []


def test_iter_history(online, monkeypatch):
    pages = {0: ([5, 4], 40, True), 40: ([3, 2], 20, True), 20: ([1], 20, True)}

    def history(conv, short, ck, inbox, count, cursor):
        ids, following, more = pages[cursor]
        return [body({"text": str(i)}, server_id=i) for i in ids], following, more
    monkeypatch.setattr(im, "fetch_history", history)
    online._convs[PRIVATE] = {"conv_id": PRIVATE, "short_id": SHORT, "inbox": 0, "last_index": 1, "badge": 0}

    async def read(limit):
        return [m["text"] async for m in online.iter_history(PRIVATE, limit)]
    assert run(read(0)) == ["5", "4", "3", "2", "1"] and run(read(3)) == ["5", "4", "3"]
    assert online.get_messages() == []


def test_unread_chats(online, monkeypatch):
    base = {"short_id": SHORT, "inbox": 0, "badge": 3, "is_request": False}
    monkeypatch.setattr(api, "get_conversations", lambda *a, **k: [
        {**base, "conv_id": PRIVATE, "unread": 2, "last_index": 9}, {**base, "conv_id": "0:1:100:300", "unread": 1, "last_index": 0},
        {**base, "conv_id": "0:1:100:400", "unread": 0, "last_index": 9}])
    assert [c["conv_id"] for c in run(online.get_unread())] == [PRIVATE, "0:1:100:300"]
    assert run(online.mark_all_read()) == 1 and len(online.websocket.sent) == 1


def test_is_admin(online):
    async def group(conv_id):
        return {"members": [{"uid": "1", "role": "owner"}, {"uid": "2", "role": "admin"}, {"uid": "100", "role": "member"}]}
    online.get_conversation = group
    assert [run(online.is_admin(GROUP, u)) for u in ("1", 2, "", "9")] == [True, True, False, False]
    with pytest.raises(ValueError):
        run(online.is_admin(PRIVATE, "1"))


def test_download_music(online, monkeypatch):
    monkeypatch.setattr(mod("core.http"), "download", lambda *a, **k: (200, {}, b"\0\0\0\x20ftypM4A "))
    monkeypatch.setattr(api, "get_music_detail", lambda *a: {"musicInfo": {"music": {"playUrl": "https://x"}}})
    assert run(online.download_music("5"))[1] == "5.m4a"
    monkeypatch.setattr(api, "get_music_detail", lambda *a: {})
    assert run(online.download_music("5")) is None


def test_download_background(online, monkeypatch):
    backgrounds = {GROUP: {"image_url": "https://bg", "image_key": "k"}, PRIVATE: None}
    monkeypatch.setattr(mod("core.media"), "fetch_image", lambda url, key, uid, ck: b"GIF8" if (url, key, uid) == ("https://bg", "k", "100") else b"")

    async def conversation(conv_id):
        return {"background": backgrounds[conv_id]}
    online.get_conversation = conversation
    assert run(online.download_background(GROUP)) == (b"GIF8", f"{GROUP}.gif")
    assert run(online.download_background(PRIVATE)) is None


def test_download_avatar(online, monkeypatch):
    http, asked = mod("core.http"), []

    def download(url, headers=None, cookies=None):
        asked.append(url)
        return 200, {}, b"GIF8"

    async def user(uid):
        return {"unique_id": "ann", "avatars": {"avatar_medium": {"url_list": ["https://small"]}}}

    async def big(username):
        return {"user": {"avatarLarger": "https://big"}}

    async def captcha(username):
        raise http.TikTokError("captcha")

    async def group(conv_id):
        return {"avatar": "https://group"}
    monkeypatch.setattr(http, "download", download)
    online.get_user, online.get_profile, online.get_conversation = user, big, group
    assert run(online.download_avatar(PRIVATE)) == (b"GIF8", "0_1_100_200.gif")
    online.get_profile = captcha
    assert run(online.download_avatar(user_id="200"))[1] == "200.gif"
    assert run(online.download_avatar(GROUP))[0] == b"GIF8"
    assert asked == ["https://big", "https://small", "https://group"]
    with pytest.raises(ValueError):
        run(online.download_avatar())

    async def none(uid):
        return None
    online.get_user = none
    assert run(online.download_avatar(PRIVATE)) is None


def test_private_chats_have_a_photo(monkeypatch):
    chat = {"conv_id": PRIVATE, "peer_uid": "200", "name": "", "avatar": "", "is_request": False, "pinned": False, "last_time": 0}
    monkeypatch.setattr(im, "fetch_inbox", lambda ck, inbox, *a: [dict(chat)] if inbox == 0 else [])
    monkeypatch.setattr(api, "get_user_profiles", lambda *a: [
        {"user_id_str": "200", "avatars": {"avatar_medium": None, "avatar_small": {"url_list": ["https://small"]}}}])
    assert api.get_conversations({"sessionid": "s"}, own_user_id="100")[0]["avatar"] == "https://small"


def test_group_that_cant_be_named(online, monkeypatch):
    async def request(cmd, conv, body, timeout=10):
        return pb.Message()

    async def edit(conv_id, **kw):
        raise im.ImError("name not allowed")
    online._ws_request, online.edit_group = request, edit
    monkeypatch.setattr(im, "parse_conversation", lambda *a: {"conv_id": GROUP, "last_index": 0, "badge": 0, "members": []})
    assert run(online.create_group(["200"], "x")) == GROUP


def test_photo_from_a_path(online, monkeypatch, tmp_path):
    (tmp_path / "a.png").write_bytes(b"png")
    seen = []
    monkeypatch.setattr(mod("core.upload"), "upload_photo", lambda data, ck: seen.append(data) or {})
    monkeypatch.setattr(mod("core.upload"), "photo_body", lambda *a: b"")
    run(online.send_photo(PRIVATE, tmp_path / "a.png", wait=0))
    assert seen == [b"png"]


def test_qr_scanned_with_another_account(bot, monkeypatch):
    monkeypatch.setattr(mod("qrlogin"), "run", lambda did, stop, account: "bob")
    b = client_mod.LttkClient(managed=True)
    b._active_session = "alice"
    assert run(b._login()) is False
    assert (b._active_session, b.logged_in_as, b._cookies) == ("alice", "bob", {})
