"""Mutation check: inject typical alarm-clock bugs one at a time and confirm a test fails.

Usage:  uv run python scripts/mutation_check.py

Works on a temporary copy of the repository; the working tree is never modified.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (name, file, original text, mutated text). Each original must occur exactly once.
MUTANTS: list[tuple[str, str, str, str]] = [
    ("rings 5s early", "runner.py", "if remaining <= 0:", "if remaining <= 5:"),
    (
        "snooze from original target",
        "runner.py",
        "target = now + self._config.snooze_seconds",
        "target = target + self._config.snooze_seconds",
    ),
    (
        "ringer not stopped",
        "runner.py",
        "                self._ringer.stop()",
        "                pass",
    ),
    (
        "fixed-offset DST bug",
        "parsing.py",
        "            candidate = datetime(\n"
        "                day.year, day.month, day.day, spec.hour, spec.minute, spec.second,"
        " fold=fold\n            ).timestamp()",
        "            candidate = datetime.fromtimestamp(now).astimezone().replace("
        "hour=spec.hour, minute=spec.minute, second=spec.second, microsecond=0"
        ").timestamp() + offset * 86400",
    ),
    (
        "past time not moved to tomorrow",
        "parsing.py",
        "if candidate > now:",
        "if candidate > now - 86400:",
    ),
    (
        "12am treated as noon",
        "parsing.py",
        'hour = hour % 12 + (12 if match["ampm"] == "p" else 0)',
        'hour = hour + (12 if match["ampm"] == "p" else 0)',
    ),
    ("no type-ahead flush", "keys.py", "termios.tcflush(self._fd, termios.TCIFLUSH)", "pass"),
    (
        "terminal not restored",
        "keys.py",
        "termios.tcsetattr(self._fd, termios.TCSADRAIN, saved)",
        "pass",
    ),
    ("busy loop at EOF", "keys.py", "            self._eof = True\n", "            pass\n"),
    (
        "escape sequence not drained",
        "keys.py",
        "            self._drain()\n            return None",
        "            return None",
    ),
    ("player not terminated", "ringer.py", "    process.terminate()", "    return"),
    ("bell on pipes", "cli.py", "bell=stdout_tty,", "bell=True,"),
    (
        "missed returns 0",
        "cli.py",
        "return EXIT_OK if outcome is Outcome.DISMISSED else EXIT_MISSED",
        "return EXIT_OK",
    ),
    (
        "write errors escape",
        "display.py",
        "        except (OSError, ValueError):  # terminal hung up",
        "        except ZeroDivisionError:  # terminal hung up",
    ),
]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="alarm-mutation-") as tmp:
        work = Path(tmp)
        for part in ("src", "tests", "pyproject.toml"):
            source = ROOT / part
            if source.is_dir():
                shutil.copytree(source, work / part, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                shutil.copy2(source, work / part)
        env = {**os.environ, "PYTHONPATH": str(work / "src")}
        caught = 0
        for name, filename, old, new in MUTANTS:
            path = work / "src" / "alarm_clock" / filename
            original = path.read_text()
            if original.count(old) != 1:
                print(f"STALE    | {name}: pattern not found once in {filename}")
                return 2
            path.write_text(original.replace(old, new))
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"],
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
            path.write_text(original)
            failed = next(
                (line[7:] for line in result.stdout.splitlines() if line.startswith("FAILED ")),
                "",
            )
            ok = result.returncode != 0
            caught += ok
            print(f"{'CAUGHT  ' if ok else 'SURVIVED'} | {name:32} | {failed[:80]}", flush=True)
        print(f"\n{caught}/{len(MUTANTS)} mutants caught")
        return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
