"""End-to-end: run the real program as a child process, with pipes and with a pseudo-TTY."""

from __future__ import annotations

import os
import pty
import select
import signal
import subprocess
import sys
import termios
import time

import pytest

ALARM = [sys.executable, "-m", "alarm_clock"]
QUIET = ["--no-sound", "--no-notify"]


def run(args: list[str], stdin: str = "", timeout: float = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*ALARM, *args], input=stdin, capture_output=True, text=True, timeout=timeout, check=False
    )


# --------------------------------------------------------------------------- pipes


def test_rings_after_duration_and_dismisses() -> None:
    """AC2 + AC5 + AC8 through the real binary."""
    started = time.monotonic()
    result = run(["1s", *QUIET, "--label", "Tea"], stdin="d\n")
    elapsed = time.monotonic() - started
    assert result.returncode == 0, result.stderr
    assert 1.0 <= elapsed < 4.0
    lines = result.stdout.splitlines()
    assert lines[0].startswith('Alarm "Tea" set for ')
    assert lines[1].startswith("ALARM — Tea — ")
    assert lines[-1] == "Alarm dismissed."
    assert not any(ch in result.stdout for ch in "\r\x1b\a")


def test_snooze_then_dismiss() -> None:
    result = run(["1s", *QUIET, "--snooze", "1s"], stdin="s\nd\n")
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("ALARM") == 2
    assert "Snoozed until" in result.stdout


def test_no_response_is_missed_exit_3() -> None:
    """AC6, with stdin at EOF (must not spin)."""
    result = run(["1s", *QUIET, "--ring-timeout", "1"])
    assert result.returncode == 3
    assert result.stdout.splitlines()[-1] == "No response, alarm stopped (missed)."


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["25:00"], "Hour must be 0-23"),
        (["7:60"], "Minutes must be 00-59"),
        (["13pm"], "Hour must be 1-12"),
        (["abc"], "Could not understand"),
        (["0m"], "greater than zero"),
        (["730"], "ambiguous"),
        (["at", "25m"], "'at' expects a time of day"),
        ([], "the following arguments are required"),
    ],
)
def test_invalid_input_exit_2(args: list[str], message: str) -> None:
    """AC3."""
    result = run(args)
    assert result.returncode == 2
    assert message in result.stderr
    assert result.stdout == ""


def test_dry_run() -> None:
    result = run(["at", "7:15pm", "--dry-run"])
    assert result.returncode == 0
    assert "set for 19:15" in result.stdout


@pytest.mark.parametrize(("sig", "code"), [(signal.SIGINT, 130), (signal.SIGTERM, 143)])
def test_signal_while_ringing_cancels_cleanly(sig: signal.Signals, code: int) -> None:
    proc = subprocess.Popen(
        [*ALARM, "1s", *QUIET],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    assert "set for" in proc.stdout.readline()
    assert "ALARM" in proc.stdout.readline()
    proc.send_signal(sig)
    out, err = proc.communicate(timeout=10)
    assert proc.returncode == code, err
    assert out.strip().endswith("Alarm cancelled.")
    assert "Traceback" not in err


def test_non_utf8_output_still_rings() -> None:
    """Review finding R2: a Latin-1 stdout used to crash exactly when ringing."""
    result = subprocess.run(
        [*ALARM, "1s", *QUIET, "--ring-timeout", "1", "--label", "Café ☕"],
        capture_output=True,
        timeout=15,
        check=False,
        env={**os.environ, "PYTHONIOENCODING": "latin-1"},
    )
    assert result.returncode == 3, result.stderr
    assert b"ALARM - Caf\xe9 ? - " in result.stdout
    assert b"Traceback" not in result.stderr


def test_closed_stdout_does_not_crash() -> None:
    """Review finding R4: `alarm 1s | head -1` used to exit 120 with a traceback."""
    proc = subprocess.Popen(
        [*ALARM, "1s", *QUIET, "--ring-timeout", "1"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None
    proc.stdout.readline()
    proc.stdout.close()
    err = proc.stderr.read()
    assert proc.wait(timeout=10) == 3
    assert b"Traceback" not in err and b"Exception ignored" not in err


# --------------------------------------------------------------------------- pseudo-TTY


def run_in_pty(
    args: list[str], script: list[tuple[str, bytes]], timeout: float = 15
) -> tuple[int, str, list[object]]:
    """Run alarm with a real controlling terminal.

    ``script`` is a list of (wait_for_text, bytes_to_type); each text is searched
    for only in output produced after the previous step matched. Returns the exit
    code, the full output, and the terminal attributes after the program exited.
    """
    pid, master = pty.fork()
    if pid == 0:  # child
        os.execv(sys.executable, [*ALARM, *args])
    output = b""
    cursor = 0
    steps = list(script)
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if steps and (found := output.find(steps[0][0].encode(), cursor)) >= 0:
                cursor = found + len(steps[0][0])
                os.write(master, steps.pop(0)[1])
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:  # EIO: child closed the terminal
                    break
                if not chunk:
                    break
                output += chunk
        attrs = termios.tcgetattr(master)
    finally:
        reaped, status = os.waitpid(pid, os.WNOHANG)
        if reaped == 0:  # still running at the deadline: give it a moment, then kill
            time.sleep(0.5)
            reaped, status = os.waitpid(pid, os.WNOHANG)
            if reaped == 0:
                os.kill(pid, signal.SIGKILL)
                _, status = os.waitpid(pid, 0)
        os.close(master)
    return os.waitstatus_to_exitcode(status), output.decode(errors="replace"), attrs


def _cooked(attrs: list[object]) -> bool:
    lflag = attrs[3]
    assert isinstance(lflag, int)
    return bool(lflag & termios.ICANON and lflag & termios.ECHO)


def test_tty_single_key_snooze_then_dismiss() -> None:
    code, out, attrs = run_in_pty(
        ["1s", *QUIET, "--snooze", "1s"], [("stops in", b"s"), ("Snoozed", b""), ("ALARM", b"d")]
    )
    assert code == 0, out
    assert "Snoozed until" in out and "Alarm dismissed." in out
    assert "\a" in out, "terminal bell rings on a TTY"
    assert _cooked(attrs), "terminal must be back in canonical mode with echo"


def test_tty_type_ahead_does_not_dismiss() -> None:
    """AC12: Enter pressed while waiting is flushed, so the alarm still rings out."""
    code, out, attrs = run_in_pty(["2s", *QUIET, "--ring-timeout", "2"], [("set for", b"d\n")])
    assert code == 3, out
    assert "missed" in out
    assert _cooked(attrs)


def test_tty_arrow_key_does_not_dismiss() -> None:
    """Review finding R1: ESC [ D used to be read as 'D' and dismiss."""
    code, out, _ = run_in_pty(["1s", *QUIET, "--ring-timeout", "2"], [("stops in", b"\x1b[D")])
    assert code == 3, out
    assert "dismissed" not in out


def test_tty_ctrl_c_while_ringing_restores_terminal() -> None:
    """AC7 with a real line discipline: ^C becomes SIGINT while in cbreak mode."""
    code, out, attrs = run_in_pty(["1s", *QUIET], [("stops in", b"\x03")])
    assert code == 130, out
    assert "Alarm cancelled." in out
    assert "Traceback" not in out
    assert _cooked(attrs)
