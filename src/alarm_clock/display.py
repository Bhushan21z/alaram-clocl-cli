"""Everything the user sees. TTY: one live status line. Pipe: one plain line per event."""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime
from typing import Protocol, TextIO

CLEAR_LINE = "\r\x1b[K"


class Display(Protocol):
    def armed(self, target: float, now: float) -> None: ...
    def countdown(self, remaining: float) -> None: ...
    def late(self, seconds: float) -> None: ...
    def ringing(self, target: float, seconds_left: float) -> None: ...
    def snoozed(self, target: float, now: float) -> None: ...
    def dismissed(self) -> None: ...
    def missed(self) -> None: ...
    def cancelled(self) -> None: ...


def format_clock(timestamp: float) -> str:
    moment = datetime.fromtimestamp(timestamp)
    return moment.strftime("%H:%M:%S" if moment.second else "%H:%M")


def format_date(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%a %d %b")


def format_span(seconds: float) -> str:
    """Whole seconds rounded up, as H:MM:SS, so a countdown never shows 0 early."""
    total = max(0, math.ceil(seconds - 1e-6))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}"


def format_duration(seconds: float) -> str:
    """Compact human duration: 540 -> '9m', 90 -> '1m 30s', 3600 -> '1h'."""
    minutes, secs = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    pairs = ((hours, "h"), (minutes, "m"), (secs, "s"))
    parts = [f"{value}{unit}" for value, unit in pairs if value]
    return " ".join(parts) or "0s"


class TerminalDisplay:
    def __init__(
        self,
        stream: TextIO,
        *,
        is_tty: bool,
        label: str | None = None,
        snooze_seconds: int = 540,
        foreground: Callable[[], bool] = lambda: True,
    ) -> None:
        self._out = stream
        self._tty = is_tty
        self._label = label
        self._snooze = snooze_seconds
        self._foreground = foreground
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        self._icons = is_tty and encoding.startswith("utf")
        self._status_shown = False
        self._ring_announced = False

    # -- events ---------------------------------------------------------------------
    def armed(self, target: float, now: float) -> None:
        name = f' "{self._label}"' if self._label else ""
        self._event(
            f"{self._icon('⏰')}Alarm{name} set for {format_clock(target)} · "
            f"{format_date(target)} (in {format_span(target - now)}). Ctrl+C to cancel."
        )

    def late(self, seconds: float) -> None:
        self._event(
            f"{self._icon('⚠️')}Ringing {format_duration(seconds)} late: "
            "the computer was asleep or the clock changed."
        )

    def snoozed(self, target: float, now: float) -> None:
        self._ring_announced = False
        self._event(
            f"{self._icon('😴')}Snoozed until {format_clock(target)} "
            f"(in {format_span(target - now)})."
        )

    def dismissed(self) -> None:
        self._event(f"{self._icon('✅')}Alarm dismissed.")

    def missed(self) -> None:
        self._event(f"{self._icon('🔕')}No response, alarm stopped (missed).")

    def cancelled(self) -> None:
        self._event("Alarm cancelled.")

    # -- live status ----------------------------------------------------------------
    def countdown(self, remaining: float) -> None:
        if not self._tty or not self._foreground():
            return
        name = f" until {self._label}" if self._label else " remaining"
        self._status(f"{self._icon('⏳')}{format_span(remaining)}{name}")

    def ringing(self, target: float, seconds_left: float) -> None:
        title = f"ALARM — {self._label} — " if self._label else "ALARM — "
        title += format_clock(target)
        if not self._tty:
            if not self._ring_announced:
                self._ring_announced = True
                self._event(f"{title}. Enter s to snooze, d to dismiss.")
            return
        self._ring_announced = True
        self._status(
            f"{self._icon('🔔')}{title}   [s] snooze {format_duration(self._snooze)} · "
            "[d]/Enter dismiss "
            f"(stops in {math.ceil(seconds_left)}s)"
        )

    # -- helpers --------------------------------------------------------------------
    def _icon(self, icon: str) -> str:
        return f"{icon} " if self._icons else ""

    def _status(self, text: str) -> None:
        self._out.write(CLEAR_LINE + text)
        self._out.flush()
        self._status_shown = True

    def _event(self, text: str) -> None:
        if self._status_shown:
            self._out.write(CLEAR_LINE)
            self._status_shown = False
        self._out.write(text + "\n")
        self._out.flush()
