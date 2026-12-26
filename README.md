# alarm-clock

A terminal alarm clock written in Python. It rings at a time of day or after a duration,
lets you snooze or dismiss with a single key, and is built to ring at the right moment:
after the laptop wakes from sleep, across daylight-saving changes, over SSH with no
speaker, and without leaving your terminal broken.

```console
$ alarm in 25m --label "Tea"
⏰ Alarm "Tea" set for 21:15:40 · Sat 26 Dec (in 0:25:00). Ctrl+C to cancel.
⏳ 0:24:59 until Tea
...
🔔 ALARM — Tea — 21:15:40   [s] snooze 9m · [d]/Enter dismiss (stops in 57s)
✅ Alarm dismissed.
```

**For reviewers:** the engineering process is in [`docs/`](docs/), written in this order.
The git history shows the docs committed before any code.

| Doc | What it shows |
|---|---|
| [01 Requirements](docs/01-requirements.md) | Problem framing, ambiguities and how they were resolved, MoSCoW scope, 12 acceptance criteria |
| [02 Design](docs/02-design.md) | Architecture, state machine, time handling (suspend, DST), testing strategy |
| [03 Plan](docs/03-implementation-plan.md) | Timeboxed build order, cut line, risks |
| [04 Decisions](docs/04-decisions.md) | 15 short ADRs: options considered, choice, consequences |
| [05 Validation](docs/05-validation.md) | Every acceptance criterion run against the real binary, with output |
| [06 Review](docs/06-review.md) | Independent AI review: 14 findings, triage, fixes, mutation check |
| [07 AI usage](docs/07-ai-usage.md) | Roles, how the AI was directed, how its output was verified, what was corrected, review and sign-off |

## Install

Requires Python 3.10+ on Linux or macOS. No runtime dependencies.

```bash
uv tool install .            # or: pipx install .
alarm --help
```

Without installing:

```bash
uvx --from . alarm 10s       # or: PYTHONPATH=src python3 -m alarm_clock 10s
```

## Usage

```text
alarm [in|at] WHEN [--label TEXT] [--snooze MIN] [--ring-timeout SEC]
                   [--no-sound] [--no-notify] [--dry-run]
```

| You type | It rings |
|---|---|
| `alarm 07:30` | Next 07:30: today if still ahead, otherwise tomorrow (the date is printed) |
| `alarm at 7:15pm` · `alarm 12am` | 19:15 · midnight |
| `alarm in 25m` · `alarm 1h30m` · `alarm 90s` | After that duration |
| `alarm 10s --snooze 30s --ring-timeout 20` | Quick demo |
| `alarm 07:30 --dry-run` | Prints when it would ring, then exits |

While ringing: **`s`** snooze (default 9 minutes), **`d`** or **Enter** dismiss,
**Ctrl+C** cancel. If nobody responds within the ring timeout (default 60 s), it stops
and reports the alarm as missed.

Ambiguous input is rejected with an example instead of guessed:

```console
$ alarm 730
alarm: error: '730' is ambiguous. Add a unit for a duration (730m, 730s) or use HH:MM for a time of day (07:30).
```

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Dismissed (or `--dry-run`) |
| 2 | Invalid input |
| 3 | Missed: rang until the ring timeout with no response |
| 130 / 143 / 129 | Ctrl+C / SIGTERM / terminal closed. The terminal and sound are cleaned up first |

These make it scriptable, for example `alarm 25m --label "Break" && git push`.

### How it rings

Every layer is best-effort, and the alarm fires even if all the optional ones fail:

1. Message on screen (always).
2. Terminal bell, once per second (TTY only).
3. Sound via `pw-play`, `paplay` or `afplay` if one is installed (`--no-sound` to disable).
4. Desktop notification via `notify-send` if installed (`--no-notify` to disable).

When stdout isn't a terminal, the output is plain lines with no escape codes or bell, and
answers are read line by line from stdin (`printf 's\nd\n' | alarm 5s`).

## Design in one paragraph

A small, pure core sits behind four injected interfaces: `parsing.py` turns text into a
target timestamp, and `runner.py` is the state machine (waiting → ringing → snooze /
dismiss / missed). The interfaces are `Clock`, `KeySource`, `Ringer` and `Display`. Tests
drive the whole state machine with a virtual clock in milliseconds. The real adapters
(`keys.py`, `ringer.py`, `display.py`) hold the terminal and process handling and are
covered by end-to-end tests over pipes and a pseudo-terminal.

Two time decisions matter most:

- **Wall-clock polling in ≤1 s ticks** instead of one long sleep. On Linux the monotonic
  clock stops during suspend, so a long sleep would ring late by however long the lid
  was closed ([ADR-003](docs/04-decisions.md#adr-003--wall-clock-polling-in-1-s-ticks-not-one-long-sleep-or-a-monotonic-deadline)).
- **Resolve "07:30" on the local calendar**, not with a fixed UTC offset. A fixed offset
  rings an hour late on the night clocks change. This was checked experimentally before
  choosing ([ADR-004](docs/04-decisions.md#adr-004--resolve-absolute-times-on-the-naive-local-calendar-convert-with-timestamp)).

## Development

```bash
uv sync                               # creates .venv with pytest, ruff, mypy
uv run pytest -q                      # 154 tests, ~25 s (e2e tests use real seconds)
uv run ruff check . && uv run ruff format --check .
uv run mypy                           # strict
uv run python scripts/mutation_check.py   # injects 14 bugs, expects 14 caught
TZ=America/New_York python3 scripts/dst_check.py   # the DST experiment behind ADR-004
```

```text
src/alarm_clock/
  parsing.py   pure: text → spec → target timestamp (DST-aware)
  runner.py    pure: state machine over the four interfaces
  clock.py     Clock protocol + wall clock
  keys.py      KeySource: TTY single-key (cbreak) and pipe line reader
  ringer.py    Ringer: bell, sound player subprocess, desktop notification
  display.py   Display: live status line on a TTY, plain lines otherwise
  cli.py       argparse, wiring, signals, exit codes
tests/         unit (fakes), adapters (real pty, real child processes), e2e (subprocess)
```

## Known limitations

These are deliberate scope cuts or accepted trade-offs, each recorded in the docs:

- **Foreground process.** The alarm lives as long as its terminal. No daemon,
  persistence or reboot survival (ADR-001). Use tmux or a spare terminal.
- **One alarm per process**, no recurring alarms.
- **Linux tested, macOS untested, Windows unsupported** (no `termios`).
- **Background jobs** (`alarm 25m &`) ring but can't take keys until you `fg`. With
  `stty tostop` set, the job is stopped by the shell at its first output (review R9).
- **DST gap:** a time that doesn't exist that day (for example 02:30 on spring-forward
  day) rings at the first valid time after the gap. The confirmation line shows which
  time was chosen (review R10).
- Piping an endless stream into stdin (`yes | alarm …`) keeps one core busy while
  ringing (review R7, accepted).
