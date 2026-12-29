import base64
import json
import time
import urllib.parse

from .. import config
from . import api, http
from .http import APP, WEB, ApiError, TikTokError
from .pb import f_bytes, f_kv, f_str, f_varint

NOTICES = {"all": 500, "likes": 505, "comments": 2, "mentions": 6, "followers": 7, "system": 661}
_NOTICE_KINDS = {41: ("like", "digg"), 31: ("comment", "comment"), 45: ("mention", "at"), 33: ("follow", "follow")}
_EXPLORE, _SETTING = WEB + "/explore", WEB + "/setting"
_STREAK_ERRORS = {200008: "this chat has used all its restores of the month", 200003: "you no longer follow each other",
                  200002: "this streak can't be restored anymore", 100024: "this streak can't be restored anymore"}


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _first_url(image) -> str:
    urls = [u for u in _dict(image).get("url_list") or [] if isinstance(u, str)]
    return next((u for u in urls if ".heic" not in u and ".heif" not in u), urls[0] if urls else "")


def _unique(items: list[dict], key: str = "id") -> list[dict]:
    out = {}
    for item in items:
        out.setdefault(str(item.get(key)), item)
    return list(out.values())


def _feed(path: str, cookies: dict | None, count: int, step, referer: str = WEB + "/") -> list[dict]:
    out, page, state = [], 0, {}
    while len(out) < count and page < 30:
        data = http.check(http.signed_get(path, step(page, state), cookies or config.COOKIES, referer), path)
        items = [i for i in _list(data.get("itemList")) if i.get("id") and not i.get("isAd")]
        known = len(out)
        out, state, page = _unique(out + items), data, page + 1
        if len(out) == known or not data.get("hasMore"):
            break
    return out[:count]


def get_feed(cookies: dict | None = None, count: int = 12) -> list[dict]:
    now = time.localtime()
    return _feed("/api/recommend/item_list/", cookies, count, lambda page, _: {
        "count": 14 if page else 6, "coverFormat": 2, "from_page": "fyp", "pullType": 2 if page else 1,
        "history_len": 3 + page, "isNonPersonalized": False, "language": "es", "itemID": "", "showAds": False,
        "day_of_week": (now.tm_wday + 1) % 7, "time_of_day": now.tm_hour, "device_type": "web_h265",
        "video_encoding": "mp4", "launch_mode": "direct", "enable_cache": False, "is_new_user": False,
        "referer": WEB + "/", "root_referer": WEB + "/", "user_is_login": None,
    })


def _people_feed(path: str, page_name: str, cookies: dict | None, count: int, cursors: dict) -> list[dict]:
    return _feed(path, cookies, count, lambda page, last: {
        "count": 9, "coverFormat": 2, "from_page": page_name, "isNonPersonalized": False, "isResetCounterUsed": True,
        "language": "es", "level": last.get("level") or 1, "pullType": 2 if page else 1, "root_referer": "",
        **{key: last.get(key) or 0 for key in cursors},
    }, f"{WEB}/{'friends' if page_name == 'friend' else page_name}")


def get_following_feed(cookies: dict | None = None, count: int = 9) -> list[dict]:
    return _people_feed("/api/following/item_list/", "following", cookies, count, ("cursor",))


def get_friends_feed(cookies: dict | None = None, count: int = 9) -> list[dict]:
    return _people_feed("/api/friends/item_list/", "friend", cookies, count, ("viewedCursor", "unviewedCursor"))


def get_explore_categories(cookies: dict | None = None) -> list[dict]:
    data = http.check(http.signed_get("/api/explore/category_list/", {"isNonPersonalized": False},
                                      cookies or config.COOKIES, _EXPLORE), "explore")
    return [{"id": c.get("type"), "name": c.get("name", "")} for c in _list(data.get("categoryList"))]


def get_explore(category: int = 120, cookies: dict | None = None, count: int = 8) -> list[dict]:
    return _feed("/api/explore/item_list/", cookies, count, lambda page, _: {
        "categoryType": category, "count": 8, "from_page": "", "language": "es", "pullType": 2 if page else 1,
        "root_referer": "", "video_encoding": "mp4", "enable_cache": False, "is_new_user": False,
    }, _EXPLORE)


def get_stories(username: str, cookies: dict | None = None) -> list[dict]:
    cookies = cookies or config.COOKIES
    uid = api.get_profile(username, cookies)["user"]["id"]
    out, cursor = [], "0"
    for _ in range(6):
        data = http.check(http.signed_get("/api/story/item_list/", {
            "authorId": uid, "count": 20, "cursor": cursor, "loadBackward": False}, cookies), "stories")
        out += _list(data.get("itemList"))
        following = str(data.get("MaxCursor") or "")
        if not data.get("HasMoreAfter") or following in ("", cursor):
            break
        cursor = following
    return _unique(out)


def get_story_users(cookies: dict | None = None) -> list[dict]:
    data = http.check(http.signed_get("/api/story/user_list/", {
        "count": 10, "cursor": 0, "from_page": "following", "isNonPersonalized": False, "root_referer": "", "storyFeedScene": 3,
    }, cookies or config.COOKIES, WEB + "/following"), "stories")
    return [s["user"] for s in _list(data.get("storyUsers")) if _dict(s.get("user")).get("id")]


def get_people(username: str, followers: bool, cookies: dict | None = None, count: int = 30) -> list[dict]:
    cookies = cookies or config.COOKIES
    sec_uid = api.get_profile(username, cookies)["user"]["secUid"]
    out, cursor = [], 0
    while len(out) < count:
        data = http.check(http.signed_get("/api/user/list/", {
            "count": 30, "maxCursor": 0, "minCursor": cursor, "root_referer": "", "scene": 67 if followers else 21, "secUid": sec_uid,
        }, cookies), "followers" if followers else "following")
        known = len(out)
        out = _unique(out + [{**u["user"], "stats": u.get("stats") or {}} for u in _list(data.get("userList"))
                             if _dict(u.get("user")).get("id")])
        following = data.get("minCursor") or 0
        if len(out) == known or not data.get("hasMore") or following == cursor:
            break
        cursor = following
    return out[:count]


def _own_videos(path: str, cookies: dict | None, count: int) -> list[dict]:
    cookies = cookies or config.COOKIES
    return api._item_pages(path, {"secUid": api.get_account(cookies)["sec_uid"], "video_encoding": "mp4"}, cookies, count)


def get_liked_videos(cookies: dict | None = None, count: int = 24) -> list[dict]:
    return _own_videos("/api/favorite/item_list/", cookies, count)


def get_saved_videos(cookies: dict | None = None, count: int = 24) -> list[dict]:
    return _own_videos("/api/user/collect/item_list/", cookies, count)


def videos_available(item_ids: list[str], cookies: dict | None = None) -> dict[str, bool]:
    ids = [str(i) for i in item_ids]
    out = {}
    for i in range(0, len(ids), 20):
        data = http.check(http.signed_get("/api/item/availability/", {"itemIds": ",".join(ids[i:i + 20])},
                                          cookies or config.COOKIES, WEB + "/messages"), "availability")
        out.update({str(v.get("id")): bool(v.get("available", True)) for v in _list(data.get("availabities"))})
    return out


def get_replies(item_id: str, comment_id: str, cookies: dict | None = None, count: int = 20) -> list[dict]:
    return api._comment_pages("/api/comment/list/reply/", {"item_id": item_id, "comment_id": comment_id, "root_referer": ""},
                              cookies, count, f"{WEB}/video/{item_id}")


def search_photos(keyword: str, cookies: dict | None = None, count: int = 12) -> list[dict]:
    return api._search_pages("/api/search/photo/full/", keyword, cookies, count, lambda d: _list(d.get("item_list")))


def get_suggestions(keyword: str, cookies: dict | None = None) -> list[dict]:
    data = http.check(http.signed_get("/api/search/general/preview/", {
        "from_page": "search", "keyword": keyword, "root_referer": "",
    }, cookies or config.COOKIES, f"{WEB}/search?q={urllib.parse.quote(keyword)}"), "search")
    return [{"text": s["content"], "account": s.get("sug_type") == "account"}
            for s in _list(data.get("sug_list")) if s.get("content")]


def _person(user) -> dict:
    user = user[0] if isinstance(user, list) and user else user
    user = _dict(user)
    return {"uid": str(user.get("uid") or ""), "username": user.get("unique_id") or "", "nickname": user.get("nickname") or "",
            "sec_uid": user.get("sec_uid") or "", "avatar": _first_url(user.get("avatar_thumb"))}


def parse_notice(notice: dict) -> dict:
    kind, field = _NOTICE_KINDS.get(notice.get("type"), ("system", ""))
    body = _dict(notice.get(field))
    comment = _dict(body.get("comment"))
    who = {"comment": comment.get("user"), "mention": body.get("user_info")}.get(kind, body.get("from_user"))
    text = comment.get("text") or body.get("content") or ""
    if kind == "system":
        body = _dict(_dict(notice.get("template_notice")).get("notice")) or _dict(notice.get("text"))
        title = body.get("title")
        text = "\n".join(filter(None, (title.get("title") if isinstance(title, dict) else title, body.get("content"))))
    return {"id": str(notice.get("nid_str") or notice.get("nid") or ""), "kind": kind, "text": text,
            "time": notice.get("create_time") or 0, "read": bool(notice.get("has_read")), "user": _person(who),
            "people": body.get("merge_count") or 1, "video_id": str(_dict(body.get("aweme")).get("aweme_id") or ""),
            "comment_id": str(comment.get("cid") or "")}


def get_notifications(kind: str = "all", cookies: dict | None = None, count: int = 20, mark_read: bool = False) -> list[dict]:
    if kind not in NOTICES:
        raise ValueError(f"kind must be one of: {', '.join(NOTICES)}")
    path = "/api/inbox/notice_list/" if kind == "system" else "/api/notice/multi/"
    out, before = [], 0
    while len(out) < count:
        group = json.dumps([{"count": 20, "is_mark_read": int(mark_read), "group": NOTICES[kind], "max_time": before, "min_time": 0}],
                           separators=(",", ":"))
        data = http.check(http.signed_get(path, {"group_list": group}, cookies or config.COOKIES, WEB + "/activity"), "notifications")
        page = next(iter(_list(data.get("notice_lists"))), {})
        known = len(out)
        out = _unique(out + [parse_notice(n) for n in _list(page.get("notice_list_v2")) or _list(page.get("notice_list"))])
        following = page.get("max_time") or 0
        if len(out) == known or not page.get("has_more") or following in (0, before):
            break
        before = following
    return out[:count]


def get_notification_counts(cookies: dict | None = None) -> dict[str, int]:
    data = http.check(http.signed_get("/api/inbox/notice_count/", {}, cookies or config.COOKIES, WEB + "/activity"), "notifications")
    counts = {c.get("group"): c.get("count") or 0 for c in _list(data.get("notice_count"))}
    return {name: counts.get(group, 0) for name, group in NOTICES.items()}


def get_watch_history(cookies: dict | None = None, count: int = 15, keyword: str = "") -> list[dict]:
    out, cursor = [], ""
    while len(out) < count:
        data = http.check(http.signed_get("/tiktok/watch/history/list/v1/", {
            "scene": 1, "count": 15, "timezone_offset": time.localtime().tm_gmtoff,
            "filters": json.dumps({"keyword": keyword} if keyword else {}, separators=(",", ":")), "max_cursor": cursor or None,
        }, cookies or config.COOKIES, _SETTING), "history")
        videos, times = _list(data.get("aweme_list")), data.get("aweme_watch_history") or []
        out += [{**api.web_item(v), "watched_at": int(times[i]) if i < len(times) else 0} for i, v in enumerate(videos)]
        following = str(data.get("min_cursor") or "")
        if not videos or not data.get("has_more") or following in ("", "0", cursor):
            break
        cursor = following
    return out[:count]


def get_comment_history(cookies: dict | None = None, count: int = 15) -> list[dict]:
    out, offset = [], 0
    while len(out) < count:
        data = http.check(http.signed_get(APP + "/tiktok/comment/history/list/v2/", {
            "offset": offset, "count": 15, "sort_type": 0}, cookies or config.COOKIES, _SETTING), "comments")
        found = _list(data.get("comment_list"))
        out += [{"id": str(c.get("cid") or ""), "video_id": str(c.get("group_id") or ""), "text": c.get("text") or "",
                 "time": int(c.get("create_timestamp") or 0)} for c in found]
        following = data.get("offset") or 0
        if not found or not data.get("has_more") or following in (0, offset):
            break
        offset = following
    return out[:count]


def get_blocked(cookies: dict | None = None, count: int = 100) -> list[dict]:
    out, offset = [], 0
    while len(out) < count:
        data = http.check(http.signed_get("/api/block/user_list/", {"count": 20, "offset": offset},
                                          cookies or config.COOKIES, _SETTING), "blocked")
        found = [u["user"] for u in _list(data.get("userList")) if _dict(u.get("user")).get("id")]
        out += found
        following = int(data.get("offset") or 0)
        if not found or not data.get("hasMore") or following in (0, offset):
            break
        offset = following
    return _unique(out)[:count]


def _song(m: dict) -> dict:
    return {"id": str(m.get("id_str") or m.get("id") or ""), "title": (m.get("title") or "").strip(), "author": m.get("author") or "",
            "cover": _first_url(m.get("cover_medium")) or _first_url(m.get("cover_thumb")), "url": _first_url(m.get("play_url")),
            "duration": m.get("duration") or 0, "videos": m.get("user_count") or 0}


def _songs(path: str, field: str, extra: dict, cookies: dict | None, count: int) -> list[dict]:
    out, cursor = [], 0
    for _ in range(10):
        data = http.app_get(path, {"cursor": cursor, **extra}, cookies or config.COOKIES)
        out = _unique(out + [s for s in map(_song, _list(data.get(field))) if s["id"]])
        following = data.get("cursor") or 0
        if len(out) >= count or not data.get("has_more") or following in (0, cursor):
            break
        cursor = following
    return out[:count]


def get_saved_music(cookies: dict | None = None, count: int = 30) -> list[dict]:
    return _songs("/aweme/v1/user/music/collect/", "mc_list", {"count": 30}, cookies, count)


def get_artist_music(username: str, cookies: dict | None = None, count: int = 30) -> list[dict]:
    user = api.get_profile(username, cookies)["user"]
    return _songs("/aweme/v1/original/music/list/", "music",
                  {"count": 100, "user_id": user["id"], "sec_user_id": user["secUid"]}, cookies, count)


def sticker_card(sticker: dict) -> str:
    uid = str(sticker["id"])
    if not uid.isdecimal() or not sticker.get("uri"):
        raise ValueError("this sticker can't be sent")
    details = {"a:sticker_id": uid, "a:sticker_set_id": str(sticker.get("set") or "0"),
               "a:sticker_creator_user_id": str(sticker.get("creator") or ""), "a:sticker_type": str(sticker.get("type") or 0),
               "a:sticker_title": ""}
    if sticker.get("type") == 14:
        details.update({"a:typing_reco_id": str(sticker.get("reco") or ""), "a:typing_reco_algo_et_id": "0"})
    size = f_varint(1, sticker.get("width") or 0) + f_varint(2, sticker.get("height") or 0)
    card = (f_bytes(1, f_str(1, sticker["uri"]) + f_bytes(5, size) + f_varint(7, 0)) +
            f_bytes(2, b"".join(f_bytes(n, f_str(1, text)) for n, text in enumerate(("Enviaste un sticker", "envió un sticker", "[sticker]"), 1))) +
            f_bytes(4, f_varint(1, 0) + f_str(2, "")) +
            f_bytes(200, f_bytes(1, f_str(1, "") + b"".join(f_kv(2, k, v) for k, v in details.items()))))
    return "sticker:" + base64.b64encode(card).decode()


def _sticker(image: dict, **data) -> dict | None:
    urls = [u for u in image.get("url_list") or [] if isinstance(u, str) and u.startswith("https://")]
    url = next((u for ext in (".awebp", ".webp", ".gif") for u in urls if urllib.parse.urlsplit(u).path.endswith(ext)), urls[0] if urls else "")
    sticker = {**data, "uri": image.get("uri") or "", "width": image.get("width") or 0, "height": image.get("height") or 0, "sticker_url": url}
    if not sticker["id"].isdecimal() or not sticker["uri"] or not url:
        return None
    return {**sticker, "sticker_card": sticker_card(sticker)}


def _found_sticker(s: dict) -> dict | None:
    base = _dict(s.get("base"))
    return _sticker(_dict(base.get("image")), id=str(base.get("id") or ""), type=base.get("sticker_type") or 0,
                    creator=str(_dict(s.get("sticker_creator_info")).get("creator_id") or ""), set=str(s.get("set_id") or ""),
                    reco=base.get("third_party_str_id") or "")


def _made_sticker(s: dict) -> dict | None:
    urls = _dict(s.get("animated_urls"))
    image = _dict(urls.get("mid_resolution_url"))
    image = image if image.get("url_list") else _dict(urls.get("high_resolution_url"))
    return _sticker(image, id=str(s.get("id") or ""), type=s.get("sticker_type") or 0, creator=str(s.get("creator_uid") or ""),
                    set="", reco="", video_id=str(s.get("origin_video_id") or ""))


def search_stickers(keyword: str = "", cookies: dict | None = None) -> list[dict]:
    keyword = keyword.strip()
    if keyword:
        data = http.app_get("/tiktok/v2/im/typing_recommendation", {
            "ab_field_overrides": "{}", "effect_ab_json": "{}", "sticker_ab_json": "{}", "chat_type": 1, "in_house_tenor": True,
            "is_search": True, "language": "es", "raw_keyword": keyword, "scene": 0,
        }, cookies or config.COOKIES)
    else:
        data = http.app_get("/tiktok/v2/im/sticker/popular", {"all_type": True, "count": 20, "cursor": 0}, cookies or config.COOKIES)
    return [s for s in map(_found_sticker, _list(data.get("stickers"))) if s]


def get_profile_stickers(username: str, cookies: dict | None = None, count: int = 20) -> list[dict]:
    sec_uid = api.get_profile(username, cookies)["user"]["secUid"]
    out, cursor = [], 0
    while len(out) < count:
        data = http.app_get("/tiktok/v1/im/video2sticker/profile/list/",
                            {"count": 20, "cursor": cursor, "sec_user_id": sec_uid}, cookies or config.COOKIES)
        found = _list(data.get("video_stickers"))
        out += [s for s in map(_made_sticker, found) if s]
        following = data.get("cursor") or 0
        if not found or not data.get("has_more") or following in (0, cursor):
            break
        cursor = following
    return out[:count]


def like_video(item_id: str, liked: bool = True, cookies: dict | None = None):
    http.signed_post("/api/commit/item/digg/", {"aweme_id": item_id, "type": int(liked)}, cookies or config.COOKIES)


def save_video(item_id: str, saved: bool = True, cookies: dict | None = None):
    item = _dict(_dict(api.get_item_detail(item_id, cookies).get("itemInfo")).get("itemStruct"))
    if not item:
        raise TikTokError(f"video not available: {item_id}")
    http.signed_post("/api/item/collect/", {
        "action": 1 if saved else 2, "itemId": item_id, "secUid": _dict(item.get("author")).get("secUid", ""),
    }, cookies or config.COOKIES)


def follow_user(username: str, follow: bool = True, cookies: dict | None = None) -> str:
    user = api.get_profile(username, cookies)["user"]
    try:
        data = http.signed_post("/api/commit/follow/user/", {
            "action_type": int(follow), "type": int(follow), "channel_id": 0, "from": 18, "fromWeb": 1, "from_pre": 0,
            "sec_user_id": user["secUid"], "user_id": user["id"],
        }, cookies or config.COOKIES, guarded=True)
    except ApiError as e:
        if e.code == 24:
            raise ApiError("TikTok doesn't let this account follow more people for now", e.code) from None
        raise
    return {0: "none", 1: "following", 2: "friends", 4: "requested"}.get(data.get("follow_status", int(follow)), "none")


def post_comment(item_id: str, text: str, reply_to: str = "", cookies: dict | None = None) -> dict:
    if not text.strip():
        raise ValueError("the comment is empty")
    reply = {"reply_id": reply_to, "reply_to_reply_id": 0} if reply_to else {}
    data = http.signed_post("/api/comment/publish/", {"aweme_id": item_id, "text": text, "text_extra": "[]", **reply},
                            cookies or config.COOKIES, f"{WEB}/video/{item_id}", guarded=True)
    return api.parse_comment(_dict(data.get("comment")))


def like_comment(item_id: str, comment_id: str, liked: bool = True, cookies: dict | None = None):
    http.signed_post("/api/comment/digg/", {"aweme_id": item_id, "channel_id": 0, "cid": comment_id, "digg_type": int(liked)},
                     cookies or config.COOKIES, f"{WEB}/video/{item_id}", guarded=True)


def delete_comment(item_id: str, comment_id: str, cookies: dict | None = None):
    http.signed_post("/api/comment/delete/", {"cid": comment_id}, cookies or config.COOKIES, f"{WEB}/video/{item_id}", guarded=True)


def save_music(music_id: str, saved: bool = True, cookies: dict | None = None):
    cookies = cookies or config.COOKIES
    path = "/aweme/v1/music/collect/"
    query = http.sign_query(http.web_query(cookies, {"aid": 1233, "music_id": music_id, "action": int(saved)}), ms_token=http.ms_token(cookies))
    http.check(http._json(*http.request("GET", f"{APP}{path}?{query}", cookies=cookies), path), path)


def upload_picture(data: bytes, cookies: dict | None = None) -> str:
    if data[:3] != b"\xff\xd8\xff":
        raise ValueError("the photo must be a JPG")
    cookies, path, mark = cookies or config.COOKIES, "/api/upload/image/", f"----relttk{int(time.time() * 1000)}"
    token = http.ware_token(WEB + path, cookies)
    if not token:
        raise TikTokError("TikTok didn't give the token to upload the photo")
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="avatar.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() +
            data + f'\r\n--{mark}\r\nContent-Disposition: form-data; name="source"\r\n\r\n0\r\n--{mark}--\r\n'.encode())
    query = f"{http.web_query(cookies)}&msToken={urllib.parse.quote(http.ms_token(cookies), safe='=')}"
    answer = http.check(http._json(*http.request("POST", f"{WEB}{path}?{query}", {
        **http._form_headers(cookies, WEB + "/"), "Content-Type": f"multipart/form-data; boundary={mark}",
        "x-secsdk-csrf-token": token, "x-cthulhu-csrf": "1",
    }, body, cookies, timeout=60), path), path)
    uri = _dict(answer.get("data")).get("uri")
    if not uri:
        raise TikTokError("TikTok didn't accept the photo")
    return uri


def edit_profile(nickname: str | None = None, bio: str | None = None, photo: bytes | None = None, cookies: dict | None = None):
    if nickname is None and bio is None and photo is None:
        raise ValueError("nothing to change")
    cookies = cookies or config.COOKIES
    form = {"avatar_uri": upload_picture(photo, cookies)} if photo is not None else {}
    form |= {k: v for k, v in (("signature", bio), ("nickname", nickname)) if v is not None}
    form["tt_csrf_token"] = cookies.get("tt_csrf_token", "")
    try:
        http.signed_post("/api/update/profile/", {}, cookies, f"{WEB}/@{api.get_account(cookies)['username']}", form, guarded=True)
    except ApiError as e:
        if e.code == 3002284:
            raise ApiError("the profile was edited too many times, wait a while", e.code) from None
        raise


def join_group(invite_id: str, cookies: dict | None = None):
    http.app_post("/tiktok/v1/im/group/invite/accept", {"invite_id": invite_id}, cookies or config.COOKIES)


def restore_streak(cookies: dict | None = None, *, user_id: str = "", short_id: int = 0):
    form = {"peer_user_id": user_id} if user_id else {"conversation_short_id": short_id}
    try:
        http.app_post("/tiktok/v1/im/streaks/restore", form, cookies or config.COOKIES)
    except ApiError as e:
        raise ApiError(_STREAK_ERRORS.get(e.code, str(e)), e.code) from None
