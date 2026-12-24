import http.cookiejar
import io
import json
import os
import random
import re
import string
import sys
import threading

try:
    from . import console as _console, log as _log
except ImportError:
    import console as _console
    import log as _log

import urllib.parse
import urllib.request


class _TwoFAFailed(Exception):
    pass


class _NoQR(Exception):
    pass


def _gen_verify_fp() -> str:
    def seg(n):
        return "".join(random.choices(string.ascii_letters + string.digits, k=n))
    return f"verify_{seg(8)}_{seg(8)}_{seg(4)}_{seg(4)}_{seg(4)}_{seg(12)}"


_AID       = "1459"
_UA        = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
_VERIFY_FP = _gen_verify_fp()
_REGION    = "CO"
_LANG      = "es-419"

_SESSION_DIR    = os.path.join(os.path.dirname(__file__), "session")
_SEED_MS_TOKEN  = "n8VdIat8AnERg_j9aNTiWJAHodoWYeC4bFBiz8RqtURuz_RdFacc_r5w85R1o2oGXsqaWRvXDZkdq6u4ywHT8DMXuJ5XapDs70Tjl_Fz-rnvfNEUDfvlJglps5crqgNnRtxhw4Ez"

_X_MSSDK_INFO = (
    "6RS5jcr8H1p2U88fAP6qdtyxugcCwojZasVZpsm8R6hfT.cuZpdWxgjWeBlYW1158N1b2XgdCeI-8wlueeFxhibS.bM6YzULZvif1N-OLWaIMDT.zHb2ACxf4sul8YW6cA-UsCsM78sIOi477HaCVvW94Fizl2VPCDvB.9D33rsTYhFPB1vz059XYpnPHz1neIuEe-zi.ElxvyHVZX7hPZpqny3Wh1GIHKy15x.YUmwPQwepc3Mdad8NgFxNYIk04r4sHhCDFKiHcQQi-Iw1ukcanlXT5OZH5Iz8aW1xBSRtfNocOrCe4vZmV1AZMpMqPa0rNijrj-3HGJWq7CdyzgKolf4nN3LjbOCat.RLNSgGS079yLxEJ5homy5J-jhswBmkwlKKknz3lGd46BO.pDZqVILfF13njnnsu550COo4lz.lmr9DOuWIVIBeb8xuQRJqfwYO.WRHi4I-UJ-8dCPicngGAFyrzkJ7dKX-VIRVGstKE07VcjZZ-1XLsZaxiOF9jL-cu6bqZyW32mtRGYd0gtmcMGY-Pq7AF292e4St0d4BkkY8iZTBbKd.dflYfbgThmrg5YvUqDnz6PwtVs7cXG3SNYW8fVVd9dSh5XdAMVZLyzNnDKr2-OmgLyJVAVsz7vlGAPSbXSZiLCxCwsfPKkDJJJd1pCNKXexWDoeViVWYHxaqAOQXZK16DTloF5fc2WwxWT5dzBJwScPUhW.6q4mAZwL3TBv09ztVETJCGWaFg8kY2lE1fFZvIZTgLsyw7a-aLas4PBsGwnF.SJvGyCjsZsznU9x5Gq8RpmNLMXZtY4zvs7g88lngZNe8ZrPGfJcvFdsZRaNikWxBgqGhyddBHe6DqavvsEOnYp9IJwnTX3oaw3j6AeiwLcAbD9Sp3lwzVZrvUGUSJqFjTIW76.Ww3HeJEogBh8WGg9trg2OXjnSxhoDFeHwr27AtVH9BtdfjOUpV9qZJdm2qE0Sh0RnNEa4NcqVuGPdyUXAShVKjgK7huXFNZy0mAE8yHlmVdDBHfCTlGrlyjgtjKbOMEtmzDDtld4rFzG3tWSPs-7MSDxz2tYgeOMCb-qzC3rE5eEh5AcTsgbFBmcYd.LjI5yXv9O5ugUv2LZSFeFCMmNzwYZ1IstpE18Ibfqa2ltbQZj56rOSJAHp6IEnFrjljrz7xZunHMW0FlBWF2SE110Tt0Sofnutv2Mwjzh8hFqishjEm-di8WVZI9WATr1BAAEZgsCXy5u6uRdnoDCl.3DD6Z8Gp5OxGL4m4ovtXy4rXO-Z0Qu4nCNHIeTlQq.i9VeJ-AfeGrBLluqe1duaF95f1hNUwGeZKCFqP3j1e1qqLxCsbsO5UfSbdTuRY.sSciidTY-Vu4-H.p4DmElgFmDp.5-sQV1sWWDNaaPIPGOIE7XTYC2MeeQrawhrk94AppKJxvnegNSIEC-F.yp0wQd7Y.pai6KSV4rLfzNM-6MKnaGk9iljsTZngqeLNHIydh2-Q0Pfz6ErQzgWp5aWhhTjU4TAWcu6lfKVuLSRXnaowhcsx9DB7deLyNs.FVOx1K07vYkzwcrvqBbgJytcvqdaGaS5n-c3pj5ezRZ5gR2t.-cqBNuY1EvNelHiXmC.Au5x2FoD2ObRYqKkf5N.vsXWdNsZl-2vHW61H859zdMdEbJ7dsItaJJdFhHY3T9SvUH17MWeq1VtkKKQ6EnqCt0DnnSYUhgYqbVD-WBgDQj-564sDybz2f-xHCgfUSo83uNWubdBCr-cQikyFY.q6wyy5u07DGqJGMdlS9EhREDUZ1Ldb00l1pRY9J8gWkYcTk-sStLeUkvq13fn63yxshT6JHHnby3Y6DeNjITZmpJ-W6BjFunraxcmne67sk1tF7ZPSBhnJAL6sJmrw2x.68foHiG9vW6lUuvESCrDpGVQH3kDUngEeVwvqsYhoclDW6IlPVn2QD1KJJ.4mSDC5qxoAB8RwAqTuedy0c2xzBWEGaVQwGkWr11uulv2M0l6pa01cLJKxBvhbdYdbPvFZZ5sYIqz6K6XOSUpAQ4nlzfFP8k-icXuvuYlWhSl5Wo2zmrFMNRoUIMe6R7qD4YCQbn5dGevUY-TESkJOnZ4rvQLzh188R4kaLDyb1SW.xmLoeuMfjNbWN2LLjmHa36GQYEqMqWfrCbC1x-PRWEw0eVNmqNOFrpIQY20U5XbzvyhclJdoHMm.v-2YwDVGa-OlETHrtxx-Rwsvm9S6o-eu9ukknucfARt1TUeJn6eZ9WuuCZ-IqFwEJzB7BmL6CvWyCJFkeqUVvoMuHmZtXXmTY7LYqpoE1fHLfIMbtfzTzQeXOr6K5MsjzwUaszROpy9yUp8LwZ77iVeY7hs9mYQ.tiH4m-asSQG5HssKkbMoisKLwvHUr.nALH5i-5t9gcAec2sO5wiyupIkm5mxNMNBonuUMUq.NccklU4JeqNJSWI7y8niDp43U5H1lUpbwsFot59hEwDhOtGX81J-4a9y4fV.wtfdJN2rV2MRMrgxX..qWX231tphH9Oy-YNyshbd5B.AKBzEC1E3Nwit9-QrWFvMrSOKnBUpDfpRMe9boI-JP5TFXjqtppi6K3-x2V6qVYYiD9A0Lgyn-T.R07DR4363vd8lrd9v6gyfsrGeomMtnwzE6DQKI3cJwcxAAMHsYbSkqI-g1DFdI43RkpwoSLDWd1c9PK8573Y8hbigYmnC7b9WA.lNbpqNQEm8YPNJEgaArZ.XGt3mZrWB2hIqXDh993pglilE1bAK7YhwbRMWFzfjYlW30j6gvj-iPMxPwyWrLpb3XJJI8ljPNs33yej39b4bdoNsmwz97rxwWmTIrTNKa0l2lUgBkyHERug5DKlRR.7kf5bUQwvtEZAAB8GkUtLS5YZ0Oo6eht.95toiYnCGgGcfiWLma6-WHf-GKs0cfFx5FmNUKryyUG-68aVJz495KfOkyHlFHM9DEZEHVbGuz3mPA9pCnyJNXAcLsI-3YT9mGC9NMeEx.rt2PZmVT5jabpkL1Ln9UQllIslJP5Y8cM7bpmEG960neT-rCcG74Rn0avZaLZXw1H2AcVEfe62ZXs63FLHF-zm4eesHQgaGUNyzM.d.F2FWrEGRWvtwpe5i-q1fS87S4nSuPG-b0XlxJ65O6c1xC5ba8krUwPt3zuu1ed7h5GM4lRABWpK3T5b894qvWwa8XPXjIVanZb10ne8-z7PFmaSScVO1qSGvzLg.Pmdr1brYKTltBJ20Ijph9ZKwwK.IGpfX.0Xn5lOrlwrMFf9SDrX9JLJsYyPhMrZsox8JhZJG1FN7nijIy0H2RguJZX7vg5cuSOxi3dZEtA0HusAcbGM6-P8NAF1lh4YiZZKbPyJaaKD2q-KtOBoh.xWDFAT9krBdHkVeWZYjHLeaM1uCPwx1uF.iFpAfC0NuKcKhrJIm-QPzRTGjDLaMqvSuuhCY3RDLE75SmwlCoMeX4gO5tgcO6c7Wrw-FGC6pJMzixSLwRUkCdy52N5Dedse2iQo8qH0N8wV1leUC.T2mjWscV5-LoLy1.nr7LobAl2CQcMHbA8cUVqzHipczyxBu8DiwPh3dMSSoduTmxCkkzH97kw62gwMhNsaUv6ssQQwC7X4lmkZMPWdA5slIu49QXL2F3jYDA5IUYHX14puF-ZhNZe9LS17V30OKm3SGd6Zi0kvOK1JuJbWFjC7CwWuetbdnut1VhbBkw0B2VT8sBNIxezApqRpfjhvN4mvILcDvMuUq4l.plJI="
)

_SHARK_EXTRA_TMPL = (
    '{{"aid":{aid},"app_name":"Tik_Tok_Login","channel":"tiktok_web",'
    '"device_platform":"web_pc","device_id":"{did}","region":"{region}",'
    '"priority_region":"","os":"windows","referer":"","root_referer":"","cookie_enabled":true,'
    '"screen_width":1680,"screen_height":1050,"browser_language":"{lang}",'
    '"browser_platform":"Win32","browser_name":"Mozilla",'
    '"browser_version":"5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36",'
    '"browser_online":true,"verifyFp":"{vfp}","app_language":"{lang}",'
    '"webcast_language":"{lang}","tz_name":"America/Bogota",'
    '"is_page_visible":true,"focus_state":true,"is_fullscreen":false,'
    '"history_len":3,"user_is_login":false,"data_collection_enabled":false}}'
)


def _import(name: str):
    from importlib import import_module
    return import_module(f"{_pkg_name()}.{name}")


def _sign(query: str, body: str = "", ms_token: str = "") -> str:
    qs = query.rstrip("&").removesuffix("msToken=").rstrip("&")
    return _import("core.signer_client").sign_query(qs, body=body, ua=_UA, ms_token=ms_token)


def _shark_extra(did: str) -> str:
    raw = _SHARK_EXTRA_TMPL.format(
        aid=_AID, did=did, region=_REGION, lang=_LANG, vfp=_VERIFY_FP
    )
    return urllib.parse.quote(raw)


def _base_params(did: str) -> str:
    return (
        f"next=https%3A%2F%2Fwww.tiktok.com"
        f"&multi_login=1"
        f"&did={did}"
        f"&locale={_LANG}"
        f"&app_language={_LANG.split('-')[0]}"
        f"&aid={_AID}"
        f"&account_sdk_source=web"
        f"&sdk_version=2.1.12-tiktok"
        f"&language={_LANG}"
        f"&verifyFp={_VERIFY_FP}"
        f"&target_aid="
        f"&standalone_aid="
        f"&shark_extra={_shark_extra(did)}"
    )


def _fetch_ms_token(did: str) -> str:
    query = (
        f"aid=1988&app_language={_LANG}&app_name=tiktok_web"
        f"&browser_language={_LANG}&browser_name=Mozilla&browser_online=true"
        f"&browser_platform=Win32"
        f"&browser_version=5.0%20%28Windows%20NT%2010.0%3B%20Win64%3B%20x64%29%20AppleWebKit%2F537.36%20%28KHTML%2C%20like%20Gecko%29%20Chrome%2F148.0.0.0%20Safari%2F537.36"
        f"&channel=tiktok_web&cookie_enabled=true&data_collection_enabled=false"
        f"&device_id={did}&device_platform=web_pc"
        f"&focus_state=true&from_page=&history_len=2"
        f"&is_fullscreen=false&is_page_visible=true&os=windows"
        f"&priority_region=&referer=&region={_REGION}"
        f"&screen_height=900&screen_width=1440"
        f"&tz_name=America%2FBogota&user_is_login=false"
        f"&webcast_language={_LANG}&msToken="
    )
    for attempt in range(2):
        try:
            signed = _sign(query)
            url = f"https://web-sg.tiktok.com/passport/web/store_region/?{signed}"
            req = urllib.request.Request(url, headers={
                "User-Agent":                _UA,
                "Accept":                    "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
                "Accept-Language":           "es-419,es;q=0.9,en-US;q=0.8,en;q=0.7",
                "Cookie":                    f"msToken={_SEED_MS_TOKEN}",
                "sec-ch-ua":                 '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
                "sec-ch-ua-mobile":          "?0",
                "sec-ch-ua-platform":        '"Windows"',
                "sec-fetch-dest":            "document",
                "sec-fetch-mode":            "navigate",
                "sec-fetch-site":            "none",
                "sec-fetch-user":            "?1",
                "upgrade-insecure-requests": "1",
                "pragma":                    "no-cache",
                "cache-control":             "no-cache",
            })
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    raw_headers = resp.headers
            except urllib.error.HTTPError as e:
                raw_headers = e.headers
            for line in str(raw_headers).splitlines():
                if line.lower().startswith("set-cookie:"):
                    part = line[len("set-cookie:"):].strip().split(";")[0].strip()
                    if part.startswith("msToken=") and len(part) > len("msToken="):
                        return part[len("msToken="):]
            return ""
        except Exception as e:
            _log.error("qrlogin", f"store_region attempt {attempt + 1}/2 failed: {e}")
    return ""


def _shorten_url(opener, index_url: str, did: str) -> str:
    target = (
        index_url
        + "&app_type=m"
        + "&next_url=https%3A%2F%2Fwww.tiktok.com%2Fpassport%2Fweb%2Fscan_qrcode%2F%3Fclient_secret%3DC8Z2F87E"
    )
    params = (
        "aid=1988&app_language=es-419&app_name=tiktok_web"
        "&browser_language=es-419&browser_name=Mozilla&browser_online=true"
        "&browser_platform=Win32"
        f"&browser_version={urllib.parse.quote(_UA)}"
        "&channel=tiktok_web&cookie_enabled=true&data_collection_enabled=false"
        f"&device_id={did}&device_platform=web_pc"
        "&focus_state=true&from_page=&history_len=3"
        "&is_fullscreen=false&is_page_visible=true&os=windows"
        "&priority_region=&referer=&region=CO"
        "&safe_token=true&screen_height=1050&screen_width=1680"
        "&tz_name=America%2FBogota&user_is_login=false"
        f"&verifyFp={_VERIFY_FP}&webcast_language=es-419"
    )
    url = f"https://www.tiktok.com/shorten/?{params}"
    body = urllib.parse.urlencode({
        "belong": "tiktok-webapp-qrcode",
        "persist": "0",
        "expired_time": "3600",
        "targets": target,
    }).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "User-Agent":   _UA,
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer":      "https://www.tiktok.com/",
        "Accept":       "application/json, text/plain, */*",
    })
    with opener.open(req, timeout=10) as resp:
        data = json.loads(resp.read())
    if data.get("code") != 0:
        raise RuntimeError(f"shorten failed: {data}")
    entries = data.get("data", [])
    if not entries:
        raise RuntimeError("shorten: respuesta vacia")
    return entries[0]["short_url"]


def _print_qr(url: str, account: str = ""):
    who = f" with the account {account}" if account else ""
    drawing = io.StringIO()
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(out=drawing, invert=True)
        drawing.getvalue().encode(sys.stdout.encoding or "ascii")
    except ImportError:
        _log.warn("qrlogin", "install qrcode to see the QR: pip install qrcode")
        drawing = None
    except UnicodeEncodeError:
        _log.warn("qrlogin", "this output can't show the QR")
        drawing = None
    if drawing:
        _log.info("qrlogin", f"scan this QR with your phone's camera{who}:\n")
        print(drawing.getvalue(), flush=True)
    _log.info("qrlogin", f"{'or open' if drawing else 'open'} this link on your phone{'' if drawing else who}: {url}")


def _write_cookies(cookies: dict, username: str = "_temp", device_id: str = "") -> str:
    os.makedirs(_SESSION_DIR, exist_ok=True)
    path = os.path.join(_SESSION_DIR, f"{username}.json")
    partial = os.path.join(_SESSION_DIR, f"{username}.{os.getpid()}.tmp")
    data = dict(cookies)
    if device_id:
        data["_meta"] = {"device_id": device_id}
    with open(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(partial, path)
    return path


def load_session(username: str) -> dict:
    path = os.path.join(_SESSION_DIR, f"{username}.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        _log.warn("qrlogin", f"couldn't read session/{username}.json: {e}")
        return {}
    if not isinstance(data, dict):
        _log.warn("qrlogin", f"session/{username}.json is not a session, import it with: python main.py cookies <file>")
        return {}
    cookies = {k: v for k, v in data.items() if isinstance(v, str)}
    meta = data.get("_meta")
    device_id = meta.get("device_id", "") if isinstance(meta, dict) else ""
    if device_id:
        _import("core.http").register_device(cookies, device_id)
    return cookies


_SKIP_COOKIES = {"_ga", "_ga_GR6VLNH8D4", "__tea_cache_tokens_1988", "perf_feed_cache",
                 "last_visited_page", "g_state", "tiktok_webapp_theme", "tiktok_webapp_theme_source"}


def read_cookie_file(path: str) -> str:
    with open(path, "rb") as f:
        raw = f.read()
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")


def _from_tiktok(cookie: dict) -> bool:
    domain = str(cookie.get("domain") or "tiktok.com").lstrip(".").lower()
    return domain == "tiktok.com" or domain.endswith(".tiktok.com")


def parse_cookies(text: str) -> tuple[dict, str]:
    cookies: dict = {}
    text = text.strip("\ufeff \t\r\n")
    try:
        data = json.loads(text)
    except ValueError:
        line = text[7:] if text.lower().startswith("cookie:") else text
        data = dict(p.strip().split("=", 1) for p in line.split(";") if "=" in p)
    if isinstance(data, list):
        for c in data:
            if not isinstance(c, dict) or not _from_tiktok(c) or not isinstance(c.get("value"), str):
                continue
            name = c.get("name")
            if name and c["value"] and (name not in cookies or c.get("domain") == ".tiktok.com"):
                cookies[name] = c["value"]
    elif isinstance(data, dict):
        cookies = {k: v for k, v in data.items() if isinstance(v, str) and v}
    if not cookies.get("sessionid"):
        raise ValueError("sessionid not found: log in to tiktok.com and export the cookies again")
    device_id = ""
    try:
        tea = json.loads(urllib.parse.unquote(cookies.get("__tea_cache_tokens_1988", "")))
        device_id = str(tea.get("user_unique_id") or "")
    except (ValueError, AttributeError):
        pass
    return {k: v for k, v in cookies.items() if k not in _SKIP_COOKIES}, device_id


def _forget_old_sessions(cookies: dict, username: str):
    own_uid = _import("core.http").own_uid_from_cookies
    uid = own_uid(cookies)
    for other in list_sessions():
        if uid and other != username and own_uid(load_session(other)) == uid:
            try:
                os.remove(os.path.join(_SESSION_DIR, f"{other}.json"))
                _log.info("qrlogin", f"{other}.json was an older session of the same account, deleted")
            except OSError as e:
                _log.warn("qrlogin", f"couldn't delete {other}.json: {e}")


def save_account(cookies: dict, device_id: str = "", check: bool = False) -> str:
    username = f"session_{cookies['sessionid'][:8]}"
    try:
        username = _import("core.api").get_account(cookies)["username"] or username
    except Exception as e:
        if check and "Login expired" in str(e):
            raise ValueError(f"these cookies don't work anymore: {e}") from None
        _log.warn("qrlogin", f"couldn't get username ({e}), using '{username}'")
    username = re.sub(r"[^\w.-]", "_", username)
    _write_cookies(cookies, username, device_id)
    _log.ok("qrlogin", f"session saved: {username}.json")
    _forget_old_sessions(cookies, username)
    return username


def list_sessions() -> list[str]:
    try:
        return [
            f[:-5] for f in os.listdir(_SESSION_DIR) if f.endswith(".json")
        ]
    except FileNotFoundError:
        return []


def _pkg_name() -> str:
    return os.path.basename(os.path.dirname(os.path.abspath(__file__)))


def run(did: str | None = None, stop: threading.Event | None = None, account: str = "") -> str | None:
    stop = stop or threading.Event()
    if did is None:
        try:
            from importlib import import_module
            _cfg = import_module(f"{_pkg_name()}.config")
            did = getattr(_cfg, "DEVICE_ID", None) or None
        except Exception:
            pass
    if not did:
        import random
        did = str(random.randint(7_000_000_000_000_000_000, 7_999_999_999_999_999_999))
        _log.info("qrlogin", f"DEVICE_ID: {did}")

    delay = 5
    cookies = None
    while not stop.is_set():
        try:
            cookies = _try_login(did, stop, account)
            delay = 5
        except _NoQR:
            _log.warn("qrlogin", f"couldn't get a QR from TikTok, trying again in {delay}s...")
            stop.wait(delay)
            delay = min(60, delay * 2)
            continue
        except _TwoFAFailed:
            if stop.is_set():
                return None
            _log.error(
                "qrlogin",
                "2FA failed (wrong code or TikTok rate limit); "
                "stop the bot for a while before retrying so you don't keep blocking the account."
            )
            return None
        if cookies is not None:
            break
        if not stop.is_set():
            _log.info("qrlogin", "restarting...")

    if stop.is_set() or not cookies:
        return None

    sessionid = cookies.get("sessionid", "")
    if not sessionid:
        _log.warn("qrlogin", "warning: sessionid not found")
        _log.warn("qrlogin", f"cookies received: {list(cookies.keys())}")
        return None

    _log.ok("qrlogin", "session obtained")
    return save_account(cookies, did)


def _set_cookie(jar: http.cookiejar.CookieJar, name: str, value: str):
    jar.set_cookie(http.cookiejar.Cookie(
        0, name, value,
        None, False,
        ".tiktok.com", True, True,
        "/", True,
        True, None, True,
        None, None, {},
    ))


_2FA_SMS, _2FA_EMAIL, _2FA_PASSWORD = 1, 2, 3
_2FA_LABELS = {_2FA_SMS: "SMS to", _2FA_EMAIL: "email to", _2FA_PASSWORD: "TikTok password"}


def _mix(value: str) -> str:
    return "".join(format(b ^ 5, "x") for b in value.encode("utf-8"))


def _parse_2fa(raw_headers) -> tuple[str, list[dict]]:
    for line in str(raw_headers).splitlines():
        if line.lower().startswith("x-tt-verify-idv-decision-conf:"):
            try:
                conf = json.loads(line.split(":", 1)[1])
            except ValueError:
                break
            methods = [m for m in conf.get("extra") or [] if m.get("type") in _2FA_LABELS and m.get("pseudo_id")]
            return conf.get("passport_ticket", ""), methods
    return "", []


def _ask(prompt: str, stop: threading.Event | None) -> str:
    answer = _console.ask(prompt, stop).strip()
    if answer.lower() in ("stop", "cancel"):
        raise _console.Cancelled("cancelled")
    return answer


def _choose_2fa(methods: list[dict], stop: threading.Event | None = None) -> dict:
    if len(methods) == 1:
        return methods[0]
    _log.info("qrlogin", "how do you want to verify it's you?")
    for i, m in enumerate(methods, 1):
        limited = " (limited by TikTok right now)" if m.get("is_rate_limited") else ""
        _log.info("qrlogin", f"  {i}. {_2FA_LABELS[m['type']]} {m.get('info') or ''}".rstrip() + limited)
    while True:
        choice = _ask(f"[qrlogin] option (1-{len(methods)}): ", stop)
        if choice.isdecimal() and 1 <= int(choice) <= len(methods):
            return methods[int(choice) - 1]


def _handle_2fa(opener, jar, passport_ticket: str, did: str, methods: list[dict], ms_token: str,
                stop: threading.Event | None = None) -> bool:
    lang = _LANG.split("-")[0]
    query = (
        f"verifyFp={_VERIFY_FP}"
        f"&locale={lang}"
        f"&app_language={lang}"
        f"&shark_extra={_shark_extra(did)}"
    )
    _set_cookie(jar, "s_v_web_id", _VERIFY_FP)
    if ms_token:
        _set_cookie(jar, "msToken", ms_token)
    csrf = next((c.value for c in jar if c.name == "passport_csrf_token"), "")
    if not csrf:
        csrf = "".join(random.choices("0123456789abcdef", k=32))
        _set_cookie(jar, "passport_csrf_token", csrf)
        _set_cookie(jar, "passport_csrf_token_default", csrf)

    def _authenticate(action: int, extra: str = "") -> dict:
        mixed = 1 if extra else 0
        body = (
            f"mix_mode={mixed}{extra}"
            f"&pseudo_id={method['pseudo_id']}"
            f"&challenge_type={method['type']}"
            f"&action={action}"
            f"&passport_ticket={urllib.parse.quote(passport_ticket, safe='')}"
            f"&aid={_AID}"
            f"&fixed_mix_mode={mixed}"
        )
        token = next((c.value for c in jar if c.name == "msToken"), ms_token)
        url = f"https://web-sg.tiktok.com/passport/aaas/authenticate/?{_sign(query, body, token)}"
        req = urllib.request.Request(url, data=body.encode(), method="POST", headers={
            "User-Agent":       _UA,
            "Content-Type":     "application/x-www-form-urlencoded",
            "Origin":           "https://www.tiktok.com",
            "Referer":          "https://www.tiktok.com/",
            "Accept":           "application/json, text/javascript",
            "Accept-Language":  "es-419,es;q=0.9,en-US;q=0.8,en;q=0.7",
            "sec-ch-ua":        '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest":   "empty",
            "sec-fetch-mode":   "cors",
            "sec-fetch-site":   "same-site",
            "x-mssdk-info":     _X_MSSDK_INFO,
            "x-tt-passport-csrf-token": csrf,
        })
        try:
            with opener.open(req, timeout=15) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())

    def _why(r: dict) -> str:
        return (r.get("data") or {}).get("description") or str(r)

    try:
        method = _choose_2fa(methods, stop)
        if method["type"] == _2FA_PASSWORD:
            password = _console.ask("[qrlogin] TikTok password (hidden): ", stop, hidden=True)
            r = _authenticate(5, f"&password={_mix(password)}") if password else {"message": "empty password"}
        else:
            while True:
                r = _authenticate(3)
                if r.get("message") != "success":
                    _log.error("qrlogin", f"2FA: error sending code: {_why(r)}")
                    return False
                _log.ok("qrlogin", f"2FA: code sent to {method.get('info') or 'the registered email/phone'}")
                code = _ask("[qrlogin] enter the verification code (or 'resend', 'cancel'): ", stop)
                if code.lower() != "resend":
                    break
            r = _authenticate(4, f"&code={_mix(code)}") if code else {"message": "empty code"}
    except Exception as e:
        _log.error("qrlogin", f"2FA: {type(e).__name__}: {e}")
        return False
    if r.get("message") != "success":
        _log.error("qrlogin", f"2FA: not verified: {_why(r)}")
        return False
    _log.ok("qrlogin", "2FA: verification successful")
    return True


def _try_login(did: str, stop: threading.Event, account: str = "") -> dict | None:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    req = urllib.request.Request("https://www.tiktok.com/login/qrcode", headers={
        "User-Agent": _UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-419,es;q=0.9",
        "Referer": "https://www.tiktok.com/",
    })
    try:
        opener.open(req, timeout=10)
    except Exception as e:
        _log.warn("qrlogin", f"warning loading initial page: {e}")

    _log.info("qrlogin", "getting QR code...")
    data = None
    for attempt in range(2):
        try:
            query = _base_params(did)
            signed = _sign(query)
            url = f"https://www.tiktok.com/passport/web/get_qrcode/?{signed}"
            req = urllib.request.Request(url, headers={
                "User-Agent": _UA,
                'accept': 'application/json, text/javascript',
    'accept-language': 'es-US,es-419;q=0.9,es;q=0.8',
    'priority': 'u=1, i',
    'referer': 'https://www.tiktok.com/login/qrcode',
    'sec-ch-ua': '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
    'sec-ch-ua-mobile': '?0',
    'sec-ch-ua-platform': '"Windows"',
    'sec-fetch-dest': 'empty',
    'sec-fetch-mode': 'cors',
    'sec-fetch-site': 'same-origin',
    'tt-ticket-guard-iteration-version': '0',
    'tt-ticket-guard-public-key': 'BMfZl+/keYLdE+lGmdH2V5xBmDxCWi6+lFeuJstXEoPl4z3HmiUGTI6FHz+FeeI6t3ECvg+mzHxgnYTCpeg6uFU=',
    'tt-ticket-guard-version': '2',
    'tt-ticket-guard-web-version': '1',
    'x-mssdk-info': _X_MSSDK_INFO,
    'x-tt-passport-csrf-token': '',
            })
            with opener.open(req, timeout=10) as resp:
                data = json.loads(resp.read())
            break
        except Exception as e:
            _log.error("qrlogin", f"get_qrcode attempt {attempt + 1}/2 failed: {e}")
            if attempt == 1 or stop.is_set():
                raise _NoQR() from None

    if not isinstance(data, dict) or data.get("message") != "success" or not data.get("data"):
        _log.error("qrlogin", f"get_qrcode failed: {data}")
        raise _NoQR()

    token = data["data"]["token"]
    index_url = data["data"]["qrcode_index_url"]
    ttwid_ticket = data["data"].get("ttwid_migration_ticket", "")
    passport_ticket_for_poll = ""

    try:
        short_url = _shorten_url(opener, index_url, did)
    except Exception as e:
        _log.warn("qrlogin", f"couldn't shorten URL ({e}), using original URL")
        short_url = index_url

    _print_qr(short_url, account)

    ms_token = _fetch_ms_token(did) or next((c.value for c in jar if c.name == "msToken"), "")

    status_shown = set()
    cookies = {}
    errors = 0
    try:
        while not stop.is_set():
            query = f"{_base_params(did)}&token={urllib.parse.quote(token)}"
            if passport_ticket_for_poll:
                query += f"&passport_ticket={urllib.parse.quote(passport_ticket_for_poll)}"
            signed = _sign(query)
            url = f"https://web-sg.tiktok.com/passport/web/check_qrconnect/?{signed}"
            cookie_parts = [f"{c.name}={c.value}" for c in jar if c.name != "msToken"]
            cookie_parts.append(f"msToken={ms_token}")
            cookie_hdr = "; ".join(cookie_parts)
            csrf_for_poll = next((c.value for c in jar if c.name == "tt_csrf_token"), "")
            poll_headers = {
                "User-Agent": _UA,
                'accept': 'application/json, text/javascript',
    'accept-language': 'es-US,es-419;q=0.9,es;q=0.8',
    'priority': 'u=1, i',
    'referer': 'https://www.tiktok.com/login/qrcode',
    'sec-ch-ua': '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
    'sec-ch-ua-mobile': '?0',
    'sec-ch-ua-platform': '"Windows"',
    'sec-fetch-dest': 'empty',
    'sec-fetch-mode': 'cors',
    'sec-fetch-site': 'same-origin',
    'tt-ticket-guard-iteration-version': '0',
    'tt-ticket-guard-public-key': 'BMfZl+/keYLdE+lGmdH2V5xBmDxCWi6+lFeuJstXEoPl4z3HmiUGTI6FHz+FeeI6t3ECvg+mzHxgnYTCpeg6uFU=',
    'tt-ticket-guard-version': '2',
    'tt-ticket-guard-web-version': '1',
    'x-mssdk-info': _X_MSSDK_INFO,
    'x-tt-passport-csrf-token': csrf_for_poll,
    'x-tt-passport-ttwid-ticket': ttwid_ticket,
                "Cookie":     cookie_hdr,
            }
            if passport_ticket_for_poll:
                poll_headers['x-tt-passport-ticket'] = passport_ticket_for_poll
            req = urllib.request.Request(url, headers=poll_headers)
            try:
                resp = urllib.request.urlopen(req, timeout=10)
                resp_body = resp.read()
                raw_headers = resp.headers
            except urllib.error.HTTPError as e:
                raw_headers = e.headers
                resp_body = e.read()
            except Exception as e:
                _log.error("qrlogin", f"error in check_qrconnect: {e}")
                stop.wait(3)
                continue

            for line in str(raw_headers).splitlines():
                if line.lower().startswith("set-cookie:"):
                    part = line[len("set-cookie:"):].strip().split(";")[0].strip()
                    if part.startswith("msToken=") and len(part) > len("msToken="):
                        ms_token = part[len("msToken="):]

            try:
                data = json.loads(resp_body)
                d = dict(data.get("data") or {})
            except (ValueError, TypeError, AttributeError):
                data, d = {}, {"description": "TikTok's answer makes no sense"}

            if data.get("message") != "success":
                err_code = d.get("error_code", 0)
                if err_code == 2135:
                    passport_ticket, methods = _parse_2fa(raw_headers)
                    if not passport_ticket or not methods:
                        _log.error("qrlogin", "TikTok asks for identity verification but didn't say how to do it")
                        raise _TwoFAFailed()
                    _log.warn("qrlogin", "2FA required (identity verification)")
                    passport_ticket_for_poll = passport_ticket
                    stop.wait(random.uniform(1, 2))
                    if not _handle_2fa(opener, jar, passport_ticket, did, methods, ms_token, stop):
                        raise _TwoFAFailed()
                    ms_token = next((c.value for c in jar if c.name == "msToken"), ms_token)
                    continue
                errors += 1
                _log.error("qrlogin", f"{d.get('description') or data}, retrying...")
                stop.wait(3)
                if errors >= 10:
                    return None
                continue

            errors = 0
            status = d.get("status", "")

            if status not in status_shown:
                if status == "new":
                    _log.info("qrlogin", "waiting for scan...")
                elif status == "scanned":
                    _log.ok("qrlogin", "scanned - accept on your phone...")
                elif status == "expired":
                    _log.warn("qrlogin", "QR expired.")
                    return None
                status_shown.add(status)

            if status == "confirmed":
                for line in str(raw_headers).splitlines():
                    if line.lower().startswith("set-cookie:"):
                        cookie_part = line[len("set-cookie:"):].strip().split(";")[0].strip()
                        if "=" in cookie_part:
                            k, v = cookie_part.split("=", 1)
                            if v:
                                cookies[k.strip()] = v.strip()
                for c in jar:
                    if c.name not in cookies and c.value:
                        cookies[c.name] = c.value
                return cookies

            stop.wait(2)
    except KeyboardInterrupt:
        stop.set()
        _log.warn("qrlogin", "cancelled.")
        return None

    return None


if __name__ == "__main__":
    run()
