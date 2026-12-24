import argparse
import asyncio
import os
import sys
import threading
from importlib import import_module

_HERE   = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
_PKG    = os.path.basename(_HERE)

if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

_pkg = __import__(_PKG)


def _mod(name: str):
    return import_module(f"{_PKG}.{name}")


log     = _mod("log")
console = _mod("console")
qrlogin = _mod("qrlogin")


class BotManager:
    def __init__(self):
        self.clients: dict = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._closing: set[asyncio.Task] = set()
        self._stopped: set[str] = set()
        self._login: asyncio.Task | None = None
        self.on_event = None

    def running(self) -> list[str]:
        return [n for n, t in self._tasks.items() if n in self.clients and not t.done()]

    def status(self) -> list[dict]:
        names = sorted(set(qrlogin.list_sessions()) | set(self._tasks))
        return [{"running": n in self.running(), **(
            self.clients[n].status() if n in self.clients
            else {"session": n, "user_id": "", "connected": False, "needs_login": False}
        )} for n in names]

    def start(self, name: str) -> bool:
        if name in self.running():
            return True
        if name not in qrlogin.list_sessions():
            return False
        log.info("lttk", f"starting session: {name}")
        self._stopped.discard(name)
        try:
            client = _pkg.LttkClient(username=name, managed=True)
        except Exception as e:
            log.error("lttk", f"couldn't start {name}: {type(e).__name__}: {e}")
            return False
        if self.on_event:
            client.add_listener(lambda event, data: self.on_event(name, event, data))
        self.clients[name] = client
        self._tasks[name] = asyncio.create_task(client.run())
        return True

    def stop(self, name: str) -> bool:
        if name not in self.clients:
            return False
        self._stopped.add(name)
        task = self._tasks[name]
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)
        task.cancel()
        del self.clients[name]
        return True

    async def close(self, name: str):
        client = self.clients.get(name) or _pkg.LttkClient(username=name, managed=True)
        self.stop(name)
        await client.close_session()
        log.ok("lttk", f"session {name} closed")

    def replace(self, name: str):
        new = _mod("core.http").own_uid_from_cookies(qrlogin.load_session(name))
        for other, client in list(self.clients.items()):
            if other == name and not client.needs_login:
                continue
            if other == name or (new and client.status()["user_id"] == new):
                self.stop(other)
        self.start(name)

    async def _add(self):
        log.info("lttk", "starting QR login, type 'cancel' to leave it...")
        stop = threading.Event()
        try:
            name = await asyncio.to_thread(qrlogin.run, None, stop)
        except asyncio.CancelledError:
            stop.set()
            log.info("lttk", "login cancelled")
            raise
        except Exception as e:
            log.error("lttk", f"error in QR login: {e}")
            name = None
        if name:
            self.replace(name)
        elif not self.clients:
            log.info("lttk", "type 'add' to try again")

    def add(self):
        if self._login and not self._login.done():
            log.info("lttk", "there is already a QR waiting, type 'cancel' to leave it")
            return
        self._login = asyncio.create_task(self._add())

    def cancel_add(self) -> bool:
        return bool(self._login and self._login.cancel())

    async def watchdog(self):
        while True:
            await asyncio.sleep(10)
            for name, task in list(self._tasks.items()):
                if not task.done() or name in self._stopped:
                    continue
                client = self.clients.get(name)
                if client and client.logged_in_as:
                    self.stop(name)
                    self.replace(client.logged_in_as)
                    continue
                if client and client.needs_login:
                    log.warn("lttk", f"session {name} needs a new login, type 'add' to scan the QR again")
                    self.stop(name)
                    continue
                exc = task.exception() if not task.cancelled() else None
                log.warn("lttk", f"session {name} ended ({exc or 'no error'}), restarting...")
                self.start(name)


async def _console(bots: BotManager):
    lines = console.listen()
    while True:
        line = await lines.get()
        if line is None:
            await asyncio.Event().wait()
        cmd, _, arg = line.strip().partition(" ")
        cmd, arg = cmd.lower(), arg.strip()

        if cmd == "add":
            bots.add()
        elif cmd == "cancel":
            if not bots.cancel_add():
                log.info("lttk", "there is no login to cancel")
        elif cmd == "list":
            for s in bots.status():
                state = "connected" if s["connected"] else "running" if s["running"] else "stopped"
                log.info("lttk", f"  {s['session']}: {state}")
        elif cmd == "stop":
            return
        elif cmd == "close":
            active = bots.running()
            if not arg and len(active) > 1:
                log.info("lttk", "choose a session to close:")
                for i, name in enumerate(active, 1):
                    log.info("lttk", f"  {i}. {name}")
                arg = (await lines.get() or "").strip()
                if arg.isdecimal() and 1 <= int(arg) <= len(active):
                    arg = active[int(arg) - 1]
            elif not arg and active:
                arg = active[0]
            if arg in active or arg in qrlogin.list_sessions():
                await bots.close(arg)
            else:
                log.warn("lttk", f"session not found: {arg}" if arg else "no active sessions to close")
        elif cmd:
            log.info("lttk", "commands: add | cancel | list | stop | close [username]")


async def _run_all(api_host: str = "", api_port: int = 0):
    bots = BotManager()
    server = None
    if api_port:
        apiserver = _mod("apiserver")
        server = apiserver.ApiServer(bots, apiserver.load_token())
        bots.on_event = server.publish
        try:
            await server.start(api_host, api_port)
        except (OSError, OverflowError) as e:
            await server.stop()
            log.error("api", f"couldn't open the API on {api_host}:{api_port}: {e}")
            sys.exit(1)
        log.ok("api", f"listening on http://{api_host}:{api_port} (token in RELTTK_API_TOKEN or .api_token)")
        if api_host not in ("127.0.0.1", "localhost", "::1"):
            log.warn("api", "reachable from other machines and without HTTPS: anyone with the token controls the account")
    try:
        for name in qrlogin.list_sessions():
            bots.start(name)
        if not bots.clients:
            bots.add()
        done, pending = await asyncio.wait(
            [asyncio.create_task(_console(bots)), asyncio.create_task(bots.watchdog())],
            return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            t.result()
    finally:
        bots.cancel_add()
        for name in list(bots.clients):
            bots.stop(name)
        if server:
            await server.stop()


def _import_session(source: str, value: str):
    try:
        if source == "cookies":
            cookies, device_id = qrlogin.parse_cookies(qrlogin.read_cookie_file(value or "cookies.json"))
        else:
            cookies, device_id = _mod("browsercookies").get_tiktok_cookies(value or "chrome"), ""
        qrlogin.save_account(cookies, device_id, check=True)
    except Exception as e:
        log.error(source, str(e))
        sys.exit(1)
    log.ok(source, "imported, restart the bot to apply")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="main.py", description="ReLttk, TikTok DM bot")
    parser.add_argument("source", nargs="?", choices=["cookies", "browser"], help="import a session instead of running")
    parser.add_argument("value", nargs="?", default="", help="cookie file, or browser name")
    parser.add_argument("--api", nargs="?", type=int, const=3102, default=0, metavar="PORT",
                        help="expose the local HTTP/WebSocket API (default port 3102)")
    parser.add_argument("--api-host", default="127.0.0.1", metavar="HOST")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(line_buffering=True, errors="replace")

    if args.source:
        _import_session(args.source, args.value)
    else:
        try:
            asyncio.run(_run_all(args.api_host, args.api))
        except KeyboardInterrupt:
            pass
