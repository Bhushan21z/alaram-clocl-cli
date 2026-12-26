"""Shared fakes. The virtual clock lets the full state machine run in milliseconds."""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import pytest


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.t = start
        self.sleeps: list[float] = []
        self.on_sleep: Callable[[FakeClock], None] | None = None

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        assert seconds > 0, "runner must never sleep zero or negative time (busy loop)"
        self.sleeps.append(seconds)
        self.t += seconds
        if self.on_sleep is not None:
            self.on_sleep(self)


class FakeKeys:
    """Delivers scripted (time, token) events; read() advances the virtual clock."""

    def __init__(self, clock: FakeClock, events: list[tuple[float, str]] | None = None) -> None:
        self.clock = clock
        self.events = sorted(events or [])
        self.listening_depth = 0
        self.entered = 0

    @contextlib.contextmanager
    def listening(self) -> Iterator[None]:
        self.listening_depth += 1
        self.entered += 1
        try:
            yield
        finally:
            self.listening_depth -= 1

    def read(self, timeout: float) -> str | None:
        assert self.listening_depth == 1, "keys must only be read while listening"
        assert timeout > 0
        deadline = self.clock.t + timeout
        if self.events and self.events[0][0] <= deadline:
            at, token = self.events.pop(0)
            self.clock.t = max(self.clock.t, at)
            return token
        self.clock.t = deadline
        return None


@dataclass
class FakeRinger:
    running: bool = False
    starts: list[str | None] = field(default_factory=list)
    ticks: int = 0
    stops: int = 0

    def start(self, label: str | None) -> None:
        assert not self.running, "ringer started twice without stop"
        self.running = True
        self.starts.append(label)

    def tick(self) -> None:
        assert self.running
        self.ticks += 1

    def stop(self) -> None:
        self.running = False
        self.stops += 1


@dataclass
class FakeDisplay:
    events: list[tuple[str, tuple[float, ...]]] = field(default_factory=list)

    def names(self) -> list[str]:
        """Event names with consecutive duplicates collapsed."""
        out: list[str] = []
        for name, _ in self.events:
            if not out or out[-1] != name:
                out.append(name)
        return out

    def armed(self, target: float, now: float) -> None:
        self.events.append(("armed", (target, now)))

    def countdown(self, remaining: float) -> None:
        self.events.append(("countdown", (remaining,)))

    def late(self, seconds: float) -> None:
        self.events.append(("late", (seconds,)))

    def ringing(self, target: float, seconds_left: float) -> None:
        self.events.append(("ringing", (target, seconds_left)))

    def snoozed(self, target: float, now: float) -> None:
        self.events.append(("snoozed", (target, now)))

    def dismissed(self) -> None:
        self.events.append(("dismissed", ()))

    def missed(self) -> None:
        self.events.append(("missed", ()))

    def cancelled(self) -> None:
        self.events.append(("cancelled", ()))


@pytest.fixture
def local_tz() -> Iterator[Callable[[str], None]]:
    """Switch the process-local time zone for one test (POSIX only)."""
    original = os.environ.get("TZ")

    def set_tz(name: str) -> None:
        os.environ["TZ"] = name
        time.tzset()

    yield set_tz
    if original is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = original
    time.tzset()
