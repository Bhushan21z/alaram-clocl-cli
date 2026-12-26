# 05 · Validation

Environment: Ubuntu 24.04, Linux 7.0, GNOME on Wayland, Python 3.12.13, `pw-play`
(PipeWire) and `notify-send` installed. Date of the runs: Sat 26 Dec 2026, IST (UTC+5:30, no DST).

Automated tests prove the logic. These manual runs use the real installed `alarm`
binary, the real sound player and a real pseudo-terminal, to check the parts that
unit tests replace with fakes. Outputs below are copied from the runs.

## Acceptance criteria

| AC | Check | Result |
|---|---|---|
| AC1 | `alarm <one minute ago> --dry-run` at 20:46 | ✅ `Alarm set for 20:45 · Sun 27 Dec (in 23:58:23)` |
| AC2 | `alarm 3s`, timed with `date +%s.%N` | ✅ `elapsed 3.07s for a 3s alarm` (includes interpreter start-up) |
| AC3 | 10 invalid inputs | ✅ all exit 2 with a specific message, see below |
| AC4 | pty: press `s` (no Enter), then `d` | ✅ rang, `Snoozed until`, rang again 2 s later, `Alarm dismissed.`, exit 0 |
| AC5 | Enter / `d` dismiss | ✅ exit 0 (pipe and pty) |
| AC6 | No response, `--ring-timeout 2` | ✅ `No response, alarm stopped (missed).` exit 3 |
| AC7 | pty, **real `pw-play`**, `^C` while ringing | ✅ player running while ringing, exit 130, **no player left after exit**, terminal back to canonical + echo |
| AC8 | Piped output, scanned for `\r`, ESC, BEL | ✅ `CR/ESC/BEL present: False` |
| AC9 | `SIGSTOP` for 5 s across the target, then `SIGCONT` | ✅ `Ringing 3s late: the computer was asleep or the clock changed.` then ALARM |
| AC10 | `TZ=America/New_York`, 23:00 on 2026-03-07 → `07:30` | ✅ `2026-03-08 07:30:00 (7.5 real hours)` |
| AC11 | `PATH` with no player and no `notify-send` | ✅ `player: None \| notify: None`, still rang, exit 0 |
| AC12 | pty: Enter, Enter, `d` typed while waiting | ✅ ignored: rang until the timeout, exit 3 |
| NFR | CPU over a 10 s wait | ✅ `wall=11.08s user=0.06s sys=0.01s maxrss=17MB` |

### AC3 output

```text
alarm: error: Hour must be 0-23 in '25:00'. For 12-hour time add am/pm.
alarm: error: Minutes must be 00-59 in '7:60'.
alarm: error: Hour must be 1-12 with am/pm in '13pm', e.g. 7:15pm or 19:15.
alarm: error: Could not understand 'abc'. Examples: 07:30, 7:15pm, 25m, 1h30m, 90s.
alarm: error: Duration must be greater than zero, got '0m'.
alarm: error: '730' is ambiguous. Add a unit for a duration (730m, 730s) or use HH:MM for a time of day (07:30).
alarm: error: '25' is ambiguous. Add a unit for a duration (25m, 25s) or use HH:MM for a time of day (07:30).
alarm: error: Use a colon for a time of day: 7:30.
alarm: error: 'in' expects a duration such as 25m, got a time of day: 'in 7:30'.
alarm: error: 'at' expects a time of day such as 07:30, got a duration: 'at 25m'.
```

### AC4: what the terminal showed (status-line redraws expanded to lines)

```text
⏰ Alarm "Tea" set for 20:47:55 · Sat 26 Dec (in 0:00:02). Ctrl+C to cancel.
⏳ 0:00:02 until Tea
⏳ 0:00:01 until Tea
🔔 ALARM — Tea — 20:47:55   [s] snooze 2s · [d]/Enter dismiss (stops in 60s)
😴 Snoozed until 20:47:57 (in 0:00:02).
⏳ 0:00:02 until Tea
⏳ 0:00:01 until Tea
🔔 ALARM — Tea — 20:47:57   [s] snooze 2s · [d]/Enter dismiss (stops in 60s)
✅ Alarm dismissed.
exit: 0 | terminal restored: True
```

### AC7: real sound player, Ctrl+C on a pseudo-terminal

```text
players while ringing: ['83172 /usr/bin/pw-play /usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga']
exit code: 130
players after exit: []
terminal canonical+echo restored: True
last line: Alarm cancelled.
```

### AC9: suspended across the target

```text
Alarm set for 20:47:10 · Sat 26 Dec (in 0:00:02). Ctrl+C to cancel.
Ringing 3s late: the computer was asleep or the clock changed.
ALARM — 20:47:10. Enter s to snooze, d to dismiss.
No response, alarm stopped (missed).
```

`SIGSTOP` is a stand-in for laptop sleep: in both cases the process doesn't run
while the wall clock moves on. A real lid-close test was not done here. ADR-003 explains
why the wall-clock design handles it (`CLOCK_MONOTONIC` stops during suspend; `time.time()`
does not).

## False alarms during validation (kept for honesty)

Two of the first validation runs gave misleading results. Each was caused by the test
harness, not the program:

1. **"SIGINT exited 3 instead of 130."** The alarm was started with `&` in a
   non-interactive bash. Such jobs start with SIGINT *ignored*
   (`SigIgn: 0000000000000006` in `/proc/<pid>/status`, bit 2 set), so the signal never
   arrived. Re-run on a real pty with `^C` typed: exit 130.
2. **"2 pw-play processes left after exit."** `pgrep -f 'pw-play…'` matched the
   validation shell's own command line. `ps` filtered on the exact binary `/usr/bin/pw-play` showed none.

Both were re-run properly instead of recording either result.

A third case came later, while recording the walkthrough video. The recorder had been
started as a background job, so the whole process tree, including `pytest`, inherited
SIGINT as ignored (`signal.getsignal(SIGINT)` returned `1`, which is SIG_IGN). Three
Ctrl+C tests failed on screen. Run in the foreground, the same tests passed (`4 passed`).
The recorder now resets SIGINT to the default in its child process, and the video was
re-recorded.

## Static checks and automated tests (final run, after `scripts/` was added)

```text
$ uv run ruff check .          All checks passed!
$ uv run ruff format --check . 26 files already formatted
$ uv run mypy                  Success: no issues found in 18 source files
$ uv run pytest -q             154 passed in 23.86s
```

Mutation check: 14/14 injected bugs caught (see `06-review.md`).

## Not validated

- macOS (`afplay` path): no Mac available. The code path is two lines and uses the same
  subprocess handling as `pw-play`.
- A real laptop suspend (lid close). `SIGSTOP` was used as the stand-in, see AC9.
- Windows: out of scope (no `termios`).

## Actual vs planned

The plan in `03-implementation-plan.md` was followed in order: docs → parsing → runner →
adapters/CLI → e2e → review → validation. The git history shows the same sequence. The
runner, adapters/CLI and e2e work were committed as three slices in one step at 20:25,
once all three were green, so those three commits share a timestamp.
The time went over the 30-minute box. Most of the overrun was in the adapters
(terminal modes, signals, job control) and in fixing the review findings. Those were not
cut, because the reliability goals rank above feature count. The cut-line
items (notification, lateness, dry-run) were all delivered.
