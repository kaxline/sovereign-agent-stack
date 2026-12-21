#!/usr/bin/env python3
"""Every manifest key the validator accepts is named in docs/contracts/tools.md (AS-0465).

tools.md is the contract for a replacement add-on host, and addonspec.validate
rejects unknown keys, so a key the validator accepts and the table omits means
a manifest validates that the contract does not describe. Reviews found such
keys four times (AS-0062, AS-0091, AS-0186, AS-0196).

Every allowed key goes through `_unknown(obj, allowed, where)` in
scripts/lib/addonspec/validate.py. This walks those calls with `ast`, resolves
each `allowed` argument (a literal, a name set in rules.py, a union, a
`set(...)` or `{*A, "x"}`) to its string constants, drops the removed keys and
`unmanaged`, and fails for each key that tools.md never writes as a code span,
JSON key or `a.b` path part.

Host only: reads two source files and the doc.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "scripts/lib/addonspec"
DOC = "docs/contracts/tools.md"

# Accepted keys the table covers only inside a summary row, so no name of their
# own appears. Each is a sub-key of a `share` entry. Remove a key from here when
# the doc names it; the check fails for a baseline key that is documented.
BASELINE = {
    "create": "share.memberKeys.create: summarised by the `share` row's `memberKeys`",
    "list": "share.memberKeys.list: summarised by the `share` row's `memberKeys`",
    "revoke": "share.memberKeys.revoke: summarised by the `share` row's `memberKeys`",
    "query": "share.forward.query: summarised by the `share` row's `forward`",
    "methods": "share.forward.methods: summarised by the `share` row's `forward`",
}


def names(node: ast.AST, env: dict[str, ast.AST]) -> set[str]:
    """The string constants an `allowed` expression stands for."""
    if isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        out: set[str] = set()
        for e in node.elts:
            if isinstance(e, ast.Starred):
                out |= names(e.value, env)
            elif isinstance(e, ast.Constant) and isinstance(e.value, str):
                out.add(e.value)
        return out
    if isinstance(node, ast.Name):
        return names(env[node.id], env) if node.id in env else set()
    if isinstance(node, ast.BinOp):
        return names(node.left, env) | names(node.right, env)
    if isinstance(node, ast.Call):  # set(X), dict.keys-style wrappers: the first argument
        return names(node.args[0], env) if node.args else set()
    if isinstance(node, ast.Dict):
        return {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return set()


def accepted_keys() -> set[str]:
    env = {n.targets[0].id: n.value
           for n in ast.parse((SPEC / "rules.py").read_text()).body
           if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    keys: set[str] = set()
    for call in ast.walk(ast.parse((SPEC / "validate.py").read_text())):
        if (isinstance(call, ast.Call) and getattr(call.func, "id", "") == "_unknown"
                and len(call.args) >= 2):
            keys |= names(call.args[1], env)
    removed = names(env["REMOVED_FIELDS"], env) | names(env["REMOVED_SERVICE_FIELDS"], env)
    return keys - removed - {"unmanaged"}


def documented(key: str, doc: str) -> bool:
    return re.search(r"[`\"{.,] ?" + re.escape(key) + r"[`\":}=,]", doc) is not None


def main() -> None:
    checks = Checks()
    keys = accepted_keys()
    checks.expect(len(keys) > 50, f"found only {len(keys)} accepted keys: the _unknown walk in "
                                  "scripts/test-tools-md-fields.py no longer reads validate.py")
    doc = (ROOT / DOC).read_text()
    for key in sorted(keys):
        if key in BASELINE:
            checks.expect(not documented(key, doc),
                          f"{key} is now named in {DOC}: remove it from BASELINE in scripts/test-tools-md-fields.py")
        else:
            checks.expect(documented(key, doc),
                          f"{key} is accepted by addonspec.validate but missing from {DOC}'s manifest table")
    for key in sorted(set(BASELINE) - keys):
        checks.fail(f"{key} is in BASELINE but the validator no longer accepts it: remove it from "
                    "scripts/test-tools-md-fields.py")
    checks.finish(f"ok: {len(keys)} accepted manifest keys, all named in {DOC} "
                  f"({len(BASELINE)} summarised)")


if __name__ == "__main__":
    main()
