import hashlib
import json
import os
import re
import urllib.parse
import urllib.request

from .. import config
from . import http, im
from .http import TikTokError
from .signer_client import UA

_UID_CACHE_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".uid_cache.json")


def get_own_user_id(cookies: dict | None = None) -> str:
    cookies = cookies or config.COOKIES
    uid = http.own_uid_from_cookies(cookies)
    if uid:
        return uid
    session = cookies.get("sessionid", "")
    current_hash = hashlib.sha256(session.encode()).hexdigest()[:16]
    try:
        with open(_UID_CACHE_FILE) as f:
            cache = json.load(f)
        if cache.get("session_hash") == current_hash:
            return cache["uid"]
    except (FileNotFoundError, KeyError, json.JSONDecodeError):
        pass

    uid = get_account(cookies)["uid"]
    with open(_UID_CACHE_FILE, "w") as f:
        json.dump({"session_hash": current_hash, "uid": uid}, f)
    return uid


def get_account(cookies: dict | None = None) -> dict:
    cookies = cookies or config.COOKIES
    status, _, body = http.request(
        "GET", f"{http.WEB}/passport/web/account/info/?aid=1459&app_name=tiktok_web", cookies=cookies)
    try:
        data = json.loads(body).get("data") or {}
    except ValueError:
        raise TikTokError("account/info: invalid response") from None
    if not data.get("user_id_str") and (status == 429 or status >= 500):
        raise TikTokError(f"account/info: HTTP {status}")
    if not data.get("user_id_str"):
        raise TikTokError(f"Login expired: {data.get('description') or 'no active session'}")
    return {"uid": data["user_id_str"], "sec_uid": data.get("sec_user_id", ""),
            "username": data.get("username", ""), "nickname": data.get("screen_name", "")}


def session_expired(cookies: dict) -> str:
    query = http.web_query(cookies, {"aid": "1459"})
    _, _, body = http.request("GET", f"{http.WEB}/passport/token/beat/web?{query}", cookies=cookies)
    try:
        obj = json.loads(body)
    except ValueError:
        return ""
    data = obj.get("data") or {}
    name = data.get("name") or data.get("error_name")
    if obj.get("message") == "error" and (name == "session_expired" or data.get("error_code") == 401):
        return data.get("session_expired_description") or data.get("description") or "session expired"
    return ""


def get_user_profiles(user_ids: list[str], cookies: dict | None = None) -> list[dict]:
    cookies = cookies or config.COOKIES
    out = []
    for i in range(0, len(user_ids), 20):
        ids = urllib.parse.quote(json.dumps([str(u) for u in user_ids[i:i + 20]]))
        _, _, body = http.request(
            "GET", f"{http.WEB}/tiktok/v1/im/user/profile/?aid=1988&user_ids={ids}",
            {"Referer": f"{http.WEB}/messages"}, cookies=cookies)
        try:
            data = json.loads(body)
        except ValueError:
            raise TikTokError("im/user/profile: invalid response") from None
        if data.get("status_code") != 0:
            raise TikTokError(f"TikTok API error: {data.get('status_msg')}")
        out += [u["im_user_profile"] for u in data.get("users") or []]
    return out


def avatar_of(user: dict) -> str:
    sizes = user.get("avatars") or {}
    urls = [url for size in ("avatar_medium", "avatar_small") for url in (sizes.get(size) or {}).get("url_list") or []]
    return urls[0] if urls else ""


def get_profile(username: str, cookies: dict | None = None) -> dict:
    username = username.lstrip("@")
    data = http.signed_get("/api/user/detail/", {"uniqueId": username, "root_referer": ""},
                           cookies or config.COOKIES, f"{http.WEB}/@{username}")
    info = data.get("userInfo") or {}
    if not info.get("user"):
        raise TikTokError(f"profile not found: @{username}")
    return info


def search_users(keyword: str, cookies: dict | None = None, offset: int = 0) -> list[dict]:
    home = http.WEB + "/"
    data = http.signed_get("/api/search/user/full/", {
        "count": 12, "cursor": offset, "offset": offset, "from_page": "search", "keyword": keyword,
        "is_non_personalized_search": 0, "referer": home, "root_referer": home,
    }, cookies or config.COOKIES, f"{http.WEB}/search/user?q={urllib.parse.quote(keyword)}")
    if data.get("status_code"):
        raise TikTokError(f"search: {data.get('status_msg') or data['status_code']}")
    return [u["user_info"] for u in data.get("user_list") or [] if u.get("user_info", {}).get("unique_id")]


def get_following(cookies: dict | None = None, count: int = 30) -> list[dict]:
    data = http.signed_get("/api/im/spotlight/relation/", {
        "source": "web", "with_fstatus": 1, "count": min(count, 50), "max_time": 0, "min_time": 0,
    }, cookies or config.COOKIES, f"{http.WEB}/messages")
    return data.get("followings") or []


def set_block(user_id: str, blocked: bool, cookies: dict | None = None) -> bool:
    flag = int(blocked)
    data = http.csrf_post("/aweme/v1/user/block/", {
        "user_id": user_id, "block_type": flag, "source": 3, "from_page": "message",
    }, cookies or config.COOKIES)
    return data.get("status_code") == 0 and data.get("block_status") == flag


def block_user(user_id: str, cookies: dict | None = None) -> bool:
    return set_block(user_id, True, cookies)


def get_item_detail(item_id: str, cookies: dict | None = None) -> dict:
    return http.signed_get("/api/item/detail/", {
        "itemId": item_id, "coverFormat": 2, "video_encoding": "dash",
    }, cookies or config.COOKIES)


def get_music_detail(music_id: str, cookies: dict | None = None) -> dict:
    return http.signed_get("/api/music/detail/", {"musicId": music_id, "language": "es"},
                           cookies or config.COOKIES, f"{http.WEB}/music/sound-{music_id}")


def _pages(count: int, fetch) -> list[dict]:
    out, cursor = [], 0
    while len(out) < count:
        items, next_cursor, more = fetch(cursor)
        out += items
        if not items or not more or next_cursor in (0, cursor):
            break
        cursor = next_cursor
    return out[:count]


def _item_pages(path: str, extra: dict, cookies: dict | None, count: int) -> list[dict]:
    def fetch(cursor):
        data = http.signed_get(path, {"count": 30, "cursor": cursor, "coverFormat": 2, "language": "en", **extra},
                               cookies or config.COOKIES)
        code = data.get("statusCode") or data.get("status_code")
        if code:
            raise TikTokError(f"{path}: {data.get('statusMsg') or data.get('status_msg') or code}")
        return data.get("itemList") or [], int(data.get("cursor") or 0), data.get("hasMore")
    return _pages(count, fetch)


def search_videos(keyword: str, cookies: dict | None = None, count: int = 12) -> list[dict]:
    search = {}

    def fetch(cursor):
        data = http.signed_get("/api/search/item/full/", {
            "keyword": keyword, "count": 12, "cursor": cursor, "offset": cursor, "from_page": "search",
            "is_non_personalized_search": 0, **search,
        }, cookies or config.COOKIES)
        if data.get("status_code"):
            raise TikTokError(f"search: {data.get('status_msg') or data['status_code']}")
        search.setdefault("search_id", (data.get("extra") or {}).get("logid", ""))
        return data.get("item_list") or [], int(data.get("cursor") or 0), data.get("has_more")
    return _pages(count, fetch)


def get_reposts(username: str, cookies: dict | None = None, count: int = 30) -> list[dict]:
    user = get_profile(username, cookies)["user"]
    return _item_pages("/api/repost/item_list/", {"secUid": user["secUid"], "userId": user["id"]}, cookies, count)


def get_sound_videos(music_id: str, cookies: dict | None = None, count: int = 30) -> list[dict]:
    return _item_pages("/api/music/item_list/", {"musicID": music_id}, cookies, count)


def get_hashtag_videos(name: str, cookies: dict | None = None, count: int = 30) -> list[dict]:
    name = name.lstrip("#")
    data = http.signed_get("/api/challenge/detail/", {"challengeName": name}, cookies or config.COOKIES)
    tag = ((data.get("challengeInfo") or {}).get("challenge") or {}).get("id")
    if not tag:
        raise TikTokError(f"hashtag not found: #{name}")
    return _item_pages("/api/challenge/item_list/", {"challengeID": tag}, cookies, count)


def get_subtitles(item_id: str, cookies: dict | None = None) -> list[dict]:
    item = (get_item_detail(item_id, cookies).get("itemInfo") or {}).get("itemStruct") or {}
    return [{"language": s.get("LanguageCodeName", ""), "url": s["Url"], "translated": s.get("Source") == "MT"}
            for s in (item.get("video") or {}).get("subtitleInfos") or [] if s.get("Url") and s.get("Format") == "webvtt"]


def translate(text: str, to: str = "en", cookies: dict | None = None) -> str:
    data = http.csrf_post("/aweme/v1/content/translation/", {}, cookies or config.COOKIES,
                          {"content": text, "trg_lang": to, "scene": 50})
    if data.get("status_code") or not data.get("translated_content"):
        raise TikTokError(f"couldn't translate it: {data.get('status_msg') or data.get('status_code')}")
    return data["translated_content"]


def get_user_videos(username: str, cookies: dict | None = None, count: int = 30) -> list[dict]:
    cookies = cookies or config.COOKIES
    sec_uid = get_profile(username, cookies)["user"]["secUid"]

    def fetch(cursor):
        data = http.signed_get("/api/post/item_list/", {
            "secUid": sec_uid, "count": 30, "cursor": cursor, "coverFormat": 2,
        }, cookies, f"{http.WEB}/@{username.lstrip('@')}")
        if data.get("statusCode"):
            raise TikTokError(f"videos of {username}: {data.get('statusMsg') or data['statusCode']}")
        return data.get("itemList") or [], int(data.get("cursor") or 0), data.get("hasMore")
    return _pages(count, fetch)


def get_comments(item_id: str, cookies: dict | None = None, count: int = 20) -> list[dict]:
    def fetch(cursor):
        data = http.signed_get("/api/comment/list/", {"aweme_id": item_id, "count": 20, "cursor": cursor},
                               cookies or config.COOKIES)
        if data.get("status_code"):
            raise TikTokError(f"comments of {item_id}: {data.get('status_msg') or data['status_code']}")
        return data.get("comments") or [], int(data.get("cursor") or 0), data.get("has_more")
    return [{
        "id": str(c.get("cid", "")), "text": c.get("text", ""), "likes": c.get("digg_count", 0),
        "replies": c.get("reply_comment_total", 0), "time": c.get("create_time", 0),
        "uid": str((c.get("user") or {}).get("uid", "")), "username": (c.get("user") or {}).get("unique_id", ""),
        "nickname": (c.get("user") or {}).get("nickname", ""),
    } for c in _pages(count, fetch)]


_ITEM_PATH = re.compile(r"/(?:video|photo)/(\d+)")


def item_id_of(url: str) -> str:
    for _ in range(5):
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme != "https" or not (host == "tiktok.com" or host.endswith(".tiktok.com")):
            break
        found = _ITEM_PATH.search(parts.path)
        if found:
            return found.group(1)
        url = http.redirect_of(url)
    raise TikTokError("not a link to a TikTok video")


def check_live(room_ids: list[str]) -> dict[str, bool]:
    out = {str(r): False for r in room_ids}
    ids = list(out)
    for i in range(0, len(ids), 20):
        url = "https://webcast.tiktok.com/webcast/room/check_alive/?aid=1988&room_ids=" + ",".join(ids[i:i + 20])
        _, _, body = http.request("GET", url, {"Sec-Fetch-Site": "same-site"})
        try:
            rooms = json.loads(body or b"{}").get("data") or []
        except (ValueError, AttributeError):
            raise TikTokError("check_alive: invalid response") from None
        for room in rooms:
            out[room.get("room_id_str") or str(room.get("room_id"))] = bool(room.get("alive"))
    return out


def get_conversations(cookies: dict | None = None, device_id: str | None = None,
                      own_user_id: str | None = None, requests: bool = False) -> list[dict]:
    cookies = cookies or config.COOKIES
    own = own_user_id or get_own_user_id(cookies)
    inboxes = [(im.INBOX_REQUESTS, 5)] if requests else [(im.INBOX_PRIVATE, 6), (im.INBOX_GROUPS, 3)]
    convs = {c["conv_id"]: c for inbox, pages in inboxes
             for c in im.fetch_inbox(cookies, inbox, own, pages) if c["is_request"] == requests}
    try:
        peers = [c["peer_uid"] for c in convs.values() if c["peer_uid"]]
        users = {u.get("user_id_str"): u for u in get_user_profiles(peers, cookies)}
    except (TikTokError, OSError):
        users = {}
    for c in convs.values():
        user = users.get(c["peer_uid"])
        if user:
            c["name"] = user.get("nick_name") or user.get("unique_id") or c["name"]
            c["username"] = user.get("unique_id", "")
            c["avatar"] = avatar_of(user)
            c["blocked"] = bool((user.get("block_info") or {}).get("block"))
    return sorted(convs.values(), key=lambda c: (c["pinned"], c["last_time"]), reverse=True)


def get_conversation_history(conv_id: str, count: int = 20, cursor: int = 0, conv_short_id: int = 0,
                             conv_type: int = 0, cookies: dict | None = None,
                             device_id: str | None = None) -> bytes:
    return im.im_post_raw("/v1/message/get_by_conversation", im.CMD_HISTORY,
                          im.history_request(conv_id, conv_short_id, count, cursor),
                          cookies or config.COOKIES, im.INBOX_PRIVATE if im.conv_type_of(conv_id) == 1 else im.INBOX_GROUPS)


def get_pending_strangers(cookies: dict | None = None, own_user_id: str | None = None,
                          device_id: str | None = None) -> list[dict]:
    cookies = cookies or config.COOKIES
    own = own_user_id or get_own_user_id(cookies)
    return [{"conv_id": c["conv_id"], "uid": c["peer_uid"]}
            for c in im.fetch_inbox(cookies, im.INBOX_REQUESTS, own, max_pages=1)
            if c["peer_uid"] and c["peer_uid"] != own]


def accept_stranger(conv_id: str, to_user_id: str, cookies: dict | None = None,
                    device_id: str | None = None) -> bool:
    try:
        data = http.csrf_post("/api/im/stranger/unlimit", {}, cookies or config.COOKIES,
                              {"conversation_id": conv_id, "to_user_id": to_user_id})
    except (TikTokError, OSError):
        return False
    return data.get("status_code") == 0


def read_group_link(url: str) -> dict:
    for _ in range(5):
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme != "https" or not (host in ("tiktok.me", "tiktok.com") or host.endswith(".tiktok.com")):
            break
        query = dict(urllib.parse.parse_qsl(parts.query))
        if parts.path.rstrip("/") == "/messages/group" and query.get("invite_id"):
            return {"conv_id": query.get("conversation_id", ""), "invite_id": query["invite_id"],
                    "name": query.get("group_name", "").replace("\u2068", "").replace("\u2069", "")}
        url = http.redirect_of(url)
    raise TikTokError("not a valid group link")


_VERIFY_FP    = "verify_mplnlgno_s07vIKFn_2ii8_43lR_800G_hibLVGVaQnut"
_SHORTEN_LANG = "es-419"


def shorten_url(target: str) -> str:
    params = (
        f"aid=1988&app_language={_SHORTEN_LANG}&app_name=tiktok_web"
        f"&browser_language={_SHORTEN_LANG}&browser_name=Mozilla&browser_online=true"
        f"&browser_platform=Win32"
        f"&browser_version={urllib.parse.quote(UA)}"
        f"&channel=tiktok_web&cookie_enabled=true&data_collection_enabled=false"
        f"&device_id={http.device_id_for(config.COOKIES)}&device_platform=web_pc"
        f"&focus_state=true&from_page=&history_len=3"
        f"&is_fullscreen=false&is_page_visible=true&os=windows"
        f"&priority_region=&referer=&region=CO"
        f"&safe_token=true&screen_height=1050&screen_width=1680"
        f"&tz_name=America%2FBogota&user_is_login=false"
        f"&verifyFp={_VERIFY_FP}&webcast_language={_SHORTEN_LANG}"
    )
    url = f"https://www.tiktok.com/shorten/?{params}"
    body = urllib.parse.urlencode({
        "belong": "tiktok-webapp-qrcode",
        "persist": "0",
        "expired_time": "3600",
        "targets": target,
    }).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "User-Agent":   UA,
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer":      "https://www.tiktok.com/",
        "Accept":       "application/json, text/plain, */*",
        "Cookie":       http.cookie_str(config.COOKIES),
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read())
        entries = data.get('data', [])
        if entries and data.get('code') == 0:
            return entries[0]['short_url']
    except Exception:
        pass
    return target
