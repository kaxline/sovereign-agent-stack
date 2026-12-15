#!/usr/bin/env python3
"""Fails on tests that run overlay patches by hand or load another test file.

Image drivers apply overlays with run_patch, run_patches and
assert_applies_once from hermes_image.PATCH_PRELUDE, so a change to
overlay_patch's output is checked in one place. Helpers two tests share live
in a module under scripts/lib (bw_testkit.py, greenmail_imap.py), not in a
test file another test loads by path. Stdlib only, no Docker.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect, fail  # noqa: E402

PATTERN = re.compile(r'sys\.executable, *"/bootstrap/patch-|spec_from_file_location\(.*"test-')
GLOBS = ("scripts/test-*", "imessage/tests/*")
# "path:line" entries that may keep a hand-written run, each with its reason.
ALLOWLIST: dict[str, str] = {}


def test_pattern_matches_both_forms() -> None:
    # Split so this file does not match its own pattern.
    by_hand = "out = subprocess.run([sys.executable, " + '"/bootstrap/patch-x.py"], capture_output=True)'
    by_path = "spec = importlib.util.spec_from_file_" + 'location("t", HERE / "test-other.py")'
    helper = 'first = run_patch("patch-x.py")'
    expect(PATTERN.search(by_hand), "the pattern finds a patch run by hand")
    expect(PATTERN.search(by_path), "the pattern finds a test file loaded by path")
    expect(not PATTERN.search(helper), "the pattern leaves run_patch alone")


def test_no_new_hand_written_runs() -> None:
    found = []
    for glob in GLOBS:
        for path in sorted(ROOT.glob(glob)):
            if not path.is_file() or path.suffix not in (".py", ".sh", ""):
                continue
            rel = path.relative_to(ROOT).as_posix()
            for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if PATTERN.search(line) and f"{rel}:{n}" not in ALLOWLIST:
                    found.append(f"{rel}:{n}: run overlay patches with hermes_image.run_patch")
    if found:
        fail("\n".join(found))
    stale = [entry for entry in ALLOWLIST if not _still_matches(entry)]
    expect(not stale, f"allowlist entries that no longer match, remove them: {stale}")


def _still_matches(entry: str) -> bool:
    rel, _, n = entry.rpartition(":")
    path = ROOT / rel
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return int(n) <= len(lines) and bool(PATTERN.search(lines[int(n) - 1]))


def main() -> None:
    test_pattern_matches_both_forms()
    test_no_new_hand_written_runs()
    print("ok run_patch guard")


if __name__ == "__main__":
    main()
