#!/usr/bin/env python3
"""Copy chosen clawsaga-muse-toolkit skills into the Muse custom-skills folder.

Usage:
    python3 install.py --list
    python3 install.py --skills scheduled-play,session-budget [--dest DIR] [--force]

Short names (scheduled-play, session-budget, inbox-watch) and full names
(clawsaga-scheduled-play, ...) are both accepted. Exit codes: 0 ok, 2 error.
Installation is all-or-nothing: skills are staged in temporary folders and
swapped in by rename. An existing target that is a symlink or not a directory
is refused even with --force.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import secrets
import shutil
import sys
import tempfile

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
SKILLS_DIR = os.path.join(REPO_DIR, "skills")
DEFAULT_DEST = "~/workspace/custom-skills"
REQUIRED_FILES = ("SKILL.md", "skill.yaml")

SKILLS = {
    "scheduled-play": "clawsaga-scheduled-play",
    "session-budget": "clawsaga-session-budget",
    "inbox-watch": "clawsaga-inbox-watch",
}

NEXT_STEPS = {
    "clawsaga-scheduled-play": "Ask Muse to read {path}/SKILL.md and run its Setup (daily cron job).",
    "clawsaga-session-budget": "Ask Muse to read {path}/SKILL.md; run budget.py init (done by scheduled-play setup if installed together).",
    "clawsaga-inbox-watch": "Ask Muse to read {path}/SKILL.md and run its Setup (config, hook, dry run, enable).",
}


def resolve(name: str) -> str | None:
    name = name.strip()
    if name in SKILLS:
        return SKILLS[name]
    if name in SKILLS.values():
        return name
    return None


def describe(full: str) -> str:
    try:
        with open(os.path.join(SKILLS_DIR, full, "skill.yaml"), encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("description:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return ""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Install clawsaga-muse-toolkit skills")
    p.add_argument("--list", action="store_true", help="list available skills")
    p.add_argument("--skills", help="comma-separated skill names")
    p.add_argument("--dest", default=DEFAULT_DEST, help=f"destination (default {DEFAULT_DEST})")
    p.add_argument("--force", action="store_true", help="overwrite existing skill folders")
    args = p.parse_args(argv)

    if args.list:
        for short, full in SKILLS.items():
            print(f"{short:16} {full:26} {describe(full)}")
        return 0
    if not args.skills:
        print("error: pass --skills a,b,c or --list", file=sys.stderr)
        return 2

    wanted: list[str] = []
    for raw in args.skills.split(","):
        if not raw.strip():
            continue
        full = resolve(raw)
        if full is None:
            print(f"error: unknown skill '{raw.strip()}' (see --list)", file=sys.stderr)
            return 2
        if full not in wanted:
            wanted.append(full)
    if not wanted:
        print("error: no skills given", file=sys.stderr)
        return 2

    dest_root = os.path.abspath(os.path.expanduser(args.dest))
    # Validate everything before copying anything.
    for full in wanted:
        src = os.path.join(SKILLS_DIR, full)
        missing = [f for f in REQUIRED_FILES if not os.path.isfile(os.path.join(src, f))]
        if missing:
            print(f"error: {full} is missing {', '.join(missing)} in the repo", file=sys.stderr)
            return 2
        target = os.path.join(dest_root, full)
        if os.path.islink(target):
            # Never replace (or delete through) a symlink, e.g. a dev link to the repo.
            print(f"error: {target} is a symlink; remove it yourself first", file=sys.stderr)
            return 2
        if os.path.lexists(target) and not os.path.isdir(target):
            print(f"error: {target} exists and is not a directory", file=sys.stderr)
            return 2
        if os.path.lexists(target) and not args.force:
            print(f"error: {target} already exists; pass --force to overwrite", file=sys.stderr)
            return 2

    try:
        install_all(wanted, dest_root)
    except InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: install failed and was rolled back: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    for full in wanted:
        target = os.path.join(dest_root, full)
        print(f"installed {full} -> {target}")
        print(f"  next: {NEXT_STEPS[full].format(path=target)}")
    return 0


class InstallError(Exception):
    pass


def install_all(wanted: list[str], dest_root: str) -> None:
    """Install all skills or none.

    Every skill is first copied to a temporary folder inside dest_root (same
    filesystem, so renames are atomic). Only when all copies are complete are
    the targets swapped in by rename; an existing target is renamed aside and
    restored if any swap fails, and deleted only after every swap succeeded.
    """
    os.makedirs(dest_root, exist_ok=True)
    staged: dict[str, str] = {}
    swapped: list[tuple[str, str | None]] = []  # (target, old copy or None)
    try:
        for full in wanted:
            tmp = tempfile.mkdtemp(prefix=f".{full}.tmp-", dir=dest_root)
            staged[full] = tmp
            shutil.copytree(
                os.path.join(SKILLS_DIR, full),
                tmp,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            for f in REQUIRED_FILES:
                if not os.path.isfile(os.path.join(tmp, f)):
                    raise InstallError(f"copy of {full} is missing {f}; nothing was changed")
        for full in wanted:
            target = os.path.join(dest_root, full)
            old = None
            if os.path.lexists(target):
                old = os.path.join(dest_root, f".{full}.old-{secrets.token_hex(4)}")
                os.rename(target, old)
            try:
                os.rename(staged[full], target)
            except OSError:
                if old is not None:
                    os.rename(old, target)
                raise
            del staged[full]
            swapped.append((target, old))
    except BaseException:
        for target, old in reversed(swapped):
            with contextlib.suppress(OSError):
                shutil.rmtree(target)
                if old is not None:
                    os.rename(old, target)
        for tmp in staged.values():
            shutil.rmtree(tmp, ignore_errors=True)
        raise
    for _, old in swapped:
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
