#!/usr/bin/env python3
"""ClawSaga inbox detector for a Muse polling hook.

Checks, per configured character, for unread direct messages and for
participated Community Board threads with unread replies. Read-only: it marks
nothing read. Prints exactly one JSON line:

    {"decision": "wake"|"silent", "reason": "...", "payload": {...}}

and exits 0, including for handled errors (silent, or a detector_error wake at
most once per 24 hours). Network failures, timeouts and server-side 5xx stay
silent; an unidentified CLI failure becomes a detector_error only after 3 in a
row. The payload never contains tokens, message text, thread titles or display
names: only counts, the human's own character ids and labels, DM counterpart
character ids (validated, otherwise replaced by a hash) with unread counts,
and unread board thread numbers.

Wakes with new_unread only when something was added (new counterpart or
thread, higher unread count, new last message time); a shrinking unread set
just updates the stored signature. An unchanged set re-wakes after 6 hours
only while board threads are unread, at most MAX_REWAKES times.

Python 3.12 standard library only. Tests inject a fake transport
(callable(path, body) -> envelope dict) and a fake clock (callable -> epoch
seconds) through run(); they never touch the network or credentials.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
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


def safe_code(value: Any, fallback: str) -> str:
    text = str(value) if value is not None else ""
    return text if SAFE_CODE_RE.match(text) else fallback


def safe_counterpart(value: str) -> str:
    """Server-supplied id, passed on only if it looks like a plain id."""
    if SAFE_CODE_RE.match(value) and not value.startswith("-"):
        return value
    return "hash-" + hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16]


def is_transient_code(code: str, status: Any = None) -> bool:
    status_int = _int(status)
    if status_int is not None and 500 <= status_int <= 599:
        return True
    code = code.lower()
    if re.search(r"(^|[^0-9])5\d\d([^0-9]|$)", code):
        return True
    return any(hint in code for hint in TRANSIENT_CODE_HINTS)


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------


def atomic_write_json(path: str, data: Any, mode: int = 0o600) -> None:
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        os.fchmod(fd, mode)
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


def load_state(path: str) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_config(path: str) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        raise DetectorError("config_missing")
    except (OSError, ValueError):
        raise DetectorError("config_invalid")
    if not isinstance(raw, dict):
        raise DetectorError("config_invalid")
    characters = raw.get("characters")
    if not isinstance(characters, list):
        raise DetectorError("config_invalid")
    chars = []
    for c in characters:
        if not isinstance(c, dict):
            raise DetectorError("config_invalid")
        cid = c.get("character_id")
        # Plain ids only; in particular never one starting with "-", which the
        # CLI would parse as an option.
        if not isinstance(cid, str) or not CHARACTER_ID_RE.match(cid):
            raise DetectorError("config_invalid")
        chars.append({"character_id": cid, "label": str(c.get("label") or "")})
    if not chars:
        raise DetectorError("config_invalid")
    cli_path = raw.get("cli_path")
    if cli_path is None:
        cli_path = DEFAULT_CLI
    if not isinstance(cli_path, str) or not cli_path:
        raise DetectorError("config_invalid")
    return {
        "characters": chars,
        "cli_path": cli_path,
    }


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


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



# --------------------------------------------------------------------------
# CLI transport
# --------------------------------------------------------------------------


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
        if not isinstance(obj, dict):
            raise DetectorError("cli_bad_output")
        if "ok" in obj:
            return obj
        return {"ok": True, "data": obj}


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------


def envelope_data(envelope: Any) -> dict[str, Any]:
    if not isinstance(envelope, dict):
        raise TransientError("bad_response")
    if envelope.get("ok") is False:
        err = envelope.get("error")
        if isinstance(err, dict) and err.get("retry_after_seconds") is not None:
            raise RateLimited(retry_after_from(envelope))
        code = err.get("code") if isinstance(err, dict) else None
        status = err.get("status") if isinstance(err, dict) else None
        if is_transient_code(str(code or ""), status):
            raise TransientError("api_transient")
        raise DetectorError("api_error:" + safe_code(code, "unknown"))
    data = envelope.get("data")
    return data if isinstance(data, dict) else {}


def paginate(transport: Transport, path: str, base: dict, container_key: str, list_key: str) -> list[dict]:
    items: list[dict] = []
    before = None
    for _ in range(MAX_PAGES):
        body = dict(base)
        if before is not None:
            body["before"] = before
        container = envelope_data(transport(path, body)).get(container_key) or {}
        page = container.get(list_key) if isinstance(container, dict) else None
        items.extend(x for x in (page or []) if isinstance(x, dict))
        before = container.get("next_cursor") if isinstance(container, dict) else None
        if before is None:
            break
    return items


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def fetch_character(transport: Transport, character_id: str) -> dict[str, Any]:
    conversations = paginate(
        transport,
        DM_PATH,
        {"character_id": character_id, "limit": PAGE_LIMIT},
        "direct_conversations",
        "conversations",
    )
    threads = paginate(
        transport,
        BOARD_PATH,
        {"character_id": character_id, "unread_only": True, "limit": PAGE_LIMIT},
        "board_threads",
        "threads",
    )
    dm = set()
    for c in conversations:
        n = _int(c.get("unread_count"))
        cid = c.get("character_id")
        if n and n > 0 and isinstance(cid, str) and cid:
            dm.add((safe_counterpart(cid), n, str(c.get("last_message_at") or "")[:64]))
    board = set()
    for t in threads:
        num = _int(t.get("thread_number"))
        if num is not None and t.get("unread", True) is not False:
            board.add(num)
    return {"dm": [list(x) for x in sorted(dm)], "board": sorted(board)}


def build_signature(per_char: list[tuple[dict, dict]]) -> list:
    sig = []
    for char, found in per_char:
        if found["dm"] or found["board"]:
            sig.append([char["character_id"], found["dm"], found["board"]])
    return sig


def signature_items(signature: Any) -> tuple[dict, set] | None:
    """Flatten a signature into ({(char, counterpart): (count, last_at)}, {(char, thread)}).

    Returns None for a missing or malformed signature.
    """
    if not isinstance(signature, list):
        return None
    dms: dict = {}
    board: set = set()
    try:
        for char_id, dm, threads in signature:
            for counterpart, count, last_at in dm:
                dms[(str(char_id), str(counterpart))] = (int(count), str(last_at))
            for num in threads:
                board.add((str(char_id), int(num)))
    except (TypeError, ValueError):
        return None
    return dms, board


def has_new_items(signature: list, stored: Any) -> bool:
    """True if signature has anything stored lacks: a new counterpart or
    thread, a higher unread count, or a different last message time. Fewer
    items alone is not new."""
    old = signature_items(stored)
    if old is None:
        return True
    old_dms, old_board = old
    new_dms, new_board = signature_items(signature) or ({}, set())
    if new_board - old_board:
        return True
    for key, (count, last_at) in new_dms.items():
        prev = old_dms.get(key)
        if prev is None or count > prev[0] or last_at != prev[1]:
            return True
    return False


def build_payload(per_char: list[tuple[dict, dict]], rewake: bool) -> dict[str, Any]:
    chars = []
    totals = {"dm_unread_conversations": 0, "dm_unread_messages": 0, "board_unread_threads": 0}
    for char, found in per_char:
        if not (found["dm"] or found["board"]):
            continue
        dm = [{"counterpart_id": cid, "unread_count": n} for cid, n, _ in found["dm"]]
        entry = {
            "character_id": char["character_id"],
            "label": char["label"],
            "dm_unread_conversations": len(dm),
            "dm_unread_messages": sum(d["unread_count"] for d in dm),
            "dm": dm,
            "board_unread_threads": list(found["board"]),
        }
        totals["dm_unread_conversations"] += entry["dm_unread_conversations"]
        totals["dm_unread_messages"] += entry["dm_unread_messages"]
        totals["board_unread_threads"] += len(found["board"])
        chars.append(entry)
    return {"characters": chars, "totals": totals, "rewake": rewake}


def decision(kind: str, reason: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"decision": kind, "reason": reason, "payload": payload}


def error_decision(kind: str, state: dict[str, Any], now: float, save: Callable[[], None]) -> dict[str, Any]:
    last = state.get("last_error_wake_at")
    if not isinstance(last, (int, float)) or now - last >= ERROR_REWAKE_SECS:
        state["last_error_wake_at"] = now
        state["last_error"] = kind
        save()
        return decision("wake", "detector_error", {"error": kind})
    return decision("silent", "detector_error_suppressed", {"error": kind})


def run(
    config: dict[str, Any] | None,
    state_path: str,
    transport: Transport | None,
    clock: Clock,
    dry_run: bool,
    config_error: DetectorError | None = None,
) -> dict[str, Any]:
    now = clock()
    state = load_state(state_path)

    def save() -> None:
        if not dry_run:
            atomic_write_json(state_path, state, 0o600)

    if config_error is not None or config is None or transport is None:
        return error_decision((config_error or DetectorError("config_invalid")).kind, state, now, save)

    backoff = state.get("backoff_until")
    if isinstance(backoff, (int, float)) and backoff > now:
        return decision("silent", "rate_limited_backoff", {"backoff_remaining_seconds": int(backoff - now)})

    try:
        per_char = [(c, fetch_character(transport, c["character_id"])) for c in config["characters"]]
    except RateLimited as exc:
        state["backoff_until"] = now + exc.retry_after
        save()
        return decision("silent", "rate_limited", {"retry_after_seconds": int(exc.retry_after)})
    except TransientError as exc:
        if exc.unclassified:
            count = state.get("unclassified_failures")
            count = (count if isinstance(count, int) and not isinstance(count, bool) else 0) + 1
            state["unclassified_failures"] = count
            if count >= UNCLASSIFIED_ESCALATE_AFTER:
                return error_decision(exc.kind, state, now, save)
            save()
        return decision("silent", "transient_error", {"error": exc.kind})
    except DetectorError as exc:
        return error_decision(exc.kind, state, now, save)

    # Success: forget backoff and error history, so a later, different
    # persistent error is reported right away.
    dirty = False
    for key in ("backoff_until", "unclassified_failures", "last_error_wake_at", "last_error"):
        if key in state:
            state.pop(key)
            dirty = True
    signature = build_signature(per_char)
    stored = state.get("signature")

    if not signature:
        if stored:
            for key in ("signature", "last_wake_at", "rewake_count"):
                state.pop(key, None)
            save()
            return decision("silent", "cleared", build_payload(per_char, False))
        if dirty:
            save()
        return decision("silent", "no_unread", build_payload(per_char, False))

    if has_new_items(signature, stored):
        state["signature"] = signature
        state["last_wake_at"] = now
        state["rewake_count"] = 0
        save()
        return decision("wake", "new_unread", build_payload(per_char, False))

    if signature != stored:
        # Only fewer unread items (some were read): nothing new to answer.
        state["signature"] = signature
        save()
        return decision("silent", "reduced", {"totals": build_payload(per_char, False)["totals"]})

    rewakes = state.get("rewake_count")
    rewakes = rewakes if isinstance(rewakes, int) and not isinstance(rewakes, bool) else 0
    has_board = any(found["board"] for _, found in per_char)
    last_wake = state.get("last_wake_at")
    due = not isinstance(last_wake, (int, float)) or now - last_wake >= REWAKE_SECS
    if has_board and rewakes < MAX_REWAKES and due:
        state["last_wake_at"] = now
        state["rewake_count"] = rewakes + 1
        save()
        return decision("wake", "unread_persisting", build_payload(per_char, True))

    if dirty:
        save()
    return decision("silent", "unchanged", {"totals": build_payload(per_char, False)["totals"]})


def make_transport(config: dict[str, Any]) -> Transport:
    return CliTransport(config["cli_path"])


def main(argv: list[str] | None = None, transport: Transport | None = None, clock: Clock = time.time) -> int:
    parser = argparse.ArgumentParser(prog="detect.py", description="ClawSaga inbox detector")
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--state", default=DEFAULT_STATE)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    config_path = os.path.expanduser(args.config)
    state_path = os.path.abspath(os.path.expanduser(args.state))
    try:
        try:
            config = load_config(config_path)
        except DetectorError as exc:
            result = run(None, state_path, None, clock, args.dry_run, config_error=exc)
        else:
            if transport is None:
                transport = make_transport(config)
            result = run(config, state_path, transport, clock, args.dry_run)
    except Exception as exc:  # never crash the hook with a traceback
        result = decision("silent", "internal_error", {"error": "internal_error", "type": type(exc).__name__})
    sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
