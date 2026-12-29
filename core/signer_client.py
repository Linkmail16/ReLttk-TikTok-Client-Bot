import pathlib
import random
import struct
import threading
import time
import urllib.parse

from . import wasm

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/150.0.0.0 Safari/537.36"
)

_MODULE = pathlib.Path(__file__).resolve().parent.parent / "signers" / "signer.wasm"
_ENVCODE, _UBCODE, _CANVAS = 65, 8, 411533585
_DYNOSAUR, _GNARLY, _SOCKET = 3, 4, 5

_req_counter = {"total": 150, "enc": 37}
_lock = threading.Lock()
_signer = None


def _ask(op: int, text: bytes, body: str = "", ua: str = "", page: str = "",
         total_reqs: int = 0, enc_reqs: int = 0, rnd: int = 0, ts: int = 0) -> str:
    global _signer
    request = struct.pack("<BBIiiiiq", op, rnd, ts or int(time.time()), _ENVCODE, _UBCODE, total_reqs, enc_reqs, _CANVAS)
    for field in (text, ua.encode(), body.encode(), page.encode()):
        request += struct.pack("<I", len(field)) + field
    with _lock:
        _signer = _signer or wasm.Module(_MODULE.read_bytes())
        at = _signer["room"](len(request))
        _signer.memory[at:at + len(request)] = request
        answer = _signer["run"](at, len(request))
        start, size = answer >> 32, answer & 0xFFFFFFFF
        return bytes(_signer.memory[start:start + size]).decode()


def _next_req_counts() -> tuple[int, int]:
    with _lock:
        _req_counter["total"] += 1
        _req_counter["enc"] += 1
        return _req_counter["total"], _req_counter["enc"]


def _page_of(referer: str) -> str:
    u = urllib.parse.urlsplit(referer)
    return (u.netloc + (u.path or "/")) if u.netloc else "www.tiktok.com/"


def sign_full(params: str, body: str = "", ua: str = "", ms_token: str = "",
              referer: str = "https://www.tiktok.com/") -> tuple[str, str]:
    ua = ua or UA
    total, enc = _next_req_counts()
    dyno = _ask(_DYNOSAUR, params.encode(), body, ua, _page_of(referer), total, enc)
    signed = (
        f"{params}&X-Dynosaur={urllib.parse.quote(dyno, safe='')}"
        f"&msToken={urllib.parse.quote(ms_token, safe='=')}"
    )
    gnarly = _ask(_GNARLY, signed.encode(), body, ua, "", total, enc)
    return signed + "&X-Bogus=1", gnarly


def sign_query(params: str, body: str = "", ua: str = "", ms_token: str = "",
               referer: str = "https://www.tiktok.com/") -> str:
    signed, gnarly = sign_full(params, body, ua, ms_token, referer)
    return f"{signed}&X-Gnarly={urllib.parse.quote(gnarly, safe='')}"


def sign_webcast(url: str, params: str, ms_token: str = "", body: str = "") -> str:
    total, enc = _next_req_counts()
    dyno = _ask(_DYNOSAUR, params.encode(), body, UA, "www.tiktok.com/", total, enc)
    signed = (f"{url}?{params}&msToken={urllib.parse.quote(ms_token, safe='=')}"
              f"&X-Dynosaur={urllib.parse.quote(dyno, safe='')}&X-Bogus=1")
    gnarly = _ask(_GNARLY, signed.encode(), body, UA, "", total, enc)
    return f"{signed}&X-Gnarly={urllib.parse.quote(gnarly, safe='')}"


def sign_gnarly(query_string: str, body: str = "", ua: str = "") -> str:
    total, enc = _next_req_counts()
    return _ask(_GNARLY, query_string.encode(), body, ua or UA, "", total, enc)


def sign_ws(stub_hex: str) -> str:
    return _ask(_SOCKET, bytes.fromhex(stub_hex), rnd=random.randrange(255))
