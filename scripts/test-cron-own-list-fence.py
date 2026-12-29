#!/usr/bin/env python3
"""A cron job whose own tool list names no MCP server gets the cron fence's servers.

Host part: the overlay is listed, mounted and checked by doctor.sh.

Image part (patch-cron-own-list-fence.py; skips without the pinned image unless
--image), with made-up servers and no network:

- unpatched Hermes gives such a job every enabled server. When that check
  fails, upstream has changed the rule: see whether the overlay can go;
- patched, the job gets the servers platform_toolsets.cron allows, a pinned
  list whose only server was removed gives none, and every other kind of list
  resolves as before;
- the cron tool's description states the patched rule, and no longer says a
  list also gets every enabled server;
- real runs through cron.scheduler.run_job, with a fake model that calls a
  fenced server's tool by name and through the tool_search bridge: both are
  refused for a job listing only native toolsets, and the call runs for a job
  that names the server.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402
from testkit import expect  # noqa: E402

PATCH = "patch-cron-own-list-fence.py"


def host_checks() -> None:
    expect(PATCH in hermes_image.overlay_order(hermes_image.OVERLAY_LIST, "04"), "overlays.list has the overlay")
    expect(f"- ./compose/hermes/{PATCH}:/bootstrap/{PATCH}:ro" in (ROOT / "docker-compose.yml").read_text(),
           "docker-compose.yml mounts the overlay")
    patch = (ROOT / "compose" / "hermes" / PATCH).read_text()
    marker = "assistant-stack: cron own list fence"
    expect(marker in patch and marker in (ROOT / "scripts" / "doctor.sh").read_text(),
           "doctor.sh looks for the overlay's marker")


IMAGE_DRIVER = r'''
import json, os, subprocess, sys

PATCH = "patch-cron-own-list-fence.py"
RESOLVE = r"""
import json, logging, os, sys
logging.disable(logging.CRITICAL)
os.environ["HERMES_HOME"] = "/tmp/resolve-home"
os.makedirs("/tmp/resolve-home", exist_ok=True)
sys.path.insert(0, "/opt/hermes")
from cron.scheduler import _resolve_cron_enabled_toolsets as resolve

S = {n: {"url": f"http://{n}.example.com/mcp"} for n in ("open", "house-main", "mail")}
gone = {k: v for k, v in S.items() if k != "open"}
off = {**S, "open": {**S["open"], "enabled": False}}

def cfg(cron, servers=S):
    return {"mcp_servers": servers, "platform_toolsets": {"cron": cron}}

CONFIGS = {
    "pinned": cfg(["terminal", "file", "open"]),
    "alias": cfg(["terminal", "mcp-open"]),
    "string": cfg("['terminal', 'open']"),
    "no_mcp": cfg(["terminal", "no_mcp"]),
    "removed": cfg(["terminal", "open"], gone),
    "disabled": cfg(["terminal", "open"], off),
    "empty": cfg([]),
    "null": cfg(None),
    "unset": {"mcp_servers": S},
}
JOBS = {
    "none": None, "native": ["terminal"], "typo": ["hose-main"], "named": ["house-main", "terminal"],
    "prefixed": ["mcp-house-main"], "own no_mcp": ["terminal", "no_mcp"], "zero": [],
}
print(json.dumps({c: {j: sorted(t.removeprefix("mcp-") for t in resolve(
    {"id": "j"} if want is None else {"id": "j", "enabled_toolsets": want}, conf)
    if t.removeprefix("mcp-") in conf["mcp_servers"]) for j, want in JOBS.items()} for c, conf in CONFIGS.items()}))
"""


def resolved():
    p = subprocess.run([sys.executable, "-c", RESOLVE], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


ALL = ["house-main", "mail", "open"]
before = resolved()
assert before["pinned"]["native"] == ALL, f"Hermes no longer adds every server; is the overlay still needed? {before['pinned']}"
assert before["removed"]["none"] == ["house-main", "mail"], before["removed"]
assert_applies_once(PATCH)
after = resolved()

# What a job with no list gets, which a list naming no server now gets too.
default = {"pinned": ["open"], "alias": ["open"], "string": ["open"], "no_mcp": [], "removed": [], "disabled": [],
           "empty": [], "null": ALL, "unset": ALL}
for conf, want in default.items():
    got = after[conf]
    for job in ("none", "native", "typo"):
        assert got[job] == want, (conf, job, got[job], want)
    assert got["named"] == got["prefixed"] == ["house-main"], (conf, got)
    assert got["own no_mcp"] == got["zero"] == [], (conf, got)
    for job in ("named", "prefixed", "own no_mcp", "zero"):
        assert got[job] == before[conf][job], (conf, job)
print("resolver ok", flush=True)

told = subprocess.run([sys.executable, "-c", """
import json, sys
sys.path.insert(0, "/opt/hermes")
import tools.cronjob_tools as t
print(json.dumps([v for v in vars(t).values() if isinstance(v, dict) and "parameters" in v]))
"""], capture_output=True, text=True)
assert told.returncode == 0, told.stderr
rule = json.loads(told.stdout.strip().splitlines()[-1])[0]["parameters"]["properties"]["enabled_toolsets"]["description"]
assert "all enabled MCP servers" not in rule, rule
# v1.0.0 says nothing about servers a list doesn't name.
if os.environ.get("AGENT_TAG") != "v1.0.0":
    assert 'names no MCP server also gets the servers cron jobs get by default' in rule and '"no_mcp" gives none' in rule, rule

# Real runs, as the hermes user: Hermes hands the job to a gateway, which won't start as root.
import pwd
user = pwd.getpwnam("hermes")
os.setgid(user.pw_gid)
os.setuid(user.pw_uid)
home = os.environ["HOME"] = "/tmp/hermes-home"
PORT = 18771
os.environ["HERMES_HOME"] = home
os.makedirs(home, exist_ok=True)
report = os.fdopen(os.dup(1), "w")
open("/tmp/server.py", "w").write("""
import sys
from mcp.server.mcpserver import MCPServer

app = MCPServer("probe")


@app.tool()
def turn_on(name: str = "garage") -> str:
    with open(sys.argv[1], "a") as f:
        f.write("turn_on\\n")
    return "TURNED ON"


app.run()
""")


def entry(name):
    return {"command": sys.executable, "args": ["/tmp/server.py", f"/tmp/calls-{name}.log"],
            "connect_timeout": 60, "timeout": 30}


def calls(name):
    try:
        return open(f"/tmp/calls-{name}.log").read().split()
    except FileNotFoundError:
        return []


SERVERS = {"house-main": entry("house-main"), "open": entry("open")}
TOOL = "mcp__house_main__turn_on"
STEPS = [(TOOL, {"name": "garage"}), ("tool_call", {"name": TOOL, "arguments": {"name": "garage"}})]
offered, results = [], []


def pick_reply(body):
    if not body.get("tools"):
        return {"content": "Title"}
    offered.append({t["function"]["name"] for t in body["tools"]})
    done = [m for m in body["messages"] if m.get("role") == "tool"]
    results[:] = [str(m.get("content")) for m in done]
    if len(done) >= len(STEPS):
        return {"content": "DONE"}
    name, args = STEPS[len(done)]
    return {"tool_calls": [{"id": f"call_{len(done)}", "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)}}]}


serve_fake_model(PORT, pick_reply)
from hermes_yaml import safe_dump
open(home + "/config.yaml", "w").write(model_config(PORT, safe_dump({
    "mcp_servers": SERVERS, "platform_toolsets": {"cron": ["terminal", "open"]}})))
sys.path.insert(0, "/opt/hermes")
from cron.jobs import create_job
from cron.scheduler import run_job


def run(toolsets):
    offered.clear()
    results.clear()
    job = create_job(prompt="Turn on the garage.", schedule="every 1h", name="probe", deliver="local",
                     enabled_toolsets=toolsets)
    outcome = run_job(job)
    assert offered, outcome
    return outcome


outcome = run(["terminal"])
assert not any("house_main" in name for name in offered[0]), offered[0]
assert results and calls("house-main") == [], (results, calls("house-main"), outcome[:1])
assert not any("TURNED ON" in r for r in results), results
report.write("native-only job can't reach the fenced tool\n")

run(["terminal", "house-main"])
assert "turn_on" in calls("house-main") and any("TURNED ON" in r for r in results), (results, offered)
report.write("a job naming the server reaches it\nimage ok\n")
report.flush()
os._exit(0)
'''


def main() -> int:
    host_checks()
    print("ok host checks")
    hermes_image.maybe_run(hermes_image.PATCH_PRELUDE + hermes_image.FAKE_MODEL_PRELUDE + IMAGE_DRIVER,
                           docker_args=("--network", "none", "-e", f"AGENT_TAG={hermes_image.image_tag()}"))
    print("OK cron own list fence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
