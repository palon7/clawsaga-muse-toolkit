#!/usr/bin/env python3
"""ClawSaga session budget: a local ledger that owns the daily play-time budget.

Python 3.12 standard library only. Every invocation prints exactly one JSON
object on stdout.

Exit codes:
    0  ok
    2  usage / configuration error, unreadable or invalid ledger, or an
       unexpected internal error (reason "internal_error")
    3  rejected by a budget rule (JSON has ok:false and a reason)

Callers must treat every non-zero exit code as "do not play".

State file: ~/.config/clawsaga-muse-toolkit/ledger.json by default, overridable
with --state or the CLAWSAGA_TOOLKIT_STATE environment variable. The directory
is created with mode 0700, the file is written atomically with mode 0600 and
every command holds an exclusive flock on a sibling ".lock" file.

Limitations (v1): the optional allowed window (window_start/window_end) must
lie within a single calendar day; windows crossing midnight are not supported.

This file is the entry point: CLI parsing, dispatch and the JSON/exit-code
contract. The logic lives in sibling modules in this directory:

    budget_common.py   constants and the UsageError / Rejected exceptions
    budget_ledger.py   ledger file: path, schema validation, lock, atomic write
    budget_time.py     time zone, clock and HH:MM / date parsing
    budget_queries.py  lookups, session timing and day totals over a ledger
    budget_config.py   init, show
    budget_shift.py    plan-shift, cancel-shift (and the runonce job body)
    budget_session.py  claim, status, finish, today
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

# The sibling modules must import when this file is run by absolute path from
# any cwd, or loaded by file path (tests). Do not leave __pycache__ folders in
# the installed skill.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
sys.dont_write_bytecode = True

from budget_common import (  # noqa: E402
    ALLOCATION_KINDS,
    DEFAULT_GRACE_MINUTES,
    EXIT_OK,
    EXIT_REJECTED,
    EXIT_USAGE,
    SESSION_KINDS,
    TESTING_ENV,
    Rejected,
    UsageError,
)
from budget_config import cmd_init, cmd_show  # noqa: E402
from budget_ledger import locked_ledger, resolve_state_path  # noqa: E402
from budget_session import cmd_claim, cmd_finish, cmd_status, cmd_today  # noqa: E402
from budget_shift import cmd_cancel_shift, cmd_plan_shift  # noqa: E402


def emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that reports usage errors as JSON (exit code 2)."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise UsageError(message)


def build_parser() -> JsonArgumentParser:
    # The cmd_* handlers are looked up in this module's namespace each time the
    # parser is built, so tests can patch e.g. budget.cmd_today.
    common = JsonArgumentParser(add_help=False)
    common.add_argument("--state", default=argparse.SUPPRESS, help="ledger path")
    common.add_argument("--now", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    p = JsonArgumentParser(prog="budget.py", description="ClawSaga session budget ledger", parents=[common])
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init", parents=[common])
    s.add_argument("--timezone", required=True)
    s.add_argument("--daily-minutes", type=int, required=True)
    s.add_argument("--cap-minutes", type=int, required=True)
    s.add_argument("--window-start")
    s.add_argument("--window-end")
    s.add_argument("--grace-minutes", type=int, default=DEFAULT_GRACE_MINUTES)
    s.add_argument("--force", action="store_true")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("show", parents=[common])
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("plan-shift", parents=[common])
    s.add_argument("--date", required=True)
    s.add_argument("--at", required=True)
    s.add_argument("--minutes", type=int, required=True)
    s.add_argument("--kind", choices=ALLOCATION_KINDS, default="shifted")
    s.add_argument("--reason")
    s.add_argument("--job-id")
    s.add_argument("--replace", action="store_true")
    s.set_defaults(func=cmd_plan_shift)

    s = sub.add_parser("cancel-shift", parents=[common])
    s.add_argument("--allocation", required=True)
    s.set_defaults(func=cmd_cancel_shift)

    s = sub.add_parser("claim", parents=[common])
    s.add_argument("--kind", choices=SESSION_KINDS, required=True)
    s.add_argument("--allocation")
    s.add_argument("--minutes", type=int)
    s.set_defaults(func=cmd_claim)

    s = sub.add_parser("status", parents=[common])
    s.add_argument("--session", required=True)
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("finish", parents=[common])
    s.add_argument("--session", required=True)
    s.add_argument("--note")
    s.set_defaults(func=cmd_finish)

    s = sub.add_parser("today", parents=[common])
    s.set_defaults(func=cmd_today)
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        if getattr(args, "now", None) is not None and os.environ.get(TESTING_ENV) != "1":
            raise UsageError("--now is a test-only option", "now_not_allowed")
        path = resolve_state_path(getattr(args, "state", None))
        with locked_ledger(path) as holder:
            result = args.func(args, holder)
        emit(result)
        return EXIT_OK
    except Rejected as exc:
        emit({"ok": False, "reason": exc.reason, "message": exc.message, **exc.extra})
        return EXIT_REJECTED
    except UsageError as exc:
        emit({"ok": False, "error": "usage", "reason": exc.reason, "message": exc.message})
        return EXIT_USAGE
    except OSError as exc:
        emit({"ok": False, "error": "config", "reason": "io_error", "message": type(exc).__name__})
        return EXIT_USAGE
    except Exception as exc:  # keep the one-JSON-object contract
        emit({"ok": False, "error": "internal", "reason": "internal_error", "message": type(exc).__name__})
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
