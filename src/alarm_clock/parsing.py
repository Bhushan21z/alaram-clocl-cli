"""Parse the WHEN argument and resolve it to an absolute alarm time.

Everything in this module is pure: the current time is always passed in and
nothing reads the system clock. See docs/02-design.md section 4 and ADR-004/006.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_SECONDS = 24 * 60 * 60
MAX_INPUT = 64  # characters; nobody types a longer time, and it bounds int() work
EXAMPLES = "Examples: 07:30, 7:15pm, 25m, 1h30m, 90s."


class ParseError(ValueError):
    """The input could not be understood. The message is shown to the user as-is."""


@dataclass(frozen=True)
class TimeOfDay:
    """A local wall-clock time. Rings the next time the clock shows it."""

    hour: int
    minute: int
    second: int = 0


@dataclass(frozen=True)
class Duration:
    """A delay in real elapsed seconds from now."""

    seconds: int


AlarmSpec = TimeOfDay | Duration

_H = r"(?:h|hr|hrs|hour|hours)"
_M = r"(?:m|min|mins|minute|minutes)"
_S = r"(?:s|sec|secs|second|seconds)"
# re.ASCII: \d must not match other scripts' digits (e.g. Arabic-Indic).
_DURATION_RE = re.compile(
    rf"(?:(?P<h>\d+)\s*{_H})?\s*(?:(?P<m>\d+)\s*{_M})?\s*(?:(?P<s>\d+)\s*{_S})?",
    re.ASCII,
)
_TIME_24_RE = re.compile(r"(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?", re.ASCII)
_TIME_12_RE = re.compile(
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2})(?::(?P<s>\d{2}))?)?\s*(?P<ampm>[ap])\.?m\.?",
    re.ASCII,
)


def parse_when(text: str) -> AlarmSpec:
    """Parse user input such as ``07:30``, ``at 7:15pm``, ``in 25m`` or ``1h 30m``.

    A time of day needs a colon or am/pm; a duration needs a unit. Anything else is
    rejected rather than guessed (ADR-006). An optional leading ``in``/``at`` must
    agree with what follows.
    """
    raw = " ".join(text.split())
    _check_length(raw)
    body = raw.lower()
    keyword = None
    for word in ("in", "at"):
        if body.startswith(word + " "):
            keyword, body = word, body[len(word) + 1 :]
            break
    if not body:
        raise ParseError(f"Missing alarm time. {EXAMPLES}")

    spec: AlarmSpec | None = _parse_time_of_day(body) or _parse_duration(body)
    if spec is None:
        raise ParseError(_explain_unparseable(raw, body))

    if keyword == "in" and isinstance(spec, TimeOfDay):
        raise ParseError(f"'in' expects a duration such as 25m, got a time of day: {raw!r}.")
    if keyword == "at" and isinstance(spec, Duration):
        raise ParseError(f"'at' expects a time of day such as 07:30, got a duration: {raw!r}.")
    return spec


def parse_duration(text: str) -> int:
    """Parse a duration with units (``30s``, ``5m``, ``1h30m``) into whole seconds."""
    _check_length(text)
    spec = _parse_duration(" ".join(text.lower().split()))
    if spec is None:
        raise ParseError(f"Invalid duration {text!r}. Use a unit, e.g. 30s, 5m or 1h30m.")
    return spec.seconds


def resolve(spec: AlarmSpec, now: float) -> float:
    """Return the alarm time as a Unix timestamp.

    A duration is ``now`` plus real elapsed seconds. A time of day resolves to the
    next instant strictly after ``now`` at which the local wall clock shows that
    time. Local DST rules for the target date are applied by ``datetime.timestamp()``
    on a naive datetime; a fixed UTC offset would be an hour off across a DST change
    (ADR-004). Inside a DST gap, ``fold=0`` maps to the instant after the gap. In an
    overlap, both readings are tried in order, so the earliest one still ahead wins.
    """
    if isinstance(spec, Duration):
        return now + spec.seconds

    today = datetime.fromtimestamp(now).date()
    for offset in range(3):
        day = today + timedelta(days=offset)
        for fold in (0, 1):
            candidate = datetime(
                day.year, day.month, day.day, spec.hour, spec.minute, spec.second, fold=fold
            ).timestamp()
            if candidate > now:
                return candidate
    raise ValueError(f"Could not find the next occurrence of {spec}")  # pragma: no cover


def _check_length(text: str) -> None:
    if len(text) > MAX_INPUT:
        raise ParseError(f"Input is too long ({len(text)} characters). {EXAMPLES}")


def _parse_time_of_day(body: str) -> TimeOfDay | None:
    if match := _TIME_24_RE.fullmatch(body):
        hour, minute, second = _ints(match)
        if hour > 23:
            raise ParseError(f"Hour must be 0-23 in {body!r}. For 12-hour time add am/pm.")
        _check_minute_second(body, minute, second)
        return TimeOfDay(hour, minute, second)

    if match := _TIME_12_RE.fullmatch(body):
        hour, minute, second = _ints(match)
        if not 1 <= hour <= 12:
            raise ParseError(f"Hour must be 1-12 with am/pm in {body!r}, e.g. 7:15pm or 19:15.")
        _check_minute_second(body, minute, second)
        hour = hour % 12 + (12 if match["ampm"] == "p" else 0)
        return TimeOfDay(hour, minute, second)
    return None


def _parse_duration(body: str) -> Duration | None:
    match = _DURATION_RE.fullmatch(body)
    if match is None or not any(match.groups()):
        return None
    hours, minutes, seconds = _ints(match)
    total = hours * 3600 + minutes * 60 + seconds
    if total == 0:
        raise ParseError(f"Duration must be greater than zero, got {body!r}.")
    if total > MAX_SECONDS:
        raise ParseError(f"Durations are limited to 24h, got {body!r}.")
    return Duration(total)


def _ints(match: re.Match[str]) -> tuple[int, int, int]:
    return int(match["h"] or 0), int(match["m"] or 0), int(match["s"] or 0)


def _check_minute_second(body: str, minute: int, second: int) -> None:
    if minute > 59:
        raise ParseError(f"Minutes must be 00-59 in {body!r}.")
    if second > 59:
        raise ParseError(f"Seconds must be 00-59 in {body!r}.")


def _explain_unparseable(raw: str, body: str) -> str:
    if body.isascii() and body.isdigit():
        return (
            f"{raw!r} is ambiguous. Add a unit for a duration ({body}m, {body}s) "
            "or use HH:MM for a time of day (07:30)."
        )
    if re.fullmatch(r"\d{1,2}\.\d{2}", body):
        return f"Use a colon for a time of day: {body.replace('.', ':')}."
    return f"Could not understand {raw!r}. {EXAMPLES}"
