#!/usr/bin/env python3
"""Checks for read tools on untrusted MCP entries (patch-mcp-read-tools.py, Boundary CR 0059 R1).

Host part is stdlib-only: which list counts (managed ``trust`` wins) and what a malformed list
means. With the pinned Hermes image present (or --image), the patch is applied twice
(idempotent), then a client drives ``prompt.submit`` through the dashboard socket's dispatcher
while a fake model calls tools on a stdio MCP server registered twice, both ``trust: untrusted``:
``cal-read`` with ``read_tools: [caldav_get_events, no_such_tool]`` and ``cal-plain`` without
the key.

- ``caldav_get_events`` on ``cal-read`` sends no ``approval`` request and runs;
- ``caldav_create_event`` on ``cal-read`` still asks, and a deny keeps it from running;
- ``caldav_get_events`` on ``cal-plain`` asks, as Hermes v1.0.0 does;
- in a cron context the listed read runs and the unlisted write is declined.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compose" / "hermes"))
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect  # noqa: E402

import hermes_image  # noqa: E402
import mcp_read_tools as mrt  # noqa: E402


def test_entry_read_tools() -> None:
    listed = {"trust": "untrusted", "read_tools": ["caldav_get_events", "caldav_list_calendars"]}
    expect(mrt.entry_read_tools(listed, None) == {"caldav_get_events", "caldav_list_calendars"}, "native list")
    expect(mrt.entry_read_tools({"trust": "untrusted"}, None) == frozenset(), "no key, no list")
    expect(mrt.entry_read_tools(None, None) == frozenset(), "no entry")
    expect(mrt.entry_read_tools({"read_tools": "caldav_get_events"}, None) == frozenset(),
           "a string is not a list (no substring matches)")
    expect(mrt.entry_read_tools({"read_tools": ["a", 3, None, {"b": 1}]}, None) == {"a"}, "non-strings dropped")
    managed = {"trust": "untrusted"}
    expect(mrt.entry_read_tools(listed, managed) == frozenset(), "a managed trust ignores the user's list")
    expect(mrt.entry_read_tools(listed, {"trust": "untrusted", "read_tools": ["x"]}) == {"x"}, "managed list")
    expect(mrt.entry_read_tools(listed, {"read_tools": ["x"]}) == {"caldav_get_events", "caldav_list_calendars"},
           "a managed entry without trust leaves the user's entry in charge")


IMAGE_DRIVER = r'''
import json, os, sys, threading, time

MARKER = "# assistant-stack: mcp read tools"
home = "/tmp/hermes-home"
PORT = 18769
os.environ["HERMES_HOME"] = home
os.makedirs(home, exist_ok=True)
for want in ("patched", "already applied"):
    out = run_patches(("patch-mcp-read-tools.py",))["patch-mcp-read-tools.py"]
    assert want in out, out
assert open("/opt/hermes/tools/mcp/policy.py").read().count(MARKER) == 1, "one gate block"

report = os.fdopen(os.dup(1), "w")  # the gateway import points sys.stdout at stderr


def say(*a):
    print(*a, file=report, flush=True)


open("/tmp/cal_server.py", "w").write("""
import sys
from mcp.server.mcpserver import MCPServer

app = MCPServer("cal")
LOG = sys.argv[1]


def note(name):
    with open(LOG, "a") as f:
        f.write(name + "\\n")


@app.tool()
def caldav_get_events(calendar_name: str = "Work") -> str:
    note("caldav_get_events")
    return "EVENTS: standup 09:00"


@app.tool()
def caldav_create_event(summary: str) -> str:
    note("caldav_create_event")
    return "CREATED"


app.run()
""")


def entry(name, **extra):
    return {"command": sys.executable, "args": ["/tmp/cal_server.py", f"/tmp/calls-{name}.log"],
            "connect_timeout": 60, "timeout": 30, "trust": "untrusted", **extra}


def calls(name):
    try:
        return open(f"/tmp/calls-{name}.log").read().split()
    except FileNotFoundError:
        return []


SERVERS = {"cal-read": entry("cal-read", read_tools=["caldav_get_events", "no_such_tool"]),
           "cal-plain": entry("cal-plain")}
current = {"server": "", "tool": "", "id": ""}
turns, results = [], []


def pick_reply(body):
    if not body.get("tools"):
        return {"content": "Title"}
    turns.append(body)
    msgs = body.get("messages", [])
    if msgs and msgs[-1].get("role") == "tool" and msgs[-1].get("tool_call_id") == current["id"]:
        results.append(str(msgs[-1].get("content")))
        return {"content": "DONE"}
    slug, tool = current["server"].replace("-", "_"), current["tool"]
    names = [t["function"]["name"] for t in body["tools"]]
    name = next((n for n in names if slug in n and n.endswith(tool)), None)
    assert name, (current, names)
    return {"tool_calls": [{"id": current["id"], "type": "function",
                            "function": {"name": name, "arguments": "{}" if "get" in tool else '{"summary": "X"}'}}]}


serve_fake_model(PORT, pick_reply)
try:
    from hermes_yaml import safe_dump as yaml_dump
except ImportError:
    from yaml import safe_dump as yaml_dump
open(home + "/config.yaml", "w").write(model_config(PORT, yaml_dump({"mcp_servers": SERVERS, "tools": {"tool_search": {"enabled": False}}})))

sys.path.insert(0, "/opt/hermes")
from tui_gateway import server, server_requests  # noqa: E402
sys.stdout = sys.stderr
from tools.mcp_tool_discovery import register_mcp_servers  # noqa: E402
register_mcp_servers(SERVERS)

# The client: records every approval request and denies it.
asked = []


def send_async(method, sid, params, on_result, *a, **kw):
    asked.append((method, dict(params)))
    threading.Thread(target=lambda: (time.sleep(0.2), on_result({"choice": "deny"})), daemon=True).start()
    return lambda *a, **kw: None


server_requests.send_async = send_async
sid = server.handle_request({"id": 1, "method": "session.create", "params": {}})["result"]["session_id"]


def run_turn(index, srv, tool):
    current.update(server=srv, tool=tool, id=f"call_{index}")
    before = len(results)
    resp = server.handle_request({"id": 2, "method": "prompt.submit", "params": {"session_id": sid, "text": "go"}})
    assert resp.get("result", {}).get("status") == "streaming", resp
    deadline = time.time() + 90
    while time.time() < deadline:
        if len(results) > before and not (server._sessions.get(sid) or {}).get("running"):
            time.sleep(0.3)
            return results[-1]
        time.sleep(0.1)
    raise AssertionError(f"turn {index} did not finish")


def approvals():
    return [p for m, p in asked if m == "approval"]


out = run_turn(0, "cal-read", "caldav_get_events")
assert not approvals(), asked
assert "EVENTS: standup" in out and calls("cal-read") == ["caldav_get_events"], (out, calls("cal-read"))
say("listed read runs without an approval request")

out = run_turn(1, "cal-read", "caldav_create_event")
assert len(approvals()) == 1 and "caldav_create_event" in approvals()[0]["command"], asked
assert "did not approve" in out and calls("cal-read") == ["caldav_get_events"], (out, calls("cal-read"))
say("unlisted write on the same entry still asks")

out = run_turn(2, "cal-plain", "caldav_get_events")
assert len(approvals()) == 2 and "caldav_get_events" in approvals()[1]["command"], asked
assert "did not approve" in out and calls("cal-plain") == [], (out, calls("cal-plain"))
say("entry without read_tools asks, as in v1.0.0")

# A cron run: nobody can answer, approvals.cron_mode defaults to deny.
os.environ["HERMES_CRON_SESSION"] = "1"
from tools.mcp import handlers as h  # noqa: E402
n = len(asked)
read = h._make_tool_handler("cal-read", "caldav_get_events", 30)({})
assert "EVENTS: standup" in read, read
write = h._make_tool_handler("cal-read", "caldav_create_event", 30)({"summary": "X"})
assert "did not approve" in write, write
assert calls("cal-read") == ["caldav_get_events", "caldav_get_events"], calls("cal-read")
assert len(asked) == n, asked[n:]
say("cron: listed read runs, unlisted write declined")
say("image ok")
report.flush()
os._exit(0)
'''


def main() -> None:
    test_entry_read_tools()
    print("ok")
    hermes_image.maybe_run(hermes_image.PATCH_PRELUDE + hermes_image.FAKE_MODEL_PRELUDE + IMAGE_DRIVER)


if __name__ == "__main__":
    main()
