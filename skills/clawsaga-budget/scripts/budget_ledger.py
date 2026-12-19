"""Ledger storage: path resolution, schema validation, locking, atomic writes."""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
import tempfile
from typing import Any, Iterator

from budget_common import CONFIG_KEYS, DEFAULT_STATE, HHMM_RE, STATE_ENV, UsageError


def empty_ledger() -> dict[str, Any]:
    return {
        "version": 1,
        "config": None,
        "allocations": [],
        "sessions": [],
        "counters": {"allocation": 0, "session": 0},
    }


def resolve_state_path(cli_value: str | None) -> str:
    raw = cli_value or os.environ.get(STATE_ENV) or DEFAULT_STATE
    return os.path.abspath(os.path.expanduser(raw))


def read_ledger(path: str) -> dict[str, Any]:
    """Load and validate the ledger; a missing file is an empty ledger."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return empty_ledger()
    except (OSError, ValueError) as exc:
        raise UsageError(f"cannot read ledger: {type(exc).__name__}", "ledger_unreadable")
    if not isinstance(data, dict):
        raise UsageError("ledger is not a JSON object", "ledger_unreadable")
    base = empty_ledger()
    base.update(data)
    if base.get("counters") is None:
        base["counters"] = {}
    if isinstance(base["counters"], dict):
        base["counters"].setdefault("allocation", 0)
        base["counters"].setdefault("session", 0)
    problem = ledger_problem(base)
    if problem:
        raise UsageError(f"ledger is invalid: {problem}", "ledger_invalid")
    return base


# --------------------------------------------------------------------------
# Schema validation
# --------------------------------------------------------------------------


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_iso(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return dt.datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _is_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        dt.date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _config_problem(cfg: Any) -> str | None:
    if not isinstance(cfg, dict) or any(k not in cfg for k in CONFIG_KEYS):
        return "config"
    if not isinstance(cfg["timezone"], str):
        return "config.timezone"
    for k in ("daily_minutes", "cap_minutes", "grace_minutes"):
        if not _is_int(cfg[k]):
            return f"config.{k}"
    for k in ("window_start", "window_end"):
        if cfg[k] is not None and not (isinstance(cfg[k], str) and HHMM_RE.match(cfg[k])):
            return f"config.{k}"
    if (cfg["window_start"] is None) != (cfg["window_end"] is None):
        return "config.window"
    return None


def _valid_allocation(a: Any) -> bool:
    return (
        isinstance(a, dict)
        and isinstance(a.get("id"), str)
        and _is_date(a.get("date"))
        and isinstance(a.get("status"), str)
        and isinstance(a.get("kind"), str)
        and _is_iso(a.get("start_at"))
        and _is_int(a.get("minutes"))
    )


def _valid_session(s: Any) -> bool:
    return (
        isinstance(s, dict)
        and isinstance(s.get("id"), str)
        and _is_date(s.get("date"))
        and isinstance(s.get("kind"), str)
        and _is_iso(s.get("started_at"))
        and _is_int(s.get("allowed_minutes"))
        and (s.get("ended_at") is None or _is_iso(s.get("ended_at")))
        and (s.get("actual_minutes") is None or _is_int(s.get("actual_minutes")))
    )


def ledger_problem(ledger: dict[str, Any]) -> str | None:
    """Return a short name for the first schema problem, or None if valid."""
    counters = ledger.get("counters")
    if not isinstance(counters, dict) or not all(_is_int(counters.get(k)) for k in ("allocation", "session")):
        return "counters"
    cfg = ledger.get("config")
    if cfg is not None:
        problem = _config_problem(cfg)
        if problem:
            return problem
    allocations = ledger.get("allocations")
    if not isinstance(allocations, list):
        return "allocations"
    if not all(_valid_allocation(a) for a in allocations):
        return "allocations[]"
    sessions = ledger.get("sessions")
    if not isinstance(sessions, list):
        return "sessions"
    if not all(_valid_session(s) for s in sessions):
        return "sessions[]"
    return None


# --------------------------------------------------------------------------
# Writing and locking
# --------------------------------------------------------------------------


def atomic_write_json(path: str, data: Any) -> None:
    """Write via a 0600 temp file in the same directory, fsync, then rename."""
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".ledger-", suffix=".tmp", dir=directory)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def locked_ledger(path: str) -> Iterator[dict[str, Any]]:
    """Yield a holder {"ledger": ..., "dirty": False}; writes back if dirty."""
    directory = os.path.dirname(path)
    if not os.path.isdir(directory):
        os.makedirs(directory, mode=0o700, exist_ok=True)
        os.chmod(directory, 0o700)
    lock_fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        holder = {"ledger": read_ledger(path), "dirty": False}
        yield holder
        if holder["dirty"]:
            atomic_write_json(path, holder["ledger"])
    finally:
        os.close(lock_fd)
