#!/usr/bin/env python3
"""Checks scripts/lib/hermes_profiles.py and hermes_profiles.sh: which folders
under profiles/ count as profiles.

Host part: the Python copy of Hermes' rule and the shell helper (under sh and
bash) agree on one fixture tree, and the loose shell listing takes every
non-hidden folder. Image part (--image, or with the pinned image present): the
same tree in the image, where Hermes' own list_profile_names must give the same
names as the Python copy, the Python helper (which uses Hermes there) and the
shell helper under the image's sh. A Hermes bump that changes the rule fails
here.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "scripts" / "lib"
sys.path.insert(0, str(LIB))
from testkit import expect  # noqa: E402

import hermes_image  # noqa: E402
import hermes_profiles  # noqa: E402

# name -> what the folder holds. "file:X" a file, "dir:X" a folder, "link:X" a
# dangling symlink, "tomb" a tombstone in profiles/.deleted, "plain" a file in
# place of the folder, "dirlink" a symlink to a folder holding config.yaml.
FIXTURE = {
    "coder": ["file:config.yaml"],
    "envonly": ["file:.env"],
    "soulonly": ["file:SOUL.md"],
    "pyaml": ["file:profile.yaml"],
    "auth": ["file:auth.json"],
    "state": ["file:state.db"],
    "dangling": ["link:config.yaml"],
    "shell": ["dir:memories"],
    "cronside": ["dir:cron", "file:cron/.tick"],
    "default": ["file:config.yaml"],
    "Upper": ["file:config.yaml"],
    ".hidden": ["file:config.yaml"],
    "-dash": ["file:config.yaml"],
    "_under": ["file:config.yaml"],
    "a" * 64: ["file:config.yaml"],
    "b" * 65: ["file:config.yaml"],
    "gone": ["file:config.yaml", "tomb"],
    "notadir": ["plain"],
    "a b": ["file:config.yaml"],
    "dirmarker": ["dir:config.yaml"],
    "linked": ["dirlink"],
    "x_y-z9": ["file:SOUL.md"],
}

LIVE = sorted(["coder", "envonly", "soulonly", "pyaml", "auth", "state", "dangling",
               "a" * 64, "linked", "x_y-z9"])
DIRS = sorted(n for n in FIXTURE if not n.startswith(".") and n != "notadir")

BUILD = r'''
import os
from pathlib import Path

def build(home, fixture):
    root = Path(home) / "profiles"
    (root / ".deleted").mkdir(parents=True)
    (Path(home) / "elsewhere").mkdir()
    (Path(home) / "elsewhere" / "config.yaml").write_text("")
    for name, parts in fixture.items():
        path = root / name
        if parts == ["plain"]:
            path.write_text("")
            continue
        if parts == ["dirlink"]:
            path.symlink_to(Path(home) / "elsewhere")
            continue
        path.mkdir()
        for part in parts:
            kind, _, rel = part.partition(":")
            if kind == "file":
                (path / rel).parent.mkdir(parents=True, exist_ok=True)
                (path / rel).write_text("")
            elif kind == "dir":
                (path / rel).mkdir(parents=True)
            elif kind == "link":
                (path / rel).symlink_to(path / "missing")
            elif kind == "tomb":
                (root / ".deleted" / name).write_text("deleted\n")
'''
exec(BUILD)

SHELL_LIST = r'''
. "$1"
show() { printf '%s\n' "$1"; }
show_dir() { printf '%s\n' "${1##*/}"; }
echo live
hermes_each_live_profile "$2" show
echo dirs
hermes_each_profile_dir "$2" show_dir
'''


def shell_lists(shell: str, lib: str, home: str) -> tuple[list[str], list[str]]:
    out = subprocess.run([shell, "-c", SHELL_LIST, shell, lib, home],
                         capture_output=True, text=True, check=True, env={"PATH": os.environ["PATH"], "LC_ALL": "C"})
    lines = out.stdout.splitlines()
    split = lines.index("dirs")
    return sorted(lines[1:split]), sorted(lines[split + 1:])


def test_host() -> None:
    with tempfile.TemporaryDirectory() as home:
        build(home, FIXTURE)  # noqa: F821 - defined by exec(BUILD)
        names = [n for n, _ in hermes_profiles.live_profiles(home)]
        expect(sorted(names) == LIVE, f"python live: {names}")
        expect(names == sorted(names), "python live is sorted")
        homes = hermes_profiles.live_homes(home)
        expect(homes[0] == ("default", Path(home)), f"live_homes starts with the default home: {homes[0]}")
        copy = sorted(p.name for p in (Path(home) / "profiles").iterdir() if hermes_profiles.copy_is_live(p))
        expect(copy == LIVE, f"python copy: {copy}")
        expect(hermes_profiles.live_profiles(Path(home) / "nowhere") == [], "no profiles/ folder: none")
        for shell in ("sh", "bash"):
            live, dirs = shell_lists(shell, str(LIB / "hermes_profiles.sh"), home)
            expect(live == LIVE, f"{shell} live: {live}")
            expect(dirs == DIRS, f"{shell} dirs: {dirs}")


# A hand-written walk over profiles/: a shell glob, an iterdir or glob on a
# profiles folder, or a Path to one. New code calls the helpers instead.
LOOP = re.compile(r"""profiles"?/\*|profiles["']\)?\.(iterdir|glob)\(|glob\(["']profiles/"""
                  r"""|Path\(["'][^"']*/profiles["']\)|/ ["']profiles["']\s*$""")
# path -> why its walk stays hand-written.
LOOP_ALLOWED = {
    "scripts/lib/hermes_profiles.sh": "the shell helper",
    "scripts/lib/hermes_profiles.py": "the Python helper",
    "compose/hermes/04-patch-signal-send.sh": "deletes a cache file in every folder, profile or not",
}


def test_no_hand_written_loops() -> None:
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "--", "*.sh", "*.py", "Makefile"],
                           cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    hits = []
    for rel in files:
        if rel in LOOP_ALLOWED or rel.startswith(("scripts/test-", "imessage/tests/")) or "/tests/" in rel:
            continue
        try:
            text = (ROOT / rel).read_text(errors="replace")
        except OSError:
            continue
        hits += [f"{rel}:{n}: {line.strip()}" for n, line in enumerate(text.splitlines(), 1) if LOOP.search(line)]
    expect(not hits, "walk profiles/ through scripts/lib/hermes_profiles.sh or .py "
                     "(live profiles, or every folder for housekeeping), or add the file to LOOP_ALLOWED "
                     "with a reason:\n" + "\n".join(hits))


IMAGE_DRIVER = BUILD + r'''
import json, os, subprocess, sys, tempfile
from pathlib import Path

fixture, live_want = json.load(sys.stdin)
home = tempfile.mkdtemp()
build(home, fixture)
os.environ["HERMES_HOME"] = home
sys.path.insert(0, "/opt/hermes")
from hermes_cli.profiles import list_profile_names
import hermes_profiles

upstream = sorted(list_profile_names()[1:])
assert list_profile_names()[0] == "default"
assert upstream == sorted(live_want), ("upstream", upstream)
assert hermes_profiles.UPSTREAM, "the helper uses hermes_constants in the image"
helper = [n for n, _ in hermes_profiles.live_profiles(home)]
assert helper == upstream, ("helper", helper)
root = Path(home) / "profiles"
copy = sorted(p.name for p in root.iterdir() if hermes_profiles.copy_is_live(p))
assert copy == upstream, ("copy", copy)
out = subprocess.run(["sh", "-c", ". /lib-stack/hermes_profiles.sh; p() { echo \"$1\"; }; hermes_each_live_profile \"$1\" p",
                      "sh", home], capture_output=True, text=True, check=True).stdout.split()
assert sorted(out) == upstream, ("sh", out)
print("image ok")
'''


def main() -> None:
    test_host()
    test_no_hand_written_loops()
    print("ok")
    hermes_image.maybe_run(IMAGE_DRIVER, json.dumps([FIXTURE, LIVE]),
                          mounts=[(str(LIB / "hermes_profiles.sh"), "/lib-stack/hermes_profiles.sh")])


if __name__ == "__main__":
    main()
