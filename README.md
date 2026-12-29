<div align="center">

<img src="assets/banner.svg" alt="ReLttk — TikTok DM bots in Python" width="100%">

**Build TikTok DM bots in Python. No browser, no Selenium, just TikTok's own API.**

[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-25f4ee)](LICENSE)
[![Stars](https://img.shields.io/github/stars/Linkmail16/ReLttk-TikTok-Client-Bot?style=flat&color=fe2c55)](https://github.com/Linkmail16/ReLttk-TikTok-Client-Bot/stargazers)
[![Last commit](https://img.shields.io/github/last-commit/Linkmail16/ReLttk-TikTok-Client-Bot?color=555)](https://github.com/Linkmail16/ReLttk-TikTok-Client-Bot/commits)

[Quick start](#quick-start) · [Your first plugin](#your-first-plugin) · [How it works](#how-it-works) · [API reference](#api-reference) · [Changelog](#changelog)

</div>

---

ReLttk connects to TikTok's internal messaging WebSocket, decodes every incoming DM and hands it to your plugins. A plugin is a plain Python file with an `async` function. Drop it in `plugins/` and it is live, no restart needed.

```python
# plugins/hello.py
async def on_message(bot, msg):
    if msg["text"].strip() == "/hello":
        await bot.send_message(text="hello!", msg=msg)
```

<img src="assets/progress.svg" alt="Usefulness score, 93%: about 75% of TikTok's DM features, plus 18% in extras the app doesn't have" width="100%">

ReLttk does about 75% of what you can do in TikTok's DMs, and the gold part is what it adds on top. It's our own estimate and only counts messaging, not the rest of the app.

- **Extras**: whispers in groups, cards and banners with your own text, knowing when a card is opened, any bubble style even if it expired, reading unsent messages the bot had already received, quoting messages from other chats, building messages by hand and knowing if someone blocked you.
- **Still missing**: making and answering calls, sending voice notes, sharing stories, silent messages, polls whose votes count, online status, TikTok's own "last active", getting the link of a group and accepting a Streak Pet.

## Features

| | |
|---|---|
| **Pure API** | Talks to TikTok's internal endpoints directly. No Selenium, Playwright or Puppeteer. |
| **Local request signing** | `X-Dynosaur`, `X-Gnarly` and `X-Bogus` are computed on your computer. No external signing service. |
| **QR login** | Scan with your phone's camera, or open the link it gives you, and you're in. Handles 2FA / identity checks (SMS, email or password). Re-asks for the QR when the session expires. |
| **Real-time DMs** | Private chats and groups over WebSocket: messages, reactions, deletions, typing and read receipts as they happen. |
| **Every message type** | Text, videos, photos, music, stickers, voice notes, calls, stories, live streams, profiles and more. |
| **Groups** | Members with their role, group details and events: who joined, left, was removed, became admin or renamed it. Create groups, add and remove people, choose admins, change the name and approve who joins. |
| **Send media** | Photos and videos from your disk, GIFs, sounds, TikTok videos, profiles and LIVEs. |
| **Mentions** | Know when the bot is tagged, and tag people or everyone. |
| **Whispers** | Messages in a group that only the people you choose can see. |
| **Chat management** | Message requests, pin, mute, block, unsend, delete for me, mark as read and seen status. |
| **Streaks** | Days, whether today is done and the time left to keep each one, with a warning before it is lost. |
| **Plugins with hot reload** | Edit a plugin and it reloads instantly. Hooks for messages, calls, reactions, deletions and startup. |
| **History and cache** | Paginated conversation history plus a local SQLite cache of recent messages. |
| **LIVEs** | Follow the chat of a LIVE as it happens: comments, gifts, likes and follows. Write in it too. |
| **Feeds and profiles** | For You, Following, Explore, stories, followers, notifications and search for videos, photos, users, sounds, stickers and LIVEs. |
| **Actions** | Follow, like, save and comment. |
| **Downloads** | Save stickers, TikTok videos, photo posts and the photos and videos people send. |
| **Local API** | Optional HTTP + WebSocket API to connect dashboards and other programs. |

## Quick start

**1. Install**

```bash
git clone https://github.com/Linkmail16/ReLttk-TikTok-Client-Bot.git
cd ReLttk-TikTok-Client-Bot
pip install -r requirements.txt
```

It works on Windows, Linux, macOS and Android, on 32 and 64 bits. On Android use [Termux](https://termux.dev) and run `pkg install python git` first. The last command takes a few minutes there.

**2. Run**

```bash
python main.py
```

**3. Log in**

A QR code shows up in the terminal, with a short link below. Scan it with your phone's camera or open the link on the phone, and accept in the TikTok app. The session is saved to `session/<username>.json`, so next time it starts straight away.

Send `/ping` to the account from another one and it answers `pong`.

<details>
<summary><b>Other ways to log in</b></summary>

<br>

Import cookies from a file (a browser-extension export, a plain `{"name": "value"}` object or a `name=value; name=value` line):

```bash
python main.py cookies cookies.json
```

Or read them straight from your browser profile:

```bash
python main.py browser chrome
python main.py browser firefox
```

Close the browser first. Recent versions of Chrome don't let other programs read its cookies; if that happens, export them with an extension and use the first option.

</details>

<details>
<summary><b>Console commands</b></summary>

<br>

| Command | What it does |
|---|---|
| `add` | Log in with another account |
| `cancel` | Leave the login started with `add` |
| `list` | Show the accounts and their status |
| `stop` | Stop the bot and keep the sessions |
| `close [username]` | Log out of TikTok, delete the session file and stop that account |

</details>

## Your first plugin

Create any `.py` file in `plugins/`. ReLttk picks it up automatically and calls the hooks it defines:

```python
# plugins/echo.py
async def on_message(bot, msg):
    text = msg["text"].strip()
    if text.startswith("/echo "):
        await bot.send_message(text=text[6:], msg=msg)
        await bot.send_reaction(emoji="👍", msg=msg)
```

| Hook | Called when |
|---|---|
| `on_start(bot)` | The bot has connected. It runs again after every reconnection, and the previous run is cancelled |
| `on_message(bot, msg)` | A new message arrives |
| `on_reaction(bot, rxn)` | A reaction is added or removed |
| `on_delete(bot, deleted)` | Someone unsends a message. `deleted["message"]` is what it said, if it was cached |
| `on_group_event(bot, event)` | Something happens in a group, see [below](#group-events) |
| `on_pin(bot, event)` | Someone pins a message, in private chats too (`conv_id`, `sender_id`, `server_id` and `message`, the pinned one if it was cached) |
| `on_poll_vote(bot, event)` | Someone votes in a group poll (`conv_id`, `sender_id`, `poll_id`, `server_id`). What they chose isn't sent |
| `on_typing(bot, event)` | Someone starts or stops typing (`conv_id`, `sender_id`, `typing`, and `users` with everyone typing) |
| `on_read(bot, event)` | Someone reads the chat (`conv_id`, `sender_id`, `index`) |
| `on_call(bot, msg)` | A call ends, whether someone called the bot or its account called them (`msg["own"]`). See [below](#calls) |
| `on_live(bot, event)` | Something happens in a LIVE the bot is watching. See [below](#lives) |
| `on_card_opened(bot, event)` | Someone opens a [card](#cards) of the bot (`conv_id`, `server_id`, `message`, and `sender_id` if it is known) |
| `on_streak(bot, streak)` | A streak grows, is about to end or is lost |
| `on_streak_expiring(bot, streak)` | A streak nobody kept today has 3 h left, and again in the last hour |

Everything `bot` can do is in the [list of functions](#bot-functions), each one with an example.

### Mentions

```python
async def on_message(bot, msg):
    if msg["mentions_me"]:
        user = await bot.get_user(msg["sender_id"])
        await bot.send_message(text=f"hi @{user['nick_name']}!", msg=msg, mentions={user["nick_name"]: msg["sender_id"]})
```

`msg["mentions"]` has the ids of everyone tagged and `msg["mentions_all"]` is `True` for @everyone. To tag people, write `@name` in the text and pass `mentions={name: user_id}`; the id `"0"` tags the whole group.

### Cards

A greeting card arrives closed, with a button to open it and another to answer it:

```python
async def on_message(bot, msg):
    if msg["text"] == "/letter":
        answer = await bot.ask_card(msg["conv_id"], "What would you like for Christmas?", title="Ho ho ho",
                                    signature="the bot", design="christmas", sender_id=msg["sender_id"])
        if answer:
            await bot.send_message(text=f"noted: {answer['greeting_card_text']}", msg=answer)

async def on_card_opened(bot, event):
    print("somebody opened", event["server_id"])
```

`design` can be `normal`, `christmas`, `newyear`, `valentines` or `ramadan`. `send_card` sends one without waiting for an answer. In a group TikTok says that the card was opened but not by whom, unless it was a whisper to a single person.

### Bubbles, banners and backgrounds

```python
await bot.send_message(conv_id, "hello!", bubble="hungry frog")
await bot.send_banner(conv_id, "Bot menu", "type /menu to start", ["7123456789", "@username", "7123456780"])
await bot.set_background(conv_id, "photo.jpg")    # None removes it
```

- **Bubbles**: `bot.get_bubbles()` lists the ones the bot knows by name, with their id and whether they have expired. Expired ones can still be used, and so can any other id: `msg["bubble"]` has the one of each received message
- **Banners**: a small card with a title, a subtitle and, if you want, three pictures: video ids, usernames or addresses of TikTok pictures. It is TikTok's card for sharing a collection, so tapping it opens the one in `collection_id`. Without it, TikTok says the collection isn't available
- **Backgrounds**: everyone in the chat sees the change and who made it. `conv["background"]` says who set the current one and when, and `await bot.download_background(conv_id)` gives you the picture

### Build your own messages

`generate_message` turns a short description into the exact structure TikTok expects, and `relay_message` sends it. If you know Baileys, they are its `generateWAMessageFromContent` and `relayMessage`:

```python
await bot.relay_message(conv_id, {"card": "happy birthday!", "title": "Ann", "design": "christmas"})
await bot.relay_message(conv_id, {"text": "hi!", "quote": msg})
```

The description has one of `text`, `card`, `poll`, `gif`, `sticker`, `video`, `profile`, `music`, `live`, `invite`, `photo` or `video_file`, plus its options.

You can also write the structure by hand. What is wrong or missing gets fixed, and `fixes` says what changed:

```python
message = await bot.generate_message({"type": 1, "proto": {15: {2: {1: "happy birthday!"}}}})
message["type"], message["scene"]    # 1814, "greeting_card"
message["fixes"]                     # ["type: 1 changed to 1814", "scene: greeting_card added", ...]

message["proto"][15][2][5] = "newyear"    # change anything before sending it
await bot.relay_message(conv_id, message)
```

- `type` is the number of the message type or its name, `content` the JSON, `proto` the protobuf fields by number and `scene` the label some types need
- When something can't be guessed, like a card without text, it raises `ValueError` saying which field is missing
- Fixing only works with the types above. `photo`, `video_file`, `sticker` and `invite` only get basic checks when written by hand, and other types go as they are
- Types that are known not to work are refused. `check=False` skips all the checks, to experiment

### Whispers

In a group, a message can be seen only by the people you choose. The rest of the group doesn't see it in TikTok:

```python
async def on_message(bot, msg):
    if msg["text"] == "/help":
        await bot.send_message(text="only you can see this", msg=msg, whisper=True)
```

`whisper=True` answers only the person who wrote, and in a private chat it sends a normal message. To choose who sees it, pass `visible_to=[user_id, ...]`.

`hidden_from=[user_id]` does the opposite: everyone sees it except them. All the `send_` methods take them. They are tested with text, replies, photos, cards and stickers. Received whispers have who can see them in `msg["visible_to"]` or `msg["hidden_from"]`.

> [!WARNING]
> TikTok's app hides them, but we don't know if other programs could still get them. Don't send passwords or anything private this way.

### Ask and wait for the answer

```python
async def on_message(bot, msg):
    if msg["text"] == "/leave" and msg["is_group"] and await bot.is_admin(msg["conv_id"], msg["sender_id"]):
        await bot.send_message(text="are you sure? yes / no", msg=msg)
        answer = await bot.wait_for_message(msg["conv_id"], sender_id=msg["sender_id"], timeout=30)
        if answer and answer["text"].lower() == "yes":
            await bot.leave_group(msg["conv_id"])
```

`wait_for_message` returns the next message that matches, or `None` if nobody answers in time. For other conditions pass `check`, a function that gets the message and returns `True` or `False`. The answer also reaches `on_message`, like any other message.

### Group events

```python
# plugins/welcome.py
async def on_group_event(bot, event):
    if event["type"] == "added" and not event["about_me"]:
        names = ", ".join(p["nickname"] for p in event["targets"])
        await bot.send_message(event["conv_id"], f"welcome {names}!")
```

`event["type"]` is one of `created`, `added`, `joined`, `join_request`, `removed`, `left`, `admin`, `demoted`, `owner`, `renamed`, `photo`, `description`, `background`, `settings`, `name_reset`, `stranger`, `safety` or `other`. `actors` are the people who did it and `targets` the ones it happened to (`uid`, `nickname`, `sec_uid`). It also has `group_name` when the name changes, `changes` in `settings` (`invite_link` and `join_approval`, on or off), `status` in `join_request` (`pending`, `approved`, `denied` or `closed`, with its `request_id`), `text` with a readable summary, and `about_me` when the bot is one of the targets.

When the bot itself leaves or is removed it gets `removed` with `about_me`: TikTok doesn't tell which of the two it was.

Events with a visible notice also reach `on_message` with `msg["kind"] == "group_event"`, except the ones caused by the bot's own account.

### Calls

```python
# plugins/missed.py
async def on_call(bot, msg):
    if msg["call_status"] == "missed":
        await bot.send_message(text="can't talk right now, text me", msg=msg)
```

`msg` is the same as in `on_message`, with `call_status` and `call_duration`. TikTok only tells the web client when the call is over, so the bot can't know that it is ringing or answer it. Incoming calls also reach `on_message`, with `msg["kind"] == "call"`.

### LIVEs

`watch_live` follows the chat of a LIVE and `on_live` gets what happens in it:

```python
# plugins/live.py
async def on_start(bot):
    await bot.watch_live("username")


async def on_live(bot, event):
    if event["kind"] == "comment":
        print(event["user"]["username"], event["text"])
    elif event["kind"] == "gift" and event["done"]:
        print(event["user"]["username"], "sent", event["count"], event["gift"])
```

| `kind` | What it brings |
|---|---|
| `comment` · `system` | `text` |
| `gift` | `gift`, `gift_id`, `coins`, `count`, `combo` and `done`. A combo sends one event per tap, and `done` is true in the last one |
| `like` | `count` |
| `emote` | `image` |
| `join` · `follow` · `share` | |
| `viewers` | `count` |
| `ended` | The LIVE is over |

All of them have `username`, `room_id`, `viewers`, `likes`, `time` and `user`, which is `None` when nobody did it. If the connection drops, the bot goes back in on its own.

### What happens on reload

When you save a plugin, ReLttk loads it as a new module within about a second. Nothing gets cancelled:

- A handler that is already running finishes with the old code. New messages go to the new version, so for a moment both can run at the same time.
- Module-level state (globals, caches, open connections) starts fresh in the new version.
- `on_start` only runs when the bot connects, not on reload.
- If the file has an error, it gets logged and the previous version keeps working.

So don't keep important state at module level. Store it on the `bot` object, in a file or in a database.

### Built-in commands

| Command | Description |
|---|---|
| `/ping` | Replies `pong` and unsends it after 3 s |
| `/info` | Shows the sender's username and user ID, as a whisper in groups |
| `/react [emoji]` | Reacts to the message |
| `/streak` | Days of the chat's streak and time left to keep it, as a whisper in groups |
| `/menu` | Lists the available commands, as a whisper in groups |
| `/dl` | As a reply to a video, photo or sticker: downloads it to `downloads/` |

The bot never answers a shared video or photo on its own, only when someone asks with `/dl`. To reply with a link instead of saving the file, set `UPLOAD_URL` in `plugins/download.py` to a host that takes a multipart POST with a `file` field and returns `{"url": "..."}`.

### Message requests

Message requests are accepted automatically so strangers can use the bot. Set `AUTO_ACCEPT_REQUESTS = False` in `config.py` to handle them yourself with `bot.get_requests()` and `bot.accept_request(conv_id)`.

## Local API

Start the bot with `--api` to control it from other programs:

```bash
python main.py --api          # http://127.0.0.1:3102
python main.py --api 8080     # another port
```

Every call needs the token from `RELTTK_API_TOKEN` or, if it isn't set, the one generated in `.api_token`:

```bash
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:3102/api/conversations

curl -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"conv_id": "0:1:123:456", "text": "hello"}' \
     http://127.0.0.1:3102/api/messages/send
```

Real-time events arrive over a WebSocket as `{"event", "session", "data"}`:

```js
const ws = new WebSocket(`ws://127.0.0.1:3102/api/events?token=${token}&events=message,reaction`);
ws.onmessage = (e) => console.log(JSON.parse(e.data));
```

Events: `status`, `message`, `sent`, `reaction`, `delete`, `group_event`, `poll_vote`, `pin`, `typing`, `read`, `streak`, `streak_expiring`, `call`, `card_opened`, `live`, `log`. Leave `events` out to get all of them.

<details>
<summary><b>Endpoints</b></summary>

<br>

With more than one account running, add `?session=<username>` (or the `X-Session` header). Errors come as `{"ok": false, "error": "..."}`. IDs are strings because they don't fit in a JavaScript number.

| Endpoint | Parameters |
|---|---|
| `GET /health` | No token needed |
| `GET /api/sessions` | |
| `POST /api/sessions/{name}/start` · `/stop` | `stop` keeps the saved login |
| `GET /api/conversations` | `type`: `all`, `private`, `groups`, `requests`, `unread` |
| `GET /api/conversations/info` | `conv_id`. Groups include their members |
| `GET /api/conversations/members` | `conv_id` |
| `GET /api/conversations/avatar` | `conv_id`. The group's photo, or the other person's |
| `POST /api/conversations/create` | `members` (user ids), `name` |
| `POST /api/conversations/members` | `conv_id`, `add`, `remove` (lists of user ids) |
| `POST /api/conversations/admin` | `conv_id`, `user_id`, `value` |
| `POST /api/conversations/transfer` | `conv_id`, `user_id` of the new owner |
| `POST /api/conversations/nickname` | `conv_id`, `nickname` (the bot's, in a group) |
| `POST /api/conversations/leave` · `/dissolve` · `/delete` | `conv_id` |
| `POST /api/conversations/read-all` | |
| `POST /api/conversations/open` | `user_id` or `username`. Returns the `conv_id` of the private chat |
| `GET /api/conversations/join-requests` | `conv_id` |
| `POST /api/conversations/join-requests` | `request_id`, `value` (`false` to deny) |
| `POST /api/conversations/join-approval` | `conv_id`, `value` |
| `POST /api/conversations/edit` | `conv_id`, `name`, `description` (groups) |
| `GET /api/conversations/background` | `conv_id`. The picture |
| `POST /api/conversations/background` | `conv_id` in the query and the photo as the body, or `remove=true` without a body |
| `POST /api/conversations/accept` · `/read` | `conv_id` |
| `POST /api/conversations/pin` · `/mute` · `/typing` | `conv_id`, `value` (default `true`) |
| `GET /api/streaks` | |
| `GET /api/bubbles` | |
| `GET /api/messages` | Local cache: `conv_id`, `limit` |
| `GET /api/messages/history` | `conv_id`, `count`, `cursor` (use `next_cursor` to go back) |
| `GET /api/messages/download` | `id` |
| `POST /api/messages/send` | `conv_id` and one of `text`, `video_id`, `video_url`, `profile`, `live` (username), `gif` (address), `music` (id), `card` (text, with `title`, `signature` and `design`), `sticker` (id of a cached sticker message, or its `sticker_card`), `invite` (group link), `poll` (question, with `options`, `multiple` and `hours`; only visual for now, votes don't count), `message` (a [message built by hand](#build-your-own-messages), with `check`; the answer says the `fixes`), `comment` (`{video_id, comment_id}`), `banner` (title, with `subtitle`, `images` and `collection_id`), `pet_invite` (`true`); `bubble` with `text`; `visible_to` or `hidden_from` (user ids) for whispers in groups; `reply_to` and `mentions` (`{name: user id}`) with `text` |
| `POST /api/messages/photo` · `/video` | `conv_id` in the query and the file as the body |
| `POST /api/messages/react` | `id`, `emoji`, `remove` |
| `POST /api/messages/delete` | `id`, `everyone` |
| `GET /api/messages/pinned` | `conv_id` |
| `GET /api/messages/readers` | `id` |
| `POST /api/messages/pin` | `conv_id`, `id`, `value` (`false` to unpin) |
| `GET /api/users/{user_id}` · `/avatar` · `/last_seen` | |
| `POST /api/users/{user_id}/block` | `value` (`false` to unblock) |
| `GET /api/profiles/{username}` · `/api/items/{id}` · `/api/music/{id}` | |
| `GET /api/profiles/{username}/videos` · `/api/items/{id}/comments` | `count`, up to 200 |
| `GET /api/profiles/{username}/reposts` · `/api/search/videos` | `count`, and `q` for the search |
| `GET /api/items/{id}/subtitles` | `language` |
| `POST /api/translate` | `text`, `to` |
| `GET /api/music/{id}/download` | |
| `POST /api/music/{id}/save` | `value` (`false` to undo) |
| `GET /api/feed` | `type`: `foryou`, `following`, `friends`; `count` |
| `GET /api/explore` · `/categories` | `category`, `count` |
| `GET /api/profiles/{username}/followers` · `/following` · `/music` · `/stickers` | `count` |
| `GET /api/profiles/{username}/stories` | |
| `POST /api/profiles/{username}/follow` | `value` (`false` to unfollow) |
| `GET /api/items/{id}/comments/{comment_id}/replies` | `count` |
| `POST /api/items/{id}/like` · `/save` | `value` (`false` to undo) |
| `POST /api/items/{id}/comments` | `text`, `reply_to` (id of a comment) |
| `POST /api/items/{id}/comments/{comment_id}/like` · `/delete` | `value` for the like |
| `GET /api/search/users` · `/photos` · `/lives` · `/suggestions` · `/stickers` | `q` (optional for stickers), `count`, `offset` for users |
| `GET /api/notifications` · `/counts` | `type`: `all`, `likes`, `comments`, `mentions`, `followers`, `system`; `count`, `mark_read` |
| `GET /api/me/liked` · `/saved` · `/music` · `/history` · `/comments` · `/blocked` | `count` |
| `POST /api/me/edit` | `nickname`, `bio` |
| `POST /api/conversations/join` | `invite` (group link) |
| `POST /api/conversations/restore-streak` | `conv_id` |
| `GET /api/lives` · `/api/lives/{username}` | `count`. `live` is `null` if they aren't live |
| `POST /api/lives/{username}/watch` · `/stop` · `/comment` | `text` for the comment. What happens arrives as `live` events |

</details>

> [!NOTE]
> Following, liking and commenting are public. TikTok limits accounts that do it too fast, so keep it to what a person would do.

> [!WARNING]
> The token gives full control of the account. The API only listens on your own machine; if you change that with `--api-host`, put it behind HTTPS.

## How it works

```mermaid
flowchart LR
    WS["TikTok IM WebSocket"] -- "protobuf" --> C["client.py<br/>decode and dispatch"]
    C --> P["plugins/*.py<br/>on_message · on_reaction · on_delete"]
    P -- "send · react · typing" --> WS
    P -- "history · profiles · downloads" --> A["core/api.py · core/im.py"]
    A -- "signed requests<br/>X-Dynosaur + X-Gnarly" --> T["TikTok web API"]
    C -. "optional" .-> S["apiserver.py<br/>local HTTP + WebSocket"]
```

`client.py` keeps the WebSocket alive, turns each frame into a plain dict (`core/messages.py`) and stores it in the local cache. Messages, reactions and typing go out through the same WebSocket. Everything else is HTTP: `core/im.py` for the messaging endpoints and `core/api.py`, `core/social.py` and `core/live.py` for the rest, signed by `core/signer_client.py` with the compiled module in `signers/`. It is compiled to avoid trouble and keep this repository around for longer.

## API reference

### Bot functions

Every function of `bot` with an example. They go inside a hook, where `bot` and `msg` come from, and these examples also use:

```python
conv_id = msg["conv_id"]      # the chat the message came from
user_id = msg["sender_id"]    # who sent it
```

The ones that don't have `await` answer right away, without asking TikTok.

<details>
<summary><b>Sending messages</b></summary>

<br>

The `send_` functions and `relay_message` return `server_id, client_id` once TikTok confirms the message, and raise `SendError` if it refuses it. In groups they also take `visible_to` or `hidden_from`, see [Whispers](#whispers).

#### `send_message`

Send a text. With `msg` it replies to that message; with a chat id it goes on its own.

```python
await bot.send_message(text="hello!", msg=msg)
await bot.send_message(conv_id, "hello!")
await bot.send_message(text="only you see this", msg=msg, whisper=True)
await bot.send_message(conv_id, "ribbit", bubble="hungry frog")
await bot.send_message(conv_id, "hi @Ann", mentions={"Ann": user_id})
```

#### `send_photo`

Send a photo, from a file or from its bytes. JPEG, PNG, WebP or GIF.

```python
await bot.send_photo(conv_id, "photo.jpg")

file = await bot.download(msg)
if file and msg["kind"] == "image":
    await bot.send_photo(conv_id, file[0])
```

#### `send_video_file`

Send your own video.

```python
await bot.send_video_file(conv_id, "clip.mp4")
```

#### `send_gif`

Send a GIF from its address, which must be https. The size is optional.

```python
await bot.send_gif(conv_id, "https://media.tenor.com/abc/cat.webp", width=220, height=180)
```

#### `send_sticker`

Send again a sticker the bot has received. Save `sticker_card` to use it another day.

```python
if msg["kind"] == "sticker":
    await bot.send_sticker(conv_id, msg)

saved = msg["sticker_card"]
if saved:
    await bot.send_sticker(conv_id, saved)
```

#### `search_stickers`

Search for stickers, or get the popular ones without a word. `send_sticker` takes them as they are.

```python
found = await bot.search_stickers("cat")
if found:
    await bot.send_sticker(conv_id, found[0])
```

#### `get_profile_stickers`

The stickers someone has made from their videos.

```python
stickers = await bot.get_profile_stickers("username")
```

#### `send_video`

Share a TikTok video or photo post, from its id.

```python
videos = await bot.get_user_videos("tiktok", count=5)
await bot.send_video(conv_id, videos[0]["id"])
```

#### `send_video_url`

The same, from its link.

```python
await bot.send_video_url(conv_id, "https://www.tiktok.com/@tiktok/video/7123456789")
```

#### `send_profile`

Share someone's profile.

```python
await bot.send_profile(conv_id, "tiktok")
```

#### `send_music`

Share a sound.

```python
await bot.send_music(conv_id, "7016547803243022337")
```

#### `send_live`

Share someone's LIVE. Raises `SendError` if they aren't live.

```python
try:
    await bot.send_live(conv_id, "username")
except Exception as e:
    await bot.send_message(conv_id, f"couldn't share it: {e}")
```

#### `send_comment`

Share a comment of a video.

```python
comments = await bot.get_comments("7123456789")
await bot.send_comment(conv_id, "7123456789", comments[0]["id"])
```

#### `send_card`

Send a greeting card. See [Cards](#cards).

```python
await bot.send_card(conv_id, "happy birthday!", title="Ann", signature="Botty", design="christmas")
```

#### `ask_card`

Send a card and wait for the card they answer with. `None` if nobody does in time.

```python
answer = await bot.ask_card(conv_id, "What would you like?", design="newyear", sender_id=msg["sender_id"], timeout=120)
if answer:
    print(answer["greeting_card_text"])
```

#### `send_banner`

Send a small card with a title and a subtitle, and three pictures if you want.

```python
await bot.send_banner(conv_id, "Bot menu", "type /menu to start")
await bot.send_banner(conv_id, "Three videos", images=["7123456789", "@tiktok", "7123456780"])
```

#### `send_poll`

Send a poll. It is only visual for now, see the note at the end.

```python
await bot.send_poll(conv_id, "lunch?", ["pizza", "sushi"], multiple=True, hours=2)
```

#### `send_pet_invite`

Invite the chat to raise a Streak Pet. Only one can be waiting per chat.

```python
await bot.send_pet_invite(conv_id)
```

#### `send_group_invite`

Send the invitation card of a group, from its link or from an invitation the bot got.

```python
await bot.send_group_invite(conv_id, "https://tiktok.me/group/abc")

if msg["kind"] == "group_invite":
    await bot.send_group_invite(conv_id, msg["group_invite"])
```

#### `generate_message`

Prepare a message from a description, fixing what is wrong. See [Build your own messages](#build-your-own-messages).

```python
message = await bot.generate_message({"card": "hi", "design": "chrismas"})
print(message["fixes"])    # ["design: chrismas changed to christmas"]
```

#### `relay_message`

Send a message made with `generate_message`, or its description directly.

```python
message = await bot.generate_message({"card": "hi"})
await bot.relay_message(conv_id, message)
await bot.relay_message(conv_id, {"text": "hello!"})
```

#### `get_bubbles`

The bubble styles the bot knows.

```python
for bubble in bot.get_bubbles():
    print(bubble["name"], bubble["id"], bubble["expired"])
```

> [!NOTE]
> `send_poll` is only visual for now: the poll shows up in the chat, but votes don't count and opening the results gives an error. Polls made from the phone work normally, and `on_poll_vote` tells when someone votes in them.

</details>

<details>
<summary><b>Reactions, reading and deleting</b></summary>

<br>

#### `send_reaction`

React to a message.

```python
await bot.send_reaction(emoji="🔥", msg=msg)
```

#### `remove_reaction`

Remove the bot's reaction.

```python
await bot.remove_reaction(emoji="🔥", msg=msg)
```

#### `send_typing`

Show "typing..." for about 4 s, or stop it with `False`.

```python
await bot.send_typing(conv_id)
await asyncio.sleep(2)
await bot.send_message(conv_id, "done thinking")
```

#### `who_is_typing`

The ids of who is typing in a chat right now.

```python
for uid in bot.who_is_typing(conv_id):
    print(uid, "is typing")
```

#### `mark_read`

Mark a chat as read.

```python
await bot.mark_read(conv_id)
await bot.mark_read(msg=msg)
```

#### `is_seen`

Whether the other person has read a message of the bot, in private chats.

```python
server_id, client_id = await bot.send_message(conv_id, "are you there?")
await asyncio.sleep(30)
if not await bot.is_seen(bot.get_message(client_id)):
    await bot.send_message(conv_id, "hello?")
```

#### `get_readers`

The ids of who has read a message, in groups too.

```python
readers = await bot.get_readers(msg)
await bot.send_message(conv_id, f"{len(readers)} people have read it")
```

#### `get_read_index`

How far the other person has read, as a position in the chat to compare with `msg["msg_id"]`.

```python
seen = await bot.get_read_index(conv_id) >= int(msg["msg_id"])
```

#### `delete_message`

Delete a message only for the bot's account. It can be anyone's.

```python
await bot.delete_message(msg=msg)
```

#### `delete_message_everyone`

Unsend a message of the bot, up to 24 h later.

```python
server_id, _ = await bot.send_message(conv_id, "this disappears in 5 s")
await asyncio.sleep(5)
await bot.delete_message_everyone(conv_id, server_id)
```

#### `pin_message`

Pin a message in the chat.

```python
await bot.pin_message(msg=msg)
```

#### `unpin_message`

Unpin it.

```python
await bot.unpin_message(msg=msg)
```

#### `get_pinned_messages`

The pinned messages of a chat.

```python
for pinned in await bot.get_pinned_messages(conv_id):
    print(pinned["sender_id"], pinned["text"])
```

#### `wait_for_message`

Wait for the next message that matches. `None` if it doesn't arrive in time.

```python
await bot.send_message(text="how old are you?", msg=msg)
answer = await bot.wait_for_message(conv_id, sender_id=msg["sender_id"], check=lambda m: m["text"].isdecimal(), timeout=30)
await bot.send_message(conv_id, f"{answer['text']}, nice" if answer else "too slow")
```

</details>

<details>
<summary><b>Users</b></summary>

<br>

#### `get_user`

A user from their id, `None` if it isn't found.

```python
user = await bot.get_user(msg["sender_id"])
if user:
    print(user["unique_id"], user["nick_name"], user["signature"])
    print("follows the bot:", user["follower_status"] == 1)
```

#### `get_profile`

A profile from its username, with its numbers.

```python
info = await bot.get_profile("tiktok")
print(info["user"]["id"], info["user"]["nickname"])
print(info["stats"]["followerCount"], info["stats"]["videoCount"])
```

#### `search_users`

Search for users. `offset` continues from there.

```python
for user in await bot.search_users("cats"):
    print(user["unique_id"], user["nickname"], user["follower_count"])
```

#### `get_following`

Who the bot's account follows. `follow_status` is 2 for friends.

```python
friends = [u["unique_id"] for u in await bot.get_following(count=50) if u["follow_status"] == 2]
```

#### `last_seen`

The last time the bot saw someone do something in a chat, `None` if it never has.

```python
seen = bot.last_seen(user_id)
if seen:
    minutes = int(time.time() - seen["time"] / 1000) // 60
    print(f"{minutes} min ago, action: {seen['action']}")
```

#### `block_user`

Block someone. `True` if it worked.

```python
await bot.block_user(user_id)
```

#### `unblock_user`

Unblock them.

```python
await bot.unblock_user(user_id)
```

#### `blocked_me`

Whether someone has blocked the bot's account.

```python
if await bot.blocked_me(user_id):
    print("they blocked the bot")
```

#### `get_followers`

The followers of a profile, with their numbers in `stats`. If their list is private it raises `TikTokError` or comes empty.

```python
for user in await bot.get_followers("tiktok", count=50):
    print(user["uniqueId"], user["stats"]["followerCount"])
```

#### `get_following_of`

Who a profile follows.

```python
users = await bot.get_following_of("tiktok", count=50)
```

#### `follow_user`

Follow someone. Returns `following`, `friends`, or `requested` if the account is private.

```python
print(await bot.follow_user("username"))
```

#### `unfollow_user`

Stop following them.

```python
await bot.unfollow_user("username")
```

#### `get_blocked`

Who the bot's account has blocked.

```python
print([u["uniqueId"] for u in await bot.get_blocked()])
```

#### `get_notifications`

The account's notifications. `kind` can be `all`, `likes`, `comments`, `mentions`, `followers` or `system`. Each one has `kind`, `user`, `text`, `time`, `read`, `people`, `video_id` and `comment_id`. They stay unread unless you use `mark_read=True`.

```python
for n in await bot.get_notifications("mentions"):
    print(n["user"]["username"], n["text"], n["video_id"])
```

#### `get_notification_counts`

How many unread notifications there are of each kind.

```python
counts = await bot.get_notification_counts()
print(counts["comments"], counts["followers"])
```

#### `edit_profile`

Change the name, the bio or the photo (a JPG) of the bot's account.

```python
await bot.edit_profile(bio="I answer DMs")
```

</details>

<details>
<summary><b>Videos and sounds</b></summary>

<br>

Lists of videos have the same fields as in TikTok's web: `id`, `desc`, `createTime`, `stats`, `author`, `music`, `video`...

#### `get_item`

The details of a video, `None` if it isn't available.

```python
detail = await bot.get_item("7123456789")
if detail:
    video = detail["itemInfo"]["itemStruct"]
    print(video["desc"], video["stats"]["playCount"], video["stats"]["diggCount"])
```

#### `get_user_videos`

The videos of a profile.

```python
for video in await bot.get_user_videos("tiktok", count=10):
    print(video["id"], video["desc"], video["stats"]["playCount"])
```

#### `get_reposts`

What someone has reposted.

```python
reposts = await bot.get_reposts("username", count=10)
```

#### `search_videos`

Search for videos.

```python
found = await bot.search_videos("funny cats", count=5)
if found:
    await bot.send_video(conv_id, found[0]["id"])
```

#### `get_hashtag_videos`

Videos of a hashtag.

```python
videos = await bot.get_hashtag_videos("cats", count=10)
```

#### `get_sound_videos`

Videos that use a sound.

```python
videos = await bot.get_sound_videos("7016547803243022337", count=10)
```

#### `get_music`

The details of a sound.

```python
track = await bot.get_music("7016547803243022337")
if track:
    print(track["musicInfo"]["music"]["title"], track["musicInfo"]["stats"]["videoCount"])
```

#### `get_comments`

The comments of a video: `id`, `text`, `likes`, `replies`, `time`, `uid`, `username` and `nickname`.

```python
comments = await bot.get_comments("7123456789", count=40)
best = max(comments, key=lambda c: c["likes"], default=None)
if best:
    print(best["username"], best["text"])
```

#### `get_subtitles`

What is said in a video, `None` if it has no subtitles.

```python
text = await bot.get_subtitles("7123456789")
english = await bot.get_subtitles("7123456789", "eng")
```

#### `translate`

Translate a text with TikTok's translator.

```python
text = await bot.translate("buenos días", to="en")
```

#### `is_live`

Whether a LIVE is still on.

```python
if msg["kind"] == "live" and not await bot.is_live(msg["live_room_id"]):
    await bot.send_message(text="that LIVE is over", msg=msg)
```

#### `get_feed`

Videos from the For You page.

```python
for video in await bot.get_feed(count=10):
    print(video["author"]["uniqueId"], video["desc"])
```

#### `get_following_feed`

The latest from the accounts the bot follows. `get_friends_feed` does the same with friends.

```python
videos = await bot.get_following_feed(count=10)
```

#### `get_friends_feed`

The latest from the bot's friends.

```python
videos = await bot.get_friends_feed(count=10)
```

#### `get_explore`

Videos from Explore. 120 is everything, and `get_explore_categories` gives the rest.

```python
videos = await bot.get_explore(104, count=8)
```

#### `get_explore_categories`

The categories of Explore, with their `id` and `name`.

```python
for category in await bot.get_explore_categories():
    print(category["id"], category["name"])
```

#### `get_stories`

The stories someone has up right now.

```python
for story in await bot.get_stories("username"):
    data, name = await bot.download_item(story["id"])
```

#### `get_story_users`

Which of the accounts the bot follows have a story.

```python
print([u["uniqueId"] for u in await bot.get_story_users()])
```

#### `get_liked_videos`

What the bot's account has liked. `get_saved_videos` gives its favorites.

```python
liked = await bot.get_liked_videos(count=20)
```

#### `get_saved_videos`

The favorites of the bot's account.

```python
saved = await bot.get_saved_videos(count=20)
```

#### `get_watch_history`

The videos the account has watched, newest first. `watched_at` is when, and `keyword` filters them.

```python
for video in await bot.get_watch_history(count=30, keyword="cats"):
    print(video["id"], video["watched_at"])
```

#### `get_comment_history`

The comments the bot's account has written: `id`, `video_id`, `text` and `time`.

```python
mine = await bot.get_comment_history(count=30)
```

#### `videos_available`

Which videos are still up.

```python
print(await bot.videos_available(["7123456789", "7987654321"]))
```

#### `search_photos`

Search for photo posts.

```python
posts = await bot.search_photos("wallpapers", count=10)
```

#### `get_suggestions`

What TikTok suggests while you type in the search box. `account` says whether it is a username.

```python
words = [s["text"] for s in await bot.get_suggestions("cat")]
```

#### `get_replies`

The replies to a comment, with the same fields as `get_comments`.

```python
comments = await bot.get_comments("7123456789")
replies = await bot.get_replies("7123456789", comments[0]["id"])
```

#### `post_comment`

Comment on a video. `reply_to` is the id of a comment to answer it.

```python
comment = await bot.post_comment("7123456789", "nice one")
print(comment["id"])
```

#### `like_comment`

Like a comment, or take it back with `liked=False`.

```python
await bot.like_comment("7123456789", comment["id"])
```

#### `delete_comment`

Delete one of the bot's comments.

```python
await bot.delete_comment("7123456789", comment["id"])
```

#### `like_video`

Like a video, or take it back with `liked=False`.

```python
await bot.like_video("7123456789")
```

#### `save_video`

Add a video to the favorites, or take it out with `saved=False`.

```python
await bot.save_video("7123456789")
```

#### `get_artist_music`

The songs of an artist: `id`, `title`, `author`, `duration`, `cover`, `url` and `videos`.

```python
songs = await bot.get_artist_music("badbunny", count=10)
await bot.send_music(conv_id, songs[0]["id"])
```

#### `get_saved_music`

The sounds the bot's account has saved.

```python
songs = await bot.get_saved_music()
```

#### `save_music`

Save a sound, or take it out with `saved=False`.

```python
await bot.save_music("7016547803243022337")
```

</details>

<details>
<summary><b>LIVEs</b></summary>

<br>

#### `get_live`

The LIVE of a user, `None` if they aren't live: `room_id`, `title`, `viewers`, `owner`, `cover` and `streams`, with the address of the video in each quality.

```python
room = await bot.get_live("username")
if room:
    print(room["title"], room["viewers"], room["streams"])
```

#### `get_lives`

LIVEs TikTok recommends.

```python
for room in await bot.get_lives(count=10):
    print(room["owner"]["username"], room["viewers"])
```

#### `search_lives`

Search for LIVEs.

```python
rooms = await bot.search_lives("minecraft")
```

#### `watch_live`

Follow the chat of a LIVE. Everything that happens goes to `on_live`, see [LIVEs](#lives). `None` if they aren't live.

```python
await bot.watch_live("username")
```

#### `stop_live`

Stop following it. `False` if it wasn't being watched.

```python
bot.stop_live("username")
```

#### `watched_lives`

The usernames of the LIVEs being watched.

```python
print(bot.watched_lives())
```

#### `send_live_comment`

Write in the chat of a LIVE.

```python
await bot.send_live_comment("username", "hello")
```

#### `get_gifts`

The gifts of a LIVE, with their price in coins.

```python
gifts = await bot.get_gifts(room["room_id"])
print(max(gifts, key=lambda g: g["coins"])["name"])
```

</details>

<details>
<summary><b>Chats</b></summary>

<br>

A chat has `conv_id`, `name`, `is_group`, `unread`, `member_count`, `pinned`, `muted`, `starred`, `blocked`, `background`, `streak`, `last_message`...

#### `get_conversations`

All the chats.

```python
for chat in await bot.get_conversations():
    print(chat["conv_id"], chat["name"], chat["unread"])
```

#### `get_private_chats`

Only the private ones.

```python
privates = await bot.get_private_chats()
```

#### `get_groups`

Only the groups.

```python
names = [group["name"] for group in await bot.get_groups()]
```

#### `get_unread`

Only the ones with unread messages.

```python
for chat in await bot.get_unread():
    print(chat["name"], chat["unread"])
```

#### `mark_all_read`

Mark every chat as read. Returns how many.

```python
print(await bot.mark_all_read(), "chats read")
```

#### `get_conversation`

One chat, up to date.

```python
chat = await bot.get_conversation(conv_id)
print(chat["name"], chat["muted"], chat["background"])
```

#### `get_chat_with`

The private chat with someone, from their user id. It is created if there isn't one.

```python
private = await bot.get_chat_with(msg["sender_id"])
await bot.send_message(private, "let's talk here")
```

#### `get_chat_by_username`

The same, from their username.

```python
private = await bot.get_chat_by_username("username")
await bot.send_message(private, "hi!")
```

#### `get_requests`

The message requests that are waiting.

```python
for request in await bot.get_requests():
    print(request["conv_id"], request["peer_uid"])
```

#### `accept_request`

Accept one. `True` if it worked.

```python
for request in await bot.get_requests():
    await bot.accept_request(request["conv_id"])
```

#### `set_pinned`

Pin a chat to the top, or unpin it.

```python
await bot.set_pinned(conv_id, True)
```

#### `set_muted`

Mute a chat, or unmute it.

```python
await bot.set_muted(conv_id, True)
```

#### `set_background`

Change the background of a chat for everyone. `None` removes it.

```python
await bot.set_background(conv_id, "photo.jpg")
await bot.set_background(conv_id, None)
```

#### `delete_conversation`

Delete a chat, only on the bot's side.

```python
await bot.delete_conversation(conv_id)
```

</details>

<details>
<summary><b>Groups</b></summary>

<br>

The bot needs to be an admin for most of these, and the owner for some.

#### `create_group`

Create a group with the bot as its owner. Returns its id.

```python
group = await bot.create_group([user_id], "My group")
await bot.send_message(group, "welcome!")
```

#### `get_group`

A group with its members, `description`, `owner_uid`, `my_role`, `created_at`, `join_approval`....

```python
group = await bot.get_group(conv_id)
print(group["name"], group["description"], len(group["members"]))
```

#### `get_group_members`

Only the members: `uid`, `role`, `me`, `username`, `nickname`, `group_nickname` and `avatar`.

```python
admins = [m["nickname"] for m in await bot.get_group_members(conv_id) if m["role"] != "member"]
```

#### `get_group_name`

Only its name.

```python
print(await bot.get_group_name(conv_id))
```

#### `is_admin`

Whether someone is an admin or the owner. Without a user, whether the bot is.

```python
if await bot.is_admin(conv_id) and await bot.is_admin(conv_id, msg["sender_id"]):
    print("both can manage the group")
```

#### `edit_group`

Change the name, the description or both.

```python
await bot.edit_group(conv_id, name="New name", description="About us")
```

#### `add_members`

Add people. Returns the ids that couldn't be added.

```python
failed = await bot.add_members(conv_id, [user_id])
if failed:
    print("couldn't add", failed)
```

#### `remove_members`

Remove people. Returns the ids that couldn't be removed.

```python
failed = await bot.remove_members(conv_id, [user_id])
```

#### `set_admin`

Make someone an admin, or take it away. Only the owner can.

```python
await bot.set_admin(conv_id, user_id, True)
await bot.set_admin(conv_id, user_id, False)
```

#### `transfer_group`

Give the group to someone else. It can't be undone.

```python
await bot.transfer_group(conv_id, user_id)
```

#### `set_group_nickname`

The bot's name inside a group.

```python
await bot.set_group_nickname(conv_id, "Botty")
```

#### `set_join_approval`

Whether new people need to be approved.

```python
await bot.set_join_approval(conv_id, True)
```

#### `get_join_requests`

Who is waiting to join: `request_id`, `uid`, `time` and `invited_by`.

```python
for request in await bot.get_join_requests(conv_id):
    print(request["request_id"], request["uid"])
```

#### `answer_join_request`

Let someone in, or not.

```python
for request in await bot.get_join_requests(conv_id):
    await bot.answer_join_request(request["request_id"], approve=True)
```

#### `read_group_link`

What an invitation link says: `conv_id`, `invite_id` and `name`. It doesn't join.

```python
info = await bot.read_group_link("https://tiktok.me/group/abc")
print(info["name"])
```

#### `leave_group`

Leave a group.

```python
await bot.leave_group(conv_id)
```

#### `dissolve_group`

Close a group for everyone. It can't be undone.

```python
await bot.dissolve_group(conv_id)
```

#### `set_group_photo`

Change the photo of a group. It has to be a JPG, better if it is square.

```python
await bot.set_group_photo(conv_id, "photo.jpg")
```

#### `join_group`

Join a group with its link. `False` means someone still has to approve it.

```python
inside = await bot.join_group("https://vt.tiktok.com/ABC123/")
```

</details>

<details>
<summary><b>Streaks</b></summary>

<br>

#### `get_streaks`

All the streaks, the closest to being lost first. `status` is `lit` or `at_risk`.

```python
for streak in await bot.get_streaks():
    print(streak["conv_id"], streak["days"], streak["status"], streak["seconds_left"])
```

#### `get_streak`

The one of a chat, `None` if there isn't any. Call `get_streaks` once before.

```python
await bot.get_streaks()
streak = bot.get_streak(conv_id)
if streak:
    print(streak["days"], "days")
```

#### `restore_streak`

Bring back a streak that was just lost. TikTok only gives a few of these a month, and says no with a `TikTokError`.

```python
await bot.restore_streak(conv_id)
```

</details>

<details>
<summary><b>History and saved messages</b></summary>

<br>

#### `fetch_history`

The last messages of a chat, newest first.

```python
for old in await bot.fetch_history(conv_id, count=20):
    print(old["sender_id"], old["text"])
```

#### `fetch_history_page`

The same, but it lets you go back page by page.

```python
page = await bot.fetch_history_page(conv_id, count=20)
if page["has_more"]:
    older = await bot.fetch_history_page(conv_id, count=20, cursor=page["next_cursor"])
```

#### `iter_history`

Go through the history without handling pages. `limit=0` for everything.

```python
photos = 0
async for old in bot.iter_history(conv_id, limit=200):
    photos += old["kind"] == "image"
```

#### `fetch_message`

A message as it is now, `None` if it's gone.

```python
now = await bot.fetch_message(msg)
if now:
    print(now["reactions"])
```

#### `get_message`

A message the bot has already seen, from its id. It doesn't ask TikTok.

```python
original = bot.get_message(msg["quoted_msg_id"])
if original:
    print(original["text"])
```

#### `get_messages`

The last messages the bot has saved, of one chat or of all.

```python
recent = bot.get_messages(conv_id, limit=50)
```

#### `fetch_history_raw`

The history as TikTok sends it, to study the protobuf.

```python
raw = await bot.fetch_history_raw(conv_id, count=5)
print(bot._proto_to_dict(raw))
```

</details>

<details>
<summary><b>Downloads</b></summary>

<br>

They return the bytes and a file name, or `None` if there is nothing to download.

#### `download`

The photo, sticker, video or post of a message.

```python
file = await bot.download(msg)
if file:
    data, name = file
    with open(name, "wb") as f:
        f.write(data)
```

#### `download_item`

A video from its id. Photo posts with several photos come in a zip.

```python
file = await bot.download_item("7123456789")
```

#### `download_music`

A sound.

```python
file = await bot.download_music("7016547803243022337")
```

#### `download_avatar`

The photo of a group, or of the other person in a private chat.

```python
file = await bot.download_avatar(conv_id)
file = await bot.download_avatar(user_id=user_id)
```

#### `download_background`

The background of a chat, or `None` if it has none.

```python
file = await bot.download_background(conv_id)
```

</details>

<details>
<summary><b>The bot itself</b></summary>

<br>

#### `status`

Which account it is and whether it is connected.

```python
status = bot.status()
print(status["session"], status["user_id"], status["connected"])
```

#### `add_listener`

Get every event in one function, as the API does. It isn't `async`.

```python
def listener(event, data):
    print(event, data)

bot.add_listener(listener)
```

#### `remove_listener`

Stop getting them.

```python
def listener(event, data):
    print(event)
    bot.remove_listener(listener)

bot.add_listener(listener)
```

#### `close_session`

Log out of TikTok and delete the saved session.

```python
await bot.close_session()
```

</details>

### Data

<details>
<summary><b><code>msg</code> fields</b></summary>

<br>

| Field | Description |
|---|---|
| `kind` | `text`, `video`, `photo` (post), `image`, `video_message`, `sticker`, `voice`, `call`, `music`, `profile`, `live`, `story`, `comment`, `card`, `poll`, `app_card` (streak pet...), `gif`, `group_invite`, `system`, `group_event`, `recalled` or `unsupported` |
| `text` | Message text |
| `sender_id` | Sender's user ID |
| `conv_id` | Conversation ID |
| `is_group` | `True` in group chats |
| `own` | `True` if the bot sent it (history and cache) |
| `time` | When it was sent, in ms |
| `server_id` | Message ID |
| `client_msg_id` | ID given by the sender's device |
| `msg_id` / `msg_type` | Position in the chat / message ID as a number (older names) |
| `awe_type` | TikTok's content type, see the table below |
| `video_id`, `video_creator` | Shared video or photo post |
| `image_url`, `image_key` | Photo and the key that decrypts it; `bot.download(msg)` does both |
| `video_url`, `video_duration` | Video recorded or sent from the gallery, and seconds. Live messages get the link a bit later: `bot.download(msg)` looks for it |
| `sticker_url`, `sticker_id` | Sticker or GIF |
| `sticker_card` | What `send_sticker` needs to send that sticker again |
| `visible_to`, `hidden_from` | User ids, in [whispers](#whispers) |
| `group_invite` | `{"invite_id", "conv_id", "name", "member_count", "avatar", "inviter"}` |
| `greeting_card_text`, `greeting_card_title`, `greeting_card_signature`, `greeting_card_design` | Greeting card |
| `voice_duration` | Voice note length. TikTok doesn't give the audio to the web client |
| `call_status`, `call_duration` | `ended`, `missed` (someone called and nobody answered), `cancelled` (the bot's account hung up before the answer) or `interrupted`, and seconds. It arrives when the call is over, not while it rings |
| `poll` | `{"id", "question", "options", "ends_at"}` |
| `group_event` | What happened, in `group_event` messages |
| `mentions`, `mentions_me`, `mentions_all` | Who is tagged |
| `quoted_msg_id`, `quoted_text`, `quoted_awe_type`, `quoted_video_id` | The message it replies to |
| `reactions` | `[{"emoji", "users"}]` |
| `proto` | Raw protobuf fields as a dict |

</details>

<details>
<summary><b>Message types (<code>awe_type</code>)</b></summary>

<br>

| Value | Type |
|---|---|
| `0` / `700` / `703` | Text / text / reply |
| `22` | Music |
| `25` | User profile |
| `40` | Video comment |
| `800` / `810` | Video / photo |
| `1021` | Live stream |
| `1025` | Story |
| `1802` | Photo |
| `1803` | Video (recorded or from the gallery) |
| `1805` | Sticker |
| `1813` | Voice note |
| `1814` | Greeting card |
| `1823` | Call |
| `1825` | Poll |
| `2000` | Interactive card (streak pet) |
| `502` | GIF |
| `1031xx` | Group event |
| `103301` | Group invitation |

</details>

<details>
<summary><b>Project structure</b></summary>

<br>

```
ReLttk/
├── main.py               entry point, accounts and console commands
├── console.py            what is typed in the terminal
├── client.py             WebSocket client, dispatch, cache, bot methods
├── social.py             bot methods for feeds, profiles, actions and LIVEs
├── apiserver.py          optional local HTTP + WebSocket API
├── qrlogin.py            QR login with 2FA, saved sessions
├── browsercookies.py     cookie import from local browsers
├── config.py
├── core/
│   ├── api.py            TikTok web endpoints (users, videos, search…)
│   ├── social.py         feeds, profiles, notifications, actions and stickers
│   ├── live.py           LIVEs and their chat
│   ├── im.py             messaging: frames, inbox, history, settings
│   ├── messages.py       protobuf messages to plain dicts
│   ├── media.py          photo decryption and video addresses
│   ├── upload.py         photo and video uploads
│   ├── http.py           cookies, device and signed requests
│   ├── pb.py             protobuf reader and writer
│   └── signer_client.py  request signing
├── signers/              compiled request signing module
├── plugins/              ping, info, react, menu, download, streak
├── tests/                offline tests (pytest)
└── session/              saved sessions (one JSON per account)
```

</details>

## Multiple accounts

Each account gets its own file in `session/` and they all run at the same time. Type `add` in the console to log in with another one.

> [!CAUTION]
> `session/` holds your login cookies. Never commit it or share it.

## Changelog

<img src="assets/whats-new.svg" alt="What's new: groups, media, streaks and a local API" width="100%">

### 2026-12-29

More of TikTok beyond the chats, and fewer empty answers.

| | |
|---|---|
| **LIVEs** | Follow the chat of a LIVE with `watch_live` and `on_live`, write in it, and get its streams and gifts. |
| **Feeds and profiles** | For You, Following, Friends, Explore, stories, followers, notifications, watch history and more searches. |
| **Actions** | Follow, like, save, comment, edit the profile, join groups by link and restore streaks. |
| **Stickers** | Search for any sticker and send it. |
| **Empty answers** | The bot gets a new token by itself, and has a second way for profiles, videos and user search. |
| **Regions** | Accounts from the United States and Europe use their own servers. |

The whole list is in [CHANGELOG.md](CHANGELOG.md).

### 2026-12-24

The biggest update so far: the messaging side was rewritten and the bot can do a lot more in chats and groups.

| | |
|---|---|
| **Local API** | `python main.py --api` opens an HTTP + WebSocket API protected by a token ([#3](https://github.com/Linkmail16/ReLttk-TikTok-Client-Bot/issues/3), thanks [@SeremTitus](https://github.com/SeremTitus)). |
| **Groups** | Create them, add and remove people, choose admins, rename, answer join requests, and `on_group_event` for everything that happens inside. |
| **Media** | Send photos and videos from your disk, GIFs, sounds, profiles and LIVEs. Download the photos and videos people send. |
| **Cards and pins** | Send greeting cards, pin and unpin messages and list the pinned ones. |
| **Streaks** | Days, time left and a warning before one is lost, plus the `/streak` command. |
| **Chats** | Mentions, pin, mute, message requests, mark as read, seen status and who is typing. |
| **Unsend that works** | `delete_message_everyone` really unsends and `delete_message` removes it on your side. |
| **Signing** | Updated to webmssdk 5.3.3 and checked byte by byte against tiktok.com. |

<details>
<summary><b>Fixed</b></summary>

<br>

| Area | What was wrong |
|---|---|
| **Shared videos** | The bot answered every shared video on its own. Now it only downloads when someone asks with `/dl` ([#4](https://github.com/Linkmail16/ReLttk-TikTok-Client-Bot/issues/4)). |
| **Chats** | `get_private_chats()` was always empty and `unread` counted every message in the chat. |
| **Groups** | Reactions and deletions were never detected. |
| **Downloads** | Videos failed with HTTP 403 when the main address was rejected. Now the mirrors are tried. |
| **Quoted messages** | `/dl` and `get_message()` couldn't find messages that had arrived live. |
| **Connection** | An error in one message dropped the connection, and TikTok's certificate wasn't verified. |
| **Login** | A failed login was retried in a loop, which got accounts rate limited. |
| **Privacy** | Error details and local file paths are no longer sent to the chat. |

</details>

<details>
<summary><b>Fixes after the release</b></summary>

<br>

| Area | What changed |
|---|---|
| **Accounts** | Each one has its own message cache, and scanning a QR with a different account no longer mixes them up. |
| **Startup** | The bot knows its own account without network, a damaged session file doesn't stop the others, and `nohup` works on Linux. |
| **Plugins** | `on_start` is cancelled and started again on every reconnection, so its loops don't pile up. |
| **Messages** | One with an unexpected format no longer breaks the chat list or the history. |
| **Local API** | Wrong ids and booleans are refused, and closing the bot with a dashboard connected takes a moment instead of a minute. |
| **Downloads** | Expired links are asked for again, and only public addresses are allowed. |
| **Console** | `cancel` leaves a login, and 2FA codes are no longer taken as commands. |

</details>

<details>
<summary><b>Upgrading from the previous version</b></summary>

<br>

Run `pip install -r requirements.txt` again, there are new dependencies. If you wrote your own plugins, check these:

| Before | Now |
|---|---|
| `send_message` returned right away | It waits for TikTok, returns `(server_id, client_id)` and raises `SendError` if the message is refused. `wait=0` skips the wait |
| `plugins/videodl.py`, `plugins/stickerdl.py` | `plugins/download.py`, and files go to `downloads/` |
| `core/proto.py` | `core/pb.py`, `core/im.py` and `core/messages.py` |
| Internal `50001` commands for group events | `on_group_event`, or messages with `kind` = `group_event` |
| Voice note downloads | Removed. TikTok doesn't give the audio to the web client, so it never worked |

</details>

<details>
<summary><b>2026-10-12</b></summary>

<br>

| | |
|---|---|
| **2FA** | QR login handles it when TikTok asks to verify your identity. |
| **History** | Paginated conversation history and a local SQLite cache of messages. |
| **Conversations** | List and filter groups and private chats. |
| **Cookies** | Log in from a cookies file or straight from your browser. |
| **Stickers** | `/dl` saves the sticker you reply to. |

</details>

Every change, one by one, is in [CHANGELOG.md](CHANGELOG.md).

## Disclaimer

> [!WARNING]
> ReLttk is an unofficial, reverse-engineered client. It is not affiliated with, endorsed by or connected to TikTok or ByteDance. Automating an account may go against TikTok's Terms of Service and can get it restricted. Use it at your own risk and on accounts you own.

## Contributing

This started as a personal project and is still early, so expect rough edges. Bug reports, fixes and new plugins are very welcome: open an issue or a pull request. Run the tests with `python -m pytest tests` (they don't touch TikTok).

If ReLttk is useful to you, a star helps other people find it.

## License

[MIT](LICENSE)
