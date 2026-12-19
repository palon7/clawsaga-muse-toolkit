"""Fetching unread DMs and board threads per character through a transport."""

from __future__ import annotations

from typing import Any

from detect_common import (
    BOARD_PATH,
    DM_PATH,
    MAX_PAGES,
    PAGE_LIMIT,
    DetectorError,
    RateLimited,
    Transport,
    TransientError,
    as_int,
    is_transient_code,
    retry_after_from,
    safe_code,
    safe_counterpart,
)


def envelope_data(envelope: Any) -> dict[str, Any]:
    """The envelope's data dict, or the matching exception for an error envelope."""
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


def fetch_character(transport: Transport, character_id: str) -> dict[str, Any]:
    """{"dm": [[counterpart, unread, last_at], ...], "board": [thread_number, ...]}, sorted."""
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
        n = as_int(c.get("unread_count"))
        cid = c.get("character_id")
        if n and n > 0 and isinstance(cid, str) and cid:
            dm.add((safe_counterpart(cid), n, str(c.get("last_message_at") or "")[:64]))
    board = set()
    for t in threads:
        num = as_int(t.get("thread_number"))
        if num is not None and t.get("unread", True) is not False:
            board.add(num)
    return {"dm": [list(x) for x in sorted(dm)], "board": sorted(board)}


def fetch_all(transport: Transport, config: dict[str, Any]) -> list[tuple[dict, dict]]:
    """(character config, fetch_character result) for every configured character."""
    return [(c, fetch_character(transport, c["character_id"])) for c in config["characters"]]
