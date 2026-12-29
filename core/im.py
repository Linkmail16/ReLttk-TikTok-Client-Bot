import base64
import hashlib
import itertools
import json
import random
import re
import time
import urllib.parse
import uuid

from . import http
from .bubbles import bubble_id
from .pb import Message, f_bytes, f_double, f_kv, f_str, f_varint, parse
from .signer_client import UA, sign_ws

_SDK_VERSION, _SDK_BUILD = "1.8.5", "feffaa1:master"

INBOX_PRIVATE, INBOX_GROUPS, INBOX_REQUESTS = 0, 1, 3

CMD_SEND, CMD_INBOX, CMD_BY_USER, CMD_HISTORY = 100, 203, 204, 301
CMD_TYPING, CMD_DELETE, CMD_RECALL, CMD_REACT = 411, 701, 702, 705
CMD_CONV_INFO, CMD_SETTING, CMD_READ_INDEX, CMD_MARK_READ = 610, 921, 2000, 2002
CMD_MESSAGE, CMD_DELETE_CHAT, CMD_GROUP_DISSOLVE = 2200, 603, 614
CMD_GROUP_CREATE, CMD_GROUP_ADD, CMD_GROUP_REMOVE, CMD_GROUP_LEAVE = 609, 650, 651, 652
CMD_GROUP_ROLE, CMD_GROUP_INFO, CMD_JOIN_ANSWER, CMD_JOIN_LIST = 655, 902, 2025, 2027
CMD_PIN, CMD_UNPIN, CMD_PINS, CMD_JOIN_SWITCH = 2203, 2204, 2205, 2023

_seq = itertools.count(10001)


def next_seq() -> int:
    return next(_seq)


class ImError(http.TikTokError):
    pass


def _context(cookies: dict) -> list[tuple[str, str]]:
    return [
        ("aid", "1988"), ("app_name", "tiktok_web"), ("channel", "web"),
        ("device_platform", "web_pc"), ("device_id", http.device_id_for(cookies)),
        ("region", http.region_of(cookies)), ("priority_region", http.region_of(cookies)), ("os", "windows"),
        ("referer", "https://www.tiktok.com/messages"), ("root_referer", ""),
        ("cookie_enabled", "true"), ("screen_width", "1920"), ("screen_height", "1080"),
        ("browser_language", "es-419"), ("browser_platform", "Win32"),
        ("browser_name", "Mozilla"), ("browser_version", http.BROWSER_VERSION),
        ("browser_online", "true"), ("verifyFp", http.verify_fp(cookies)),
        ("app_language", "es"), ("webcast_language", "es"), ("tz_name", "America/Bogota"),
        ("is_page_visible", "true"), ("focus_state", "true"), ("is_fullscreen", "false"),
        ("history_len", "3"), ("user_is_login", "true"), ("data_collection_enabled", "true"),
        ("from_appID", "1988"), ("locale", "es"), ("user_agent", UA),
        ("Web-Sdk-Ms-Token", http.ms_token(cookies)),
    ]


def request_body(cmd: int, seq: int, inbox: int, inner: bytes, cookies: dict,
                 body_field: int | None = None, ticket_guard: bool = False) -> bytes:
    ctx = _context(cookies)
    if ticket_guard:
        ctx += [
            ("tt-ticket-guard-public-key", ""), ("tt-ticket-guard-client-data", ""),
            ("tt-ticket-guard-version", "2"), ("tt-ticket-guard-iteration-version", "0"),
            ("tt-ticket-guard-web-version", "1"),
        ]
    return (
        f_varint(1, cmd) + f_varint(2, seq) + f_str(3, _SDK_VERSION) + f_str(4, "") +
        f_varint(5, 3) + f_varint(6, inbox) + f_str(7, _SDK_BUILD) +
        f_bytes(8, f_bytes(body_field or cmd, inner)) +
        f_str(9, http.device_id_for(cookies)) + f_str(11, "web") +
        b"".join(f_kv(15, k, v) for k, v in ctx) + f_varint(18, 1)
    )


def ws_frame(cmd: int, inbox: int, inner: bytes, cookies: dict,
             body_field: int | None = None, sign: bool = True, seq: int = 0) -> bytes:
    seq = seq or next_seq()
    head = f_varint(1, seq) + f_varint(2, int(time.time() * 1000)) + f_varint(3, 5) + f_varint(4, 1)
    tail = f_str(7, "pb") + f_bytes(8, request_body(cmd, seq, inbox, inner, cookies, body_field, sign))
    headers = _context(cookies)
    if sign:
        headers.insert(0, ("X-Bogus", sign_ws((head + tail)[:16].hex())))
    return head + b"".join(f_kv(5, k, v) for k, v in headers) + tail


def ws_url(cookies: dict) -> str:
    did = http.device_id_for(cookies)
    key = hashlib.md5(f"9e1bd35ec9db7b8d846de66ed140b1ad9{did}f8a69f1719916z".encode()).hexdigest()
    return (f"{http.servers(cookies)['im_ws']}?aid=1459&fpid=9&access_key={key}"
            f"&device_platform=web&device_id={did}")


def decode_frame(raw: bytes) -> Message:
    frame = parse(raw)
    payload = frame.bytes(8)
    if payload and frame.str(6) == "__lz4":
        payload = lz4_block(payload)
    return parse(payload)


def lz4_block(data: bytes) -> bytes:
    import lz4.block
    size = 1 << 18
    while True:
        try:
            return lz4.block.decompress(data, uncompressed_size=size)
        except lz4.block.LZ4BlockError:
            size *= 4
            if size > 1 << 26:
                return b""


def im_post_raw(path: str, cmd: int, inner: bytes, cookies: dict, inbox: int = 0) -> bytes:
    status, _, body = http.request("POST", http.servers(cookies)["im_api"] + path, {
        "Content-Type":   "application/x-protobuf",
        "Accept":         "application/x-protobuf",
        "Origin":         "https://www.tiktok.com",
        "Sec-Fetch-Site": "same-site",
    }, request_body(cmd, next(_seq), inbox, inner, cookies), cookies)
    if status != 200:
        raise ImError(f"{path}: HTTP {status}")
    return body


def im_post(path: str, cmd: int, inner: bytes, cookies: dict, inbox: int = 0) -> Message:
    resp = parse(im_post_raw(path, cmd, inner, cookies, inbox))
    if not resp:
        raise ImError(f"{path}: invalid response")
    if resp.int(3) != 0:
        raise ImError(f"{path}: {resp.str(4) or 'error'} ({resp.int(3)})")
    return resp.msg(6, cmd)


def conv_type_of(conv_id: str) -> int:
    return 1 if conv_id.startswith("0:1:") else 2


def peer_of(conv_id: str, own_uid: str) -> str:
    parts = conv_id.split(":")
    if len(parts) != 4:
        return ""
    return parts[3] if parts[2] == own_uid else parts[2]


_ROLES = {1: "owner", 2: "admin"}


def parse_background(field: Message) -> dict | None:
    bg = field.msg(1, 3)
    if not bg.msg(2).str(2):
        return None
    return {"set_by": str(bg.int(3) or ""), "time": bg.int(4) // 1_000_000,
            "image_url": bg.str(6), "image_key": bg.msg(2).str(10)}


def parse_conversation(blob: bytes, inbox: int, own_uid: str = "") -> dict | None:
    c = parse(blob)
    conv_id = c.str(1)
    if not conv_id:
        return None
    core, settings = c.msg(50), c.msg(51)
    ctype = c.int(3, 1)
    badge, read_badge = c.int(11), settings.int(17)
    name = core.str(5).replace("\u2068", "").replace("\u2069", "").strip()
    members, group = [], {}
    if ctype != 1:
        for m in map(parse, c.msg(6).all(1)):
            if m.int(1):
                members.append({"uid": str(m.int(1)), "role": _ROLES.get(m.int(3), "member"), "group_nickname": m.str(4)})
        ext = core.kv(11)
        limit = ext.get("a:s_group_member_limit", "")
        group = {
            "description":  core.str(6),
            "owner_uid":    str(core.int(12) or ""),
            "my_role":      _ROLES.get(c.msg(20).int(3), "member"),
            "created_at":   core.int(20),
            "member_limit": int(limit) if limit.isdigit() else 0,
            "invite_link":  ext.get("a:invite_link_switch") == "1",
            "join_approval": ext.get("a:audit_switch") == "1",
        }
    return {
        "conv_id":      conv_id,
        "name":         name or conv_id,
        "is_group":     ctype == 2,
        "unread":       max(0, badge - read_badge),
        "member_count": c.int(7),
        "avatar":       core.str(7),
        "short_id":     c.int(2),
        "type":         ctype,
        "inbox":        inbox,
        "peer_uid":     peer_of(conv_id, own_uid) if ctype == 1 else "",
        "members":      members,
        "muted":        settings.int(6) == 1 or settings.kv(9).get("a:mute_notification") == "1",
        "pinned":       settings.int(7) != 0,
        "background":   next(filter(None, (parse_background(f.msg(2)) for f in map(parse, core.msg(21).all(1))
                                           if f.int(1) == 3)), None),
        "starred":      settings.str(19) == "_starred_",
        "blocked":      False,
        "streak":       None,
        "last_message": None,
        "is_request":   inbox == INBOX_REQUESTS or core.int(8) == 3 or settings.int(8) == 3,
        "badge":        badge,
        "last_index":   0,
        "last_time":    0,
        **group,
    }


def fetch_conversation(conv_id: str, short_id: int, own_uid: str, cookies: dict, inbox: int = 0) -> dict | None:
    r = im_post("/v2/conversation/get_info_list", CMD_CONV_INFO, f_bytes(1, _target(conv_id, short_id)), cookies, inbox)
    convs = (parse_conversation(blob, inbox, own_uid) for blob in r.all(1))
    return next((c for c in convs if c and c["conv_id"] == conv_id), None)


def fetch_inbox(cookies: dict, inbox: int, own_uid: str = "", max_pages: int = 6) -> list[dict]:
    convs: dict[str, dict] = {}
    offset = 0
    for _ in range(max_pages):
        page = im_post("/v2/message/get_by_user_init", CMD_INBOX, f_varint(1, offset), cookies, inbox)
        parse_inbox_page(page, inbox, own_uid, convs)
        offset = page.int(4)
        if not page.int(5) or not offset:
            break
    return list(convs.values())


def parse_inbox_page(page: Message, inbox: int, own_uid: str, convs: dict[str, dict]):
    for blob in page.all(2):
        conv = parse_conversation(blob, inbox, own_uid)
        if conv:
            convs[conv["conv_id"]] = conv
    from .messages import parse_message
    for blob in page.all(1):
        msg = parse_message(blob, own_uid)
        conv = convs.get(msg["conv_id"]) if msg else None
        if conv and msg["kind"] not in ("hidden", "command") and int(msg["msg_id"]) >= conv["last_index"]:
            conv.update(last_index=int(msg["msg_id"]), last_time=max(conv["last_time"], msg["time"]),
                        last_message=msg)


def history_request(conv_id: str, short_id: int, count: int = 20, cursor: int = 0) -> bytes:
    return (f_str(1, conv_id) + f_varint(2, conv_type_of(conv_id)) + f_varint(3, short_id) +
            f_varint(4, 1) + f_varint(5, cursor) + f_varint(6, count))


def fetch_history(conv_id: str, short_id: int, cookies: dict, inbox: int = 0,
                  count: int = 20, cursor: int = 0) -> tuple[list[bytes], int, bool]:
    r = im_post("/v1/message/get_by_conversation", CMD_HISTORY,
                history_request(conv_id, short_id, count, cursor), cookies, inbox)
    return r.all(1), r.int(2), bool(r.int(3))


def fetch_message(conv_id: str, short_id: int, server_id: int, index: int, cookies: dict, inbox: int = 0) -> bytes:
    r = im_post("/v1/message/get", CMD_MESSAGE, (
        f_str(1, conv_id) + f_varint(2, conv_type_of(conv_id)) + f_varint(3, short_id) +
        f_bytes(4, f_varint(1, server_id) + f_varint(2, index))), cookies, inbox)
    return r.bytes(1)


def fetch_pins(short_id: int, cookies: dict, inbox: int = 0) -> list[bytes]:
    return im_post("/v1/message/get_pins", CMD_PINS, f_varint(1, short_id), cookies, inbox).all(1)


def pin_body(short_id: int, server_id: int) -> bytes:
    return f_varint(1, short_id) + f_varint(2, server_id)


def _target(conv_id: str, short_id: int) -> bytes:
    return f_str(1, conv_id) + f_varint(2, short_id) + f_varint(3, conv_type_of(conv_id))


def delete_message(conv_id: str, short_id: int, server_id: int, cookies: dict, inbox: int = 0):
    im_post("/v1/message/delete", CMD_DELETE, _target(conv_id, short_id) + f_varint(4, server_id), cookies, inbox)


def recall_message(conv_id: str, short_id: int, server_id: int, cookies: dict, inbox: int = 0):
    im_post("/v1/message/recall", CMD_RECALL, _target(conv_id, short_id) + f_varint(4, server_id), cookies, inbox)


def set_setting(conv_id: str, short_id: int, cookies: dict, inbox: int = 0,
                pinned: bool | None = None, muted: bool | None = None) -> bool:
    field, value = (4, pinned) if pinned is not None else (5, muted)
    r = im_post("/v1/conversation/set_setting_info", CMD_SETTING,
                _target(conv_id, short_id) + f_varint(field, int(bool(value))), cookies, inbox).msg(1)
    if not r:
        return True
    return (r.int(7) != 0 if field == 4 else r.int(6) == 1) == bool(value)


def read_index(conv_id: str, short_id: int, own_uid: str, cookies: dict, inbox: int = 0) -> int:
    indexes = read_indexes(conv_id, short_id, cookies, inbox)
    return max((index for uid, index in indexes.items() if uid != own_uid), default=0)


def read_indexes(conv_id: str, short_id: int, cookies: dict, inbox: int = 0) -> dict[str, int]:
    r = im_post("/v3/conversation/get_read_index", CMD_READ_INDEX,
                f_varint(1, short_id) + f_varint(2, conv_type_of(conv_id)) + f_str(3, conv_id), cookies, inbox)
    return {str(p.int(1)): p.int(3) for p in map(parse, r.all(1))}


def _send_body(conv_id: str, short_id: int, content: dict | str, msg_type: int, client_id: str) -> bytes:
    if isinstance(content, dict):
        content = json.dumps(content, separators=(",", ":"), ensure_ascii=False)
    return (
        f_str(1, conv_id) + f_varint(2, conv_type_of(conv_id)) + f_varint(3, short_id) +
        f_str(4, content) +
        f_kv(5, "s:mentioned_users", "") + f_kv(5, "s:client_message_id", client_id) +
        f_varint(6, msg_type) + f_str(7, "deprecated") + f_str(8, client_id)
    )


def text_body(conv_id: str, short_id: int, text: str, client_id: str,
              quote: dict | None = None, awe_type: int | None = None, mentions: dict | None = None) -> bytes:
    content = {"aweType": 703 if quote else (awe_type or 0), "text": text}
    ext = b""
    if mentions:
        text, infos = _rich_mentions(text, mentions)
        content = {"aweType": 703 if quote else 700, "text": text, "rich_text_infos": infos}
        ext = f_kv(5, "a:mentioned_uids", ",".join(dict.fromkeys(str(u) for u in mentions.values())))
    body = _send_body(conv_id, short_id, content, 7, client_id) + ext
    return body + f_bytes(11, _reference(quote)) if quote else body


def visibility(visible_to: list[str], hidden_from: list[str]) -> bytes:
    return b"".join(f_varint(15, int(u)) for u in visible_to) + b"".join(f_varint(16, int(u)) for u in hidden_from)


def _rich_mentions(text: str, mentions: dict) -> tuple[str, list[dict]]:
    if not all(str(uid).isdecimal() for uid in mentions.values()):
        raise ValueError("mentions must be {name: user id}")
    names = sorted(mentions, key=len, reverse=True)
    missing = [n for n in names if f"@{n}" not in text]
    if missing:
        raise ValueError(f"the text doesn't contain @{missing[0]}")
    out, infos = "", []
    for part in re.split("(" + "|".join(re.escape(f"@{n}") for n in names) + ")", text):
        uid = str(mentions[part[1:]]) if part[1:] in mentions and part.startswith("@") else ""
        if uid:
            part = f"@\u2068{part[1:]}\u2069"
            infos.append({
                "rich_text_type": 2 if uid == "0" else 1, "mentioned_uid": uid, "mention_method": 0,
                "position": len(out.encode("utf-16-le")) // 2, "length": len(part.encode("utf-16-le")) // 2,
                "status": 0, "needToBeAnonymous": False, "anonymousStartPosition": -1,
            })
        out += part
    return out, infos


def _reference(q: dict) -> bytes:
    awe = q.get("awe_type", 0)
    if awe == 1805:
        content = '{"aweType":1805}'
    elif q.get("content") and awe not in (0, 700, 703):
        content = q["content"]
    else:
        plain = awe in (0, 1, 7, 700, 703)
        content = json.dumps({"aweType": 700 if plain else awe, "text": q.get("text", "")},
                             separators=(",", ":"), ensure_ascii=False)
    server_id = int(q.get("server_id") or q.get("msg_type") or 0)
    hint = json.dumps({
        "content":               content,
        "refmsg_uid":            str(q.get("uid", "")),
        "refmsg_sec_uid":        q.get("sec_uid", ""),
        "refmsg_type":           int(q.get("content_type") or 7),
        "refmsg_sub_type":       "",
        "refmsg_content":        content,
        "refmsg_template_quote": "",
    }, separators=(",", ":"), ensure_ascii=False)
    return (f_varint(1, server_id) + f_str(2, hint) + f_varint(3, server_id) +
            f_varint(4, int(q.get("msg_id") or 0)))


def _image(url: str) -> dict:
    return {"uri": "", "url_list": [url] if url else []}


def video_body(conv_id: str, short_id: int, detail: dict, client_id: str) -> bytes:
    item = detail.get("itemInfo", {}).get("itemStruct", detail)
    author, video = item.get("author", {}), item.get("video", {})
    photos = item.get("imagePost") or {}
    cover, width, height = video.get("cover", ""), video.get("width", 0), video.get("height", 0)
    if photos.get("images"):
        first = photos["images"][0]
        cover = next(iter(first.get("imageURL", {}).get("urlList", [])), cover)
        width, height = first.get("imageWidth", 0), first.get("imageHeight", 0)
    content = {
        "aweType":       810 if photos.get("images") else 800,
        "uid":           str(author.get("id", "")),
        "secUID":        author.get("secUid", ""),
        "itemId":        str(item.get("id", "")),
        "cover_url":     _image(cover),
        "content_thumb": _image(author.get("avatarThumb", "")),
        "content_name":  author.get("uniqueId", ""),
        "cover_width":   width or 720,
        "cover_height":  height or 1280,
    }
    if item.get("desc"):
        content["content_title"] = item["desc"]
    return _send_body(conv_id, short_id, content, 8, client_id)


def profile_body(conv_id: str, short_id: int, user: dict, client_id: str) -> bytes:
    name = user.get("nickname") or user["uniqueId"]
    return _send_body(conv_id, short_id, {
        "uid": str(user.get("id", "")), "secUID": user.get("secUid", ""), "name": name,
        "desc": user["uniqueId"], "avatar": _image(user.get("avatarThumb", "")),
        "cover_url": [], "push_detail": name,
    }, 25, client_id)


def gif_body(conv_id: str, short_id: int, url: str, width: int, height: int, client_id: str) -> bytes:
    return _send_body(conv_id, short_id, {
        "aweType": 502, "display_name": "GIF", "width": width, "height": height, "image_id": 0,
        "image_type": urllib.parse.urlsplit(url).path.rsplit(".", 1)[-1].lower(), "is_card": False,
        "package_id": 0, "reference_scene": 0, "sticker_id": "",
        "url": {"data_size": 0, "height": 0, "width": 0, "url_list": [url]},
    }, 5, client_id) + f_kv(5, "a:src", "tenor")


def card_body(conv_id: str, short_id: int, text: str, title: str, signature: str, design: str, client_id: str) -> bytes:
    lines = ((1, "You sent a greeting card"), (2, "sent a greeting card"), (3, "[card]"), (7, "sent a greeting card"))
    card = (f_bytes(2, f_str(1, text) + f_str(2, title) + f_str(3, signature) + f_varint(4, 1) + f_str(5, design)) +
            f_bytes(101, b"".join(f_bytes(n, f_str(1, t)) for n, t in lines)) + f_bytes(200, f_bytes(1, f_str(1, ""))))
    return _send_body(conv_id, short_id, "", 1814, client_id) + f_bytes(13, f_bytes(15, card)) + f_str(14, "greeting_card")


def poll_body(conv_id: str, short_id: int, question: str, options: list[str], multiple: bool, seconds: int,
              own_uid: str, client_id: str) -> bytes:
    poll_id = random.randrange(2 * 10**14, 3 * 10**14)
    lines = ((1, "created a poll"), (2, "created a poll"), (3, "[poll]"), (6, f"Poll: {question}"), (7, f"Poll: {question}"))
    poll = (f_varint(1, poll_id) + f_varint(2, int(own_uid)) + f_bytes(3, f_str(1, question)) +
            b"".join(f_bytes(4, f_varint(1, i) + f_bytes(2, f_str(1, text))) for i, text in enumerate(options, 1)) +
            (f_varint(5, 1) if multiple else b"") + f_varint(6, 1) +
            f_varint(7, int((time.time() + seconds) * 1000)) + f_varint(8, seconds) +
            f_bytes(11, b"".join(f_bytes(n, f_str(1, t)) for n, t in lines)) + f_bytes(200, f_bytes(1, f_str(1, ""))))
    card = f_bytes(25, poll) + f_bytes(303, f_varint(1, 10001))
    return _send_body(conv_id, short_id, "", 1825, client_id) + f_bytes(13, card) + f_str(14, "poll_card")


def sticker_body(conv_id: str, short_id: int, sticker: str, client_id: str) -> bytes:
    scene, _, card = sticker.partition(":")
    return (_send_body(conv_id, short_id, "", 1805, client_id) + f_bytes(13, f_bytes(7, base64.b64decode(card))) +
            f_str(14, scene))


def invite_body(conv_id: str, short_id: int, invite: dict, inviter: str, client_id: str) -> bytes:
    group = {"conversation_id": invite["conv_id"], "conversation_short_id": int(invite["conv_id"]), "name": invite["name"],
             "avatar_url": invite.get("avatar", ""), "group_size": invite.get("member_count", 0)}
    return _send_body(conv_id, short_id, {
        "aweType": 103301, "invite_id": invite["invite_id"], "group": group, "inviter_name": inviter,
        "event_extra": {"invite_enter_from": "chat", "invite_enter_method": "share_link", "invite_event": "send_group_inv"},
    }, 1033, client_id)


def bubble_field(bubble: str | int | None) -> bytes:
    return f_bytes(19, f_bytes(7, f_varint(1, bubble_id(bubble)))) if bubble else b""


def comment_body(conv_id: str, short_id: int, video_id: str, comment_id: str, client_id: str) -> bytes:
    return _send_body(conv_id, short_id, {"aweme_id": video_id, "comment_id": comment_id}, 40, client_id)


def pet_invite_body(conv_id: str, short_id: int, client_id: str) -> bytes:
    scene = "streak_group_pet_egg_invitation"
    page = "aweme://roma_redirect/?spark_page=im_group_chat_streak_pet_invitation"
    data = '{"bizData":{"status":"PENDING","hasExpired":"0","type":"hatch"}}'
    card = (f_str(1, scene) + f_str(2, page) + f_str(3, "streak_pet") + f_str(4, "tiktok_social") + f_str(5, str(uuid.uuid4())) +
            f_varint(6, 190) + f_varint(7, 180) + f_varint(8, 10001) + f_str(9, data))
    lines = ((1, "You sent a Streak Pet invitation"), (2, "sent a Streak Pet invitation"), (3, "[Streak Pet]"))
    keys = (("quote_preview", "dm_quotedReply_streakPet"), ("sender_preview", "dm_streaks_groupChat_inbox_growPetTogether"),
            ("receiver_preview", "dm_streaks_groupChat_inbox_receiver_growPetTogether"))
    body = (f_bytes(1, card) + f_bytes(11, b"".join(f_bytes(n, f_str(1, t)) for n, t in lines)) +
            f_bytes(201, f_bytes(1, b"".join(f_kv(2, k, v) for k, v in keys))))
    return _send_body(conv_id, short_id, "", 2000, client_id) + f_bytes(13, f_bytes(101, body)) + f_str(14, scene)


def banner_body(conv_id: str, short_id: int, title: str, subtitle: str, images: list[str], collection_id: str, client_id: str) -> bytes:
    link = f"aweme://collection/detail?collection_id={collection_id}&enter_from=chat"
    texts = f_bytes(1, f_varint(7, 0)) + f_bytes(2, f_str(1, title)) + f_bytes(3, f_str(1, subtitle))
    pictures = b"".join(f_bytes(2, f_str(1, "") + f_varint(2, 0) + f_bytes(3, f_str(1, uri) + f_varint(7, 0)) +
                                f_bytes(5, f_str(3, ""))) for uri in images)
    args = {"title_args": title, "subtitle_args": subtitle, "quote_preview_args": title,
            "sender_preview_args": title, "receiver_preview_args": title}
    keys = {**dict.fromkeys(("title", "subtitle", "quote_preview", "sender_preview", "receiver_preview"), ""),
            **{k: json.dumps([v], ensure_ascii=False) for k, v in args.items()}}
    card = (f_bytes(1, texts) + pictures + f_bytes(3, f_str(1, link) + f_varint(2, 0) + f_str(3, "")) +
            f_bytes(4, b"".join(f_bytes(n, f_str(1, title)) for n in (1, 2, 3))) +
            f_bytes(200, f_bytes(1, f_str(1, collection_id) + b"".join(f_kv(2, k, v) for k, v in keys.items()))))
    return _send_body(conv_id, short_id, "", 1801, client_id) + f_bytes(13, f_bytes(2, card)) + f_str(14, "collection")


def music_body(conv_id: str, short_id: int, music: dict, client_id: str) -> bytes:
    title = music.get("title", "")
    return _send_body(conv_id, short_id, {
        "music_id": str(music["id"]), "title": title, "user_count": int(music.get("videoCount") or 0), "cover_url": [],
        "music_cover": _image(music.get("coverMedium", "")), "push_detail": title,
    }, 22, client_id)


def live_body(conv_id: str, short_id: int, user: dict, client_id: str) -> bytes:
    name = user.get("nickname") or user["uniqueId"]
    return _send_body(conv_id, short_id, {
        "room_id": str(user["roomId"]), "room_owner_id": str(user.get("id", "")),
        "room_owner_sec_id": user.get("secUid", ""), "room_owner_name": name,
        "room_owner_avatar": _image(user.get("avatarThumb", "")),
        "cover_url": _image(user.get("avatarLarger", "")),
        "push_detail": name, "share_live_trace_id": str(uuid.uuid4()),
    }, 1021, client_id)


def reaction_body(conv_id: str, short_id: int, server_id: int, client_msg_id: str,
                  emoji: str | list[str], own_uid: str, remove: bool = False) -> bytes:
    emojis = [emoji] if isinstance(emoji, str) else emoji
    changes = b"".join(f_bytes(6, f_varint(1, int(remove)) + f_str(2, f"e:{e}") + f_str(4, own_uid)) for e in emojis)
    return f_bytes(1, (
        f_str(1, conv_id) + f_varint(2, conv_type_of(conv_id)) + f_varint(3, short_id) +
        f_varint(4, server_id) + f_str(5, client_msg_id) + changes
    )) + f_str(2, "deprecated")


def typing_body(conv_id: str, short_id: int, typing: bool) -> bytes:
    return (f_str(1, conv_id) + f_varint(2, conv_type_of(conv_id)) + f_varint(3, short_id) +
            f_varint(4, 3 if typing else 4))


def mark_read_body(conv_id: str, short_id: int, index: int, badge: int) -> bytes:
    return _target(conv_id, short_id) + f_varint(4, index) + f_varint(11, badge)


def group_info_body(conv_id: str, short_id: int, name: str | None = None, description: str | None = None,
                    photo: str = "") -> bytes:
    body = _target(conv_id, short_id)
    if name is not None:
        body += f_str(4, name) + f_varint(8, 1)
    if description is not None:
        body += f_str(5, description) + f_varint(9, 1)
    if photo:
        body += f_str(6, photo) + f_varint(10, 1)
    return body


def background_body(conv_id: str, short_id: int, own_uid: str, photo: dict | None) -> bytes:
    now, field = int(time.time() * 1_000_000), b""
    if photo:
        picture = (f_str(2, photo["uri"]) + f_double(5, 1) + f_double(6, 0.5) + f_double(7, 0.5) +
                   f_double(8, photo["width"]) + f_double(9, photo["height"]) + f_str(10, photo["key"]))
        field = f_bytes(1, f_bytes(3, f_varint(1, 2) + f_bytes(2, picture) + f_varint(3, int(own_uid)) + f_varint(4, now) + f_varint(5, 2)))
    return _target(conv_id, short_id) + f_bytes(14, f_bytes(1, f_varint(1, 3) + f_bytes(2, field) + f_varint(3, now)))


def create_body(uids: list[str], conv_type: int) -> bytes:
    return f_varint(1, conv_type) + b"".join(f_varint(2, int(u)) for u in uids) + f_str(4, str(uuid.uuid4()))


def group_members_body(conv_id: str, short_id: int, uids: list[str]) -> bytes:
    return _target(conv_id, short_id) + b"".join(f_varint(4, int(u)) for u in uids)


ROLE_MEMBER, ROLE_OWNER, ROLE_ADMIN = 0, 1, 2


def group_role_body(conv_id: str, short_id: int, uid: str, role: int) -> bytes:
    return _target(conv_id, short_id) + f_varint(4, int(uid)) + f_varint(5, role)


def group_nickname_body(conv_id: str, short_id: int, uid: str, nickname: str) -> bytes:
    return _target(conv_id, short_id) + f_varint(4, int(uid)) + f_str(6, nickname) + f_varint(7, 1)


def delete_chat_body(conv_id: str, short_id: int, last_index: int, badge: int) -> bytes:
    return _target(conv_id, short_id) + f_varint(4, last_index) + f_varint(5, last_index) + f_varint(6, badge)


def join_answer_body(request_id: str, approve: bool) -> bytes:
    return f_varint(1, int(request_id)) + f_varint(2, 2 if approve else 3)


def join_switch_body(short_id: int, on: bool) -> bytes:
    return f_varint(1, short_id) + f_varint(2, 2) + f_varint(3, int(on))


def join_list_body(short_id: int, cursor: int = 0, limit: int = 50) -> bytes:
    return f_varint(1, cursor) + f_varint(2, limit) + f_varint(3, short_id) + f_varint(4, 1)


def check_result(body: Message, status: int, code: int, message: int):
    if not body.int(status) and not body.int(code):
        return
    detail = body.str(message)
    try:
        detail = json.loads(detail).get("status_msg") or detail
    except (ValueError, AttributeError):
        pass
    raise ImError(detail or f"TikTok refused the change (code {body.int(code) or body.int(status)})")


def parse_streak(blob: bytes) -> dict | None:
    m = parse(blob)
    if m.int(6) == 100001:
        cmd = m.msg(20, 200)
    elif m.int(6) == 50000 and m.msg(20).int(1) == 2000:
        cmd = m.msg(20, 3, 1, 200)
    else:
        return None
    value = cmd.msg(2)
    conv_id = value.str(101) or m.str(1)
    if not value or not conv_id:
        return None
    days = value.int(3)
    return {
        "conv_id":          conv_id,
        "days":             days,
        "level":            value.int(7) if days else 0,
        "ending":           cmd.int(1) == 4 and days > 0,
        "lit_until":        value.int(11),
        "deadline":         value.int(12),
        "restorable_until": value.int(5),
        "time":             m.int(10),
    }


def streak_now(streak: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    lit_until, deadline = streak["lit_until"], streak["deadline"]
    if streak["days"] <= 0:
        status = "lost"
    elif lit_until <= 0 or now < lit_until:
        status = "lit"
    else:
        status = "at_risk" if now < deadline else "lost"
    left = max(0, int(deadline - now)) if status != "lost" else 0
    return {**streak, "status": status, "seconds_left": left}


def fetch_streaks(cookies: dict, days: int = 3, max_pages: int = 30) -> list[dict]:
    latest: dict[str, dict] = {}
    for inbox in (INBOX_PRIVATE, INBOX_GROUPS):
        cursor = int((time.time() - days * 86400) * 1_000_000)
        for _ in range(max_pages):
            entry = f_varint(1, inbox) + f_varint(2, cursor) + f_varint(3, 50) + f_varint(4, 8)
            r = im_post("/v1/message/get_by_user_combo", CMD_BY_USER, f_bytes(1, entry), cookies)
            page = next((p for p in map(parse, r.all(1)) if p.int(1) == inbox), Message())
            for s in filter(None, map(parse_streak, page.all(2))):
                if s["time"] >= latest.get(s["conv_id"], {}).get("time", 0):
                    latest[s["conv_id"]] = s
            cursor = page.int(5)
            if not page.int(4) or not cursor:
                break
    return list(latest.values())
