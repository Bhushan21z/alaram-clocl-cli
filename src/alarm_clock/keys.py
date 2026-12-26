"""Keyboard input while the alarm rings.

``read(timeout)`` never blocks longer than ``timeout`` and returns a raw token
(one key on a TTY, one line from a pipe) or None. The runner interprets tokens.
"""

from __future__ import annotations

import contextlib
import os
import select
import termios
import time
import tty
from collections.abc import Callable, Iterator
from typing import Any, Protocol


class KeySource(Protocol):
    def listening(self) -> contextlib.AbstractContextManager[None]:
        """Context entered while ringing. May change terminal mode; must restore it."""
        ...

    def read(self, timeout: float) -> str | None: ...


def is_foreground(fd: int) -> bool:
    """True if this process owns the terminal on ``fd`` (not started with ``&``)."""
    try:
        return os.tcgetpgrp(fd) == os.getpgrp()
    except OSError:
        return False


ESCAPE_WAIT = 0.03  # seconds: the rest of an escape sequence arrives within this
MAX_LINE = 1024  # bytes: longer unterminated input from a pipe is discarded


class TerminalKeys:
    """Single keypresses from a TTY, in cbreak mode only while ringing.

    Cbreak keeps ISIG, so Ctrl+C still raises KeyboardInterrupt. Input typed before
    the alarm rang is flushed so it cannot dismiss the alarm instantly (ADR-010).
    A background job never touches the terminal: tcsetattr from a background
    process group would stop it with SIGTTOU before it could ring.
    """

    def __init__(self, fd: int, sleep: Callable[[float], None] = time.sleep) -> None:
        self._fd = fd
        self._sleep = sleep
        self._active = False
        self._saved: list[Any] | None = None

    @contextlib.contextmanager
    def listening(self) -> Iterator[None]:
        self._active = True
        try:
            # Switch mode and flush now, before "ALARM" is shown, so a key pressed in
            # response to the message is never discarded. read() retries this in case
            # the job is brought to the foreground (fg) while ringing.
            self._ensure_cbreak()
            yield
        finally:
            self._active = False
            if self._saved is not None:
                saved, self._saved = self._saved, None
                with contextlib.suppress(termios.error):
                    termios.tcsetattr(self._fd, termios.TCSADRAIN, saved)

    def read(self, timeout: float) -> str | None:
        if not self._ensure_cbreak():
            self._sleep(timeout)
            return None
        ready, _, _ = select.select([self._fd], [], [], timeout)
        if not ready:
            return None
        data = os.read(self._fd, 1)
        if not data:  # terminal hung up
            self._sleep(timeout)
            return None
        if data == b"\x1b":
            # Arrow and function keys send ESC + more bytes; Left is ESC [ D, and that
            # "D" must not dismiss the alarm. Swallow the whole sequence.
            self._drain()
            return None
        return data.decode(errors="ignore")

    def _drain(self) -> None:
        for _ in range(16):
            ready, _, _ = select.select([self._fd], [], [], ESCAPE_WAIT)
            if not ready or not os.read(self._fd, 64):
                return

    def _ensure_cbreak(self) -> bool:
        if self._saved is not None:
            return True
        if not self._active or not is_foreground(self._fd):
            return False
        self._saved = termios.tcgetattr(self._fd)
        tty.setcbreak(self._fd, termios.TCSANOW)
        termios.tcflush(self._fd, termios.TCIFLUSH)
        return True


class PipeKeys:
    """Line-based input from a pipe or file, for scripts and tests.

    Reads the raw fd with its own line buffer. Mixing ``select`` with
    ``sys.stdin.readline`` would strand lines in Python's buffer where ``select``
    cannot see them. After EOF it stops selecting: an EOF pipe is always
    "readable", which would otherwise turn the ring loop into a busy loop.
    """

    def __init__(self, fd: int | None, sleep: Callable[[float], None] = time.sleep) -> None:
        self._fd = fd
        self._sleep = sleep
        self._buffer = b""
        self._eof = fd is None
        self._skipping = False  # inside an oversized line: drop bytes up to its newline

    def listening(self) -> contextlib.AbstractContextManager[None]:
        return contextlib.nullcontext()

    def read(self, timeout: float) -> str | None:
        line = self._pop_line()
        if line is not None:
            return line
        if self._eof or self._fd is None:
            self._sleep(timeout)
            return None
        ready, _, _ = select.select([self._fd], [], [], timeout)
        if not ready:
            return None
        chunk = os.read(self._fd, 4096)
        if chunk:
            self._buffer += chunk
            if b"\n" not in self._buffer and len(self._buffer) > MAX_LINE:
                self._buffer, self._skipping = b"", True  # keep memory bounded
        else:
            self._eof = True
            if self._buffer:
                self._buffer += b"\n"
        return self._pop_line()

    def _pop_line(self) -> str | None:
        if self._skipping:
            _, newline, rest = self._buffer.partition(b"\n")
            if not newline:
                self._buffer = b""
                return None
            self._buffer, self._skipping = rest, False
        line, newline, rest = self._buffer.partition(b"\n")
        if not newline:
            return None
        self._buffer = rest
        return (line + newline).decode(errors="ignore")
