#!/usr/bin/env python3
"""compose/hermes/instance_reconcile.py, the bootstrap's add-on instance reconcile.

Host: hermes-api-bootstrap mounts it at /bootstrap/instance_reconcile.py,
reconcile_addon_instance_servers runs it, and the bootstrap's inputs hash
covers it.
Image (skips without the pinned image unless --image), as a non-root user:
stale entries and their pins go, kept ones stay, the legacy todos entry goes
only once an instance replaces it, and an unchanged or missing config prints
nothing. test-twenty-reconcile.sh and test-addon-clone-tools.sh run it
through the shell function.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402
from testkit import expect  # noqa: E402

BOOTSTRAP = ROOT / "compose" / "hermes" / "bootstrap-api-profile.sh"
MOUNT = "- ./compose/hermes/instance_reconcile.py:/bootstrap/instance_reconcile.py:ro"


def host_checks() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    m = re.search(r"^  hermes-api-bootstrap:\n(.*?)(?=^  \S)", compose, re.S | re.M)
    expect(m is not None and MOUNT in m.group(1),
           "hermes-api-bootstrap mounts instance_reconcile.py at /bootstrap")
    text = BOOTSTRAP.read_text()
    m = re.search(r"^reconcile_addon_instance_servers\(\) \{\n(.*?)^\}", text, re.S | re.M)
    expect(m is not None and 'python3 "$INSTANCE_RECONCILE_PY" "$(config_path_for "$_rais_profile")" "$@"'
           in m.group(1), "reconcile_addon_instance_servers runs instance_reconcile.py")
    m = re.search(r"^bootstrap_inputs_hash\(\) \{\n(.*?)^\}", text, re.S | re.M)
    expect(m is not None and '"$INSTANCE_RECONCILE_PY"' in m.group(1),
           "bootstrap_inputs_hash covers instance_reconcile.py")
    print("ok host checks")


IMAGE_DRIVER = r'''
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/bootstrap")
import hermes_yaml

def expect(cond, msg):
    if not cond:
        print(f"FAIL {msg}")
        raise SystemExit(1)

tmp = Path(tempfile.mkdtemp())
cfg = tmp / "config.yaml"

def run(*args):
    p = subprocess.run([sys.executable, "/bootstrap/instance_reconcile.py", str(cfg), *args],
                       capture_output=True, text=True)
    return p.returncode, p.stdout.strip().splitlines(), p.stderr.strip()

def read():
    return hermes_yaml.safe_load(cfg.read_text())

BASE = """mcp_servers:
  crm-main:
    url: http://twenty-server:3000/mcp
  crm-old:
    url: http://twenty-server:3000/mcp
  mine:
    url: http://twenty-server:3000/mcp
tools:
  tool_search:
    always_include:
      - mcp__crm_main__find_people
      - mcp__crm_old__find_people
      - mcp__crm-old__find_people
      - find_people
      - web_search
"""

# A gone instance: its entry, both pin forms, and REMOVED for the shell.
cfg.write_text(BASE)
rc, out, err = run("crm-=find_people", "crm-main")
expect(rc == 0, err)
expect(out == ["Removed 2 stale add-on instance tool pins",
               "Removed stale add-on instance MCP entries: crm-old",
               "REMOVED crm-old"], out)
c = read()
expect(sorted(c["mcp_servers"]) == ["crm-main", "mine"], c)
expect(c["tools"]["tool_search"]["always_include"]
       == ["mcp__crm_main__find_people", "find_people", "web_search"], c)

# Nothing left to do: no output and the file untouched.
before = cfg.stat().st_mtime_ns, cfg.read_text()
rc, out, err = run("crm-=find_people", "crm-main")
expect((rc, out) == (0, []), out)
expect((cfg.stat().st_mtime_ns, cfg.read_text()) == before, "an unchanged config is not rewritten")

# No instance left under the prefix: the bare pins go too; other entries stay.
rc, out, err = run("crm-=find_people")
expect(out[-1] == "REMOVED crm-main", out)
c = read()
expect(sorted(c["mcp_servers"]) == ["mine"], c)
expect(c["tools"]["tool_search"]["always_include"] == ["web_search"], c)

# The pre-0.3.21 todos entry stays, with its pins, until an instance replaces it.
LEGACY = """mcp_servers:
  todos:
    url: http://vikunja-mcp:8000/mcp
tools:
  tool_search:
    always_include:
      - mcp__todos__list_tasks
      - list_tasks
"""
cfg.write_text(LEGACY)
rc, out, err = run("todos-=list_tasks")
expect((rc, out) == (0, []), out)
expect("todos" in read()["mcp_servers"], read())
cfg.write_text(LEGACY.replace("mcp_servers:\n", "mcp_servers:\n  todos-main:\n    url: http://vikunja-mcp:8000/mcp\n"))
rc, out, err = run("todos-=list_tasks", "todos-main")
expect(out == ["Removed 1 stale add-on instance tool pins",
               "Removed legacy add-on MCP entry: todos", "LEGACY TODOS_KEY"], out)
c = read()
expect(sorted(c["mcp_servers"]) == ["todos-main"], c)
expect(c["tools"]["tool_search"]["always_include"] == ["list_tasks"], c)

# No prefix argument, or no config: nothing.
expect(run("crm-main")[:2] == (0, []), "no prefix argument does nothing")
cfg.unlink()
expect(run("crm-=find_people")[:2] == (0, []), "a missing config does nothing")
expect(not cfg.exists(), "a missing config is not created")
p = subprocess.run([sys.executable, "/bootstrap/instance_reconcile.py"], capture_output=True, text=True)
expect(p.returncode == 2 and "usage" in p.stderr, p.stderr)
print("image ok")
'''


def main() -> int:
    host_checks()
    hermes_image.maybe_run(IMAGE_DRIVER, docker_args=("--user", "1000:1000", "-e", "HOME=/tmp"))
    print("OK instance reconcile")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
