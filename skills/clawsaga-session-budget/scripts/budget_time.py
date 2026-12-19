"""Time zone, clock and HH:MM / date parsing helpers."""

from __future__ import annotations

import argparse
import datetime as dt
import math
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from budget_common import HHMM_RE, UsageError


def load_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise UsageError(f"unknown timezone: {name}", "invalid_timezone")


def parse_hhmm(value: str, flag: str) -> dt.time:
    m = HHMM_RE.match(value or "")
    if not m:
        raise UsageError(f"{flag} must be HH:MM (24h)", "invalid_time")
    return dt.time(int(m.group(1)), int(m.group(2)))


def parse_date(value: str) -> dt.date:
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise UsageError("--date must be YYYY-MM-DD", "invalid_date")


def parse_iso(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value)


def iso(t: dt.datetime) -> str:
    return t.isoformat(timespec="seconds")


def resolve_now(args: argparse.Namespace, tz: ZoneInfo) -> dt.datetime:
    """The current time in tz, or the test-only --now override."""
    raw = getattr(args, "now", None)
    if raw:
        try:
            t = dt.datetime.fromisoformat(raw)
        except ValueError:
            raise UsageError("--now must be ISO 8601", "invalid_now")
        if t.tzinfo is None:
            t = t.replace(tzinfo=tz)
        return t.astimezone(tz)
    return dt.datetime.now(tz)


def at_local(date: dt.date, time: dt.time, tz: ZoneInfo) -> dt.datetime:
    return dt.datetime.combine(date, time, tzinfo=tz)


def minutes_until(end: dt.datetime, now: dt.datetime) -> int:
    return max(0, math.floor((end - now).total_seconds() / 60.0))
