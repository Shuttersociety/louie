"""Feeds the HUD window: a tiny web server on this Mac only (127.0.0.1) that streams Louie's
state, mic level and conversation to the page, and accepts typed messages.
Every request must carry a random token made at startup, so other web pages can't use it."""
import json
import logging
import queue
import secrets
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("louie.hud")
PAGE = Path(__file__).with_name("hud.html")
CORE_PAGE = Path(__file__).with_name("core.html")   # the full-screen view


class Hub:
    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.on_ask: Callable[[str], None] | None = None
        self.on_stop: Callable[[], None] | None = None
        self.on_check: Callable[[], None] | None = None
        self.on_open: Callable[[], None] | None = None    # the small orb was double-clicked
        self.core_ready = threading.Event()   # set once the full-screen view is connected
        self._check: dict | None = None       # the running system check, for a view that opens halfway
        self._lock = threading.Lock()
        self._clients: list[queue.Queue] = []
        self._state = {"type": "state", "state": "idle", "detail": "Starting…"}
        self._history: deque = deque(maxlen=40)
        self._last_level = 0.0
        self.port = 0

    # ---- called by the app ----
    def state(self, state: str, detail: str):
        msg = {"type": "state", "state": state, "detail": detail}
        with self._lock:
            if msg == self._state:
                return
            self._state = msg
        self._send(msg)

    def say(self, role: str, text: str):
        msg = {"type": "say", "role": role, "text": text}
        with self._lock:
            self._history.append(msg)
        self._send(msg)

    def check(self, board: dict):
        with self._lock:
            self._check = board if board["running"] else None
        self._send(board)

    def level(self, rms: float):
        now = time.monotonic()
        if now - self._last_level < 0.06:  # ~15 updates a second is plenty
            return
        self._last_level = now
        self._send({"type": "level", "v": round(min(1.0, rms / 2500), 3)})

    def voice(self, shape: list[float], step: float):
        """The loudness of the sentence Louie is starting to say, one value every `step` seconds."""
        self._send({"type": "voice", "shape": shape, "step": step})

    def clear(self):
        with self._lock:
            self._history.clear()
        self._send({"type": "clear"})

    def _send(self, msg):
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass

    # ---- server ----
    def start(self) -> str:
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _allowed(self, token: str) -> bool:
                host_ok = self.headers.get("Host", "") == f"127.0.0.1:{hub.port}"
                return host_ok and secrets.compare_digest(token or "", hub.token)

            def do_GET(self):
                url = urlparse(self.path)
                token = (parse_qs(url.query).get("token") or [""])[0]
                if not self._allowed(token):
                    self.send_error(403)
                    return
                if url.path in ("/", "/core", "/info", "/dock", "/team", "/stats", "/icon"):
                    if url.path == "/info":
                        import core_info
                        body, kind = json.dumps(core_info.info()).encode(), "application/json"
                    elif url.path == "/dock":
                        import core_dock
                        body, kind = json.dumps(core_dock.state()).encode(), "application/json"
                    elif url.path == "/team":
                        import core_dock
                        body, kind = json.dumps(core_dock.team()).encode(), "application/json"
                    elif url.path == "/stats":
                        import core_stats
                        try:
                            body, kind = json.dumps(core_stats.stats()).encode(), "application/json"
                        except Exception:
                            self.send_error(503)
                            return
                    elif url.path == "/icon":
                        import core_dock
                        body, kind = core_dock.icon((parse_qs(url.query).get("key") or [""])[0]), "image/png"
                        if not body:
                            self.send_error(404)
                            return
                    else:
                        body, kind = (PAGE if url.path == "/" else CORE_PAGE).read_bytes(), "text/html; charset=utf-8"
                    self.send_response(200)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
                elif url.path == "/events":
                    self._events("view=core" in url.query)
                else:
                    self.send_error(404)

            def _events(self, core=False):
                q: queue.Queue = queue.Queue(maxsize=500)
                with hub._lock:
                    q.put(hub._state)
                    for m in hub._history:
                        q.put({**m, "old": True})
                    if hub._check:
                        q.put(hub._check)
                    hub._clients.append(q)
                if core:
                    hub.core_ready.set()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    while True:
                        try:
                            msg = q.get(timeout=15)
                            self.wfile.write(f"data: {json.dumps(msg)}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with hub._lock:
                        hub._clients.remove(q)

            def do_POST(self):
                path = urlparse(self.path).path
                if path not in ("/ask", "/stop", "/check", "/open", "/launch", "/job") or not self._allowed(self.headers.get("X-Louie-Token", "")):
                    self.send_error(403)
                    return
                if path in ("/launch", "/job"):                    # only shortcuts listed in core_dock.py can be opened
                    import core_dock
                    try:
                        n = min(int(self.headers.get("Content-Length", 0)), 8000)
                        asked = json.loads(self.rfile.read(n))
                        key = str(asked.get("key", ""))
                        problem = core_dock.launch(key) if path == "/launch" else core_dock.give_job(key, str(asked.get("job", "")))
                    except Exception:
                        log.exception("shortcut failed")
                        problem = "That didn't open"
                    body = json.dumps({"problem": problem}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path != "/ask":
                    action = {"/stop": hub.on_stop, "/check": hub.on_check, "/open": hub.on_open}[path]
                    if action:
                        action()
                    self.send_response(204)
                    self.end_headers()
                    return
                try:
                    length = min(int(self.headers.get("Content-Length", 0)), 10_000)
                    text = str(json.loads(self.rfile.read(length)).get("text", "")).strip()[:500]
                except (ValueError, AttributeError):
                    self.send_error(400)
                    return
                if text and hub.on_ask:
                    hub.on_ask(text)
                self.send_response(204)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log.info("HUD server on port %s", self.port)
        return f"http://127.0.0.1:{self.port}/?token={self.token}"
