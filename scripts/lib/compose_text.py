"""Readers of the compose files' raw text for the add-on code on the host.

compose_files lists the files that define the stack's services:
docker-compose.yml and each addons/<id>/compose.yml it includes. The readers
take one file's text or read_all's, which joins them. Host only: the Hermes bootstraps neither mount nor import it. addon_cli
imports it, and addonspec.validate only when it finds the repo root, to check
data.paths against the compose binds. They read the text line by line, so
they do not see values that come in through a YAML merge key."""

from __future__ import annotations

import re
from pathlib import Path


def compose_files(root: Path | str) -> list[Path]:
    """docker-compose.yml under ROOT, then each addons/<id>/compose.yml in id
    order. docker-compose.yml includes every one of them (test-addon-manifests
    checks the list). The terminal fragments under compose/hermes/ are left out:
    they define hermes-worker only."""
    root = Path(root)
    return [root / "docker-compose.yml", *sorted(root.glob("addons/*/compose.yml"))]


def read_all(root: Path | str) -> str:
    """The text of every file in compose_files(ROOT), joined. Raises OSError
    when docker-compose.yml is missing."""
    return "\n".join(f.read_text(encoding="utf-8") for f in compose_files(root))


def bind_sources(compose_text: str) -> set[str]:
    """Sources of the short-syntax volume entries (`- SRC:DEST[:mode]`) in a compose file."""
    found = set()
    for m in re.finditer(r"^\s+-\s+[\"']?((?:\$\{[^}]*\}|[^:\s$\"'])+):", compose_text, re.M):
        found.add(m.group(1))
    return found


def compose_hermes_user(compose_text: str) -> set[str]:
    """Compose services under `services:` whose `user:` names HERMES_UID: they
    run as the Hermes user, so on Linux HERMES_UID and HERMES_GID must be the
    caller's ids for the files they share with the host. Reads the service's
    own `user:` line at four spaces' indent, not one from a YAML merge key."""
    found: set[str] = set()
    in_services = False
    current = None
    for line in compose_text.splitlines():
        if re.match(r"^\S", line):
            in_services = line.rstrip() == "services:"
            current = None
            continue
        if not in_services:
            continue
        m = re.match(r"^  ([A-Za-z0-9][A-Za-z0-9_.-]*):\s*$", line)
        if m:
            current = m.group(1)
            continue
        if current and re.match(r"^    user:.*\bHERMES_UID\b", line):
            found.add(current)
    return found


def compose_oneshots(compose_text: str) -> set[str]:
    """Compose services that another service depends on with condition
    service_completed_successfully: they run to completion, so addon.sh starts
    them with --exit-code-from and lists them before the long-running ones.

    Reads the long form only, written out in the depending service:
        depends_on:
          <name>:
            condition: service_completed_successfully
    A depends_on that comes in through a YAML merge key is not seen."""
    found: set[str] = set()
    dep_indent = None  # indent of the current depends_on: line
    name_indent = None
    current = None
    for line in compose_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if dep_indent is not None and indent <= dep_indent:
            dep_indent = name_indent = current = None
        if dep_indent is None:
            if stripped == "depends_on:":
                dep_indent = indent
            continue
        if name_indent is None or indent <= name_indent:
            m = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*):\s*$", stripped)
            name_indent, current = (indent, m.group(1)) if m else (indent, None)
            continue
        if current and re.match(r"^condition:\s*[\"']?service_completed_successfully[\"']?\s*$",
                                stripped):
            found.add(current)
    return found
