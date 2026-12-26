# 01 · Requirements

Status: written and committed before any code (see git history: the docs commit precedes the code commits).

## 1. Brief, as given

> Next step for the Senior Software Engineer role, a 30-minute build exercise.
>
> Task: Build an alarm clock as a Python CLI application. CLI only, no web UI, no React,
> no database. There's no detailed spec; decide what to build with the time you have.
>
> Use any AI tools you normally use. Before coding, use AI to refine requirements,
> design, and implementation plan, we want to see that thinking.
>
> Submit: GitHub repo (source + README). Screen recording with narration of your
> process while building the alarm clock. CV.
>
> We care more about how you make engineering decisions, define problems, direct AI,
> review output, validate the result, than the number of features.

## 2. Problem statement

A person working in a terminal wants to be alerted at a specific time of day, or after a
duration, and then snooze or dismiss that alert.

The quality that matters most for an alarm clock is **reliability**:

1. It rings at the right moment, including after the laptop wakes from sleep and across
   daylight-saving changes.
2. It is noticeable, even when no audio device is available.
3. It never rings at a time the user did not mean. Ambiguous input is rejected and the
   resolved date and time are echoed back.
4. It never leaves the terminal broken or a sound process running after it exits.

Feature count comes second to these four properties.

## 3. Users and context

| Who | Typical use | Implication |
|---|---|---|
| Developer at a terminal | "Remind me in 25 minutes", "check the deploy at 15:00", a nap alarm | Fast, memorable syntax; relative and absolute times |
| Same user over SSH or tmux | No speaker, maybe no desktop | Ringing must degrade to a visible message plus terminal bell |
| Scripts / CI / tests | Output piped, stdin not a keyboard | No ANSI codes when piped; meaningful exit codes; scriptable input |

Platform: Linux is the primary, tested target. macOS should work (POSIX terminal APIs,
`afplay` for sound). Windows is out of scope for this timebox.

## 4. Ambiguities and how they were resolved

| # | Question | Options considered | Decision | Reason |
|---|---|---|---|---|
| Q1 | Foreground process or background daemon? | Foreground; daemon + persistence; cron/systemd timers | **Foreground process** | A daemon needs persistence, IPC and service install, which cannot be done well in 30 minutes. "No database" points the same way. See ADR-001. |
| Q2 | One alarm or many per run? | One; a list of alarms | **One per process** | Keeps the state machine small and testable. Several alarms = several terminals. |
| Q3 | Which time formats? | Absolute only; relative only; both | **Both** | "At 07:30" and "in 25 minutes" are the two dominant cases. |
| Q4 | Absolute time already passed today? | Error; next occurrence | **Next occurrence (tomorrow)**, printed with the date | Matches every physical alarm clock. Printing the date lets the user catch a mistake immediately. |
| Q5 | Ambiguous input like `730` or `25`? | Guess; reject | **Reject with an example** | Guessing wrong means a missed alarm, which is the worst failure. See ADR-006. |
| Q6 | How does a terminal "ring"? | Bell only; sound only; layered | **Layered**: message + bell always, sound if a player exists, desktop notification if available | Each layer fails silently to the next, so the alarm always fires. See ADR-005. |
| Q7 | How long does it ring? | Forever; fixed; auto-snooze | **Until snooze/dismiss, or a ring timeout (default 60 s) → reported as missed, exit 3** | A forgotten terminal should not beep forever; scripts can detect a missed alarm. See ADR-009. |
| Q8 | Snooze length? | 5, 9, 10 min | **9 minutes, configurable** | Conventional alarm-clock default; `--snooze` overrides. |
| Q9 | Laptop asleep at alarm time? | Ring late silently; skip; ring on wake | **Ring on wake and say how late** | The user still needs the alert, and should know it is late. See ADR-003. |
| Q10 | Time zones / DST? | Explicit TZ support; local only | **Local system time, DST-correct** | Covers the real use; explicit zones are a Could. See ADR-004. |

## 5. Scope (MoSCoW)

### Must
- **M1** Absolute time of day: 24-hour `HH:MM[:SS]` and 12-hour `h[:MM][:SS]am|pm`.
- **M2** Relative duration with units: `90s`, `25m`, `1h30m`, `1h 30m`.
- **M3** On start, print the resolved target (weekday, date, time) and show a live countdown.
- **M4** When due: visible alarm message and terminal bell; play a sound when a player is available.
- **M5** While ringing: single key `s` snoozes, `d` or Enter dismisses.
- **M6** Ring timeout: stop ringing, report the alarm as missed, exit code 3.
- **M7** Ctrl+C at any point: stop sound, restore the terminal, exit code 130.
- **M8** Input validation: error message names the problem and shows a valid example, exit code 2.

### Should
- **S1** `--label TEXT` shown in the countdown, the ring message and the notification.
- **S2** `--snooze MINUTES` and `--ring-timeout SECONDS`.
- **S3** Desktop notification via `notify-send` when available.
- **S4** `--dry-run`: print the resolved target and exit without waiting.
- **S5** Lateness detection: if the target passed while the process was suspended, ring on wake and say how late.
- **S6** `--no-sound`; no ANSI escapes or bell characters when stdout is not a TTY.

### Could (not planned for this timebox)
- Several alarms in one process; recurring alarms (weekdays); custom sound file; max snooze count; colours.

### Won't (this round)
- Background daemon, persistence, surviving reboot; GUI or web UI; database; named time zones; Windows support.

## 6. Acceptance criteria

Each criterion maps to at least one automated test or a recorded manual check
(see `05-validation.md`).

| ID | Given / When | Then |
|---|---|---|
| AC1 | Now is 08:00, user runs `alarm 07:30` | Target is **tomorrow** 07:30 and the printed line shows tomorrow's date |
| AC2 | User runs `alarm 25m` | Alarm fires 25 min after start (±1 s) |
| AC3 | Input `25:00`, `7:60`, `13pm`, `abc`, `0m`, `730`, `25` | Exit 2; message names the problem and shows an example |
| AC4 | Alarm ringing, user presses `s` | Ringing stops, alarm re-arms for now + snooze minutes, rings again |
| AC5 | Alarm ringing, user presses `d` or Enter | Ringing stops, exit 0 |
| AC6 | Alarm ringing, nobody responds for the ring timeout | Ringing stops, "missed" reported, exit 3 |
| AC7 | Ctrl+C while waiting or ringing | No sound process left running, terminal echo restored, exit 130 |
| AC8 | stdout is not a TTY | Output contains no `\r`, no ANSI escapes, no BEL |
| AC9 | Wall clock passes the target while the process is suspended | Rings within 1 s of resuming and reports lateness |
| AC10 | Alarm set across a spring-forward DST change | Rings at the requested local wall-clock time, not an hour off |
| AC11 | No sound player installed | Still rings (message + bell), no crash |
| AC12 | Keys typed while waiting | Do not dismiss the alarm the moment it starts ringing |

## 7. Non-functional requirements

- **Accuracy:** fires within 1 s of the target.
- **Resource use:** sleeps between ticks; no busy loop.
- **Dependencies:** standard library only at runtime, so `uv tool install` / `pipx` has nothing to resolve.
- **Testability:** time, keyboard input, sound and display are injected, so the core logic is tested without real waiting.
- **Safety:** terminal mode and child processes are always restored/cleaned up in `finally` blocks.
