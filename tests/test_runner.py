from __future__ import annotations

import pytest

from alarm_clock.runner import (
    LATE_THRESHOLD,
    AlarmConfig,
    AlarmRunner,
    Outcome,
    interpret_key,
)
from tests.conftest import FakeClock, FakeDisplay, FakeKeys, FakeRinger

START = 1_000_000.0


def make(
    events: list[tuple[float, str]] | None = None,
    *,
    delay: float = 10.0,
    snooze: int = 60,
    ring_timeout: float = 30.0,
) -> tuple[AlarmRunner, FakeClock, FakeKeys, FakeRinger, FakeDisplay]:
    clock = FakeClock(START)
    keys = FakeKeys(clock, [(START + at, token) for at, token in events or []])
    ringer = FakeRinger()
    display = FakeDisplay()
    config = AlarmConfig(START + delay, "Tea", snooze, ring_timeout)
    runner = AlarmRunner(config, clock=clock, keys=keys, ringer=ringer, display=display)
    return runner, clock, keys, ringer, display


def ring_starts(display: FakeDisplay, clock_start: float = START) -> list[float]:
    """Virtual times (relative to start) at which each ringing phase began."""
    out = []
    previous = None
    for name, args in display.events:
        if name == "ringing" and previous != "ringing":
            out.append(args[0] - clock_start)
        previous = name
    return out


def test_rings_on_time_and_dismiss_exits() -> None:
    """AC2 + AC5."""
    runner, clock, _, ringer, display = make([(10.5, "d")])
    assert runner.run() is Outcome.DISMISSED
    assert display.names() == ["countdown", "ringing", "dismissed"]
    assert ringer.starts == ["Tea"] and ringer.stops == 1 and not ringer.running
    assert clock.t == START + 10.5


def test_never_rings_early() -> None:
    """Records the virtual time at which the ringer starts; must be >= target."""
    runner, clock, _, ringer, _ = make([(10.5, "d")], delay=10)
    started_at: list[float] = []
    original_start = ringer.start

    def start(label: str | None) -> None:
        started_at.append(clock.t)
        original_start(label)

    ringer.start = start  # type: ignore[method-assign]
    runner.run()
    assert started_at == [START + 10]


def test_wait_ticks_are_at_most_one_second() -> None:
    """No single long sleep, so suspend or clock changes are noticed within a tick."""
    runner, clock, *_ = make([(3600.2, "d")], delay=3600)
    runner.run()
    assert clock.sleeps and max(clock.sleeps) <= 1.0


def test_countdown_aligns_to_whole_seconds() -> None:
    runner, clock, *_ = make([(3.0, "d")], delay=2.5)
    runner.run()
    assert clock.sleeps == [0.5, 1.0, 1.0]


@pytest.mark.parametrize("token", ["\n", "\r", "d", "D", "dismiss\n", "d\n"])
def test_dismiss_tokens(token: str) -> None:
    runner, *_ = make([(11, token)])
    assert runner.run() is Outcome.DISMISSED


def test_unknown_keys_are_ignored_while_ringing() -> None:
    runner, _, _, _, display = make([(11, "x"), (12, " "), (13, "\x1b"), (14, "d")])
    assert runner.run() is Outcome.DISMISSED
    assert display.names() == ["countdown", "ringing", "dismissed"]


def test_snooze_rearms_from_moment_of_snooze_then_rings_again() -> None:
    """AC4: snooze at t=15 with 60 s snooze rings again at t=75, not t=70."""
    runner, _, _, ringer, display = make([(15, "s"), (80, "d")], snooze=60)
    assert runner.run() is Outcome.DISMISSED
    assert display.names() == [
        "countdown", "ringing", "snoozed", "countdown", "ringing", "dismissed",
    ]  # fmt: skip
    snoozed = next(args for name, args in display.events if name == "snoozed")
    assert snoozed == (START + 75, START + 15)
    assert ringer.starts == ["Tea", "Tea"] and ringer.stops == 2 and not ringer.running


def test_multiple_snoozes() -> None:
    runner, _, _, ringer, display = make([(10, "s"), (70, "s"), (130, "d")], snooze=60)
    assert runner.run() is Outcome.DISMISSED
    assert [n for n in display.names() if n == "snoozed"] == ["snoozed", "snoozed"]
    assert len(ringer.starts) == 3


def test_ring_timeout_reports_missed() -> None:
    """AC6."""
    runner, clock, _, ringer, display = make(ring_timeout=30)
    assert runner.run() is Outcome.MISSED
    assert display.names()[-1] == "missed"
    assert clock.t == pytest.approx(START + 10 + 30)
    assert ringer.stops == 1 and not ringer.running


def test_ringing_display_counts_down_and_bell_ticks() -> None:
    runner, _, _, ringer, display = make(ring_timeout=5)
    runner.run()
    lefts = [args[1] for name, args in display.events if name == "ringing"]
    assert lefts == [5, 4, 3, 2, 1]
    assert ringer.ticks == 5


def test_ringer_stopped_and_listening_exited_on_ctrl_c() -> None:
    """AC7 at the logic level: KeyboardInterrupt still runs cleanup."""
    runner, _, keys, ringer, _ = make()

    def interrupt(_: float) -> str | None:
        raise KeyboardInterrupt

    keys.read = interrupt  # type: ignore[method-assign,assignment]
    with pytest.raises(KeyboardInterrupt):
        runner.run()
    assert ringer.stops == 1 and not ringer.running
    assert keys.listening_depth == 0


def test_keys_are_not_read_while_waiting() -> None:
    """A key typed while waiting cannot end the wait early. (Flushing that key when
    ringing starts is TerminalKeys' job: test_adapters and test_e2e cover AC12.)"""
    runner, _, keys, _, display = make([(2, "d")], ring_timeout=30)
    assert runner.run() is Outcome.DISMISSED
    assert keys.entered == 1
    assert ring_starts(display) == [10]


def test_late_after_suspend_rings_immediately_and_reports_lateness() -> None:
    """AC9: the wall clock jumps 2 hours during one sleep (laptop suspended)."""
    runner, clock, _, _, display = make(delay=600)
    jumped: list[bool] = []

    def suspend_once(c: FakeClock) -> None:
        if not jumped and c.t >= START + 100:
            jumped.append(True)
            c.t += 7200

    clock.on_sleep = suspend_once
    runner.run()
    late = [args[0] for name, args in display.events if name == "late"]
    assert len(late) == 1 and late[0] == pytest.approx(7200 + 100 - 600, abs=1)
    first_ring = display.names().index("ringing")
    assert display.names()[first_ring - 1] == "late"


def test_on_time_ring_is_not_reported_late() -> None:
    runner, _, _, _, display = make([(11, "d")])
    runner.run()
    assert "late" not in display.names()


def test_small_scheduling_delay_is_not_reported_late() -> None:
    runner, clock, _, _, display = make([(12, "d")], delay=10)
    clock.on_sleep = lambda c: setattr(c, "t", c.t + 0.4)  # each sleep oversleeps 0.4 s
    runner.run()
    lates = [args[0] for name, args in display.events if name == "late"]
    assert all(late > LATE_THRESHOLD for late in lates)
    assert lates == []


@pytest.mark.parametrize(
    ("token", "expected"),
    [("s", "snooze"), ("S", "snooze"), ("snooze\n", "snooze"), ("\n", "dismiss"),
     ("  \n", "dismiss"), ("d", "dismiss"), ("x", None), ("", None), (" ", None)],
)  # fmt: skip
def test_interpret_key(token: str, expected: str | None) -> None:
    action = interpret_key(token)
    assert (action.value if action else None) == expected
