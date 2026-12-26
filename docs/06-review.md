# 06 · Independent review and triage

## How the review was run

After the build was green (138 tests, ruff, `mypy --strict`), a **separate AI agent** was
given the repository with no access to the building agent's conversation or reasoning. Its instructions:

- read-only for the repo (scratch files only under `/tmp/alarm-review/`);
- read `01-requirements.md` and `02-design.md`, then all source and tests;
- **try to break it with evidence**: edge-case input, signals at every phase, job
  control, non-UTF-8 locales, closed pipes, orphan processes, CPU spin, weak tests,
  and docs that disagree with the code;
- report a findings table with severity, file:line, evidence and a suggested fix, plus
  a list of what it checked and found correct.

It wrote its own pty/signal probe scripts and ran a mutation check on a scratch copy.

## Triage

The building agent reproduced every Medium finding before accepting it (R1: the left arrow key
dismissed the alarm, exit 0; R2: `UnicodeEncodeError` raised from `display.ringing`).
After fixing, it re-ran the reviewer's own probe scripts against the new code.

| ID | Sev | Finding | Decision | Evidence after fix |
|---|---|---|---|---|
| R1 | Medium | Left arrow (`ESC [ D`) dismissed the alarm: the `D` was read as `d` | **Fixed.** `TerminalKeys` drains the whole escape sequence (30 ms window) and ignores it | pty test `test_tty_arrow_key_does_not_dismiss` → exit 3. Reviewer's probe1 clean |
| R2 | Medium | Non-UTF-8 stdout crashed **at ring time** on `—`/`·` | **Fixed.** ASCII separators when the stream isn't UTF-8, plus `errors="replace"` on stdout/stderr for labels | `PYTHONIOENCODING=latin-1 alarm 1s` → `ALARM - 20:41:42`, exit 3. `LC_ALL=C` dry-run OK. e2e `test_non_utf8_output_still_rings` |
| R3 | Low | Terminal closed (SIGHUP) → write to dead tty → exit 120 + traceback | **Fixed.** Display writes never raise. Final stdout flush redirected to /dev/null on failure | probe1: `sighup_ringing_close_master: exit=129` |
| R4 | Low | `alarm 1s \| head -1` → BrokenPipeError, exit 120 | **Fixed** (same change) | `exit=3 stderr_bytes=0`. e2e `test_closed_stdout_does_not_crash` |
| R5 | Low | Second signal during `ringer.stop()` could orphan a player that ignores SIGTERM | **Fixed.** SIGINT/TERM/HUP blocked with `pthread_sigmask` while children are reaped | probe3: double SIGTERM and double SIGINT → `orphans_alive=[]` |
| R6 | Low | `²`, Arabic-Indic digits, 5000-digit input → exit 1 traceback or silent acceptance | **Fixed.** `re.ASCII`, `isascii()` checks, 64-character input cap | All three → exit 2 with a message. New parametrized tests |
| R7 | Low | Pipe input: unbounded buffer (`</dev/zero`), 100 % CPU under `yes \|` | **Partly fixed.** Unterminated lines over 1 KiB are discarded (memory now bounded, maxrss 17 MB). CPU under a flood of input is **accepted**: the process is consuming input as fast as the user's own pipe produces it. Throttling would delay a real `d` by up to a second | `</dev/zero`: maxrss 17 MB (was 27 MB and growing). `yes \|`: unchanged, documented |
| R8 | Low | Long label → status wider than terminal → wraps and leaves a line behind on each redraw | **Fixed.** Status truncated to terminal width with `…` | `test_status_line_is_truncated_to_terminal_width` |
| R9 | Low | With `stty tostop`, a background job is stopped at its first write and never rings | **Won't fix, documented.** `tostop` is an explicit user choice that background jobs must not write. Ignoring SIGTTOU would override it | README "Known limitations" |
| R10 | Low | On spring-forward day, `02:30` set at 03:10 resolves to 03:30 today (20 min) | **Won't fix, documented.** The time doesn't exist that day. Both "03:30 today" and "02:30 tomorrow" are defensible, and the confirmation line shows exactly what was chosen | README "Known limitations" |
| R11 | Low | Three runner tests could not fail (mutation-verified by the reviewer) | **Fixed.** `test_never_rings_early` now records when the ringer started. Misnamed test renamed to what it proves. Constant assertion replaced with a real "small delay is not late" test | Mutation run after the fix: early-ring mutant now fails `test_never_rings_early` (`[1000005.0] == [1000010.0]`) |
| R12 | Low | pty test helper would hang the suite if the program hung | **Fixed.** SIGKILL the child after the deadline | — |
| R13 | Nit | Docs: missing 05/06/README, exit codes 129/143 not documented, player re-spawn rule, "9 min" vs "9m" | **Fixed.** This file, `05-validation.md`, README, design exit-code table, `--help` epilog | — |
| R14a | Nit | Ring timeout uses the wall clock | **Accepted.** Consistent with ADR-003. Changing the clock during a 60 s ring is not a real scenario | — |
| R14b | Nit | On a pipe, `"  \n"` was ignored but `"\n"` dismissed | **Fixed.** Blank line = Enter | `interpret_key` parametrized case |
| R14c | Nit | Fall-back overlap time printed without a zone | **Won't fix.** Rare. Would add noise to every confirmation line | — |

**Result:** 11 fixed, 1 partly fixed (R7), 4 accepted or documented with reasons (R9,
R10, R14a, R14c). No open Medium findings.

## Mutation check (after fixes)

To check that the tests detect real bugs, 14 typical alarm-clock bugs were injected one
at a time into a scratch copy and the suite was run (`scripts/mutation_check.py`; output
recorded below).

```text
CAUGHT  | rings 5s early                   | test_e2e::test_rings_after_duration_and_dismisses
CAUGHT  | snooze from original target      | test_runner::test_snooze_rearms_from_moment_of_snooze_then_rings_again
CAUGHT  | ringer not stopped               | test_runner::test_rings_on_time_and_dismiss_exits
CAUGHT  | fixed-offset DST bug             | test_parsing::test_dst_spring_forward_keeps_wall_clock_time
CAUGHT  | past time not moved to tomorrow  | test_parsing::test_time_already_passed_resolves_tomorrow
CAUGHT  | 12am treated as noon             | test_parsing::test_parse_when_accepts[12am]
CAUGHT  | no type-ahead flush              | test_adapters::test_terminal_keys_cbreak_flush_and_restore
CAUGHT  | terminal not restored            | test_adapters::test_terminal_keys_cbreak_flush_and_restore
CAUGHT  | busy loop at EOF                 | test_adapters::test_pipe_keys_reads_buffered_lines_and_stops_polling_at_eof
CAUGHT  | escape sequence not drained      | test_adapters::test_terminal_keys_ignore_arrow_and_function_keys
CAUGHT  | player not terminated            | test_adapters::test_stop_leaves_no_sound_process_running
CAUGHT  | bell on pipes                    | test_e2e::test_rings_after_duration_and_dismisses
CAUGHT  | missed returns 0                 | test_e2e::test_no_response_is_missed_exit_3
CAUGHT  | write errors escape              | test_adapters::test_write_errors_never_escape_the_display

14/14 mutants caught
```

## What the reviewer checked and found correct

12am/12pm and the other 12-hour forms, midnight/month/year rollover, both 2026 New York
DST nights, overlap first/second occurrence, AC9 lateness after SIGSTOP/SIGCONT ("3s
late" printed 0.000 s after resume), Ctrl+C and SIGTERM while waiting and while ringing
with the terminal restored, type-ahead flush, snooze arithmetic, background job without
`tostop`, stdin TTY with stdout piped and the reverse, `<&-` and `</dev/null` without
spinning, label sanitising and `--` before the notify-send label, no fd leaks, stdlib-only
runtime, docs commit before code commits.

## Reviewer's comment on size

The reviewer noted that ~750 source lines is heavy for a 30-minute exercise. That is
fair: the size is above the minimum. The extra code is almost all in the adapters (`keys.py`,
`ringer.py`, `display.py`), and each part exists because of a reliability requirement
that a probe showed failing: signals, job control, encodings, pipes. The core
(`parsing.py` + `runner.py`) stays small and pure.
