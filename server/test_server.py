"""The HTTP server against a real socket on a free local port. Standard library only.

    python3 -m unittest discover -s server
"""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))
sys.path.insert(0, str(ROOT / "server"))

from prompter import Prompter, Shoot  # noqa: E402
from server import Hub, make_handler  # noqa: E402

TOKEN = "test-token-not-a-secret-0123456789"
SIM_LABEL = "SIMULATION — browser render at 480×640. Not captured from glasses."


class ServerTest(unittest.TestCase):
    def setUp(self):
        hub = Hub(Prompter(Shoot.load(ROOT / "core" / "sample-shoot.json")))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(hub, TOKEN))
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
        status, _, body = self.call("/cmd/next", method="POST")
        self.assertEqual((status, json.loads(body)["section"]["label"]), (200, "Hook 2"))
        self.assertEqual(json.loads(self.call("/state")[2])["section"]["label"], "Hook 2")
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

            self.assertEqual(event()["section"]["label"], "Hook 1")
            self.call("/cmd/next", method="POST")
            self.assertEqual(event()["section"]["label"], "Hook 2")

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

    def test_sim_path_is_exact(self):
        self.assertEqual(self.call("/sim?token=x", token=None)[0], 401)
        self.assertEqual(self.call("/sim/../server/server.py", token=None)[0], 401)
        self.assertEqual(self.call("/sim", method="POST", token=None)[0], 401)


if __name__ == "__main__":
    unittest.main()
