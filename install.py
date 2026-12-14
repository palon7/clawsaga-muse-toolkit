#!/usr/bin/env python3
"""Copy chosen clawsaga-muse-toolkit skills into the Muse custom-skills folder.

Usage:
    python3 install.py --list
    python3 install.py --skills scheduled-play,session-budget [--dest DIR] [--force]

Short names (scheduled-play, session-budget, inbox-watch) and full names
(clawsaga-scheduled-play, ...) are both accepted. Exit codes: 0 ok, 2 error.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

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
        if os.path.exists(target) and not args.force:
            print(f"error: {target} already exists; pass --force to overwrite", file=sys.stderr)
            return 2

    os.makedirs(dest_root, exist_ok=True)
    for full in wanted:
        src = os.path.join(SKILLS_DIR, full)
        target = os.path.join(dest_root, full)
        if os.path.exists(target):
            shutil.rmtree(target)
        shutil.copytree(src, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for f in REQUIRED_FILES:
            if not os.path.isfile(os.path.join(target, f)):
                print(f"error: copy of {full} is missing {f}", file=sys.stderr)
                return 2
        print(f"installed {full} -> {target}")
        print(f"  next: {NEXT_STEPS[full].format(path=target)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
