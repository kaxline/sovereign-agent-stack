#!/usr/bin/env python3
"""Small readers the host scripts pipe JSON or URLs into.

    stdin_readers.py read-input KEY...   one JSON object on stdin -> shell
                                         assignments in_KEY=... (json-lines.sh jl_read_input)
    stdin_readers.py members             one JSON object on stdin -> its members
                                         without braces, "phase" dropped (vault.sh)
    stdin_readers.py budgets             budget.sh --json lines on stdin -> "ok\\tN\\tID"
                                         or "error\\tMESSAGE" (budget.sh)
    stdin_readers.py channel-id          a Buzz channel search result on stdin -> its
                                         channel_id (agent-attach-buzz.sh)
    stdin_readers.py dburl url|password  a database URL on stdin -> the URL without its
                                         password, or the decoded password

Run through stack_python -I, or python3 -I on the host. Standard library only.
"""

from __future__ import annotations

import json
import shlex
import sys
from urllib.parse import unquote, urlsplit, urlunsplit


def read_input(keys: list[str]) -> int:
    try:
        d = json.load(sys.stdin)
    except Exception:
        return 1
    if not isinstance(d, dict):
        return 1
    for k in keys:
        v = d.get(k)
        print("in_%s=%s" % (k, shlex.quote(v if isinstance(v, str) else "")))
    return 0


def members() -> int:
    try:
        d = json.load(sys.stdin)
    except ValueError:
        return 1
    if not isinstance(d, dict):
        return 1
    d.pop("phase", None)
    sys.stdout.write(json.dumps(d, separators=(",", ":"))[1:-1])
    return 0


def budgets() -> int:
    for line in sys.stdin:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("phase") == "done":
            b = [x for x in d.get("budgets") or [] if isinstance(x, dict)]
            print("ok\t%d\t%s" % (len(b), b[0].get("sync_id", "") if len(b) == 1 else ""))
            break
        if d.get("phase") == "error":
            print("error\t%s" % d.get("message", ""))
            break
    return 0


def channel_id() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        return 1
    data = json.loads(raw)
    if isinstance(data, list) and data:
        print(data[0].get("channel_id") or "")
    elif isinstance(data, dict):
        print(data.get("channel_id") or "")
    return 0


def dburl(part: str) -> int:
    u = urlsplit(sys.stdin.read().strip())
    if part == "password":
        sys.stdout.write(unquote(u.password or ""))
        return 0
    host = u.netloc.rpartition("@")[2]
    user = u.netloc.rpartition("@")[0].partition(":")[0] if "@" in u.netloc else ""
    netloc = (user + "@" if user else "") + host
    print(urlunsplit((u.scheme, netloc, u.path, u.query, u.fragment)))
    return 0


def main(argv: list[str]) -> int:
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "read-input":
        return read_input(args)
    if cmd == "members":
        return members()
    if cmd == "budgets":
        return budgets()
    if cmd == "channel-id":
        return channel_id()
    if cmd == "dburl" and args:
        return dburl(args[0])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
