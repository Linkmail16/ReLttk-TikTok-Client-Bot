import threading
import urllib.parse

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/150.0.0.0 Safari/537.36"
)

_SIGN_OPTS = dict(
    envcode=65, canvas=411533585, ubcode=8,
    version="5.3.3", scm_version="1.0.0.422",
)

_req_counter = {"total": 150, "enc": 37}
_counter_lock = threading.Lock()


def _next_req_counts() -> tuple[int, int]:
    with _counter_lock:
        _req_counter["total"] += 1
        _req_counter["enc"] += 1
        return _req_counter["total"], _req_counter["enc"]


def _get_signers():
    from ..signers.xdynosaur import pack as _a
    from ..signers.xgnarly import pack as _b
    return _a, _b


def _get_bogus():
    from ..signers.bogus import Signer
    return Signer


def _page_of(referer: str) -> str:
    u = urllib.parse.urlsplit(referer)
    return (u.netloc + (u.path or "/")) if u.netloc else "www.tiktok.com/"


def sign_full(params: str, body: str = "", ua: str = "", ms_token: str = "",
              referer: str = "https://www.tiktok.com/") -> tuple[str, str]:
    _a, _b = _get_signers()
    ua = ua or UA
    total_reqs, enc_reqs = _next_req_counts()
    opts = dict(_SIGN_OPTS, total_reqs=total_reqs, enc_reqs=enc_reqs)
    dyno = _a(qs=params, body=body, ua=ua, page=_page_of(referer), **opts)
    signed = (
        f"{params}&X-Dynosaur={urllib.parse.quote(dyno, safe='')}"
        f"&msToken={urllib.parse.quote(ms_token, safe='=')}"
    )
    gnarly = _b(qs=signed, body=body, ua=ua, **opts)
    return signed + "&X-Bogus=1", gnarly


def sign_query(params: str, body: str = "", ua: str = "", ms_token: str = "",
               referer: str = "https://www.tiktok.com/") -> str:
    signed, gnarly = sign_full(params, body, ua, ms_token, referer)
    return f"{signed}&X-Gnarly={urllib.parse.quote(gnarly, safe='')}"


def sign_bogus(params: str, ua: str = "") -> str:
    return _get_bogus().sign(params, ua or UA)


def sign_gnarly(query_string: str, body: str = "", ua: str = "") -> str:
    _, _b = _get_signers()
    total_reqs, enc_reqs = _next_req_counts()
    opts = dict(_SIGN_OPTS, total_reqs=total_reqs, enc_reqs=enc_reqs)
    return _b(qs=query_string, body=body, ua=ua or UA, **opts)


def sign_ws(stub_hex: str, bogus_index: int = 1) -> str:
    return _get_bogus().sign_ws(stub_hex, bogus_index)
