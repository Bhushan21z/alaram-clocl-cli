from __future__ import annotations

import io
import os
import pty
import shutil
import signal
import sys
import termios
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from alarm_clock import keys as keys_module
from alarm_clock.display import TerminalDisplay, format_duration, format_span
from alarm_clock.keys import PipeKeys, TerminalKeys
from alarm_clock.ringer import SoundRinger, find_sound_command, notification_command
from alarm_clock.ringer import _signals_deferred as ringer_signals_deferred

# --------------------------------------------------------------------------- keys


@pytest.fixture
def pty_pair() -> Iterator[tuple[int, int]]:
    master, slave = pty.openpty()
    yield master, slave
    os.close(master)
    os.close(slave)


def test_terminal_keys_cbreak_flush_and_restore(
    pty_pair: tuple[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC12 + AC7: typed-ahead input is discarded, single keys work, mode restored."""
    master, slave = pty_pair
    monkeypatch.setattr(keys_module, "is_foreground", lambda fd: True)
    original = termios.tcgetattr(slave)
    os.write(master, b"d\n")  # typed while the alarm was still waiting
    time.sleep(0.05)

    keys = TerminalKeys(slave)
    with keys.listening():
        attrs = termios.tcgetattr(slave)  # mode is switched on entry, before any read
        assert keys.read(0.2) is None, "type-ahead must be flushed when ringing starts"
        assert not attrs[3] & termios.ICANON and not attrs[3] & termios.ECHO
        assert attrs[3] & termios.ISIG, "Ctrl+C must still work in cbreak mode"
        os.write(master, b"s")  # single key, no Enter
        assert keys.read(1.0) == "s"
    assert termios.tcgetattr(slave) == original


def test_terminal_keys_ignore_arrow_and_function_keys(
    pty_pair: tuple[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Left arrow is ESC [ D; the trailing D must not dismiss the alarm."""
    master, slave = pty_pair
    monkeypatch.setattr(keys_module, "is_foreground", lambda fd: True)
    keys = TerminalKeys(slave)
    with keys.listening():
        for sequence in (b"\x1b[D", b"\x1bOD", b"\x1b[15~"):
            os.write(master, sequence)
            assert keys.read(1.0) is None
        os.write(master, b"s")
        assert keys.read(1.0) == "s"


def test_terminal_keys_restore_on_exception(
    pty_pair: tuple[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, slave = pty_pair
    monkeypatch.setattr(keys_module, "is_foreground", lambda fd: True)
    original = termios.tcgetattr(slave)
    keys = TerminalKeys(slave)
    with pytest.raises(KeyboardInterrupt), keys.listening():
        keys.read(0.01)
        raise KeyboardInterrupt
    assert termios.tcgetattr(slave) == original


def test_terminal_keys_background_job_never_touches_terminal(
    pty_pair: tuple[int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """tcsetattr from a background job would SIGTTOU-stop us before we ring."""
    master, slave = pty_pair
    monkeypatch.setattr(keys_module, "is_foreground", lambda fd: False)
    original = termios.tcgetattr(slave)
    slept: list[float] = []
    keys = TerminalKeys(slave, sleep=slept.append)
    os.write(master, b"d\n")
    with keys.listening():
        assert keys.read(0.5) is None
        assert termios.tcgetattr(slave) == original
    assert slept == [0.5]


def test_terminal_keys_outside_listening_does_not_change_mode(pty_pair: tuple[int, int]) -> None:
    _, slave = pty_pair
    original = termios.tcgetattr(slave)
    keys = TerminalKeys(slave, sleep=lambda s: None)
    assert keys.read(0.01) is None
    assert termios.tcgetattr(slave) == original


def test_pipe_keys_reads_buffered_lines_and_stops_polling_at_eof() -> None:
    read_fd, write_fd = os.pipe()
    slept: list[float] = []
    keys = PipeKeys(read_fd, sleep=slept.append)
    try:
        os.write(write_fd, b"s\nd\npartial")
        assert keys.read(1.0) == "s\n"
        assert keys.read(1.0) == "d\n"  # already buffered: select alone would miss it
        assert keys.read(0.1) is None  # partial line waits for newline or EOF
        os.close(write_fd)
        assert keys.read(1.0) == "partial\n"  # EOF flushes the partial line
        assert keys.read(0.25) is None
        assert keys.read(0.25) is None
        assert slept == [0.25, 0.25], "after EOF it must sleep, not spin on select()"
    finally:
        os.close(read_fd)


def test_pipe_keys_discards_oversized_unterminated_input() -> None:
    read_fd, write_fd = os.pipe()
    keys = PipeKeys(read_fd, sleep=lambda s: None)
    try:
        os.write(write_fd, b"x" * 5000)
        assert keys.read(0.5) is None
        assert keys.read(0.5) is None
        os.write(write_fd, b"xxx\nd\n")  # end of the oversized line, then a real answer
        assert keys.read(0.5) == "d\n"
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_pipe_keys_without_stdin_sleeps() -> None:
    slept: list[float] = []
    keys = PipeKeys(None, sleep=slept.append)
    assert keys.read(0.3) is None
    assert slept == [0.3]


# --------------------------------------------------------------------------- ringer

SLEEPER = "import os, sys, time; open(sys.argv[1], 'a').write(f'{os.getpid()}\\n'); time.sleep(30)"
QUICK = "import sys; open(sys.argv[1], 'a').write('played\\n')"
BROKEN = "import sys; open(sys.argv[1], 'a').write('failed\\n'); sys.exit(1)"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_for_lines(path: Path, count: int, timeout: float = 5.0) -> list[str]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and len(lines := path.read_text().splitlines()) >= count:
            return lines
        time.sleep(0.02)
    raise AssertionError(f"expected {count} lines in {path}")


def test_stop_leaves_no_sound_process_running(tmp_path: Path) -> None:
    """AC7: the player child is terminated and reaped on stop."""
    log = tmp_path / "pids"
    ringer = SoundRinger(
        io.StringIO(),
        bell=False,
        sound_command=[sys.executable, "-c", SLEEPER, str(log)],
        notify=False,
    )
    ringer.start(None)
    pid = int(_wait_for_lines(log, 1)[0])
    assert _alive(pid)
    ringer.stop()
    assert not _alive(pid)
    ringer.stop()  # idempotent


def test_sound_restarts_while_ringing(tmp_path: Path) -> None:
    log = tmp_path / "plays"
    ringer = SoundRinger(
        io.StringIO(),
        bell=False,
        sound_command=[sys.executable, "-c", QUICK, str(log)],
        notify=False,
    )
    ringer.start(None)
    _wait_for_lines(log, 1)
    deadline = time.monotonic() + 5
    while len(log.read_text().splitlines()) < 3 and time.monotonic() < deadline:
        ringer.tick()
        time.sleep(0.05)
    ringer.stop()
    assert len(log.read_text().splitlines()) >= 3


def test_broken_player_is_not_respawned(tmp_path: Path) -> None:
    log = tmp_path / "plays"
    ringer = SoundRinger(
        io.StringIO(),
        bell=False,
        sound_command=[sys.executable, "-c", BROKEN, str(log)],
        notify=False,
    )
    ringer.start(None)
    _wait_for_lines(log, 1)
    time.sleep(0.3)
    for _ in range(5):
        ringer.tick()
        time.sleep(0.05)
    ringer.stop()
    assert log.read_text().splitlines() == ["failed"]


def test_missing_player_binary_degrades_silently() -> None:
    """AC11: no player, no crash; the bell still rings."""
    out = io.StringIO()
    ringer = SoundRinger(out, bell=True, sound_command=["/nonexistent/player"], notify=False)
    ringer.start("Tea")
    ringer.tick()
    ringer.stop()
    assert out.getvalue() == "\a"  # rate-limited to one bell per second


def test_no_bell_when_disabled() -> None:
    out = io.StringIO()
    ringer = SoundRinger(out, bell=False, sound_command=None, notify=False)
    ringer.start(None)
    ringer.tick()
    ringer.stop()
    assert out.getvalue() == ""


def test_stop_defers_ctrl_c_until_children_are_reaped() -> None:
    """A second Ctrl+C during cleanup is delivered only after cleanup finished."""
    reached_end = False
    with pytest.raises(KeyboardInterrupt), ringer_signals_deferred():
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.05)
        reached_end = True
    assert reached_end


def test_notification_label_cannot_become_an_option(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    command = notification_command("--help")
    assert command is not None
    assert command[-3:] == ["--", "Alarm", "--help"]


def test_notification_and_sound_absent_when_tools_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert notification_command("x") is None
    assert find_sound_command() is None


# --------------------------------------------------------------------------- display


def test_pipe_display_is_plain_and_announces_each_ring_once() -> None:
    """AC8."""
    out = io.StringIO()
    display = TerminalDisplay(out, is_tty=False, label="Tea", snooze_seconds=60)
    display.armed(1_000_060.0, 1_000_000.0)
    for remaining in (3, 2, 1):
        display.countdown(remaining)
    display.ringing(1_000_060.0, 30)
    display.ringing(1_000_060.0, 29)
    display.snoozed(1_000_200.0, 1_000_140.0)
    display.ringing(1_000_200.0, 30)
    display.dismissed()
    text = out.getvalue()
    assert "\r" not in text and "\x1b" not in text and "\a" not in text
    assert text.count("ALARM") == 2
    assert text.splitlines()[-1] == "Alarm dismissed."


def test_tty_display_redraws_status_line_and_clears_before_events() -> None:
    out = io.StringIO()
    display = TerminalDisplay(out, is_tty=True, label=None, snooze_seconds=540)
    display.countdown(5)
    display.ringing(1_000_000.0, 60)
    display.dismissed()
    text = out.getvalue()
    assert text.startswith("\r\x1b[K") and "0:00:05 remaining" in text
    assert "snooze 9m" in text
    assert text.endswith("\r\x1b[KAlarm dismissed.\n")


class _Latin1(io.StringIO):
    encoding = "latin-1"


def test_non_utf8_stream_gets_ascii_only() -> None:
    """Writing an em dash to a Latin-1 terminal used to crash at ring time."""
    out = _Latin1()
    display = TerminalDisplay(out, is_tty=True, label="Tea", columns=lambda: 200)
    display.armed(1_000_060.0, 1_000_000.0)
    display.ringing(1_000_060.0, 30)
    display.dismissed()
    assert out.getvalue().isascii()
    assert "ALARM - Tea - " in out.getvalue()


class _Broken(io.StringIO):
    def write(self, text: str) -> int:
        raise OSError(5, "Input/output error")


def test_write_errors_never_escape_the_display() -> None:
    """Hung-up terminal or closed pipe: the alarm logic must keep running."""
    display = TerminalDisplay(_Broken(), is_tty=True)
    display.countdown(3)
    display.ringing(1_000_000.0, 10)
    display.cancelled()


def test_status_line_is_truncated_to_terminal_width() -> None:
    out = io.StringIO()
    display = TerminalDisplay(out, is_tty=True, label="L" * 200, columns=lambda: 60)
    display.ringing(1_000_000.0, 30)
    line = out.getvalue().removeprefix("\r\x1b[K")
    assert len(line) == 58 and line.endswith("...")  # StringIO has no encoding: ASCII


def test_tty_display_quiet_countdown_when_backgrounded() -> None:
    out = io.StringIO()
    display = TerminalDisplay(out, is_tty=True, foreground=lambda: False)
    display.countdown(5)
    assert out.getvalue() == ""


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "0:00:00"), (0.2, "0:00:01"), (59.0, "0:00:59"), (59.5, "0:01:00"), (3600, "1:00:00")],
)
def test_format_span_rounds_up(seconds: float, expected: str) -> None:
    assert format_span(seconds) == expected


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(540, "9m"), (90, "1m 30s"), (3600, "1h"), (3725, "1h 2m 5s"), (10, "10s"), (0, "0s")],
)
def test_format_duration(seconds: float, expected: str) -> None:
    assert format_duration(seconds) == expected
