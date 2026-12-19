"""Read-side helpers over a loaded ledger: lookups, session timing, day totals."""

from __future__ import annotations

import argparse
import datetime as dt
import math
from typing import Any
from zoneinfo import ZoneInfo

from budget_common import STALE_MARGIN_MINUTES, UsageError
from budget_time import iso, load_zone, parse_iso, resolve_now


def require_config(ledger: dict[str, Any]) -> dict[str, Any]:
    cfg = ledger.get("config")
    if not cfg:
        raise UsageError("ledger not initialized; run init first", "not_initialized")
    return cfg


def ledger_clock(args: argparse.Namespace, ledger: dict[str, Any]) -> tuple[dict[str, Any], ZoneInfo, dt.datetime]:
    """Config, its time zone and "now" in that zone: the start of most commands."""
    cfg = require_config(ledger)
    tz = load_zone(cfg["timezone"])
    now = resolve_now(args, tz)
    return cfg, tz, now


def next_id(ledger: dict[str, Any], kind: str) -> str:
    ledger["counters"][kind] += 1
    prefix = "alloc" if kind == "allocation" else "sess"
    return f"{prefix}-{ledger['counters'][kind]}"


def find_allocation(ledger: dict[str, Any], alloc_id: str | None) -> dict[str, Any] | None:
    for a in ledger["allocations"]:
        if a["id"] == alloc_id:
            return a
    return None


def find_session(ledger: dict[str, Any], session_id: str) -> dict[str, Any] | None:
    for s in ledger["sessions"]:
        if s["id"] == session_id:
            return s
    return None


def alloc_bounds(a: dict[str, Any]) -> tuple[dt.datetime, dt.datetime]:
    start = parse_iso(a["start_at"])
    return start, start + dt.timedelta(minutes=a["minutes"])


def planned_on(ledger: dict[str, Any], date: dt.date) -> list[dict[str, Any]]:
    d = date.isoformat()
    return [a for a in ledger["allocations"] if a["date"] == d and a["status"] == "planned"]


def elapsed_minutes(s: dict[str, Any], now: dt.datetime) -> float:
    start = parse_iso(s["started_at"])
    end = parse_iso(s["ended_at"]) if s.get("ended_at") else now
    return max(0.0, (end - start).total_seconds() / 60.0)


def is_running(s: dict[str, Any], now: dt.datetime) -> bool:
    if s.get("ended_at"):
        return False
    start = parse_iso(s["started_at"])
    stale_at = start + dt.timedelta(minutes=s["allowed_minutes"] + STALE_MARGIN_MINUTES)
    return now < stale_at


def counted_minutes(s: dict[str, Any], now: dt.datetime) -> int:
    if s.get("ended_at"):
        return int(s.get("actual_minutes") or 0)
    # Running (or stale, never finished): count elapsed time up to the allowance.
    return min(math.ceil(elapsed_minutes(s, now)), int(s["allowed_minutes"]))


def day_totals(ledger: dict[str, Any], date: dt.date, now: dt.datetime) -> dict[str, Any]:
    cfg = require_config(ledger)
    d = date.isoformat()
    played = 0
    extra = 0
    for s in ledger["sessions"]:
        if s["date"] != d:
            continue
        if s["kind"] == "extra":
            extra += counted_minutes(s, now)
        else:
            played += counted_minutes(s, now)
    return {
        "date": d,
        "played_minutes": played,
        "extra_minutes": extra,
        "daily_minutes": cfg["daily_minutes"],
        "cap_minutes": cfg["cap_minutes"],
        "remaining_daily_minutes": max(0, cfg["daily_minutes"] - played),
        "remaining_cap_minutes": max(0, cfg["cap_minutes"] - played),
    }


def session_view(s: dict[str, Any]) -> dict[str, Any]:
    """A copy of the session with its planned_end_at added."""
    out = dict(s)
    start = parse_iso(s["started_at"])
    out["planned_end_at"] = iso(start + dt.timedelta(minutes=s["allowed_minutes"]))
    return out
