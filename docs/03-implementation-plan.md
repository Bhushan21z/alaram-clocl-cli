# 03 · Implementation plan

## Timebox: 30 minutes of build

| Slot | Step | Output | Done when |
|---|---|---|---|
| 0–8 min | Requirements, design, decisions, plan (AI-assisted) | `docs/01`–`04` | Committed before any code |
| 8–12 | Scaffold + parsing | `pyproject.toml`, `parsing.py`, parsing tests | AC1, AC3, AC10 tests green |
| 12–19 | State machine with fakes | `runner.py`, `clock.py`, runner tests | AC2, AC4–AC6, AC9, AC12 green |
| 19–23 | Real adapters + CLI | `keys.py`, `ringer.py`, `display.py`, `cli.py` | `alarm 5s` rings in a real terminal |
| 23–26 | End-to-end tests, ruff, mypy | `tests/test_e2e.py` | All checks green |
| 26–28 | Independent AI review, fix findings | `docs/06-review.md` | No open High findings |
| 28–30 | Manual validation, README | `docs/05-validation.md`, `README.md` | Every AC has evidence |

## Order rationale

1. **Parsing first.** It is pure, has the most edge cases, and every other piece depends
   on a correct target time.
2. **State machine before adapters.** The core behaviour (snooze, timeout, lateness) is
   proven with fakes before any terminal or audio code exists, so adapter bugs cannot
   hide logic bugs.
3. **Adapters last and thin.** They contain the hard-to-test side effects, so they get
   end-to-end tests and manual validation.

## Cut line

If behind schedule at minute 19, drop in this order: S3 desktop notification → S5 lateness
message (the wall-clock loop still rings on wake) → S4 `--dry-run`. **Must** items are
never cut. Tests for Must items are never cut.

## Commit plan

One commit per row above, so the history shows the order of work:
`docs:` → `feat(parsing):` → `feat(runner):` → `feat(cli):` → `test(e2e):` → `fix(review):` → `docs(validation):`.

## Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Terminal left in cbreak mode after a crash or Ctrl+C | User's shell broken | Context manager with `finally`; e2e SIGINT test; manual check that `stty -a` shows `icanon echo` afterwards |
| Orphan sound process after exit | Sound keeps playing | `Ringer.stop()` in `finally`; terminate → wait → kill; test with a real child process |
| `select()` busy loop on stdin EOF | 100 % CPU | `PipeKeys` marks EOF and stops polling; unit test |
| Flaky timing tests | Untrustworthy CI | Virtual clock for logic; e2e tests use second-scale durations with generous timeouts |
| DST arithmetic error | Alarm an hour off | ADR-004 approach, verified experimentally, tested with `TZ` fixture |

## Actual vs planned

Filled in after the build (see the end of `05-validation.md`).
