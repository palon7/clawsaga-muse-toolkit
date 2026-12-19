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

This file is the entry point (argument parsing and the one-JSON-line output).
The logic lives in sibling modules in this directory:

    detect_common.py  constants, error types, id/code sanitizers
    detect_files.py   config validation, state file, atomic writes
    detect_cli.py     CliTransport: runs the clawsaga CLI, classifies failures
    detect_fetch.py   pagination and per-character unread fetch
    detect_decide.py  signatures, payloads, error throttling, run()
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

# The sibling modules must import when this file is run by absolute path from
# any cwd (the hook does), or loaded by file path (tests). Do not leave
# __pycache__ folders in the installed skill.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
sys.dont_write_bytecode = True

# Re-exported so callers and tests can keep using detect.<name>.
from detect_cli import CliTransport, make_transport, parse_cli_output  # noqa: E402,F401
from detect_common import (  # noqa: E402,F401
    BOARD_PATH,
    CLI_TIMEOUT_SECS,
    DEFAULT_CONFIG,
    DEFAULT_STATE,
    DM_PATH,
    MAX_RETRY_AFTER_SECS,
    MAX_REWAKES,
    RUN_DEADLINE_SECS,
    Clock,
    DetectorError,
    RateLimited,
    Transport,
    TransientError,
)
from detect_decide import decision, run  # noqa: E402
from detect_files import load_config  # noqa: E402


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
