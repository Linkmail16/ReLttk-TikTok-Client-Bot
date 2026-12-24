import difflib
import json

from . import im, upload
from .pb import Message, f_bytes, f_kv, f_str, f_varint, parse

DESIGNS = ("normal", "christmas", "newyear", "valentines", "ramadan")
_RAW = ("type", "content", "scene", "proto", "ext", "reference", "media", "fixes")
_OPTIONS = {
    "text": ("mentions", "quote"), "card": ("title", "signature", "design"), "poll": ("options", "multiple", "hours"),
    "gif": ("width", "height"), "sticker": (), "video": (), "profile": (), "music": (), "live": (), "invite": (),
    "photo": (), "video_file": (),
}
_MAIN = {"text": "text", "card": "text", "poll": "question", "gif": "url"}
_TYPES = {"text": 7, "video": 8, "gif": 5, "music": 22, "profile": 25, "live": 1021, "invite": 1033,
          "comment": 40, "banner": 1801, "photo": 1802, "video_file": 1803, "sticker": 1805, "card": 1814, "poll": 1825}
_BY_AWE = {0: 7, 700: 7, 703: 7, 800: 8, 810: 8, 502: 5, 103301: 1033}
_BY_KEY = {"itemId": 8, "comment_id": 40, "music_id": 22, "room_id": 1021, "invite_id": 1033, "text": 7}
_FIELDS = {1802: 4, 1803: 5, 1805: 7, 1814: 15, 1825: 25}
_INNER = {1814: {2, 101, 200}, 1825: {1, 2, 3, 4, 5, 6, 7, 8, 11, 200}}
_SCENES = {1803: "private_video", 1805: "sticker", 1814: "greeting_card", 1825: "poll_card"}
_NEEDS = {7: "text", 8: "itemId", 22: "music_id", 25: "uid", 1021: "room_id", 1033: "invite_id", 40: "comment_id"}
_ONLY_WITH = {1801: "collection", 2000: "streak_group_pet_egg_invitation"}
_REFUSED = {**dict.fromkeys((1801, 1804, 1806, 1808, 1822, 1900), "TikTok refuses it from the web"),
            1810: "the app shows it as not supported", 1813: "voice notes can't be sent from the web",
            2000: "TikTok empties it before delivering it"}
_AUTO_EXT = ("s:mentioned_users", "s:client_message_id")


def encode(value: dict) -> bytes:
    out = b""
    for field, items in value.items():
        for item in items if isinstance(items, list) else [items]:
            if isinstance(item, dict):
                out += f_bytes(field, encode(item))
            elif isinstance(item, bytes):
                out += f_bytes(field, item)
            elif isinstance(item, str):
                out += f_str(field, item)
            elif isinstance(item, int):
                out += f_varint(field, item)
            else:
                raise ValueError(f"field {field} can't be a {type(item).__name__}")
    return out


def decode(raw: bytes) -> dict:
    out: dict = {}
    for field, value in Message(raw).fields:
        value = _readable(value) if isinstance(value, bytes) else value
        if field not in out:
            out[field] = value
        elif isinstance(out[field], list):
            out[field].append(value)
        else:
            out[field] = [out[field], value]
    return out


def _readable(raw: bytes):
    try:
        text = raw.decode()
    except UnicodeDecodeError:
        text = None
    if text is not None and not all(c >= " " or c in "\t\r\n" for c in text):
        text = None
    if text is None or text.startswith("\n"):
        try:
            fields = decode(raw)
            if fields and encode(fields) == raw:
                return fields
        except ValueError:
            pass
    return raw if text is None else text


def _numbered(value, where: str):
    if isinstance(value, list):
        return [_numbered(v, where) for v in value]
    if not isinstance(value, dict):
        return value
    if not all(str(k).isdecimal() and int(k) > 0 for k in value):
        raise ValueError(f"the fields of {where} must be numbers, like {{15: {{2: {{1: 'hi'}}}}}}")
    return {int(k): _numbered(v, f"{where}.{k}") for k, v in value.items() if v is not None}


def _closest(name: str, known, what: str, fixes: list[str]) -> str:
    if name in known:
        return name
    near = difflib.get_close_matches(str(name).lower(), known, 1, 0.75)
    if not near:
        raise ValueError(f"unknown {what}: {name}. Use: {', '.join(known) or 'none'}")
    fixes.append(f"{name}: changed to {near[0]}")
    return near[0]


def read(content, fixes: list[str]) -> tuple[str, object, dict]:
    if isinstance(content, str):
        content = {"text": content}
    if not isinstance(content, dict) or not content:
        raise ValueError("the message must be a text or a dictionary, like {'card': 'hi'}")
    if any(k in content for k in ("type", "proto", "content", "scene")):
        return "raw", {_closest(k, _RAW, "part", fixes): v for k, v in content.items()}, {}
    kinds = [k for k in content if k in _OPTIONS]
    if not kinds:
        kinds = [next((k for k in content if difflib.get_close_matches(str(k).lower(), _OPTIONS, 1, 0.75)), next(iter(content)))]
    if len(kinds) > 1:
        raise ValueError(f"send only one of: {', '.join(kinds)}")
    kind = _closest(kinds[0], tuple(_OPTIONS), "kind of message", fixes)
    value, options = content[kinds[0]], {k: v for k, v in content.items() if k != kinds[0]}
    main = _MAIN.get(kind)
    if main and isinstance(value, dict):
        options = {**value, **options}
        value = ""
    known = (*((main,) if main else ()), *_OPTIONS[kind])
    options = {_closest(k, known, f"option of {kind}", fixes): v for k, v in options.items() if v is not None}
    return kind, options.pop(main, "") or value, options


def _poll(value, o: dict, own_uid: str) -> bytes:
    options, hours = o.get("options"), o.get("hours", 24)
    if not isinstance(options, (list, tuple)):
        raise ValueError("a poll needs options, in a list")
    if isinstance(hours, bool) or not isinstance(hours, (int, float)) or int(hours * 3600) <= 0:
        raise ValueError("hours must be a number, and more than 0")
    return im.poll_body("", 0, str(value), [str(x) for x in options], bool(o.get("multiple")), int(hours * 3600), own_uid or "0", "")


def _sticker(value) -> bytes:
    card = value.get("sticker_card", "") if isinstance(value, dict) else str(value)
    if ":" not in card:
        raise ValueError("give a sticker message, or its sticker_card")
    return im.sticker_body("", 0, card, "")


def _gif(value, o: dict) -> bytes:
    if not str(value).startswith("https://"):
        raise ValueError("the GIF needs an https address")
    return im.gif_body("", 0, str(value), int(o.get("width", 200)), int(o.get("height", 200)), "")


def build(kind: str, value, options: dict, own_uid: str, fixes: list[str]) -> dict:
    o = options
    body = {
        "text": lambda: im.text_body("", 0, str(value), "", o.get("quote"), None, o.get("mentions")),
        "card": lambda: im.card_body("", 0, str(value), str(o.get("title", "")), str(o.get("signature", "")),
                                     str(o.get("design", "normal")), ""),
        "poll": lambda: _poll(value, o, own_uid),
        "gif": lambda: _gif(value, o),
        "sticker": lambda: _sticker(value),
        "video": lambda: im.video_body("", 0, value, ""),
        "profile": lambda: im.profile_body("", 0, value, ""),
        "music": lambda: im.music_body("", 0, value, ""),
        "live": lambda: im.live_body("", 0, value, ""),
        "invite": lambda: im.invite_body("", 0, *value, ""),
        "photo": lambda: upload.photo_body("", 0, value, ""),
        "video_file": lambda: upload.video_body("", 0, value, ""),
    }[kind]()
    return repair(_describe(body), own_uid, fixes)


def _describe(body: bytes) -> dict:
    m = parse(body)
    message = {"type": m.int(6), "content": json.loads(m.str(4) or '""'), "scene": m.str(14), "proto": decode(m.bytes(13)),
               "ext": {k: v for k, v in m.kv(5).items() if k not in _AUTO_EXT}}
    for name, field in (("reference", 11), ("media", 17)):
        if m.bytes(field):
            message[name] = decode(m.bytes(field))
    return message


def plain(given: dict) -> dict:
    kind = given.get("type")
    kind = _TYPES.get(kind, kind)
    if isinstance(kind, str) and kind.isdecimal():
        kind = int(kind)
    if kind is not None and (not isinstance(kind, int) or isinstance(kind, bool)):
        raise ValueError(f"unknown type: {kind}. Use a number or one of: {', '.join(_TYPES)}")
    content = given.get("content") or ""
    if isinstance(content, str) and content.lstrip().startswith("{"):
        try:
            content = json.loads(content)
        except ValueError:
            raise ValueError("the content isn't valid JSON") from None
    if not isinstance(content, (dict, str)):
        raise ValueError("the content must be a dictionary or a text")
    message = {"type": kind, "content": content, "scene": str(given.get("scene") or ""),
               "ext": {str(k): str(v) for k, v in (given.get("ext") or {}).items() if k not in _AUTO_EXT}}
    for name in ("proto", "reference", "media"):
        value = given.get(name) or {}
        if not isinstance(value, dict):
            raise ValueError(f"{name} must be a dictionary of fields")
        if value or name == "proto":
            message[name] = _numbered(value, name)
    return {**message, "fixes": []}


def _guess(content, scene: str, proto: dict) -> int | None:
    found = next((t for t, field in _FIELDS.items() if field in proto), None)
    found = found or next((t for t, name in _SCENES.items() if name == scene), None)
    if found or not isinstance(content, dict):
        return found or (7 if content else None)
    if str(content.get("aweType", "")).isdecimal() and int(content["aweType"]) in _BY_AWE:
        return _BY_AWE[int(content["aweType"])]
    return next((t for key, t in _BY_KEY.items() if key in content), None)


def _text_of(value) -> str:
    while isinstance(value, (dict, list)):
        value = value.get(1, value.get(2, "")) if isinstance(value, dict) else (value or [""])[0]
    return str(value)


def _template(kind: int, content: dict, proto: dict, own_uid: str) -> dict | None:
    if kind == 1825:
        poll = proto.get(25) if isinstance(proto.get(25), dict) else {}
        seconds = poll.get(8) if isinstance(poll.get(8), int) and poll.get(8) > 0 else 86400
        body = im.poll_body("", 0, _text_of(poll.get(3, "")), ["", ""], False, seconds, own_uid or "0", "")
    elif kind == 5:
        url = content.get("url", "")
        url = next(iter(url.get("url_list") or [""]), "") if isinstance(url, dict) else url
        body = im.gif_body("", 0, str(url), 200, 200, "")
    else:
        make = {7: lambda: im.text_body("", 0, "", ""), 8: lambda: im.video_body("", 0, {}, ""),
                22: lambda: im.music_body("", 0, {"id": ""}, ""), 25: lambda: im.profile_body("", 0, {"uniqueId": ""}, ""),
                1021: lambda: im.live_body("", 0, {"uniqueId": "", "roomId": ""}, ""),
                1814: lambda: im.card_body("", 0, "", "", "", "normal", "")}.get(kind)
        if not make:
            return None
        body = make()
    return _describe(body)


def _fit(want, got, where: str, fixes: list[str], position: int = 0):
    if isinstance(want, list):
        if not isinstance(got, (list, tuple)):
            fixes.append(f"{where}: put in a list")
            got = [got]
        return [_fit(want[0], g, f"{where}[{i}]", fixes, i) for i, g in enumerate(got, 1)] if want else list(got)
    if isinstance(want, dict):
        if not isinstance(got, dict):
            key = "url_list" if "url_list" in want else next(k for k, v in want.items() if not isinstance(v, int))
            fixes.append(f"{where}: moved to {where}.{key}")
            got = {key: got}
        if position and 1 in want and 1 not in got:
            got = {1: position, **got}
        for key in want:
            if got.get(key) is None:
                fixes.append(f"{where}.{key}: added")
        return {**want, **{k: _fit(want[k], v, f"{where}.{k}", fixes) if k in want else v
                           for k, v in got.items() if v is not None}}
    if isinstance(got, (dict, list, tuple, bytes)):
        raise ValueError(f"{where} must be a {'number' if isinstance(want, int) else 'text'}")
    if isinstance(want, int) and not isinstance(got, int):
        if not str(got).isdecimal():
            raise ValueError(f"{where} must be a number")
        fixes.append(f"{where}: changed to a number")
        return int(got)
    if isinstance(want, str) and not isinstance(got, str):
        fixes.append(f"{where}: changed to a text")
        return str(got)
    return got


def repair(given: dict, own_uid: str, fixes: list[str]) -> dict:
    message = plain(given)
    kind, content, proto = message["type"], message["content"], message["proto"]
    guess = _guess(content, message["scene"], proto)
    field = _FIELDS.get(kind)
    if kind in _INNER and proto and field not in proto and set(proto) <= _INNER[kind]:
        fixes.append(f"proto: moved to proto.{field}")
        proto = {field: proto}
    elif kind is None:
        if guess is None:
            raise ValueError(f"the message needs a type: a number or one of {', '.join(_TYPES)}")
        fixes.append(f"type: {guess} added")
        kind = guess
    elif kind in _BY_AWE and kind != _BY_AWE[kind]:
        fixes.append(f"type: {kind} changed to {_BY_AWE[kind]}")
        if isinstance(content, dict):
            content = {"aweType": kind, **content}
        kind = _BY_AWE[kind]
    elif guess and guess != kind and (kind in _FIELDS or guess in _FIELDS) and any(f in proto for f in _FIELDS.values()):
        fixes.append(f"type: {kind} changed to {guess}")
        kind = guess
    if kind in _REFUSED and message["scene"] != _ONLY_WITH.get(kind):
        raise ValueError(f"messages of type {kind} don't work: {_REFUSED[kind]}")
    field = _FIELDS.get(kind)
    scene = message["scene"]
    if kind in _SCENES and (not scene or kind != 1805) and scene != _SCENES[kind]:
        fixes.append(f"scene: {scene + ' changed to ' if scene else ''}{_SCENES[kind]}{'' if scene else ' added'}")
        message["scene"] = _SCENES[kind]
    if field and field not in proto:
        raise ValueError(f"messages of type {kind} need their content in proto, field {field}")
    if not field and isinstance(content, str):
        if kind == 7:
            content = {"text": content}
        elif kind in _NEEDS or kind == 5:
            raise ValueError(f"messages of type {kind} need a dictionary in content")
    if kind == 40 and isinstance(content, dict) and "aweType" in content:
        fixes.append("content.aweType: removed")
        content = {k: v for k, v in content.items() if k != "aweType"}
    template = _template(kind, content if isinstance(content, dict) else {}, proto, own_uid)
    if template:
        message["ext"] = {**template["ext"], **message["ext"]}
        if field:
            proto = _fit(template["proto"], proto, "proto", fixes)
        else:
            content = _fit(template["content"], content, "content", fixes)
    _check(kind, content, proto, fixes)
    return {**message, "type": kind, "content": content, "proto": proto, "fixes": fixes}


def _check(kind: int, content, proto: dict, fixes: list[str]):
    if kind == 1814:
        card = proto[15][2]
        if not card[1].strip():
            raise ValueError("the card needs a text (proto.15.2.1)")
        near = difflib.get_close_matches(card[5].lower(), DESIGNS, 1, 0.75)
        if near and card[5] != near[0]:
            fixes.append(f"design: {card[5]} changed to {near[0]}")
            card[5] = near[0]
    elif kind == 1825:
        poll = proto[25]
        if not _text_of(poll[3]).strip() or len(poll[4]) < 2 or not all(_text_of(o[2]).strip() for o in poll[4]):
            raise ValueError("a poll needs a question (proto.25.3) and at least two options (proto.25.4)")
    elif kind == 5:
        if not all(str(u).startswith("https://") for u in content["url"]["url_list"] or [""]):
            raise ValueError("the GIF needs an https address")
    elif kind in _NEEDS and not str(content.get(_NEEDS[kind]) or "").strip():
        raise ValueError(f"the content needs {_NEEDS[kind]}")


def message_body(message: dict, conv_id: str, short_id: int, client_id: str) -> bytes:
    body = im._send_body(conv_id, short_id, message["content"], message["type"], client_id)
    body += b"".join(f_kv(5, k, v) for k, v in message["ext"].items())
    for name, field in (("reference", 11), ("proto", 13)):
        if message.get(name):
            body += f_bytes(field, encode(message[name]))
    if message["scene"]:
        body += f_str(14, message["scene"])
    return body + f_bytes(17, encode(message["media"])) if message.get("media") else body
