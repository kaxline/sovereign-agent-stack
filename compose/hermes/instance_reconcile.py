#!/usr/bin/env python3
"""Drop a profile's add-on instance MCP entries that no longer register.

The bootstrap's reconcile_addon_instance_servers runs this once per profile
after register_addon_instance_servers; the comment above that function gives
the rules. Compose mounts it at /bootstrap/instance_reconcile.py in both
bootstrap containers, beside profile_config.py, which it imports.

    instance_reconcile.py CONFIG [PREFIX=PIN,PIN...]... [NAME]...

A PREFIX=PINS argument names an add-on's instance prefix (crm-) and its bare
tool pins; a NAME is an instance to keep. Prints a log line per change, then
"REMOVED <name>" per dropped entry and "LEGACY TODOS_KEY" when the pre-0.3.21
todos entry went, for the shell to remove those keys from the profile's .env.
Prints nothing when nothing changed or CONFIG is missing.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Before 0.3.21 Vikunja registered one plain server, todos, keyed by TODOS_KEY.
LEGACY = (("todos-", "todos"),)


def sanitize(name):
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def parse_args(args):
    """({prefix: bare pins}, names to keep)."""
    bare, keep = {}, set()
    for arg in args:
        if "=" in arg:
            prefix, pins = arg.split("=", 1)
            bare[prefix] = {p for p in pins.split(",") if p}
        else:
            keep.add(arg)
    return bare, keep


def reconcile(cfg_path: str, args: list[str]) -> list[str]:
    """Apply the reconcile to cfg_path and return the lines to print."""
    from profile_config import load, save

    bare, keep = parse_args(args)
    if not bare:
        return []
    try:
        config = load(cfg_path)
    except FileNotFoundError:
        return []
    servers = config.get("mcp_servers")
    if not isinstance(servers, dict):
        servers = {}
    prefixes = tuple(bare)
    ours = sorted(k for k in servers if isinstance(k, str) and k.startswith(prefixes))
    removed = [k for k in ours if k not in keep]
    for key in removed:
        del servers[key]
    # A legacy server's instances replace it, so the old entry goes with its
    # key (below), but only once an instance is kept for this profile. Until
    # migrate has stored instance main, the old entry stays and keeps Hermes'
    # todo tools working.
    legacy_pairs = [(prefix, old) for prefix, old in LEGACY if prefix in bare]
    replaced = [old for prefix, old in legacy_pairs if any(k.startswith(prefix) for k in keep)]
    legacy = [old for old in replaced if old in servers]
    for key in legacy:
        del servers[key]
    # Legacy servers that stay, with the prefix that would replace them.
    legacy_kept = [(prefix, old) for prefix, old in legacy_pairs if old in servers]

    # Pins of servers that are gone: mcp__crm_<slug>__* (Hermes' tool names) and
    # the mcp__crm-<slug>__* form earlier builds wrote, which never matched.
    kept_prefixes = tuple(p for s in keep for p in (f"mcp__{sanitize(s)}__", f"mcp__{s}__"))
    unpinned = 0
    tool_search = ((config.get("tools") or {}).get("tool_search") or {})
    pins = tool_search.get("always_include")
    if isinstance(pins, list):
        left = {
            p: any(k.startswith(p) for k in servers) or any(p == lp for lp, _ in legacy_kept)
            for p in prefixes
        }

        def stale(name):
            if not isinstance(name, str):
                return False
            if any(name.startswith((f"mcp__{sanitize(o)}__", f"mcp__{o}__")) for _, o in legacy_kept):
                return False
            for p in prefixes:
                if name.startswith((f"mcp__{sanitize(p)}", f"mcp__{p}")):
                    return not name.startswith(kept_prefixes)
            return any(not left[p] and name in bare[p] for p in prefixes)

        kept_pins = [p for p in pins if not stale(p)]
        unpinned = len(pins) - len(kept_pins)
        tool_search["always_include"] = kept_pins

    if removed or unpinned or legacy:
        save(cfg_path, config)
    out = []
    if unpinned:
        out.append(f"Removed {unpinned} stale add-on instance tool pins")
    if removed:
        out.append("Removed stale add-on instance MCP entries: " + ", ".join(removed))
    if legacy:
        out.append("Removed legacy add-on MCP entry: " + ", ".join(legacy))
    out += ["REMOVED " + key for key in removed]
    if "todos" in replaced:
        out.append("LEGACY TODOS_KEY")
    return out


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: instance_reconcile.py CONFIG [PREFIX=PIN,PIN...]... [NAME]...", file=sys.stderr)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    for line in reconcile(args[0], args[1:]):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
