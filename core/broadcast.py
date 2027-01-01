"""One state, many readers. Used by the teleprompter and by the voice terminal."""
from __future__ import annotations

import threading

MAX_LISTENERS = 16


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


class Broadcaster:
    """Subclasses implement `_snapshot()` and call `_publish()` with `self.lock` held."""

    def __init__(self, max_listeners: int = MAX_LISTENERS) -> None:
        self.lock = threading.RLock()
        self.listeners: set[Listener] = set()
        self.max_listeners = max_listeners

    def _snapshot(self) -> dict:
        raise NotImplementedError

    def _publish(self, state: dict) -> None:
        for listener in self.listeners:
            listener.put(state)

    def state(self) -> dict:
        with self.lock:
            return self._snapshot()

    def subscribe(self) -> Listener | None:
        """A listener already holding the current state, or None when the server is full."""
        listener = Listener()
        with self.lock:
            if len(self.listeners) >= self.max_listeners:
                return None
            listener.put(self._snapshot())
            self.listeners.add(listener)
        return listener

    def unsubscribe(self, listener: Listener) -> None:
        with self.lock:
            self.listeners.discard(listener)
