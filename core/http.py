import base64
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import config
from .signer_client import UA, sign_query, sign_webcast

try:
    from curl_cffi import CurlOpt, requests as _curl
except ImportError:
    _curl = None

WEB = "https://www.tiktok.com"
APP = "https://api16-normal-c-useast1a.tiktokv.com"
BROWSER_VERSION = UA.split("/", 1)[1]
MAX_DOWNLOAD = 200 * 2**20
_REDIRECTS = (301, 302, 303, 307, 308)
_LOCAL_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16",
    "::/127", "fe80::/10",
)]

_known_devices: dict[str, str] = {}
_known_servers: dict[str, dict] = {}
_SERVERS_FRESH, _SERVERS_RETRY = 3 * 24 * 3600, 600
_SERVER_DOMAINS = ("tiktok.com", "tiktokv.com", "tiktokv.us", "tiktokw.us", "tiktokv.eu", "tiktokw.eu")
_SERVERS = {
    "rest":   ("https://im-api-sg.tiktok.com", "wss://im-ws-sg.tiktok.com/ws/v2", "https://webcast.tiktok.com"),
    "us":     ("https://im-api.tiktok.com", "wss://im-ws.tiktok.com/ws/v2", "https://webcast.us.tiktok.com"),
    "europe": ("https://im-api.tiktok.com", "wss://im-ws.tiktok.com/ws/v2", "https://webcast.tiktok.com"),
}
_DATA_CENTERS = {"useast5": "us", "useast8": "us", "ie": "europe", "no1a": "europe",
                 "useast2a": "europe", "useast2b": "europe", "useastred": "europe"}


class TikTokError(RuntimeError):
    pass


class EmptyResponse(TikTokError):
    pass


class CaptchaError(TikTokError):
    pass


class ApiError(TikTokError):
    def __init__(self, message: str, code: int = 0):
        super().__init__(message)
        self.code = code


def cookie_str(cookies: dict) -> str:
    pairs = []
    for k, v in dict(cookies or {}).items():
        if k.startswith("_meta") or not isinstance(v, str):
            continue
        pairs.append(f"{k}={v}".encode("ascii", "ignore").decode())
    return "; ".join(pairs)


def register_device(cookies: dict, device_id: str):
    if cookies.get("sessionid") and device_id:
        _known_devices[cookies["sessionid"]] = str(device_id)


def device_id_for(cookies: dict | None) -> str:
    session = (cookies or {}).get("sessionid", "")
    if session in _known_devices:
        return _known_devices[session]
    if config.DEVICE_ID:
        return config.DEVICE_ID
    seed = own_uid_from_cookies(cookies) or session or "relttk"
    digest = int(hashlib.sha256(seed.encode()).hexdigest(), 16)
    return "7" + str(digest % 10**18).zfill(18)


def own_uid_from_cookies(cookies: dict | None) -> str:
    raw = urllib.parse.unquote((cookies or {}).get("multi_sids", ""))
    uid = raw.split(":", 1)[0]
    return uid if uid.isdigit() else ""


def ms_token(cookies: dict) -> str:
    return cookies.get("msToken", "") or config.MSG_SDK_MS_TOKEN or ""


def verify_fp(cookies: dict) -> str:
    return cookies.get("s_v_web_id", "") or config.VERIFY_FP or ""


def region_of(cookies: dict | None) -> str:
    cookies = cookies or {}
    found = cookies.get("store-country-code", "") or _known_servers.get(cookies.get("sessionid", ""), {}).get("region", "")
    return found.upper() if re.fullmatch("[A-Za-z]{2}", found) else "CO"


def _guess_servers(cookies: dict) -> dict:
    center = cookies.get("tt-target-idc", "")
    place = _DATA_CENTERS.get(center, "rest")
    if not center and cookies.get("store-country-code", "").upper() == "US":
        place = "us"
    return dict(zip(("im_api", "im_ws", "webcast"), _SERVERS[place]))


def servers(cookies: dict | None) -> dict:
    cookies = cookies or {}
    return {**_guess_servers(cookies), **_known_servers.get(cookies.get("sessionid", ""), {}).get("servers", {})}


def is_server(url: str, scheme: str) -> bool:
    if not isinstance(url, str) or not re.fullmatch(scheme + r"://[A-Za-z0-9.-]+(/[A-Za-z0-9._/-]*)?", url):
        return False
    host = urllib.parse.urlsplit(url).hostname or ""
    return any(host == d or host.endswith("." + d) for d in _SERVER_DOMAINS)


def servers_in_page(page: bytes) -> dict | None:
    scope = page_data(page)
    domains = (scope.get("webapp.biz-context") or {}).get("domains") or {}
    found = {}
    for key, name, scheme in (("im_api", "imApi", "https"), ("im_ws", "imFrontier", "wss"), ("webcast", "webcastApi", "https")):
        url = domains.get(name)
        if not url and key == "webcast":
            continue
        if not is_server(url, scheme):
            return None
        found[key] = url.rstrip("/")
    return {"servers": found, "region": str((scope.get("webapp.app-context") or {}).get("region") or "")}


def learn_servers(cookies: dict) -> bool:
    session = cookies.get("sessionid", "")
    known, now = _known_servers.get(session, {}), time.time()
    if not session or now < known.get("next", 0):
        return bool(known.get("servers"))
    _known_servers[session] = {**known, "next": now + _SERVERS_RETRY}
    found = servers_in_page(html_page(f"{WEB}/foryou", cookies))
    if not found:
        return bool(known.get("servers"))
    _known_servers[session] = {**found, "next": now + _SERVERS_FRESH}
    return True


def is_tiktok_url(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and any(host == d or host.endswith("." + d) for d in ("tiktok.com", "tiktokv.com"))


def _check_public(url: str):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise TikTokError("download refused: not an https address")
    try:
        found = {info[4][0] for info in socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        return
    for address in found:
        ip = ipaddress.ip_address(address.split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if any(ip in net for net in _LOCAL_NETS):
            raise TikTokError("download refused: the address is inside the local network")


def download(url: str, headers: dict | None = None, cookies: dict | None = None) -> tuple[int, dict, bytes]:
    for _ in range(6):
        status, out, data = request("GET", url, headers, cookies=cookies if is_tiktok_url(url) else None,
                                    timeout=600, public=True)
        if status not in _REDIRECTS or not out.get("location"):
            return status, out, data
        url = urllib.parse.urljoin(url, out["location"])
    raise TikTokError("download failed: too many redirects")


def _urllib_request(method: str, url: str, headers: dict, body: bytes | None, timeout: float, public: bool):
    cookie = headers.pop("Cookie", "")
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    if cookie:
        req.add_unredirected_header("Cookie", cookie)
    opener = urllib.request.build_opener(*([_NoRedirect] if public else []))
    try:
        try:
            resp = opener.open(req, timeout=min(timeout, 30))
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            data = resp.read(MAX_DOWNLOAD + 1)
            if len(data) > MAX_DOWNLOAD:
                raise TikTokError("the file is too big")
            return resp.status, data, resp.headers
    except http.client.HTTPException as e:
        raise TikTokError(f"connection cut: {type(e).__name__}") from None


def request(method: str, url: str, headers: dict | None = None, body: bytes | None = None,
            cookies: dict | None = None, timeout: float = 15, public: bool = False) -> tuple[int, dict, bytes]:
    if public:
        _check_public(url)
    h = {
        "User-Agent":      UA,
        "Accept":          "*/*",
        "Accept-Language": "es-US,es-419;q=0.9,es;q=0.8",
        "Referer":         WEB + "/",
        "Sec-Fetch-Mode":  "cors",
        "Sec-Fetch-Dest":  "empty",
        "Sec-Fetch-Site":  "same-origin",
    }
    h.update(headers or {})
    if cookies:
        h["Cookie"] = cookie_str(cookies)
    if _curl:
        limits = {CurlOpt.LOW_SPEED_LIMIT: 1000, CurlOpt.LOW_SPEED_TIME: 30 if public else 120,
                  CurlOpt.MAXFILESIZE_LARGE: MAX_DOWNLOAD}
        r = _curl.request(method, url, headers=h, data=body, timeout=timeout, allow_redirects=not public,
                          impersonate="chrome", default_headers=False, curl_options=limits)
        status, data = r.status_code, r.content
        out = {k.lower(): v for k, v in r.headers.items()}
        given = r.cookies.get_dict()
    else:
        status, data, raw = _urllib_request(method, url, h, body, timeout, public)
        out = {k.lower(): v for k, v in raw.items()}
        given = dict(c.split(";")[0].split("=", 1) for c in raw.get_all("Set-Cookie") or [] if "=" in c.split(";")[0])
    if cookies is not None:
        fresh = {"msToken": out.get("x-ms-token") or given.get("msToken"), "tt_csrf_token": given.get("tt_csrf_token")}
        cookies.update({k: v for k, v in fresh.items() if v})
        if given.get("ttwid"):
            cookies.setdefault("ttwid", given["ttwid"])
    return status, out, data


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def redirect_of(url: str) -> str:
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=10):
            return ""
    except urllib.error.HTTPError as e:
        return urllib.parse.urljoin(url, e.headers.get("Location", "")) if e.code in _REDIRECTS else ""


def _param(value) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def web_query(cookies: dict, extra: dict | None = None) -> str:
    params = {
        "WebIdLastTime": "1777359527", "aid": "1988", "app_language": "es",
        "app_name": "tiktok_web", "browser_language": "es-US", "browser_name": "Mozilla",
        "browser_online": "true", "browser_platform": "Win32",
        "browser_version": BROWSER_VERSION, "channel": "tiktok_web",
        "cookie_enabled": "true", "data_collection_enabled": "true",
        "device_id": device_id_for(cookies), "device_platform": "web_pc",
        "focus_state": "true", "from_page": "user", "history_len": "2",
        "is_fullscreen": "false", "is_page_visible": "true",
        "odinId": own_uid_from_cookies(cookies), "os": "windows",
        "priority_region": region_of(cookies), "referer": "", "region": region_of(cookies),
        "screen_height": "1080", "screen_width": "1920", "tz_name": "America/Bogota",
        "user_is_login": "true", "verifyFp": verify_fp(cookies), "webcast_language": "es",
    }
    params.update(extra or {})
    return "&".join(f"{k}={urllib.parse.quote(_param(v), safe='')}" for k, v in sorted(params.items()) if v is not None)


def _wants_captcha(headers: dict) -> bool:
    return bool(headers.get("x-vc-bdturing-parameters") or headers.get("bdturing-verify"))


def _json(status: int, headers: dict, body: bytes, path: str) -> dict:
    if _wants_captcha(headers):
        raise CaptchaError(f"{path}: TikTok is asking for a captcha, open tiktok.com and solve it there")
    if status != 200:
        raise TikTokError(f"{path}: HTTP {status}")
    if not body:
        hint = "" if _curl else " (install curl_cffi, this endpoint checks the TLS fingerprint)"
        raise EmptyResponse(f"{path}: TikTok rejected the request with an empty response{hint}")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise TikTokError(f"{path}: invalid response")
    return data


def check(data: dict, what: str) -> dict:
    code = data.get("statusCode") or data.get("status_code") or 0
    if code:
        inner = data.get("data")
        inner = inner if isinstance(inner, dict) else {}
        reason = data.get("statusMsg") or data.get("status_msg") or inner.get("prompts") or inner.get("message")
        raise ApiError(f"{what}: {reason or f'TikTok answered with code {code}'}", code)
    return data


def _read_again(ask, cookies: dict) -> tuple[int, dict, bytes]:
    token, refused, fresh = ms_token(cookies), "", False
    for _ in range(3):
        sent = {k: v for k, v in cookies.items() if k != "msToken"} if fresh else cookies
        status, headers, body = ask(sent, token)
        if fresh and sent.get("msToken"):
            cookies["msToken"] = sent["msToken"]
        if status != 200 or body or _wants_captcha(headers):
            break
        if fresh:
            if cookies.get("msToken", "") in ("", refused):
                break
            token, fresh = cookies["msToken"], False
        else:
            if not token:
                break
            refused, token, fresh = token, "", True
    return status, headers, body


def signed_get(path: str, extra: dict, cookies: dict, referer: str = WEB + "/") -> dict:
    url = path if path.startswith("https://") else WEB + path

    def ask(sent, token):
        query = sign_query(web_query(sent, extra), ms_token=token, referer=referer)
        return request("GET", f"{url}?{query}", {"Referer": referer}, cookies=sent)
    return _json(*_read_again(ask, cookies), urllib.parse.urlsplit(url).path)


def app_get(path: str, extra: dict, cookies: dict) -> dict:
    return check(signed_get(APP + path, {"aid": 1233, **extra}, cookies), path)


def _form_headers(cookies: dict, referer: str) -> dict:
    return {"Content-Type": "application/x-www-form-urlencoded", "Origin": WEB, "Referer": referer,
            "tt-csrf-token": cookies.get("tt_csrf_token", "") or config.TT_CSRF_TOKEN or ""}


def app_post(path: str, form: dict, cookies: dict) -> dict:
    query = sign_query(web_query(cookies, {"aid": 1233}), ms_token=ms_token(cookies))
    data = _json(*request("POST", f"{APP}{path}?{query}", _form_headers(cookies, WEB + "/"),
                          urllib.parse.urlencode(form).encode(), cookies), path)
    error = data.get("error")
    if isinstance(error, dict) and error.get("error_code"):
        raise ApiError(f"{path}: {error.get('error_message') or error['error_code']}", error["error_code"])
    return check(data, path)


def ware_token(url: str, cookies: dict, referer: str = WEB + "/") -> str:
    _, headers, _ = request("HEAD", url, {"Referer": referer, "x-secsdk-csrf-request": "1",
                                          "x-secsdk-csrf-version": "1.2.22"}, cookies=cookies)
    parts = headers.get("x-ware-csrf-token", "").split(",")
    return parts[1] if len(parts) > 1 else ""


def signed_post(path: str, extra: dict, cookies: dict, referer: str = WEB + "/", form: dict | None = None,
                guarded: bool = False) -> dict:
    headers = _form_headers(cookies, referer)
    if guarded:
        headers["x-secsdk-csrf-token"] = ware_token(WEB + path, cookies, referer)
    query = sign_query(web_query(cookies, extra), ms_token=ms_token(cookies))
    data = _json(*request("POST", f"{WEB}{path}?{query}", headers, urllib.parse.urlencode(form or {}).encode(), cookies), path)
    if "status_code" not in data and "statusCode" not in data:
        raise TikTokError(f"{path}: invalid response")
    return check(data, path)


def webcast(path: str, extra: dict, cookies: dict, body: str | None = None, content_type: str = "",
            host: str = "", guarded: bool = False) -> dict:
    url = (host or servers(cookies)["webcast"]) + path
    headers = {"Accept": "application/json, text/plain, */*", "Origin": WEB, "Sec-Fetch-Site": "same-origin" if host else "same-site"}
    if content_type:
        headers["Content-Type"] = content_type
    if guarded:
        headers["x-secsdk-csrf-token"] = ware_token(url, cookies)
    params = {"device_type": "web_h264", **extra}
    if not cookies.get("sessionid"):
        params["user_is_login"] = False

    def ask(sent, token):
        return request("POST" if body is not None else "GET", sign_webcast(url, web_query(sent, params), token, body or ""),
                       headers, body.encode() if body is not None else None, sent, timeout=30)
    answer = _read_again(ask, cookies) if body is None else ask(cookies, ms_token(cookies))
    return check(_json(*answer, path), path)


_PAGE_DATA = re.compile(rb'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', re.S)


def page_data(page: bytes) -> dict:
    found = _PAGE_DATA.search(page)
    try:
        scope = json.loads(found.group(1))["__DEFAULT_SCOPE__"] if found else {}
    except (ValueError, KeyError, TypeError, RecursionError):
        return {}
    return scope if isinstance(scope, dict) else {}


def solve_check(page: bytes) -> tuple[str, str] | None:
    name = re.search(rb'<p id="wci" class="([^"]+)"', page)
    puzzle = re.search(rb'<p id="cs" class="([^"]+)"', page)
    if not name or not puzzle:
        return None
    try:
        text = puzzle.group(1)
        challenge = json.loads(base64.b64decode(text + b"=" * (-len(text) % 4)))
        base = hashlib.sha256(base64.b64decode(challenge["v"]["a"]))
        expected = base64.b64decode(challenge["v"]["c"])
    except (ValueError, KeyError, TypeError):
        return None
    for i in range(1_000_001):
        attempt = base.copy()
        attempt.update(b"%d" % i)
        if attempt.digest() == expected:
            challenge["d"] = base64.b64encode(b"%d" % i).decode()
            return name.group(1).decode(), base64.b64encode(json.dumps(challenge, separators=(",", ":")).encode()).decode()
    return None


def html_page(url: str, cookies: dict) -> bytes:
    for again in (False, True):
        status, _, page = request("GET", url, {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Sec-Fetch-Site": "same-origin" if again else "none", "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Dest": "document", "Upgrade-Insecure-Requests": "1",
        }, cookies=cookies, timeout=30)
        if status != 200:
            raise TikTokError(f"page: HTTP {status}")
        if b"SlardarWAF" not in page:
            return page
        solved = None if again else solve_check(page)
        if not solved:
            break
        cookies[solved[0]] = solved[1]
    raise TikTokError("page: TikTok keeps asking for a browser check")


def csrf_post(path: str, extra: dict, cookies: dict, form: dict | None = None,
              referer: str = WEB + "/messages") -> dict:
    body = urllib.parse.urlencode(form or {}).encode()
    return _json(*request("POST", f"{WEB}{path}?{web_query(cookies, extra)}", _form_headers(cookies, referer), body, cookies), path)
