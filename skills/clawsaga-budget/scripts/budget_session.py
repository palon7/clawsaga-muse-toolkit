"""Commands claim, status, finish and today: the life cycle of a play session."""

from __future__ import annotations

import argparse
import datetime as dt
import math
from typing import Any
from zoneinfo import ZoneInfo

from budget_common import (
    ALLOCATION_KINDS,
    MIN_DAILY_CLAIM_MINUTES,
    STALE_MARGIN_MINUTES,
    WIND_DOWN_MINUTES,
    Rejected,
    UsageError,
)
from budget_queries import (
    alloc_bounds,
    day_totals,
    elapsed_minutes,
    find_allocation,
    find_session,
    is_running,
    ledger_clock,
    next_id,
    planned_on,
    session_view,
)
from budget_time import at_local, iso, minutes_until, parse_date, parse_hhmm, parse_iso


# --------------------------------------------------------------------------
# claim: how many minutes each kind of session may get
# --------------------------------------------------------------------------


def _reject_if_any_running(ledger: dict[str, Any], now: dt.datetime) -> None:
    # Check every session, not only today's: one started before midnight can
    # still be running. Stale sessions drop out on their own.
    for s in ledger["sessions"]:
        if is_running(s, now):
            raise Rejected("session_running", "another session is currently running", session_id=s["id"])


def _daily_allowance(
    ledger: dict[str, Any], cfg: dict[str, Any], today: dt.date, now: dt.datetime, totals: dict[str, Any]
) -> int:
    played = totals["played_minutes"]
    daily = cfg["daily_minutes"]
    cap = cfg["cap_minutes"]
    for a in planned_on(ledger, today):
        _, a_end = alloc_bounds(a)
        if a_end > now:
            raise Rejected(
                "deferred_to_allocation",
                "today's play was moved; the scheduled one-off run will play",
                allocation_id=a["id"],
                start_at=a["start_at"],
            )
    if played >= daily:
        raise Rejected("daily_done", "today's daily minutes are already played", today=totals)
    allowed = min(daily - played, cap - played)
    if allowed < MIN_DAILY_CLAIM_MINUTES:
        raise Rejected("too_little_left", "too little time left today", allowed_minutes=allowed, today=totals)
    return allowed


def _allocation_allowance(
    ledger: dict[str, Any],
    cfg: dict[str, Any],
    args: argparse.Namespace,
    tz: ZoneInfo,
    now: dt.datetime,
    totals: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    """Allowed minutes for a shifted/appointment claim, and the allocation it uses."""
    played = totals["played_minutes"]
    cap = cfg["cap_minutes"]
    alloc = find_allocation(ledger, args.allocation) if args.allocation else None
    if alloc is None or alloc["status"] != "planned":
        raise Rejected(
            "no_allocation",
            "no planned allocation with that id",
            allocation_id=args.allocation,
            status=alloc["status"] if alloc else None,
        )
    if alloc["kind"] != args.kind:
        raise Rejected("no_allocation", "allocation kind does not match --kind", allocation_kind=alloc["kind"])
    a_start, a_end = alloc_bounds(alloc)
    grace = dt.timedelta(minutes=cfg["grace_minutes"])
    if alloc["date"] != now.date().isoformat() or not (a_start - grace <= now <= a_end):
        raise Rejected(
            "outside_window",
            "not inside the allocation's window",
            allocation_id=alloc["id"],
            window_open_at=iso(a_start - grace),
            window_close_at=iso(a_end),
        )
    if cap - played <= 0:
        raise Rejected("cap_reached", "the daily cap is already used up", today=totals)
    # A late claim only gets the time left until the allocation ends (and
    # until the allowed window ends); an early claim inside grace keeps the
    # full allocation.
    limits = [alloc["minutes"], cap - played, minutes_until(a_end, now)]
    if cfg.get("window_start"):
        window_end = at_local(a_start.date(), parse_hhmm(cfg["window_end"], "window_end"), tz)
        limits.append(minutes_until(window_end, now))
    allowed = min(limits)
    if allowed < 1:
        raise Rejected(
            "too_little_left",
            "too little time left in the allocation or the allowed window",
            allowed_minutes=allowed,
            allocation_id=alloc["id"],
        )
    return allowed, alloc


def _extra_allowance(args: argparse.Namespace) -> int:
    if args.minutes is None or args.minutes <= 0:
        raise UsageError("--minutes > 0 is required for --kind extra", "invalid_minutes")
    return args.minutes


def cmd_claim(args: argparse.Namespace, holder: dict[str, Any]) -> dict[str, Any]:
    ledger = holder["ledger"]
    cfg, tz, now = ledger_clock(args, ledger)
    today = now.date()

    _reject_if_any_running(ledger, now)
    totals = day_totals(ledger, today, now)
    alloc = None
    if args.kind == "daily":
        allowed = _daily_allowance(ledger, cfg, today, now, totals)
    elif args.kind in ALLOCATION_KINDS:
        allowed, alloc = _allocation_allowance(ledger, cfg, args, tz, now, totals)
    else:  # extra
        allowed = _extra_allowance(args)

    session: dict[str, Any] = {
        "id": next_id(ledger, "session"),
        "date": today.isoformat(),
        "kind": args.kind,
        "started_at": iso(now),
        "ended_at": None,
        "allowed_minutes": int(allowed),
        "actual_minutes": None,
    }
    if alloc is not None:
        session["allocation_id"] = alloc["id"]
        alloc["status"] = "claimed"
        alloc["claimed_at"] = iso(now)
    ledger["sessions"].append(session)
    holder["dirty"] = True
    return {
        "ok": True,
        "command": "claim",
        "session_id": session["id"],
        "kind": args.kind,
        "allowed_minutes": session["allowed_minutes"],
        "planned_end_at": session_view(session)["planned_end_at"],
        "counts_toward_budget": args.kind != "extra",
        "today": day_totals(ledger, today, now),
    }


# --------------------------------------------------------------------------
# status, finish, today
# --------------------------------------------------------------------------


def _require_session(ledger: dict[str, Any], session_id: str) -> dict[str, Any]:
    s = find_session(ledger, session_id)
    if s is None:
        raise UsageError("session not found", "no_session")
    return s


def _phase(finished: bool, remaining: float) -> str:
    if finished or remaining <= 0:
        return "over"
    if remaining <= WIND_DOWN_MINUTES:
        return "wind_down"
    return "play"


def cmd_status(args: argparse.Namespace, holder: dict[str, Any]) -> dict[str, Any]:
    ledger = holder["ledger"]
    _, _, now = ledger_clock(args, ledger)
    s = _require_session(ledger, args.session)
    elapsed = elapsed_minutes(s, now)
    remaining = s["allowed_minutes"] - elapsed
    return {
        "ok": True,
        "command": "status",
        "session_id": s["id"],
        "kind": s["kind"],
        "finished": bool(s.get("ended_at")),
        "now": iso(now),
        "elapsed_minutes": round(elapsed, 1),
        "allowed_minutes": s["allowed_minutes"],
        "remaining_minutes": round(max(0.0, remaining), 1),
        "planned_end_at": session_view(s)["planned_end_at"],
        "phase": _phase(bool(s.get("ended_at")), remaining),
        "today": day_totals(ledger, parse_date(s["date"]), now),
    }


def cmd_finish(args: argparse.Namespace, holder: dict[str, Any]) -> dict[str, Any]:
    ledger = holder["ledger"]
    _, _, now = ledger_clock(args, ledger)
    s = _require_session(ledger, args.session)
    if s.get("ended_at"):
        raise Rejected("already_finished", "session is already finished", session_id=s["id"])
    wall = math.ceil(max(0.0, (now - parse_iso(s["started_at"])).total_seconds() / 60.0))
    # Running a little past the planned end (waiting for the last activity)
    # is legitimate and is counted. Past the stale point no worker can still
    # be alive, so the budget counts at most allowed + margin; the real
    # elapsed time is kept as wall_minutes.
    limit = int(s["allowed_minutes"]) + STALE_MARGIN_MINUTES
    actual = min(wall, limit)
    late = wall > limit
    s["ended_at"] = iso(now)
    s["actual_minutes"] = actual
    s["wall_minutes"] = wall
    if late:
        s["late_finish"] = True
    if args.note:
        s["note"] = args.note
    if s.get("allocation_id"):
        alloc = find_allocation(ledger, s["allocation_id"])
        if alloc is not None:
            alloc["status"] = "done"
    holder["dirty"] = True
    return {
        "ok": True,
        "command": "finish",
        "session_id": s["id"],
        "actual_minutes": actual,
        "wall_minutes": wall,
        "late_finish": late,
        "allowed_minutes": s["allowed_minutes"],
        "today": day_totals(ledger, parse_date(s["date"]), now),
    }


def cmd_today(args: argparse.Namespace, holder: dict[str, Any]) -> dict[str, Any]:
    ledger = holder["ledger"]
    _, _, now = ledger_clock(args, ledger)
    d = now.date().isoformat()
    sessions = []
    for s in ledger["sessions"]:
        if s["date"] == d:
            v = session_view(s)
            v["running"] = is_running(s, now)
            sessions.append(v)
    return {
        "ok": True,
        "command": "today",
        "now": iso(now),
        **day_totals(ledger, now.date(), now),
        "allocations": [a for a in ledger["allocations"] if a["date"] == d],
        "sessions": sessions,
    }
