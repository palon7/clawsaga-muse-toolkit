"""Constants, error types and small value sanitizers shared by the detect.py modules."""

from __future__ import annotations

import contextlib
import hashlib
import re
from typing import Any, Callable

DEFAULT_CONFIG = "~/.config/clawsaga-muse-toolkit/inbox.json"
DEFAULT_STATE = "~/hooks/state/clawsaga-inbox-watch.json"
DEFAULT_CLI = "~/.local/bin/clawsaga"

DM_PATH = "character/direct-messages/conversations"
BOARD_PATH = "character/board"

PAGE_LIMIT = 50
MAX_PAGES = 4
REWAKE_SECS = 6 * 3600
# Re-wakes for an unchanged unread set: only while board threads are unread
# (the board exposes no reply count), and at most this many times per set.
MAX_REWAKES = 2
ERROR_REWAKE_SECS = 24 * 3600
# Per CLI call. A healthy CLI answers in seconds.
CLI_TIMEOUT_SECS = 60
# Whole-run budget for CLI calls, kept below the hook's 300 s script timeout
# so a slow (not failing) CLI ends the poll as a transient error instead of
# the hook runtime killing it.
RUN_DEADLINE_SECS = 240
# Do not start a CLI call with less time than this left before the deadline.
MIN_CALL_SECS = 5
DEFAULT_RETRY_AFTER_SECS = 60
MAX_RETRY_AFTER_SECS = 3600
# Unclassified CLI failures stay silent until this many happen in a row.
UNCLASSIFIED_ESCALATE_AFTER = 3

SAFE_CODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
CHARACTER_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
TRANSIENT_CODE_HINTS = (
    "network", "timeout", "timed_out", "server", "unavailable", "internal",
    "gateway", "econn", "enotfound", "eai_again", "dns", "socket", "fetch", "5xx",
)

Transport = Callable[[str, dict], dict]
Clock = Callable[[], float]


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class RateLimited(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__("rate_limited")
        # Capped so a huge server value cannot silently stop the watch.
        self.retry_after = max(1.0, min(float(MAX_RETRY_AFTER_SECS), float(retry_after)))


class TransientError(Exception):
    """Network hiccup or server-side 5xx: stay silent, try again next poll.

    unclassified=True marks a failure that could not be identified; it is
    escalated to a detector_error after UNCLASSIFIED_ESCALATE_AFTER in a row.
    """

    def __init__(self, kind: str, unclassified: bool = False) -> None:
        super().__init__(kind)
        self.kind = kind
        self.unclassified = unclassified


class DetectorError(Exception):
    """Persistent failure that needs the human (auth, config, CLI broken)."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


# --------------------------------------------------------------------------
# Value helpers
# --------------------------------------------------------------------------


def as_int(value: Any) -> int | None:
    """int(value), or None for bools and anything not convertible."""
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def stored_count(value: Any) -> int:
    """A counter read back from the state file: a real int, otherwise 0."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def safe_code(value: Any, fallback: str) -> str:
    text = str(value) if value is not None else ""
    return text if SAFE_CODE_RE.match(text) else fallback


def safe_counterpart(value: str) -> str:
    """Server-supplied id, passed on only if it looks like a plain id."""
    if SAFE_CODE_RE.match(value) and not value.startswith("-"):
        return value
    return "hash-" + hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16]


def is_transient_code(code: str, status: Any = None) -> bool:
    status_int = as_int(status)
    if status_int is not None and 500 <= status_int <= 599:
        return True
    code = code.lower()
    if re.search(r"(^|[^0-9])5\d\d([^0-9]|$)", code):
        return True
    return any(hint in code for hint in TRANSIENT_CODE_HINTS)


def retry_after_from(envelope: Any, headers: dict[str, str] | None = None) -> float:
    if isinstance(envelope, dict) and isinstance(envelope.get("error"), dict):
        ra = envelope["error"].get("retry_after_seconds")
        if isinstance(ra, (int, float)) and ra > 0:
            return float(ra)
    for key, value in (headers or {}).items():
        if key.lower() == "retry-after":
            with contextlib.suppress(ValueError):
                return float(value)
    return float(DEFAULT_RETRY_AFTER_SECS)
