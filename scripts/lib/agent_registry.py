#!/usr/bin/env python3
"""The agent registry, data/hermes/agents/registry.json, for scripts/lib/agent-registry.sh.

    agent_registry.py REGISTRY upsert NAME DISPLAY_NAME ROLE [BUZZ_PUBKEY]
    agent_registry.py REGISTRY set-buzz-pubkey NAME BUZZ_PUBKEY   empty clears it
    agent_registry.py REGISTRY sync-siblings PROFILES_DIR

The file is {"agents": [{"name", "display_name", "role", "created_at",
"transports": {"buzz": {"pubkey"}}}, ...]}. A file that is not JSON or not that
shape stops every command with exit 1 and a message naming the file, and is
left as it is: starting over would drop every other agent's registration.
Writes go to a temporary file that replaces the registry, so a failed write
leaves the old file whole. Entries that are not objects are kept but never
matched.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path


class RegistryError(Exception):
    pass


def load(path: Path) -> dict:
    """The registry, or an empty one when the file does not exist."""
    if not path.is_file():
        return {"agents": []}
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RegistryError(f"{path} is not valid JSON ({exc}); fix or move it, then run this again") from exc
    if not isinstance(data, dict) or not isinstance(data.get("agents", []), list):
        raise RegistryError(f'{path} is not an {{"agents": [...]}} object; fix or move it, then run this again')
    data.setdefault("agents", [])
    return data


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp makes the file 0600; keep the registry's mode (0644 when new),
    # since agent_registry_has may read it as another uid in a container.
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def find_or_create(data: dict, name: str, display_name: str = "", role: str = "") -> tuple[dict, bool]:
    """The entry for NAME and whether it was created."""
    for agent in data["agents"]:
        if isinstance(agent, dict) and agent.get("name") == name:
            return agent, False
    agent = {
        "name": name,
        "display_name": display_name or name,
        "role": role,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "transports": {},
    }
    data["agents"].append(agent)
    return agent, True


def _buzz(agent: dict) -> dict:
    transports = agent.get("transports")
    if not isinstance(transports, dict):
        transports = agent["transports"] = {}
    buzz = transports.get("buzz")
    if not isinstance(buzz, dict):
        buzz = transports["buzz"] = {}
    return buzz


def upsert(path: Path, name: str, display_name: str, role: str, buzz_pubkey: str = "") -> None:
    data = load(path)
    agent, created = find_or_create(data, name, display_name, role)
    if not created:
        agent["display_name"] = display_name or agent.get("display_name") or name
        if role:
            agent["role"] = role
    if not isinstance(agent.get("transports"), dict):
        agent["transports"] = {}
    if buzz_pubkey.strip():
        _buzz(agent)["pubkey"] = buzz_pubkey.strip()
    save(path, data)


def set_buzz_pubkey(path: Path, name: str, buzz_pubkey: str) -> None:
    data = load(path)
    agent, _ = find_or_create(data, name)
    buzz = _buzz(agent)
    if buzz_pubkey.strip():
        buzz["pubkey"] = buzz_pubkey.strip()
    else:
        buzz.pop("pubkey", None)
    save(path, data)


SIBLINGS_START = "<!-- agents:siblings -->"
SIBLINGS_END = "<!-- /agents:siblings -->"
_SIBLINGS = re.compile(re.escape(SIBLINGS_START) + r".*?" + re.escape(SIBLINGS_END), re.DOTALL)


def sync_siblings(path: Path, profiles: Path) -> None:
    """Rewrites the sibling block in every registered agent's SOUL.md."""
    if not path.is_file():
        return
    agents = [a for a in load(path)["agents"] if isinstance(a, dict) and a.get("name")]
    for agent in agents:
        name = agent["name"]
        soul = profiles / name / "SOUL.md"
        if not soul.is_file():
            print(f"warning: missing SOUL for registry agent '{name}'", file=sys.stderr)
            continue
        lines = []
        for other in agents:
            if other.get("name") == name:
                continue
            shown = other.get("display_name") or other["name"]
            role = (other.get("role") or "").strip()
            lines.append(f"- **{shown}** (`{other['name']}`): {role}" if role else f"- **{shown}** (`{other['name']}`)")
        body = "\n".join(lines) or "(none yet — other agents created with `make agent-create` will appear here)"
        block = f"{SIBLINGS_START}\n{body}\n{SIBLINGS_END}"
        text = soul.read_text()
        if _SIBLINGS.search(text):
            text = _SIBLINGS.sub(lambda _m: block, text, count=1)
        else:
            print(f"warning: SOUL.md for '{name}' missing sibling markers — appending block", file=sys.stderr)
            if not text.endswith("\n"):
                text += "\n"
            text += f"\n## Sibling agents\n\n{block}\n"
        soul.write_text(text)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    path, cmd, args = Path(argv[0]), argv[1], argv[2:]
    try:
        if cmd == "upsert" and len(args) in (3, 4):
            upsert(path, *args)
        elif cmd == "set-buzz-pubkey" and len(args) == 2:
            set_buzz_pubkey(path, *args)
        elif cmd == "sync-siblings" and len(args) == 1:
            sync_siblings(path, Path(args[0]))
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except RegistryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
