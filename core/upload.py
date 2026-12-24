import datetime
import hashlib
import hmac
import json
import os
import urllib.parse
import uuid
import zlib

from . import http, im
from .pb import f_bytes, f_kv, f_str, f_varint, parse

_REGION = "ap-singapore-1"
_IMAGE, _VIDEO = 1, 2


def image_size(data: bytes) -> tuple[int, int]:
    width, height = _image_size(data)
    if not width or not height:
        raise ValueError("the image is damaged")
    return width, height


def _image_size(data: bytes) -> tuple[int, int]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:4] == b"GIF8":
        return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        if data[12:16] == b"VP8X":
            return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
        if data[12:16] == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return 1 + (bits & 0x3FFF), 1 + (bits >> 14 & 0x3FFF)
        if data[12:16] == b"VP8 ":
            return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
    if data[:2] == b"\xff\xd8":
        pos = 2
        while pos + 9 < len(data) and data[pos] == 0xFF:
            if data[pos + 1] == 0xFF:
                pos += 1
                continue
            marker, size = data[pos + 1], int.from_bytes(data[pos + 2:pos + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(data[pos + 7:pos + 9], "big"), int.from_bytes(data[pos + 5:pos + 7], "big")
            pos += 2 + size
    raise ValueError("unsupported image, use JPEG, PNG, WebP or GIF")


def _encrypt(data: bytes) -> tuple[bytes, str]:
    from Crypto.Cipher import AES
    key, nonce = os.urandom(32), os.urandom(12)
    body, tag = AES.new(key, AES.MODE_GCM, nonce=nonce).encrypt_and_digest(data)
    return nonce + body + tag, key.hex()


def _upload_settings(cookies: dict, kind: int) -> dict:
    r = im.im_post("/v1/media/upload_config", 2059, b"", cookies)
    c = next((c for c in map(parse, r.all(1)) if c.int(1) == kind), None)
    if not c:
        raise http.TikTokError("TikTok doesn't let this account upload files")
    return {"space": c.str(2), "host": c.str(3), "access": c.str(6), "token": c.str(7), "secret": c.str(8)}


def _signed(method: str, settings: dict, service: str, query: dict, body: bytes = b"") -> dict:
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    qs = "&".join(f"{k}={urllib.parse.quote(v, safe='-_.~')}" for k, v in sorted(query.items()))
    digest = hashlib.sha256(body).hexdigest()
    headers = {"x-amz-date": now, "x-amz-security-token": settings["token"]}
    if body:
        headers["x-amz-content-sha256"] = digest
    names = ";".join(sorted(headers))
    canonical = "\n".join([method, "/", qs, "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), names, digest])
    scope = f"{now[:8]}/{_REGION}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", now, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + settings["secret"]).encode()
    for part in scope.split("/"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={settings['access']}/{scope}, "
                                f"SignedHeaders={names}, Signature={signature}")
    status, _, raw = http.request(method, f"https://{settings['host']}/?{qs}", headers, body or None)
    try:
        result = json.loads(raw).get("Result")
    except ValueError:
        result = None
    if status != 200 or not result:
        raise http.TikTokError(f"upload refused: HTTP {status}")
    return result


def _store(host: str, store: dict, data: bytes):
    status, _, raw = http.request("POST", f"https://{host}/upload/v1/{store['StoreUri']}", {
        "Authorization": store["Auth"], "Content-CRC32": f"{zlib.crc32(data):08x}",
        "Content-Type":  "application/octet-stream",
    }, data, timeout=600)
    if status != 200 or b'"code":2000' not in raw.replace(b" ", b""):
        raise http.TikTokError(f"upload failed: HTTP {status}")


def upload_photo(data: bytes, cookies: dict) -> dict:
    width, height = image_size(data)
    encrypted, key = _encrypt(data)
    settings = _upload_settings(cookies, _IMAGE)
    base = {"Version": "2018-08-01", "ServiceId": settings["space"]}
    address = _signed("GET", settings, "imagex", {
        **base, "Action": "ApplyImageUpload", "FileSize": str(len(encrypted)), "s": uuid.uuid4().hex[:10],
    })["UploadAddress"]
    store = address["StoreInfos"][0]
    _store(address["UploadHosts"][0], store, encrypted)
    _signed("POST", settings, "imagex", {**base, "Action": "CommitImageUpload"},
            json.dumps({"SessionKey": address["SessionKey"]}).encode())
    return {"uri": store["StoreUri"], "key": key, "width": width, "height": height, "size": len(encrypted)}


def upload_video(data: bytes, cookies: dict) -> dict:
    settings = _upload_settings(cookies, _VIDEO)
    base = {"Version": "2020-11-19", "SpaceName": settings["space"]}
    node = _signed("GET", settings, "vod", {
        **base, "Action": "ApplyUploadInner", "FileType": "video", "IsInner": "1", "FileSize": str(len(data)),
        "s": uuid.uuid4().hex[:10],
    })["InnerUploadAddress"]["UploadNodes"][0]
    _store(node["UploadHost"], node["StoreInfos"][0], data)
    result = _signed("POST", settings, "vod", {**base, "Action": "CommitUploadInner"}, json.dumps({
        "SessionKey": node["SessionKey"],
        "Functions": [{"name": "Snapshot", "input": {"SnapshotTime": 0, "SkipBlackDetect": True}}],
    }).encode())["Results"][0]
    meta = result.get("VideoMeta") or {}
    if meta.get("FileType") != "video" or not result.get("PosterUri"):
        raise ValueError("TikTok doesn't recognize the file as a video, use MP4 (H.264)")
    return {"vid": result["Vid"], "cover": result["PosterUri"], "width": int(meta["Width"]), "height": int(meta["Height"]),
            "ms": int(float(meta["Duration"]) * 1000), "codec": meta.get("Codec", ""), "size": len(data)}


def video_body(conv_id: str, short_id: int, video: dict, client_id: str) -> bytes:
    size = f_varint(1, video["width"]) + f_varint(2, video["height"])
    file = f_str(1, video["vid"]) + f_varint(2, 0) + f_bytes(3, f_str(1, video["cover"])) + f_bytes(6, size)
    card = f_bytes(1, file) + f_bytes(200, f_bytes(1, f_str(1, video["vid"])))
    media = (f_varint(1, _VIDEO) + f_str(2, video["vid"]) + f_bytes(10, (
        size + f_varint(3, video["ms"]) + f_varint(4, video["size"]) + f_str(5, "video.mp4") + f_str(6, video["codec"]))))
    return (im._send_body(conv_id, short_id, "", 1803, client_id) + f_bytes(13, f_bytes(5, card)) +
            f_str(14, "private_video") + f_bytes(17, media))


def photo_body(conv_id: str, short_id: int, photo: dict, client_id: str) -> bytes:
    size = f_varint(1, photo["width"]) + f_varint(2, photo["height"])
    image = f_str(1, photo["uri"]) + f_bytes(5, size) + f_str(6, photo["key"])
    extra = {"image_width": photo["width"], "image_height": photo["height"], "decrypt_key": photo["key"],
             "effect_ids": "", "is_dm_text_icon": "0", "has_text": "0"}
    preview = b"".join(f_bytes(n, f_str(1, t)) for n, t in ((1, "You sent a 📷"), (2, "Sent a 📷"), (3, "[photo]")))
    card = (f_bytes(1, image) + f_bytes(2, image) + f_bytes(3, preview) +
            f_bytes(5, f_bytes(1, f_bytes(5, size) + f_varint(7, 3))) +
            f_bytes(200, f_bytes(1, f_str(1, "") + b"".join(f_kv(2, k, str(v)) for k, v in extra.items()))))
    media = (f_varint(1, _IMAGE) + f_str(2, photo["uri"]) + f_str(3, photo["key"]) +
             f_bytes(10, size + f_varint(4, photo["size"])))
    return im._send_body(conv_id, short_id, "", 1802, client_id) + f_bytes(13, f_bytes(4, card)) + f_bytes(17, media)
