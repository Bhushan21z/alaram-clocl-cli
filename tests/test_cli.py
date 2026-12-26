from __future__ import annotations

import pytest

from alarm_clock.cli import clean_label, main, to_seconds
from alarm_clock.parsing import ParseError


@pytest.mark.parametrize(
    ("text", "unit", "expected"),
    [("9", 60, 540), ("30s", 60, 30), ("2m", 1, 120), ("60", 1, 60), ("1h", 1, 3600)],
)
def test_to_seconds(text: str, unit: int, expected: int) -> None:
    assert to_seconds(text, unit) == expected


@pytest.mark.parametrize("text", ["0", "abc", "-1", "1441", "99999999999", "\u00b2", "9" * 5000])
def test_to_seconds_rejects(text: str) -> None:
    with pytest.raises(ParseError):
        to_seconds(text, 60)


def test_clean_label_strips_control_characters() -> None:
    assert clean_label("Tea\x1b[2J\nnow\a") == "Tea[2Jnow"
    assert clean_label("  \n ") is None
    assert clean_label(None) is None


def test_dry_run_prints_resolved_time_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["in", "25m", "--dry-run", "--label", "Tea"]) == 0
    out = capsys.readouterr().out
    assert out.startswith('Alarm "Tea" set for ') and "(in 0:25:00)" in out


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["25:00"], "Hour must be 0-23"),
        (["730"], "ambiguous"),
        (["5m", "--snooze", "0"], "between 1 second and 24 hours"),
        (["5m", "--ring-timeout", "soon"], "Invalid duration"),
    ],
)
def test_invalid_input_exits_2_with_message(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)
    assert exit_info.value.code == 2
    assert message in capsys.readouterr().err
