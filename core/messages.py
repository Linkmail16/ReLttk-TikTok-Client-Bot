import base64
import json
import re

from .im import conv_type_of, parse_background, peer_of
from .pb import Message, f_bytes, parse, read_varint

_STICKER_URL = re.compile(rb"https://[A-Za-z0-9\-._~/:@!$&'()*+,;=%?]+")
_DURATION = re.compile(r"(\d+):(\d\d)")

_KINDS = {
    800: "video", 810: "photo", 1802: "image", 1803: "video_message", 1805: "sticker", 1813: "voice", 22: "music",
    25: "profile", 1021: "live", 1025: "story", 40: "comment", 1814: "card", 1823: "call",
    1825: "poll", 2000: "app_card", 502: "gif", 103301: "group_invite",
    15: "unsupported",
}
_CALL_STATUS = {14: "ended", 7: "interrupted", 9: "missed", 10: "cancelled", 11: "cancelled"}


def proto_to_dict(data: bytes, depth: int = 0) -> dict:
    if depth > 10:
        return {}
    result: dict = {}
    pos = 0
    while pos < len(data):
        if data[pos] == 0:
            pos += 1
            continue
        try:
            tag, pos = read_varint(data, pos)
            wire = tag & 7
            if wire == 0:
                value, pos = read_varint(data, pos)
            elif wire == 2:
                size, pos = read_varint(data, pos)
                if pos + size > len(data):
                    break
                raw = data[pos:pos + size]
                pos += size
                value = _printable(raw)
                if value is None:
                    value = (proto_to_dict(raw, depth + 1) if len(raw) > 2 else {}) or raw.hex()
            elif wire in (1, 5):
                pos += 8 if wire == 1 else 4
                continue
            else:
                break
        except ValueError:
            break
        key = str(tag >> 3)
        if key in result:
            if not isinstance(result[key], list):
                result[key] = [result[key]]
            result[key].append(value)
        else:
            result[key] = value
    return result


def _printable(raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if all(c >= " " or c in "\t\n\r" for c in text) else None


_HALF_EMOJI = re.compile(r"\\u[dD][89a-fA-F]")


def _whole_text(obj):
    text = json.dumps(obj, ensure_ascii=False)
    return json.loads(text.encode("utf-16", "surrogatepass").decode("utf-16", "replace"))


def _json(raw) -> dict:
    try:
        obj = json.loads(raw)
        if isinstance(raw, str) and _HALF_EMOJI.search(raw):
            obj = _whole_text(obj)
    except (ValueError, TypeError, RecursionError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _dicts(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _url(obj: dict, key: str) -> str:
    urls = (obj.get(key) or {}).get("url_list") if isinstance(obj.get(key), dict) else None
    return urls[0] if urls else ""


def _find_kv(buf: bytes, prefix: str = "a:", depth: int = 0) -> dict:
    m = parse(buf)
    if m.str(1).startswith(prefix):
        return {m.str(1): m.str(2)}
    out: dict = {}
    if depth < 8:
        for _, v in m.fields:
            if isinstance(v, bytes) and len(v) > 4:
                out.update(_find_kv(v, prefix, depth + 1))
    return out


def _sticker_url(raw: bytes) -> str:
    urls = [u.decode("latin-1") for u in _STICKER_URL.findall(raw)]
    return next((u for u in urls if "ibyteimg" in u or "tiktokcdn" in u), "")


def _sticker_card(card: Message, scene: str) -> str:
    parts = b"".join(f_bytes(n, v) for n, v in card.fields if n in (1, 2, 4, 200) and isinstance(v, bytes))
    return f"{scene or 'sticker'}:{base64.b64encode(parts).decode()}" if card.bytes(1) else ""


def _picture(m: Message) -> dict:
    urls = m.all(2)
    return {"url": urls[0].decode("utf-8", "replace") if urls else "", "key": m.str(6),
            "width": m.msg(5).int(1), "height": m.msg(5).int(2)}


_GROUP_EVENTS = {
    103101: "created", 103102: "removed", 103103: "admin", 103104: "left", 103105: "added",
    103106: "renamed", 103107: "stranger", 103108: "name_reset", 103109: "safety", 103110: "safety",
    103111: "removed", 103112: "created", 103114: "hidden",
}


def _people(users) -> list[dict]:
    return [{"uid": str(u.get("uid", "")), "nickname": u.get("nickname", ""), "sec_uid": u.get("sec_uid", "")}
            for u in _dicts(users)]


def _names(people: list[dict], own_uid: str, limit: int = 10) -> str:
    names = ["you" if own_uid and p["uid"] == own_uid else p["nickname"] or p["uid"] for p in people]
    if len(names) > limit:
        names = names[:limit] + [f"{len(names) - limit} more"]
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def _group_event(obj: dict, own_uid: str) -> dict:
    code = obj.get("aweType")
    kind = _GROUP_EVENTS.get(code, "other")
    actors, targets = _people(obj.get("subject_users")), _people(obj.get("object_users"))
    if code in (103103, 103111):
        actors, targets = [], actors
    name = str(obj.get("group_name", "")).replace("\u2068", "").replace("\u2069", "").strip()
    who = _names(actors, own_uid, obj.get("max_display_subject_users") or 10) or "someone"
    whom = _names(targets, own_uid, 3 if code == 103112 else obj.get("max_display_object_users") or 10)
    several = len(actors) > 1 or who == "you"
    they = len(targets) > 1 or whom == "you"
    text = {
        "created":    f"{who} created the group" + (f" and added {whom}" if whom else ""),
        "removed":    f"{who} removed {whom} from the group" if actors else f"{whom} {'were' if they else 'was'} removed from the group",
        "admin":      f"{whom} {'are now admins' if len(targets) > 1 else 'are now an admin' if they else 'is now an admin'}",
        "left":       f"{who} left the group",
        "added":      f"{who} added {whom} to the group",
        "renamed":    f"{who} renamed the group to \"{name}\"",
        "stranger":   f"{who} {'are' if several else 'is'} not friends with anyone in this group",
        "name_reset": "the group name was reset because it broke the Community Guidelines",
        "safety":     "TikTok safety notice",
    }.get(kind, f"{who} updated the group" if actors else "group activity")
    return {"type": kind, "actors": actors, "targets": targets, "group_name": name, "text": text}


_NOTICE_WORDS = [(kind, re.compile(words, re.I)) for kind, words in (
    ("description", r"descri[pç]|beschreibung|deskripsi"),
    ("photo",       r"\bfoto|photo|picture|avatar|gruppenbild"),
    ("renamed",     r"\bnombre|\bname|\bnome\b|\bnom\b|\bnama\b"),
    ("owner",       r"titular|\bowner|propietari|proprietári|propriétaire|besitzer|\bdono\b"),
    ("demoted",     r"(ya no|no longer|não é mais|plus|nicht mehr|non è più).*admin|admin.*(plus|nicht mehr)"),
    ("admin",       r"admin"),
    ("created",     r"\bcre(ó|ado|ated|ou|ato)\b|\bcréé|erstellt|membuat"),
    ("joined",      r"\bunid|\bunió|joined|\bentrou|rejoint|beigetreten|bergabung"),
    ("added",       r"añadi|agreg|\badded|adicion|ajout|hinzugef|aggiunt|menambah"),
    ("removed",     r"elimin|expuls|removed|remov|retiré|entfernt|rimoss|mengeluarkan"),
    ("left",        r"abandon|\bsali|\bleft\b|\bsaiu|quitté|verlassen|keluar"),
)]
_PROFILE_LINK = re.compile(r"user/profile/(\d+)")


def _group_notice(obj: dict, sender: str) -> dict | None:
    people = []
    for t in _dicts(obj.get("template")):
        found = _PROFILE_LINK.search(str(t.get("link", "")))
        if found:
            people.append({"uid": found.group(1), "nickname": t.get("name", ""), "sec_uid": ""})
    if not people:
        return None
    tips = str(obj["tips"])
    kind = next((k for k, words in _NOTICE_WORDS if words.search(tips)), "other")
    actors = [p for p in people if p["uid"] == sender] or people[:1]
    targets = [p for p in people if p not in actors]
    if kind in ("removed", "owner", "admin", "demoted") and not targets:
        actors, targets = [], actors
    return {"type": kind, "actors": actors, "targets": targets, "group_name": "", "text": _system_text(obj)}


def _system_text(obj: dict) -> str:
    text = str(obj["tips"])
    for t in _dicts(obj.get("template")):
        name = str(t.get("name", "")).strip()
        text = text.replace("{{%s}}" % t.get("key"), "" if name == "." else name)
    return " ".join(text.split())


def _hidden_from(ext: dict, own_uid: str) -> bool:
    if not own_uid:
        return False
    only, never = (re.split(r"[,; ]+", ext.get(k, "")) for k in ("s:visible", "s:invisible"))
    return (any(only) and own_uid not in only) or own_uid in never


_USER_CONTENT = (5, 7, 8, 22, 25, 1021)


def parse_message(body: bytes, own_uid: str = "") -> dict | None:
    m = parse(body)
    if not m.str(1) or not m.int(3):
        return None
    obj = _json(m.str(8))
    try:
        return _parse_message(body, m, obj, own_uid)
    except Exception:
        return _parse_message(body, m, {}, own_uid)


def _parse_message(body: bytes, m: Message, obj: dict, own_uid: str) -> dict:
    conv_id, raw_content, ext = m.str(1), m.str(8), m.kv(9)
    content_type = m.int(6)
    awe = obj.get("aweType", content_type)
    if not isinstance(awe, int) or not 0 <= awe < 2**31:
        awe = content_type
    from_user = content_type in _USER_CONTENT
    if from_user and 100000 <= awe != 103301:
        awe = content_type
    card = m.msg(20)
    mentioned = re.findall(r"\d+", ext.get("a:mentioned_uids") or ext.get("s:mentioned_users") or "")

    msg = {
        "conv_id":     conv_id,
        "sender_id":   str(m.int(7)),
        "is_group":    conv_type_of(conv_id) == 2,
        "kind":        _KINDS.get(awe, "text"),
        "text":        str(obj.get("text") or "").replace("\u2068", "").replace("\u2069", ""),
        "sec_uid":     m.str(14),
        "msg_id":      str(m.int(4)),
        "msg_type":    m.int(3),
        "server_id":   str(m.int(3)),
        "client_msg_id": ext.get("s:client_message_id", "").lower(),
        "conv_short_id": m.int(5),
        "content_type": content_type,
        "content":     raw_content,
        "awe_type":    awe,
        "time":        m.int(10),
        "bubble":      str(m.msg(26, 7).int(1) or ""),
        "own":         bool(own_uid) and str(m.int(7)) == own_uid,
        "mentions":    mentioned, "mentions_me": bool(own_uid) and own_uid in mentioned, "mentions_all": "0" in mentioned,
        "video_id": "", "video_creator": "", "music_id": "", "music_title": "",
        "sticker_id": "", "sticker_type": 0, "sticker_origin_video_id": "",
        "sticker_creator_uid": "", "sticker_url": "", "sticker_card": "", "voice_id": "", "voice_duration": "",
        "image_url": "", "image_key": "", "image_width": 0, "image_height": 0,
        "video_url": "", "video_duration": 0,
        "live_room_id": "", "live_owner_id": "", "live_owner_name": "",
        "comment_text": "", "comment_video_id": "", "comment_author_name": "", "comment_sticker_url": "",
        "profile_uid": "", "profile_sec_uid": "", "profile_name": "", "profile_username": "",
        "story_item_id": "", "story_uid": "", "story_title": "", "greeting_card_text": "",
        "greeting_card_title": "", "greeting_card_signature": "", "greeting_card_design": "",
        "call_status": "", "call_duration": 0, "poll": None, "card_type": "", "group_invite": None,
        "group_event": None, "group_command": 0, "group_added": [], "group_removed": [],
        "quoted_msg_id": 0, "quoted_uid": "", "quoted_sec_uid": "", "quoted_awe_type": 0,
        "quoted_text": "", "quoted_video_id": "", "quoted_video_uid": "",
        "quoted_sticker_id": "", "quoted_sticker_url": "",
        "visible_to":  re.findall(r"\d+", ext.get("s:visible", "")),
        "hidden_from": re.findall(r"\d+", ext.get("s:invisible", "")),
        "reactions":   _reactions(m),
        "proto":       proto_to_dict(body),
    }

    if content_type < 50000 and _hidden_from(ext, own_uid):
        msg["kind"] = "hidden"
    elif content_type < 50000 and ext.get("s:is_recalled") == "1":
        msg.update(kind="recalled", text="", content="")
    elif content_type >= 50000:
        msg.update(kind="command", group_command=obj.get("command_type", 0) if content_type == 50001 else 0)
    elif awe == 1 and b"share_video_story" in body:
        story = obj if obj.get("itemId") else _embedded_json(body, b'{"aweType"')
        if story.get("itemId"):
            msg.update(kind="story", awe_type=1025, story_item_id=str(story["itemId"]),
                       story_uid=str(story.get("uid", "")), story_title=story.get("content_name", ""))
    elif "tips" in obj and not from_user:
        msg.update(kind="system", text=_system_text(obj))
        event = _group_notice(obj, msg["sender_id"]) if msg["is_group"] else None
        if event:
            _set_group_event(msg, event)
    elif awe == 103301:
        group = obj.get("group") or {}
        msg.update(text=f"{obj.get('inviter_name', '')} invited you to {group.get('name', '')}".strip(),
                   group_invite={"invite_id": obj.get("invite_id", ""), "conv_id": str(group.get("conversation_id", "")),
                                 "name": group.get("name", ""), "member_count": group.get("group_size", 0),
                                 "avatar": group.get("avatar_url", ""), "inviter": obj.get("inviter_name", "")})
    elif awe == 502:
        msg.update(sticker_url=_url(obj, "url"), sticker_id=str(obj.get("sticker_id", "")))
    elif awe >= 100000:
        _set_group_event(msg, _group_event(obj, own_uid))
    elif awe in (800, 810):
        msg.update(video_id=str(obj.get("itemId", "")), video_creator=str(obj.get("uid", "")))
    elif awe == 22:
        msg.update(music_id=str(obj.get("music_id", "")), music_title=obj.get("title", ""))
    elif awe == 25:
        msg.update(profile_uid=str(obj.get("uid", "")), profile_sec_uid=obj.get("secUID", ""),
                   profile_name=obj.get("name", ""), profile_username=obj.get("desc", ""))
    elif awe == 40:
        images = obj.get("comment_image_list") or [{}]
        msg.update(comment_text=obj.get("comment", ""), comment_video_id=str(obj.get("aweme_id", "")),
                   comment_author_name=obj.get("author_name", ""),
                   comment_sticker_url=next(iter(images[0].get("url_list") or []), ""))
    elif awe == 1021:
        msg.update(live_room_id=str(obj.get("room_id", "")), live_owner_id=str(obj.get("room_owner_id", "")),
                   live_owner_name=obj.get("room_owner_name", ""))
    elif awe == 1802:
        full, thumb = _picture(card.msg(4, 1)), _picture(card.msg(4, 2))
        pic = full if full["url"] else thumb
        if not pic["url"]:
            media = m.msg(24)
            files = {f.str(1): f for f in map(parse, media.all(20))}
            file = files.get("full") or files.get("preview") or Message()
            pic = {"url": file.str(2), "key": media.str(3)}
            full.update(width=full["width"] or file.int(20), height=full["height"] or file.int(21))
        msg.update(image_url=pic["url"], image_key=pic["key"] or full["key"],
                   image_width=full["width"], image_height=full["height"])
    elif awe == 1803:
        play = next((f for f in map(parse, m.msg(24).all(20)) if f.str(1) == "play"), Message())
        msg.update(video_url=play.str(2), video_duration=play.int(22) // 1000)
    elif awe == 1805:
        meta = _find_kv(m.bytes(20))
        kind = meta.get("a:sticker_type", "")
        msg.update(sticker_url=card.msg(7, 1).str(2) or _sticker_url(body),
                   sticker_id=meta.get("a:sticker_id", ""),
                   sticker_type=int(kind) if kind.isdecimal() else 0,
                   sticker_origin_video_id=meta.get("a:origin_video_id", ""),
                   sticker_creator_uid=meta.get("a:sticker_creator_user_id", ""),
                   sticker_card=_sticker_card(card.msg(7), m.str(21)))
    elif awe == 1813:
        found = _DURATION.search(card.msg(14, 102, 3).str(1))
        msg.update(voice_id=m.msg(24).str(1), voice_duration=found.group(0) if found else "")
    elif awe == 1814:
        written = card.msg(15, 2)
        msg.update(greeting_card_text=written.str(1) or _greeting_text(body),
                   greeting_card_title=written.str(2), greeting_card_signature=written.str(3),
                   greeting_card_design=written.str(5))
    elif awe == 1825:
        poll = card.msg(25)
        options = [{"id": o.int(1), "text": o.msg(2).str(1)} for o in map(parse, poll.all(4))]
        msg.update(text=poll.msg(3).str(1),
                   poll={"id": str(poll.int(1)), "question": poll.msg(3).str(1), "options": options,
                         "ends_at": poll.int(7)})
    elif awe == 2000:
        inner = card.msg(101)
        msg.update(card_type=inner.msg(1).str(1), text=inner.msg(11, 1 if msg["own"] else 2).str(1).lstrip(": "))
    elif awe == 1823:
        call = card.msg(23)
        texts = call.msg(4)
        status = call.int(2)
        state = _CALL_STATUS.get(status, "")
        msg.update(text=texts.msg(1 if msg["own"] else 2).str(1) or texts.msg(3).str(1) or "[call]",
                   call_status="missed" if state == "cancelled" and not msg["own"] else state,
                   call_duration=call.int(3) // 1000 if status in (7, 14) else 0)

    if msg["kind"] == "text" and not msg["text"]:
        msg["kind"] = "unsupported"
    quote = m.msg(18)
    if quote:
        _add_quote(msg, quote, body)
    return msg


def _set_group_event(msg: dict, event: dict):
    uids = [p["uid"] for p in event["targets"]]
    msg.update(kind="hidden" if event["type"] == "hidden" else "group_event", text=event["text"], group_event=event,
               group_added=uids if event["type"] == "added" else [],
               group_removed=uids if event["type"] == "removed" else [])


def _add_quote(msg: dict, quote: Message, body: bytes):
    ref = _json(quote.str(2))
    inner = _json(ref.get("content")) or _json(ref.get("refmsg_content"))
    msg.update(
        quoted_msg_id=quote.int(1),
        quoted_uid=str(ref.get("refmsg_uid", "")),
        quoted_sec_uid=ref.get("refmsg_sec_uid", ""),
        quoted_awe_type=inner.get("aweType") or ref.get("refmsg_type", 0),
        quoted_text=inner.get("text", ""),
        quoted_video_id=str(inner.get("itemId", "")),
        quoted_video_uid=str(inner.get("uid", "")),
        quoted_sticker_id=str(inner.get("stickerId", "")),
    )
    if msg["quoted_awe_type"] == 1805:
        msg["quoted_sticker_url"] = _sticker_url(body)


def _emoji(key: str) -> str:
    return "❤️" if key in ("love", "❤") else key


def _reactions(m: Message) -> list[dict]:
    raw: dict[str, set[str]] = {}
    for entry in map(parse, m.all(15)):
        if entry.str(1).startswith("e:"):
            raw[entry.str(1)[2:]] = {str(parse(u).int(1)) for u in entry.msg(2).all(1)}
    others = set().union(*(who for key, who in raw.items() if key != "love"))
    users: dict[str, set[str]] = {}
    for key, who in raw.items():
        who = who - others if key == "love" else who
        if who:
            users.setdefault(_emoji(key), set()).update(who)
    return [{"emoji": e, "users": sorted(u)} for e, u in users.items()]


def _embedded_json(raw: bytes, marker: bytes) -> dict:
    start = raw.find(marker)
    if start == -1:
        return {}
    try:
        return _whole_text(json.JSONDecoder().raw_decode(raw[start:].decode("utf-8", "replace"))[0])
    except (ValueError, RecursionError):
        return {}


def _greeting_text(raw: bytes) -> str:
    m = re.search(rb'\xa2\x01[\x80-\xff][\x00-\xff]\x7a[\x80-\xff][\x00-\xff]\x12.([\x0a])(.)([\x20-\x7e\xc0-\xff].{0,250})', raw)
    return m.group(3)[:m.group(2)[0]].decode("utf-8", "replace") if m else ""


_ROLE_NAMES = {0: "member", 1: "owner", 2: "admin"}
_GROUP_SETTINGS = {"a:audit_switch": "join_approval", "a:invite_link_switch": "invite_link"}


def parse_group_sync(body: bytes) -> dict:
    ext, content = parse(body).kv(9), _json(parse(body).str(8))
    try:
        members = json.loads(ext.get("s:sync_update_mbr_info_list") or "[]") or []
    except ValueError:
        members = []
    core = _json(ext.get("s:sync_update_core_ext"))
    background = None
    for field in _json(ext.get("s:sync_update_core_biz_ext")).get("fields") or []:
        if field.get("field_id") == 3:
            try:
                background = parse_background(parse(base64.b64decode(field.get("conv_ext") or "")))
            except ValueError:
                pass
    return {
        "roles":    {str(m["MemberId"]): _ROLE_NAMES.get(m.get("Privilege"), "member")
                     for m in members if m.get("MemberId") and "Privilege" in m},
        "removed":  [str(u) for u in content.get("removed_participant") or []],
        "settings": {name: core[key] == "1" for key, name in _GROUP_SETTINGS.items() if key in core},
        "background": background,
    }


def parse_join_request(body: bytes) -> dict | None:
    m = parse(body)
    obj = _json(m.str(8))
    if m.int(6) not in (90001, 90002) or not obj.get("user_id"):
        return None
    return {"request_id": str(obj.get("apply_id", "")), "uid": str(obj["user_id"]),
            "sec_uid": obj.get("sec_uid", ""),
            "status": {1: "pending", 2: "approved", 3: "denied"}.get(obj.get("apply_status"), "closed")}


def parse_pin(body: bytes) -> dict | None:
    m = parse(body)
    obj = _json(m.str(8)) if m.int(6) == 1 else {}
    template = next(iter(_dicts(obj.get("template"))), {})
    extra = template.get("extra")
    key = str(extra.get("starling_key", "")) if isinstance(extra, dict) else ""
    found = _PROFILE_LINK.search(str(template.get("link", "")))
    if not key.startswith("dm_pin") or not found or not obj.get("target_message_id"):
        return None
    return {"conv_id": m.str(1), "is_group": conv_type_of(m.str(1)) == 2, "sender_id": found.group(1),
            "server_id": str(obj["target_message_id"]), "text": _system_text(obj), "time": m.int(10)}


def parse_card_opened(body: bytes, own_uid: str) -> dict | None:
    m = parse(body)
    if m.int(6) != 1 or not m.str(21).startswith("greeting_card") or not own_uid or str(m.int(7)) != own_uid:
        return None
    target = str(_json(m.str(8)).get("target_message_id") or "")
    if not target or _hidden_from(m.kv(9), own_uid):
        return None
    group = conv_type_of(m.str(1)) == 2
    return {"conv_id": m.str(1), "is_group": group, "server_id": target, "notice_id": str(m.int(3)), "time": m.int(10),
            "sender_id": "" if group else peer_of(m.str(1), own_uid)}


def parse_join_list(body: Message) -> list[dict]:
    return [{"request_id": str(r.int(5)), "uid": str(r.int(1)), "sec_uid": r.str(9), "time": r.int(6),
             "invited_by": str(r.int(10) or "")} for r in map(parse, body.all(1)) if r.int(4) == 1]


def parse_poll_vote(body: bytes, own_uid: str) -> dict | None:
    m = parse(body)
    ext = m.kv(9)
    if m.int(6) != 50023 or "s:from_mt_sync" in ext or _hidden_from(ext, own_uid):
        return None
    obj = _json(m.str(8))
    return {"conv_id": m.str(1), "sender_id": str(m.int(7)), "poll_id": str(obj.get("poll_id", "")),
            "server_id": ext.get("s:server_message_id") or str(obj.get("server_message_id", "")),
            "time": m.int(10)}


def parse_reaction(body: bytes, known: list[dict] | None = None) -> list[dict]:
    m = parse(body)
    ext = m.kv(9)
    change = _json(next((v for k, v in ext.items() if k.startswith("s:property_modify")), ""))
    if not change and m.int(6) != 70002:
        return []
    server_id = str(change.get("ServerMessageId") or ext.get("s:server_message_id") or 0)
    now = _reactions(m)
    base = {
        "conv_id": m.str(1), "is_group": conv_type_of(m.str(1)) == 2,
        "server_id": server_id, "msg_type": int(server_id), "reactions": now,
    }
    if change:
        changes = [c for c in change.get("Modifys") or [] if str(c.get("Key", "")).startswith("e:")]
        changes = [c for c in changes if c["Key"] != "e:love"] or changes
        unique = dict.fromkeys((_emoji(str(c["Key"])[2:]), c.get("Op", 0)) for c in changes)
        return [{**base, "sender_id": str(change.get("UserId", "")), "emoji": e, "op": op} for e, op in unique]
    if known is None:
        return []
    before = {(r["emoji"], u) for r in known for u in r["users"]}
    after = {(r["emoji"], u) for r in now for u in r["users"]}
    return ([{**base, "sender_id": u, "emoji": e, "op": 1} for e, u in sorted(before - after)] +
            [{**base, "sender_id": u, "emoji": e, "op": 0} for e, u in sorted(after - before)])


def reaction_target(body: bytes) -> str:
    m = parse(body)
    return m.kv(9).get("s:server_message_id", "") if m.int(6) == 70002 else ""


def parse_recall(body: bytes) -> dict | None:
    m = parse(body)
    ext = m.kv(9)
    if not ext.get("s:recall_uid"):
        return None
    return {
        "conv_id":       m.str(1),
        "is_group":      conv_type_of(m.str(1)) == 2,
        "sender_id":     ext["s:recall_uid"],
        "server_id":     ext.get("s:server_message_id") or str(m.int(3)),
        "client_msg_id": ext.get("s:client_message_id", "").lower(),
    }
