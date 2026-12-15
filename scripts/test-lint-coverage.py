#!/usr/bin/env python3
"""Every tracked *.sh file is linted by scripts/lint.sh or named in its
SHELLCHECK_BASELINE, so a new shell file cannot sit outside the lint.

Reads the lists lint.sh prints; runs no linter and needs no Docker.
"""

from __future__ import annotations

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


def main() -> None:
    tracked = lines("git", "ls-files", "*.sh")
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
    checks.finish()


if __name__ == "__main__":
    main()
