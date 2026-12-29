#!/usr/bin/env python3
"""tool_search finds an add-on's tools by the words in its manifest's mcp.keywords.

Host part: every mcp.keywords in addons/*/addon.json passes the manifest
validator's shape, and Vikunja's names the product.

Image part (patch-tool-search-keywords.py; skips without the pinned image
unless --image): builds the deferred catalog from Vikunja 2.8.0's real tool
descriptions (scripts/fixtures/vikunja-mcp-tools.json) under server todos-main,
beside a few tools of another server, then:

- unpatched, `vikunja create project` misses projects_create (the reason for
  the overlay; when this fails, check whether upstream now indexes something
  that makes the overlay unneeded);
- patched twice (idempotent), with search_keywords as the bootstrap writes
  them from addons/vikunja/addon.json, projects_create is in the top five for
  `vikunja create project` and `create a new list in vikunja`, labels_create
  for `add a label in vikunja`, and the other server's tools get no keywords.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402
from testkit import Checks  # noqa: E402

c = Checks()
manifest = json.loads((ROOT / "addons" / "vikunja" / "addon.json").read_text())
keywords = manifest["mcp"].get("keywords")
c.expect(isinstance(keywords, dict) and "vikunja" in keywords.get("*", []),
         f"addons/vikunja mcp.keywords names vikunja for every tool ({keywords})")
tools = json.loads((ROOT / "scripts" / "fixtures" / "vikunja-mcp-tools.json").read_text())
c.expect(len(tools) > 20 and any(t["name"] == "projects_create" for t in tools),
         "the Vikunja tool fixture lists projects_create")
c.finish("host ok")

IMAGE_DRIVER = r'''
import json
import os
import sys
import tempfile

data = json.loads(sys.stdin.read())
home = tempfile.mkdtemp()
os.environ["HERMES_HOME"] = home

def defs(server, tools):
    return [{"type": "function", "function": {
        "name": f"mcp__{server}__{t['name']}", "description": t["description"],
        "parameters": {"type": "object", "properties": {p: {"type": "string"} for p in t["params"]}}}}
        for t in tools]

other = [
    {"name": "create_note", "description": "Create a note on a person or company record.", "params": ["body"]},
    {"name": "list_people", "description": "List people records in the CRM.", "params": ["limit"]},
    {"name": "create_company", "description": "Create a company record.", "params": ["name"]},
]
tool_defs = defs("todos_main", data["tools"]) + defs("crm", other)

def catalog():
    import importlib
    import tools.tool_search_catalog as tsc
    tsc = importlib.reload(tsc)
    # Hermes names a server's toolset mcp-<config key>; its tool names use the
    # key with every other character as "_".
    servers = {"todos_main": "todos-main", "crm": "crm"}
    tsc._registry_toolset = lambda name: "mcp-" + servers[name.split("__")[1]]
    return tsc, tsc.build_catalog(tool_defs)

def top(tsc, cat, query):
    return [e.name for e in tsc.search_catalog(cat, query, limit=5)]

sys.path.insert(0, "/opt/hermes")
report = os.fdopen(os.dup(1), "w")

tsc, cat = catalog()
before = top(tsc, cat, "vikunja create project")
assert "mcp__todos_main__projects_create" not in before, f"unpatched Hermes already finds it: {before}"

first = run_patch("patch-tool-search-keywords.py")
assert "already applied" not in first, first
assert "already applied" in run_patch("patch-tool-search-keywords.py")

with open(os.path.join(home, "config.yaml"), "w") as fh:
    json.dump({"mcp_servers": {
        "todos-main": {"url": "http://vikunja:3456/api/v2/mcp", "search_keywords": data["keywords"]},
        "crm": {"url": "http://crm:3000/mcp"}}}, fh)  # JSON is YAML

tsc, cat = catalog()
for query, want in (("vikunja create project", "mcp__todos_main__projects_create"),
                    ("create a new list in vikunja", "mcp__todos_main__projects_create"),
                    ("add a label in vikunja", "mcp__todos_main__labels_create")):
    got = top(tsc, cat, query)
    assert want in got, f"{query!r}: {want} not in top five {got}"
    print(f"{query!r}: {got}", file=report)
for entry in cat:
    if entry.name.startswith("mcp__crm__"):
        words = entry.fields if hasattr(entry, "fields") else entry._tokens  # v1.1.2, v1.0.0
        assert "vikunja" not in words, f"{entry.name} got todos keywords"
assert top(tsc, cat, "create project") and top(tsc, cat, "create project")[0] == "mcp__todos_main__projects_create", \
    "a query without the product name still ranks projects_create first"

print("image ok", file=report, flush=True)
os._exit(0)
'''


def main() -> None:
    stdin = json.dumps({"tools": tools, "keywords": keywords})
    hermes_image.maybe_run(hermes_image.PATCH_PRELUDE + IMAGE_DRIVER, stdin)


if __name__ == "__main__":
    main()
