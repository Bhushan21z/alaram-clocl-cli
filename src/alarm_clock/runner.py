"""The alarm state machine: WAITING → RINGING → (snooze → WAITING) | DISMISSED | MISSED.

Pure logic over four injected interfaces (ADR-007). Ctrl+C is not handled here:
KeyboardInterrupt propagates after ``finally`` has stopped the ringer and the key
source has restored the terminal.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from alarm_clock.clock import Clock
from alarm_clock.display import Display
from alarm_clock.keys import KeySource
from alarm_clock.ringer import Ringer

TICK = 1.0
LATE_THRESHOLD = 2.0  # seconds past target before we tell the user we are late


class Outcome(enum.Enum):
    DISMISSED = "dismissed"
    MISSED = "missed"


class _Action(enum.Enum):
    SNOOZE = "snooze"
    DISMISS = "dismiss"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class AlarmConfig:
    target: float
    label: str | None = None
    snooze_seconds: int = 9 * 60
    ring_timeout: float = 60.0


def interpret_key(token: str) -> _Action | None:
    """Map a raw key or line to an action. Unknown input is ignored."""
    if token.endswith(("\n", "\r")) and not token.strip():  # Enter, or a blank line
        return _Action.DISMISS
    word = token.strip().lower()
    if word in ("s", "snooze"):
        return _Action.SNOOZE
    if word in ("d", "dismiss"):
        return _Action.DISMISS
    return None


class AlarmRunner:
    def __init__(
        self,
        config: AlarmConfig,
        *,
        clock: Clock,
        keys: KeySource,
        ringer: Ringer,
        display: Display,
    ) -> None:
        self._config = config
        self._clock = clock
        self._keys = keys
        self._ringer = ringer
        self._display = display

    def run(self) -> Outcome:
        target = self._config.target
        while True:
            lateness = self._wait_until(target)
            if lateness > LATE_THRESHOLD:
                self._display.late(lateness)
            action = self._ring(target)
            if action is _Action.SNOOZE:
                now = self._clock.now()
                target = now + self._config.snooze_seconds
                self._display.snoozed(target, now)
                continue
            if action is _Action.DISMISS:
                self._display.dismissed()
                return Outcome.DISMISSED
            self._display.missed()
            return Outcome.MISSED

    def _wait_until(self, target: float) -> float:
        """Sleep in short ticks against the wall clock; return seconds past target.

        Re-reading the wall clock every tick is what makes the alarm ring right after
        the laptop wakes from suspend (ADR-003).
        """
        while True:
            remaining = target - self._clock.now()
            if remaining <= 0:
                return -remaining
            self._display.countdown(remaining)
            # Sleep to the next whole second of the countdown, so it ticks evenly.
            self._clock.sleep(min(remaining % TICK or TICK, remaining))

    def _ring(self, target: float) -> _Action:
        started = self._clock.now()
        # Enter listening first: on a TTY that flushes type-ahead before any sound.
        with self._keys.listening():
            try:
                self._ringer.start(self._config.label)
                while True:
                    left = self._config.ring_timeout - (self._clock.now() - started)
                    if left <= 0:
                        return _Action.TIMEOUT
                    self._display.ringing(target, left)
                    self._ringer.tick()
                    token = self._keys.read(min(left, TICK))
                    action = interpret_key(token) if token is not None else None
                    if action is not None:
                        return action
            finally:
                self._ringer.stop()
