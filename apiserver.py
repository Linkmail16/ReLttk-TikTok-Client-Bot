import asyncio
import hmac
import json
import os
import secrets

from aiohttp import WSMsgType, web

from . import log as _log
from .client import SendError
from .core import builder
from .core.http import TikTokError

_TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".api_token")
_EVENTS = ("status", "message", "sent", "reaction", "delete", "group_event", "poll_vote", "pin", "typing", "read",
           "streak", "streak_expiring", "call", "card_opened", "live", "log")
_MAX_UPLOAD = 100 * 2**20
_CORS = {
    "Access-Control-Allow-Origin":  "*",
    "Access-Control-Allow-Headers": "Authorization, Content-Type, X-Session",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
}


def load_token() -> str:
    token = os.environ.get("RELTTK_API_TOKEN", "").strip()
    if token:
        return token
    try:
        with open(_TOKEN_FILE, encoding="utf-8") as f:
            token = f.read().strip()
    except FileNotFoundError:
        pass
    if not token:
        token = secrets.token_urlsafe(32)
        with open(os.open(_TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(token)
    return token


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if k != "proto"}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > 2**53:
        return str(value)
    return value


def _reply(status: int = 200, **data) -> web.Response:
    return web.json_response({"ok": status < 400, **_clean(data)}, status=status,
                             dumps=lambda o: json.dumps(o, default=str))


class BadRequest(ValueError):
    pass


class ApiServer:
    def __init__(self, manager, token: str):
        self._manager = manager
        self._token = token
        self._queues: dict[asyncio.Queue, set[str]] = {}
        self._sockets: set[web.WebSocketResponse] = set()
        self._loop = asyncio.get_running_loop()
        self._runner: web.AppRunner | None = None

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._middleware], client_max_size=_MAX_UPLOAD)
        app.add_routes([
            web.get("/health", self.health),
            web.get("/api/events", self.events),
            web.get("/api/sessions", self.sessions),
            web.post("/api/sessions/{name}/start", self.session_start),
            web.post("/api/sessions/{name}/stop", self.session_stop),
            web.get("/api/conversations", self.conversations),
            web.get("/api/conversations/info", self.info),
            web.get("/api/conversations/members", self.members),
            web.get("/api/conversations/avatar", self.avatar),
            web.get("/api/conversations/join-requests", self.join_requests),
            web.post("/api/conversations/join-requests", self.answer_join),
            web.post("/api/conversations/join-approval", self.join_approval),
            web.post("/api/conversations/edit", self.edit),
            web.get("/api/conversations/background", self.download_background),
            web.post("/api/conversations/background", self.background),
            web.get("/api/bubbles", self.bubbles),
            web.post("/api/conversations/create", self.create),
            web.post("/api/conversations/members", self.change_members),
            web.post("/api/conversations/admin", self.admin),
            web.post("/api/conversations/{action:leave|dissolve|delete}", self.close_chat),
            web.post("/api/conversations/transfer", self.transfer),
            web.post("/api/conversations/nickname", self.nickname),
            web.post("/api/conversations/open", self.open_chat),
            web.post("/api/conversations/{action:accept|pin|mute|read|typing}", self.conversation_action),
            web.post("/api/conversations/read-all", self.read_all),
            web.get("/api/streaks", self.streaks),
            web.get("/api/messages", self.messages),
            web.get("/api/messages/history", self.history),
            web.get("/api/messages/download", self.download),
            web.post("/api/messages/send", self.send),
            web.post("/api/messages/{kind:photo|video}", self.upload),
            web.post("/api/messages/react", self.react),
            web.post("/api/messages/delete", self.delete),
            web.get("/api/messages/pinned", self.pinned),
            web.get("/api/messages/readers", self.readers),
            web.post("/api/translate", self.translate),
            web.get("/api/search/videos", self.search_videos),
            web.post("/api/messages/pin", self.pin),
            web.get("/api/users/{user_id}", self.user),
            web.get("/api/users/{user_id}/avatar", self.avatar),
            web.get("/api/users/{user_id}/last_seen", self.last_seen),
            web.post("/api/users/{user_id}/block", self.block),
            web.get("/api/profiles/{username}", self.profile),
            web.get("/api/profiles/{username}/videos", self.user_videos),
            web.get("/api/profiles/{username}/reposts", self.reposts),
            web.get("/api/items/{item_id}", self.item),
            web.get("/api/items/{item_id}/comments", self.comments),
            web.get("/api/items/{item_id}/subtitles", self.subtitles),
            web.get("/api/music/{music_id}", self.music),
            web.get("/api/music/{music_id}/download", self.music_file),
            web.post("/api/music/{music_id}/save", self.save_music),
            web.get("/api/feed", self.feed),
            web.get("/api/explore", self.explore),
            web.get("/api/explore/categories", self.explore_categories),
            web.get("/api/profiles/{username}/{list:followers|following|music|stickers}", self.profile_list),
            web.get("/api/profiles/{username}/stories", self.stories),
            web.post("/api/profiles/{username}/follow", self.follow),
            web.get("/api/items/{item_id}/comments/{comment_id}/replies", self.replies),
            web.post("/api/items/{item_id}/{action:like|save}", self.item_action),
            web.post("/api/items/{item_id}/comments", self.post_comment),
            web.post("/api/items/{item_id}/comments/{comment_id}/{action:like|delete}", self.comment_action),
            web.get("/api/search/{kind:users|photos|lives|stickers|suggestions}", self.search),
            web.get("/api/notifications", self.notifications),
            web.get("/api/notifications/counts", self.notification_counts),
            web.get("/api/me/{list:liked|saved|music|history|comments|blocked}", self.own_list),
            web.post("/api/me/edit", self.edit_profile),
            web.post("/api/conversations/join", self.join),
            web.post("/api/conversations/restore-streak", self.restore_streak),
            web.get("/api/lives", self.lives),
            web.get("/api/lives/{username}", self.live),
            web.post("/api/lives/{username}/{action:watch|stop|comment}", self.live_action),
        ])
        return app

    async def start(self, host: str, port: int):
        self._runner = web.AppRunner(self.app(), access_log=None, shutdown_timeout=5)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, port).start()
        _log.sinks.append(self._on_log)

    async def stop(self):
        if self._on_log in _log.sinks:
            _log.sinks.remove(self._on_log)
        await asyncio.gather(*(ws.close(code=1001) for ws in list(self._sockets)), return_exceptions=True)
        if self._runner:
            await self._runner.cleanup()

    def _authorized(self, request: web.Request) -> bool:
        header = request.headers.get("Authorization", "")
        given = header[7:] if header.startswith("Bearer ") else ""
        if not given and request.path == "/api/events":
            given = request.query.get("token", "")
        return hmac.compare_digest(given.encode("utf-8", "surrogateescape"), self._token.encode())

    @web.middleware
    async def _middleware(self, request: web.Request, handler):
        if request.method == "OPTIONS":
            return web.Response(status=204, headers=_CORS)
        if request.path != "/health" and not self._authorized(request):
            resp = _reply(401, error="missing or wrong token")
        else:
            try:
                resp = await handler(request)
            except web.HTTPException as e:
                resp = _reply(e.status, error=e.reason)
            except ValueError as e:
                resp = _reply(400, error=str(e))
            except (SendError, TikTokError, OSError) as e:
                resp = _reply(502, error=str(e))
            except Exception as e:
                _log.error("api", f"{request.method} {request.path}: {type(e).__name__}: {e}")
                resp = _reply(500, error="internal error, see the bot's console")
        if not resp.prepared:
            resp.headers.update(_CORS)
        return resp

    def _client(self, request: web.Request):
        name = request.query.get("session") or request.headers.get("X-Session")
        clients = self._manager.clients
        if name:
            if name not in clients:
                raise web.HTTPNotFound(reason=f"session not running: {name}")
            return clients[name]
        if len(clients) != 1:
            raise BadRequest("choose a session with ?session=<name>" if clients else "no session is running")
        return next(iter(clients.values()))

    @staticmethod
    async def _body(request: web.Request, *required: str) -> dict:
        try:
            data = await request.json()
        except (ValueError, LookupError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise BadRequest("the body must be a JSON object")
        for key in required:
            if data.get(key) in (None, ""):
                raise BadRequest(f"{key} is required")
        return data

    @staticmethod
    def _flag(body: dict, key: str, default: bool = False) -> bool:
        value = body.get(key, default)
        if not isinstance(value, bool):
            raise BadRequest(f"{key} must be true or false")
        return value

    @staticmethod
    def _id(body: dict, key: str) -> str:
        value = str(body[key])
        if not value.isdecimal() or int(value) >= 2**64:
            raise BadRequest(f"{key} must be an id")
        return value

    @staticmethod
    def _int(request: web.Request, key: str, default: int, top: int) -> int:
        value = request.query.get(key, str(default))
        if not value.isdecimal():
            raise BadRequest(f"{key} must be a number")
        return min(int(value), top)

    @staticmethod
    def _query(request: web.Request, key: str) -> str:
        value = request.query.get(key, "")
        if not value:
            raise BadRequest(f"{key} is required")
        return value

    @staticmethod
    def _cached(client, message_id) -> dict:
        msg = client.get_message(str(message_id))
        if not msg:
            raise web.HTTPNotFound(reason="message not in the local cache, load it with /api/messages/history")
        return msg

    def publish(self, session: str, event: str, data: dict):
        payload = None
        for queue, wanted in self._queues.items():
            if event not in wanted:
                continue
            payload = payload or json.dumps({"event": event, "session": session, "data": _clean(data)},
                                            default=str)
            if not queue.full():
                queue.put_nowait(payload)

    def _on_log(self, level: str, tag: str, text: str):
        self._loop.call_soon_threadsafe(self.publish, "", "log", {"level": level, "tag": tag, "text": text})

    async def events(self, request: web.Request) -> web.StreamResponse:
        wanted = set(filter(None, request.query.get("events", "").split(","))) or set(_EVENTS)
        if wanted - set(_EVENTS):
            raise BadRequest(f"unknown events, use: {', '.join(_EVENTS)}")
        ws = web.WebSocketResponse(heartbeat=30, timeout=2)
        await ws.prepare(request)
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._queues[queue] = wanted
        self._sockets.add(ws)
        if "status" in wanted:
            for client in self._manager.clients.values():
                queue.put_nowait(json.dumps({"event": "status", "session": client.status()["session"],
                                             "data": client.status()}))

        async def _writer():
            try:
                while True:
                    await ws.send_str(await queue.get())
            except Exception:
                await ws.close()

        writer = asyncio.create_task(_writer())
        try:
            async for incoming in ws:
                if incoming.type == WSMsgType.ERROR:
                    break
        finally:
            writer.cancel()
            self._queues.pop(queue, None)
            self._sockets.discard(ws)
        return ws

    async def health(self, request):
        return _reply(service="relttk")

    async def sessions(self, request):
        return _reply(sessions=self._manager.status())

    async def session_start(self, request):
        name = request.match_info["name"]
        if not self._manager.start(name):
            raise web.HTTPNotFound(reason=f"no saved session: {name}")
        return _reply(session=name)

    async def session_stop(self, request):
        name = request.match_info["name"]
        if not self._manager.stop(name):
            raise web.HTTPNotFound(reason=f"session not running: {name}")
        return _reply(session=name)

    async def conversations(self, request):
        client = self._client(request)
        kind = request.query.get("type", "all")
        getters = {"all": client.get_conversations, "private": client.get_private_chats,
                   "groups": client.get_groups, "requests": client.get_requests, "unread": client.get_unread}
        if kind not in getters:
            raise BadRequest(f"type must be one of: {', '.join(getters)}")
        return _reply(conversations=await getters[kind]())

    async def info(self, request):
        client, conv_id = self._client(request), self._query(request, "conv_id")
        get = client.get_conversation if conv_id.startswith("0:1:") else client.get_group
        return _reply(conversation=await get(conv_id))

    async def members(self, request):
        return _reply(members=await self._client(request).get_group_members(self._query(request, "conv_id")))

    async def join_requests(self, request):
        return _reply(requests=await self._client(request).get_join_requests(self._query(request, "conv_id")))

    async def answer_join(self, request):
        client, body = self._client(request), await self._body(request, "request_id")
        await client.answer_join_request(self._id(body, "request_id"), self._flag(body, "value", True))
        return _reply()

    async def join_approval(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        await client.set_join_approval(str(body["conv_id"]), self._flag(body, "value", True))
        return _reply()

    @staticmethod
    def _uids(body: dict, key: str) -> list[str]:
        uids = body.get(key) or []
        if not isinstance(uids, list) or not all(str(u).isdecimal() for u in uids):
            raise BadRequest(f"{key} must be a list of user ids")
        return [str(u) for u in uids]

    async def create(self, request):
        client, body = self._client(request), await self._body(request, "members")
        return _reply(conv_id=await client.create_group(self._uids(body, "members"), str(body.get("name") or "")))

    async def change_members(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        add, remove = self._uids(body, "add"), self._uids(body, "remove")
        if not add and not remove:
            raise BadRequest("add or remove is required")
        failed = await client.remove_members(str(body["conv_id"]), remove) if remove else []
        try:
            failed += await client.add_members(str(body["conv_id"]), add) if add else []
        except (SendError, TikTokError, OSError) as e:
            if not remove:
                raise
            return _reply(502, error=f"people were removed, but nobody was added: {e}", failed=failed + add)
        return _reply(failed=failed)

    async def admin(self, request):
        client, body = self._client(request), await self._body(request, "conv_id", "user_id")
        await client.set_admin(str(body["conv_id"]), self._id(body, "user_id"), self._flag(body, "value", True))
        return _reply()

    async def close_chat(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        await {"leave": client.leave_group, "dissolve": client.dissolve_group,
               "delete": client.delete_conversation}[request.match_info["action"]](str(body["conv_id"]))
        return _reply()

    async def transfer(self, request):
        client, body = self._client(request), await self._body(request, "conv_id", "user_id")
        await client.transfer_group(str(body["conv_id"]), self._id(body, "user_id"))
        return _reply()

    async def nickname(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        await client.set_group_nickname(str(body["conv_id"]), str(body.get("nickname") or ""))
        return _reply()

    async def open_chat(self, request):
        client, body = self._client(request), await self._body(request)
        if body.get("username") and not body.get("user_id"):
            return _reply(conv_id=await client.get_chat_by_username(str(body["username"])))
        if body.get("user_id") in (None, ""):
            raise BadRequest("user_id or username is required")
        return _reply(conv_id=await client.get_chat_with(self._id(body, "user_id")))

    async def edit(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        changes = {k: str(body[k]) for k in ("name", "description") if body.get(k) is not None}
        await client.edit_group(str(body["conv_id"]), **changes)
        return _reply()

    async def background(self, request):
        client, conv_id, data = self._client(request), self._query(request, "conv_id"), await request.read()
        remove = request.query.get("remove") in ("1", "true")
        if bool(data) == remove:
            raise BadRequest("the body must be the photo, or use remove=true without a body")
        await client.set_background(conv_id, data or None)
        return _reply()

    async def download_background(self, request):
        result = await self._client(request).download_background(self._query(request, "conv_id"))
        if not result:
            raise web.HTTPNotFound(reason="that chat has no background")
        return self._file(*result)

    async def bubbles(self, request):
        return _reply(bubbles=self._client(request).get_bubbles())

    async def streaks(self, request):
        return _reply(streaks=await self._client(request).get_streaks())

    async def conversation_action(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        conv_id, action, on = str(body["conv_id"]), request.match_info["action"], self._flag(body, "value", True)
        if action == "read":
            await client.mark_read(conv_id)
        elif action == "typing":
            await client.send_typing(conv_id, on)
        else:
            done = await {"accept": lambda: client.accept_request(conv_id),
                          "pin":    lambda: client.set_pinned(conv_id, on),
                          "mute":   lambda: client.set_muted(conv_id, on)}[action]()
            if not done:
                return _reply(502, error="TikTok didn't apply the change")
        return _reply()

    async def messages(self, request):
        msgs = self._client(request).get_messages(request.query.get("conv_id", ""), self._int(request, "limit", 50, 1000))
        return _reply(messages=msgs)

    async def history(self, request):
        page = await self._client(request).fetch_history_page(
            self._query(request, "conv_id"), self._int(request, "count", 20, 50),
            self._int(request, "cursor", 0, 2**63))
        return _reply(**page)

    async def download(self, request):
        client = self._client(request)
        result = await client.download(self._cached(client, self._query(request, "id")))
        if not result:
            raise web.HTTPNotFound(reason="nothing to download in that message")
        return self._file(*result)

    async def avatar(self, request):
        client, user_id = self._client(request), request.match_info.get("user_id", "")
        result = await (client.download_avatar(user_id=user_id) if user_id
                        else client.download_avatar(self._query(request, "conv_id")))
        if not result:
            raise web.HTTPNotFound(reason="there is no photo")
        return self._file(*result)

    @staticmethod
    def _file(data: bytes, filename: str) -> web.Response:
        return web.Response(body=data, content_type="application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{os.path.basename(filename)}"'})

    async def send(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        conv_id = str(body["conv_id"])
        given = [k for k in ("text", "video_id", "video_url", "profile", "live", "gif", "music", "card", "poll", "sticker", "invite", "message", "comment", "banner", "pet_invite") if body.get(k)]
        if len(given) != 1:
            raise BadRequest("send exactly one of: text, video_id, video_url, profile, live, gif, music, card, poll, sticker, invite, message, comment, banner, pet_invite")
        who = {}
        for key in ("visible_to", "hidden_from"):
            if key in body:
                who[key] = self._uids(body, key)
        if body.get("bubble"):
            if given != ["text"]:
                raise BadRequest("bubble only works with text")
            who["bubble"] = body["bubble"]
        if given == ["text"]:
            quoted = self._cached(client, body["reply_to"]) if body.get("reply_to") else None
            mentions = body.get("mentions")
            if mentions is not None and not isinstance(mentions, dict):
                raise BadRequest("mentions must be an object: {name: user id}")
            sent = await client.send_message(conv_id, str(body["text"]), msg=quoted, mentions=mentions, **who)
        elif given == ["message"]:
            message = body["message"]
            if not isinstance(message, dict) or builder.read(message, [])[0] in ("photo", "video_file"):
                raise BadRequest("message must be an object. To send files use /api/messages/photo or /video")
            message = await client.generate_message(message, check=self._flag(body, "check", True))
            sent = await client.relay_message(conv_id, message, check=False, **who)
            return self._sent(sent, fixes=message["fixes"])
        elif given == ["comment"]:
            comment = body["comment"]
            if not isinstance(comment, dict) or not comment.get("video_id") or not comment.get("comment_id"):
                raise BadRequest("comment must be an object with video_id and comment_id")
            sent = await client.send_comment(conv_id, str(comment["video_id"]), str(comment["comment_id"]), **who)
        elif given == ["banner"]:
            images = body.get("images")
            if images is not None and not isinstance(images, list):
                raise BadRequest("images must be a list")
            sent = await client.send_banner(conv_id, str(body["banner"]), str(body.get("subtitle") or ""), images,
                                            str(body.get("collection_id") or "1"), **who)
        elif given == ["pet_invite"]:
            sent = await client.send_pet_invite(conv_id, **who)
        elif given == ["card"]:
            sent = await client.send_card(conv_id, str(body["card"]), str(body.get("title") or ""),
                                          str(body.get("signature") or ""),
                                          design=str(body.get("design") or "normal"), **who)
        elif given == ["poll"]:
            options, hours = body.get("options"), body.get("hours", 24)
            if not isinstance(options, list) or isinstance(hours, bool) or not isinstance(hours, (int, float)):
                raise BadRequest("a poll needs options (a list) and hours (a number)")
            sent = await client.send_poll(conv_id, str(body["poll"]), options,
                                          multiple=self._flag(body, "multiple"), hours=hours, **who)
        elif given == ["sticker"]:
            sticker = str(body["sticker"])
            sent = await client.send_sticker(conv_id, sticker if ":" in sticker else self._cached(client, sticker), **who)
        else:
            kind = given[0]
            method = {"video_id": client.send_video, "video_url": client.send_video_url, "profile": client.send_profile,
                      "live": client.send_live, "gif": client.send_gif, "music": client.send_music,
                      "invite": client.send_group_invite}[kind]
            sent = await method(conv_id, str(body[kind]), **who)
        return self._sent(sent)

    async def upload(self, request):
        client, conv_id, data = self._client(request), self._query(request, "conv_id"), await request.read()
        if not data:
            raise BadRequest("the body must be the file")
        method = client.send_photo if request.match_info["kind"] == "photo" else client.send_video_file
        return self._sent(await method(conv_id, data))

    @staticmethod
    def _sent(sent: tuple[int, str], **extra) -> web.Response:
        return _reply(server_id=str(sent[0] or ""), client_id=sent[1], confirmed=bool(sent[0]), **extra)

    async def react(self, request):
        client, body = self._client(request), await self._body(request, "id", "emoji")
        fn = client.remove_reaction if self._flag(body, "remove") else client.send_reaction
        await fn(msg=self._cached(client, body["id"]), emoji=str(body["emoji"]))
        return _reply()

    async def delete(self, request):
        client, body = self._client(request), await self._body(request, "id")
        fn = client.delete_message_everyone if self._flag(body, "everyone") else client.delete_message
        await fn(msg=self._cached(client, body["id"]))
        return _reply()

    async def read_all(self, request):
        return _reply(done=await self._client(request).mark_all_read())

    async def user_videos(self, request):
        return _reply(videos=await self._client(request).get_user_videos(
            request.match_info["username"], self._int(request, "count", 30, 200)))

    async def comments(self, request):
        return _reply(comments=await self._client(request).get_comments(
            request.match_info["item_id"], self._int(request, "count", 20, 200)))

    async def readers(self, request):
        client = self._client(request)
        return _reply(readers=await client.get_readers(self._cached(client, self._query(request, "id"))))

    async def translate(self, request):
        client, body = self._client(request), await self._body(request, "text")
        return _reply(text=await client.translate(str(body["text"]), str(body.get("to") or "en")))

    async def search_videos(self, request):
        return _reply(videos=await self._client(request).search_videos(
            self._query(request, "q"), self._int(request, "count", 12, 200)))

    async def reposts(self, request):
        return _reply(videos=await self._client(request).get_reposts(
            request.match_info["username"], self._int(request, "count", 30, 200)))

    async def subtitles(self, request):
        text = await self._client(request).get_subtitles(request.match_info["item_id"], request.query.get("language", ""))
        if text is None:
            raise web.HTTPNotFound(reason="this video has no subtitles")
        return _reply(text=text)

    async def music_file(self, request):
        result = await self._client(request).download_music(request.match_info["music_id"])
        if not result:
            raise web.HTTPNotFound(reason="sound not found")
        return self._file(*result)

    async def pinned(self, request):
        return _reply(messages=await self._client(request).get_pinned_messages(self._query(request, "conv_id")))

    async def pin(self, request):
        client, body = self._client(request), await self._body(request, "conv_id", "id")
        fn = client.pin_message if self._flag(body, "value", True) else client.unpin_message
        await fn(str(body["conv_id"]), self._id(body, "id"))
        return _reply()

    async def user(self, request):
        user = await self._client(request).get_user(request.match_info["user_id"])
        if not user:
            raise web.HTTPNotFound(reason="user not found")
        return _reply(user=user)

    async def last_seen(self, request):
        return _reply(last_seen=self._client(request).last_seen(request.match_info["user_id"]))

    async def block(self, request):
        client, body = self._client(request), await self._body(request)
        fn = client.block_user if self._flag(body, "value", True) else client.unblock_user
        if not await fn(request.match_info["user_id"]):
            return _reply(502, error="TikTok didn't apply the change")
        return _reply()

    async def profile(self, request):
        return _reply(profile=await self._client(request).get_profile(request.match_info["username"]))

    async def item(self, request):
        item = await self._client(request).get_item(request.match_info["item_id"])
        if item is None:
            return _reply(502, error="couldn't ask TikTok for the video")
        if not (item.get("itemInfo") or {}).get("itemStruct"):
            raise web.HTTPNotFound(reason="video not found")
        return _reply(item=item)

    async def music(self, request):
        music = await self._client(request).get_music(request.match_info["music_id"])
        if music is None:
            return _reply(502, error="couldn't ask TikTok for the sound")
        if not (music.get("musicInfo") or {}).get("music"):
            raise web.HTTPNotFound(reason="sound not found")
        return _reply(music=music)

    async def feed(self, request):
        client, kind, count = self._client(request), request.query.get("type", "foryou"), self._int(request, "count", 12, 100)
        getters = {"foryou": client.get_feed, "following": client.get_following_feed, "friends": client.get_friends_feed}
        if kind not in getters:
            raise BadRequest(f"type must be one of: {', '.join(getters)}")
        return _reply(videos=await getters[kind](count))

    async def explore(self, request):
        return _reply(videos=await self._client(request).get_explore(
            self._int(request, "category", 120, 10**6), self._int(request, "count", 8, 100)))

    async def explore_categories(self, request):
        return _reply(categories=await self._client(request).get_explore_categories())

    async def profile_list(self, request):
        client, name = self._client(request), request.match_info["list"]
        getter = {"followers": client.get_followers, "following": client.get_following_of,
                  "music": client.get_artist_music, "stickers": client.get_profile_stickers}[name]
        found = await getter(request.match_info["username"], self._int(request, "count", 30, 200))
        return _reply(**{name if name in ("music", "stickers") else "users": found})

    async def stories(self, request):
        return _reply(videos=await self._client(request).get_stories(request.match_info["username"]))

    async def follow(self, request):
        client, body = self._client(request), await self._body(request)
        fn = client.follow_user if self._flag(body, "value", True) else client.unfollow_user
        return _reply(relation=await fn(request.match_info["username"]))

    async def replies(self, request):
        return _reply(comments=await self._client(request).get_replies(
            request.match_info["item_id"], request.match_info["comment_id"], self._int(request, "count", 20, 200)))

    async def item_action(self, request):
        client, body = self._client(request), await self._body(request)
        fn = {"like": client.like_video, "save": client.save_video}[request.match_info["action"]]
        await fn(request.match_info["item_id"], self._flag(body, "value", True))
        return _reply()

    async def post_comment(self, request):
        client, body = self._client(request), await self._body(request, "text")
        return _reply(comment=await client.post_comment(
            request.match_info["item_id"], str(body["text"]), str(body.get("reply_to") or "")))

    async def comment_action(self, request):
        client, body, ids = self._client(request), await self._body(request), request.match_info
        if ids["action"] == "like":
            await client.like_comment(ids["item_id"], ids["comment_id"], self._flag(body, "value", True))
        else:
            await client.delete_comment(ids["item_id"], ids["comment_id"])
        return _reply()

    async def save_music(self, request):
        client, body = self._client(request), await self._body(request)
        await client.save_music(request.match_info["music_id"], self._flag(body, "value", True))
        return _reply()

    async def search(self, request):
        client, kind = self._client(request), request.match_info["kind"]
        if kind == "stickers":
            return _reply(stickers=await client.search_stickers(request.query.get("q", "")))
        keyword = self._query(request, "q")
        if kind == "users":
            return _reply(users=await client.search_users(keyword, self._int(request, "offset", 0, 10**6)))
        if kind == "suggestions":
            return _reply(suggestions=await client.get_suggestions(keyword))
        count = self._int(request, "count", 12, 200)
        if kind == "lives":
            return _reply(lives=await client.search_lives(keyword, count))
        return _reply(videos=await client.search_photos(keyword, count))

    async def notifications(self, request):
        return _reply(notifications=await self._client(request).get_notifications(
            request.query.get("type", "all"), self._int(request, "count", 20, 200), request.query.get("mark_read") in ("1", "true")))

    async def notification_counts(self, request):
        return _reply(counts=await self._client(request).get_notification_counts())

    async def own_list(self, request):
        client, name = self._client(request), request.match_info["list"]
        getter, field = {"liked": (client.get_liked_videos, "videos"), "saved": (client.get_saved_videos, "videos"),
                         "music": (client.get_saved_music, "music"), "history": (client.get_watch_history, "videos"),
                         "comments": (client.get_comment_history, "comments"), "blocked": (client.get_blocked, "users")}[name]
        return _reply(**{field: await getter(self._int(request, "count", 20, 200))})

    async def edit_profile(self, request):
        client, body = self._client(request), await self._body(request)
        await client.edit_profile(**{k: str(body[k]) for k in ("nickname", "bio") if body.get(k) is not None})
        return _reply()

    async def join(self, request):
        client, body = self._client(request), await self._body(request, "invite")
        return _reply(joined=await client.join_group(str(body["invite"])))

    async def restore_streak(self, request):
        client, body = self._client(request), await self._body(request, "conv_id")
        await client.restore_streak(str(body["conv_id"]))
        return _reply()

    async def lives(self, request):
        client = self._client(request)
        return _reply(lives=await client.get_lives(self._int(request, "count", 12, 100)), watching=client.watched_lives())

    async def live(self, request):
        return _reply(live=await self._client(request).get_live(request.match_info["username"]))

    async def live_action(self, request):
        client, username, action = self._client(request), request.match_info["username"], request.match_info["action"]
        if action == "stop":
            return _reply(stopped=client.stop_live(username))
        if action == "comment":
            body = await self._body(request, "text")
            return _reply(id=await client.send_live_comment(username, str(body["text"])))
        room = await client.watch_live(username)
        if not room:
            raise web.HTTPNotFound(reason=f"{username} is not live")
        return _reply(live=room)
