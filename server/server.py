"""Teleprompter server. Standard library only.

    GET  /state           current section and page as JSON
    POST /cmd/<command>   next | back | repeat | first | next_video | prev_video
    GET  /events          Server-Sent Events: one `state` event now, one after every command,
                          and the current state again every 15 s as a heartbeat
    GET  /sim             the simulated lens page (sim/lens.html); static, no token, holds no data

With PROMPTER_ASSISTANT=claude (or `simulated`, canned answers) it is also a voice terminal:

    POST /ask                      {"text": "..."}: a question, already turned into text
    GET  /assistant                the answer so far: current page and whole text
    GET  /assistant/events         Server-Sent Events: an `assistant` event whenever the page changes
    POST /assistant/cmd/<command>  next | back | first | stop | new | allow | deny
    GET  /sim/terminal             the simulated lens for the terminal (sim/terminal.html)

The watch (or anything else) sends commands; the glasses listen on /events and draw `page.lines`.
Every request except the /sim pages needs `Authorization: Bearer $PROMPTER_TOKEN`. It binds to 127.0.0.1 unless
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
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(ROOT / "assistant"))
from adapter import SimulatedAdapter  # noqa: E402
from broadcast import MAX_LISTENERS, Broadcaster  # noqa: E402
from prompter import COMMANDS, PAGE_COLS, PAGE_ROWS, Prompter, Shoot  # noqa: E402
from terminal import COMMANDS as TERMINAL_COMMANDS  # noqa: E402
from terminal import Terminal, WrongConfirmation  # noqa: E402

HEARTBEAT_SECONDS = 15      # an idle stream gets the current state again this often
WRITE_TIMEOUT_SECONDS = 10  # a listener that does not take its bytes for this long is dropped
ANSWER_GAP_SECONDS = 0.1    # an answer arrives in many small pieces: send at most 10 states a second
MAX_BODY_BYTES = 32 * 1024
SIM = ROOT / "sim"
SIM_PAGES = {"/sim": SIM / "lens.html", "/sim/": SIM / "lens.html", "/sim/terminal": SIM / "terminal.html"}
NO_ASSISTANT = {"error": "no assistant: start the server with PROMPTER_ASSISTANT"}


def sim_csp(page: bytes) -> str:
    """The page is self-contained: only its own inline script and style run (by hash), it may only
    talk back to the server that served it, and it cannot be put in a frame."""
    def hashes(tag: bytes) -> str:
        bodies = re.findall(rb"<" + tag + rb">(.*?)</" + tag + rb">", page, re.S)
        return " ".join("'sha256-" + base64.b64encode(hashlib.sha256(b).digest()).decode() + "'" for b in bodies) or "'none'"
    return (f"default-src 'none'; script-src {hashes(b'script')}; style-src {hashes(b'style')}; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Hub(Broadcaster):
    """One prompter, many listeners."""

    def __init__(self, prompter: Prompter, max_listeners: int = MAX_LISTENERS) -> None:
        super().__init__(max_listeners)
        self.prompter = prompter

    def _snapshot(self) -> dict:
        return self.prompter.state()

    def apply(self, command: str) -> dict:
        with self.lock:
            state = self.prompter.apply(command)
            self._publish(state)
        return state


def make_handler(hub: Hub, token: str, heartbeat: float = HEARTBEAT_SECONDS, write_timeout: float = WRITE_TIMEOUT_SECONDS,
                 terminal: Terminal | None = None):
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

        def _sim(self, page: Path) -> None:
            try:
                data = page.read_bytes()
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
            if self.path in SIM_PAGES:  # exact match: a query string (e.g. ?token=) is a 401
                return self._sim(SIM_PAGES[self.path])
            if not self._authorized():
                return self._json(401, {"error": "unauthorized"})
            if self.path == "/state":
                return self._json(200, hub.state())
            if self.path == "/events":
                return self._events(hub, "state")
            if self.path in ("/assistant", "/assistant/events"):
                if terminal is None:
                    return self._json(503, NO_ASSISTANT)
                if self.path == "/assistant":
                    return self._json(200, terminal.full())
                return self._events(terminal, "assistant", ANSWER_GAP_SECONDS)
            self._json(404, {"error": "not found"})

        def _body(self) -> dict | None:
            """The JSON object sent, {} if there is none, or None after answering that it is no good."""
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY_BYTES or self.headers.get("Transfer-Encoding"):
                self.close_connection = True  # the rest of the body is unread: this connection cannot be reused
                self._json(413, {"error": f"send Content-Length, at most {MAX_BODY_BYTES} bytes"})
                return None
            if not length:
                return {}
            self.connection.settimeout(write_timeout)
            try:
                raw = self.rfile.read(length)
            except TimeoutError:
                self.close_connection = True
                return None
            self.connection.settimeout(None)
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            if not isinstance(body, dict):
                self._json(400, {"error": "the body must be a JSON object"})
                return None
            return body

        def do_POST(self) -> None:
            if not self._authorized():
                self.close_connection = True  # its body, if any, is left unread
                return self._json(401, {"error": "unauthorized"})
            if (body := self._body()) is None:
                return
            if self.path == "/ask" or self.path.startswith("/assistant/cmd/"):
                return self._assistant(body)
            command = self.path.removeprefix("/cmd/")
            if not self.path.startswith("/cmd/") or command not in COMMANDS:
                return self._json(400, {"error": "unknown command", "commands": list(COMMANDS)})
            self._json(200, hub.apply(command))

        def _assistant(self, body: dict) -> None:
            if terminal is None:
                return self._json(503, NO_ASSISTANT)
            try:
                if self.path == "/ask":
                    text = body.get("text")
                    if not isinstance(text, str):
                        return self._json(400, {"error": 'send {"text": "the question"}'})
                    return self._json(202, terminal.ask(text))
                command = self.path.removeprefix("/assistant/cmd/")
                if command not in TERMINAL_COMMANDS:
                    return self._json(400, {"error": "unknown command", "commands": list(TERMINAL_COMMANDS)})
                self._json(200, terminal.command(command, body.get("id")))
            except WrongConfirmation:
                self._json(409, {"error": "nothing with that id is waiting for an answer"})
            except ValueError as error:
                self._json(400, {"error": str(error)})

        def _events(self, source: Broadcaster, event: str, gap: float = 0) -> None:
            # Subscribe first: a command that lands while the headers are being written is not missed.
            listener = source.subscribe()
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
                    state = listener.get(heartbeat) or source.state()
                    self.wfile.write(f"event: {event}\ndata: {json.dumps(state, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
                    if gap:
                        time.sleep(gap)  # whatever changes meanwhile goes out as one state
            except OSError:  # closed, reset, or the write timed out
                pass
            finally:
                source.unsubscribe(listener)
                self.close_connection = True

    return Handler


def make_assistant(kind: str, cols: int, rows: int):
    """The adapter PROMPTER_ASSISTANT names, or None when it is not set."""
    if not kind:
        return None
    if kind == "simulated":
        return SimulatedAdapter()
    if kind != "claude":
        raise ValueError(f"PROMPTER_ASSISTANT is {kind!r}: use 'claude' or 'simulated'")
    try:
        from claude import DEFAULT_EFFORT, DEFAULT_MODEL, ClaudeAdapter
        from mcp_tools import load_config
    except ImportError as error:
        raise ValueError(f"{error}. Run: pip install -r assistant/requirements.txt") from None
    config, instructions = os.environ.get("ASSISTANT_MCP_CONFIG"), os.environ.get("ASSISTANT_INSTRUCTIONS")
    return ClaudeAdapter(load_config(config) if config else {}, cols=cols, rows=rows,
                         model=os.environ.get("ASSISTANT_MODEL", DEFAULT_MODEL),
                         effort=os.environ.get("ASSISTANT_EFFORT", DEFAULT_EFFORT),
                         instructions=Path(instructions).read_text(encoding="utf-8") if instructions else "")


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
    try:
        assistant = make_assistant(os.environ.get("PROMPTER_ASSISTANT", ""), cols, rows)
    except (ValueError, OSError) as error:
        sys.exit(f"cannot set up the assistant: {error}")
    terminal = None
    if assistant is not None:
        assistant.start()
        terminal = Terminal(assistant, cols=cols, rows=rows)
    server = ThreadingHTTPServer((host, port), make_handler(hub, token, terminal=terminal))
    server.daemon_threads = True
    print(f"prompter listening on http://{host}:{port} (pages of {cols} x {rows}, "
          f"assistant: {assistant.name if assistant else 'none'})")
    if not is_loopback(host):
        print("warning: plain HTTP beyond this machine. The script and the token are readable on any hop "
              "that is not encrypted; use it only over a private, encrypted network.", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if assistant is not None:
            terminal.command("stop")
            terminal.wait(5)
            assistant.close()


if __name__ == "__main__":
    main()
