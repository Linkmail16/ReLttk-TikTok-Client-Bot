import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request

from .. import config
from .signer_client import UA, sign_query

try:
    from curl_cffi import requests as _curl
except ImportError:
    _curl = None

WEB = "https://www.tiktok.com"
BROWSER_VERSION = UA.split("/", 1)[1]

_known_devices: dict[str, str] = {}


class TikTokError(RuntimeError):
    pass


def cookie_str(cookies: dict) -> str:
    pairs = []
    for k, v in dict(cookies or {}).items():
        if k.startswith("_meta") or not isinstance(v, str):
            continue
        pairs.append(f"{k}={v}".encode("latin-1", "ignore").decode("latin-1"))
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


def request(method: str, url: str, headers: dict | None = None, body: bytes | None = None,
            cookies: dict | None = None, timeout: float = 15) -> tuple[int, dict, bytes]:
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
        r = _curl.request(method, url, headers=h, data=body, timeout=timeout,
                          impersonate="chrome", default_headers=False)
        status, data = r.status_code, r.content
        out = {k.lower(): v for k, v in r.headers.items()}
        fresh = r.cookies.get_dict().get("msToken", "")
    else:
        req = urllib.request.Request(url, data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status, data, raw = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            status, data, raw = e.code, e.read(), e.headers
        out = {k.lower(): v for k, v in raw.items()}
        fresh = next((c.split(";")[0][8:] for c in raw.get_all("Set-Cookie") or []
                      if c.startswith("msToken=")), "")
    fresh = out.get("x-ms-token") or fresh
    if fresh and cookies is not None:
        cookies["msToken"] = fresh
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
        return urllib.parse.urljoin(url, e.headers.get("Location", "")) if e.code in (301, 302, 303, 307, 308) else ""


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
        "priority_region": "CO", "referer": "", "region": "CO",
        "screen_height": "1080", "screen_width": "1920", "tz_name": "America/Bogota",
        "user_is_login": "true", "verifyFp": verify_fp(cookies), "webcast_language": "es",
    }
    params.update({k: str(v) for k, v in (extra or {}).items()})
    return "&".join(f"{k}={urllib.parse.quote(params[k], safe='')}" for k in sorted(params))


def _json(status: int, headers: dict, body: bytes, path: str) -> dict:
    if headers.get("x-vc-bdturing-parameters") or headers.get("bdturing-verify"):
        raise TikTokError(f"{path}: TikTok is asking for a captcha, open tiktok.com and solve it there")
    if status != 200:
        raise TikTokError(f"{path}: HTTP {status}")
    if not body:
        hint = "" if _curl else " (install curl_cffi, this endpoint checks the TLS fingerprint)"
        raise TikTokError(f"{path}: TikTok rejected the request with an empty response{hint}")
    try:
        return json.loads(body)
    except ValueError:
        raise TikTokError(f"{path}: invalid response") from None


def signed_get(path: str, extra: dict, cookies: dict, referer: str = WEB + "/") -> dict:
    query = sign_query(web_query(cookies, extra), ms_token=ms_token(cookies), referer=referer)
    return _json(*request("GET", f"{WEB}{path}?{query}", {"Referer": referer}, cookies=cookies), path)


def csrf_post(path: str, extra: dict, cookies: dict, form: dict | None = None,
              referer: str = WEB + "/messages") -> dict:
    body = urllib.parse.urlencode(form or {}).encode()
    return _json(*request("POST", f"{WEB}{path}?{web_query(cookies, extra)}", {
        "Content-Type":  "application/x-www-form-urlencoded",
        "Origin":        WEB,
        "Referer":       referer,
        "tt-csrf-token": cookies.get("tt_csrf_token", "") or config.TT_CSRF_TOKEN or "",
    }, body, cookies), path)
