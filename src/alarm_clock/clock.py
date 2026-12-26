"""Time source. The runner only sees this Protocol, so tests use a virtual clock."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float:
        """Current wall-clock time as a Unix timestamp."""
        ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """Wall clock, not monotonic: on Linux CLOCK_MONOTONIC stops during suspend (ADR-003)."""

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))
