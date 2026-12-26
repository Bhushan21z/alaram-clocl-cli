"""Reproduce the experiment behind ADR-003 and ADR-004.

Usage:  TZ=America/New_York python3 scripts/dst_check.py
"""

import time
from datetime import datetime, timedelta

now = datetime(2026, 3, 7, 23, 0).timestamp()  # the night before US spring-forward
print("now:", time.strftime("%a %d %b %H:%M %Z", time.localtime(now)), "-> alarm for 07:30")

aware = datetime.fromtimestamp(now).astimezone()  # attaches a FIXED offset (EST)
wrong = (aware.replace(hour=7, minute=30) + timedelta(days=1)).timestamp()
print(
    f"  aware + timedelta : {(wrong - now) / 3600} h, rings at",
    datetime.fromtimestamp(wrong).strftime("%H:%M"),
    "  <- an hour late",
)

day = datetime.fromtimestamp(now).date() + timedelta(days=1)
right = datetime(day.year, day.month, day.day, 7, 30).timestamp()  # local calendar
print(
    f"  local calendar    : {(right - now) / 3600} h, rings at",
    datetime.fromtimestamp(right).strftime("%H:%M"),
)

print(
    "monotonic clock:",
    time.get_clock_info("monotonic").implementation,
    "(stops during suspend on Linux, so the alarm polls time.time())",
)
