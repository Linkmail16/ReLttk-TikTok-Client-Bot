import asyncio
import os

import websockets

from . import log as _log
from .core import api, http, im, live, social
from .core.signer_client import UA

_WS_HEADERS_KW = "additional_headers" if tuple(int(x) for x in websockets.__version__.split(".")[:2]) >= (14, 0) else "extra_headers"


class Social:
    async def get_feed(self, count: int = 12) -> list[dict]:
        return await self._run(social.get_feed, self._cookies, count)

    async def get_following_feed(self, count: int = 9) -> list[dict]:
        return await self._run(social.get_following_feed, self._cookies, count)

    async def get_friends_feed(self, count: int = 9) -> list[dict]:
        return await self._run(social.get_friends_feed, self._cookies, count)

    async def get_explore_categories(self) -> list[dict]:
        return await self._run(social.get_explore_categories, self._cookies)

    async def get_explore(self, category: int = 120, count: int = 8) -> list[dict]:
        return await self._run(social.get_explore, category, self._cookies, count)

    async def get_stories(self, username: str) -> list[dict]:
        return await self._run(social.get_stories, username, self._cookies)

    async def get_story_users(self) -> list[dict]:
        return await self._run(social.get_story_users, self._cookies)

    async def get_followers(self, username: str, count: int = 30) -> list[dict]:
        return await self._run(social.get_people, username, True, self._cookies, count)

    async def get_following_of(self, username: str, count: int = 30) -> list[dict]:
        return await self._run(social.get_people, username, False, self._cookies, count)

    async def get_liked_videos(self, count: int = 24) -> list[dict]:
        return await self._run(social.get_liked_videos, self._cookies, count)

    async def get_saved_videos(self, count: int = 24) -> list[dict]:
        return await self._run(social.get_saved_videos, self._cookies, count)

    async def videos_available(self, item_ids: list[str]) -> dict[str, bool]:
        return await self._run(social.videos_available, item_ids, self._cookies)

    async def get_replies(self, item_id: str, comment_id: str, count: int = 20) -> list[dict]:
        return await self._run(social.get_replies, item_id, comment_id, self._cookies, count)

    async def search_photos(self, keyword: str, count: int = 12) -> list[dict]:
        return await self._run(social.search_photos, keyword, self._cookies, count)

    async def get_suggestions(self, keyword: str) -> list[dict]:
        return await self._run(social.get_suggestions, keyword, self._cookies)

    async def get_notifications(self, kind: str = "all", count: int = 20, mark_read: bool = False) -> list[dict]:
        return await self._run(social.get_notifications, kind, self._cookies, count, mark_read)

    async def get_notification_counts(self) -> dict[str, int]:
        return await self._run(social.get_notification_counts, self._cookies)

    async def get_watch_history(self, count: int = 15, keyword: str = "") -> list[dict]:
        return await self._run(social.get_watch_history, self._cookies, count, keyword)

    async def get_comment_history(self, count: int = 15) -> list[dict]:
        return await self._run(social.get_comment_history, self._cookies, count)

    async def get_blocked(self, count: int = 100) -> list[dict]:
        return await self._run(social.get_blocked, self._cookies, count)

    async def get_saved_music(self, count: int = 30) -> list[dict]:
        return await self._run(social.get_saved_music, self._cookies, count)

    async def get_artist_music(self, username: str, count: int = 30) -> list[dict]:
        return await self._run(social.get_artist_music, username, self._cookies, count)

    async def search_stickers(self, keyword: str = "") -> list[dict]:
        return await self._run(social.search_stickers, keyword, self._cookies)

    async def get_profile_stickers(self, username: str, count: int = 20) -> list[dict]:
        return await self._run(social.get_profile_stickers, username, self._cookies, count)

    async def like_video(self, item_id: str, liked: bool = True):
        await self._run(social.like_video, item_id, liked, self._cookies)

    async def save_video(self, item_id: str, saved: bool = True):
        await self._run(social.save_video, item_id, saved, self._cookies)

    async def follow_user(self, username: str) -> str:
        return await self._run(social.follow_user, username, True, self._cookies)

    async def unfollow_user(self, username: str) -> str:
        return await self._run(social.follow_user, username, False, self._cookies)

    async def post_comment(self, item_id: str, text: str, reply_to: str = "") -> dict:
        return await self._run(social.post_comment, item_id, text, reply_to, self._cookies)

    async def like_comment(self, item_id: str, comment_id: str, liked: bool = True):
        await self._run(social.like_comment, item_id, comment_id, liked, self._cookies)

    async def delete_comment(self, item_id: str, comment_id: str):
        await self._run(social.delete_comment, item_id, comment_id, self._cookies)

    async def save_music(self, music_id: str, saved: bool = True):
        await self._run(social.save_music, music_id, saved, self._cookies)

    async def edit_profile(self, nickname: str | None = None, bio: str | None = None,
                           photo: bytes | str | os.PathLike | None = None):
        picture = await self._file_bytes(photo) if photo is not None else None
        await self._run(social.edit_profile, nickname, bio, picture, self._cookies)

    async def set_group_photo(self, conv_id: str, photo: bytes | str | os.PathLike):
        conv = await self._group_conv(conv_id)
        uri = await self._run(social.upload_picture, await self._file_bytes(photo), self._cookies)
        r = await self._ws_request(im.CMD_GROUP_INFO, conv, im.group_info_body(conv_id, conv["short_id"], photo=uri))
        im.check_result(r, 2, 4, 5)

    async def join_group(self, invite: dict | str) -> bool:
        if isinstance(invite, str):
            invite = await self.read_group_link(invite)
        if not invite.get("invite_id"):
            raise ValueError("give the link of a group, or an invitation")
        await self._run(social.join_group, invite["invite_id"], self._cookies)
        conv_id = invite.get("conv_id", "")
        for _ in range(8):
            if conv_id in self._convs:
                return True
            await asyncio.sleep(0.5)
        return False

    async def restore_streak(self, conv_id: str):
        conv = await self._conv(conv_id, strict=True)
        if im.conv_type_of(conv_id) == 1:
            await self._run(social.restore_streak, self._cookies, user_id=im.peer_of(conv_id, self._own_user_id))
        else:
            await self._run(social.restore_streak, self._cookies, short_id=conv["short_id"])

    async def get_live(self, username: str) -> dict | None:
        return await self._run(live.get_live, username, self._cookies)

    async def get_lives(self, count: int = 12) -> list[dict]:
        return await self._run(live.get_lives, self._cookies, count)

    async def search_lives(self, keyword: str, count: int = 12) -> list[dict]:
        return await self._run(live.search_lives, keyword, self._cookies, count)

    async def get_gifts(self, room_id: str) -> list[dict]:
        return await self._run(live.get_gifts, room_id, self._cookies)

    async def send_live_comment(self, username: str, text: str) -> str:
        watched = self._lives.get(username.lstrip("@").lower())
        room = {"room_id": watched[0]} if watched else await self.get_live(username)
        if not room:
            raise ValueError(f"@{username.lstrip('@')} is not live")
        return await self._run(live.send_comment, room["room_id"], text, self._cookies)

    async def watch_live(self, username: str) -> dict | None:
        username = username.lstrip("@").lower()
        room = await self.get_live(username)
        if not room:
            return None
        if username not in self._lives:
            self._lives[username] = room["room_id"], self._spawn(self._watch(username, room["room_id"]))
        return room

    def stop_live(self, username: str) -> bool:
        watched = self._lives.pop(username.lstrip("@").lower(), None)
        if watched:
            watched[1].cancel()
        return bool(watched)

    def watched_lives(self) -> list[str]:
        return list(self._lives)

    async def _watch(self, username: str, room_id: str):
        room, failures = live.Room(room_id), 0
        try:
            while not room.ended:
                try:
                    if await self._read_live(username, room):
                        failures = 0
                except (OSError, asyncio.TimeoutError, http.TikTokError, websockets.exceptions.WebSocketException) as e:
                    _log.warn("live", f"@{username}: connection lost ({e})")
                if room.ended:
                    break
                failures += 1
                await asyncio.sleep(min(30, 1.5 * failures))
                try:
                    alive = (await self._run(api.check_live, [room_id])).get(room_id)
                except (OSError, http.TikTokError):
                    continue
                if not alive:
                    room.ended = True
                    self._publish_live(username, room, [{"id": "", "time": 0, "text": "", "user": None, "kind": "ended"}])
        finally:
            if self._lives.get(username, ("",))[0] == room_id:
                self._lives.pop(username)

    async def _read_live(self, username: str, room: live.Room) -> bool:
        url, useful = await self._run(live.ws_url, room.room_id, self._cookies), False
        headers = [("User-Agent", UA), ("Origin", http.WEB), ("Cookie", http.cookie_str(self._cookies)),
                   ("Accept-Language", "es-US,es-419;q=0.9,es;q=0.8"), ("Cache-Control", "no-cache"), ("Pragma", "no-cache")]
        async with websockets.connect(url, **{_WS_HEADERS_KW: headers}, ping_interval=None, max_size=None) as ws:
            for hello in room.hello():
                await ws.send(hello)
            beat = asyncio.create_task(self._live_heartbeat(ws, room))
            try:
                async for raw in ws:
                    if not isinstance(raw, bytes):
                        continue
                    events, answer = room.on_frame(raw)
                    if answer:
                        await ws.send(answer)
                    useful = useful or bool(events)
                    self._publish_live(username, room, events)
                    if room.ended:
                        break
            finally:
                beat.cancel()
        return useful

    @staticmethod
    async def _live_heartbeat(ws, room: live.Room):
        while True:
            await asyncio.sleep(10)
            try:
                await ws.send(room.heartbeat())
            except websockets.exceptions.ConnectionClosed:
                return

    def _publish_live(self, username: str, room: live.Room, events: list[dict]):
        for event in events:
            event = {"username": username, "room_id": room.room_id, "viewers": room.viewers, "likes": room.likes,
                     "own": bool(event["user"]) and event["user"]["uid"] == self._own_user_id, **event}
            self._emit("live", event)
            self._spawn(self._call_plugins("on_live", event))
