"""Making noise. Every layer is best-effort and fails silently (ADR-005)."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import time
from typing import Protocol, TextIO

# (player, sound file) candidates, first available wins.
SOUND_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("pw-play", "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"),
    ("paplay", "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"),
    ("afplay", "/System/Library/Sounds/Glass.aiff"),
)
BELL_INTERVAL = 1.0


class Ringer(Protocol):
    def start(self, label: str | None) -> None: ...

    def tick(self) -> None:
        """Called repeatedly while ringing: repeat bell, restart sound if it ended."""
        ...

    def stop(self) -> None:
        """Must be safe to call more than once and must leave no child running."""
        ...


def find_sound_command() -> list[str] | None:
    for player, sound in SOUND_CANDIDATES:
        path = shutil.which(player)
        if path and os.path.exists(sound):
            return [path, sound]
    return None


class SoundRinger:
    def __init__(
        self,
        stream: TextIO = sys.stdout,
        *,
        bell: bool = True,
        sound_command: list[str] | None = None,
        notify: bool = True,
    ) -> None:
        self._stream = stream
        self._bell = bell
        self._sound_command = sound_command
        self._notify = notify
        self._sound: subprocess.Popen[bytes] | None = None
        self._notifier: subprocess.Popen[bytes] | None = None
        self._sound_ok = False
        self._last_bell = float("-inf")

    def start(self, label: str | None) -> None:
        self._sound_ok = self._sound_command is not None
        self._last_bell = float("-inf")
        if self._notify:
            self._notifier = _spawn(notification_command(label))
        self.tick()

    def tick(self) -> None:
        now = time.monotonic()
        if self._bell and now - self._last_bell >= BELL_INTERVAL:
            self._last_bell = now
            with contextlib.suppress(OSError, ValueError):
                self._stream.write("\a")
                self._stream.flush()
        self._keep_sound_playing()

    def stop(self) -> None:
        self._sound_ok = False
        sound, self._sound = self._sound, None
        notifier, self._notifier = self._notifier, None
        _terminate(sound)
        _terminate(notifier, grace=0.5)

    def _keep_sound_playing(self) -> None:
        if not self._sound_ok or self._sound_command is None:
            return
        if self._sound is not None:
            code = self._sound.poll()
            if code is None:
                return  # still playing
            self._sound = None
            if code != 0:  # player is broken here (no audio server, bad file): give up
                self._sound_ok = False
                return
        self._sound = _spawn(self._sound_command)
        if self._sound is None:
            self._sound_ok = False


def notification_command(label: str | None) -> list[str] | None:
    path = shutil.which("notify-send")
    if path is None:
        return None
    body = label or "Time is up"
    # "--" stops option parsing, so a label such as "--help" stays a label.
    return [path, "--urgency=critical", "--app-name=alarm", "--", "Alarm", body]


def _spawn(command: list[str] | None) -> subprocess.Popen[bytes] | None:
    if command is None:
        return None
    try:
        return subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return None


def _terminate(process: subprocess.Popen[bytes] | None, grace: float = 1.0) -> None:
    if process is None or process.poll() is not None:
        if process is not None:
            process.wait()
        return
    process.terminate()
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
