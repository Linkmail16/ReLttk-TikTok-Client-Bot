import asyncio
import os
import queue
import sys
import threading

_lock = threading.Lock()
_prompt = threading.Lock()
_state: dict = {"started": False, "ended": False, "answer": None, "listener": None}


class Cancelled(Exception):
    pass


def _deliver(line: str | None):
    with _lock:
        if line is None:
            _state["ended"] = True
        answer, listener = _state["answer"], _state["listener"]
    if answer:
        answer.put(line)
    if listener and (line is None or not answer):
        loop, lines = listener
        try:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        except RuntimeError:
            pass


def _read():
    try:
        encoding = sys.stdin.encoding or "utf-8"
        with open(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as raw:
            pending = b""
            while True:
                chunk = raw.read(4096)
                if not chunk:
                    break
                *lines, pending = (pending + chunk).split(b"\n")
                for line in lines:
                    _deliver(line.decode(encoding, "replace").strip("\r\ufeff"))
            if pending:
                _deliver(pending.decode(encoding, "replace").strip("\r\ufeff"))
    except (OSError, ValueError, AttributeError):
        pass
    _deliver(None)


def _start() -> bool:
    with _lock:
        if _state["started"]:
            return False
        _state["started"] = True
    threading.Thread(target=_read, name="console", daemon=True).start()
    return True


def listen() -> asyncio.Queue:
    lines: asyncio.Queue = asyncio.Queue()
    with _lock:
        _state["listener"] = asyncio.get_running_loop(), lines
        if _state["ended"]:
            lines.put_nowait(None)
    _start()
    return lines


def _is_terminal() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _set_echo(on: bool):
    try:
        if os.name == "nt":
            import ctypes
            import msvcrt
            handle, mode = msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.c_ulong()
            kernel = ctypes.windll.kernel32
            if kernel.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)):
                kernel.SetConsoleMode(ctypes.c_void_p(handle), mode.value | 4 if on else mode.value & ~4)
        else:
            import termios
            settings = termios.tcgetattr(sys.stdin)
            settings[3] = settings[3] | termios.ECHO if on else settings[3] & ~termios.ECHO
            termios.tcsetattr(sys.stdin, termios.TCSANOW, settings)
    except Exception:
        pass


def _wait(answer: queue.Queue, stop: threading.Event | None) -> str:
    while True:
        try:
            line = answer.get(timeout=0.3)
        except queue.Empty:
            if stop and stop.is_set():
                raise Cancelled("cancelled") from None
            continue
        if line is None:
            raise EOFError("there is no terminal to type in")
        return line


def ask(prompt: str, stop: threading.Event | None = None, hidden: bool = False) -> str:
    hidden = hidden and _is_terminal()
    while not _prompt.acquire(timeout=0.3):
        if stop and stop.is_set():
            raise Cancelled("cancelled")
    answer: queue.Queue = queue.Queue()
    try:
        with _lock:
            if _state["ended"]:
                raise EOFError("there is no terminal to type in")
            _state["answer"] = answer
        if hidden:
            _set_echo(False)
        if not _start() and hidden and os.name == "nt":
            print("press Enter first, then type it (it won't be shown)", flush=True)
            line = _wait(answer, stop)
            if line:
                return line
        print(prompt, end="", flush=True)
        return _wait(answer, stop)
    finally:
        with _lock:
            _state["answer"] = None
        if hidden:
            _set_echo(True)
            print()
        _prompt.release()
