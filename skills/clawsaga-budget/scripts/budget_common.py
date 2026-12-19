"""Constants and error types shared by the budget.py modules."""

from __future__ import annotations

import re
from typing import Any

DEFAULT_STATE = "~/.config/clawsaga-muse-toolkit/ledger.json"
STATE_ENV = "CLAWSAGA_TOOLKIT_STATE"
# --now (a clock override) is accepted only when this is set to "1". It is a
# test hook, hidden from --help, so a rejected agent is not tempted to re-claim
# with a back-dated start time.
TESTING_ENV = "CLAWSAGA_TOOLKIT_TESTING"

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REJECTED = 3

WIND_DOWN_MINUTES = 10
MIN_DAILY_CLAIM_MINUTES = 10
TIMEOUT_MARGIN_SECS = 1800
# A session that was never finished (worker crashed or hit its timeout) stops
# counting as "running" once its planned end plus this margin has passed. The
# margin matches the cron timeout margin, after which no worker can still be
# alive.
STALE_MARGIN_MINUTES = TIMEOUT_MARGIN_SECS // 60
DEFAULT_GRACE_MINUTES = 30

ALLOCATION_KINDS = ("shifted", "appointment")
SESSION_KINDS = ("daily", "shifted", "appointment", "extra")

HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
JOB_ID_RE = re.compile(r"^clawsaga-shift-\d{8}-\d{4}$")
CONFIG_KEYS = ("timezone", "daily_minutes", "cap_minutes", "window_start", "window_end", "grace_minutes")


class UsageError(Exception):
    """Usage or configuration problem; reported with exit code 2."""

    def __init__(self, message: str, reason: str = "usage_error") -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason


class Rejected(Exception):
    """A budget rule said no; reported with exit code 3 plus extra fields."""

    def __init__(self, reason: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.extra = extra
