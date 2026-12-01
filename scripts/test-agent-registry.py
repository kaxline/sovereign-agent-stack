#!/usr/bin/env python3
"""scripts/lib/agent_registry.py and the agent-registry.sh wrappers: upsert,
the Buzz pubkey, sibling blocks, and the rule that a registry that does not
parse is left untouched and the command fails.

    python3 scripts/test-agent-registry.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect  # noqa: E402

LIB = ROOT / "scripts" / "lib" / "agent_registry.py"


def reg(path: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(LIB), str(path), *args], capture_output=True, text=True)


def agents(path: Path) -> dict:
    return {a["name"]: a for a in json.loads(path.read_text())["agents"]}


with tempfile.TemporaryDirectory() as tmp:
    t = Path(tmp)
    path = t / "agents" / "registry.json"

    r = reg(path, "upsert", "ada", "Ada", "Researcher")
    expect(r.returncode == 0, f"upsert into a missing file: {r.stderr}")
    r = reg(path, "upsert", "bob", "Bob", "", "npub-bob")
    expect(r.returncode == 0, f"second upsert: {r.stderr}")
    a = agents(path)
    expect(set(a) == {"ada", "bob"}, f"both agents registered: {a}")
    expect(a["bob"]["transports"]["buzz"]["pubkey"] == "npub-bob", "upsert sets the Buzz pubkey")

    created = a["ada"]["created_at"]
    reg(path, "upsert", "ada", "", "")
    a = agents(path)
    expect(a["ada"]["display_name"] == "Ada" and a["ada"]["role"] == "Researcher", "empty fields keep old values")
    expect(a["ada"]["created_at"] == created, "upsert keeps created_at")

    reg(path, "set-buzz-pubkey", "ada", "npub-ada")
    expect(agents(path)["ada"]["transports"]["buzz"]["pubkey"] == "npub-ada", "set-buzz-pubkey sets")
    reg(path, "set-buzz-pubkey", "ada", "")
    expect("pubkey" not in agents(path)["ada"]["transports"]["buzz"], "an empty pubkey clears it")
    reg(path, "set-buzz-pubkey", "cy", "npub-cy")
    expect(agents(path)["cy"]["display_name"] == "cy", "set-buzz-pubkey creates a missing entry")
    expect(not list(path.parent.glob(".registry.json.*")), "no temporary files left behind")
    expect(path.stat().st_mode & 0o777 == 0o644, f"a new registry is 0644, got {oct(path.stat().st_mode & 0o777)}")
    path.chmod(0o640)
    reg(path, "upsert", "ada", "", "")
    expect(path.stat().st_mode & 0o777 == 0o640, "a write keeps the registry's mode")
    path.chmod(0o644)

    # A registry that does not parse is never replaced.
    for bad in ('{"agents": [{"name": "ada"}', '["ada"]', '{"agents": {}}'):
        path.write_text(bad)
        for args in (("upsert", "dee", "Dee", ""), ("set-buzz-pubkey", "ada", "x"), ("sync-siblings", str(t))):
            r = reg(path, *args)
            expect(r.returncode == 1, f"{args[0]} on {bad!r} exits 1, got {r.returncode}")
            expect(str(path) in r.stderr, f"{args[0]} names the file: {r.stderr}")
            expect(path.read_text() == bad, f"{args[0]} leaves {bad!r} untouched")

    # Sibling blocks, through the shell wrappers as agent-create.sh calls them.
    stack = t / "stack"
    (stack / "scripts" / "lib").mkdir(parents=True)
    for lib in [*(ROOT / "scripts" / "lib").glob("*.sh"), LIB, LIB.with_name("atomic_write.py")]:
        shutil.copy(lib, stack / "scripts" / "lib" / lib.name)
    profiles = stack / "data" / "hermes" / "profiles"
    for name in ("ada", "bob"):
        (profiles / name).mkdir(parents=True)
    (profiles / "ada" / "SOUL.md").write_text("# Ada\n<!-- agents:siblings -->\nold\n<!-- /agents:siblings -->\n")
    (profiles / "bob" / "SOUL.md").write_text("# Bob\n")
    script = """
set -euo pipefail
ROOT="$1"
source "$ROOT/scripts/lib/agent-registry.sh"
agent_registry_upsert ada Ada 'Reads \\1 papers'
agent_registry_upsert bob Bob ''
agent_registry_sync_siblings
"""
    r = subprocess.run(["bash", "-c", script, "_", str(stack)], capture_output=True, text=True)
    expect(r.returncode == 0, f"shell wrappers: {r.stderr}")
    ada = (profiles / "ada" / "SOUL.md").read_text()
    bob = (profiles / "bob" / "SOUL.md").read_text()
    expect("old" not in ada and "**Bob** (`bob`)" in ada, f"ada's block lists bob: {ada}")
    expect("**Ada** (`ada`): Reads \\1 papers" in bob, f"bob's block appended with ada's role verbatim: {bob}")
    expect("## Sibling agents" in bob, "a SOUL without markers gets the block appended")

    regfile = stack / "data" / "hermes" / "agents" / "registry.json"
    regfile.write_text("{oops")
    r = subprocess.run(["bash", "-c", script, "_", str(stack)], capture_output=True, text=True)
    expect(r.returncode != 0, "agent_registry_upsert stops the caller on a bad registry")
    expect(regfile.read_text() == "{oops", "the bad registry is kept for the user to fix")
    expect("Updated agent registry" not in r.stdout, "no success line after a refused write")

print("ok: agent registry")
