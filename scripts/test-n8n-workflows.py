#!/usr/bin/env python3
"""The starter n8n workflows build valid JSON bodies from any input.

n8n pastes each {{ expression }} into a jsonBody as text, so a quote or a
newline in the value breaks the body unless the expression is JSON.stringify.
This reads the files and starts nothing.

  python3 scripts/test-n8n-workflows.py
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts/lib"))
from testkit import Checks  # noqa: E402

EXPR = re.compile(r"\{\{(.*?)\}\}", re.S)
c = Checks()
expressions = 0


def bodies(value):
    """Every jsonBody string under VALUE."""
    if isinstance(value, dict):
        for key, v in value.items():
            if key == "jsonBody" and isinstance(v, str):
                yield v
            else:
                yield from bodies(v)
    elif isinstance(value, list):
        for v in value:
            yield from bodies(v)


for path in sorted((ROOT / "n8n/demo-data/workflows").glob("*.json")):
    for body in bodies(json.loads(path.read_text(encoding="utf-8"))):
        found = [e.strip() for e in EXPR.findall(body)]
        expressions += len(found)
        for e in found:
            c.expect(e.startswith("JSON.stringify(") and e.endswith(")"),
                     f"{path.name}: jsonBody expression goes through JSON.stringify: {e}")
        # With each expression replaced by a string holding a quote and a newline.
        filled = EXPR.sub(lambda _m: json.dumps('a "quoted"\nline'), body.removeprefix("="))
        try:
            json.loads(filled)
            valid = True
        except ValueError:
            valid = False
        c.expect(valid, f"{path.name}: jsonBody is valid JSON with a quote and a newline in its values")
c.expect(expressions > 0, "the workflows have jsonBody expressions to check")
c.finish("ok: starter workflows build valid JSON bodies")
