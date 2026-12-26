"""Command-line entry point: parse arguments, wire adapters, map outcomes to exit codes."""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import sys
import time
from collections.abc import Iterator, Sequence
from types import FrameType

from alarm_clock import __version__
from alarm_clock.clock import SystemClock
from alarm_clock.display import TerminalDisplay
from alarm_clock.keys import KeySource, PipeKeys, TerminalKeys, is_foreground
from alarm_clock.parsing import MAX_SECONDS, ParseError, parse_duration, parse_when, resolve
from alarm_clock.ringer import SoundRinger, find_sound_command
from alarm_clock.runner import AlarmConfig, AlarmRunner, Outcome

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_MISSED = 3
EXIT_INTERRUPTED = 130

EPILOG = """\
examples:
  alarm 07:30                     next 07:30, today or tomorrow
  alarm at 7:15pm --label Standup
  alarm in 25m                    25 minutes from now
  alarm 1h30m --snooze 5
  alarm 10s --ring-timeout 15     quick test
  alarm 07:30 --dry-run           show when it would ring, then exit

while ringing: s = snooze, d or Enter = dismiss, Ctrl+C = cancel

exit codes: 0 dismissed, 2 invalid input, 3 missed (no response),
            130 Ctrl+C, 143 SIGTERM, 129 terminal closed (SIGHUP)
"""


class Terminated(Exception):
    """Raised from SIGTERM/SIGHUP so ``finally`` blocks restore the terminal and stop sound."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.exit_code = 128 + signum


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alarm",
        description="Terminal alarm clock. Rings at a time of day or after a duration.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "when",
        nargs="+",
        metavar="WHEN",
        help="time of day (07:30, 7:15pm) or duration (25m, 1h30m, 90s); "
        "optionally prefixed with 'at' or 'in'",
    )
    parser.add_argument("-l", "--label", help="text shown when the alarm rings")
    parser.add_argument(
        "-s",
        "--snooze",
        default="9",
        metavar="MIN",
        help="snooze length in minutes, or with a unit like 30s (default: 9)",
    )
    parser.add_argument(
        "-t",
        "--ring-timeout",
        default="60",
        metavar="SEC",
        help="stop ringing after this many seconds with no response, or with a unit "
        "like 2m (default: 60)",
    )
    parser.add_argument("--no-sound", action="store_true", help="do not play a sound file")
    parser.add_argument(
        "--no-notify", action="store_true", help="do not send a desktop notification"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print when the alarm would ring and exit"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def to_seconds(text: str, bare_unit_seconds: int) -> int:
    """A bare number uses the option's default unit; otherwise a duration with a unit."""
    stripped = text.strip()
    if stripped.isascii() and stripped.isdigit() and len(stripped) <= 9:
        seconds = int(stripped) * bare_unit_seconds
    else:
        seconds = parse_duration(text)
    if not 0 < seconds <= MAX_SECONDS:
        raise ParseError(f"Must be between 1 second and 24 hours, got {text!r}.")
    return seconds


def clean_label(label: str | None) -> str | None:
    """Drop control characters so a label cannot break the status line or the terminal."""
    if label is None:
        return None
    cleaned = "".join(ch for ch in label if ch.isprintable()).strip()
    return cleaned or None


def main(argv: Sequence[str] | None = None) -> int:
    # A label or symbol the terminal's encoding cannot show must not crash the alarm.
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
    try:
        return _run(argv)
    finally:
        _flush_or_silence_stdout()


def _run(argv: Sequence[str] | None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        spec = parse_when(" ".join(args.when))
        snooze_seconds = to_seconds(args.snooze, 60)
        ring_timeout = to_seconds(args.ring_timeout, 1)
    except ParseError as error:
        parser.error(str(error))  # exits with code 2

    label = clean_label(args.label)
    now = time.time()
    target = resolve(spec, now)

    stdout_tty = sys.stdout.isatty()
    stdout_fd = _fileno(sys.stdout)
    display = TerminalDisplay(
        sys.stdout,
        is_tty=stdout_tty,
        label=label,
        snooze_seconds=snooze_seconds,
        foreground=lambda: stdout_fd is not None and is_foreground(stdout_fd),
    )
    display.armed(target, now)
    if args.dry_run:
        return EXIT_OK

    runner = AlarmRunner(
        AlarmConfig(target, label, snooze_seconds, float(ring_timeout)),
        clock=SystemClock(),
        keys=_key_source(),
        ringer=SoundRinger(
            sys.stdout,
            bell=stdout_tty,
            sound_command=None if args.no_sound else find_sound_command(),
            notify=not args.no_notify,
        ),
        display=display,
    )
    try:
        with _signals_raise_terminated():
            outcome = runner.run()
    except KeyboardInterrupt:
        display.cancelled()
        return EXIT_INTERRUPTED
    except Terminated as stop:
        display.cancelled()
        return stop.exit_code
    return EXIT_OK if outcome is Outcome.DISMISSED else EXIT_MISSED


def _flush_or_silence_stdout() -> None:
    """Avoid "Exception ignored ... BrokenPipeError" and exit 120 when stdout is gone."""
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        with contextlib.suppress(OSError, ValueError):
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())


def _key_source() -> KeySource:
    fd = _fileno(sys.stdin)
    if fd is not None and sys.stdin.isatty():
        return TerminalKeys(fd)
    return PipeKeys(fd)


def _fileno(stream: object) -> int | None:
    try:
        return int(stream.fileno())  # type: ignore[attr-defined]
    except (AttributeError, OSError, ValueError):
        return None


@contextlib.contextmanager
def _signals_raise_terminated() -> Iterator[None]:
    def handler(signum: int, _frame: FrameType | None) -> None:
        raise Terminated(signum)

    previous = {sig: signal.signal(sig, handler) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)
