"""Teleprompter server. Standard library only.

    GET  /state           current section and page as JSON
    POST /cmd/<command>   next | back | repeat | first | next_video | prev_video
    GET  /events          Server-Sent Events: one `state` event now, one after every command,
                          and the current state again every 15 s as a heartbeat
    GET  /sim             the simulated lens page (sim/lens.html); static, no token, holds no data

The watch (or anything else) sends commands; the glasses listen on /events and draw `page.lines`.
Every request except /sim needs `Authorization: Bearer $PROMPTER_TOKEN`. It binds to 127.0.0.1 unless
PROMPTER_HOST says otherwise (for example the machine's Tailscale address). This is plain HTTP: the
script and the token are readable on any hop that is not itself encrypted, so it refuses to listen on
every interface unless PROMPTER_ALLOW_ALL_INTERFACES=1.

PROMPTER_PAGE_COLS / PROMPTER_PAGE_ROWS set the size of a display page (default 28 x 8, not yet
calibrated on a device).

    PROMPTER_TOKEN=... python3 server/server.py core/sample-shoot.json
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))
from prompter import COMMANDS, PAGE_COLS, PAGE_ROWS, Prompter, Shoot  # noqa: E402

HEARTBEAT_SECONDS = 15      # an idle stream gets the current state again this often
WRITE_TIMEOUT_SECONDS = 10  # a listener that does not take its bytes for this long is dropped
MAX_LISTENERS = 16
SIM_PAGE = Path(__file__).resolve().parent.parent / "sim" / "lens.html"


def sim_csp(page: bytes) -> str:
    """The page is self-contained: only its own inline script and style run (by hash), it may only
    talk back to the server that served it, and it cannot be put in a frame."""
    def hashes(tag: bytes) -> str:
        bodies = re.findall(rb"<" + tag + rb">(.*?)</" + tag + rb">", page, re.S)
        return " ".join("'sha256-" + base64.b64encode(hashlib.sha256(b).digest()).decode() + "'" for b in bodies) or "'none'"
    return (f"default-src 'none'; script-src {hashes(b'script')}; style-src {hashes(b'style')}; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Listener:
    """Holds only the newest state. The state is a snapshot, so a reader that falls behind skips
    the ones in between instead of piling them up in memory."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._state: dict | None = None

    def put(self, state: dict) -> None:
        with self._changed:
            self._state = state
            self._changed.notify()

    def get(self, timeout: float) -> dict | None:
        """The newest state not yet taken, or None if nothing arrives in `timeout` seconds."""
        with self._changed:
            if self._state is None:
                self._changed.wait(timeout)
            state, self._state = self._state, None
            return state

    def pending(self) -> int:
        with self._changed:
            return 0 if self._state is None else 1


class Hub:
    """One prompter, many listeners."""

    def __init__(self, prompter: Prompter, max_listeners: int = MAX_LISTENERS) -> None:
        self.prompter = prompter
        self.lock = threading.Lock()
        self.listeners: set[Listener] = set()
        self.max_listeners = max_listeners

    def state(self) -> dict:
        with self.lock:
            return self.prompter.state()

    def apply(self, command: str) -> dict:
        with self.lock:
            state = self.prompter.apply(command)
            for listener in self.listeners:
                listener.put(state)
        return state

    def subscribe(self) -> Listener | None:
        """A listener already holding the current state, or None when the server is full."""
        listener = Listener()
        with self.lock:
            if len(self.listeners) >= self.max_listeners:
                return None
            listener.put(self.prompter.state())
            self.listeners.add(listener)
        return listener

    def unsubscribe(self, listener: Listener) -> None:
        with self.lock:
            self.listeners.discard(listener)


def make_handler(hub: Hub, token: str, heartbeat: float = HEARTBEAT_SECONDS, write_timeout: float = WRITE_TIMEOUT_SECONDS):
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:  # keep stdout quiet; no tokens in logs
            pass

        def handle(self) -> None:
            try:
                super().handle()
            except ConnectionError:  # the client went away between requests: nothing to report
                pass

        def _authorized(self) -> bool:
            # Bytes, not str: compare_digest raises on non-ASCII text and the request would get no answer.
            sent = self.headers.get("Authorization", "").encode("latin-1", "replace")
            return hmac.compare_digest(sent, expected)

        def _json(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _sim(self) -> None:
            try:
                data = SIM_PAGE.read_bytes()
            except OSError:
                return self._json(404, {"error": "not found"})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", sim_csp(data))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path in ("/sim", "/sim/"):  # exact match: a query string (e.g. ?token=) is a 401
                return self._sim()
            if not self._authorized():
                return self._json(401, {"error": "unauthorized"})
            if self.path == "/state":
                return self._json(200, hub.state())
            if self.path == "/events":
                return self._events()
            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._authorized():
                return self._json(401, {"error": "unauthorized"})
            command = self.path.removeprefix("/cmd/")
            if not self.path.startswith("/cmd/") or command not in COMMANDS:
                return self._json(400, {"error": "unknown command", "commands": list(COMMANDS)})
            self._json(200, hub.apply(command))

        def _events(self) -> None:
            # Subscribe first: a command that lands while the headers are being written is not missed.
            listener = hub.subscribe()
            if listener is None:
                return self._json(503, {"error": "too many listeners"})
            try:
                self.connection.settimeout(write_timeout)  # a stalled reader cannot hold this thread forever
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                while True:
                    # Nothing new: send the current state again. It doubles as the heartbeat, and it is
                    # an ordinary event, so every client transport sees it.
                    state = listener.get(heartbeat) or hub.state()
                    self.wfile.write(f"event: state\ndata: {json.dumps(state, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
            except OSError:  # closed, reset, or the write timed out
                pass
            finally:
                hub.unsubscribe(listener)
                self.close_connection = True

    return Handler


def is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: PROMPTER_TOKEN=... python3 server/server.py <shoot.json>")
    token = os.environ.get("PROMPTER_TOKEN", "")
    if len(token) < 16:
        sys.exit("PROMPTER_TOKEN must be set and at least 16 characters long")
    host = os.environ.get("PROMPTER_HOST", "127.0.0.1")
    port = int(os.environ.get("PROMPTER_PORT", "8765"))
    if host in ("", "0.0.0.0", "::") and os.environ.get("PROMPTER_ALLOW_ALL_INTERFACES") != "1":
        sys.exit("refusing to listen on every interface over plain HTTP: set PROMPTER_HOST to one private "
                 "address (for example the Tailscale one), or PROMPTER_ALLOW_ALL_INTERFACES=1 if you mean it")
    try:
        cols = int(os.environ.get("PROMPTER_PAGE_COLS", PAGE_COLS))
        rows = int(os.environ.get("PROMPTER_PAGE_ROWS", PAGE_ROWS))
        hub = Hub(Prompter(Shoot.load(sys.argv[1]), cols=cols, rows=rows))
    except ValueError as error:
        sys.exit(f"bad shoot file or page size: {error}")
    server = ThreadingHTTPServer((host, port), make_handler(hub, token))
    server.daemon_threads = True
    print(f"prompter listening on http://{host}:{port} (pages of {cols} x {rows})")
    if not is_loopback(host):
        print("warning: plain HTTP beyond this machine. The script and the token are readable on any hop "
              "that is not encrypted; use it only over a private, encrypted network.", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
