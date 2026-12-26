# 07 · How AI was used

The brief asks how AI is directed and how its output is reviewed and validated. This
file records that, including the AI's mistakes and what caught them.

## Roles

| Role | Who | Responsibilities |
|---|---|---|
| Direction and sign-off | Bhushan Wanjari | Set the brief and the working rules: a full analysis and detailed plan **before** any implementation; every decision documented; a complete submission (code, docs, decision log, narration). Reviewed the result, ran it, and approved every decision (see "Review and sign-off" below) |
| Assistant | Kiro CLI (agentic assistant, Claude model) | Worked under those rules: drafted the requirements, design, plan, code and tests, ran the validation, and triaged the review findings. All of it was submitted for sign-off |
| Independent reviewer | A second Kiro agent, started fresh | Read-only adversarial review. It saw only the repository, not the conversation that produced it |

## Workflow and the checks at each step

| Phase | Output | How it was checked |
|---|---|---|
| Requirements | `01-requirements.md`: problem framing, 10 open questions with options and decisions, MoSCoW, 12 acceptance criteria | Each AC must be checkable by a test or a recorded run. `05-validation.md` maps all 12 |
| Design | `02-design.md`, ADR-001..010 | Two claims checked **by experiment before** the design was accepted (table below) |
| Plan | `03-implementation-plan.md` with a cut line (features are cut, tests are not) | Commit order follows the plan |
| Build | One module at a time, tests alongside | `pytest`, `ruff`, `mypy --strict` after every step |
| Review | `06-review.md` | Medium findings reproduced before fixing. The reviewer's own probes re-run on the fixed code |
| Validation | `05-validation.md` | Real binary, real sound player, real pseudo-terminal. Output copied verbatim, and harness mistakes recorded instead of hidden |
| Test quality | `scripts/mutation_check.py` | 14 typical bugs injected one at a time: 14 caught |

## Claims verified by running code, not by trusting the model

| Claim | How verified | Result |
|---|---|---|
| A fixed-UTC-offset approach rings an hour late across DST | `TZ=America/New_York` script, 2026-03-07 23:00 → 07:30 | Fixed offset: 8.5 h (rings 08:30). Local calendar: 7.5 h. Led to ADR-004 |
| `time.monotonic()` stops during suspend on Linux | `time.get_clock_info("monotonic")` | `CLOCK_MONOTONIC`. Led to ADR-003 |
| Times in the DST gap and overlap resolve predictably | Same script with `fold=0/1` | 02:30 → 03:30; 01:30 overlap differs by 1 h. Tested |
| The test suite catches real bugs | Mutation script | 14/14 caught |

## Where the AI got it wrong, and what caught it

Listed in the order they were found.

1. **Type-ahead flush in the wrong place.** The first `TerminalKeys` flushed input on
   the first `read()`, after the ringing message was on screen. A key pressed in
   response to the message could be discarded. *Caught by:* reasoning about ordering
   while writing the pty test. *Fix:* switch mode and flush when entering `listening()`,
   before the ringer starts.
2. **Ringer started outside its `try`.** If `start()` raised, `stop()` would never run.
   *Caught by:* re-reading the loop against the design invariant ("the ringer is
   stopped on every transition out of RINGING"). *Fix:* start inside the `try`.
3. **A unit test with the wrong expectation.** It expected a partial line to wait for
   more input after the pipe writer had already closed. *Caught by:* the failing test.
   The code was right and the test was wrong, so the test was fixed.
4. **The pty helper's kill-on-timeout broke every pty test.** A non-blocking `waitpid`
   reaped the child, so the later blocking call raised `ChildProcessError`. *Caught by:*
   4 failing e2e tests.
5. **Bugs in the first version, found by the independent reviewer:** arrow keys
   dismissed the alarm (`ESC [ D` → `d`); a non-UTF-8 terminal crashed at ring time; a
   closed pipe or terminal gave tracebacks; three tests could never fail. All are in
   `06-review.md` with evidence and fixes. None of these were caught by the first 138
   tests, which is why the independent review step exists.
6. **The validation harness misled three times.** A backgrounded process in
   non-interactive bash ignores SIGINT (twice: once in validation, and once when the
   video recorder ran `pytest` with SIGINT inherited as ignored), and `pgrep -f` matched
   its own command line. All three looked like product bugs. They were investigated,
   re-run correctly and recorded in `05-validation.md`.

## Review suggestions that were declined or narrowed

- **R7, throttle reads under input flood.** Declined. It would delay a real `d` by up
  to a second to save CPU in a case that only a hostile pipe produces. The memory bound
  was taken.
- **R9, `stty tostop`.** Kept as documented behaviour. Ignoring SIGTTOU would override
  an explicit user setting.
- **Auto-snooze after the ring timeout.** Declined during design (ADR-009). It adds
  states and a cap for little value. The alarm ends as "missed" with exit 3.
- **Runtime libraries (`click`, `rich`).** Declined (ADR-002): stdlib only, nothing to
  install.

## Review and sign-off

On 26 Dec 2026 I reviewed the finished submission before sending it: the requirements,
design, decision log, plan, code, tests, validation record and walkthrough video. I ran
the tests and the alarm myself. I agree with every decision as documented, including
the review findings that were declined (R7, R9) and the scope cuts, so none were
changed.

## With more time

- Ship a smaller first cut inside 30 minutes (parsing, runner, a plain `input()` prompt),
  then harden the adapters as a second iteration. Most of the overrun went into terminal
  and signal edge cases. Those matter for an alarm clock, but not all of them were
  needed to show the approach.
- Test the macOS path on real hardware, and run a real lid-close suspend test.

## The video

The narrated video is a walkthrough recorded after the build, with an AI voice. Every
command in it runs live against this repository. No screen recorder was running during
the build itself, so the git history and these documents are the record of its order.
