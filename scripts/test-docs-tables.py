#!/usr/bin/env python3
"""README's profile table, docs/README.md's index and SECURITY.md's port table
list everything the tracked config defines (AS-0463).

Each of these tables fell behind the code several times (AS-0119, AS-0122,
AS-0253) because nothing read them. This collects:

- every compose profile from docker-compose.yml and addons/*/compose.yml, and
  every `builtin.profile` and `profile` in addons/*/addon.json, and fails for
  one that README.md never writes in backticks (README.md, "Profiles" table);
- every docs/*.md and fails for one that docs/README.md does not link
  (docs/README.md table);
- every port published on 127.0.0.1 and fails for one whose number SECURITY.md
  never mentions (SECURITY.md exposure table).

Host only: reads tracked files through git, no Docker.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# `profiles: ["a", "b"]` and the anchored lists `x-db-profiles: &db [..]`.
PROFILES_RE = re.compile(r"profiles:\s*(?:&\S+\s*)?\[([^\]]*)\]")
# A published port line: `- "127.0.0.1:${VAR:-8080}:8080"` or `- 127.0.0.1:8080:80`.
PORT_RE = re.compile(r"^\s*-\s*[\"']?127\.0\.0\.1:(?:\$\{[A-Za-z_0-9]+:-(\d+)\}|(\d+)):")


def tracked(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", *patterns], cwd=ROOT,
                         capture_output=True, text=True, check=True)
    return out.stdout.split()


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def compose_profiles() -> dict[str, str]:
    """Profile name -> the file that defines it."""
    found: dict[str, str] = {}
    for path in ["docker-compose.yml", *tracked("addons/*/compose.yml")]:
        for m in PROFILES_RE.finditer(text(path)):
            for name in re.findall(r"[\"']([a-z][a-z0-9-]*)[\"']", m.group(1)):
                found.setdefault(name, path)
    return found


def manifest_profiles() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in tracked("addons/*/addon.json"):
        def walk(node: object) -> None:
            if isinstance(node, dict):
                prof = node.get("profile")
                if isinstance(prof, str):
                    found.setdefault(prof, path)
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(json.loads(text(path)))
    return found


def published_ports() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in ["docker-compose.yml", *tracked("addons/*/compose.yml")]:
        for line in text(path).splitlines():
            m = PORT_RE.match(line)
            if m:
                found.setdefault(m.group(1) or m.group(2), path)
    return found


def main() -> None:
    checks = Checks()
    readme = text("README.md")
    profiles = {**compose_profiles(), **manifest_profiles()}
    for name, src in sorted(profiles.items()):
        checks.expect(f"`{name}`" in readme,
                      f"profile {name} (from {src}) is missing from README.md: add a row to the Profiles table")

    index = text("docs/README.md")
    docs = [p for p in tracked("docs/*.md")
            if p != "docs/README.md" and "/" not in p.removeprefix("docs/")]
    for path in docs:
        name = path.removeprefix("docs/")
        checks.expect(f"({name}" in index,
                      f"{path} is not linked from docs/README.md: add a row to its Doc table")

    security = text("SECURITY.md")
    ports = published_ports()
    for port, src in sorted(ports.items(), key=lambda kv: int(kv[0])):
        checks.expect(re.search(rf"(?<!\d){port}(?!\d)", security) is not None,
                      f"port 127.0.0.1:{port} (published in {src}) is missing from SECURITY.md: "
                      "add it to the exposure table")

    checks.finish(f"ok: {len(profiles)} profiles in README.md, {len(docs)} guides in docs/README.md, "
                  f"{len(ports)} published ports in SECURITY.md")


if __name__ == "__main__":
    main()
