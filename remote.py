"""Talk to Louie from your iPhone (Siri Shortcut) over Tailscale.

Listens ONLY on this Mac's Tailscale address (100.x.x.x), so only your own Tailscale devices can
reach it, and every request must carry the secret key from config.REMOTE_KEY_FILE.

    POST http://<mac>.ts.net:8765/ask   header X-Louie-Key: <key>   body {"text": "..."}
    -> {"reply": "what Louie says"}            (the iPhone reads the reply out)
    POST http://<mac>.ts.net:8765/talk  same header and body
    -> {"reply": ""}                            (the iPhone is just the mic: Louie answers out loud on the Mac)
"""
import ipaddress
import json
import logging
import secrets
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

import config

log = logging.getLogger("louie.remote")
TAILNET = ipaddress.ip_network("100.64.0.0/10")


def remote_key() -> str:
    """The secret the iPhone Shortcut sends. Made once, kept in Application Support."""
    f = config.REMOTE_KEY_FILE
    if f.exists():
        return f.read_text().strip()
    f.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(18)
    f.write_text(key)
    f.chmod(0o600)
    return key


def tailscale_ip() -> str | None:
    """This Mac's Tailscale address, read from its network interfaces (works without the Tailscale CLI)."""
    try:
        out = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "inet":
            try:
                if ipaddress.ip_address(parts[1]) in TAILNET:
                    return parts[1]
            except ValueError:
                pass
    return None


class RemoteServer:
    """`ask(text) -> reply` is supplied by the app; requests are handled one at a time."""

    def __init__(self, ask: Callable[[str], str], talk: Callable[[str], None] | None = None):
        self.ask = ask
        self.talk = talk
        self.key = remote_key()
        self._busy = threading.Lock()

    def start(self):
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, code: int, payload: dict):
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/ping" and self._authorized():
                    self._reply(200, {"reply": "Louie is online."})
                else:
                    self._reply(403, {"reply": "Not allowed."})

            def _authorized(self) -> bool:
                from_tailnet = ipaddress.ip_address(self.client_address[0]) in TAILNET
                key_ok = secrets.compare_digest(self.headers.get("X-Louie-Key", ""), server.key)
                return from_tailnet and key_ok

            def do_POST(self):
                if self.path not in ("/ask", "/talk") or not self._authorized():
                    log.warning("refused request from %s", self.client_address[0])
                    self._reply(403, {"reply": "Not allowed."})
                    return
                try:
                    length = min(int(self.headers.get("Content-Length", 0)), 20_000)
                    raw = self.rfile.read(length).decode("utf-8", "replace")
                    try:
                        text = str(json.loads(raw).get("text", ""))
                    except (ValueError, AttributeError):
                        text = raw  # plain text body also accepted
                    text = text.strip()[:1000]
                except ValueError:
                    self._reply(400, {"reply": "Bad request."})
                    return
                if not text and not (self.path == "/talk" and server.talk):
                    self._reply(200, {"reply": "I didn't catch anything. Try again?"})
                    return
                if self.path == "/talk" and server.talk:      # answer on the Mac, not on the phone
                    server.talk(text)
                    self._reply(200, {"reply": ""})
                    return
                if not server._busy.acquire(timeout=60):
                    self._reply(200, {"reply": "I'm still busy with your last request. Try again in a moment."})
                    return
                try:
                    reply = server.ask(text)
                except Exception:
                    log.exception("remote request failed")
                    reply = "Sorry, something went wrong on the Mac."
                finally:
                    server._busy.release()
                self._reply(200, {"reply": reply or "Done."})

        while True:  # wait for Tailscale to be up (e.g. right after login)
            ip = tailscale_ip()
            if ip:
                try:
                    httpd = ThreadingHTTPServer((ip, config.REMOTE_PORT), Handler)
                    httpd.daemon_threads = True
                    log.info("iPhone connection ready on the Tailscale network, port %s", config.REMOTE_PORT)
                    httpd.serve_forever()
                except OSError as e:
                    log.warning("iPhone connection could not start (%s); retrying", e)
            else:
                log.info("waiting for Tailscale to connect before starting the iPhone connection")
            time.sleep(30)
