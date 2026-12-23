"""A stand-in for the person at a recording: at the mouse and at the keyboard.

A recording asks for a typed line again and again, between its looks at the
browser. Each time it asks, the person here does the next thing written down
for them: something on the page, a wait until something has happened, or a
line. What they do on the page is done when the recording asks, which is on
the one thread a browser may be driven from.
"""

import time
from collections import deque
from collections.abc import Callable


class Person:
    """What one person does during a recording, in the order it is written."""

    def __init__(self, patience: float = 20.0) -> None:
        self._todo: deque[tuple[str, Callable[[], object] | str]] = deque()
        self._patience = patience
        self._waiting_since: float | None = None

    def does(self, act: Callable[[], object]) -> Person:
        """Do something in the browser, once."""
        self._todo.append(("do", act))
        return self

    def waits(self, ready: Callable[[], object]) -> Person:
        """Go no further until `ready` says so."""
        self._todo.append(("wait", ready))
        return self

    def types(self, *lines: str) -> Person:
        """Type lines at the terminal."""
        self._todo += [("type", line) for line in lines]
        return self

    def presses_ctrl_c(self) -> Person:
        """Break the run off, as Ctrl+C does."""

        def interrupt() -> None:
            raise KeyboardInterrupt

        return self.does(interrupt)

    def line(self) -> str | None:
        """Give the recording a line, or None while busy with something else.

        Once nothing is left to do the person is gone, and so is the keyboard.
        """
        if not self._todo:
            raise EOFError
        kind, what = self._todo[0]
        if isinstance(what, str):
            self._todo.popleft()
            return what
        if kind == "do":
            self._todo.popleft()
            what()
        elif what():
            self._todo.popleft()
            self._waiting_since = None
        else:
            self._waiting_since = self._waiting_since or time.monotonic()
            if time.monotonic() - self._waiting_since > self._patience:
                raise AssertionError("what the person waits for never happened")
        return None
