import hashlib
import html
import re

from . import http


def decrypt(key_hex: str, data: bytes) -> bytes:
    from Crypto.Cipher import AES
    key = bytes.fromhex(key_hex)
    if len(key) != 32 or len(data) < 28:
        raise ValueError("invalid key or encrypted file")
    return AES.new(key, AES.MODE_GCM, nonce=data[:12]).decrypt_and_verify(data[12:-16], data[-16:])


def fetch_image(url: str, key_hex: str, own_uid: str, cookies: dict) -> bytes:
    status, _, body = http.download(url, {
        "Origin":         "https://www.tiktok.com",
        "Sec-Fetch-Site": "same-site",
        "X-User":         hashlib.md5(own_uid.encode()).hexdigest(),
        "mint-token":     "8a8a1162ec959995aa156772a5ce52b3",
    }, cookies)
    if status != 200:
        raise http.TikTokError(f"photo download: HTTP {status}")
    return decrypt(key_hex, body) if key_hex else body


def image_extension(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp":
        return "heic"
    return "gif" if data[:4] == b"GIF8" else "bin"


def subtitle_text(vtt: str) -> str:
    lines = []
    for line in vtt.replace("\r", "").split("\n"):
        line = html.unescape(re.sub(r"<[^>]+>", "", line)).strip()
        if not line or line.startswith(("WEBVTT", "NOTE")) or "-->" in line or line.isdecimal():
            continue
        if not lines or lines[-1] != line:
            lines.append(line)
    return "\n".join(lines)


def audio_extension(data: bytes) -> str:
    return "m4a" if data[4:8] == b"ftyp" else "mp3"


def video_urls(video: dict) -> list[str]:
    variants = sorted(video.get("bitrateInfo") or [], key=lambda b: (b.get("CodecType") != "h264", -(b.get("Bitrate") or 0)))
    urls = [video.get("playAddr", "")]
    for v in variants:
        urls += (v.get("PlayAddr") or {}).get("UrlList") or []
    return list(dict.fromkeys(u for u in urls if u))
