import asyncio
import importlib.util
import io
import json
import os
import pathlib
import re
import sqlite3
import sys
import threading
import time
import uuid
import weakref
import zipfile
from datetime import datetime

import websockets
from websockets.exceptions import ConnectionClosed

from . import config, console
from . import log as _log
from .core import api, bubbles, builder, http, im, media, messages, upload
from .core.signer_client import UA
from .social import Social

_WS_HEADERS_KW = "additional_headers" if tuple(int(x) for x in websockets.__version__.split(".")[:2]) >= (14, 0) else "extra_headers"
_USER_CACHE_TTL = 60
_CACHE_LIMIT = 1000
_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "messages.db")
_FALLBACK_SHORT_ID = 7305620471088775430
_SEEN_EVENTS = ("message", "reaction", "delete", "poll_vote", "card_opened", "read", "typing")
_NOT_ACTIVITY = ("group_event", "system")


class _BotRestart(Exception): pass
class _BotStop(Exception): pass


class SendError(RuntimeError):
    pass


class LttkClient(Social):
    def __init__(self, username: str | None = None, managed: bool = False):
        self._managed = managed
        self._active_session = username
        if username:
            from .qrlogin import load_session
            self._cookies = load_session(username)
        else:
            self._cookies = dict(config.COOKIES)

        self.websocket = None
        self.connected = False
        self.needs_login = False
        self.logged_in_as = ""
        self._own_user_id: str = http.own_uid_from_cookies(self._cookies)
        self._plugins: dict[str, object] = {}
        self._plugin_mtimes: dict[str, float] = {}
        self._user_cache: dict[str, dict] = {}
        self._group_refresh: dict[str, asyncio.TimerHandle] = {}
        self._typing_now: dict[tuple[str, str], asyncio.TimerHandle] = {}
        self._convs: dict[str, dict] = {}
        self._inbox_loaded_at = 0.0
        self._inbox_tries = 0
        self._inbox_error = ""
        self._inbox_lock = asyncio.Lock()
        self._chat_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._names_failed: dict[str, float] = {}
        self._accept_retry: dict[str, float] = {}
        self._accepted_strangers: set[str] = set()
        self._stranger_fail_counts: dict[str, int] = {}
        self._sent_echo: dict[str, dict] = {}
        self._pending: dict[str, asyncio.Future] = {}
        self._sending: dict[int, str] = {}
        self._requests: dict[int, asyncio.Future] = {}
        self._typing_sent: dict[str, float] = {}
        self._last_pin: tuple = ()
        self._votes: dict[tuple[str, str], int] = {}
        self._seen: dict[str, None] = {}
        self._streaks: dict[str, dict] = {}
        self._streaks_loaded = False
        self._streak_alerts: set[tuple] = set()
        self._listeners: list = []
        self._waiting: list[tuple] = []
        self._lives: dict[str, tuple[str, asyncio.Task]] = {}
        self._tasks: set[asyncio.Task] = set()
        self._init_msg_db()

    @staticmethod
    async def _run(fn, *args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def add_listener(self, callback):
        self._listeners.append(callback)

    def remove_listener(self, callback):
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _emit(self, event: str, data: dict):
        if event in _SEEN_EVENTS and data.get("kind") not in _NOT_ACTIVITY:
            self._saw(data["sender_id"], data["conv_id"], event, data.get("time"))
        for callback in list(self._listeners):
            try:
                callback(event, data)
            except Exception as e:
                _log.error("lttk", f"error in listener: {e}")

    def status(self) -> dict:
        return {"session": self._active_session or "", "user_id": self._own_user_id,
                "connected": self.connected, "needs_login": self.needs_login}

    def _set_connected(self, connected: bool):
        if connected != self.connected:
            self.connected = connected
            self._emit("status", self.status())

    def _plugins_dir(self) -> str:
        return os.path.join(os.path.dirname(__file__), "plugins")

    def _load_plugins(self):
        pdir = self._plugins_dir()
        current = set()
        try:
            files = os.listdir(pdir)
        except OSError as e:
            _log.error("lttk", f"couldn't read the plugins folder: {e}")
            return
        for fname in files:
            if not fname.endswith(".py") or fname.startswith(("_", ".")):
                continue
            name = fname[:-3]
            path = os.path.join(pdir, fname)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            current.add(name)
            if self._plugin_mtimes.get(name) != mtime:
                action = "new" if name not in self._plugins else "modified"
                self._plugin_mtimes[name] = mtime
                try:
                    spec = importlib.util.spec_from_file_location(f"bot.plugins.{name}", path)
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[spec.name] = mod
                    spec.loader.exec_module(mod)
                    self._plugins[name] = mod
                    _log.plugin("lttk", action, name)
                except (Exception, SystemExit) as e:
                    _log.error("lttk", f"error loading plugin {name}: {type(e).__name__}: {e}")
        for name in list(self._plugin_mtimes):
            if name not in current:
                del self._plugin_mtimes[name]
                if self._plugins.pop(name, None):
                    _log.plugin("lttk", "deleted", name)

    async def _watch_plugins(self):
        while True:
            await asyncio.sleep(1)
            self._load_plugins()

    async def _call_plugins(self, hook: str, data: dict):
        for name, plugin in list(self._plugins.items()):
            fn = getattr(plugin, hook, None)
            if not fn:
                continue
            try:
                await fn(self, data)
            except Exception as e:
                _log.error("lttk", f"error in plugin {name} ({hook}): {type(e).__name__}: {e}")

    def _init_msg_db(self):
        self._msg_db = db = sqlite3.connect(_DB_PATH, timeout=0.5, check_same_thread=False)
        columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
        if columns and "account" not in columns:
            db.execute("ALTER TABLE messages RENAME TO old_messages")
        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                account TEXT,
                msg_id TEXT,
                conv_id TEXT,
                sender_id TEXT,
                awe_type INTEGER,
                ts INTEGER,
                data TEXT,
                client_id TEXT,
                msg_index TEXT,
                PRIMARY KEY (account, msg_id)
            )
        """)
        if columns and "account" not in columns:
            extra = [c if c in columns else "NULL" for c in ("client_id", "msg_index")]
            db.execute("INSERT INTO messages SELECT '', msg_id, conv_id, sender_id, awe_type, ts, data, "
                       f"{', '.join(extra)} FROM old_messages ORDER BY rowid")
            db.execute("DROP TABLE old_messages")
        for name, column in (("idx_conv", "conv_id, ts"), ("idx_client", "client_id"), ("idx_index", "msg_index")):
            db.execute(f"CREATE INDEX IF NOT EXISTS {name} ON messages({column})")
        db.execute("CREATE TABLE IF NOT EXISTS last_seen (account TEXT, user_id TEXT, ts INTEGER, conv_id TEXT, action TEXT, "
                   "PRIMARY KEY (account, user_id))")
        db.commit()
        self._claim_old_messages()

    def _claim_old_messages(self):
        uid = self._own_user_id
        if not uid:
            return
        try:
            self._msg_db.execute(
                "UPDATE OR IGNORE messages SET account = ? WHERE account = '' AND (conv_id LIKE ? OR conv_id LIKE ?)",
                (uid, f"0:1:{uid}:%", f"0:1:%:{uid}"))
            self._msg_db.commit()
        except sqlite3.Error as e:
            _log.warn("lttk", f"couldn't update the message cache: {e}")

    def _store_msg(self, *msgs: dict):
        account = self._own_user_id
        try:
            self._msg_db.executemany(
                "INSERT OR REPLACE INTO messages(account, msg_id, conv_id, sender_id, awe_type, ts, data, client_id, msg_index)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                [(account, m["server_id"], m["conv_id"], m["sender_id"], m["awe_type"], m["time"],
                  json.dumps(m, default=str), m["client_msg_id"], m["msg_id"]) for m in msgs]
            )
            self._msg_db.execute(
                "DELETE FROM messages WHERE account = ? AND rowid NOT IN"
                " (SELECT rowid FROM messages WHERE account = ? ORDER BY rowid DESC LIMIT ?)",
                (account, account, _CACHE_LIMIT))
            self._msg_db.commit()
        except (sqlite3.Error, OverflowError) as e:
            self._msg_db.rollback()
            _log.warn("lttk", f"couldn't save a message in the cache: {e}")

    def get_message(self, msg_id: str) -> dict | None:
        key = str(msg_id)
        if not key or key == "0":
            return None
        try:
            row = self._msg_db.execute(
                "SELECT data FROM messages WHERE account = ? AND (msg_id = ? OR client_id = ? OR msg_index = ?)",
                (self._own_user_id, key, key, key)).fetchone()
        except sqlite3.Error as e:
            _log.warn("lttk", f"couldn't read the message cache: {e}")
            row = None
        return json.loads(row[0]) if row else self._sent_echo.get(key)

    def get_messages(self, conv_id: str = "", limit: int = 50) -> list[dict]:
        where, args = ("AND conv_id = ?", (conv_id,)) if conv_id else ("", ())
        rows = self._msg_db.execute(
            f"SELECT data FROM messages WHERE account = ? {where} ORDER BY ts DESC LIMIT ?",
            (self._own_user_id, *args, limit)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def _saw(self, user_id: str, conv_id: str, action: str, ts: int | None = None):
        if user_id in ("", "0", self._own_user_id):
            return
        try:
            self._msg_db.execute(
                "INSERT INTO last_seen VALUES (?,?,?,?,?) ON CONFLICT(account, user_id) DO UPDATE SET"
                " ts = excluded.ts, conv_id = excluded.conv_id, action = excluded.action WHERE excluded.ts >= ts",
                (self._own_user_id, user_id, ts or int(time.time() * 1000), conv_id, action))
            self._msg_db.commit()
        except (sqlite3.Error, OverflowError) as e:
            self._msg_db.rollback()
            _log.warn("lttk", f"couldn't save when a user was last seen: {e}")

    def last_seen(self, user_id: str) -> dict | None:
        who = self._own_user_id, str(user_id)
        if who[0] == who[1]:
            return None
        found = self._msg_db.execute(
            "SELECT ts, conv_id, action FROM last_seen WHERE account = ? AND user_id = ?", who).fetchall()
        cached = self._msg_db.execute(
            "SELECT ts, conv_id, data FROM messages WHERE account = ? AND sender_id = ? ORDER BY ts DESC LIMIT 20", who).fetchall()
        found += [(ts, conv_id, "message") for ts, conv_id, data in cached if json.loads(data)["kind"] not in _NOT_ACTIVITY]
        if not found:
            return None
        ts, conv_id, action = max(found, key=lambda row: row[0])
        return {"user_id": str(user_id), "time": ts, "conv_id": conv_id, "action": action}

    def _forget(self, column: str, value: str):
        try:
            self._msg_db.execute(f"DELETE FROM messages WHERE account = ? AND {column} = ?", (self._own_user_id, str(value)))
            self._msg_db.commit()
        except sqlite3.Error as e:
            self._msg_db.rollback()
            _log.warn("lttk", f"couldn't delete from the message cache: {e}")

    def _mark_recalled(self, conv_id: str, server_id: str) -> dict | None:
        original = self.get_message(server_id)
        if original and original.get("conv_short_id") is not None:
            self._store_msg({**original, "kind": "recalled", "text": "", "content": "", "proto": {}, "recalled": True})
        last = self._convs.get(conv_id, {}).get("last_message")
        if last and last["server_id"] == str(server_id):
            self._convs[conv_id]["last_message"] = {**last, "kind": "recalled", "text": "", "content": ""}
        return original

    def _remember_convs(self, convs: list[dict]):
        for c in convs:
            old = self._convs.get(c["conv_id"], {})
            c["last_index"] = max(c["last_index"], old.get("last_index", 0))
            c["badge"] = max(c["badge"], old.get("badge", 0))
            c["peer_read"] = old.get("peer_read", 0)
            self._convs[c["conv_id"]] = c

    async def _conv(self, conv_id: str, strict: bool = False) -> dict:
        if not conv_id:
            raise ValueError("conv_id is required")
        known = self._convs.get(conv_id)
        if known and known.get("short_id"):
            return known
        error = await self._ensure_inbox()
        known = self._convs.get(conv_id)
        if known and known.get("short_id"):
            return known
        if strict and error:
            raise http.TikTokError(f"couldn't load the chats: {error}")
        if strict:
            raise ValueError(f"unknown chat: {conv_id}")
        group = im.conv_type_of(conv_id) == 2
        return {"conv_id": conv_id, "inbox": im.INBOX_GROUPS if group else im.INBOX_PRIVATE,
                "short_id": int(conv_id) if group and conv_id.isdigit() else _FALLBACK_SHORT_ID,
                "last_index": 0, "badge": 0}

    async def _ensure_inbox(self) -> str:
        tries = self._inbox_tries
        async with self._inbox_lock:
            if self._inbox_loaded_at and time.monotonic() - self._inbox_loaded_at <= 60:
                return ""
            if self._inbox_tries != tries:
                return self._inbox_error
            try:
                await self._load_inbox()
            except Exception as e:
                _log.warn("lttk", f"couldn't load the inbox: {e}")
                self._inbox_tries += 1
                self._inbox_error = str(e) or type(e).__name__
                return self._inbox_error
            self._inbox_loaded_at = time.monotonic()
            return ""

    async def _accepted_conv(self, conv_id: str, strict: bool = False) -> dict:
        conv = await self._conv(conv_id, strict)
        if "is_request" not in conv and im.conv_type_of(conv_id) == 1 and not config.AUTO_ACCEPT_REQUESTS:
            try:
                await self.get_requests()
            except (http.TikTokError, OSError) as e:
                _log.warn("lttk", f"couldn't check the message requests: {e}")
            else:
                conv = self._convs.get(conv_id, conv)
                conv.setdefault("is_request", False)
        if conv.get("is_request"):
            raise ValueError("this chat is still a message request, accept it first")
        return conv

    def _learn_conv(self, msg: dict, badge: int = 0):
        conv = self._convs.setdefault(msg["conv_id"], {
            "conv_id": msg["conv_id"], "last_index": 0, "badge": 0,
            "inbox": im.INBOX_GROUPS if msg["is_group"] else im.INBOX_PRIVATE,
        })
        if msg["conv_short_id"]:
            conv["short_id"] = msg["conv_short_id"]
        conv["last_index"] = max(conv["last_index"], int(msg["msg_id"] or 0))
        conv["badge"] = max(conv["badge"], badge)
        if msg["kind"] != "hidden":
            conv["last_message"], conv["last_time"] = msg, msg["time"]
            conv["unread"] = 0 if msg["own"] else conv.get("unread", 0) + 1

    async def _load_inbox(self) -> list[dict]:
        convs = await self._run(api.get_conversations, self._cookies, own_user_id=self._own_user_id)
        self._remember_convs(convs)
        return convs

    async def get_conversations(self) -> list[dict]:
        convs = await self._load_inbox()
        try:
            await self._load_streaks()
        except Exception as e:
            _log.warn("lttk", f"couldn't load the streaks: {e}")
        for c in convs:
            c["streak"] = self.get_streak(c["conv_id"])
        return convs

    async def get_groups(self) -> list[dict]:
        return [c for c in await self.get_conversations() if c["is_group"]]

    async def get_private_chats(self) -> list[dict]:
        return [c for c in await self.get_conversations() if not c["is_group"]]

    async def get_unread(self) -> list[dict]:
        return [c for c in await self.get_conversations() if c["unread"]]

    async def mark_all_read(self) -> int:
        done = 0
        for c in await self.get_unread():
            try:
                await self.mark_read(c["conv_id"])
                done += 1
            except ValueError as e:
                _log.warn("lttk", f"couldn't mark {c['conv_id']} as read: {e}")
            await asyncio.sleep(0.3)
        return done

    async def get_requests(self) -> list[dict]:
        convs = await self._run(api.get_conversations, self._cookies,
                                own_user_id=self._own_user_id, requests=True)
        self._remember_convs(convs)
        return convs

    async def accept_request(self, conv_id: str) -> bool:
        ok = await self._run(api.accept_stranger, conv_id, im.peer_of(conv_id, self._own_user_id), self._cookies)
        if ok:
            self._accepted_strangers.add(conv_id)
            if conv_id in self._convs:
                self._convs[conv_id].update(is_request=False, inbox=im.INBOX_PRIVATE)
        return ok

    async def get_conversation(self, conv_id: str) -> dict:
        conv = await self._conv(conv_id, strict=True)
        fresh = await self._run(im.fetch_conversation, conv_id, conv["short_id"], self._own_user_id,
                                self._cookies, conv["inbox"])
        if not fresh:
            raise http.TikTokError(f"chat not available: {conv_id}")
        for key in ("last_message", "last_time"):
            fresh[key] = conv.get(key) or fresh[key]
        if fresh["peer_uid"]:
            user = await self.get_user(fresh["peer_uid"]) or {}
            fresh["name"] = user.get("nick_name") or user.get("unique_id") or fresh["name"]
            fresh["username"] = user.get("unique_id", "")
            fresh["avatar"] = api.avatar_of(user)
            fresh["blocked"] = bool((user.get("block_info") or {}).get("block"))
        fresh["streak"] = self.get_streak(conv_id)
        self._remember_convs([fresh])
        return fresh

    async def get_chat_with(self, user_id: str) -> str:
        user_id = str(user_id)
        if not self._own_user_id:
            raise SendError("not connected to TikTok")
        conv_id = "0:1:" + ":".join(sorted((self._own_user_id, user_id), key=int))
        try:
            await self._conv(conv_id, strict=True)
        except ValueError:
            r = await self._ws_request(im.CMD_GROUP_CREATE, {"inbox": im.INBOX_PRIVATE},
                                       im.create_body([self._own_user_id, user_id], 1))
            im.check_result(r, 5, 2, 3)
            conv = im.parse_conversation(r.bytes(1), im.INBOX_PRIVATE, self._own_user_id)
            if not conv:
                raise http.TikTokError("TikTok didn't return the chat") from None
            self._remember_convs([conv])
            conv_id = conv["conv_id"]
        return conv_id

    async def get_chat_by_username(self, username: str) -> str:
        return await self.get_chat_with((await self.get_profile(username))["user"]["id"])

    async def delete_conversation(self, conv_id: str):
        conv = await self._conv(conv_id, strict=True)
        await self._ws_request(im.CMD_DELETE_CHAT, conv, im.delete_chat_body(
            conv_id, conv["short_id"], conv["last_index"], conv["badge"]))
        self._convs.pop(conv_id, None)
        self._forget("conv_id", conv_id)

    async def get_group(self, conv_id: str) -> dict:
        if im.conv_type_of(conv_id) != 2:
            raise ValueError(f"not a group: {conv_id}")
        group = await self.get_conversation(conv_id)
        return {**group, "members": await self._with_profiles(group["members"])}

    async def get_group_members(self, conv_id: str) -> list[dict]:
        return (await self.get_group(conv_id))["members"]

    async def is_admin(self, conv_id: str, user_id: str = "") -> bool:
        if im.conv_type_of(conv_id) != 2:
            raise ValueError(f"not a group: {conv_id}")
        user_id = str(user_id or self._own_user_id)
        members = (await self.get_conversation(conv_id))["members"]
        return any(m["uid"] == user_id and m["role"] in ("owner", "admin") for m in members)

    async def _group_conv(self, conv_id: str) -> dict:
        if im.conv_type_of(conv_id) != 2:
            raise ValueError(f"not a group: {conv_id}")
        return await self._conv(conv_id, strict=True)

    async def edit_group(self, conv_id: str, *, name: str | None = None, description: str | None = None):
        if name is None and description is None:
            raise ValueError("nothing to change")
        conv = await self._group_conv(conv_id)
        r = await self._ws_request(im.CMD_GROUP_INFO, conv, im.group_info_body(conv_id, conv["short_id"], name, description))
        im.check_result(r, 2, 4, 5)

    async def set_background(self, conv_id: str, photo: bytes | str | os.PathLike | None):
        conv = await self._conv(conv_id, strict=True)
        uploaded = await self._upload_photo(photo) if photo is not None else None
        r = await self._ws_request(im.CMD_GROUP_INFO, conv, im.background_body(conv_id, conv["short_id"], self._own_user_id, uploaded))
        im.check_result(r, 2, 4, 5)

    async def set_join_approval(self, conv_id: str, on: bool = True):
        conv = await self._group_conv(conv_id)
        r = await self._ws_request(im.CMD_JOIN_SWITCH, conv, im.join_switch_body(conv["short_id"], on))
        im.check_result(r, 2, 3, 4)

    async def read_group_link(self, url: str) -> dict:
        return await self._run(api.read_group_link, url)

    async def create_group(self, user_ids: list[str], name: str = "") -> str:
        uids = list(dict.fromkeys([self._own_user_id, *map(str, user_ids)]))
        if len(uids) < 2:
            raise ValueError("a group needs someone besides the bot")
        r = await self._ws_request(im.CMD_GROUP_CREATE, {"inbox": im.INBOX_GROUPS}, im.create_body(uids, 2))
        im.check_result(r, 5, 2, 3)
        conv = im.parse_conversation(r.bytes(1), im.INBOX_GROUPS, self._own_user_id)
        if not conv:
            raise http.TikTokError("TikTok didn't return the new group")
        self._remember_convs([conv])
        missing = set(uids) - {m["uid"] for m in conv["members"]}
        if missing:
            _log.warn("lttk", f"couldn't add to the group {conv['conv_id']}: {', '.join(sorted(missing))}")
        if name:
            try:
                await self.edit_group(conv["conv_id"], name=name)
            except (http.TikTokError, SendError, OSError) as e:
                _log.warn("lttk", f"the group {conv['conv_id']} was created, but it couldn't be named: {e}")
        return conv["conv_id"]

    async def _change_members(self, cmd: int, conv_id: str, user_ids: list[str]):
        conv = await self._group_conv(conv_id)
        if not user_ids:
            raise ValueError("no users given")
        return await self._ws_request(cmd, conv, im.group_members_body(conv_id, conv["short_id"], user_ids))

    async def add_members(self, conv_id: str, user_ids: list[str]) -> list[str]:
        r = await self._change_members(im.CMD_GROUP_ADD, conv_id, user_ids)
        im.check_result(r, 3, 5, 6)
        return [str(u) for u in r.ints(2)]

    async def remove_members(self, conv_id: str, user_ids: list[str]) -> list[str]:
        r = await self._change_members(im.CMD_GROUP_REMOVE, conv_id, user_ids)
        im.check_result(r, 2, 4, 5)
        return [str(u) for u in r.ints(1)]

    async def _set_role(self, conv_id: str, user_id: str, role: int):
        conv = await self._group_conv(conv_id)
        r = await self._ws_request(im.CMD_GROUP_ROLE, conv, im.group_role_body(conv_id, conv["short_id"], user_id, role))
        im.check_result(r, 2, 4, 5)

    async def set_admin(self, conv_id: str, user_id: str, admin: bool = True):
        await self._set_role(conv_id, user_id, im.ROLE_ADMIN if admin else im.ROLE_MEMBER)

    async def transfer_group(self, conv_id: str, user_id: str):
        await self._set_role(conv_id, user_id, im.ROLE_OWNER)

    async def set_group_nickname(self, conv_id: str, nickname: str):
        conv = await self._group_conv(conv_id)
        r = await self._ws_request(im.CMD_GROUP_ROLE, conv, im.group_nickname_body(
            conv_id, conv["short_id"], self._own_user_id, nickname))
        im.check_result(r, 2, 4, 5)

    async def dissolve_group(self, conv_id: str):
        conv = await self._group_conv(conv_id)
        await self._ws_request(im.CMD_GROUP_DISSOLVE, conv, im._target(conv_id, conv["short_id"]))

    async def leave_group(self, conv_id: str):
        conv = await self._group_conv(conv_id)
        try:
            await self._ws_request(im.CMD_GROUP_LEAVE, conv, im._target(conv_id, conv["short_id"]))
        except im.ImError:
            if not await self._already_out(conv_id, conv):
                raise
            await self.delete_conversation(conv_id)

    async def _already_out(self, conv_id: str, conv: dict) -> bool:
        try:
            group = await self._run(im.fetch_conversation, conv_id, conv["short_id"], self._own_user_id, self._cookies, conv["inbox"])
        except (http.TikTokError, OSError):
            return False
        if not group:
            return True
        uids = [m["uid"] for m in group["members"]]
        return bool(uids) and len(uids) >= group["member_count"] and self._own_user_id not in uids

    async def answer_join_request(self, request_id: str, approve: bool = True):
        r = await self._ws_request(im.CMD_JOIN_ANSWER, {"inbox": im.INBOX_GROUPS}, im.join_answer_body(request_id, approve))
        im.check_result(r, 2, 3, 4)

    async def get_join_requests(self, conv_id: str) -> list[dict]:
        conv = await self._group_conv(conv_id)
        return messages.parse_join_list(await self._ws_request(im.CMD_JOIN_LIST, conv, im.join_list_body(conv["short_id"])))

    async def _with_profiles(self, members: list[dict]) -> list[dict]:
        uids = [m["uid"] for m in members]
        profiles = await self._run(api.get_user_profiles, uids, self._cookies) if uids else []
        users = {u.get("user_id_str"): u for u in profiles}
        out = []
        for m in members:
            u = users.get(m["uid"], {})
            urls = ((u.get("avatars") or {}).get("avatar_small") or {}).get("url_list") or [""]
            out.append({**m, "me": m["uid"] == self._own_user_id, "username": u.get("unique_id", ""),
                        "nickname": u.get("nick_name", ""), "avatar": urls[0]})
        return sorted(out, key=lambda m: ("owner", "admin", "member").index(m["role"]))

    def _refresh_later(self, conv_id: str):
        async def refresh():
            if conv_id not in self._convs:
                return
            try:
                await self.get_conversation(conv_id)
            except Exception as e:
                _log.warn("lttk", f"couldn't refresh the chat {conv_id}: {e}")

        def fire():
            self._group_refresh.pop(conv_id, None)
            self._spawn(refresh())
        if conv_id in self._group_refresh:
            self._group_refresh[conv_id].cancel()
        self._group_refresh[conv_id] = asyncio.get_running_loop().call_later(1.5, fire)

    async def _load_streaks(self, refresh: bool = False):
        if self._streaks_loaded and not refresh:
            return
        for s in await self._run(im.fetch_streaks, self._cookies):
            self._update_streak(s)
        self._streaks_loaded = True

    def _update_streak(self, streak: dict) -> bool:
        if streak["time"] < self._streaks.get(streak["conv_id"], {}).get("time", 0):
            return False
        self._streaks[streak["conv_id"]] = streak
        return True

    def get_streak(self, conv_id: str) -> dict | None:
        streak = self._streaks.get(conv_id)
        return im.streak_now(streak) if streak else None

    async def get_streaks(self, refresh: bool = False) -> list[dict]:
        await self._load_streaks(refresh)
        streaks = [s for s in map(im.streak_now, self._streaks.values()) if s["status"] != "lost"]
        return sorted(streaks, key=lambda s: (s["status"] != "at_risk", s["seconds_left"]))

    async def _streak_loop(self):
        while True:
            wanted = self._listeners or any(hasattr(p, "on_streak_expiring") for p in self._plugins.values())
            if wanted and not self._streaks_loaded:
                try:
                    await self._load_streaks()
                except Exception as e:
                    _log.warn("lttk", f"couldn't load the streaks: {e}")
            for s in map(im.streak_now, list(self._streaks.values())):
                if s["status"] != "at_risk" or s["seconds_left"] > 3 * 3600:
                    continue
                alert = (s["conv_id"], s["deadline"], s["seconds_left"] <= 3600)
                if alert not in self._streak_alerts:
                    self._streak_alerts.add(alert)
                    self._emit("streak_expiring", s)
                    self._spawn(self._call_plugins("on_streak_expiring", s))
            await asyncio.sleep(60)

    async def _set_setting(self, conv_id: str, key: str, value: bool) -> bool:
        conv = await self._conv(conv_id, strict=True)
        ok = await self._run(im.set_setting, conv_id, conv["short_id"], self._cookies, conv["inbox"], **{key: value})
        if ok:
            conv[key] = value
        return ok

    async def set_pinned(self, conv_id: str, pinned: bool = True) -> bool:
        return await self._set_setting(conv_id, "pinned", pinned)

    async def set_muted(self, conv_id: str, muted: bool = True) -> bool:
        return await self._set_setting(conv_id, "muted", muted)

    async def get_read_index(self, conv_id: str) -> int:
        conv = await self._conv(conv_id, strict=True)
        index = await self._run(im.read_index, conv_id, conv["short_id"], self._own_user_id, self._cookies, conv["inbox"])
        conv["peer_read"] = max(conv.get("peer_read", 0), index)
        return conv["peer_read"]

    async def is_seen(self, msg: dict) -> bool:
        index = int(msg.get("msg_id") or 0)
        if not index:
            raise ValueError("the message has no position in the chat yet")
        if self._convs.get(msg["conv_id"], {}).get("peer_read", 0) >= index:
            return True
        return await self.get_read_index(msg["conv_id"]) >= index

    async def fetch_history_page(self, conv_id: str, count: int = 20, cursor: int = 0) -> dict:
        page = await self._history_page(conv_id, count, cursor)
        if page["messages"]:
            self._store_msg(*page["messages"])
        return page

    async def iter_history(self, conv_id: str, limit: int = 500):
        cursor = sent = 0
        while True:
            page = await self._history_page(conv_id, 50, cursor)
            for msg in page["messages"]:
                yield msg
                sent += 1
                if limit and sent >= limit:
                    return
            if not page["has_more"] or page["next_cursor"] in (0, cursor):
                return
            cursor = page["next_cursor"]

    async def get_readers(self, msg: dict) -> list[str]:
        index = int(msg.get("msg_id") or 0)
        if not index:
            raise ValueError("the message has no position in the chat yet")
        conv = await self._conv(msg["conv_id"], strict=True)
        indexes = await self._run(im.read_indexes, msg["conv_id"], conv["short_id"], self._cookies, conv["inbox"])
        return [uid for uid, read in indexes.items() if read >= index and uid not in (self._own_user_id, msg["sender_id"])]

    async def _history_page(self, conv_id: str, count: int, cursor: int) -> dict:
        conv = await self._conv(conv_id)
        blobs, next_cursor, more = await self._run(
            im.fetch_history, conv_id, conv["short_id"], self._cookies, conv["inbox"], count, cursor)
        msgs = [m for m in (messages.parse_message(b, self._own_user_id) for b in blobs)
                if m and m["kind"] not in ("hidden", "command")]
        return {"messages": msgs, "next_cursor": next_cursor, "has_more": more}

    async def fetch_message(self, msg: dict) -> dict | None:
        conv = await self._conv(msg["conv_id"], strict=True)
        blob = await self._run(im.fetch_message, msg["conv_id"], conv["short_id"], int(msg["server_id"]),
                               int(msg["msg_id"]), self._cookies, conv["inbox"])
        fresh = messages.parse_message(blob, self._own_user_id) if blob else None
        if fresh:
            self._store_msg(fresh)
        return fresh

    async def fetch_history(self, conv_id: str, count: int = 20, cursor: int = 0,
                            conv_short_id: int = 0, conv_type: int = 0) -> list[dict]:
        return (await self.fetch_history_page(conv_id, count, cursor))["messages"]

    async def fetch_history_raw(self, conv_id: str, count: int = 20, cursor: int = 0,
                                conv_short_id: int = 0, conv_type: int = 0) -> bytes:
        short_id = conv_short_id or (await self._conv(conv_id))["short_id"]
        return await self._run(api.get_conversation_history, conv_id, count, cursor, short_id, cookies=self._cookies)

    async def get_group_name(self, conv_id: str) -> str:
        name = self._convs.get(conv_id, {}).get("name")
        if not name and time.monotonic() - self._names_failed.get(conv_id, -60) >= 60:
            try:
                name = (await self.get_conversation(conv_id))["name"]
                self._names_failed.pop(conv_id, None)
            except Exception as e:
                _log.warn("lttk", f"couldn't get the group's name: {e}")
                self._names_failed[conv_id] = time.monotonic()
        return name or conv_id

    async def get_user(self, user_id: str) -> dict | None:
        entry = self._user_cache.get(user_id)
        if entry and time.monotonic() - entry["ts"] < _USER_CACHE_TTL:
            return entry["profile"]
        try:
            profiles = await self._run(api.get_user_profiles, [user_id], self._cookies)
            if profiles:
                self._user_cache[user_id] = {"profile": profiles[0], "ts": time.monotonic()}
                return profiles[0]
        except Exception as e:
            _log.error("lttk", f"error getting profile {user_id}: {e}")
        return entry["profile"] if entry else None

    async def get_profile(self, username: str) -> dict:
        return await self._run(api.get_profile, username, self._cookies)

    async def get_following(self, count: int = 30) -> list[dict]:
        return await self._run(api.get_following, self._cookies, count)

    async def search_users(self, keyword: str, offset: int = 0) -> list[dict]:
        return await self._run(api.search_users, keyword, self._cookies, offset)

    async def get_item(self, item_id: str) -> dict | None:
        try:
            return await self._run(api.get_item_detail, item_id, self._cookies)
        except Exception as e:
            _log.error("lttk", f"error getting video {item_id}: {e}")
        return None

    async def get_music(self, music_id: str) -> dict | None:
        try:
            return await self._run(api.get_music_detail, music_id, self._cookies)
        except Exception as e:
            _log.error("lttk", f"error getting sound {music_id}: {e}")
        return None

    async def get_user_videos(self, username: str, count: int = 30) -> list[dict]:
        return await self._run(api.get_user_videos, username, self._cookies, count)

    async def search_videos(self, keyword: str, count: int = 12) -> list[dict]:
        return await self._run(api.search_videos, keyword, self._cookies, count)

    async def get_reposts(self, username: str, count: int = 30) -> list[dict]:
        return await self._run(api.get_reposts, username, self._cookies, count)

    async def get_hashtag_videos(self, name: str, count: int = 30) -> list[dict]:
        return await self._run(api.get_hashtag_videos, name, self._cookies, count)

    async def get_sound_videos(self, music_id: str, count: int = 30) -> list[dict]:
        return await self._run(api.get_sound_videos, music_id, self._cookies, count)

    async def translate(self, text: str, to: str = "en") -> str:
        return await self._run(api.translate, text, to, self._cookies)

    async def get_subtitles(self, item_id: str, language: str = "") -> str | None:
        found = await self._run(api.get_subtitles, item_id, self._cookies)
        found = [s for s in found if s["language"].lower().startswith(language.lower())]
        if not found:
            return None
        best = min(found, key=lambda s: s["translated"])
        return media.subtitle_text((await self._get_file(best["url"], self._cookies)).decode("utf-8", "replace"))

    async def blocked_me(self, user_id: str) -> bool:
        profiles = await self._run(api.get_user_profiles, [str(user_id)], self._cookies)
        return bool(profiles and (profiles[0].get("block_info") or {}).get("blocked_by"))

    async def get_comments(self, item_id: str, count: int = 20) -> list[dict]:
        return await self._run(api.get_comments, item_id, self._cookies, count)

    async def is_live(self, room_id: str) -> bool:
        return (await self._run(api.check_live, [room_id])).get(str(room_id), False)

    async def block_user(self, user_id: str) -> bool:
        return await self._run(api.set_block, user_id, True, self._cookies)

    async def unblock_user(self, user_id: str) -> bool:
        return await self._run(api.set_block, user_id, False, self._cookies)

    async def _send_frame(self, cmd: int, inbox: int, body: bytes, **kwargs):
        if not self.websocket or not self.connected:
            raise SendError("not connected to TikTok")
        try:
            await self.websocket.send(im.ws_frame(cmd, inbox, body, self._cookies, **kwargs))
        except ConnectionClosed:
            raise SendError("the connection to TikTok was lost") from None

    async def _ws_request(self, cmd: int, conv: dict, body: bytes, timeout: float = 10):
        seq = im.next_seq()
        future = asyncio.get_running_loop().create_future()
        self._requests[seq] = future
        try:
            await self._send_frame(cmd, conv["inbox"], body, seq=seq)
            resp = await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            raise http.TikTokError("TikTok didn't answer") from None
        finally:
            self._requests.pop(seq, None)
        if resp.int(3):
            reason = resp.str(4)
            raise im.ImError(f"TikTok refused it: {reason if reason and not reason.isdigit() else resp.int(3)}")
        return resp.msg(6, cmd)

    def _audience(self, conv_id: str, visible_to: list | None = None, hidden_from: list | None = None) -> bytes:
        if visible_to is None and hidden_from is None:
            return b""
        visible, hidden = ([str(u) for u in users or []] for users in (visible_to, hidden_from))
        if im.conv_type_of(conv_id) != 2:
            raise ValueError("visible_to and hidden_from only work in groups")
        if bool(visible) == bool(hidden):
            raise ValueError("give a list of users in visible_to or in hidden_from, not both")
        if visible:
            visible = list(dict.fromkeys([*visible, self._own_user_id]))
        return im.visibility(visible, [u for u in hidden if u != self._own_user_id])

    async def _send_content(self, conv_id: str, label: str, build, wait: float, *, bubble: str | int | None = None, **who) -> tuple[int, str]:
        extra = self._audience(conv_id, **who) + im.bubble_field(bubble)
        conv = await self._conv(conv_id)
        client_id = str(uuid.uuid4())
        seq = im.next_seq()
        future = asyncio.get_running_loop().create_future()
        self._pending[client_id], self._sending[seq] = future, client_id
        self._sent_echo[client_id] = {
            "conv_id": conv_id, "msg_type": 0, "server_id": "", "msg_id": 0,
            "client_id": client_id, "client_msg_id": client_id, "own": True,
        }
        while len(self._sent_echo) > _CACHE_LIMIT:
            self._sent_echo.pop(next(iter(self._sent_echo)))
        try:
            await self._send_frame(im.CMD_SEND, conv["inbox"], build(conv["short_id"], client_id) + extra, seq=seq)
            _log.info("send", f"[{conv_id}] {label}")
            self._typing_sent.pop(conv_id, None)
            if wait <= 0:
                return 0, client_id
            try:
                return await asyncio.wait_for(future, wait), client_id
            except asyncio.TimeoutError:
                _log.warn("send", f"[{conv_id}] TikTok didn't confirm the message in {wait:g}s")
                return 0, client_id
        finally:
            self._pending.pop(client_id, None)
            self._sending.pop(seq, None)

    def _confirm(self, client_id: str, server_id: int, index: str = "", error: str = ""):
        echo = self._sent_echo.get(client_id)
        if echo and server_id:
            echo.update(msg_type=server_id, server_id=str(server_id))
            if index:
                echo["msg_id"] = int(index)
        future = self._pending.get(client_id)
        if future and not future.done():
            if error:
                future.set_exception(SendError(error))
            else:
                future.set_result(server_id)
        elif error:
            _log.error("send", error)

    async def send_message(self, conv_id: str = "", text: str = "", short_id: int = 0,
                           quote: dict | None = None, *, msg: dict | None = None,
                           awe_type: int | None = None, mentions: dict | None = None,
                           wait: float = 5, whisper: bool = False, **who) -> tuple[int, str]:
        if whisper and msg is None:
            raise ValueError("whisper needs the msg to answer")
        if msg is not None:
            conv_id = conv_id or msg["conv_id"]
            if whisper and im.conv_type_of(conv_id) == 2:
                who["visible_to"] = [msg["sender_id"]]
            if quote is None and msg.get("server_id"):
                quote = self._quote_of(msg)
        return await self._send_content(
            conv_id, repr(text),
            lambda sid, cid: im.text_body(conv_id, short_id if short_id > 2 else sid, text, cid, quote, awe_type, mentions), wait, **who)

    @staticmethod
    def _quote_of(msg: dict) -> dict:
        return {
            "text": msg.get("text", ""), "uid": msg.get("sender_id", ""), "sec_uid": msg.get("sec_uid", ""),
            "awe_type": msg.get("awe_type", 0), "msg_id": msg.get("msg_id", 0), "server_id": msg["server_id"],
            "content": msg.get("content", ""), "content_type": msg.get("content_type", 7),
        }

    async def generate_message(self, content: dict | str, *, check: bool = True) -> dict:
        fixes: list[str] = []
        kind, value, options = builder.read(content, fixes)
        if kind == "raw":
            if check:
                return await self._complete_video(builder.repair(value, self._own_user_id, fixes))
            message = builder.plain(value)
            if message["type"] is None:
                raise ValueError("without checks the message needs a type")
            return message
        find = {"video": self._video_detail, "profile": self._profile_detail, "music": self._music_detail, "live": self._live_detail,
                "invite": self._invite_detail, "photo": self._upload_photo, "video_file": self._upload_video}.get(kind)
        if find:
            value = await find(value)
        if isinstance(options.get("quote"), dict):
            options["quote"] = self._quote_of(options["quote"])
        return builder.build(kind, value, options, self._own_user_id, fixes)

    async def relay_message(self, conv_id: str, message: dict | str, *, check: bool = True, wait: float = 5, **who) -> tuple[int, str]:
        message = await self.generate_message(message, check=check)
        if message["fixes"]:
            _log.info("send", f"[{conv_id}] corrected: {'; '.join(message['fixes'])}")
        builder.message_body(message, conv_id, 0, "")
        return await self._send_content(
            conv_id, f"<message of type {message['type']}>", lambda sid, cid: builder.message_body(message, conv_id, sid, cid), wait, **who)

    async def _complete_video(self, message: dict) -> dict:
        content = message["content"]
        if message["type"] != 8 or content["uid"]:
            return message
        found = builder.build("video", await self._video_detail(content["itemId"]), {}, self._own_user_id, [])["content"]
        return {**message, "content": {**content, **found}, "fixes": [*message["fixes"], "content: filled in from the video"]}

    async def _video_detail(self, item_id: str) -> dict:
        detail = await self._run(api.get_item_detail, item_id, self._cookies)
        if not detail.get("itemInfo", {}).get("itemStruct"):
            raise SendError(f"video not available: {item_id}")
        return detail

    async def _profile_detail(self, username: str) -> dict:
        return (await self.get_profile(username))["user"]

    async def _music_detail(self, music_id: str) -> dict:
        detail = await self._run(api.get_music_detail, music_id, self._cookies)
        info = detail.get("musicInfo") or {}
        music = info.get("music") or {}
        if not music.get("id"):
            raise SendError(f"sound not available: {music_id}")
        return {**music, "videoCount": (info.get("stats") or {}).get("videoCount", 0)}

    async def _live_detail(self, username: str) -> dict:
        user = await self._profile_detail(username)
        if not user.get("roomId"):
            raise SendError(f"@{user['uniqueId']} is not live")
        return user

    async def _invite_detail(self, invite: dict | str) -> tuple[dict, str]:
        if isinstance(invite, str):
            invite = await self.read_group_link(invite)
            if not invite["conv_id"]:
                raise ValueError("this link doesn't say which group it is")
            if invite["conv_id"] in self._convs:
                group = await self.get_conversation(invite["conv_id"])
                invite = {**invite, "name": group["name"], "avatar": group["avatar"], "member_count": group["member_count"]}
        me = await self.get_user(self._own_user_id) or {}
        return invite, me.get("nick_name") or me.get("unique_id") or ""

    async def _upload_photo(self, photo: bytes | str | os.PathLike) -> dict:
        return await self._run(upload.upload_photo, await self._file_bytes(photo), self._cookies)

    async def _upload_video(self, video: bytes | str | os.PathLike) -> dict:
        return await self._run(upload.upload_video, await self._file_bytes(video), self._cookies)

    async def send_video(self, conv_id: str, item_id: str, short_id: int = 0, *, wait: float = 5, **who) -> tuple[int, str]:
        detail = await self._video_detail(item_id)
        return await self._send_content(
            conv_id, f"<video {item_id}>", lambda sid, cid: im.video_body(conv_id, sid, detail, cid), wait, **who)

    async def send_video_url(self, conv_id: str, url: str, *, wait: float = 5, **who) -> tuple[int, str]:
        return await self.send_video(conv_id, await self._run(api.item_id_of, url), wait=wait, **who)

    async def send_profile(self, conv_id: str, username: str, *, wait: float = 5, **who) -> tuple[int, str]:
        user = await self._profile_detail(username)
        return await self._send_content(
            conv_id, f"<profile @{user['uniqueId']}>", lambda sid, cid: im.profile_body(conv_id, sid, user, cid), wait, **who)

    @classmethod
    async def _file_bytes(cls, source: bytes | str | os.PathLike) -> bytes:
        if isinstance(source, (str, os.PathLike)):
            return await cls._run(pathlib.Path(source).read_bytes)
        return bytes(source)

    async def send_photo(self, conv_id: str, photo: bytes | str | os.PathLike, *, wait: float = 10, **who) -> tuple[int, str]:
        uploaded = await self._upload_photo(photo)
        return await self._send_content(
            conv_id, "<photo>", lambda sid, cid: upload.photo_body(conv_id, sid, uploaded, cid), wait, **who)

    async def send_video_file(self, conv_id: str, video: bytes | str | os.PathLike, *, wait: float = 15, **who) -> tuple[int, str]:
        uploaded = await self._upload_video(video)
        return await self._send_content(
            conv_id, "<video>", lambda sid, cid: upload.video_body(conv_id, sid, uploaded, cid), wait, **who)

    async def send_gif(self, conv_id: str, url: str, width: int = 200, height: int = 200,
                       *, wait: float = 5, **who) -> tuple[int, str]:
        if not url.startswith("https://"):
            raise ValueError("the GIF needs an https address")
        return await self._send_content(
            conv_id, "<gif>", lambda sid, cid: im.gif_body(conv_id, sid, url, width, height, cid), wait, **who)

    async def send_card(self, conv_id: str, text: str, title: str = "", signature: str = "",
                        *, design: str = "normal", wait: float = 5, **who) -> tuple[int, str]:
        if not text:
            raise ValueError("the card needs a text")
        return await self._send_content(
            conv_id, f"<card {text!r}>", lambda sid, cid: im.card_body(conv_id, sid, text, title, signature, design, cid), wait, **who)

    async def ask_card(self, conv_id: str, text: str, title: str = "", signature: str = "", *, sender_id: str = "",
                       timeout: float | None = 300, **kwargs) -> dict | None:
        await self.send_card(conv_id, text, title, signature, **kwargs)
        return await self.wait_for_message(conv_id, sender_id=sender_id, check=lambda m: m["kind"] == "card", timeout=timeout)

    async def send_comment(self, conv_id: str, video_id: str, comment_id: str, *, wait: float = 5, **who) -> tuple[int, str]:
        return await self._send_content(
            conv_id, f"<comment {comment_id}>",
            lambda sid, cid: im.comment_body(conv_id, sid, str(video_id), str(comment_id), cid), wait, **who)

    async def send_pet_invite(self, conv_id: str, *, wait: float = 5, **who) -> tuple[int, str]:
        return await self._send_content(
            conv_id, "<streak pet invitation>", lambda sid, cid: im.pet_invite_body(conv_id, sid, cid), wait, **who)

    async def send_banner(self, conv_id: str, title: str, subtitle: str = "", images: list[str] | None = None,
                          collection_id: str = "1", *, wait: float = 5, **who) -> tuple[int, str]:
        if not title.strip():
            raise ValueError("the banner needs a title")
        if not str(collection_id).isdecimal():
            raise ValueError("collection_id must be a number")
        if images and (isinstance(images, str) or len(images) != 3):
            raise ValueError("the banner takes three images or none")
        uris = await asyncio.gather(*(self._image_uri(str(i)) for i in images or []))
        return await self._send_content(
            conv_id, f"<banner {title!r}>",
            lambda sid, cid: im.banner_body(conv_id, sid, title, subtitle, uris, str(collection_id), cid), wait, **who)

    async def _image_uri(self, image: str) -> str:
        if image.isdecimal():
            item = (await self._video_detail(image))["itemInfo"]["itemStruct"]
            image = (item.get("video") or {}).get("cover") or ""
        elif image.startswith("@"):
            image = (await self._profile_detail(image[1:])).get("avatarLarger") or ""
        found = re.search(r"/(tos-[^/?]+/[^~?]+)", image)
        if not found:
            raise ValueError("each image must be a video id, a @username or the address of a TikTok picture")
        return found.group(1)

    @staticmethod
    def get_bubbles() -> list[dict]:
        return bubbles.bubble_list()

    async def send_sticker(self, conv_id: str, sticker: dict | str, *, wait: float = 5, **who) -> tuple[int, str]:
        card = sticker.get("sticker_card", "") if isinstance(sticker, dict) else sticker
        if ":" not in card:
            raise ValueError("give a sticker message, or its sticker_card")
        return await self._send_content(
            conv_id, "<sticker>", lambda sid, cid: im.sticker_body(conv_id, sid, card, cid), wait, **who)

    async def send_group_invite(self, conv_id: str, invite: dict | str, *, wait: float = 5, **who) -> tuple[int, str]:
        invite, inviter = await self._invite_detail(invite)
        return await self._send_content(
            conv_id, f"<invitation to {invite['name']}>",
            lambda sid, cid: im.invite_body(conv_id, sid, invite, inviter, cid), wait, **who)

    async def send_poll(self, conv_id: str, question: str, options: list[str], *, multiple: bool = False,
                        hours: float = 24, wait: float = 5, **who) -> tuple[int, str]:
        options = [str(o) for o in options]
        if not question or len(options) < 2 or not all(options):
            raise ValueError("a poll needs a question and at least two options")
        seconds = int(hours * 3600)
        if seconds <= 0:
            raise ValueError("the poll has to last some time")
        return await self._send_content(
            conv_id, f"<poll {question!r}>",
            lambda sid, cid: im.poll_body(conv_id, sid, question, options, multiple, seconds, self._own_user_id, cid), wait, **who)

    async def send_music(self, conv_id: str, music_id: str, *, wait: float = 5, **who) -> tuple[int, str]:
        music = await self._music_detail(music_id)
        return await self._send_content(
            conv_id, f"<sound {music_id}>", lambda sid, cid: im.music_body(conv_id, sid, music, cid), wait, **who)

    async def send_live(self, conv_id: str, username: str, *, wait: float = 5, **who) -> tuple[int, str]:
        user = await self._live_detail(username)
        return await self._send_content(
            conv_id, f"<LIVE of @{user['uniqueId']}>", lambda sid, cid: im.live_body(conv_id, sid, user, cid), wait, **who)

    async def _set_reaction(self, msg: dict | None, conv_id: str, msg_type: int, emoji: str, remove: bool):
        if msg is not None:
            conv_id = conv_id or msg["conv_id"]
            msg_type = msg_type or int(msg.get("server_id") or 0)
        if not msg_type:
            raise ValueError("the message to react to has no server id")
        client_id = (msg or self.get_message(str(msg_type)) or {}).get("client_msg_id") or str(uuid.uuid4())
        await self._react(conv_id, msg_type, client_id, emoji, remove)

    async def _react(self, conv_id: str, server_id: int, client_id: str, emoji: str | list[str], remove: bool):
        conv = await self._accepted_conv(conv_id)
        await self._send_frame(im.CMD_REACT, conv["inbox"], im.reaction_body(
            conv_id, conv["short_id"], server_id, client_id, emoji, self._own_user_id, remove))

    async def send_reaction(self, conv_id: str = "", msg_type: int = 0, sender_id: str = "",
                            emoji: str = "❤️", short_id: int = 0, *, msg: dict | None = None):
        await self._set_reaction(msg, conv_id, msg_type, emoji, False)

    async def remove_reaction(self, conv_id: str = "", msg_type: int = 0, sender_id: str = "",
                              emoji: str = "❤️", short_id: int = 0, *, msg: dict | None = None):
        await self._set_reaction(msg, conv_id, msg_type, emoji, True)

    async def _remove_message(self, action, msg: dict | None, conv_id: str, msg_type: int) -> tuple[str, str]:
        if msg is not None:
            conv_id = conv_id or msg["conv_id"]
            msg_type = msg_type or int(msg.get("server_id") or 0)
        if not msg_type:
            raise ValueError("the message has no server id (was it confirmed by TikTok?)")
        conv = await self._conv(conv_id, strict=True)
        await self._run(action, conv_id, conv["short_id"], int(msg_type), self._cookies, conv["inbox"])
        return conv_id, str(msg_type)

    async def delete_message(self, conv_id: str = "", msg_type: int = 0, short_id: int = 0,
                             *, msg: dict | None = None):
        _, server_id = await self._remove_message(im.delete_message, msg, conv_id, msg_type)
        self._forget("msg_id", server_id)

    async def delete_message_everyone(self, conv_id: str = "", msg_type: int = 0, msg_id: int = 0,
                                      *, msg: dict | None = None):
        known = msg or self.get_message(str(msg_type))
        if known and not known.get("own"):
            raise ValueError("only the bot's own messages can be unsent")
        self._mark_recalled(*await self._remove_message(im.recall_message, msg, conv_id, msg_type))

    async def _pin(self, cmd: int, msg: dict | None, conv_id: str, server_id: str):
        conv_id = conv_id or (msg or {}).get("conv_id", "")
        server_id = int(server_id or (msg or {}).get("server_id") or 0)
        if not server_id:
            raise ValueError("the message has no server id")
        conv = await self._accepted_conv(conv_id, strict=True)
        await self._ws_request(cmd, conv, im.pin_body(conv["short_id"], server_id))

    async def pin_message(self, conv_id: str = "", server_id: str = "", *, msg: dict | None = None):
        await self._pin(im.CMD_PIN, msg, conv_id, server_id)

    async def unpin_message(self, conv_id: str = "", server_id: str = "", *, msg: dict | None = None):
        await self._pin(im.CMD_UNPIN, msg, conv_id, server_id)

    async def get_pinned_messages(self, conv_id: str) -> list[dict]:
        conv = await self._conv(conv_id, strict=True)
        blobs = await self._run(im.fetch_pins, conv["short_id"], self._cookies, conv["inbox"])
        return [m for m in (messages.parse_message(b, self._own_user_id) for b in blobs) if m]

    async def send_typing(self, conv_id: str, typing: bool = True):
        now = time.monotonic()
        last = self._typing_sent.get(conv_id)
        if (typing and last and now - last < 3) or (not typing and not last):
            return
        conv = await self._accepted_conv(conv_id)
        await self._send_frame(im.CMD_TYPING, conv["inbox"], im.typing_body(conv_id, conv["short_id"], typing))
        if typing:
            self._typing_sent[conv_id] = now
        else:
            self._typing_sent.pop(conv_id, None)

    async def mark_read(self, conv_id: str = "", *, msg: dict | None = None):
        conv_id = conv_id or (msg or {}).get("conv_id", "")
        conv = await self._accepted_conv(conv_id, strict=True)
        if not conv["last_index"]:
            raise ValueError(f"no known messages in {conv_id}")
        await self._send_frame(im.CMD_MARK_READ, conv["inbox"], im.mark_read_body(
            conv_id, conv["short_id"], conv["last_index"], conv["badge"]), body_field=604, sign=False)
        conv["unread"] = 0

    async def _get_file(self, url: str, cookies: dict | None = None) -> bytes:
        status, headers, data = await self._run(http.download, url, {
            "Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors",
        }, cookies)
        if status not in (200, 206) or not data:
            raise http.TikTokError(f"download failed: HTTP {status}")
        if headers.get("content-type", "").startswith(("text/html", "application/json")):
            raise http.TikTokError("download failed: TikTok answered with a page instead of the file")
        return data

    async def _get_any(self, urls: list[str]) -> bytes:
        error: Exception = http.TikTokError("download failed: there is no address")
        for url in urls[:4]:
            try:
                return await self._get_file(url, self._cookies)
            except (http.TikTokError, OSError) as e:
                error = e
        raise error

    async def download(self, msg: dict) -> tuple[bytes, str] | None:
        result = await self._download(msg)
        return (result[0], re.sub(r"[^A-Za-z0-9._-]", "_", result[1])) if result else None

    async def _download(self, msg: dict) -> tuple[bytes, str] | None:
        awe = msg.get("awe_type", 0)
        if awe == 1805:
            url = msg.get("sticker_url")
            if not url:
                return None
            name = msg.get("sticker_id") or msg.get("server_id") or "sticker"
            return await self._get_file(url), f"{name}.awebp"

        if awe == 502:
            url = msg.get("sticker_url")
            return (await self._get_file(url), f"{msg['server_id']}.webp") if url else None

        if awe in (1802, 1803):
            if msg.get("image_url" if awe == 1802 else "video_url"):
                try:
                    return await self._download_media(msg)
                except (http.TikTokError, OSError, ValueError) as e:
                    _log.info("lttk", f"asking TikTok for a new link ({e})")
            return await self._download_media(await self.fetch_message(msg) or {})

        if awe in (800, 810) and msg.get("video_id"):
            return await self.download_item(msg["video_id"])
        return None

    async def _download_media(self, msg: dict) -> tuple[bytes, str] | None:
        if msg.get("video_url"):
            return await self._get_file(msg["video_url"], self._cookies), f"{msg['server_id']}.mp4"
        if msg.get("image_url"):
            data = await self._run(media.fetch_image, msg["image_url"], msg["image_key"],
                                   self._own_user_id, self._cookies)
            return data, f"{msg['server_id']}.{media.image_extension(data)}"
        return None

    async def download_music(self, music_id: str) -> tuple[bytes, str] | None:
        detail = await self._run(api.get_music_detail, music_id, self._cookies)
        url = ((detail.get("musicInfo") or {}).get("music") or {}).get("playUrl")
        if not url:
            return None
        data = await self._get_file(url, self._cookies)
        return data, f"{re.sub(r'[^A-Za-z0-9._-]', '_', str(music_id))}.{media.audio_extension(data)}"

    async def download_avatar(self, conv_id: str = "", *, user_id: str = "") -> tuple[bytes, str] | None:
        if not conv_id and not user_id:
            raise ValueError("conv_id or user_id is required")
        name = re.sub(r"[^A-Za-z0-9._-]", "_", str(user_id or conv_id))
        if not user_id and im.conv_type_of(conv_id) == 1:
            user_id = im.peer_of(conv_id, self._own_user_id)
        urls = await self._user_avatars(str(user_id)) if user_id else [(await self.get_conversation(conv_id))["avatar"]]
        urls = [u for u in urls if u.startswith("https://")]
        if not urls:
            return None
        data = await self._get_any(urls)
        return data, f"{name}.{media.image_extension(data)}"

    async def download_background(self, conv_id: str) -> tuple[bytes, str] | None:
        background = (await self.get_conversation(conv_id))["background"]
        if not background or not background["image_url"]:
            return None
        data = await self._run(media.fetch_image, background["image_url"], background["image_key"],
                               self._own_user_id, self._cookies)
        return data, f"{re.sub(r'[^A-Za-z0-9._-]', '_', conv_id)}.{media.image_extension(data)}"

    async def _user_avatars(self, user_id: str) -> list[str]:
        user = await self.get_user(user_id) or {}
        urls = [api.avatar_of(user)]
        if user.get("unique_id"):
            try:
                urls.insert(0, (await self.get_profile(user["unique_id"]))["user"].get("avatarLarger") or "")
            except (http.TikTokError, OSError) as e:
                _log.info("lttk", f"couldn't get the big photo of {user['unique_id']}, using the small one ({e})")
        return urls

    async def download_item(self, item_id: str) -> tuple[bytes, str] | None:
        detail = await self._run(api.get_item_detail, item_id, self._cookies)
        item = (detail.get("itemInfo") or {}).get("itemStruct") or {}
        name = re.sub(r"[^A-Za-z0-9._-]", "_", str(item_id))
        images = (item.get("imagePost") or {}).get("images") or []
        if images:
            files = await asyncio.gather(*(self._get_any((i.get("imageURL") or {}).get("urlList") or []) for i in images))
            if len(files) == 1:
                return files[0], f"{name}.{media.image_extension(files[0])}"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                for i, data in enumerate(files, 1):
                    z.writestr(f"{name}_{i}.{media.image_extension(data)}", data)
            return buf.getvalue(), f"{name}.zip"
        urls = media.video_urls(item.get("video") or {})
        return (await self._get_any(urls), f"{name}.mp4") if urls else None

    _proto_to_dict = staticmethod(messages.proto_to_dict)

    async def _receiver(self):
        while True:
            try:
                raw = await self.websocket.recv()
            except ConnectionClosed:
                _log.warn("lttk", "connection closed")
                return
            if not isinstance(raw, bytes):
                continue
            try:
                self._handle_frame(raw)
            except Exception as e:
                _log.error("lttk", f"error reading a message: {type(e).__name__}: {e}")

    def _handle_frame(self, raw: bytes):
        resp = im.decode_frame(raw)
        cmd = resp.int(1)
        if cmd != 500 and any(isinstance(v, bytes) and b"sending_ban" in v for _, v in resp.fields):
            for client_id in list(self._pending):
                self._confirm(client_id, 0, error="TikTok restricted this account from sending messages")
            _log.error("lttk", "TikTok restricted this account from sending messages")
            return
        waiting = self._requests.get(resp.int(2)) if cmd != 500 else None
        if waiting and not waiting.done():
            waiting.set_result(resp)
            return
        body = resp.msg(6, cmd)
        if cmd == im.CMD_SEND:
            self._on_send_result(resp, body)
        elif cmd == 500:
            self._on_push(body)
        elif cmd == 501:
            self._on_read(body)
        elif cmd == 510:
            self._on_typing(body)

    def _on_send_result(self, resp, body):
        status, check, hidden = resp.int(3), body.int(5), body.int(3)
        client_id = body.str(4).lower() or self._sending.get(resp.int(2), "")
        if not client_id and len(self._pending) == 1:
            client_id = next(iter(self._pending))
        error = ""
        if status or check:
            detail = body.str(6) or resp.str(4)
            error = detail if detail and detail != "OK" else f"TikTok refused the message (code {check or status})"
        elif hidden:
            error = {1: "the bot is not in this chat", 4: "TikTok hid the message, only the bot can see it",
                     5: "this person blocked the bot or can't get its messages"}.get(hidden, f"TikTok refused the message ({hidden})")
        self._confirm(client_id, body.int(1), error=error)

    def _on_push(self, notify):
        blob = notify.bytes(5)
        streak = im.parse_streak(blob)
        if streak:
            if self._update_streak(streak):
                event = im.streak_now(streak)
                self._emit("streak", event)
                self._spawn(self._call_plugins("on_streak", event))
            return
        target = messages.reaction_target(blob)
        cached = self.get_message(target) if target else None
        reactions = messages.parse_reaction(blob, cached.get("reactions") if cached else None)
        if reactions or target:
            self._on_reactions(reactions)
            return
        msg = messages.parse_message(blob, self._own_user_id)
        if not msg:
            return
        if msg["kind"] == "command":
            recall = messages.parse_recall(blob)
            if recall:
                recall["message"] = self._mark_recalled(recall["conv_id"], recall["server_id"])
                if recall["sender_id"] != self._own_user_id:
                    self._spawn(self._dispatch_delete(recall))
            elif msg["group_command"]:
                self._on_command(msg, blob)
            else:
                self._on_group_notice(msg, blob)
            return
        pin = messages.parse_pin(blob)
        if pin:
            repeated = self._last_pin and self._last_pin[0] == pin["server_id"] and abs(pin["time"] - self._last_pin[1]) < 5000
            if not repeated:
                self._last_pin = pin["server_id"], pin["time"]
                self._spawn(self._dispatch_pin(pin))
            return
        opened = messages.parse_card_opened(blob, self._own_user_id)
        if opened:
            if self._is_new(opened.pop("notice_id")):
                self._spawn(self._dispatch_card_opened(opened))
            return
        self._learn_conv(msg, notify.msg(25).int(4))
        if msg["kind"] == "hidden":
            return
        self._store_msg(msg)
        if not self._is_new(msg["server_id"]):
            return
        self._stop_typing(msg["conv_id"], msg["sender_id"])
        if msg["group_event"]:
            self._on_group_event(msg)
        if msg["own"]:
            self._confirm(msg["client_msg_id"], msg["msg_type"], msg["msg_id"])
            self._emit("sent", msg)
            if msg["kind"] == "call":
                self._spawn(self._dispatch_call(msg))
            return
        self._spawn(self._dispatch(msg))

    def _is_new(self, server_id: str) -> bool:
        if server_id in self._seen:
            return False
        self._seen[server_id] = None
        while len(self._seen) > _CACHE_LIMIT:
            self._seen.pop(next(iter(self._seen)))
        return True

    def _on_command(self, msg: dict, blob: bytes):
        try:
            data = json.loads(msg["content"])
        except ValueError:
            return
        conv_id = str(data.get("conversation_id") or msg["conv_id"])
        conv = self._convs.get(conv_id)
        if msg["group_command"] == 1:
            if conv:
                conv["unread"] = max(0, conv["badge"] - int(data.get("read_badge_count_v2") or 0))
            return
        if im.conv_type_of(conv_id) == 2:
            self._on_group_sync(conv_id, msg, messages.parse_group_sync(blob))
            if self._own_user_id in messages.parse_group_sync(blob)["removed"]:
                return
        if conv and conv.get("short_id"):
            self._refresh_later(conv_id)

    def _on_group_notice(self, msg: dict, blob: bytes):
        request = messages.parse_join_request(blob)
        if request:
            verb = {"pending": "asked to join the group", "approved": "was let into the group",
                    "denied": "was not let into the group"}
            who = {"uid": request["uid"], "nickname": "", "sec_uid": request["sec_uid"]}
            self._publish_group_event({
                "type": "join_request", "actors": [who], "targets": [], "group_name": "",
                "request_id": request["request_id"], "status": request["status"],
                "text": "{who} " + verb.get(request["status"], "is no longer waiting to join"),
            }, msg["conv_id"], msg)
        vote = messages.parse_poll_vote(blob, self._own_user_id)
        if vote and vote["sender_id"] != self._own_user_id:
            key = vote["poll_id"], vote["sender_id"]
            repeated = vote["time"] - self._votes.get(key, 0) < 3000
            self._votes[key] = vote["time"]
            if repeated:
                return
            self._emit("poll_vote", vote)
            self._spawn(self._call_plugins("on_poll_vote", vote))

    def _on_group_sync(self, conv_id: str, msg: dict, changes: dict):
        conv = self._convs.get(conv_id, {})
        roles = changes["roles"]
        for m in conv.get("members") or []:
            m["role"] = roles.get(m["uid"], m["role"])
        conv.update(changes["settings"])
        base = {"actors": [], "targets": [], "group_name": ""}
        if roles and set(roles.values()) == {"member"}:
            targets = [{"uid": uid, "nickname": "", "sec_uid": ""} for uid in roles]
            self._publish_group_event({**base, "type": "demoted", "targets": targets,
                                       "text": "{who} no longer an admin"}, conv_id, msg)
        if self._own_user_id in changes["removed"]:
            me = {"uid": self._own_user_id, "nickname": "", "sec_uid": ""}
            self._publish_group_event({**base, "type": "removed", "targets": [me],
                                       "text": "{who} is no longer in the group"}, conv_id, msg)
        if changes["background"]:
            who = {"uid": changes["background"]["set_by"], "nickname": "", "sec_uid": ""}
            self._publish_group_event({**base, "type": "background", "actors": [who],
                                       "text": "{who} changed the chat background"}, conv_id, msg)
        if changes["settings"]:
            text = ", ".join(f"{k} {'on' if v else 'off'}" for k, v in changes["settings"].items())
            self._publish_group_event({**base, "type": "settings", "changes": changes["settings"], "text": text}, conv_id, msg)

    def _on_group_event(self, msg: dict):
        if msg["group_event"]["type"] == "other" and msg["group_event"]["targets"]:
            members = {m["uid"] for m in self._convs[msg["conv_id"]].get("members") or []}
            uids = [p["uid"] for p in msg["group_event"]["targets"]]
            if members and not members & set(uids):
                msg["group_event"]["type"], msg["group_added"] = "added", uids
        event = msg["group_event"]
        about_me = self._own_user_id in [p["uid"] for p in event["targets"]]
        conv = self._convs[msg["conv_id"]]
        if event["type"] == "renamed" and event["group_name"]:
            conv["name"] = event["group_name"]
        if event["type"] in ("created", "added", "removed", "left", "joined", "admin", "owner", "demoted", "renamed", "name_reset",
                             "description", "photo", "other"):
            if not (event["type"] == "removed" and about_me):
                self._refresh_later(msg["conv_id"])
        self._publish_group_event(event, msg["conv_id"], msg)

    def _publish_group_event(self, event: dict, conv_id: str, msg: dict):
        event = {**event, "conv_id": conv_id, "time": msg["time"], "server_id": msg["server_id"],
                 "about_me": self._own_user_id in [p["uid"] for p in event["targets"]]}
        self._spawn(self._dispatch_group_event(event, silent=msg["kind"] == "command"))

    async def _dispatch_pin(self, pin: dict):
        pin["message"] = self.get_message(pin["server_id"])
        group = await self.get_group_name(pin["conv_id"]) if pin["is_group"] else ""
        _log.msg(datetime.now().strftime("%H:%M:%S"), "TikTok", group, pin["text"])
        self._emit("pin", pin)
        await self._call_plugins("on_pin", pin)

    async def _dispatch_group_event(self, event: dict, silent: bool):
        if silent:
            people = event["targets"] or event["actors"]
            for p in people:
                p["nickname"] = p["nickname"] or ((await self.get_user(p["uid"])) or {}).get("nick_name", "")
            event["text"] = event["text"].replace("{who}", ", ".join(p["nickname"] or p["uid"] for p in people))
            _log.msg(datetime.now().strftime("%H:%M:%S"), "TikTok", await self.get_group_name(event["conv_id"]), event["text"])
        self._emit("group_event", event)
        await self._call_plugins("on_group_event", event)

    def _on_reactions(self, changes: list[dict]):
        if changes:
            cached = self.get_message(changes[0]["server_id"])
            if cached and "reactions" in cached:
                self._store_msg({**cached, "reactions": changes[0]["reactions"]})
        for change in changes:
            if change["sender_id"] != self._own_user_id:
                self._spawn(self._dispatch_reaction(change))

    def _on_read(self, body):
        event = {"conv_id": body.str(1), "sender_id": str(body.int(5)), "index": body.int(3)}
        if event["conv_id"] and event["sender_id"] != self._own_user_id:
            conv = self._convs.get(event["conv_id"])
            if conv:
                conv["peer_read"] = max(conv.get("peer_read", 0), event["index"])
            self._emit("read", event)
            self._spawn(self._call_plugins("on_read", event))

    def _on_typing(self, body):
        conv_id, uid = body.str(2), str(body.int(1))
        if not conv_id or uid == self._own_user_id:
            return
        if body.int(5, 3) != 3:
            self._stop_typing(conv_id, uid)
            return
        known = self._typing_now.get((conv_id, uid))
        if known:
            known.cancel()
        self._typing_now[conv_id, uid] = asyncio.get_running_loop().call_later(4, self._stop_typing, conv_id, uid)
        if not known:
            self._typing_changed(conv_id, uid, True)

    def _stop_typing(self, conv_id: str, uid: str):
        timer = self._typing_now.pop((conv_id, uid), None)
        if timer:
            timer.cancel()
            self._typing_changed(conv_id, uid, False)

    def _typing_changed(self, conv_id: str, uid: str, typing: bool):
        event = {"conv_id": conv_id, "sender_id": uid, "typing": typing,
                 "is_group": im.conv_type_of(conv_id) == 2, "users": self.who_is_typing(conv_id)}
        self._emit("typing", event)
        self._spawn(self._call_plugins("on_typing", event))

    def who_is_typing(self, conv_id: str) -> list[str]:
        return [uid for conv, uid in self._typing_now if conv == conv_id]

    async def _display_name(self, user_id: str) -> str:
        user = await self.get_user(user_id)
        return f"{user.get('nick_name') or user_id} (@{user.get('unique_id', '')})" if user else user_id

    async def _handle_of(self, user_id: str) -> str:
        user = await self.get_user(user_id) if user_id else None
        return f"@{(user or {}).get('unique_id') or user_id}"

    async def _accept_sender(self, conv_id: str):
        if conv_id in self._accepted_strangers or time.monotonic() < self._accept_retry.get(conv_id, 0):
            return
        try:
            accepted = await self.accept_request(conv_id)
        except Exception as e:
            _log.warn("lttk", f"couldn't accept the chat {conv_id}: {e}")
            accepted = False
        if accepted:
            self._accept_retry.pop(conv_id, None)
        else:
            self._accept_retry[conv_id] = time.monotonic() + 60

    async def _dispatch(self, msg: dict):
        conv_id = msg["conv_id"]
        lock = self._chat_locks.get(conv_id)
        if lock is None:
            lock = self._chat_locks[conv_id] = asyncio.Lock()
        async with lock:
            try:
                await self._log_msg(msg)
            except Exception as e:
                _log.error("lttk", f"error logging a message: {e}")
            if config.AUTO_ACCEPT_REQUESTS and not msg["is_group"]:
                await self._accept_sender(conv_id)
            self._emit("message", msg)
            self._answer(msg)
        if msg["kind"] == "call":
            self._spawn(self._dispatch_call(msg))
        await self._call_plugins("on_message", msg)

    def _answer(self, msg: dict):
        if msg["kind"] in ("group_event", "system"):
            return
        for wanted, future in list(self._waiting):
            try:
                if not future.done() and wanted(msg):
                    future.set_result(msg)
            except Exception as e:
                if not future.done():
                    future.set_exception(e)

    async def wait_for_message(self, conv_id: str = "", *, sender_id: str = "", check=None,
                               timeout: float | None = 60) -> dict | None:
        def wanted(msg):
            return ((not conv_id or msg["conv_id"] == conv_id) and
                    (not sender_id or msg["sender_id"] == str(sender_id)) and (not check or check(msg)))
        future = asyncio.get_running_loop().create_future()
        entry = wanted, future
        self._waiting.append(entry)
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._waiting.remove(entry)

    async def _dispatch_card_opened(self, opened: dict):
        card = opened["message"] = self.get_message(opened["server_id"])
        if not opened["sender_id"] and card:
            others = [u for u in card.get("visible_to") or [] if u != self._own_user_id]
            opened["sender_id"] = others[0] if len(others) == 1 else ""
        group = await self.get_group_name(opened["conv_id"]) if opened["is_group"] else ""
        who = await self._display_name(opened["sender_id"]) if opened["sender_id"] else "someone"
        _log.msg(datetime.now().strftime("%H:%M:%S"), who, group, "[opened the bot's card]")
        self._emit("card_opened", opened)
        await self._call_plugins("on_card_opened", opened)

    async def _dispatch_call(self, msg: dict):
        self._emit("call", msg)
        await self._call_plugins("on_call", msg)

    async def _dispatch_reaction(self, rxn: dict):
        _log.reaction(datetime.now().strftime("%H:%M:%S"), await self._display_name(rxn["sender_id"]),
                      "reacted" if rxn["op"] == 0 else "removed reaction", rxn["emoji"])
        self._emit("reaction", rxn)
        await self._call_plugins("on_reaction", rxn)

    async def _dispatch_delete(self, deleted: dict):
        group = await self.get_group_name(deleted["conv_id"]) if deleted["is_group"] else ""
        _log.msg(datetime.now().strftime("%H:%M:%S"), await self._display_name(deleted["sender_id"]),
                 group, "[deleted a message]")
        self._emit("delete", deleted)
        await self._call_plugins("on_delete", deleted)

    async def _log_msg(self, msg: dict):
        group = await self.get_group_name(msg["conv_id"]) if msg["is_group"] else ""
        if msg["kind"] in ("group_event", "system"):
            _log.msg(datetime.now().strftime("%H:%M:%S"), "TikTok", group, msg["text"])
            return
        _log.msg(datetime.now().strftime("%H:%M:%S"), await self._display_name(msg["sender_id"]),
                 group, await self._describe(msg))

    async def _describe(self, msg: dict) -> str:
        site, kind = "https://www.tiktok.com", msg["kind"]
        if kind in ("video", "photo"):
            who = await self._handle_of(msg["video_creator"])
            return f"[{kind} by {who}] {site}/{who}/{kind}/{msg['video_id']}"
        if kind == "sticker":
            if msg["sticker_origin_video_id"]:
                who = await self._handle_of(msg["sticker_creator_uid"])
                return f"[video sticker by {who}] {site}/{who}/video/{msg['sticker_origin_video_id']}"
            return f"[sticker {msg['sticker_id']}]"
        if kind == "story":
            who = await self._handle_of(msg["story_uid"])
            return f"[story by {who}: \"{msg['story_title']}\"] {site}/{who}/video/{msg['story_item_id']}"
        if kind == "music":
            slug = re.sub(r"[^a-z0-9]+", "-", msg["music_title"].lower()).strip("-") or "audio"
            return f"[audio] {msg['music_title']} {site}/music/{slug}-{msg['music_id']}"
        return {
            "image":       "[photo]",
            "video_message": "[video]",
            "voice":       f"[voice note {msg['voice_duration']}]",
            "live":        f"[live by @{msg['live_owner_name']}] {site}/@{msg['live_owner_name']}/live",
            "profile":     f"[profile {msg['profile_name']}] {site}/@{msg['profile_username']}",
            "comment":     f"[comment \"{msg['comment_text']}\"] {site}/@{msg['comment_author_name']}/video/{msg['comment_video_id']}",
            "card":        "[greeting card" + (f": \"{msg['greeting_card_text']}\"" if msg["greeting_card_text"] else "") + "]",
            "poll":        f"[poll: \"{msg['text']}\"]",
            "gif":         "[gif]",
            "group_invite": f"[{msg['text']}]",
            "app_card":    f"[{msg['text'] or msg['card_type']}]",
            "recalled":    "[deleted message]",
            "unsupported": "[message only available in the app]",
        }.get(kind, msg["text"])

    async def _heartbeat(self):
        while True:
            try:
                await self.websocket.send("hi")
            except ConnectionClosed:
                return
            await asyncio.sleep(10)

    async def _stranger_loop(self):
        while config.AUTO_ACCEPT_REQUESTS:
            try:
                for entry in await self._run(api.get_pending_strangers, self._cookies, self._own_user_id):
                    uid, conv_id = entry["uid"], entry["conv_id"]
                    if conv_id in self._accepted_strangers or self._stranger_fail_counts.get(conv_id, 0) >= 3:
                        continue
                    if await self.accept_request(conv_id):
                        self._stranger_fail_counts.pop(conv_id, None)
                        _log.ok("lttk", f"chat accepted: {uid}")
                        continue
                    fails = self._stranger_fail_counts[conv_id] = self._stranger_fail_counts.get(conv_id, 0) + 1
                    _log.warn("lttk", f"giving up accepting chat from {uid} after {fails} attempts" if fails >= 3
                              else f"couldn't accept chat from {uid}")
            except Exception as e:
                _log.error("lttk", f"error in stranger loop: {e}")
            await asyncio.sleep(10)
        await asyncio.Event().wait()

    def _logout_and_delete(self):
        try:
            http.request("GET", "https://www.tiktok.com/logout?redirect_url=https%3A%2F%2Fwww.tiktok.com%2F",
                         {"Accept": "text/html"}, cookies=self._cookies, timeout=10)
            _log.ok("lttk", "session closed on TikTok")
        except Exception as e:
            _log.warn("lttk", f"error closing session on TikTok ({e})")

        if self._active_session:
            from .qrlogin import _SESSION_DIR
            try:
                os.remove(os.path.join(_SESSION_DIR, f"{self._active_session}.json"))
                _log.ok("lttk", f"credentials deleted: {self._active_session}.json")
            except FileNotFoundError:
                pass
            self._active_session = None
        self._cookies = {}

    async def close_session(self):
        await self._run(self._logout_and_delete)

    async def _console(self):
        lines = console.listen()
        while True:
            line = await lines.get()
            if line is None:
                await asyncio.Event().wait()
            cmd = line.strip().lower()
            if cmd == "stop":
                raise _BotStop()
            elif cmd == "close":
                await self.close_session()
                raise _BotStop()
            elif cmd == "retry":
                raise _BotRestart()
            elif cmd:
                _log.info("lttk", "commands: retry | stop | close")

    def _load_session(self, prefer: str | None = None) -> bool:
        from .qrlogin import list_sessions, load_session
        first = prefer or self._active_session
        candidates = ([first] if first else []) + [s for s in list_sessions() if s != first and not self._managed]
        for username in candidates:
            cookies = load_session(username)
            if cookies.get("sessionid"):
                _log.info("lttk", f"loading session: {username}")
                self._cookies = cookies
                self._active_session = username
                return True
        return False

    async def _login(self) -> bool:
        from .qrlogin import run as qr_run
        self.needs_login = True
        self._emit("status", self.status())
        stop = threading.Event()
        try:
            username = await self._run(qr_run, None, stop, self._active_session if self._managed else "")
        except (KeyboardInterrupt, asyncio.CancelledError):
            stop.set()
            raise
        if not username:
            return False
        if self._managed and username != self._active_session:
            _log.warn("lttk", f"the QR of {self._active_session} was scanned with the account {username}")
            self.logged_in_as = username
            return False
        if username != self._active_session:
            for known in (self._convs, self._streaks, self._accepted_strangers, self._accept_retry, self._user_cache):
                known.clear()
            self._inbox_loaded_at = 0.0
        if not self._load_session(username):
            return False
        self._own_user_id = ""
        self.needs_login = False
        return True

    async def _check_session(self) -> bool:
        self._own_user_id = http.own_uid_from_cookies(self._cookies) or self._own_user_id
        delay = 5
        while True:
            try:
                reason = await self._run(api.session_expired, self._cookies)
                if reason:
                    _log.warn("lttk", f"TikTok closed this session: {reason}")
                    return False
                self._own_user_id = await self._run(api.get_own_user_id, self._cookies)
                profiles = await self._run(api.get_user_profiles, [self._own_user_id], self._cookies)
                p = profiles[0] if profiles else {}
                _log.ok("lttk", f"connected as: {p.get('nick_name', '')} (@{p.get('unique_id', '')}) [{self._own_user_id}]")
                break
            except Exception as e:
                if "Login expired" in str(e):
                    _log.warn("lttk", "session expired or invalid")
                    return False
                if self._own_user_id:
                    _log.warn("lttk", f"couldn't verify session ({e}), continuing...")
                    break
                _log.warn("lttk", f"couldn't verify session ({e}), trying again in {delay}s...")
                await asyncio.sleep(delay)
                delay = min(60, delay * 2)
        try:
            await self._run(http.learn_servers, self._cookies)
        except (http.TikTokError, OSError) as e:
            _log.info("lttk", f"using the usual servers of this region ({e})")
        self._claim_old_messages()
        return True

    async def run(self):
        try:
            await self._run_forever()
        finally:
            for task in list(self._tasks):
                task.cancel()

    async def _run_forever(self):
        while True:
            try:
                if not self._cookies.get("sessionid") and not self._load_session():
                    _log.warn("lttk", "no session, starting QR login...")
                    if not await self._login():
                        return
                while not await self._check_session():
                    if not await self._login():
                        return
                await self._connection_loop()
            except _BotRestart:
                _log.info("lttk", "restarting...")
            except _BotStop:
                _log.info("lttk", "stopped.")
                return

    async def _connection_loop(self):
        failures = 0
        while True:
            _log.info("lttk", "connecting...")
            started = time.monotonic()
            reason = ""
            try:
                headers = [
                    ("User-Agent", UA), ("Origin", "https://www.tiktok.com"),
                    ("Cookie", http.cookie_str(self._cookies)),
                    ("Pragma", "no-cache"), ("Cache-Control", "no-cache"),
                    ("Accept-Language", "es-US,es-419;q=0.9,es;q=0.8"),
                ]
                async with websockets.connect(
                    config.WS_URL or im.ws_url(self._cookies),
                    **{_WS_HEADERS_KW: headers},
                    subprotocols=["binary", "base64", "pbbp2"],
                    ping_interval=20, ping_timeout=10, max_size=None,
                ) as ws:
                    self.websocket = ws
                    _log.ok("lttk", "connected")
                    self._set_connected(True)
                    self._streaks_loaded = False
                    self._load_plugins()
                    await self._serve()
            except (_BotRestart, _BotStop):
                raise
            except Exception as e:
                reason = f" ({e})"
            finally:
                self._set_connected(False)
                for timer in [*self._typing_now.values(), *self._group_refresh.values()]:
                    timer.cancel()
                self._typing_now.clear()
                self._group_refresh.clear()
                self.websocket = None
                for future in self._pending.values():
                    if not future.done():
                        future.set_result(0)
                for future in self._requests.values():
                    if not future.done():
                        future.set_exception(SendError("the connection to TikTok was lost"))
            failures = 0 if time.monotonic() - started > 60 else failures + 1
            delay = min(60, 3 * 2 ** min(failures, 5))
            _log.warn("lttk", f"connection lost{reason}, reconnecting in {delay}s...")
            await asyncio.sleep(delay)
            if failures and failures % 3 == 0 and not await self._check_session():
                raise _BotRestart()

    async def _serve(self):
        starting = [self._spawn(self._start_plugin(name, plugin))
                    for name, plugin in list(self._plugins.items()) if hasattr(plugin, "on_start")]
        tasks = [asyncio.create_task(c) for c in (
            self._receiver(), self._heartbeat(), self._watch_plugins(), self._stranger_loop(), self._streak_loop(),
            *([] if self._managed else [self._console()]),
        )]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                t.result()
        finally:
            for t in [*tasks, *starting]:
                t.cancel()

    async def _start_plugin(self, name: str, plugin):
        try:
            await plugin.on_start(self)
        except Exception as e:
            _log.error("lttk", f"error in plugin {name} (on_start): {e}")
