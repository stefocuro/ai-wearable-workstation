"""The voice terminal without HTTP and without any model. Standard library only.

    python3 -m unittest discover -s assistant
"""
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import AssistantError, SimulatedAdapter  # noqa: E402
from terminal import MAX_QUESTION_CHARS, Terminal, WrongConfirmation  # noqa: E402


class Scripted:
    """An adapter whose behaviour is a function; also records overlaps, which must not happen."""
    name, simulated = "scripted", True

    def __init__(self, work):
        self.work, self.running, self.overlapped, self.resets = work, 0, False, 0

    def start(self): ...
    def close(self): ...

    def reset(self):
        self.overlapped |= self.running > 0
        self.resets += 1

    def answer(self, question, turn):
        self.overlapped |= self.running > 0
        self.running += 1
        try:
            self.work(question, turn)
        finally:
            self.running -= 1


def until(check, timeout=3):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        time.sleep(0.005)


class TerminalTest(unittest.TestCase):
    def terminal(self, work, **options):
        return Terminal(Scripted(work), cols=12, rows=2, **options)

    def test_answer_arrives_in_pieces_and_in_pages(self):
        go = threading.Event()

        def work(question, turn):
            turn.text("one two ")
            go.wait(3)
            turn.text("three four five six seven eight")

        t = self.terminal(work)
        self.assertEqual(t.ask(" hello ")["status"], "thinking")
        until(lambda: t.state()["status"] == "answering")
        self.assertEqual(t.state()["page"], {"index": 1, "of": 1, "lines": ["one two"]})
        go.set()
        self.assertTrue(t.wait(3))
        state = t.full()
        self.assertEqual((state["status"], state["question"]), ("done", "hello"))
        self.assertEqual(state["page"], {"index": 1, "of": 2, "lines": ["one two", "three four"]})
        self.assertEqual(state["answer"], "one two three four five six seven eight")
        self.assertEqual(t.command("next")["page"]["lines"], ["five six", "seven eight"])
        self.assertEqual(t.command("next")["page"]["index"], 2)  # never wraps
        self.assertEqual(t.command("back")["page"]["index"], 1)

    def test_the_page_being_read_does_not_change_while_more_text_arrives(self):
        seen = []

        def work(question, turn):
            for word in ("alpha beta gamma delta " * 20).split():
                turn.text(word + " ")
                seen.append(tuple(t.state()["page"]["lines"]))

        t = self.terminal(work)
        t.ask("x")
        t.wait(3)
        self.assertEqual(len(set(seen[3:])), 1)

    def test_text_on_a_later_page_is_not_sent_again_and_again(self):
        t = self.terminal(lambda q, turn: [turn.text("word ") for _ in range(8)] and None)
        sent = []
        t._publish = lambda state: sent.append(state)
        t.ask("x")
        t.wait(3)
        self.assertTrue(all(a != b for a, b in zip(sent, sent[1:])))

    def test_a_new_question_replaces_the_one_being_answered(self):
        release = threading.Event()

        def work(question, turn):
            if question == "first":
                release.wait(3)
                turn.text("old answer")  # must be refused: nobody is waiting for it
            turn.text("new answer")

        t = self.terminal(work)
        t.ask("first")
        until(lambda: t.adapter.running)
        t.ask("second")
        release.set()
        self.assertTrue(t.wait(3))
        self.assertEqual((t.full()["answer"], t.state()["turn"]), ("new answer", 2))
        self.assertFalse(t.adapter.overlapped)

    def test_a_question_replaced_before_it_started_never_reaches_the_adapter(self):
        release, asked = threading.Event(), []

        def work(question, turn):
            asked.append(question)
            release.wait(3)

        t = self.terminal(work)
        t.ask("a")
        until(lambda: asked)
        t.ask("b")
        t.ask("c")
        release.set()
        t.wait(3)
        self.assertEqual(asked, ["a", "c"])

    def test_stop_keeps_what_was_read_and_calls_back(self):
        called, release = threading.Event(), threading.Event()

        def work(question, turn):
            turn.on_stop(called.set)
            turn.text("half")
            release.wait(3)
            turn.text(" more")

        t = self.terminal(work)
        t.ask("x")
        until(lambda: t.state()["status"] == "answering")
        self.assertEqual(t.command("stop")["status"], "stopped")
        self.assertTrue(called.is_set())
        release.set()
        t.wait(3)
        self.assertEqual((t.full()["answer"], t.state()["status"]), ("half", "stopped"))

    def ask_permission(self, **options):
        result = []
        t = self.terminal(lambda q, turn: result.append(turn.allow("crm: delete", {"client": "one", "ids": [1, 2]})), **options)
        t.ask("x")
        until(lambda: t.state()["confirm"])
        return t, result

    def test_permission_shows_everything_and_needs_its_id(self):
        t, result = self.ask_permission()
        state = t.state()
        text = " ".join(state["page"]["lines"])
        while state["page"]["index"] < state["page"]["of"]:
            state = t.command("next")
            text += " " + " ".join(state["page"]["lines"])
        self.assertEqual(text, "Allow crm: delete? client: one ids: [1, 2]")
        for wrong in (None, "other"):
            with self.assertRaises(WrongConfirmation):
                t.command("allow", wrong)
        self.assertEqual(result, [])
        t.command("allow", state["confirm"]["id"])
        t.wait(3)
        self.assertEqual(result, [True])
        with self.assertRaises(WrongConfirmation):  # a second press does nothing
            t.command("allow", state["confirm"]["id"])

    def test_permission_denied_or_ignored_is_a_no(self):
        t, result = self.ask_permission()
        t.command("deny", t.state()["confirm"]["id"])
        t.wait(3)
        self.assertEqual(result, [False])
        t, result = self.ask_permission(confirm_seconds=0.05)
        t.wait(3)
        self.assertEqual(result, [False])
        self.assertIsNone(t.state()["confirm"])

    def test_stopping_during_a_permission_never_allows_it(self):
        t, result = self.ask_permission()
        t.command("stop")
        t.wait(3)
        self.assertEqual((result, t.state()["confirm"], t.state()["status"]), ([], None, "stopped"))

    def test_errors_reach_the_lens_and_unexpected_ones_stay_in_the_log(self):
        def known(question, turn):
            raise AssistantError("Cannot reach it.")

        def unknown(question, turn):
            raise RuntimeError("secret detail")

        t = self.terminal(known)
        t.ask("x")
        t.wait(3)
        self.assertEqual((t.state()["status"], t.state()["error"]), ("error", "Cannot reach it."))
        self.assertEqual(t.state()["page"]["lines"], ["Cannot reach", "it."])
        t = self.terminal(unknown)
        stderr, sys.stderr = sys.stderr, open("/dev/null", "w")
        try:
            t.ask("x")
            t.wait(3)
        finally:
            sys.stderr.close()
            sys.stderr = stderr
        self.assertNotIn("secret", t.state()["error"])

    def test_new_forgets_and_bad_input_is_refused(self):
        t = self.terminal(lambda q, turn: turn.text("hi"))
        t.ask("x")
        t.wait(3)
        self.assertEqual(t.command("new")["status"], "idle")
        t.wait(3)
        self.assertEqual((t.adapter.resets, t.full()["answer"]), (1, ""))
        for bad in ("", "  ", "x" * (MAX_QUESTION_CHARS + 1)):
            with self.assertRaises(ValueError):
                t.ask(bad)
        with self.assertRaises(ValueError):
            t.command("jump")

    def test_simulated_assistant_says_so(self):
        t = Terminal(SimulatedAdapter(delay=0))
        t.ask("what is pending?")
        t.wait(3)
        self.assertTrue(t.state()["assistant"]["simulated"])
        self.assertIn("No AI is connected", t.full()["answer"])
        t.ask("add a task")
        until(lambda: t.state()["confirm"])
        t.command("deny", t.state()["confirm"]["id"])
        t.wait(3)
        self.assertIn("Nothing was changed", t.full()["answer"])


if __name__ == "__main__":
    unittest.main()
