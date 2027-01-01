"""The HTTP server against a real socket on a free local port. Standard library only.

    python3 -m unittest discover -s server
"""
import base64
import hashlib
import http.client
import json
import os
import socket
import subprocess
import sys
import re
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "assistant"))

from prompter import Prompter, Shoot  # noqa: E402
from adapter import SimulatedAdapter  # noqa: E402
from server import Hub, make_handler  # noqa: E402
from terminal import Terminal  # noqa: E402

TOKEN = "test-token-not-a-secret-0123456789"
SIM_LABEL = "SIMULATION — browser render at 480×640. Not captured from glasses."


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.hub = Hub(Prompter(Shoot.load(ROOT / "core" / "sample-shoot.json"), cols=12, rows=2), max_listeners=3)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.hub, TOKEN, heartbeat=0.3, write_timeout=0.5))
        self.httpd.daemon_threads = True
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def call(self, path, method="GET", token=TOKEN):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        request = urllib.request.Request(self.base + path, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def test_state_and_commands_need_the_token(self):
        self.assertEqual(self.call("/state", token=None)[0], 401)
        self.assertEqual(self.call("/state", token="wrong")[0], 401)
        self.assertEqual(self.call("/events", token=None)[0], 401)
        self.assertEqual(self.call("/cmd/next", method="POST", token=None)[0], 401)

    def test_command_moves_the_state(self):
        status, _, body = self.call("/cmd/next_video", method="POST")
        self.assertEqual((status, json.loads(body)["video"]["index"]), (200, 2))
        self.assertEqual(json.loads(self.call("/state")[2])["video"]["index"], 2)
        self.assertEqual(self.call("/cmd/jump", method="POST")[0], 400)
        self.assertEqual(self.call("/nope")[0], 404)

    def test_events_stream_sends_state_on_connect_and_after_a_command(self):
        request = urllib.request.Request(self.base + "/events", headers={"Authorization": f"Bearer {TOKEN}"})
        with urllib.request.urlopen(request, timeout=5) as stream:
            def event():
                lines = []
                while (line := stream.readline().decode().rstrip("\n")) or not lines:
                    lines.append(line)
                self.assertEqual(lines[0], "event: state")
                return json.loads(lines[1].removeprefix("data: "))

            self.assertEqual(event()["video"]["index"], 1)
            self.call("/cmd/next_video", method="POST")
            self.assertEqual(event()["video"]["index"], 2)

    def test_sim_page_is_served_without_token_and_carries_the_label(self):
        for path in ("/sim", "/sim/"):
            status, headers, body = self.call(path, token=None)
            self.assertEqual(status, 200)
            self.assertTrue(headers["Content-Type"].startswith("text/html"))
            self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
            self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
            page = body.decode()
            self.assertIn(SIM_LABEL, page)
            self.assertNotIn(TOKEN, page)

    def test_sim_page_keeps_the_token_out_of_urls_and_storage(self):
        page = (ROOT / "sim" / "lens.html").read_text(encoding="utf-8")
        for banned in ("localStorage", "sessionStorage", "document.cookie", "location.search", "location.hash", "new EventSource", "innerHTML"):
            self.assertFalse(banned in page, f"sim/lens.html must not use {banned}")
        self.assertNotRegex(page, r"""(src|href)=["']https?://""")  # no external resources

    def test_sim_csp_blocks_framing_and_unapproved_scripts(self):
        _, headers, body = self.call("/sim", token=None)
        csp = headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)
        # The only script and style allowed are the page's own, by hash.
        for tag in (b"script", b"style"):
            inline = re.findall(rb"<" + tag + rb">(.*?)</" + tag + rb">", body, re.S)
            self.assertEqual(len(inline), 1)
            digest = base64.b64encode(hashlib.sha256(inline[0]).digest()).decode()
            self.assertIn(f"{tag.decode()}-src 'sha256-{digest}';", csp)
        self.assertNotRegex(body.decode(), r"""<[^>]+\s(style|on\w+)=""")  # nothing inline outside those two blocks

    def test_non_ascii_authorization_returns_401(self):
        for value in ("Bearer \u00e9\u00e9\u00e9", "\u00ff", "Bearer " + TOKEN + "\u00e9"):
            conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
            conn.putrequest("GET", "/state")
            conn.putheader("Authorization", value.encode("latin-1"))
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 401)
            conn.close()

    def test_state_and_stream_carry_the_page(self):
        first = json.loads(self.call("/state")[2])
        self.assertEqual(first["page"]["index"], 1)
        self.assertGreater(first["page"]["of"], 1)  # 12 x 2 pages in this test server
        self.assertTrue(all(len(line) <= 12 for line in first["page"]["lines"]) and len(first["page"]["lines"]) <= 2)
        second = json.loads(self.call("/cmd/next", method="POST")[2])
        self.assertEqual((second["section"]["label"], second["page"]["index"]), ("Hook 1", 2))
        self.assertEqual(json.loads(self.call("/state")[2])["page"], second["page"])
        back = json.loads(self.call("/cmd/back", method="POST")[2])
        self.assertEqual(back["page"], first["page"])

    def stream(self):
        request = urllib.request.Request(self.base + "/events", headers={"Authorization": f"Bearer {TOKEN}"})
        return urllib.request.urlopen(request, timeout=5)

    @staticmethod
    def read_event(stream):
        lines = []
        while (line := stream.readline().decode().rstrip("\n")) or not lines:
            lines.append(line)
        return json.loads(lines[1].removeprefix("data: "))

    def test_idle_stream_gets_the_current_state_again_as_heartbeat(self):
        with self.stream() as stream:
            first = self.read_event(stream)
            self.assertEqual(self.read_event(stream), first)  # nothing changed: same state, ~0.3 s later

    def test_sse_slow_reader_is_bounded_and_fast_reader_keeps_receiving(self):
        # A reader that never takes anything holds one state, the newest, however many commands arrive.
        idle = self.hub.subscribe()
        for _ in range(500):
            last = self.hub.apply("repeat")
        self.assertEqual(idle.pending(), 1)
        self.assertEqual(idle.get(0), last)
        self.hub.unsubscribe(idle)

        # Over the wire: one client opens /events and never reads; another keeps getting every change.
        stuck = socket.create_connection(("127.0.0.1", self.httpd.server_address[1]))
        stuck.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
        stuck.sendall(f"GET /events HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n\r\n".encode())
        try:
            with self.stream() as stream:
                self.read_event(stream)
                for n in range(1, 4):
                    self.call("/cmd/first", method="POST")
                    expected = self.call("/cmd/repeat", method="POST")[2]
                    while (got := self.read_event(stream)) != json.loads(expected):
                        pass
                    self.assertEqual(got["repeats"], 1)
        finally:
            stuck.close()
        deadline = time.monotonic() + 5
        while self.hub.listeners and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(self.hub.listeners), 0)  # both gone: nothing is kept for a closed reader

    def test_listener_count_is_capped(self):
        streams = [self.stream() for _ in range(3)]
        try:
            self.assertEqual(self.call("/events")[0], 503)
            self.assertEqual(self.call("/state")[0], 200)  # everything else keeps working
        finally:
            for stream in streams:
                stream.close()

    def test_refuses_every_interface_unless_asked(self):
        env = {**os.environ, "PROMPTER_TOKEN": TOKEN, "PROMPTER_HOST": "0.0.0.0", "PROMPTER_PORT": "0"}
        env.pop("PROMPTER_ALLOW_ALL_INTERFACES", None)
        run = subprocess.run([sys.executable, str(ROOT / "server" / "server.py"), str(ROOT / "core" / "sample-shoot.json")],
                             env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("refusing to listen on every interface", run.stderr)

    def test_sim_path_is_exact(self):
        self.assertEqual(self.call("/sim?token=x", token=None)[0], 401)
        self.assertEqual(self.call("/sim/../server/server.py", token=None)[0], 401)
        self.assertEqual(self.call("/sim", method="POST", token=None)[0], 401)

    def test_without_an_assistant_the_terminal_routes_say_so(self):
        self.assertEqual(self.call("/assistant")[0], 503)
        self.assertEqual(self.call("/assistant/events")[0], 503)
        self.assertEqual(self.call("/ask", method="POST")[0], 503)
        self.assertEqual(self.call("/assistant", token=None)[0], 401)


class AssistantTest(unittest.TestCase):
    """The voice terminal over HTTP, with the canned assistant."""

    def setUp(self):
        self.terminal = Terminal(SimulatedAdapter(delay=0.005))
        hub = Hub(Prompter(Shoot.load(ROOT / "core" / "sample-shoot.json")))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(hub, TOKEN, heartbeat=5, write_timeout=0.5,
                                                                        terminal=self.terminal))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def call(self, method, path, body=None, token=TOKEN, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, raw if raw is not None else json.dumps(body) if body is not None else None,
                         {"Authorization": f"Bearer {token}"})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def events(self, until_status):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/assistant/events", headers={"Authorization": f"Bearer {TOKEN}"})
        stream, states = conn.getresponse(), []
        try:
            while not states or states[-1]["status"] != until_status:
                line = stream.readline().decode().rstrip("\n")
                if line.startswith("event:"):
                    self.assertEqual(line, "event: assistant")
                elif line:
                    states.append(json.loads(line.removeprefix("data: ")))
        finally:
            stream.close()
            conn.close()
        return states

    def test_question_in_answer_out(self):
        status, state = self.call("POST", "/ask", {"text": "\u00bfqu\u00e9 hay pendiente?"})
        self.assertEqual((status, state["status"], state["question"]), (202, "thinking", "\u00bfqu\u00e9 hay pendiente?"))
        states = self.events("done")
        self.assertIn("answering", [s["status"] for s in states])
        self.assertNotIn("answer", states[-1])  # the stream carries pages; the whole text is in GET /assistant
        full = self.call("GET", "/assistant")[1]
        self.assertIn("No AI is connected", full["answer"])
        self.assertGreater(full["page"]["of"], 1)
        self.assertEqual(self.call("POST", "/assistant/cmd/next")[1]["page"]["index"], 2)

    def test_permission_over_http(self):
        self.call("POST", "/ask", {"text": "add a task"})
        confirm = self.events("confirm")[-1]["confirm"]
        self.assertEqual(self.call("POST", "/assistant/cmd/allow")[0], 409)
        self.assertEqual(self.call("POST", "/assistant/cmd/allow", {"id": "zzz"})[0], 409)
        self.assertEqual(self.call("POST", "/assistant/cmd/allow", {"id": confirm["id"]})[0], 200)
        self.assertIn("you allowed it", " ".join(self.events("done")[-1]["page"]["lines"]))

    def test_bad_requests(self):
        for raw in ("not json", "[]", '"x"', "{}", '{"text": 5}', '{"text": " "}', '{"text": "' + "x" * 4001 + '"}'):
            self.assertEqual(self.call("POST", "/ask", raw=raw)[0], 400, raw[:20])
        self.assertEqual(self.call("POST", "/ask", raw="x" * 40000)[0], 413)
        self.assertEqual(self.call("POST", "/assistant/cmd/jump")[0], 400)
        self.assertEqual(self.call("POST", "/ask", {"text": "x"}, token="wrong")[0], 401)
        self.assertEqual(self.terminal.state()["turn"], 0)

    def test_a_body_that_never_arrives_does_not_hold_the_server(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as half:
            half.sendall(f"POST /ask HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\nContent-Length: 50\r\n\r\n{{".encode())
            self.assertEqual(half.recv(100), b"")  # dropped after the write timeout

    def test_terminal_page_follows_the_same_rules_as_the_lens_page(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/sim/terminal")
        response = conn.getresponse()
        page = response.read().decode()
        conn.close()
        self.assertEqual(response.status, 200)
        self.assertNotIn("unsafe", response.headers["Content-Security-Policy"])
        self.assertIn(SIM_LABEL, page)
        for banned in ("localStorage", "sessionStorage", "document.cookie", "location.search", "location.hash", "new EventSource", "innerHTML"):
            self.assertNotIn(banned, page)
        self.assertNotRegex(page, r"""<[^>]+\s(style|on\w+)=""")


if __name__ == "__main__":
    unittest.main()
