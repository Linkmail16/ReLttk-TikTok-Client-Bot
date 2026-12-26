import hashlib
import json
import urllib.parse

import pytest
from conftest import mod
from helpers import GROUP, INDEX, PRIVATE, SERVER_ID, SHORT, body, f_bytes, f_kv, f_str, f_varint, im, pb

messages, media, http = mod("core.messages"), mod("core.media"), mod("core.http")
parse = messages.parse_message


def test_signature_matches_web_layout():
    signed = mod("core.signer_client").sign_query("aid=1988&q=a%20b", ms_token="T==", referer="https://www.tiktok.com/search/user?q=x")
    params = [p.split("=", 1) for p in signed.split("&")]
    assert [k for k, _ in params] == ["aid", "q", "X-Dynosaur", "msToken", "X-Bogus", "X-Gnarly"]
    values = {k: urllib.parse.unquote(v) for k, v in params}
    assert values["X-Bogus"] == "1" and values["msToken"] == "T=="
    assert values["X-Dynosaur"][0] == values["X-Gnarly"][0] == "M" and min(len(values["X-Dynosaur"]), len(values["X-Gnarly"])) > 200


def test_signatures_match_known_ones():
    signer = mod("core.signer_client")
    signer._signer = None
    known = {"ts": 1766600000, "ua": "UA", "total_reqs": 5, "enc_reqs": 2}
    assert [hashlib.sha256(s.encode()).hexdigest()[:16] for s in (
        signer._ask(signer._DYNOSAUR, b"aid=1988", page="www.tiktok.com/", **known),
        signer._ask(signer._GNARLY, b"aid=1988", "body", **known),
        signer._ask(signer._SOCKET, bytes(range(16)), rnd=7),
    )] == ["d38b6e6fbe8e47cf", "08b3f911db8f8e74", "d63910f4e1053c0b"]


def test_protobuf_rejects_garbage():
    assert not pb.parse(b"\xff\xff\xff") and not pb.parse(f_str(1, "hello")[:-2])
    m = pb.parse(f_varint(1, 2**64 - 1) + f_bytes(2, f_str(3, "ñ")))
    assert m.int(1) == 2**64 - 1 and m.msg(2).str(3) == "ñ" and m.msg(9, 9).str(1) == ""


def test_text_message_keys():
    m = parse(body({"aweType": 0, "text": "hi"}), "100")
    assert (m["kind"], m["text"], m["sender_id"], m["own"], m["is_group"]) == ("text", "hi", "200", False, False)
    assert (m["server_id"], m["msg_type"], m["msg_id"]) == (str(SERVER_ID), SERVER_ID, str(INDEX))
    assert m["client_msg_id"] == "cid-1" and m["conv_short_id"] == SHORT
    assert parse(body({"text": "x"}, conv=GROUP, sender=100), "100")["own"] is True


def test_group_sender_is_the_author():
    m = parse(body({"text": "x"}, conv=GROUP, sender=333), "100")
    assert m["is_group"] and m["sender_id"] == "333"


@pytest.mark.parametrize("content,ctype,kind,expected", [
    ({"aweType": 800, "itemId": "9", "uid": "8"}, 8, "video", {"video_id": "9", "video_creator": "8"}),
    ({"aweType": 810, "itemId": "9"}, 8, "photo", {"video_id": "9"}),
    ({"music_id": "5", "title": "t"}, 22, "music", {"music_id": "5", "music_title": "t"}),
    ({"uid": "3", "name": "N", "desc": "user"}, 25, "profile", {"profile_username": "user"}),
    ({"room_id": "7", "room_owner_name": "o"}, 1021, "live", {"live_room_id": "7"}),
    ({"tips": "streak {{1}} lost", "template": [{"key": 1, "name": "x"}]}, 1, "system", {"text": "streak x lost"}),
    ({"command_type": 4}, 50001, "command", {"group_command": 4}),
    ({"aweType": 0}, 1039, "unsupported", {}),
    ({"aweType": 502, "url": {"url_list": ["https://media.tenor.com/x.webp"]}}, 5, "gif", {"sticker_url": "https://media.tenor.com/x.webp"}),
    ({"aweType": 103301, "invite_id": "i", "inviter_name": "Ann", "group": {"conversation_id": GROUP, "name": "Team", "group_size": 4}},
     1033, "group_invite", {"text": "Ann invited you to Team", "group_event": None}),
    ({"command_type": 1}, 50001, "command", {}),
])
def test_kinds(content, ctype, kind, expected):
    m = parse(body(content, ctype=ctype), "100")
    assert m["kind"] == kind
    assert {k: m[k] for k in expected} == expected


def test_photo_sticker_call_and_recall():
    pic = f_str(1, "uri") + f_str(2, "https://p0.tiktok.com/a") + f_bytes(5, f_varint(1, 10) + f_varint(2, 20)) + f_str(6, "ab" * 32)
    m = parse(body(ctype=1802, tail=f_bytes(20, f_bytes(4, f_bytes(1, pic)))))
    assert (m["kind"], m["image_url"], m["image_key"], m["image_width"]) == ("image", "https://p0.tiktok.com/a", "ab" * 32, 10)

    card = f_bytes(1, f_str(2, "https://x.ibyteimg.com/s.awebp")) + f_bytes(200, f_kv(2, "a:sticker_id", "77") + f_kv(2, "a:sticker_type", "9"))
    m = parse(body({"hack": "1"}, ctype=1805, tail=f_bytes(20, f_bytes(7, card))))
    assert (m["sticker_url"], m["sticker_id"], m["sticker_type"]) == ("https://x.ibyteimg.com/s.awebp", "77", 9)

    call = f_varint(2, 14) + f_varint(3, 65000) + f_bytes(4, f_bytes(2, f_str(1, "Call ended 1:05")))
    m = parse(body(ctype=1823, tail=f_bytes(20, f_bytes(23, call))), "100")
    assert (m["text"], m["call_status"], m["call_duration"]) == ("Call ended 1:05", "ended", 65)

    assert parse(body({"text": "x"}, ext={"s:is_recalled": "1"}))["kind"] == "recalled"
    assert parse(body({"text": "x"}, ext={"s:visible": "555"}), "100")["kind"] == "hidden"


def group_event(code, subjects=(), objects=(), **extra):
    people = [[{"uid": str(u), "nickname": n} for u, n in side] for side in (subjects, objects)]
    m = parse(body({"aweType": code, "subject_users": people[0], "object_users": people[1], **extra},
                   conv=GROUP, ctype=1031), "100")
    return m, m["group_event"]


ANN, BOB, ME = (2, "Ann"), (3, "Bob"), (100, "Bot")


@pytest.mark.parametrize("code,subjects,objects,extra,kind,text", [
    (103101, [ANN], [], {}, "created", "Ann created the group"),
    (103102, [ANN], [ME], {}, "removed", "Ann removed you from the group"),
    (103103, [ANN], [], {}, "admin", "Ann is now an admin"),
    (103103, [ANN, BOB], [], {}, "admin", "Ann and Bob are now admins"),
    (103104, [ANN], [], {}, "left", "Ann left the group"),
    (103105, [ANN], [BOB, ME], {}, "added", "Ann added Bob and you to the group"),
    (103106, [ME], [], {"group_name": "\u2068Team\u2069 "}, "renamed", 'you renamed the group to "Team"'),
    (103111, [BOB], [], {}, "removed", "Bob was removed from the group"),
    (103112, [ANN], [(i, f"P{i}") for i in range(5, 10)], {}, "created", "Ann created the group and added P5, P6, P7 and 2 more"),
    (103999, [ANN], [], {}, "other", "Ann updated the group"),
])
def test_group_events(code, subjects, objects, extra, kind, text):
    m, event = group_event(code, subjects, objects, **extra)
    assert (m["kind"], event["type"], m["text"]) == ("group_event", kind, text)


def test_group_event_people():
    m, event = group_event(103103, [ME])
    assert event["actors"] == [] and [p["uid"] for p in event["targets"]] == ["100"] and m["text"] == "you are now an admin"
    m, event = group_event(103105, [ANN], [BOB])
    assert m["group_added"] == ["3"] and event["actors"][0]["uid"] == "2" and event["targets"][0]["nickname"] == "Bob"
    m, event = group_event(103111, [BOB])
    assert m["group_removed"] == ["3"] and event["actors"] == []


@pytest.mark.parametrize("tips,people,kind,targets", [
    ("{{1}} ha añadido a {{2}} al grupo.", [200, 300], "added", ["300"]),
    ("{{1}} ha creado el chat de grupo y ha añadido a {{2}}.", [200, 300], "created", ["300"]),
    ("{{1}} ha cambiado la descripción del grupo.", [200], "description", []),
    ("{{1}} ha cambiado la foto de perfil del grupo.", [200], "photo", []),
    ("{{1}} se ha convertido en administrador/a.", [200], "admin", ["200"]),
    ("{{1}} se ha convertido en titular del grupo", [200], "owner", ["200"]),
    ("{{1}} ya no es administrador/a.", [200], "demoted", ["200"]),
    ("{{1}} added {{2}} to the group.", [200, 300], "added", ["300"]),
    ("{{1}} was removed from the group.", [200], "removed", ["200"]),
    ("{{1}} が {{2}} を追加しました", [200, 300], "other", ["300"]),
])
def test_translated_group_notices(tips, people, kind, targets):
    template = [{"key": str(i), "name": f"descripción{i}", "link": f"aweme://user/profile/{uid}?enter_from=x"}
                for i, uid in enumerate(people, 1)]
    m = parse(body({"tips": tips, "template": template}, conv=GROUP, ctype=1), "100")
    event = m["group_event"]
    assert (m["kind"], event["type"], [p["uid"] for p in event["targets"]]) == ("group_event", kind, targets)
    assert "{{" not in m["text"] and m["group_added"] == (targets if kind == "added" else [])


def test_poll_pet_and_greeting_cards():
    option = lambda i, text: f_bytes(4, f_varint(1, i) + f_bytes(2, f_str(1, text)))
    poll = f_varint(1, 227437885803524) + f_bytes(3, f_str(1, "lunch?")) + option(1, "pizza") + option(2, "sushi") + f_varint(7, 99)
    m = parse(body(ctype=1825, tail=f_bytes(20, f_bytes(25, poll))))
    assert (m["kind"], m["text"]) == ("poll", "lunch?") and m["poll"] == {
        "id": "227437885803524", "question": "lunch?", "ends_at": 99,
        "options": [{"id": 1, "text": "pizza"}, {"id": 2, "text": "sushi"}]}

    pet = f_bytes(1, f_str(1, "streak_pet_invitation")) + f_bytes(11, f_bytes(1, f_str(1, "you invited")) + f_bytes(2, f_str(1, ": you're invited")))
    m = parse(body(ctype=2000, tail=f_bytes(20, f_bytes(101, pet))), "100")
    assert (m["kind"], m["card_type"], m["text"]) == ("app_card", "streak_pet_invitation", "you're invited")

    m = parse(body(ctype=1814, tail=f_bytes(20, f_bytes(15, f_bytes(2, f_str(1, "hello there"))))))
    assert (m["kind"], m["greeting_card_text"]) == ("card", "hello there")
    sent = im.card_body(PRIVATE, SHORT, "enjoy", "Ann", "Botty", "christmas", "cid")
    m = parse(body(ctype=1814, tail=f_bytes(20, pb.parse(sent).bytes(13))))
    assert [m[f"greeting_card_{k}"] for k in ("title", "text", "signature", "design")] == ["Ann", "enjoy", "Botty", "christmas"]


@pytest.mark.parametrize("sender,code,ms,expected", [
    (200, 11, 0, ("missed", 0)), (200, 10, 0, ("missed", 0)), (200, 9, 0, ("missed", 0)), (200, 14, 3461, ("ended", 3)),
    (100, 10, 0, ("cancelled", 0)), (100, 14, 4024, ("ended", 4)),
])
def test_calls(sender, code, ms, expected):
    call = f_bytes(23, f_varint(2, code) + f_varint(3, ms))
    m = parse(body(ctype=1823, sender=sender, tail=f_bytes(20, call)), "100")
    assert (m["kind"], (m["call_status"], m["call_duration"])) == ("call", expected)


def test_silent_group_changes():
    sync = messages.parse_group_sync(body(ctype=50001, ext={
        "s:sync_update_mbr_info_list": '[{"MemberId":200,"Privilege":1},{"MemberId":300,"Privilege":0}]',
        "s:sync_update_core_ext": '{"a:audit_switch":"1","s:sync_event_time":"1"}'}))
    assert sync == {"removed": [], "roles": {"200": "owner", "300": "member"}, "settings": {"join_approval": True}, "background": None}
    nothing = {"s:sync_update_core_ext": "null", "s:sync_update_core_biz_ext": "null"}
    assert not any(messages.parse_group_sync(body(ctype=50001, ext=nothing)).values())


def test_join_requests_and_votes():
    def request(ctype, status):
        return messages.parse_join_request(body({"apply_id": 7, "apply_status": status, "user_id": 300}, conv=GROUP, ctype=ctype))
    assert request(90001, 1) == {"request_id": "7", "uid": "300", "sec_uid": "", "status": "pending"}
    assert request(90002, 2)["status"] == "approved" and request(90002, 3)["status"] == "denied" and request(90002, 4)["status"] == "closed"
    assert request(50023, 1) is None

    def vote(**ext):
        return messages.parse_poll_vote(body({"poll_id": 5}, conv=GROUP, ctype=50023, ext={
            "s:server_message_id": "42", **{k.replace("_", ":", 1): v for k, v in ext.items()}}), "100")
    got = vote(s_visible="999,200,100")
    assert (got["conv_id"], got["sender_id"], got["poll_id"], got["server_id"]) == (GROUP, "200", "5", "42")
    assert vote(s_visible="999,200") is None and vote(s_visible="200,100", s_from_mt_sync="true") is None


def test_chat_background():
    import base64
    bg = f_varint(1, 2) + f_bytes(2, f_str(2, "tos/uri") + f_str(10, "ab" * 32)) + f_varint(3, 200) + f_varint(4, 1700000000000000) + f_str(6, "https://bg")
    wrap = lambda b: f_bytes(1, f_bytes(3, b))
    fields = {"fields": [{"field_id": 3, "conv_ext": base64.b64encode(wrap(bg)).decode()}, {"field_id": 4, "conv_ext": "!"}]}
    got = messages.parse_group_sync(body(conv=GROUP, ctype=50001, ext={"s:sync_update_core_biz_ext": json.dumps(fields)}))["background"]
    assert got == {"set_by": "200", "time": 1700000000, "image_url": "https://bg", "image_key": "ab" * 32}
    core = f_bytes(21, f_bytes(1, f_varint(1, 3) + f_bytes(2, wrap(bg))))
    assert im.parse_conversation(f_str(1, GROUP) + f_varint(3, 2) + f_bytes(50, core), 1)["background"] == got
    assert im.parse_conversation(f_str(1, GROUP) + f_varint(3, 2), 1)["background"] is None


def test_other_notices_stay_as_system():
    lost = {"tips": "Se ha perdido la racha de grupo de 23 días. {{1}}", "template": [{"key": 1, "name": "x", "action": 200002}]}
    assert parse(body(lost, conv=GROUP, ctype=1), "100")["kind"] == "system"


def test_group_details():
    blob = (f_str(1, GROUP) + f_varint(2, 5) + f_varint(3, 2) + f_varint(7, 2) +
            f_bytes(6, f_bytes(1, f_varint(1, 200) + f_varint(3, 1)) + f_bytes(1, f_varint(1, 100) + f_varint(3, 2))) +
            f_bytes(20, f_varint(1, 100) + f_varint(3, 2)) +
            f_bytes(50, f_str(5, "Team") + f_str(6, "about") + f_varint(12, 200) + f_varint(20, 1700000000) +
                    f_kv(11, "a:s_group_member_limit", "32") + f_kv(11, "a:invite_link_switch", "1")))
    g = im.parse_conversation(blob, 1, "100")
    assert (g["name"], g["description"], g["owner_uid"], g["my_role"], g["member_limit"], g["invite_link"]) == \
        ("Team", "about", "200", "admin", 32, True)
    assert [(m["uid"], m["role"], m["group_nickname"]) for m in g["members"]] == [("200", "owner", ""), ("100", "admin", "")]
    assert not g["peer_uid"]


def test_automatic_heart_is_ignored():
    def prop(key, *uids):
        return f_bytes(15, f_str(1, f"e:{key}") + f_bytes(2, b"".join(f_bytes(1, f_varint(1, u)) for u in uids)))
    m = parse(body({"text": "x"}, tail=prop("love", 200, 300) + prop("👍", 200)))
    assert m["reactions"] == [{"emoji": "❤️", "users": ["300"]}, {"emoji": "👍", "users": ["200"]}]


def test_quote_roundtrip():
    q = {"text": "original", "uid": "200", "sec_uid": "s", "awe_type": 0, "msg_id": str(INDEX), "server_id": str(SERVER_ID)}
    sent = pb.parse(im.text_body(PRIVATE, SHORT, "reply", "c", q))
    assert json.loads(sent.str(4)) == {"aweType": 703, "text": "reply"}
    ref = sent.bytes(11)
    assert (pb.parse(ref).int(1), pb.parse(ref).int(4)) == (SERVER_ID, INDEX)
    m = parse(body({"aweType": 703, "text": "reply"}, tail=f_bytes(18, ref)))
    assert (m["quoted_msg_id"], m["quoted_text"], m["quoted_uid"], m["quoted_awe_type"]) == (SERVER_ID, "original", "200", 700)


def test_mentions():
    sent = pb.parse(im.text_body(GROUP, SHORT, "😀 hi @Ann and @Anna, @everyone", "c", mentions={"Ann": 2, "Anna": "3", "everyone": "0"}))
    content = json.loads(sent.str(4))
    assert sent.kv(5)["a:mentioned_uids"] == "2,3,0" and content["aweType"] == 700
    units = content["text"].encode("utf-16-le")
    got = [(units[i["position"] * 2:(i["position"] + i["length"]) * 2].decode("utf-16-le"), i["mentioned_uid"], i["rich_text_type"])
           for i in content["rich_text_infos"]]
    assert got == [("@\u2068Ann\u2069", "2", 1), ("@\u2068Anna\u2069", "3", 1), ("@\u2068everyone\u2069", "0", 2)]
    with pytest.raises(ValueError, match="@Bob"):
        im.text_body(GROUP, SHORT, "hi", "c", mentions={"Bob": 1})

    m = parse(body(content, conv=GROUP, ext={"a:mentioned_uids": "100,0"}), "100")
    assert m["text"] == "😀 hi @Ann and @Anna, @everyone"
    assert (m["mentions"], m["mentions_me"], m["mentions_all"]) == (["100", "0"], True, True)
    assert parse(body({"text": "x"}), "100")["mentions"] == []


def test_quoting_a_video_keeps_its_content():
    video = {"aweType": 800, "itemId": "9", "uid": "8"}
    q = {"awe_type": 800, "content": json.dumps(video), "content_type": 8, "server_id": "1"}
    hint = json.loads(pb.parse(pb.parse(im.text_body(PRIVATE, 1, "r", "c", q)).bytes(11)).str(2))
    assert json.loads(hint["content"]) == video and hint["refmsg_type"] == 8


def test_video_message():
    def file(name, url, ms=0):
        return f_bytes(20, f_str(1, name) + f_str(2, url) + f_varint(22, ms))
    m = parse(body(ctype=1803, tail=f_bytes(24, f_str(1, "vid") + file("cover", "https://c") + file("play", "https://v", 14722))))
    assert (m["kind"], m["video_url"], m["video_duration"]) == ("video_message", "https://v", 14)
    assert parse(body(ctype=1803))["video_url"] == ""


def test_reaction_and_recall_in_groups():
    change = json.dumps({"UserId": 200, "ServerMessageId": SERVER_ID, "Modifys": [{"Key": "e:🔥", "Op": 0}]})
    r, = messages.parse_reaction(body(conv=GROUP, ctype=70002, ext={"s:property_modify": change}))
    assert (r["conv_id"], r["emoji"], r["sender_id"], r["server_id"]) == (GROUP, "🔥", "200", str(SERVER_ID))
    d = messages.parse_recall(body(conv=GROUP, ctype=50021, ext={"s:recall_uid": "200", "s:server_message_id": "42"}))
    assert (d["conv_id"], d["sender_id"], d["server_id"]) == (GROUP, "200", "42")


def test_conversation_unread_and_peer():
    blob = (f_str(1, PRIVATE) + f_varint(2, SHORT) + f_varint(3, 1) + f_varint(11, 10) +
            f_bytes(51, f_varint(6, 1) + f_varint(7, 1) + f_varint(17, 7)))
    c = im.parse_conversation(blob, 0, "100")
    assert (c["unread"], c["peer_uid"], c["muted"], c["pinned"], c["short_id"]) == (3, "200", True, True, SHORT)


def test_removing_a_heart_is_one_change():
    keys = ["e:❤️", "oe:heart01_red_heart", "e:❤", "e:love", "e:❤️", "e:love"]
    change = json.dumps({"UserId": 200, "ServerMessageId": 1, "Modifys": [{"Key": k, "Op": 1} for k in keys]})
    r, = messages.parse_reaction(body(ctype=70002, ext={"s:property_modify": change}))
    assert (r["emoji"], r["op"]) == ("❤️", 1)


def test_reaction_without_author_is_worked_out():
    def prop(key, *uids):
        return f_bytes(15, f_str(1, f"e:{key}") + f_bytes(2, b"".join(f_bytes(1, f_varint(1, u)) for u in uids)))
    update = body(ctype=70002, ext={"s:server_message_id": "42"}, tail=prop("love", 200) + prop("❤️", 300))
    changes = messages.parse_reaction(update, [{"emoji": "🔥", "users": ["200"]}])
    assert [(c["emoji"], c["sender_id"], c["op"]) for c in changes] == [("🔥", "200", 1), ("❤️", "200", 0), ("❤️", "300", 0)]
    assert changes[0]["server_id"] == messages.reaction_target(update) == "42"
    assert messages.parse_reaction(update) == [] and messages.parse_reaction(body({"text": "x"})) == []


def test_unsend_and_delete_requests(monkeypatch):
    calls = []
    monkeypatch.setattr(im, "im_post", lambda path, cmd, inner, cookies, inbox=0: calls.append((path, cmd, inner, inbox)))
    im.recall_message(PRIVATE, SHORT, SERVER_ID, {}, 0)
    im.delete_message(GROUP, 5, SERVER_ID, {}, 1)
    assert calls == [
        ("/v1/message/recall", 702, f_str(1, PRIVATE) + f_varint(2, SHORT) + f_varint(3, 1) + f_varint(4, SERVER_ID), 0),
        ("/v1/message/delete", 701, f_str(1, GROUP) + f_varint(2, 5) + f_varint(3, 2) + f_varint(4, SERVER_ID), 1),
    ]


def test_streak_clock():
    s = {"days": 5, "lit_until": 1000, "deadline": 2000}
    at = {now: (im.streak_now(s, now)["status"], im.streak_now(s, now)["seconds_left"]) for now in (500, 1000, 1999, 2000)}
    assert at == {500: ("lit", 1500), 1000: ("at_risk", 1000), 1999: ("at_risk", 1), 2000: ("lost", 0)}
    assert im.streak_now({**s, "days": 0}, 500)["status"] == "lost"


def test_streak():
    value = f_varint(3, 12) + f_varint(7, 10) + f_varint(11, 1000) + f_varint(12, 2000) + f_str(101, PRIVATE)
    blob = body(ctype=100001, tail=f_bytes(20, f_bytes(200, f_varint(1, 4) + f_bytes(2, value))))
    status = body(ctype=50000, tail=f_bytes(20, f_varint(1, 2000) + f_bytes(3, f_bytes(1, f_bytes(200, f_varint(1, 4) + f_bytes(2, value))))))
    for s in (im.parse_streak(blob), im.parse_streak(status)):
        assert (s["conv_id"], s["days"], s["level"], s["ending"], s["deadline"]) == (PRIVATE, 12, 10, True, 2000)
    assert im.parse_streak(body({"text": "x"})) is None


def test_photo_decryption():
    from Crypto.Cipher import AES
    key, nonce = b"k" * 32, b"n" * 12
    data, tag = AES.new(key, AES.MODE_GCM, nonce=nonce).encrypt_and_digest(b"\xff\xd8\xffphoto")
    assert media.decrypt(key.hex(), nonce + data + tag) == b"\xff\xd8\xffphoto"
    with pytest.raises(ValueError):
        media.decrypt(key.hex(), nonce + data + b"0" * 16)


@pytest.mark.parametrize("url,ok", [
    ("https://p0-dm.tiktok.com/x", True), ("https://p0-dm.tiktokv.com/x", True), ("https://nottiktokv.com/x", False), ("https://evil.com/tiktok.com", False),
    ("https://nottiktok.com/x", False), ("https://tiktok.com.evil.com/", False), ("http://www.tiktok.com/", False),
])
def test_cookies_only_go_to_tiktok(url, ok):
    assert http.is_tiktok_url(url) is ok


def test_cookies_and_device():
    assert http.cookie_str({"a": "1", "_meta": {"x": 1}, "b": "v\u00f1\u2068"}) == "a=1; b=v"
    one, two = {"multi_sids": "100%3Aa"}, {"multi_sids": "200%3Ab"}
    did = http.device_id_for(one)
    assert did == http.device_id_for(dict(one)) != http.device_id_for(two)
    assert len(did) == 19 and did[0] == "7"


def test_session_import(tmp_path, monkeypatch):
    qr = mod("qrlogin")
    monkeypatch.setattr(qr, "_SESSION_DIR", str(tmp_path))
    export = json.dumps([
        {"name": "sessionid", "value": "abc", "domain": ".tiktok.com"},
        {"name": "msToken", "value": "good", "domain": ".tiktok.com"},
        {"name": "msToken", "value": "bad", "domain": "www.tiktok.com"}, {"name": "_ga", "value": "x"},
    ])
    cookies, _ = qr.parse_cookies(export)
    assert cookies == {"sessionid": "abc", "msToken": "good"}
    qr._write_cookies(cookies, "me", "7123")
    loaded = qr.load_session("me")
    assert loaded == cookies and http.device_id_for(loaded) == "7123"
    with pytest.raises(ValueError):
        qr.parse_cookies("a=b")


def test_video_urls_prefer_h264():
    video = {"playAddr": "p", "bitrateInfo": [
        {"CodecType": "h265_hvc1", "Bitrate": 9, "PlayAddr": {"UrlList": ["x"]}},
        {"CodecType": "h264", "Bitrate": 1, "PlayAddr": {"UrlList": ["p", "low"]}},
        {"CodecType": "h264", "Bitrate": 5, "PlayAddr": {"UrlList": ["high"]}},
    ]}
    assert media.video_urls(video) == ["p", "high", "low", "x"] and media.video_urls({}) == []


def test_group_link(monkeypatch):
    api, visited = mod("core.api"), []
    final = "https://www.tiktok.com/messages/group?conversation_id=7&invite_id=abc&group_name=%E2%81%A8Ann%E2%81%A9%2C+Bob"
    hops = {"https://tiktok.me/group/x/": "https://dm-me.tiktok.com/group/x/", "https://dm-me.tiktok.com/group/x/": final,
            "https://tiktok.me/evil": "https://evil.com/messages/group?invite_id=1"}

    def redirect(url):
        visited.append(url)
        return hops.get(url, "")
    monkeypatch.setattr(http, "redirect_of", redirect)
    assert api.read_group_link("https://tiktok.me/group/x/") == {"conv_id": "7", "invite_id": "abc", "name": "Ann, Bob"}
    for bad in ("https://tiktok.me/evil", "https://evil.com/x", "http://tiktok.me/group/x/", "https://www.tiktok.com/@a"):
        with pytest.raises(http.TikTokError):
            api.read_group_link(bad)
    assert not [u for u in visited if "evil.com" in u or u.startswith("http:")]


def test_image_sizes():
    size = mod("core.upload").image_size
    jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + (300).to_bytes(2, "big") + (400).to_bytes(2, "big") + b"\0" * 9
    webp = b"RIFF\0\0\0\0WEBPVP8X\x0a\0\0\0\0\0\0\0" + (99).to_bytes(3, "little") + (49).to_bytes(3, "little")
    gif = b"GIF89a" + (12).to_bytes(2, "little") + (34).to_bytes(2, "little")
    assert (size(jpeg), size(webp), size(gif)) == ((400, 300), (100, 50), (12, 34))
    with pytest.raises(ValueError):
        size(b"%PDF-1.4")


def test_photo_sent_from_the_web():
    def file(name, url):
        return f_bytes(20, f_str(1, name) + f_str(2, url) + f_varint(20, 640) + f_varint(21, 480))
    m = parse(body(ctype=1802, tail=f_bytes(24, f_str(1, "uri") + f_str(3, "ab" * 32) + file("preview", "https://p") + file("full", "https://f"))))
    assert (m["image_url"], m["image_key"], m["image_width"], m["image_height"]) == ("https://f", "ab" * 32, 640, 480)


def test_negative_numbers_are_refused():
    for call in (lambda: pb.varint(-1), lambda: im.join_answer_body("-1", True), lambda: im.group_role_body(GROUP, 1, "-1", 2)):
        with pytest.raises(ValueError):
            call()


@pytest.mark.parametrize("content", [
    {"aweType": []}, {"aweType": 2**70}, {"aweType": -5}, {"tips": "x", "template": [None, 3]}, {"tips": "x", "template": 5},
    {"aweType": 103102, "subject_users": 7, "object_users": [None]}, {"aweType": 103102, "max_display_subject_users": "x"},
    {"aweType": 103301, "group": "x"}, {"aweType": 40, "comment_image_list": 4},
])
@pytest.mark.parametrize("ctype", [None, 7])
def test_odd_messages_dont_break_the_rest(content, ctype):
    m = parse(body(content, conv=GROUP, ctype=ctype))
    assert m["server_id"] == str(SERVER_ID) and 0 <= m["awe_type"] < 2**31
    page = pb.parse(f_bytes(1, body(content, ctype=ctype)) + f_bytes(2, f_str(1, PRIVATE) + f_varint(2, SHORT)))
    convs = {}
    im.parse_inbox_page(page, 0, "100", convs)
    assert list(convs) == [PRIVATE]


def test_half_emoji_and_deep_json():
    half = f_str(1, PRIVATE) + f_varint(3, 5) + f_varint(6, 7) + f_varint(7, 200) + f_str(8, '{"text": "cut \\ud83d", "ok": "\\ud83d\\ude00"}')
    parse(half)["text"].encode("utf-8")
    assert parse(half)["text"].startswith("cut ")
    deep = f_str(1, PRIVATE) + f_varint(3, 5) + f_varint(6, 7) + f_str(8, '{"text": ' + "[" * 100000)
    assert parse(deep)["kind"] == "unsupported"


def test_people_cant_fake_group_events():
    fake = parse(body({"aweType": 103103, "text": "hi", "subject_users": [{"uid": 200}]}, conv=GROUP, ctype=7))
    assert fake["kind"] == "text" and fake["group_event"] is None
    tips = parse(body({"tips": "Ann is an admin", "text": "hi"}, conv=GROUP, ctype=7))
    assert tips["kind"] == "text" and tips["group_event"] is None


def test_downloads_stay_out_of_the_local_network(monkeypatch):
    for url in ("http://p16.tiktokcdn.com/a", "https://127.0.0.1/a", "https://192.168.1.1/", "https://[::1]/", "file:///c:/x"):
        with pytest.raises(http.TikTokError):
            http.download(url)
    asked = []

    def request(method, url, headers=None, body=None, cookies=None, timeout=15, public=False):
        asked.append((url, bool(cookies), public))
        return (302, {"location": "https://cdn.example/f"}, b"") if "tiktok.com" in url else (200, {}, b"data")
    monkeypatch.setattr(http, "request", request)
    assert http.download("https://www.tiktok.com/v", None, {"sessionid": "s"})[2] == b"data"
    assert asked == [("https://www.tiktok.com/v", True, True), ("https://cdn.example/f", False, True)]
    monkeypatch.setattr(http, "request", lambda *a, **k: (302, {"location": "/again"}, b""))
    with pytest.raises(http.TikTokError, match="redirects"):
        http.download("https://www.tiktok.com/v")


@pytest.mark.parametrize("curl", [True, False])
def test_download_size_limit(monkeypatch, curl):
    import http.server
    import threading

    class Endless(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b"x" * 65536)
            except OSError:
                pass
    web = mod("core.http")
    if curl and not web._curl:
        pytest.skip("curl_cffi is not installed")
    if not curl:
        monkeypatch.setattr(web, "_curl", None)
    monkeypatch.setattr(web, "MAX_DOWNLOAD", 500_000)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Endless)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with pytest.raises((web.TikTokError, OSError)):
        web.request("GET", f"http://127.0.0.1:{server.server_port}/", timeout=5)
    server.shutdown()
    server.server_close()


def test_damaged_images():
    size = mod("core.upload").image_size
    jpeg = b"\xff\xd8\xff\xff\xe0\x00\x04ab\xff\xff\xff\xc0\x00\x11\x08" + (300).to_bytes(2, "big") + (400).to_bytes(2, "big") + b"\0" * 9
    assert size(jpeg) == (400, 300)
    for bad in (b"\x89PNG\r\n\x1a\n", b"GIF89a", b"RIFF\0\0\0\0WEBPVP8X", b"\xff\xd8\xff"):
        with pytest.raises(ValueError):
            size(bad)


def test_limits_are_not_an_expired_login(monkeypatch):
    api = mod("core.api")
    for status, expected in ((429, "HTTP 429"), (502, "HTTP 502"), (200, "Login expired")):
        monkeypatch.setattr(http, "request", lambda *a, **k: (status, {}, b'{"data": {"description": "x"}}'))
        with pytest.raises(http.TikTokError, match=expected):
            api.get_account({"sessionid": "s"})


def test_videos_and_comments_by_pages(monkeypatch):
    api, asked = mod("core.api"), []

    def signed_get(path, extra, cookies, referer=""):
        cursor = extra.get("cursor", 0)
        asked.append((path, cursor))
        if path == "/api/user/detail/":
            return {"userInfo": {"user": {"secUid": "s"}}}
        if path == "/api/post/item_list/":
            return {"itemList": [{"id": f"{cursor}a"}, {"id": f"{cursor}b"}], "cursor": str(cursor + 1), "hasMore": cursor < 1}
        return {"comments": [{"cid": 1, "text": "hi", "digg_count": 2, "user": None}], "cursor": 0, "has_more": 1}
    monkeypatch.setattr(http, "signed_get", signed_get)
    assert [v["id"] for v in api.get_user_videos("@ann", {}, 3)] == ["0a", "0b", "1a"]
    assert [v["id"] for v in api.get_user_videos("ann", {}, 99)] == ["0a", "0b", "1a", "1b"]
    comment = api.get_comments("5", {})
    assert [(c["id"], c["text"], c["likes"], c["username"]) for c in comment] == [("1", "hi", 2, "")]
    monkeypatch.setattr(http, "signed_get", lambda *a: {"status_code": 5, "status_msg": "no"})
    with pytest.raises(http.TikTokError):
        api.get_comments("5", {})


def test_video_links(monkeypatch):
    api, visited = mod("core.api"), []
    hops = {"https://vm.tiktok.com/a/": "https://www.tiktok.com/@ann/video/123?x=1", "https://vm.tiktok.com/evil/": "https://evil.com/video/1"}

    def redirect(url):
        visited.append(url)
        return hops.get(url, "")
    monkeypatch.setattr(http, "redirect_of", redirect)
    assert api.item_id_of("https://vm.tiktok.com/a/") == "123"
    assert api.item_id_of("https://www.tiktok.com/@ann/photo/456") == "456"
    for bad in ("https://vm.tiktok.com/evil/", "https://evil.com/video/1", "http://www.tiktok.com/@a/video/1", "hello"):
        with pytest.raises(http.TikTokError):
            api.item_id_of(bad)
    assert not [u for u in visited if "evil.com" in u]


def test_video_searches(monkeypatch):
    api, asked = mod("core.api"), []

    def signed_get(path, extra, cookies, referer=""):
        asked.append(path)
        if path == "/api/user/detail/":
            return {"userInfo": {"user": {"secUid": "s", "id": "1"}}}
        if path == "/api/challenge/detail/":
            return {"challengeInfo": {"challenge": {"id": "9"}}} if extra["challengeName"] == "cats" else {}
        return {"itemList": [{"id": "a"}], "item_list": [{"id": "b"}], "statusCode": 0, "status_code": 0}
    monkeypatch.setattr(http, "signed_get", signed_get)
    assert api.search_videos("cats", {}) == [{"id": "b"}]

    def search(path, extra, cookies, referer=""):
        page = extra["cursor"]
        ok = page == 0 or (extra["offset"], extra["search_id"]) == (page, "first")
        return {"item_list": [{"id": page}] if ok else [], "cursor": page + 1, "has_more": page < 2, "extra": {"logid": "first" if not page else "x"}}
    with monkeypatch.context() as m:
        m.setattr(http, "signed_get", search)
        assert [v["id"] for v in api.search_videos("cats", {}, 9)] == [0, 1, 2]
    assert api.get_reposts("ann", {}) == api.get_sound_videos("5", {}) == api.get_hashtag_videos("#cats", {}) == [{"id": "a"}]
    with pytest.raises(http.TikTokError):
        api.get_hashtag_videos("nothing", {})
    monkeypatch.setattr(http, "csrf_post", lambda path, extra, ck, form: {"status_code": 0, "translated_content": form["trg_lang"]})
    assert api.translate("hola", "en", {}) == "en"


def test_received_whispers():
    m = parse(body({"text": "psst"}, conv=GROUP, ext={"s:visible": "100,200"}), "100")
    assert (m["kind"], m["visible_to"], m["hidden_from"]) == ("text", ["100", "200"], [])


builder = mod("core.builder")


def generate(content):
    fixes = []
    kind, value, options = builder.read(content, fixes)
    if kind == "raw":
        return builder.repair(value, "100", fixes)
    return builder.build(kind, value, options, "100", fixes)


def fields(raw):
    return sorted(pb.parse(raw).fields, key=str)


def test_generated_messages_match_the_normal_ones():
    quote = {"text": "q", "uid": "7", "server_id": 5}
    for content, want in (
            ({"card": "hi", "title": "Ann", "design": "newyear"}, im.card_body(PRIVATE, 9, "hi", "Ann", "", "newyear", "c")),
            ({"text": "hi", "quote": quote}, im.text_body(PRIVATE, 9, "hi", "c", quote)),
            ({"text": "hi @ann", "mentions": {"ann": "5"}}, im.text_body(PRIVATE, 9, "hi @ann", "c", None, None, {"ann": "5"})),
            ({"gif": "https://a.b/c.webp", "width": 90}, im.gif_body(PRIVATE, 9, "https://a.b/c.webp", 90, 200, "c")),
            ({"sticker": "sticker:CgNhYmM="}, im.sticker_body(PRIVATE, 9, "sticker:CgNhYmM=", "c"))):
        made = generate(content)
        assert not made["fixes"] and fields(builder.message_body(made, PRIVATE, 9, "c")) == fields(want)


@pytest.mark.parametrize("content", [
    {"card": "hi"}, {"crad": {"text": "hi"}}, {"type": "card", "proto": {"2": {"1": "hi"}}}, {"proto": {15: {2: "hi"}}},
    {"type": 1, "scene": "other", "proto": {"15": {"2": {"1": "hi", "4": "1", "5": "Normal"}}}},
])
def test_badly_built_cards_are_fixed(content):
    made = generate(content)
    assert {**made, "fixes": []} == {**generate({"card": "hi"}), "fixes": []}
    assert generate(made)["fixes"] == []


def test_other_fixes():
    poll = generate({"proto": {25: {3: "lunch?", 4: ["pizza", "sushi"]}}})
    parsed = parse(body(ctype=1825, tail=pb.f_bytes(20, builder.encode(poll["proto"]))))["poll"]
    assert (parsed["question"], [o["text"] for o in parsed["options"]]) == ("lunch?", ["pizza", "sushi"])
    video = generate({"type": 810, "content": {"itemId": 71}})
    assert (video["type"], video["content"]["aweType"], video["content"]["itemId"]) == (8, 810, "71")
    assert generate({"content": '{"text": "hi"}'})["content"] == generate("hi")["content"]
    gif = generate({"type": 502, "content": {"url": "https://a.b/c.webp"}})
    assert gif["content"] == generate({"gif": "https://a.b/c.webp"})["content"]


@pytest.mark.parametrize("content, reason", [
    ({}, "dictionary"), ({"card": " "}, "needs a text"), ({"card": "a", "text": "b"}, "only one"), ({"foo": 1}, "unknown kind"),
    ({"card": "a", "colour": "red"}, "unknown option"), ({"poll": "a", "options": ["b"]}, "two options"), ({"poll": "a"}, "in a list"),
    ({"type": 2000}, "don't work"), ({"type": 1801}, "don't work"), ({"type": 40, "content": {"aweme_id": "1"}}, "comment_id"), ({"type": "foo"}, "unknown type"), ({"scene": "x"}, "needs a type"), ({"type": 22, "content": {"title": "a"}}, "music_id"),
    ({"proto": {"a": 1}}, "must be numbers"), ({"content": "{"}, "valid JSON"), ({"type": 1814}, "field 15"), ({"gif": "http://a"}, "https"),
    ({"proto": {15: {2: {1: "a", 4: "x"}}}}, "must be a number"),
])
def test_messages_that_cant_be_fixed(content, reason):
    with pytest.raises(ValueError, match=reason):
        generate(content)


def test_proto_as_a_dictionary():
    raw = f_varint(1, 5) + f_bytes(2, f_str(1, "a" * 32)) + f_bytes(2, f_str(1, "ñ")) + f_bytes(3, b"\xff\xfe") + f_str(4, "\nhello") + f_str(5, "")
    made = builder.decode(raw)
    assert made == {1: 5, 2: [{1: "a" * 32}, {1: "ñ"}], 3: b"\xff\xfe", 4: "\nhello", 5: ""} and builder.encode(made) == raw


bubbles = mod("core.bubbles")


def test_bubbles():
    frog = 7610608236764336657
    assert bubbles.bubble_id("Hungry frog") == bubbles.bubble_id("hungry_frog") == bubbles.bubble_id(str(frog)) == bubbles.bubble_id(frog) == frog
    assert bubbles.bubble_id("Türkiye") == bubbles.bubble_id("turkiye") and bubbles.bubble_id("X-Men") and bubbles.bubble_id(5) == 5
    with pytest.raises(ValueError, match="capybara"):
        bubbles.bubble_id("capibara")
    for bad in ("0", "", True, 1.5):
        with pytest.raises(ValueError):
            bubbles.bubble_id(bad)
    known = {b["name"]: b for b in bubbles.bubble_list()}
    assert known["mexico"]["expired"] and not known["hungry frog"]["expired"]
    assert len({b["id"] for b in known.values()}) == len(known) and all(bubbles.bubble_id(name) == int(b["id"]) for name, b in known.items())
    assert im.bubble_field(None) == b""
    assert parse(body({"text": "hi"}, tail=f_bytes(26, f_bytes(7, f_varint(1, frog)))))["bubble"] == str(frog)
    assert parse(body({"text": "hi"}))["bubble"] == ""


def test_generated_comments_and_banners():
    made = generate({"type": "comment", "content": {"aweType": 40, "aweme_id": "1", "comment_id": "2"}})
    assert made["content"] == {"aweme_id": "1", "comment_id": "2"} and made["fixes"] == ["content.aweType: removed"]
    for raw in (im.banner_body(PRIVATE, 9, "a", "b", ["x", "y", "z"], "1", "c"), im.pet_invite_body(PRIVATE, 9, "c")):
        made = builder.repair(builder._describe(raw), "100", [])
        assert not made["fixes"] and fields(builder.message_body(made, PRIVATE, 9, "c")) == fields(raw)


def _wasm(body, params=b"\x7f\x7f", result=b"\x7f"):
    section = lambda i, data: bytes([i, len(data)]) + data
    code = b"\x00" + body + b"\x0b"
    return mod("core.wasm").Module(
        b"\0asm\1\0\0\0" + section(1, bytes([1, 0x60, len(params)]) + params + bytes([len(result)]) + result)
        + section(3, b"\1\0") + section(5, b"\1\0\1") + section(7, b"\1\1f\0\0") + section(10, bytes([1, len(code)]) + code))


@pytest.mark.parametrize("op,a,b,expected", [
    (0x6A, 0xFFFFFFFF, 2, 1), (0x6B, 1, 2, 0xFFFFFFFF), (0x6C, 0x10000, 0x10001, 0x10000), (0x6D, 0xFFFFFFF9, 2, 0xFFFFFFFD),
    (0x6F, 0xFFFFFFF9, 2, 0xFFFFFFFF), (0x6E, 0xFFFFFFF9, 2, 0x7FFFFFFC), (0x74, 1, 33, 2), (0x75, 0x80000000, 31, 0xFFFFFFFF),
    (0x76, 0x80000000, 31, 1), (0x77, 0x80000001, 1, 3), (0x78, 1, 1, 0x80000000), (0x48, 0xFFFFFFFF, 0, 1), (0x49, 0xFFFFFFFF, 0, 0),
])
def test_wasm_arithmetic(op, a, b, expected):
    assert _wasm(bytes([0x20, 0, 0x20, 1, op]))["f"](a, b) == expected


def test_wasm_loops_and_branches():
    total = bytes([0x02, 0x40, 0x03, 0x40, 0x20, 0, 0x45, 0x0D, 1, 0x20, 1, 0x20, 0, 0x6A, 0x21, 1,
                   0x20, 0, 0x41, 1, 0x6B, 0x21, 0, 0x0C, 0, 0x0B, 0x0B, 0x20, 1])
    assert _wasm(total)["f"](10, 0) == 55
