#!/usr/bin/env python3
"""The parser behind addon-human.sh's addon_human: addon.sh --json lines on
stdin become "[PREFIX]" lines.

    addon_human.py PREFIX ACTION SLUG

Exits 0 when a done or error line was seen, 3 when none was.
"""

from __future__ import annotations

import json
import sys


def main(prefix: str, action: str, slug: str) -> int:
    seen = 0
    for line in sys.stdin:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("phase") == "done":
            seen = 1
            if action == "connect":
                mcp = ", ".join(m for m in d.get("mcp") or [] if isinstance(m, str))
                print("[%s] Connected %s%s" % (prefix, slug, "; Hermes entries: " + mcp if mcp else ""))
            else:
                print("[%s] Disconnected %s" % (prefix, slug))
            if isinstance(d.get("message"), str) and d["message"]:
                print("[%s] %s" % (prefix, d["message"]))
        elif d.get("phase") == "error":
            seen = 1
            print("[%s] ERROR: %s (%s)" % (prefix, d.get("message") or "addon.sh failed", d.get("error")), file=sys.stderr)
    return 0 if seen else 3


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
