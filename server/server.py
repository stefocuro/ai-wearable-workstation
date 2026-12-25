"""Teleprompter server. Standard library only.

    GET  /state           current section as JSON
    POST /cmd/<command>   next | back | repeat | first | next_video | prev_video
    GET  /events          Server-Sent Events: one `state` event now and one after every command
    GET  /sim             the simulated lens page (sim/lens.html); static, no token, holds no data

The watch (or anything else) sends commands; the glasses listen on /events and draw the text.
Every request except /sim needs `Authorization: Bearer $PROMPTER_TOKEN`. It binds to 127.0.0.1 unless
PROMPTER_HOST says otherwise (for example the machine's Tailscale address).

    PROMPTER_TOKEN=... python3 server/server.py core/sample-shoot.json
"""
from __future__ import annotations

import hmac
import json
import os
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))
from prompter import COMMANDS, Prompter, Shoot  # noqa: E402

KEEPALIVE_SECONDS = 15
SIM_PAGE = Path(__file__).resolve().parent.parent / "sim" / "lens.html"
# The page is self-contained and may only talk back to the server that served it.
SIM_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'"


class Hub:
    """One prompter, many listeners."""

    def __init__(self, prompter: Prompter) -> None:
        self.prompter = prompter
        self.lock = threading.Lock()
        self.listeners: set[queue.Queue] = set()

    def state(self) -> dict:
        with self.lock:
            return self.prompter.state()

    def apply(self, command: str) -> dict:
        with self.lock:
            state = self.prompter.apply(command)
            for q in self.listeners:
                q.put(state)
        return state

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self.lock:
            q.put(self.prompter.state())
            self.listeners.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            self.listeners.discard(q)


def make_handler(hub: Hub, token: str):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:  # keep stdout quiet; no tokens in logs
            pass

        def _authorized(self) -> bool:
            sent = self.headers.get("Authorization", "")
            return hmac.compare_digest(sent, f"Bearer {token}")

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
            self.send_header("Content-Security-Policy", SIM_CSP)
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
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            q = hub.subscribe()
            try:
                while True:
                    try:
                        state = q.get(timeout=KEEPALIVE_SECONDS)
                        chunk = f"event: state\ndata: {json.dumps(state, ensure_ascii=False)}\n\n"
                    except queue.Empty:
                        chunk = ": keepalive\n\n"
                    self.wfile.write(chunk.encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                hub.unsubscribe(q)
                self.close_connection = True

    return Handler


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: PROMPTER_TOKEN=... python3 server/server.py <shoot.json>")
    token = os.environ.get("PROMPTER_TOKEN", "")
    if len(token) < 16:
        sys.exit("PROMPTER_TOKEN must be set and at least 16 characters long")
    hub = Hub(Prompter(Shoot.load(sys.argv[1])))
    host = os.environ.get("PROMPTER_HOST", "127.0.0.1")
    port = int(os.environ.get("PROMPTER_PORT", "8765"))
    server = ThreadingHTTPServer((host, port), make_handler(hub, token))
    server.daemon_threads = True
    print(f"prompter listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
