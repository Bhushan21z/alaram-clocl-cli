from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import pytest

from alarm_clock.parsing import (
    Duration,
    ParseError,
    TimeOfDay,
    parse_duration,
    parse_when,
    resolve,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("07:30", TimeOfDay(7, 30)),
        ("7:30", TimeOfDay(7, 30)),
        ("00:00", TimeOfDay(0, 0)),
        ("23:59:59", TimeOfDay(23, 59, 59)),
        ("at 06:05", TimeOfDay(6, 5)),
        ("7pm", TimeOfDay(19, 0)),
        ("7:15pm", TimeOfDay(19, 15)),
        ("7:15 PM", TimeOfDay(19, 15)),
        ("7:15 p.m.", TimeOfDay(19, 15)),
        ("12am", TimeOfDay(0, 0)),
        ("12:30am", TimeOfDay(0, 30)),
        ("12pm", TimeOfDay(12, 0)),
        ("11:59:30pm", TimeOfDay(23, 59, 30)),
        ("AT  7AM", TimeOfDay(7, 0)),
        ("25m", Duration(25 * 60)),
        ("in 25m", Duration(25 * 60)),
        ("90s", Duration(90)),
        ("1h30m", Duration(5400)),
        ("1h 30m", Duration(5400)),
        ("2 hours", Duration(7200)),
        ("1h2m3s", Duration(3723)),
        ("10 min", Duration(600)),
        ("24h", Duration(86400)),
    ],
)
def test_parse_when_accepts(text: str, expected: object) -> None:
    assert parse_when(text) == expected


@pytest.mark.parametrize(
    ("text", "message_part"),
    [
        ("25:00", "Hour must be 0-23"),
        ("7:60", "Minutes must be 00-59"),
        ("7:30:61", "Seconds must be 00-59"),
        ("13pm", "Hour must be 1-12"),
        ("0am", "Hour must be 1-12"),
        ("0m", "greater than zero"),
        ("25h", "limited to 24h"),
        ("730", "ambiguous"),
        ("25", "ambiguous"),
        ("7.30", "Use a colon"),
        ("abc", "Could not understand"),
        ("", "Missing alarm time"),
        ("in", "Could not understand"),
        ("in 7:30", "'in' expects a duration"),
        ("at 25m", "'at' expects a time of day"),
        ("-5m", "Could not understand"),
        ("5m30", "Could not understand"),
        ("\u0661:\u0663\u0660", "Could not understand"),  # Arabic-Indic digits
        ("\u0662\u0665", "Could not understand"),
        ("1" * 5000 + "m", "too long"),
    ],
)
def test_parse_when_rejects_with_helpful_message(text: str, message_part: str) -> None:
    with pytest.raises(ParseError, match=message_part):
        parse_when(text)


def test_parse_duration_requires_unit() -> None:
    assert parse_duration("30s") == 30
    with pytest.raises(ParseError, match="Use a unit"):
        parse_duration("30")


def _ts(*args: int) -> float:
    return datetime(*args).timestamp()  # type: ignore[arg-type]


def test_relative_duration_is_now_plus_seconds() -> None:
    assert resolve(Duration(1500), 1_000.0) == 2_500.0


@pytest.fixture
def utc(local_tz: Callable[[str], None]) -> None:
    local_tz("UTC")


@pytest.mark.usefixtures("utc")
def test_time_later_today_resolves_today() -> None:
    now = _ts(2026, 12, 26, 6, 0)
    assert resolve(TimeOfDay(7, 30), now) == _ts(2026, 12, 26, 7, 30)


@pytest.mark.usefixtures("utc")
def test_time_already_passed_resolves_tomorrow() -> None:
    """AC1: at 08:00, '07:30' means tomorrow morning."""
    now = _ts(2026, 12, 26, 8, 0)
    assert resolve(TimeOfDay(7, 30), now) == _ts(2026, 12, 27, 7, 30)


@pytest.mark.usefixtures("utc")
def test_time_equal_to_now_resolves_tomorrow() -> None:
    now = _ts(2026, 12, 26, 7, 30)
    assert resolve(TimeOfDay(7, 30), now) == _ts(2026, 12, 27, 7, 30)


@pytest.mark.usefixtures("utc")
def test_rollover_across_month_and_year() -> None:
    now = _ts(2026, 12, 31, 23, 0)
    assert resolve(TimeOfDay(0, 15), now) == _ts(2027, 1, 1, 0, 15)


def test_dst_spring_forward_keeps_wall_clock_time(local_tz: Callable[[str], None]) -> None:
    """AC10: 23:00 the night before the 2026 US DST change, alarm at 07:30.

    Only 7.5 real hours pass. A fixed-offset implementation rings at 08:30.
    """
    local_tz("America/New_York")
    now = _ts(2026, 3, 7, 23, 0)
    target = resolve(TimeOfDay(7, 30), now)
    assert (target - now) / 3600 == 7.5
    assert datetime.fromtimestamp(target).strftime("%m-%d %H:%M") == "03-08 07:30"


def test_dst_fall_back_keeps_wall_clock_time(local_tz: Callable[[str], None]) -> None:
    local_tz("America/New_York")
    now = _ts(2026, 10, 31, 23, 0)
    target = resolve(TimeOfDay(7, 30), now)
    assert (target - now) / 3600 == 9.5
    assert datetime.fromtimestamp(target).strftime("%m-%d %H:%M") == "11-01 07:30"


def test_time_inside_dst_gap_rings_right_after_gap(local_tz: Callable[[str], None]) -> None:
    """02:30 does not exist on 2026-03-08 in New York; ring at 03:30 local."""
    local_tz("America/New_York")
    now = _ts(2026, 3, 8, 0, 0)
    target = resolve(TimeOfDay(2, 30), now)
    assert datetime.fromtimestamp(target).strftime("%H:%M") == "03:30"
    assert (target - now) / 3600 == 2.5


def test_ambiguous_time_rings_at_first_occurrence(local_tz: Callable[[str], None]) -> None:
    """01:30 happens twice on 2026-11-01 in New York; ring the first time."""
    local_tz("America/New_York")
    now = _ts(2026, 11, 1, 0, 0)
    assert (resolve(TimeOfDay(1, 30), now) - now) / 3600 == 1.5


def test_ambiguous_time_between_occurrences_rings_at_second(
    local_tz: Callable[[str], None],
) -> None:
    """At 01:45 EDT the clock will show 01:30 again 45 minutes later (EST)."""
    local_tz("America/New_York")
    now = datetime(2026, 11, 1, 1, 45, fold=0).timestamp()
    assert (resolve(TimeOfDay(1, 30), now) - now) / 60 == 45
