#!/usr/bin/env python3
"""Fail when a tracked file carries a Hermes session id or a private string.

.claude/rules/hermes-chat-privacy.md keeps session content out of tests,
fixtures, comments and docs. Session ids (YYYYMMDD_HHMMSS_xxxxxx) are the
mark a copied fixture leaves, so any tracked file holding one fails here.

Private strings (the owner's addresses, names of their accounts and the like)
can't be listed in this public repo, so they are read from an untracked file:
$SESSION_GUARD_PRIVATE_STRINGS, else info/private-strings in the git common
dir. One literal per line, matched case-insensitively; blank lines and lines
starting with # are ignored. Matches are reported by file, line and list
position, never by their text. CI has no such file and checks ids only.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SESSION_ID_RE = re.compile(r"(?<![0-9])20[0-9]{6}_[0-9]{6}_[0-9a-f]{6}(?![0-9a-f])")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True
    ).stdout


def private_strings() -> list[str]:
    path = os.environ.get("SESSION_GUARD_PRIVATE_STRINGS")
    if not path:
        common = Path(git("rev-parse", "--git-common-dir").strip())
        if not common.is_absolute():
            common = ROOT / common
        path = str(common / "info" / "private-strings")
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    return [s.strip().lower() for s in lines if s.strip() and not s.lstrip().startswith("#")]


def main() -> int:
    secrets = private_strings()
    problems: list[str] = []
    for name in git("ls-files", "-z").split("\0"):
        if not name:
            continue
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if SESSION_ID_RE.search(line):
                problems.append(f"{name}:{lineno}: Hermes session id")
            lowered = line.lower()
            for index, secret in enumerate(secrets, 1):
                if secret in lowered:
                    problems.append(f"{name}:{lineno}: private string #{index}")
    print(f"private strings checked: {len(secrets)}")
    if problems:
        print("FAIL: session content or private strings in tracked files")
        print("Replace them with synthetic values (see .claude/rules/hermes-chat-privacy.md):")
        for p in problems:
            print(f"  {p}")
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
