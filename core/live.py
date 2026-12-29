import gzip
import json
import time
import urllib.parse
import zlib

from .. import config
from . import api, http
from .http import WEB, TikTokError
from .pb import Message, f_bytes, f_str, f_varint, parse
from .signer_client import sign_gnarly, sign_webcast

_SEEN_LIMIT = 5000
_QUALITIES = ("origin", "uhd_60", "hd_60", "uhd", "hd", "sd", "ld")


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _nested(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return {}
    return _dict(value)


def _first(image) -> str:
    return next(iter(_dict(image).get("url_list") or []), "")


def streams(stream_url: dict) -> dict:
    pull = _dict(_dict(stream_url.get("live_core_sdk_data")).get("pull_data"))
    data = _dict(_nested(pull.get("stream_data")).get("data"))
    out = {}
    for quality in _QUALITIES:
        main = _dict(_dict(data.get(quality)).get("main"))
        if main.get("flv") or main.get("hls"):
            out[quality] = {"flv": main.get("flv") or "", "hls": main.get("hls") or ""}
    if not out:
        out = {k: {"flv": url, "hls": ""} for k, url in _dict(stream_url.get("flv_pull_url")).items() if url}
    return out


def parse_room(room: dict) -> dict:
    owner = _dict(room.get("owner"))
    return {"room_id": str(room.get("id_str") or room.get("id") or ""), "title": room.get("title") or "",
            "viewers": room.get("user_count") or 0, "likes": room.get("like_count") or 0, "cover": _first(room.get("cover")),
            "owner": {"uid": str(owner.get("id_str") or ""), "username": owner.get("display_id") or "",
                      "nickname": owner.get("nickname") or "", "sec_uid": owner.get("sec_uid") or ""},
            "streams": streams(_dict(room.get("stream_url")))}


def get_live(username: str, cookies: dict | None = None) -> dict | None:
    data = http.webcast("/api-live/user/room", {"sourceType": 54, "uniqueId": username.lstrip("@")},
                        cookies or config.COOKIES, host=WEB).get("data")
    user, room = _dict(_dict(data).get("user")), _dict(_dict(data).get("liveRoom"))
    if not user.get("roomId") or room.get("status") != 2:
        return None
    return parse_room({
        "id_str": user["roomId"], "title": room.get("title"), "user_count": _dict(room.get("liveRoomStats")).get("userCount"),
        "cover": {"url_list": [room.get("coverUrl") or ""]},
        "stream_url": {"live_core_sdk_data": {"pull_data": _dict(_dict(room.get("streamData")).get("pull_data"))}},
        "owner": {"id_str": user.get("id"), "nickname": user.get("nickname"), "display_id": user.get("uniqueId"),
                  "sec_uid": user.get("secUid")},
    })


def search_lives(keyword: str, cookies: dict | None = None, count: int = 12) -> list[dict]:
    def rooms(data):
        found = [parse_room(_nested(_dict(d.get("live_info")).get("raw_data"))) for d in data.get("data") or []]
        return [r for r in found if r["room_id"]]
    return api._search_pages("/api/search/live/full/", keyword, cookies, count, rooms)


def get_lives(cookies: dict | None = None, count: int = 12) -> list[dict]:
    out, before = {}, 0
    for _ in range(10):
        data = http.webcast("/webcast/feed/", {
            "channel_id": 87, "content_type": 0, "from_page": "", "is_non_personalized": 0, "max_time": before,
            "related_live_tag": "", "req_from": "live_mt_pc_web_rec_tab_refresh",
        }, cookies or config.COOKIES)
        known = len(out)
        for entry in data.get("data") or []:
            if entry.get("type") == 1:
                room = parse_room(_dict(entry.get("data")))
                out.setdefault(room["room_id"], room)
        out.pop("", None)
        before = _dict(data.get("extra")).get("max_time") or 0
        if len(out) >= count or len(out) == known or not before:
            break
    return list(out.values())[:count]


def get_gifts(room_id: str, cookies: dict | None = None) -> list[dict]:
    data = http.webcast("/webcast/gift/list/", {"room_id": room_id}, cookies or config.COOKIES)
    return [{"id": str(g.get("id") or ""), "name": g.get("name") or "", "coins": g.get("diamond_count") or 0, "image": _first(g.get("image"))}
            for g in _dict(data.get("data")).get("gifts") or [] if g.get("name")]


def send_comment(room_id: str, text: str, cookies: dict | None = None) -> str:
    if not text.strip():
        raise ValueError("the comment is empty")
    body = {"client_start_timestamp_millisecond": int(time.time() * 1000), "content": text, "emotes_with_index": "",
            "input_type": 0, "room_id": room_id}
    data = http.webcast("/webcast/room/chat/", body, cookies or config.COOKIES,
                        json.dumps(body, ensure_ascii=False, separators=(",", ":")), "application/json; charset=UTF-8", guarded=True)
    return str(_dict(data.get("data")).get("msg_id_str") or "")


def _query(room_id: str, extra: list) -> str:
    params = [
        ("version_code", "180800"), ("device_platform", "web"), ("cookie_enabled", "true"), ("screen_width", "1920"),
        ("screen_height", "1080"), ("browser_language", "es-US"), ("browser_platform", "Win32"), ("browser_name", "Mozilla"),
        ("browser_version", http.BROWSER_VERSION), ("browser_online", "true"), ("tz_name", "America/Bogota"),
        ("app_name", "tiktok_web"), ("sup_ws_ds_opt", "1"), ("webcast_language", "es"), ("ws_direct", "1"), ("aid", "1988"),
        ("live_id", "12"), ("version_code", "270000"), ("app_language", "es"), ("client_enter", "1"), ("room_id", room_id),
        ("identity", "audience"), ("history_comment_count", "6"), ("resp_content_type", "protobuf"), ("did_rule", "3"), *extra]
    return "&".join(f"{k}={urllib.parse.quote(v, safe='')}" for k, v in params)


def _push_server(room_id: str, cookies: dict) -> str:
    url = http.servers(cookies)["webcast"] + "/webcast/im/fetch/"
    query = _query(room_id, [("fetch_rule", "1"), ("last_rtt", "-1"), ("cursor", ""), ("internal_ext", "")])
    status, _, body = http.request("GET", sign_webcast(url, query, http.ms_token(cookies)),
                                   {"Origin": WEB, "Sec-Fetch-Site": "same-site"}, cookies=cookies)
    return parse(unzip(body)).str(10) if status == 200 else ""


def ws_url(room_id: str, cookies: dict) -> str:
    webcast, server = http.servers(cookies)["webcast"], ""
    if not cookies.get("ttwid"):
        http.html_page(WEB + "/live", cookies)
    if webcast != "https://webcast.tiktok.com":
        try:
            server = _push_server(room_id, cookies)
        except (TikTokError, OSError):
            pass
    if not http.is_server(server, "wss"):
        server = f"wss://webcast-ws.{webcast.removeprefix('https://webcast.')}/webcast/im/ws_proxy/ws_reuse_supplement/"
    query = _query(room_id, [("update_version_code", "2.0.0"), ("compress", "gzip"), ("last_rtt", "0"), ("heartbeat_duration", "10000")])
    return f"{server}?{query}&X-Gnarly={urllib.parse.quote(sign_gnarly(query), safe='')}"


def unzip(data: bytes) -> bytes:
    if data[:2] != b"\x1f\x8b":
        return data
    try:
        return gzip.decompress(data)
    except (OSError, EOFError, zlib.error):
        return b""


def frame(kind: str, payload: bytes, log_id: int = 0) -> bytes:
    return (f_varint(2, log_id) if log_id else b"") + f_str(6, "pb") + f_str(7, kind) + f_bytes(8, payload)


def _user(u: Message) -> dict:
    out = {"uid": str(u.int(1) or ""), "username": u.str(38), "nickname": u.str(3), "sec_uid": u.str(46),
           "avatar": u.msg(9).str(1), "level": "", "fan_club": ""}
    for badge in map(parse, u.all(64)):
        slot = {8: "level", 10: "fan_club"}.get(badge.int(3))
        if slot:
            out[slot] = out[slot] or badge.msg(23).str(4)
    return out


class Room:
    def __init__(self, room_id: str):
        self.room_id = str(room_id)
        self.viewers = self.likes = 0
        self.ended = False
        self._cursor = ""
        self._intro = False
        self._seen: dict[int, None] = {}

    def hello(self) -> list[bytes]:
        enter = (f_varint(1, int(self.room_id)) + f_varint(4, 12) + f_str(5, "audience") + f_str(6, self._cursor) +
                 f_varint(7, 0) + f_str(9, "0") + f_varint(10, 0))
        return [frame("im_enter_room", enter), self.heartbeat()]

    def heartbeat(self) -> bytes:
        return frame("hb", f_varint(1, int(self.room_id)))

    def on_frame(self, raw: bytes) -> tuple[list[dict], bytes]:
        push = parse(raw)
        kind = push.str(7)
        if kind not in ("msg", "im_enter_room_resp"):
            return [], b""
        body = parse(unzip(push.bytes(8)))
        self._cursor = body.str(2) or self._cursor
        events = []
        for m in map(parse, body.all(1)):
            payload = m.msg(2)
            common = payload.msg(1)
            msg_id = m.int(3) or common.int(2)
            if msg_id and not self._is_new(msg_id):
                continue
            event = self._read(m.str(1), payload, common)
            if event:
                events.append({"id": str(msg_id), "time": common.int(4), "text": "", "user": None, **event})
        answer = frame("ack", body.bytes(5), push.int(2)) if kind == "msg" and push.int(2) else b""
        return events, answer

    def _is_new(self, msg_id: int) -> bool:
        if msg_id in self._seen:
            return False
        self._seen[msg_id] = None
        if len(self._seen) > _SEEN_LIMIT:
            self._seen.pop(next(iter(self._seen)))
        return True

    def _read(self, method: str, p: Message, common: Message) -> dict | None:
        if method == "WebcastChatMessage":
            return {"kind": "comment", "text": p.str(3), "user": _user(p.msg(2))} if p.str(3).strip() else None
        if method == "WebcastMemberMessage" and p.int(10) == 1:
            self.viewers = p.int(3) or self.viewers
            return {"kind": "join", "user": _user(p.msg(2))}
        if method == "WebcastLikeMessage":
            self.likes = p.int(3) or self.likes
            return {"kind": "like", "count": p.int(2), "user": _user(p.msg(5))}
        if method == "WebcastGiftMessage":
            gift, user = p.msg(15), _user(p.msg(7))
            gift_id = p.int(2) or gift.int(5)
            return {"kind": "gift", "user": user, "text": common.str(7), "gift_id": str(gift_id), "gift": gift.str(16),
                    "coins": gift.int(12), "count": max(p.int(5), 1), "done": gift.int(11) != 1 or p.int(9) == 1,
                    "combo": f"{user['uid']}:{gift_id}:{p.int(11)}"}
        if method == "WebcastSocialMessage":
            return {"kind": "share" if "share" in common.msg(8).str(1) else "follow", "user": _user(p.msg(2))}
        if method == "WebcastEmoteChatMessage":
            image = p.msg(3, 2).str(1)
            return {"kind": "emote", "image": image, "user": _user(p.msg(2))} if image else None
        if method == "WebcastRoomUserSeqMessage" and p.int(3) and p.int(3) != self.viewers:
            self.viewers = p.int(3)
            return {"kind": "viewers", "count": self.viewers}
        if method == "WebcastLiveIntroMessage" and p.str(4).strip() and not self._intro:
            self._intro = True
            return {"kind": "system", "text": p.str(4).strip()}
        if method in ("RoomMessage", "WebcastRoomMessage", "WebcastSystemMessage") and p.str(2):
            return {"kind": "system", "text": p.str(2)}
        if method == "WebcastControlMessage" and p.int(2) in (3, 4) and not self.ended:
            self.ended = True
            return {"kind": "ended"}
        return None
