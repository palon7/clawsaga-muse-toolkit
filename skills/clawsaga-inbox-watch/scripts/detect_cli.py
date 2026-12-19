"""Transport that runs the official clawsaga CLI and classifies its failures."""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import time
from typing import Any, Callable

from detect_common import (
    BOARD_PATH,
    CLI_TIMEOUT_SECS,
    DM_PATH,
    MIN_CALL_SECS,
    PAGE_LIMIT,
    RUN_DEADLINE_SECS,
    DetectorError,
    RateLimited,
    Transport,
    TransientError,
    is_transient_code,
    retry_after_from,
)


def parse_cli_output(stdout: str) -> Any:
    """Parse the CLI's JSON: the whole stdout first (pretty-printed output),
    then the last non-empty line (log lines before a one-line JSON)."""
    with contextlib.suppress(ValueError):
        return json.loads(stdout)
    for line in reversed(stdout.splitlines()):
        if line.strip():
            with contextlib.suppress(ValueError):
                return json.loads(line)
            break
    return None


def _raise_for_failed_call(obj: Any) -> None:
    """Map the JSON of a non-zero CLI exit to the matching exception."""
    err = obj.get("error") if isinstance(obj, dict) else None
    if isinstance(err, dict):
        if err.get("retry_after_seconds") is not None:
            raise RateLimited(retry_after_from(obj))
        code = str(err.get("code") or "").lower()
        if "auth" in code or "token" in code:
            raise DetectorError("unauthorized")
        if is_transient_code(code, err.get("status")):
            raise TransientError("cli_transient")
    raise TransientError("cli_failed", unclassified=True)


class CliTransport:
    """Runs the official CLI so it stays the only credential reader."""

    def __init__(
        self,
        cli_path: str,
        runner: Callable[..., Any] = subprocess.run,
        monotonic: Callable[[], float] = time.monotonic,
        deadline_secs: float = RUN_DEADLINE_SECS,
    ) -> None:
        self.cli = os.path.expanduser(cli_path)
        self.runner = runner
        self.monotonic = monotonic
        self.deadline = monotonic() + deadline_secs

    def call_timeout(self) -> float:
        remaining = self.deadline - self.monotonic()
        if remaining < MIN_CALL_SECS:
            raise TransientError("deadline")
        return min(float(CLI_TIMEOUT_SECS), remaining)

    def argv(self, path: str, body: dict) -> list[str]:
        cid = body["character_id"]
        limit = str(body.get("limit", PAGE_LIMIT))
        if path == DM_PATH:
            argv = [self.cli, "dm-conversations", "-c", cid, "--limit", limit]
            if body.get("before") is not None:
                argv += ["--before", str(body["before"])]
        elif path == BOARD_PATH:
            argv = [self.cli, "board", "-c", cid, "--unread-only", "--limit", limit]
            if body.get("before") is not None:
                argv += ["--before-thread", str(body["before"])]
        else:
            raise DetectorError("unsupported_operation")
        return argv

    def __call__(self, path: str, body: dict) -> dict:
        argv = self.argv(path, body)
        timeout = self.call_timeout()
        try:
            proc = self.runner(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            raise DetectorError("cli_missing")
        except subprocess.TimeoutExpired:
            raise TransientError("cli_timeout")
        obj = parse_cli_output(proc.stdout or "")
        if proc.returncode != 0:
            _raise_for_failed_call(obj)
        if not isinstance(obj, dict):
            raise DetectorError("cli_bad_output")
        if "ok" in obj:
            return obj
        return {"ok": True, "data": obj}


def make_transport(config: dict[str, Any]) -> Transport:
    return CliTransport(config["cli_path"])
