# 04 · Decision log (lightweight ADRs)

Format: context → options → decision → consequences. "Revisit if" says what would change
the decision.

---

## ADR-001 · Foreground process, not a background daemon

- **Context:** An alarm must exist from "set" until "ring". Either the process lives that
  long, or something persists the alarm and wakes up later.
- **Options:** (a) foreground process; (b) daemon + JSON state file + `alarm list/cancel`;
  (c) delegate to `at`/cron/systemd timers.
- **Decision:** (a).
- **Why:** (b) needs persistence, locking, IPC and service install, so in 30 minutes it would be
  shallow everywhere. (c) loses snooze/dismiss interaction and is platform-specific. The
  brief also says no database.
- **Consequences:** Alarm dies with the terminal. Users who want it in the background use
  tmux or a second terminal.
- **Revisit if:** multiple persistent alarms or reboot survival become requirements.

## ADR-002 · Standard library only at runtime

- **Options:** `click`/`typer` + `rich` vs `argparse` + plain ANSI.
- **Decision:** stdlib only. Dev tools (pytest, ruff, mypy) are dev dependencies.
- **Why:** Zero install friction (`uv tool install .` resolves nothing), less code for a
  reviewer to trust, and the UI needs are a single redrawn line.
- **Consequences:** Hand-written ANSI handling (`\r`, `ESC[K`), a few more lines in `cli.py`.

## ADR-003 · Wall-clock polling in ≤1 s ticks, not one long sleep or a monotonic deadline

- **Context:** The process must notice the alarm time even if the machine was suspended
  or the clock changed.
- **Options:** (a) `time.sleep(total)`; (b) monotonic deadline; (c) wall-clock epoch target,
  sleep `min(remaining, 1 s)`, re-check.
- **Decision:** (c).
- **Why:** On Linux `time.monotonic()` is `CLOCK_MONOTONIC` (checked with
  `time.get_clock_info`), which stops during suspend. (a) and (b) ring late by the
  suspend duration. (c) wakes at most 1 s after resume and also drives the countdown.
  Cost: one wake-up per second, which is negligible.
- **Consequences:** A clock set backwards delays the alarm by the same amount, and a
  clock set forwards brings it closer. For an alarm *clock*, following the clock is the
  intended behaviour.

## ADR-004 · Resolve absolute times on the naive local calendar, convert with `.timestamp()`

- **Context:** "07:30 tomorrow" across a DST change.
- **Options:** (a) `datetime.now().astimezone()` and `timedelta` arithmetic;
  (b) `zoneinfo` with the system zone name; (c) naive local date + time → `.timestamp()`.
- **Decision:** (c).
- **Why:** (a) attaches a *fixed* UTC offset and rang one hour late in a verified
  experiment (8.5 h instead of 7.5 h on the 2026 New York spring-forward night;
  reproduce with `TZ=America/New_York python3 scripts/dst_check.py`). (b) needs the
  IANA zone name, which is not reliably discoverable on every system. (c) delegates to
  the platform's local-time rules for the target date; gaps and overlaps follow PEP 495
  `fold=0`.
- **Consequences:** A time inside the DST gap rings at the first valid instant after it. An
  ambiguous time rings at its first occurrence. Both are documented and tested.

## ADR-005 · Layered ringing with silent degradation

- **Options:** bell only; require a sound library; layered best-effort.
- **Decision:** message + bell always (bell only on TTY), sound via an available system
  player, desktop notification if available. Any layer may fail without affecting the
  others.
- **Why:** The alarm must never fail to fire because audio is missing (SSH, containers,
  CI). System players avoid a native audio dependency.
- **Consequences:** Sound depends on host tools (`pw-play`/`paplay`/`afplay`). Without
  them the alarm is visible plus bell only, which is acceptable and documented.

## ADR-006 · Reject ambiguous input instead of guessing

- **Context:** `730`, `25`, `7.30` could each mean several things.
- **Decision:** time of day needs `:` or `am/pm`; a duration needs a unit. Anything else
  is an error with an example. An explicit `in`/`at` keyword is validated against the
  detected kind.
- **Why:** A wrong guess produces an alarm at the wrong time, which the user discovers
  only when it fails to ring. An error costs them a few seconds.
- **Consequences:** Slightly stricter syntax. The error messages carry the examples.

## ADR-007 · Inject Clock, KeySource, Ringer and Display as Protocols

- **Options:** monkeypatch `time.sleep`/`time.time` globally in tests; or inject
  dependencies.
- **Decision:** inject small `typing.Protocol` interfaces into `AlarmRunner`.
- **Why:** Tests run the full state machine (snooze cycles, timeouts, suspend) in
  milliseconds with a virtual clock, deterministically, with no global patching.
- **Consequences:** Four tiny interfaces. Real adapters are thin and covered by
  end-to-end tests.

## ADR-008 · Exit-code contract

- **Decision:** 0 dismissed / dry-run, 1 internal error, 2 usage error, 3 missed,
  130 Ctrl+C.
- **Why:** Lets scripts chain on the outcome, e.g. `alarm 25m && git push`. 2 and 130 follow
  argparse and shell conventions.

## ADR-009 · Ring timeout ends as "missed", not auto-snooze

- **Options:** ring forever; stop after a timeout; auto-snooze after a timeout.
- **Decision:** stop after `--ring-timeout` (default 60 s), report missed, exit 3.
- **Why:** Ringing forever in a forgotten terminal is hostile. Auto-snooze needs a cap
  and more states, and its benefit is small for a terminal tool. Exit 3 makes "nobody
  answered" observable.
- **Revisit if:** used as a wake-up alarm, where auto-snooze is the expected behaviour.

## ADR-010 · Flush keyboard input when ringing starts (TTY only)

- **Context:** A user typing in the alarm's terminal while waiting (for example pressing
  Enter) would leave bytes in the input buffer that dismiss the alarm the instant it rings.
- **Decision:** `tcflush(TCIFLUSH)` when entering RINGING on a TTY. Piped input is not
  flushed, because that is how scripts and tests answer the alarm.
- **Consequences:** On a TTY, only keys pressed after the alarm starts ringing count.

---

Decisions made during implementation and review are appended below.

## ADR-011 · SIGTERM and SIGHUP raise an exception, like Ctrl+C

- **Context:** By default SIGTERM and SIGHUP kill Python immediately. `finally` blocks
  don't run, so the terminal stays in cbreak mode and the sound player keeps playing.
- **Decision:** While the alarm runs, both signals raise `Terminated(signum)`. It unwinds
  through the same `finally` blocks as `KeyboardInterrupt`, and the process exits
  `128 + signum` (143, 129), the shell convention.
- **Found by:** writing the e2e SIGTERM test before the handler existed.

## ADR-012 · Never touch the terminal from a background job

- **Context:** `alarm 25m &` is a natural thing to type. `tcsetattr` from a background
  process group sends SIGTTOU, which **stops** the process. The alarm would never ring.
- **Decision:** `TerminalKeys` switches to cbreak only when
  `tcgetpgrp(fd) == getpgrp()`. A background alarm still rings (message, bell, sound,
  notification) but takes no keys. It is answered by `fg`, or stops at the ring timeout.
  The countdown line is suppressed while in the background so it doesn't overwrite
  the shell prompt.
- **Limitation:** with `stty tostop` the first write stops the job. This is left as is
  because it is the user's explicit setting (review R9).

## ADR-013 · Read stdin as a raw file descriptor

- **Context:** Mixing `select()` on fd 0 with `sys.stdin.readline()` strands buffered
  lines where `select()` can't see them. Scripted `s\nd\n` then loses the `d`.
- **Decision:** `PipeKeys` uses `os.read` with its own line buffer, capped at 1 KiB per
  unterminated line (review R7).

## ADR-014 · Output may fail. The alarm may not.

- **Context:** The review found that a Latin-1 locale (R2), a closed pipe (R4) and a
  hung-up terminal (R3) each turned into a traceback, the first one at the moment the
  alarm should ring.
- **Decision:** The display never raises: writes are wrapped, non-UTF-8 streams get
  ASCII separators, and stdout/stderr use `errors="replace"`. Ringing behaviour does not
  depend on whether output succeeded.

## ADR-015 · Escape sequences are ignored as a unit

- **Context:** Review R1: the left arrow sends `ESC [ D`, and `D` dismissed the alarm.
- **Options:** (a) only lowercase keys count; (b) drain escape sequences.
- **Decision:** (b), which keeps `S`/`D` working with Caps Lock on and also covers
  function keys (`ESC [ 15 ~`).
