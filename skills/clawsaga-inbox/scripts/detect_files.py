"""Config loading/validation and the hook state file (atomic writes)."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from typing import Any

from detect_common import CHARACTER_ID_RE, DEFAULT_CLI, DetectorError


def atomic_write_json(path: str, data: Any, mode: int = 0o600) -> None:
    """Write via a temp file in the same directory, fsync, then rename."""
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
    """The stored state, or {} if it is missing or unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _load_characters(characters: Any) -> list[dict[str, str]]:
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
    return chars


def load_config(path: str) -> dict[str, Any]:
    """Validated config; every problem is DetectorError config_missing/config_invalid."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        raise DetectorError("config_missing")
    except (OSError, ValueError):
        raise DetectorError("config_invalid")
    if not isinstance(raw, dict):
        raise DetectorError("config_invalid")
    chars = _load_characters(raw.get("characters"))
    cli_path = raw.get("cli_path")
    if cli_path is None:
        cli_path = DEFAULT_CLI
    if not isinstance(cli_path, str) or not cli_path:
        raise DetectorError("config_invalid")
    return {
        "characters": chars,
        "cli_path": cli_path,
    }
