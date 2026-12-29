# Changelog

## 2026-12-29, LIVEs, feeds and actions

### Added
- LIVEs: `watch_live`, `stop_live`, `watched_lives` and the `on_live` hook for the chat, plus `get_live`, `get_lives`, `search_lives`, `get_gifts` and `send_live_comment`
- Feeds: `get_feed`, `get_following_feed`, `get_friends_feed`, `get_explore` and `get_explore_categories`
- Profiles: `get_followers`, `get_following_of`, `get_stories`, `get_story_users`, `get_artist_music` and `get_profile_stickers`
- The bot's own account: `get_notifications`, `get_notification_counts`, `get_liked_videos`, `get_saved_videos`, `get_saved_music`, `get_watch_history`, `get_comment_history`, `get_blocked` and `edit_profile`
- Actions: `follow_user`, `unfollow_user`, `like_video`, `save_video`, `save_music`, `post_comment`, `like_comment` and `delete_comment`
- `search_stickers`, whose results go straight to `send_sticker`, `search_photos`, `get_suggestions`, `get_replies` and `videos_available`
- `join_group` with a group link, `set_group_photo` and `restore_streak`
- All of it also in the API

### Changed
- `TikTokError` now has `EmptyResponse`, `CaptchaError` and `ApiError`, with TikTok's `code`

### Fixed
- When TikTok stopped accepting the `msToken`, everything that used it came back empty until the next login. Now the bot asks for a new one and tries again
- `get_user_videos` failed when TikTok cut the list of a profile. It has a second way to get them
- `get_profile` reads the profile page if the usual way fails
- `search_users` finds accounts even when TikTok doesn't answer that search
- `get_reposts` works with private accounts that let the bot see them
- Accounts from the United States and Europe were using the servers and the region of Latin America
- Some 1080p videos could download without sound
- `leave_group` failed with groups the bot was no longer in. Now it removes the chat that was left behind

## 2026-12-26, compiled signing

### Added
- `download_background`: the picture of a chat's background. Also in the API

### Changed
- The request signers are now one small compiled module, `signers/signer.wasm`, the same file for every system. `core/wasm.py` runs it in plain Python, so there is nothing else to install

### Fixed
- One of the counters in `X-Gnarly` didn't match what TikTok's website sends

## 2026-12-24, bubbles, banners and backgrounds

### Added
- Card designs: `normal`, `christmas`, `newyear`, `valentines` and `ramadan`
- `on_card_opened` hook and `card_opened` event in the API
- `ask_card`: sends a card and waits for the answer
- `generate_message` and `relay_message`: build any message from a short description or from its raw structure. What is wrong or missing gets fixed before sending. Also in the API
- `bubble` in `send_message`: any of TikTok's bubble styles, expired ones too. `get_bubbles` lists them and `msg["bubble"]` has the one of a received message
- `set_background`: put or remove the background of a chat
- `send_banner`: a card with your own title, subtitle and pictures
- `send_comment` and `send_pet_invite`
- `last_seen`: the last time someone wrote, reacted, read or typed in a chat with the bot. It isn't TikTok's online status. Also in the API

### Fixed
- `send_music` always showed "0 videos"

## 2026-12-24, cards again

### Fixed
- `send_card` and received cards had the title and the text swapped: the text went in the small line at the top, cut short, and the title in the middle

## 2026-12-24, whispered answers

### Added
- `send_message(..., whisper=True)` answers only the person who wrote. `/menu`, `/info` and `/streak` use it in groups
- `set_join_approval`: whether new people need to be approved to join a group. Also in the API
- `send_reaction` takes a list of emojis
- The login shows a short link next to the QR, to open it on the phone instead of scanning

### Fixed
- `create_group` says in the log who couldn't be added

## 2026-12-24, whispers

### Added
- Whispers: `visible_to` and `hidden_from` in all the `send_` methods, for messages in a group that only some people see
- `send_sticker`: send again any sticker the bot has received
- `send_group_invite`: the invitation card of a group, from its link
- `get_readers`: who has read a message, in groups too
- `get_subtitles`, `translate`, `search_videos`, `get_reposts`, `get_hashtag_videos` and `get_sound_videos`
- `blocked_me`: whether someone blocked the bot's account

### Fixed
- A message TikTok accepts but hides from everyone else was reported as sent. Now it raises `SendError`
- When TikTok delivers the same message twice, plugins only get it once

## 2026-12-24, helpers

### Added
- `wait_for_message`: ask something and wait for the answer
- `iter_history`: go through a whole chat without handling pages
- `get_unread` and `mark_all_read`
- `get_chat_by_username` and `is_admin`
- `get_user_videos`, `get_comments` and `download_music`
- `send_video_url`: share a video from its link, short ones too
- The same in the API, except `wait_for_message`, `iter_history` and `is_admin`

## 2026-12-24, photos

### Added
- `download_avatar`: the photo of a group, of the other person in a private chat, or of any user. Also in the API

### Fixed
- `avatar` was always empty in private chats

## 2026-12-24, calls

### Added
- `on_call` hook and `call` event in the API, for the calls the bot gets and the ones its account makes

### Fixed
- A call to the bot that nobody answered had `call_status` = `cancelled`. Now it is `missed`, and `cancelled` is only for the calls its own account makes

## 2026-12-24, polls

### Added
- `send_poll`, also in the API. It is only visual for now: the poll shows up in the chat, but votes don't count

## 2026-12-24, cards and pins

### Added
- `send_card`: greeting cards with a title, a text and a signature
- `pin_message`, `unpin_message` and `get_pinned_messages`, in private chats and groups
- The same in the API: `card` in `/api/messages/send`, `/api/messages/pin` and `/api/messages/pinned`

### Fixed
- Greeting cards showed their title instead of their text

## 2026-12-24, fixes

### Added
- `cancel` console command, to leave a login started with `add`
- `send_photo` and `send_video_file` also take a `pathlib.Path`

### Changed
- Each account has its own message cache. Private chats saved by older versions are kept, groups are loaded again
- `on_start` is cancelled when the connection drops, so a loop inside it doesn't pile up after every reconnection
- Booleans in the API must be `true` or `false`: `"false"` as text used to count as yes
- `python main.py browser` asks you to close the browser instead of closing it by force
- Downloads only go to public https addresses, up to 200 MB, and are only cut when they stall

### Fixed
- A negative id sent to the API froze every account
- Starting without network left the bot not knowing its own account, so plugins got its own messages
- With several accounts, one could read the other's cached messages or fail to unsend its own
- Scanning a QR with a different account mixed them up, and `close` could log out the wrong one
- The QR login retried without pause when there was no network
- A damaged session file stopped every account from starting
- One message with an unexpected format broke the chat list and the history
- Ordinary messages could pass for group events
- A message request that couldn't be accepted was never tried again, and accepting one by hand left the chat half open
- Messages of the same chat could reach plugins out of order while its request was being accepted
- A locked message cache lost incoming messages
- A plugin file that disappeared while reloading dropped the connection
- A refused message could be blamed on another one sent at the same time
- Expired photo and video links are asked for again, and photo posts use the mirrors
- Half an emoji in a message stopped the API's events, and `stop` followed by `start` left the account off
- Closing the bot took up to a minute with a dashboard connected
- `streak_expiring` didn't reach API clients
- The console took the 2FA code meant for the login
- `nohup` closed the bot on Linux, and Ctrl+C waited for Enter
- Cookies from other sites were imported and sent to TikTok. Files with a BOM or in UTF-16 work now
- Firefox logins are found while Firefox is open

### Security
- Session files are written in one go and only your user can read them (Linux and macOS)
- `cookies*.json` and `cookies*.txt` are ignored by git

## 2026-12-24

### Added
- Local HTTP + WebSocket API (`python main.py --api`): sessions, conversations, history, sending, reactions, downloads and real-time events, protected by a token (#3, thanks @SeremTitus for the idea and the prototype)
- Groups: `on_group_event` hook (created, added, joined, join requests, removed, left, admin, demoted, owner, renamed, photo, description, background, settings...), `get_group` with description, owner, the bot's role, creation date and member limit, and members sorted by role with their avatar
- Sending photos (`send_photo`) and videos (`send_video_file`) from your disk, GIFs (`send_gif`) and sounds (`send_music`)
- `get_following`, `fetch_message`, `get_chat_with` and `delete_conversation`
- Group management: `create_group`, `add_members`, `remove_members`, `set_admin`, `transfer_group`, `edit_group` (name and description), `set_group_nickname`, `leave_group`, `dissolve_group`, `get_join_requests` and `answer_join_request`. `read_group_link` tells which group an invite link belongs to
- Mentions: `mentions`, `mentions_me` and `mentions_all` in messages, and `send_message(..., mentions={name: uid})` to tag people or the whole group
- `on_pin` hook for pinned messages
- `get_conversation` reads one chat without loading the whole inbox, `who_is_typing` tells who is writing
- Names, members, pinned, muted and unread stay up to date when they change from the phone or by other people
- Hooks `on_typing`, `on_read`, `on_streak` and `on_streak_expiring`
- Streaks: days, level, whether today is done and time left, updated in real time, plus the `/streak` command
- Conversations include `starred`, `blocked`, `streak` and `last_message`
- `on_delete` gets the message that was unsent, if it was in the cache
- Bot methods: `send_typing`, `mark_read`, `get_read_index`, `send_profile`, `get_requests`, `accept_request`, `get_group_members`, `set_pinned`, `set_muted`, `unblock_user`, `get_streaks`, `get_streak`, `is_seen`, `send_live`, `get_profile`, `search_users`, `is_live`, `download_item`, `fetch_history_page`
- Polls (with an `on_poll_vote` hook), GIFs, group invitations and streak pet invitations are decoded
- Photos and videos sent in chats: decoded and downloaded by `bot.download(msg)`, photos also decrypted. Photo posts can be downloaded too
- `msg` fields: `kind`, `server_id`, `client_msg_id`, `own`, `time`, `reactions`, `content`, `image_*`, `call_*`, `profile_username`
- System messages now have text
- 2FA: choose between SMS, email or password, and ask for the code again
- `AUTO_ACCEPT_REQUESTS` in `config.py`
- `python main.py cookies` also takes a `name=value; name=value` line, and imported sessions are saved under the account's username
- Offline test suite in `tests/`

### Changed
- Request signing updated to webmssdk 5.3.3, checked byte by byte against signatures made by tiktok.com
- `send_message`, `send_video` and `send_profile` wait for TikTok's confirmation (5 s at most, `wait=0` to skip it), return `(server_id, client_id)` and raise `SendError` when TikTok refuses the message
- `delete_message_everyone` really unsends the message (only the bot's own, up to 24 h) and `delete_message` removes it on your side. Both update the local cache and raise an error if TikTok refuses
- Reactions, typing and read receipts are not sent to message requests that haven't been accepted
- History messages have the same fields as live ones: `msg_id` is the position in the chat and `server_id` / `msg_type` the message ID
- `on_typing` fires when someone starts and stops, not every few seconds
- Group events come from TikTok's own notices (`kind` = `group_event`) instead of the internal `50001` commands. `group_added` and `group_removed` keep working
- Each account connects with its own device id instead of a token shared by everyone
- `plugins/videodl.py` and `plugins/stickerdl.py` are now `plugins/download.py`, and files go to `downloads/`
- `core/proto.py` was replaced by `core/pb.py`, `core/im.py` and `core/messages.py`
- New dependencies: `curl_cffi` and `aiohttp`. `stealth-requests` is gone

### Fixed
- The bot answered every shared video with "downloading..." and errors nobody asked for. Now it only downloads when someone replies with `/dl` (#4)
- Error details and local file paths are no longer sent to the chat
- `get_conversations()` only returned groups, so `get_private_chats()` was always empty
- `unread` was the total number of messages in the chat
- Reactions and deletions in groups were never detected
- `/dl` and `get_message()` couldn't find quoted messages that had arrived live
- Video downloads failed with HTTP 403 when TikTok rejected the main address; now the mirrors are tried
- `get_item()`, `get_music()` and downloads ignored the session's cookies
- An error in one message, or an `on_start` that finished, dropped the connection
- Reconnecting waits longer after each failure instead of retrying every 5 s
- The WebSocket connection didn't verify TikTok's certificate
- `stop` with saved accounts restarted them a few seconds later
- Without a terminal (service, `nohup`) the console loop used 100% CPU
- A failed login is not retried in a loop, which got accounts rate limited

### Removed
- Voice note downloads: TikTok doesn't give the audio to the web client, so it never worked

## 2026-10-12

### Added
- `qrlogin.py`: 2FA support for QR login, now handles it when TikTok asks to verify your identity
- `client.py`: Message database (SQLite) — persists received messages locally, max 1000 entries
  - `_init_msg_db()`, `_store_msg()`, `get_message()`, `get_messages()`
- `client.py`: Conversation history API
  - `fetch_history()`, `fetch_history_raw()`, `_parse_history_response()`, `_parse_history_msg()`
- `client.py`: `_proto_to_dict()` — converts raw protobuf bytes to dict for inspection
- `client.py`: `get_conversations()`, `get_groups()`, `get_private_chats()` — list and filter conversations
- `client.py`: `download(msg)` — downloads stickers, videos and voice messages
- `core/api.py`: `_fetch_inbox()`, `_parse_inbox()`, `get_conversations()` — inbox fetch with full conversation metadata (name, is_group, unread, member_count, avatar)
- `core/api.py`: `get_conversation_history()` — paginated history fetch with cursor support
- `core/api.py`: `_varint()`, `_pb_varint()`, `_pb_bytes()`, `_pb_str()` — protobuf encoding helpers
- `plugins/stickerdl.py`: `/dl` command to download quoted stickers, saves to `stickers/`
- `main.py`: `cookies <path>` argument — import cookies from JSON file
- `main.py`: `browser <name>` argument — import cookies from browser (Chrome, Firefox, etc.)
- `browsercookies.py`: helper to extract TikTok cookies from local browser storage

### Changed
- `client.py`: Sticker log now shows type — `(animated)` for `sticker_type=9`, `(static)` for others
- `core/api.py`: Rewrote `get_group_names()` — was broken (wrong payload + wrong parser), now delegates to `_fetch_inbox()` + `_parse_inbox()`
- `client.py`: `_dispatch()` now calls `_store_msg()` to persist messages as they arrive
- `client.py`: `get_group_name()` — no longer stays stuck on loaded=True if the result was empty; retries on next message
- `client.py`: `send_message()` now logs sent messages
- `client.py`: `_parse()` — now also extracts `sticker_url`, `quoted_sticker_url`, `quoted_sticker_id`
- `plugins/videodl.py`: Added group chat support — retrieves quoted video from message cache
- `core/__init__.py`: Added exports `get_conversation_history`, `get_conversations_api`

### Fixed
- `qrlogin.py`: login used to hang after verifying the 2FA code because `check_qrconnect` wasn't sending cookies and tickets TikTok expects by then
- `core/signer_client.py`: fixed wrong signing constants that made TikTok silently reject the 2FA code request
- `qrlogin.py`: a failed 2FA attempt no longer regenerates the QR instantly and keeps retrying with the same fingerprint, it just stops and asks to wait
- `core/api.py`: `get_item_detail()` and `get_music_detail()` were broken, both depended on an external `ttsigner` folder that doesn't exist in this repo; now sign with `core/signer_client.py` like everything else
- `client.py`: `_sent_echo` (tracks your own sent messages) was never cleaned up and grew forever; now capped at 1000 like the message DB
