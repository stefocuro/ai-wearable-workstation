"""The Claude adapter: the real Anthropic SDK and a real MCP server, against a local stand-in for the
API. Nothing here reaches Anthropic or costs anything, so it does not show that the real API accepts
these requests. Skipped when assistant/requirements.txt is not installed.

    python3 -m unittest discover -s assistant
"""
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    import anthropic
    import mcp  # noqa: F401
    from claude import ClaudeAdapter
    from mcp_tools import load_config
except ImportError as missing:
    raise unittest.SkipTest(f"not installed: {missing}")

from terminal import Terminal  # noqa: E402
from test_terminal import until  # noqa: E402


def text(value):
    return {"type": "text", "text": value}


def call(name, arguments, id="toolu_1"):
    return {"type": "tool_use", "id": id, "name": name, "input": arguments}


THINKING = {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJl"}


class FakeApi:
    """Answers /v1/messages with the next scripted reply, as the API streams it, and keeps the requests."""

    def __init__(self):
        self.replies, self.requests = [], []
        self.gate = threading.Event()  # a reply with "wait" stops halfway until this is set
        self.gate.set()
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): ...

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                api.requests.append({"body": body, "beta": self.headers.get("anthropic-beta"), "path": self.path})
                reply = api.replies.pop(0)
                if "status" in reply:
                    data = json.dumps({"type": "error", "error": {"type": "x", "message": "detail"}}).encode()
                    self.send_response(reply["status"])
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    return self.wfile.write(data)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                with contextlib.suppress(OSError):
                    for event in api.events(reply):
                        if event is None:
                            api.gate.wait(5)
                            continue
                        self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                        self.wfile.flush()

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"

    @staticmethod
    def events(reply):
        usage = {"input_tokens": 1, "output_tokens": 1}
        yield {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "content": [],
               "model": "claude-opus-5-6", "stop_reason": None, "stop_sequence": None, "usage": usage}}
        for index, block in enumerate(reply["content"]):
            empty = {"text": {"type": "text", "text": ""}, "tool_use": {**block, "input": {}},
                     "thinking": {"type": "thinking", "thinking": "", "signature": ""}}.get(block["type"], block)
            yield {"type": "content_block_start", "index": index, "content_block": empty}
            deltas = []
            if block["type"] == "text":
                half = len(block["text"]) // 2
                deltas = [{"type": "text_delta", "text": part} for part in (block["text"][:half], block["text"][half:])]
            elif block["type"] == "tool_use":
                deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
            elif block["type"] == "thinking":
                deltas = [{"type": "signature_delta", "signature": block["signature"]}]
            for n, delta in enumerate(deltas):
                yield {"type": "content_block_delta", "index": index, "delta": delta}
                if n == 0 and reply.get("wait"):
                    yield None
            yield {"type": "content_block_stop", "index": index}
        stop = reply.get("stop") or ("tool_use" if any(b["type"] == "tool_use" for b in reply["content"]) else "end_turn")
        yield {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": usage}
        yield {"type": "message_stop"}

    def close(self):
        self.gate.set()
        self.http.shutdown()
        self.http.server_close()


class ClaudeTest(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.addCleanup(self.api.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tasks = Path(folder.name) / "tasks.txt"
        self.log = io.StringIO()
        redirect = contextlib.redirect_stderr(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def open(self, servers=True, **options):
        config = {"demo": {"command": sys.executable, "args": [str(HERE / "fixtures" / "demo_mcp.py")],
                           "env": {"DEMO_MARK": "marked", "DEMO_TASKS": str(self.tasks)},
                           "allow": ["list_pending", "fail", "slow", "die"]}} if servers else {}
        client = anthropic.AsyncAnthropic(api_key="not-a-key", base_url=self.api.url, max_retries=0)
        self.adapter = ClaudeAdapter(config, client=client, **options)
        self.adapter.start()
        self.addCleanup(self.adapter.close)
        return Terminal(self.adapter)

    def ask(self, terminal, question, *replies):
        self.api.replies += replies
        terminal.ask(question)
        self.assertTrue(terminal.wait(10))
        return terminal.full()

    def sent(self, n=-1):
        return self.api.requests[n]["body"]

    def test_plain_answer_and_the_request_it_sends(self):
        t = self.open(servers=False, instructions="Call me Sam.")
        state = self.ask(t, "hi", {"content": [THINKING, text("Hello there.")]})
        self.assertEqual((state["status"], state["answer"]), ("done", "Hello there."))
        body = self.sent()
        self.assertEqual((body["model"], body["output_config"], body["fallbacks"]),
                         ("claude-opus-5-6", {"effort": "low"}, "default"))
        self.assertIn("server-side-fallback-2026-07-01", self.api.requests[-1]["beta"])
        self.assertTrue(body["system"].endswith("Call me Sam."))
        self.assertRegex(body["messages"][0]["content"], r"^\[\w+ \d{4}-\d\d-\d\d \d\d:\d\d\]\nhi$")
        for banned in ("thinking", "temperature", "tool_choice"):  # this model rejects or does not need them
            self.assertNotIn(banned, body)

    def test_history_only_grows_and_keeps_thinking_blocks(self):
        t = self.open()
        self.ask(t, "one", {"content": [THINKING, call("demo__list_pending", {"client": "acme"})]},
                 {"content": [text("Film hook 2.")]})
        self.ask(t, "two", {"content": [text("Yes.")]})
        first, second, third = (self.sent(n) for n in range(3))
        self.assertEqual(second["messages"][:1], first["messages"])
        self.assertEqual(third["messages"][:3], second["messages"])
        self.assertEqual(second["messages"][1]["content"][0], THINKING)
        self.assertEqual((first["tools"], first["system"]), (third["tools"], third["system"]))

    def test_allowed_tool_runs_without_asking(self):
        t = self.open()
        state = self.ask(t, "pending?", {"content": [call("demo__list_pending", {"client": "acme"})]},
                         {"content": [text("Film hook 2.")]})
        self.assertEqual(state["answer"], "Film hook 2.")
        result = self.sent()["messages"][-1]["content"][0]
        self.assertEqual((result["tool_use_id"], result["is_error"]), ("toolu_1", False))
        self.assertEqual(result["content"][0]["text"], "acme: film hook 2 (marked)")

    def decide(self, command):
        t = self.open()
        self.api.replies += [{"content": [call("demo__add_task", {"task": "buy tape"})]}, {"content": [text("Ok.")]}]
        t.ask("add it")
        until(lambda: t.state()["confirm"], 10)
        confirm = t.state()["confirm"]
        self.assertEqual((confirm["tool"], confirm["arguments"]), ("demo: add_task", {"task": "buy tape"}))
        self.assertFalse(self.tasks.exists())  # nothing has run yet
        t.command(command, confirm["id"])
        self.assertTrue(t.wait(10))
        return self.sent()["messages"][-1]["content"][0]

    def test_other_tools_wait_for_permission(self):
        self.assertFalse(self.decide("allow")["is_error"])
        self.assertEqual(self.tasks.read_text(), "buy tape\n")

    def test_denied_tool_does_not_run(self):
        result = self.decide("deny")
        self.assertTrue(result["is_error"])
        self.assertIn("did not allow", result["content"])
        self.assertFalse(self.tasks.exists())

    def test_failing_and_unknown_tools_are_reported_to_the_model(self):
        t = self.open()
        self.ask(t, "x", {"content": [call("demo__fail", {}, "a"), call("nope", {}, "b")]}, {"content": [text("It failed.")]})
        results = self.sent()["messages"][-1]["content"]
        self.assertEqual([(r["tool_use_id"], r["is_error"]) for r in results], [("a", True), ("b", True)])

    def test_server_that_dies_comes_back(self):
        t = self.open()
        self.ask(t, "x", {"content": [call("demo__die", {})]}, {"content": [text("Gone.")]})
        result = self.sent()["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertIn("may or may not", result["content"][0]["text"])
        self.ask(t, "y", {"content": [call("demo__list_pending", {"client": "acme"})]}, {"content": [text("Back.")]})
        self.assertFalse(self.sent()["messages"][-1]["content"][0]["is_error"])

    def test_server_over_http_that_restarts(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]

        def launch():
            process = subprocess.Popen([sys.executable, str(HERE / "fixtures" / "demo_mcp.py"), str(port)],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            until(lambda: not socket.socket().connect_ex(("127.0.0.1", port)), 10)
            return process

        process = launch()
        self.adapter = ClaudeAdapter({"web": {"url": f"http://127.0.0.1:{port}/mcp", "allow": ["list_pending"]}},
                                     client=anthropic.AsyncAnthropic(api_key="x", base_url=self.api.url))
        self.adapter.start()
        self.addCleanup(self.adapter.close)
        t = Terminal(self.adapter)
        tool = {"content": [call("web__list_pending", {"client": "acme"})]}
        self.ask(t, "one", tool, {"content": [text("1")]})
        self.assertFalse(self.sent()["messages"][-1]["content"][0]["is_error"])
        process.kill()
        process.wait()
        self.ask(t, "two", tool, {"content": [text("2")]})
        self.assertTrue(self.sent()["messages"][-1]["content"][0]["is_error"])
        launch()

        def works_again():
            self.ask(t, "three", tool, {"content": [text("3")]})
            return not self.sent()["messages"][-1]["content"][0]["is_error"]
        until(works_again, 20)

    def test_no_credentials_is_explained(self):
        empty = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
        code = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom claude import ClaudeAdapter\n"
                "from terminal import Terminal\na = ClaudeAdapter({}); a.start(); t = Terminal(a)\n"
                "t.ask('hi'); t.wait(10); print(t.state()['error'])")
        with tempfile.TemporaryDirectory() as home:
            run = subprocess.run([sys.executable, "-c", code, str(HERE)], env={**empty, "HOME": home},
                                 capture_output=True, text=True, timeout=20)
        self.assertIn("credentials", run.stdout)

    def test_missing_server_does_not_stop_the_rest(self):
        client = anthropic.AsyncAnthropic(api_key="x", base_url=self.api.url)
        self.adapter = ClaudeAdapter({"gone": {"command": "/no/such/program"}}, client=client)
        self.adapter.start()
        self.addCleanup(self.adapter.close)
        state = self.ask(Terminal(self.adapter), "hi", {"content": [text("Hello.")]})
        self.assertEqual((state["answer"], self.sent()["tools"]), ("Hello.", []))

    def test_stop_halfway_leaves_no_trace_of_the_question(self):
        t = self.open(servers=False)
        self.api.gate.clear()
        self.api.replies += [{"content": [text("A long answer.")], "wait": True}]
        t.ask("first")
        until(lambda: t.state()["status"] == "answering")
        t.command("stop")
        self.assertTrue(t.wait(2))  # without waiting for the model to finish
        self.api.gate.set()
        self.ask(t, "second", {"content": [text("Yes.")]})
        self.assertEqual(len(self.sent()["messages"]), 1)
        self.assertIn("second", self.sent()["messages"][0]["content"])

    def test_stop_during_a_tool_still_answers_every_call(self):
        t = self.open()
        self.api.replies += [{"content": [call("demo__slow", {}, "a"), call("demo__list_pending", {"client": "x"}, "b")]}]
        t.ask("first")
        until(lambda: t.state()["activity"] == "demo: slow", 10)
        t.command("stop")
        self.assertTrue(t.wait(5))
        self.ask(t, "second", {"content": [text("Yes.")]})
        messages = self.sent()["messages"]
        self.assertEqual([m["role"] for m in messages], ["user", "assistant", "user", "user", "user"])
        results = messages[2]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["a", "b"])
        self.assertIn("may or may not", results[0]["content"])
        self.assertIn("Not run", results[1]["content"])

    def test_stop_during_a_permission(self):
        t = self.open()
        self.api.replies += [{"content": [call("demo__add_task", {"task": "no"})]}]
        t.ask("first")
        until(lambda: t.state()["confirm"], 10)
        t.command("stop")
        self.assertTrue(t.wait(5))
        self.assertFalse(self.tasks.exists())
        self.ask(t, "second", {"content": [text("Yes.")]})
        self.assertIn("Not run", self.sent()["messages"][2]["content"][0]["content"])

    def test_api_problems_become_short_messages(self):
        t = self.open(servers=False)
        for status, words in ((401, "credentials"), (404, "Unknown model"), (429, "rate limit"), (529, "not available"), (400, "log")):
            state = self.ask(t, "x", {"status": status})
            self.assertEqual(state["status"], "error")
            self.assertIn(words, state["error"])
        self.assertIn("detail", self.log.getvalue())
        self.assertEqual(self.ask(t, "y", {"content": [text("Fine.")]})["answer"], "Fine.")
        self.assertEqual(len(self.sent()["messages"]), 1)

    def test_refusal_and_cut_answers(self):
        t = self.open(servers=False)
        self.assertIn("declined", self.ask(t, "x", {"content": [], "stop": "refusal"})["error"])
        state = self.ask(t, "x", {"content": [text("Half an")], "stop": "max_tokens"})
        self.assertEqual((state["answer"], state["status"]), ("Half an", "error"))

    def test_a_cut_off_tool_call_never_runs(self):
        t = self.open()
        state = self.ask(t, "x", {"content": [call("demo__list_pending", {"client": "a"})], "stop": "max_tokens"})
        self.assertEqual((state["status"], len(self.api.requests)), ("error", 1))

    def test_reset_starts_over(self):
        t = self.open(servers=False)
        self.ask(t, "one", {"content": [text("1")]})
        t.command("new")
        self.ask(t, "two", {"content": [text("2")]})
        self.assertEqual(len(self.sent()["messages"]), 1)

    def test_fallback_halfway_is_echoed_without_the_first_models_unfinished_work(self):
        t = self.open(servers=False)
        boundary = {"type": "fallback", "from": {"model": "claude-opus-5-6"}, "to": {"model": "claude-opus-4-8"}}
        self.ask(t, "one", {"content": [THINKING, text("Start "), boundary, text("and end.")]})
        self.ask(t, "two", {"content": [text("2")]})
        self.assertEqual([b["type"] for b in self.sent()["messages"][1]["content"]], ["text", "fallback", "text"])


class ConfigTest(unittest.TestCase):
    def load(self, servers):
        with tempfile.NamedTemporaryFile("w", suffix=".json") as file:
            json.dump({"mcpServers": servers}, file)
            file.flush()
            return load_config(file.name)

    def test_secrets_come_from_the_environment(self):
        os.environ["DEMO_SECRET"] = "abc"
        self.addCleanup(os.environ.pop, "DEMO_SECRET")
        config = self.load({"a": {"url": "http://x", "headers": {"Authorization": "Bearer ${DEMO_SECRET}"}}})
        self.assertEqual(config["a"]["headers"]["Authorization"], "Bearer abc")
        with self.assertRaisesRegex(ValueError, "NOT_SET_ANYWHERE"):
            self.load({"a": {"url": "http://${NOT_SET_ANYWHERE}"}})

    def test_bad_configs_are_refused(self):
        for bad in ({"a b": {"url": "x"}}, {"a": {}}, {"a": {"url": "x", "command": "y"}}, {"a": {"url": "x", "allow": "all"}}):
            with self.assertRaises(ValueError):
                self.load(bad)


if __name__ == "__main__":
    unittest.main()
