"""The voice terminal: one question in, an answer out in pieces, already cut into display pages.

Standard library only. It knows nothing about HTTP (server/server.py) or about any model
(assistant/adapter.py).
"""
from __future__ import annotations

import json
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter import Adapter, AssistantError, Stopped  # noqa: E402
from broadcast import MAX_LISTENERS, Broadcaster  # noqa: E402
from prompter import PAGE_COLS, PAGE_ROWS, paginate  # noqa: E402

COMMANDS = ("next", "back", "first", "stop", "new", "allow", "deny")
MAX_QUESTION_CHARS = 4000
CONFIRM_SECONDS = 60


class WrongConfirmation(Exception):
    """allow/deny for something that is not what is on the lens now."""


class _Turn:
    """The side of a question the adapter talks to (see adapter.Turn)."""

    def __init__(self, terminal: "Terminal") -> None:
        self._terminal = terminal
        self._callbacks: list[Callable[[], object]] = []
        self.stopped = False
        self.decided = threading.Event()
        self.allowed = False
        self.thread: threading.Thread | None = None

    def text(self, delta: str) -> None:
        with self._terminal.lock:
            self._check()
            self._terminal._add_text(delta)

    def activity(self, label: str) -> None:
        with self._terminal.lock:
            self._check()
            self._terminal._set(status="tool" if label else "thinking", activity=label)

    def allow(self, tool: str, arguments: dict) -> bool:
        terminal = self._terminal
        with terminal.lock:
            self._check()
            self.decided.clear()
            self.allowed = False
            terminal._ask_permission(tool, arguments)
        self.decided.wait(terminal.confirm_seconds)
        with terminal.lock:
            self._check()
            allowed, self.allowed = self.allowed, False
            terminal._set(status="tool", activity=tool if allowed else "", confirm=None, confirm_page=0)
            return allowed

    def on_stop(self, callback: Callable[[], object]) -> None:
        with self._terminal.lock:
            if not self.stopped:
                self._callbacks.append(callback)
                return
        callback()

    def _check(self) -> None:
        if self.stopped:
            raise Stopped

    def _stop(self) -> list[Callable[[], object]]:
        self.stopped = True
        self.decided.set()
        callbacks, self._callbacks = self._callbacks, []
        return callbacks


class Terminal(Broadcaster):
    def __init__(self, adapter: Adapter, cols: int = PAGE_COLS, rows: int = PAGE_ROWS,
                 max_listeners: int = MAX_LISTENERS, confirm_seconds: float = CONFIRM_SECONDS) -> None:
        super().__init__(max_listeners)
        self.adapter = adapter
        self.cols, self.rows = cols, rows
        self.confirm_seconds = confirm_seconds
        self._count = 0
        self._current: _Turn | None = None
        self._last_thread: threading.Thread | None = None
        self._clear()

    def _clear(self) -> None:
        self._status = "idle"
        self._question = self._answer = self._activity = self._error = ""
        self._page = self._confirm_page = 0
        self._confirm: dict | None = None
        self._pages = [[""]]
        self._confirm_pages = [[""]]

    # ---- state ---------------------------------------------------------------------------------
    def _snapshot(self) -> dict:
        pages = self._confirm_pages if self._confirm else self._pages
        index = self._confirm_page if self._confirm else self._page
        return {
            "assistant": {"name": self.adapter.name, "simulated": self.adapter.simulated},
            "turn": self._count,
            "status": self._status,
            "question": self._question,
            "activity": self._activity,
            "confirm": dict(self._confirm) if self._confirm else None,
            "error": self._error or None,
            "page": {"index": index + 1, "of": len(pages), "lines": list(pages[index])},
        }

    def full(self) -> dict:
        """The state plus the whole answer, for clients that read it aloud or keep it."""
        with self.lock:
            return {**self._snapshot(), "answer": self._answer}

    def _set(self, **fields) -> None:
        for name, value in fields.items():
            setattr(self, "_" + name, value)
        self._publish(self._snapshot())

    def _add_text(self, delta: str) -> None:
        before = None if self._status != "answering" else self._snapshot()
        self._answer += delta
        # The wrap is greedy, so text added at the end never changes the pages already read.
        self._pages = paginate(self._answer, self.cols, self.rows)
        self._status, self._activity = "answering", ""
        after = self._snapshot()
        if after != before:  # text landing on a later page is not news until the page count changes
            self._publish(after)

    def _ask_permission(self, tool: str, arguments: dict) -> None:
        # Everything the tool will receive is shown: what the wearer allows is exactly what runs.
        shown = [f"Allow {tool}?"]
        for key, value in arguments.items():
            shown.append(f"{key}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}")
        self._confirm_pages = paginate("\n".join(shown), self.cols, self.rows)
        self._set(status="confirm", activity=tool, confirm_page=0,
                  confirm={"id": secrets.token_hex(4), "tool": tool, "arguments": arguments})

    # ---- commands ------------------------------------------------------------------------------
    def ask(self, question: str) -> dict:
        """Start answering. A question asked while another is being answered replaces it."""
        question = question.strip()
        if not question:
            raise ValueError("empty question")
        if len(question) > MAX_QUESTION_CHARS:
            raise ValueError(f"question longer than {MAX_QUESTION_CHARS} characters")
        with self.lock:
            callbacks = self._stop_current()
            self._count += 1
            self._clear()
            turn = self._current = _Turn(self)
            self._start(self._run, turn, question)
            self._set(status="thinking", question=question)
            state = self._snapshot()
        self._call(callbacks)
        return state

    def command(self, name: str, confirm_id: str | None = None) -> dict:
        if name not in COMMANDS:
            raise ValueError(f"unknown command: {name!r}")
        callbacks: list = []
        with self.lock:
            if name in ("allow", "deny"):
                if not self._confirm or self._current is None or confirm_id != self._confirm["id"] \
                        or self._current.decided.is_set():
                    raise WrongConfirmation
                self._current.allowed = name == "allow"
                self._current.decided.set()
            elif name in ("next", "back", "first"):
                self._move(name)
            elif name == "stop":
                if self._current is not None:
                    callbacks = self._stop_current()
                    self._set(status="stopped", activity="", confirm=None)
            elif name == "new":
                callbacks = self._stop_current()
                self._clear()
                self._start(self.adapter.reset)
                self._set()
            state = self._snapshot()
        self._call(callbacks)
        return state

    def _move(self, name: str) -> None:
        pages = self._confirm_pages if self._confirm else self._pages
        field = "confirm_page" if self._confirm else "page"
        index = getattr(self, "_" + field)
        index = {"next": min(index + 1, len(pages) - 1), "back": max(index - 1, 0), "first": 0}[name]
        self._set(**{field: index})

    def _stop_current(self) -> list[Callable[[], object]]:
        turn, self._current = self._current, None
        return turn._stop() if turn else []

    @staticmethod
    def _call(callbacks: list[Callable[[], object]]) -> None:
        for callback in callbacks:  # outside the lock: they belong to the adapter
            callback()

    # ---- running -------------------------------------------------------------------------------
    def _start(self, work: Callable, *args) -> None:
        """Run `work` after whatever is still winding down: the adapter never gets two calls at once."""
        previous = self._last_thread

        def run() -> None:
            if previous is not None:
                previous.join()
            work(*args)

        self._last_thread = threading.Thread(target=run, daemon=True)
        self._last_thread.start()

    def _run(self, turn: _Turn, question: str) -> None:
        if turn.stopped:  # replaced while it was waiting for the previous one
            return
        error = ""
        try:
            self.adapter.answer(question, turn)
        except Stopped:
            pass
        except AssistantError as problem:
            error = str(problem)
        except Exception as problem:  # noqa: BLE001 - a broken adapter must not leave the lens on "thinking"
            print(f"assistant failed: {type(problem).__name__}: {problem}", file=sys.stderr)
            error = "The assistant failed. See the server log."
        with self.lock:
            if turn.stopped:
                return
            self._current = None
            if error and not self._answer:
                self._pages = paginate(error, self.cols, self.rows)
            self._set(status="error" if error else "done", activity="", confirm=None, error=error)

    def wait(self, timeout: float) -> bool:
        """Until nothing is running. For tests and shutdown."""
        deadline = time.monotonic() + timeout
        with self.lock:
            thread = self._last_thread
        if thread is not None:
            thread.join(max(0.0, deadline - time.monotonic()))
        return thread is None or not thread.is_alive()
