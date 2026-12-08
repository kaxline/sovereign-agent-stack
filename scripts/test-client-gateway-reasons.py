#!/usr/bin/env python3
"""Every error reason the client gateway can send has a row in ACP.md's Errors
table, and every row names a reason in the code. Reads source only."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

from testkit import Checks  # noqa: E402

GATEWAY = ROOT / "compose" / "client-gateway"


def code_reasons() -> set[str]:
    """Literal reasons passed to AcpError() and error_obj(), and the ones in the
    Hermes error TABLE."""
    found: set[str] = set()
    for path in (GATEWAY / "client_gateway").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("AcpError", "error_obj"):
                args = node.args[2:3] + [k.value for k in node.keywords if k.arg == "reason"]
            elif isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "TABLE":
                args = [v.elts[1] for v in node.value.values]
            else:
                continue
            found.update(a.value for a in args if isinstance(a, ast.Constant) and isinstance(a.value, str))
    return found


def documented_reasons() -> set[str]:
    section = (GATEWAY / "ACP.md").read_text().partition("\n## Errors\n")[2].partition("\n## ")[0]
    return set(re.findall(r"^\| `([a-z_]+)` \|", section, re.MULTILINE))


def main() -> None:
    c = Checks()
    code, doc = code_reasons(), documented_reasons()
    # One from each source, so a parser that stops matching fails here.
    c.expect({"session_not_open", "duplicate_request_id", "session_busy"} <= code, f"reasons found in code: {sorted(code)}")
    c.expect(not code - doc, f"reasons missing from ACP.md's Errors table: {sorted(code - doc)}")
    c.expect(not doc - code, f"ACP.md reasons that the code no longer has: {sorted(doc - code)}")
    c.finish(f"ok: {len(code)} error reasons documented")


if __name__ == "__main__":
    main()
