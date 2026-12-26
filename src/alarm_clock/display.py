"""Everything the user sees. TTY: one live status line. Pipe: one plain line per event.

Output problems (hung-up terminal, closed pipe, non-UTF-8 locale) must never stop
the alarm from ringing, so writes never raise and non-UTF-8 streams get ASCII text.
"""

from __future__ import annotations

import math
import shutil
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
        columns: Callable[[], int] = lambda: shutil.get_terminal_size().columns,
    ) -> None:
        self._out = stream
        self._tty = is_tty
        self._label = label
        self._snooze = snooze_seconds
        self._foreground = foreground
        self._columns = columns
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        unicode = encoding.startswith("utf")
        self._icons = is_tty and unicode
        self._dash, self._dot, self._more = ("—", "·", "…") if unicode else ("-", "-", "...")
        self._broken = False
        self._status_shown = False
        self._ring_announced = False

    # -- events ---------------------------------------------------------------------
    def armed(self, target: float, now: float) -> None:
        name = f' "{self._label}"' if self._label else ""
        self._event(
            f"{self._icon('⏰')}Alarm{name} set for {format_clock(target)} {self._dot} "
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
        dash = self._dash
        title = f"ALARM {dash} {self._label} {dash} " if self._label else f"ALARM {dash} "
        title += format_clock(target)
        if not self._tty:
            if not self._ring_announced:
                self._ring_announced = True
                self._event(f"{title}. Enter s to snooze, d to dismiss.")
            return
        self._ring_announced = True
        self._status(
            f"{self._icon('🔔')}{title}   [s] snooze {format_duration(self._snooze)} {self._dot} "
            "[d]/Enter dismiss "
            f"(stops in {math.ceil(seconds_left)}s)"
        )

    # -- helpers --------------------------------------------------------------------
    def _icon(self, icon: str) -> str:
        return f"{icon} " if self._icons else ""

    def _status(self, text: str) -> None:
        # A status line wider than the terminal wraps, and "\r ESC[K" then only
        # clears the last row, so every redraw would leave a line behind.
        limit = max(20, self._columns() - 2)  # -2: an emoji is two columns wide
        if len(text) > limit:
            text = text[: limit - len(self._more)] + self._more
        self._write(CLEAR_LINE + text)
        self._status_shown = True

    def _event(self, text: str) -> None:
        prefix = CLEAR_LINE if self._status_shown else ""
        self._status_shown = False
        self._write(prefix + text + "\n")

    def _write(self, text: str) -> None:
        if self._broken:
            return
        try:
            self._out.write(text)
            self._out.flush()
        except (OSError, ValueError):  # terminal hung up, pipe closed, stream closed
            self._broken = True
