import asyncio
import json
import os
import urllib.request
import uuid

UPLOAD_URL = ""

_SAVE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "downloads")


def _upload(data: bytes, filename: str) -> str:
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(UPLOAD_URL, data=body, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Accept":       "application/json",
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())["url"]


def _save(data: bytes, filename: str):
    os.makedirs(_SAVE_DIR, exist_ok=True)
    with open(os.path.join(_SAVE_DIR, os.path.basename(filename)), "wb") as f:
        f.write(data)


async def _fetch(bot, msg):
    if msg["quoted_video_id"]:
        return await bot.download_item(msg["quoted_video_id"])
    quoted = bot.get_message(msg["quoted_msg_id"])
    if not quoted:
        await bot.fetch_history_page(msg["conv_id"], count=50)
        quoted = bot.get_message(msg["quoted_msg_id"])
    return await bot.download(quoted) if quoted else None


async def on_message(bot, msg):
    if msg["text"].strip().lower() != "/dl":
        return
    if not msg["quoted_msg_id"]:
        await bot.send_message(text="reply to a video, photo or sticker with /dl", msg=msg)
        return

    await bot.send_reaction(msg=msg, emoji="✍️")
    try:
        result = await _fetch(bot, msg)
        if not result:
            answer = "there is nothing to download in that message"
        elif UPLOAD_URL:
            answer = await asyncio.to_thread(_upload, *result)
        else:
            await asyncio.to_thread(_save, *result)
            answer = f"saved: {result[1]}"
    except Exception as e:
        print(f"[download] {type(e).__name__}: {e}")
        answer = "couldn't download it, try again later"
    finally:
        await bot.remove_reaction(msg=msg, emoji="✍️")
    await bot.send_message(text=answer, msg=msg)
