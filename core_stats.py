"""How busy the Mac is: processor, memory and the busiest app. Reads only, nothing to install."""
import ctypes
import os
import re
import subprocess
import threading
import time

_lock = threading.Lock()
_last: tuple[int, int] | None = None       # processor ticks at the last look: (busy, all)
_cpu = 0
_slow: tuple[float, dict] = (0.0, {})      # memory and busiest app, looked up every few seconds at most


def _ticks() -> tuple[int, int]:
    """Processor time since the Mac started, from macOS itself (user, system, idle, nice)."""
    lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    lib.mach_host_self.restype = ctypes.c_uint
    out, n = (ctypes.c_uint * 4)(), ctypes.c_uint(4)
    if lib.host_statistics(ctypes.c_uint(lib.mach_host_self()), 3, out, ctypes.byref(n)):
        raise OSError("macOS didn't give the processor load")
    user, system, idle, nice = out
    return user + system + nice, user + system + nice + idle


def _run(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout


def _memory() -> int | None:
    m = re.search(r"free percentage:\s*(\d+)", _run("/usr/bin/memory_pressure", "-Q"))
    return 100 - int(m[1]) if m else None


def _busiest() -> str:
    """The app using the most processor time right now."""
    for line in _run("/bin/ps", "-Axo", "pcpu,comm", "-r").splitlines()[1:]:
        app = re.search(r"/([^/]+)\.app/", line)          # only real apps, not macOS's background helpers
        if app and "/System/Library/" not in line and app[1] != "Python":
            return app[1][:24]
    return ""


def stats() -> dict:
    """{"cpu": 18, "cores": 12, "memory": 61, "busiest": "DaVinci Resolve"}"""
    global _last, _cpu, _slow
    with _lock:
        now = _ticks()
        if _last is None:
            _last = now
            time.sleep(0.7)
            now = _ticks()
        busy, everything = (now[0] - _last[0]) % 2**32, (now[1] - _last[1]) % 2**32
        if everything >= 20:                 # two looks right after each other: keep the last answer
            _cpu, _last = min(100, round(100 * busy / everything)), now
        if time.time() - _slow[0] > 4:
            _slow = (time.time(), {"memory": _memory(), "busiest": _busiest()})
        return {"cpu": _cpu, "cores": os.cpu_count(), **_slow[1]}
