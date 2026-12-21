#!/usr/bin/env python3
"""Every tracked shell file (a *.sh name or a shell shebang) is linted by
scripts/lint.sh or named in its SHELLCHECK_BASELINE, and every tracked
Dockerfile is in its hadolint list, so a new file cannot sit outside the lint.

Reads the lists lint.sh prints; runs no linter and needs no Docker.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
checks = Checks()


def lines(*cmd: str) -> list[str]:
    out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


SHELL_SHEBANG = re.compile(r"^#!\s*\S*(/|\s)(env\s+)?(-S\s+)?(sh|bash|dash|ash|zsh|ksh)(\s|$)|^#!.*with-contenv\s+(sh|bash)(\s|$)")


def shell_files() -> list[str]:
    """Tracked files named *.sh or whose first line is a shell shebang."""
    found = []
    for path in lines("git", "ls-files"):
        full = ROOT / path
        if path.endswith(".sh"):
            found.append(path)
        elif full.is_file() and not full.is_symlink():
            with full.open("rb") as fh:
                first = fh.readline(200).decode("utf-8", "replace")
            if SHELL_SHEBANG.match(first):
                found.append(path)
    return found


def main() -> None:
    tracked = shell_files()
    linted = {line.split("\t", 1)[1] for line in lines("bash", "scripts/lint.sh", "--list-shellcheck")}
    baseline = lines("bash", "scripts/lint.sh", "--list-baseline")
    checks.expect(len(linted) > 100, f"only {len(linted)} files are linted; the list is broken")
    for path in tracked:
        if path not in linted and not any(path.startswith(b) for b in baseline):
            checks.fail(f"{path} is neither linted nor in SHELLCHECK_BASELINE (scripts/lint.sh)")
    for entry in baseline:
        if not any(path.startswith(entry) for path in tracked):
            checks.fail(f"SHELLCHECK_BASELINE entry {entry} matches no tracked shell file")
    for path in linted:
        if path not in tracked:
            checks.fail(f"{path} is linted but not tracked")
    dockerfiles = [p for p in lines("git", "ls-files") if re.search(r"(^|/)Dockerfile$", p)]
    hadolint = set(lines("bash", "scripts/lint.sh", "--list-hadolint"))
    checks.expect(len(dockerfiles) > 10, f"only {len(dockerfiles)} Dockerfiles tracked; the list is broken")
    for path in dockerfiles:
        if path not in hadolint:
            checks.fail(f"{path} is a tracked Dockerfile that scripts/lint.sh does not pass to hadolint")
    for path in hadolint:
        if path not in dockerfiles:
            checks.fail(f"{path} is passed to hadolint but is not a tracked Dockerfile")
    checks.finish()


if __name__ == "__main__":
    main()
