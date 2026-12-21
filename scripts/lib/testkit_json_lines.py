#!/usr/bin/env python3
"""The check behind testkit.sh's assert_json_lines.

    testkit_json_lines.py FILE [done|error]

Every line of FILE is a JSON object whose "phase" is setup, pull, done or
error, with exactly one done or error line and it last. With the second
argument, that last line's phase must equal it. Prints the reason and exits 1
otherwise.
"""

from __future__ import annotations

import json
import sys


def check(path: str, want: str) -> str:
    lines = open(path).read().split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        return "no lines"
    final = 0
    for n, line in enumerate(lines, 1):
        try:
            o = json.loads(line)
        except ValueError:
            return "line %d is not JSON: %s" % (n, line)
        if not isinstance(o, dict) or not isinstance(o.get("phase"), str):
            return "line %d has no string phase: %s" % (n, line)
        if o["phase"] not in ("setup", "pull", "done", "error"):
            return "line %d has phase %s" % (n, o["phase"])
        if o["phase"] in ("done", "error"):
            final += 1
            if n != len(lines):
                return "line %d is %s but is not last" % (n, o["phase"])
    if final != 1:
        return "want one done or error line, got %d" % final
    if want and json.loads(lines[-1])["phase"] != want:
        return "last line is %s, want %s" % (json.loads(lines[-1])["phase"], want)
    return ""


if __name__ == "__main__":
    problem = check(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "")
    if problem:
        print(problem)
        sys.exit(1)
