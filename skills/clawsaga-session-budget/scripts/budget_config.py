"""Commands init and show: set up and inspect the budget configuration."""

from __future__ import annotations

import argparse
from typing import Any

from budget_common import UsageError
from budget_queries import day_totals, ledger_clock
from budget_time import iso, load_zone, parse_hhmm


def _validate_init_args(args: argparse.Namespace) -> None:
    load_zone(args.timezone)
    if args.daily_minutes <= 0:
        raise UsageError("--daily-minutes must be > 0", "invalid_minutes")
    if args.cap_minutes < args.daily_minutes:
        raise UsageError("--cap-minutes must be >= --daily-minutes", "invalid_cap")
    if args.grace_minutes < 0:
        raise UsageError("--grace-minutes must be >= 0", "invalid_grace")
    if (args.window_start is None) != (args.window_end is None):
        raise UsageError("--window-start and --window-end must be given together", "invalid_window")
    if args.window_start is not None:
        ws = parse_hhmm(args.window_start, "--window-start")
        we = parse_hhmm(args.window_end, "--window-end")
        if ws >= we:
            raise UsageError(
                "allowed window must start and end on the same day (v1 limitation)",
                "invalid_window",
            )


def cmd_init(args: argparse.Namespace, holder: dict[str, Any]) -> dict[str, Any]:
    ledger = holder["ledger"]
    if ledger.get("config") and not args.force:
        raise UsageError("config already exists; pass --force to replace it", "config_exists")
    _validate_init_args(args)
    cfg = {
        "timezone": args.timezone,
        "daily_minutes": args.daily_minutes,
        "cap_minutes": args.cap_minutes,
        "window_start": args.window_start,
        "window_end": args.window_end,
        "grace_minutes": args.grace_minutes,
    }
    replaced = bool(ledger.get("config"))
    ledger["config"] = cfg
    holder["dirty"] = True
    return {"ok": True, "command": "init", "config": cfg, "replaced": replaced}


def cmd_show(args: argparse.Namespace, holder: dict[str, Any]) -> dict[str, Any]:
    ledger = holder["ledger"]
    cfg, _, now = ledger_clock(args, ledger)
    return {
        "ok": True,
        "command": "show",
        "now": iso(now),
        "config": cfg,
        "today": day_totals(ledger, now.date(), now),
        "planned_allocations": [a for a in ledger["allocations"] if a["status"] == "planned"],
    }
