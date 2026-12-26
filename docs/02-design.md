# 02 · Design

Scope is defined in `01-requirements.md`. Decisions with alternatives are recorded in
`04-decisions.md` (ADR-xxx references below).

## 1. User interface

```text
alarm [in|at] WHEN [--label TEXT] [--snooze MIN] [--ring-timeout SEC]
                   [--no-sound] [--no-notify] [--dry-run] [--version]

alarm 07:30                      # next 07:30 (today or tomorrow)
alarm at 7:15pm --label "Standup"
alarm in 25m                     # relative
alarm 1h30m --snooze 5
alarm 10s --ring-timeout 15      # quick demo
alarm 07:30 --dry-run            # print resolved time, exit
```

`WHEN` is detected automatically: a colon or `am`/`pm` means time of day; a number with a
unit (`s`, `m`, `h`) means duration. The optional keyword makes intent explicit and is
checked: `alarm at 25m` is an error rather than a guess (ADR-006).

While waiting (TTY):

```text
⏰ Alarm "Standup" set for 19:15 · Sat 26 Dec (in 0:23:41). Ctrl+C to cancel.
   0:23:40 remaining
```

While ringing (TTY):

```text
🔔 ALARM — Standup — 19:15   [s] snooze 9m · [d]/Enter dismiss (stops in 52s)
```

### Exit codes (ADR-008)

| Code | Meaning |
|---|---|
| 0 | Dismissed by the user, or `--dry-run` |
| 1 | Unexpected internal error |
| 2 | Usage / input error (argparse convention) |
| 3 | Rang until the ring timeout with no response (missed) |
| 130 | Cancelled with Ctrl+C (128 + SIGINT) |
| 143 / 129 | Terminated by SIGTERM / terminal closed (SIGHUP), cleaned up first (ADR-011) |

## 2. Architecture

Functional core, imperative shell. The state machine knows nothing about terminals,
subprocesses or real time; it talks to four small interfaces. That makes the logic
testable in milliseconds with fakes (ADR-007).

```text
                ┌──────────────────────────────────────────┐
  argv ──────▶  │ cli.py   argparse, validation, wiring,   │ ──▶ exit code
                │          exit-code mapping               │
                └──────┬──────────────────────┬────────────┘
                       │                      │
             ┌─────────▼────────┐   ┌─────────▼──────────────────────────┐
             │ parsing.py       │   │ runner.py   AlarmRunner            │
             │ pure functions:  │   │ state machine, owns the loop       │
             │ text → spec →    │   │                                    │
             │ target epoch     │   │ depends only on Protocols:         │
             └──────────────────┘   │  Clock · KeySource · Ringer ·      │
                                    │  Display                           │
                                    └─────────┬──────────────────────────┘
                                              │ implemented by
     ┌──────────────┬─────────────────────────┼──────────────────┐
     ▼              ▼                         ▼                  ▼
 clock.py      keys.py                    ringer.py         display.py
 SystemClock   TerminalKeys (cbreak+      SoundRinger       TerminalDisplay
 time.time/    select) / PipeKeys         bell + player     TTY: \r redraw
 time.sleep    (line-based, EOF-safe)     subprocess +      pipe: plain lines
                                          notify-send
```

| Module | Responsibility | Side effects |
|---|---|---|
| `parsing.py` | Parse `WHEN`, resolve to a target epoch for a given `now` | None (pure) |
| `runner.py` | State machine: wait → ring → snooze/dismiss/miss | Only via injected interfaces |
| `clock.py` | `Clock` protocol + `SystemClock` | Reads wall clock, sleeps |
| `keys.py` | `KeySource` protocol + TTY and pipe implementations | Terminal mode, stdin |
| `ringer.py` | `Ringer` protocol + `SoundRinger` | Bell, subprocesses, notification |
| `display.py` | `Display` protocol + `TerminalDisplay` | stdout |
| `cli.py` | Argument parsing, wiring, exit codes, Ctrl+C | Process exit |

## 3. State machine

```text
            start
              │
              ▼
        ┌──────────┐   now ≥ target    ┌──────────┐   'd' / Enter   ┌───────────┐
   ┌──▶ │ WAITING  │ ────────────────▶ │ RINGING  │ ──────────────▶ │ DISMISSED │ exit 0
   │    └──────────┘                   └────┬─────┘                 └───────────┘
   │                                        │ 's'               ring timeout elapsed
   │    target = now + snooze               │                   ┌───────────┐
   └────────────────────────────────────────┘ ────────────────▶ │  MISSED   │ exit 3
                                                                └───────────┘
   Ctrl+C in any state ──▶ CANCELLED (ringer stopped, terminal restored) exit 130
```

Invariants:

- The ringer is stopped on every transition out of RINGING, including exceptions
  (`try/finally` in the runner).
- The terminal is in cbreak mode only while RINGING and is restored on exit from that
  state (context manager).
- Snooze re-arms from the moment of snoozing, not from the original target.

## 4. Time handling

This is where alarm clocks usually go wrong, so it got the most design attention.

**Source of truth: wall clock (`time.time()`), polled in short ticks (ADR-003).**
The target is computed once as an absolute epoch. The loop sleeps
`min(remaining, 1.0)` seconds and re-reads the clock. Consequences:

- No accumulated drift: each tick recomputes `remaining` from the clock.
- Laptop suspend: on Linux `time.monotonic()` is `CLOCK_MONOTONIC`, which does **not**
  advance during suspend. A single `sleep(seconds_until_alarm)` or a monotonic deadline
  rings late by the suspend duration. Polling the wall clock notices within one tick
  after resume, and the runner reports how late it is (S5).
- Clock changes (NTP, manual): an alarm for "07:30" follows what the clock says, which is
  what a user means by an alarm clock.

**Absolute times are resolved on the naive local calendar, then converted with
`datetime.timestamp()` (ADR-004).** For the target date this applies that date's local
DST rules. Verified on this machine with `TZ=America/New_York`, from 23:00 on
2026-03-07 to "07:30" the next morning (spring-forward night):

| Approach | Real hours until alarm | Rings at |
|---|---|---|
| naive local date + time → `.timestamp()` | 7.5 | 07:30 ✅ |
| `datetime.now().astimezone()` + `timedelta(days=1)` | 8.5 | 08:30 ❌ (fixed UTC offset) |

Edge cases follow PEP 495 `fold=0`:

- Time in the spring-forward gap (02:30 that day) rings at 03:30, the first valid
  instant after the gap.
- Ambiguous time in the fall-back overlap (01:30) rings at its first occurrence.

**Relative durations** are `now + seconds` of real elapsed time.

**Resolution rule:** an absolute time equal to or earlier than now resolves to tomorrow.
The confirmation line always prints the weekday and date so a wrong guess is visible.

## 5. Keyboard input

- **TTY stdin** (`TerminalKeys`): switched to cbreak mode only while ringing.
  Cbreak keeps `ISIG`, so Ctrl+C still raises `KeyboardInterrupt`. Reads use
  `select()` with a timeout, so the loop never blocks. Pending input is flushed
  (`tcflush`) when ringing starts, so keys typed while waiting cannot instantly dismiss
  the alarm (AC12). Original terminal attributes are restored in `finally`.
- **Non-TTY stdin** (`PipeKeys`): line-based, also via `select()`. Scripted input is
  not flushed (that is how tests drive it). On EOF the source marks itself closed and
  stops selecting. Without that, `select()` reports an EOF pipe as always readable and
  the loop would spin at 100 % CPU.

## 6. Ringing (ADR-005)

Layers, each independent and each allowed to fail:

1. **Message:** always shown.
2. **Terminal bell** (`\a`): every ring cycle, only when stdout is a TTY (AC8).
3. **Sound:** first available of `pw-play` / `paplay` with the freedesktop
   `alarm-clock-elapsed.oga`, or `afplay` with a macOS system sound. Started with
   `Popen` (stdio to `/dev/null`) and re-spawned while still ringing if it exited
   successfully. A non-zero exit means the player can't work here (no audio server),
   so that layer is dropped instead of re-spawned every second. On stop the player is
   terminated, then killed after a short wait, with signals deferred so a second
   Ctrl+C can't interrupt the cleanup. `--no-sound` disables sound.
4. **Desktop notification:** one `notify-send` call when ringing starts, if installed.
   `--no-notify` disables it.

`OSError` from any player or notifier is swallowed and that layer is skipped; the
alarm still rings through the remaining layers (AC11).

## 7. Display

- **TTY:** one status line redrawn in place each tick with `\r` + `ESC[K`.
- **Not a TTY:** one plain line per event (set, ringing, snoozed, dismissed, missed),
  no `\r`, no escapes, no bell, so logs stay readable (AC8).

## 8. Error handling

| Situation | Behaviour |
|---|---|
| Invalid `WHEN` or options | `parser.error(...)` with a concrete example, exit 2 |
| Sound player missing or fails | Skip that layer silently |
| `notify-send` missing or fails | Skip silently |
| Ctrl+C | `KeyboardInterrupt` propagates out of the runner; `finally` blocks stop the ringer and restore the terminal; CLI prints "Alarm cancelled." and exits 130 |
| Unexpected exception | Ringer/terminal still cleaned up by `finally`; traceback shown; exit 1 |

## 9. Testing strategy

| Layer | Technique | Covers |
|---|---|---|
| Parsing | Table-driven `pytest.mark.parametrize` with a fixed `now` | AC1, AC3, 12/24 h, units, boundaries |
| DST | `TZ` + `time.tzset()` fixture (POSIX) | AC10, gap and overlap |
| Runner | `FakeClock` (sleep advances virtual time), scripted `FakeKeys`, recording `FakeRinger` / `FakeDisplay` | AC2, AC4–AC6, AC9, AC12, ringer always stopped |
| Adapters | `shutil.which` patched; real short-lived subprocess for stop/cleanup | AC11, no orphan process |
| End to end | `subprocess.run([sys.executable, "-m", "alarm_clock", ...])` with piped stdin and short durations; SIGINT test | AC3, AC5–AC8, exit codes |
| Manual | Real terminal runs with sound, snooze, Ctrl+C, suspend | Recorded in `05-validation.md` |

Static checks: `ruff check`, `ruff format --check`, `mypy --strict`.
