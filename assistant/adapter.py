"""What an assistant has to implement to sit behind the glasses. Standard library only.

An adapter gets one question at a time and reports back through a `Turn`. It never sees the glasses,
the watch or HTTP, and they never see it, so changing the model changes nothing on the device.
"""
from __future__ import annotations

import re
import time
from typing import Callable, Protocol


class AssistantError(Exception):
    """Something the wearer should read on the lens. Keep the text short and free of secrets."""


class Stopped(Exception):
    """The wearer stopped the answer or asked something else. Let it propagate."""


class Turn(Protocol):
    """One question being answered. Every method raises `Stopped` once the wearer has moved on."""

    def text(self, delta: str) -> None:
        """Add a piece of the answer."""

    def activity(self, label: str) -> None:
        """Say what is going on while there is no text, e.g. 'calendar: list_events'. '' = thinking."""

    def allow(self, tool: str, arguments: dict) -> bool:
        """Show the action on the lens and block until the wearer allows or denies it.
        No answer in time counts as a denial."""

    def on_stop(self, callback: Callable[[], object]) -> None:
        """Call `callback` (from another thread) when the wearer stops this turn."""


class Adapter(Protocol):
    name: str
    simulated: bool  # shown on the lens: a canned answer must never pass for a real one

    def start(self) -> None:
        """Connect to whatever is needed. Called once, before the first question."""

    def answer(self, question: str, turn: Turn) -> None:
        """Answer `question` through `turn`. Return when finished; raise AssistantError on failure.
        Calls never overlap. The adapter keeps the conversation between calls."""

    def reset(self) -> None:
        """Forget the conversation. Never called while `answer` is running."""

    def close(self) -> None: ...


class SimulatedAdapter:
    """No model, no network, no cost: canned answers to try the server, the pages and the buttons."""

    name = "simulated"
    simulated = True

    def __init__(self, delay: float = 0.06) -> None:
        self.delay = delay
        self.questions = 0

    def start(self) -> None: ...

    def close(self) -> None: ...

    def reset(self) -> None:
        self.questions = 0

    def _say(self, turn: Turn, text: str) -> None:
        for word in re.findall(r"\S+\s*", text):
            self._pause(self.delay)
            turn.text(word)

    def _pause(self, seconds: float) -> None:
        time.sleep(seconds)

    def answer(self, question: str, turn: Turn) -> None:
        self.questions += 1
        self._pause(self.delay * 8)
        turn.activity("demo: list_pending")
        self._pause(self.delay * 12)
        if re.search(r"\b(add|save|note|task|apunta|guarda|anota|tarea)\b", question, re.I):
            if turn.allow("demo: add_task", {"client": "demo-restaurant", "task": question}):
                self._say(turn, "Canned answer: you allowed it, and a real tool would have added the task now.")
            else:
                self._say(turn, "Canned answer: not added. Nothing was changed.")
            return
        self._say(turn, (
            f"Canned answer number {self.questions}. No AI is connected.\n\n"
            "With a real assistant, this is where the pending work of a client would be:\n"
            "1. Film the second hook again.\n"
            "2. Send the cut for approval.\n"
            "3. Confirm Tuesday's shoot.\n\n"
            "The text arrives in pieces and the server cuts it into pages, so you can read the first one "
            "while the rest is still being written."
        ))
