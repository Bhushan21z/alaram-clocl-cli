# 07 · How AI was used

The brief asks to see how AI is directed and how its output is reviewed. This file
records that honestly, including the AI's mistakes and what caught them.

## Tools

- **Kiro CLI** (agentic coding assistant, Claude model) in the terminal: requirements,
  design, code, tests, running commands.
- **A second, independent Kiro agent** for the code review. It saw only the repository,
  not the conversation that produced it.

The full session transcript is exported alongside the submission.

## Workflow

| Phase | What I asked for | How I checked it |
|---|---|---|
| Requirements | Frame the problem, list the ambiguities with options, scope with MoSCoW, write testable acceptance criteria | Each AC must be checkable by a test or a recorded run (`05-validation.md` maps all 12) |
| Design | Architecture that keeps logic testable without real time; explicit handling of suspend and DST | **Ran experiments before accepting claims** (below) |
| Plan | Timebox with a cut line, so overruns cut features rather than tests | Followed in commit order |
| Code | One module at a time, in plan order, tests alongside | `pytest`, `ruff`, `mypy --strict` after every step |
| Review | A separate agent with instructions to *break* it, with evidence, read-only | Reproduced each Medium finding myself before fixing, then re-ran the reviewer's probes on the fixed code |
| Validation | Real binary, real sound player, real pseudo-terminal | Output captured verbatim, with harness mistakes recorded instead of hidden |

## Claims verified by running code, not by trusting the model

| Claim | How verified | Result |
|---|---|---|
| A fixed-UTC-offset approach rings an hour late across DST | `TZ=America/New_York` script, 2026-03-07 23:00 → 07:30 | Fixed offset: 8.5 h (rings 08:30). Naive local calendar: 7.5 h. This led to ADR-004 |
| `time.monotonic()` stops during suspend on Linux | `time.get_clock_info("monotonic")` | `CLOCK_MONOTONIC`. This led to ADR-003 |
| Times in the DST gap and overlap resolve predictably | Same TZ script with `fold=0/1` | 02:30 → 03:30; 01:30 overlap differs by 1 h. Tested |
| The test suite catches real bugs | Mutation script: 14 typical bugs injected one at a time | 14/14 caught |

## Where the AI got it wrong, and what caught it

Mistakes are listed in the order they were found.

1. **Type-ahead flush in the wrong place.** The first `TerminalKeys` flushed input on
   the first `read()`, after the ringing message was on screen. A key pressed in
   response to the message could be discarded. *Caught by:* reasoning about the
   ordering while writing the pty test. *Fix:* switch mode and flush when entering
   `listening()`, before the ringer starts.
2. **Ringer started outside its `try`.** If `start()` raised, `stop()` would never run.
   *Caught by:* re-reading the ringing loop against the design invariant ("ringer is
   stopped on every transition out of RINGING"). *Fix:* start inside the `try`.
3. **A unit test with the wrong expectation.** The pipe-reader test expected a partial
   line to wait for more input after the writer had already closed (EOF). *Caught by:*
   the failing test. The code was right and the test was wrong, so I fixed the test.
4. **The test helper's kill-on-timeout broke every pty test.** The non-blocking
   `waitpid` reaped the child, so the later blocking `waitpid` raised `ChildProcessError`.
   *Caught by:* 4 failing e2e tests. *Fix:* keep the status from whichever call reaped it.
5. **Bugs the first version shipped with**, found by the independent reviewer:
   arrow keys dismissed the alarm (`ESC [ D` → `d`); a non-UTF-8 terminal crashed at
   ring time; a closed pipe or terminal gave tracebacks; three tests could not fail.
   All are in `06-review.md` with evidence and fixes.
6. **My own validation harness misled me twice.** A backgrounded process in
   non-interactive bash ignores SIGINT, and `pgrep -f` matched its own command line.
   Both looked like product bugs. I investigated, re-ran correctly, and recorded both in
   `05-validation.md`.

## Where I overrode or narrowed the AI's suggestions

- **Kept the runtime stdlib-only** instead of using `click`/`rich`, for zero install
  friction and less code to trust (ADR-002).
- **Rejected the reviewer's suggested fix for R7** (throttle reads under input flood).
  It would delay a genuine `d` by up to a second to save CPU in a scenario that only a
  hostile pipe produces. I took the memory bound and left the CPU behaviour as accepted.
- **Kept R9 (`stty tostop`) as documented behaviour.** Ignoring SIGTTOU would override
  an explicit user setting.
- **Declined auto-snooze** after the ring timeout. More states and a cap for little
  value in a terminal tool. It ends as "missed" with exit 3 instead (ADR-009).

## What I'd do differently with more time

- Ship a smaller first cut (parsing, runner, a plain `input()` prompt) inside 30 minutes,
  then harden the adapters as a second iteration. Most of the overrun went into terminal
  and signal edge cases. They matter for an alarm clock, but they were not all needed to
  show the approach.
- Test the macOS path on real hardware, and run a real lid-close suspend test.
