"""Wake/silent decision: unread signatures, payloads, error throttling, run()."""

from __future__ import annotations

from typing import Any, Callable

from detect_common import (
    ERROR_REWAKE_SECS,
    MAX_REWAKES,
    REWAKE_SECS,
    UNCLASSIFIED_ESCALATE_AFTER,
    Clock,
    DetectorError,
    RateLimited,
    Transport,
    TransientError,
    stored_count,
)
from detect_fetch import fetch_all
from detect_files import atomic_write_json, load_state

Save = Callable[[], None]

# State keys that only describe failures; all are dropped after a good poll.
FAILURE_KEYS = ("backoff_until", "unclassified_failures", "last_error_wake_at", "last_error")
# State keys that describe the last woken-for unread set.
SIGNATURE_KEYS = ("signature", "last_wake_at", "rewake_count")


# --------------------------------------------------------------------------
# Signatures: a comparable summary of the unread set
# --------------------------------------------------------------------------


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


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------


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


def totals_payload(per_char: list[tuple[dict, dict]]) -> dict[str, Any]:
    return {"totals": build_payload(per_char, False)["totals"]}


def decision(kind: str, reason: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"decision": kind, "reason": reason, "payload": payload}


# --------------------------------------------------------------------------
# Failed polls
# --------------------------------------------------------------------------


def error_decision(kind: str, state: dict[str, Any], now: float, save: Save) -> dict[str, Any]:
    """Wake for a detector_error at most once per ERROR_REWAKE_SECS."""
    last = state.get("last_error_wake_at")
    if not isinstance(last, (int, float)) or now - last >= ERROR_REWAKE_SECS:
        state["last_error_wake_at"] = now
        state["last_error"] = kind
        save()
        return decision("wake", "detector_error", {"error": kind})
    return decision("silent", "detector_error_suppressed", {"error": kind})


def rate_limited_decision(exc: RateLimited, state: dict[str, Any], now: float, save: Save) -> dict[str, Any]:
    state["backoff_until"] = now + exc.retry_after
    save()
    return decision("silent", "rate_limited", {"retry_after_seconds": int(exc.retry_after)})


def transient_decision(exc: TransientError, state: dict[str, Any], now: float, save: Save) -> dict[str, Any]:
    """Silent, except that repeated unclassified failures escalate to an error."""
    if exc.unclassified:
        count = stored_count(state.get("unclassified_failures")) + 1
        state["unclassified_failures"] = count
        if count >= UNCLASSIFIED_ESCALATE_AFTER:
            return error_decision(exc.kind, state, now, save)
        save()
    return decision("silent", "transient_error", {"error": exc.kind})


# --------------------------------------------------------------------------
# Successful polls
# --------------------------------------------------------------------------


def forget_failures(state: dict[str, Any]) -> bool:
    """Drop backoff and error history after a good poll, so a later, different
    persistent error is reported right away. Returns True if state changed."""
    dirty = False
    for key in FAILURE_KEYS:
        if key in state:
            state.pop(key)
            dirty = True
    return dirty


def _rewake_due(per_char: list[tuple[dict, dict]], state: dict[str, Any], now: float) -> bool:
    has_board = any(found["board"] for _, found in per_char)
    last_wake = state.get("last_wake_at")
    due = not isinstance(last_wake, (int, float)) or now - last_wake >= REWAKE_SECS
    return has_board and stored_count(state.get("rewake_count")) < MAX_REWAKES and due


def unread_decision(
    per_char: list[tuple[dict, dict]], state: dict[str, Any], now: float, save: Save, dirty: bool
) -> dict[str, Any]:
    """Compare the fetched unread set with the stored signature and decide."""
    signature = build_signature(per_char)
    stored = state.get("signature")

    if not signature:
        if stored:
            for key in SIGNATURE_KEYS:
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
        return decision("silent", "reduced", totals_payload(per_char))

    if _rewake_due(per_char, state, now):
        state["last_wake_at"] = now
        state["rewake_count"] = stored_count(state.get("rewake_count")) + 1
        save()
        return decision("wake", "unread_persisting", build_payload(per_char, True))

    if dirty:
        save()
    return decision("silent", "unchanged", totals_payload(per_char))


# --------------------------------------------------------------------------
# One poll
# --------------------------------------------------------------------------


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
        per_char = fetch_all(transport, config)
    except RateLimited as exc:
        return rate_limited_decision(exc, state, now, save)
    except TransientError as exc:
        return transient_decision(exc, state, now, save)
    except DetectorError as exc:
        return error_decision(exc.kind, state, now, save)

    dirty = forget_failures(state)
    return unread_decision(per_char, state, now, save, dirty)
