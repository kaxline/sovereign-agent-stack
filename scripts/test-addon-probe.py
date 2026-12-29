#!/usr/bin/env python3
"""Checks for the add-on connection probe (scripts/lib/addon_probe.py).

It runs in the pinned Hermes image with no network, as addon.sh runs it: the
driver starts scripts/lib/fake_mcp_server.py on 127.0.0.1 and runs
``python3 -I /stack/addon_probe.py`` once per case. Each run must print one
protocol line and nothing else, with no token and no tool output in it.
"""

from __future__ import annotations

import socketserver
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import serve_self_signed, soft_skip  # noqa: E402

import hermes_image  # noqa: E402

IMAGE_DRIVER = r'''
import json, os, subprocess, sys, time

import fake_mcp_server as fake
from testkit import Checks, free_port

checks = Checks()
TOKEN_RO, TOKEN_RW = "tok-ro-3f9a1c7e", "tok-rw-8b2d6e4a"


def levels(url, *names):
    tokens = {"ro": TOKEN_RO, "rw": TOKEN_RW}
    return {n: {"url": url, "headers": {"Authorization": "Bearer " + tokens[n]}} for n in names or ("ro", "rw")}


def probe(case, url, *, names=(), base="", check=None, script=None, errors=(), timeout=None, request=None, raw=None):
    """Runs the probe and returns its line, after the checks every case shares."""
    request = request or {"id": "demo", "slug": "main", "base": base or url.removesuffix("/mcp"),
                          "values": {"zone": "example"}, "levels": levels(url, *names),
                          "check": check, "script": script, "errors": list(errors)}
    env = dict(os.environ)
    if timeout is not None:
        env["ADDON_PROBE_TIMEOUT"] = str(timeout)
    start = time.monotonic()
    out = subprocess.run(["python3", "-I", "/stack/addon_probe.py"], input=json.dumps(request) if raw is None else raw,
                         capture_output=True, text=True, env=env, timeout=60)
    took = time.monotonic() - start
    text = out.stdout + out.stderr
    for secret in (TOKEN_RO, TOKEN_RW, fake.TOOL_TEXT, "Traceback"):
        checks.expect(secret not in text, f"{case}: {secret} in the output: {text}")
    checks.expect(took < 20, f"{case}: took {took:.1f}s")
    checks.expect(out.stderr == "", f"{case}: stderr: {out.stderr}")
    lines = out.stdout.splitlines()
    if not checks.expect(len(lines) == 1, f"{case}: not one line: {out.stdout!r}"):
        return {}
    line = json.loads(lines[0])
    checks.expect(out.returncode == (0 if line["phase"] == "done" else 1), f"{case}: exit {out.returncode}")
    return line


def error_is(case, line, name, *words):
    checks.expect(line.get("phase") == "error" and line.get("error") == name, f"{case}: {line}, expected {name}")
    for word in words:
        checks.expect(word in line.get("message", ""), f"{case}: message lacks {word!r}: {line}")


def methods(server, token):
    return [r["body"]["method"] for r in server.requests
            if r["headers"].get("authorization") == "Bearer " + token]


# The default check: one initialize and one tools/list per level, then the
# read tool on the read-write server.
for mode in ("ok", "sse", "session"):
    server = fake.start(mode)
    line = probe(mode, server.url)
    checks.expect(line == {"phase": "done", "result": {}, "writeIncludes": []}, f"{mode}: {line}")
    for token in (TOKEN_RO, TOKEN_RW):
        checks.expect(methods(server, token) == ["initialize", "notifications/initialized", "tools/list"],
                      f"{mode}: requests {methods(server, token)}")
    server = fake.start(mode)
    line = probe(f"{mode} with a tool", server.url, check={"tool": "list_things", "arguments": {"limit": 1}})
    checks.expect(line.get("phase") == "done", f"{mode} with a tool: {line}")
    calls = [r for r in server.requests if r["body"]["method"] == "tools/call"]
    checks.expect(len(calls) == 1 and calls[0]["headers"]["authorization"] == "Bearer " + TOKEN_RW
                  and calls[0]["body"]["params"] == {"name": "list_things", "arguments": {"limit": 1}},
                  f"{mode}: tool calls {calls}")

server = fake.start("ok")
line = probe("read key only", server.url, names=("ro",), check={"tool": "list_things"})
checks.expect(line.get("phase") == "done" and methods(server, TOKEN_RO)[-1] == "tools/call", f"read key only: {line}")

for mode, name in (("401", "login_refused"), ("403", "no_access"), ("404", "no_mcp"), ("405", "no_mcp"),
                   ("not_json", "no_mcp")):
    server = fake.start(mode)
    line = probe(mode, server.url + "?key=query-part")
    error_is(mode, line, name)
    checks.expect(len(server.requests) == 1, f"{mode}: {len(server.requests)} requests")
    checks.expect("query-part" not in line.get("message", ""), f"{mode}: query in the message: {line}")
    if name == "no_mcp":
        error_is(mode, line, name, server.url)

target = fake.start("ok")
server = fake.start("redirect", location=target.url + "/elsewhere?next=1")
line = probe("redirect", server.url)
error_is("redirect", line, "server_unreachable", target.url.removesuffix("/mcp"))
checks.expect("elsewhere" not in line.get("message", ""), f"redirect: path in the message: {line}")
checks.expect(len(server.requests) == 1 and not target.requests, f"redirect: target got {target.requests}")

server = fake.start("paged")
line = probe("paged", server.url, names=("ro",))
checks.expect(line.get("phase") == "done" and methods(server, TOKEN_RO).count("tools/list") == len(fake.TOOLS),
              f"paged: {line}")

# A key that turns up in a URL or a redirect's target is left out of the message.
server = fake.start("redirect", location=f"https://{TOKEN_RW}.invalid/x")
error_is("key in Location", probe("key in Location", server.url), "server_unreachable")
server = fake.start("404")
error_is("key in URL", probe("key in URL", f"{server.url}/{TOKEN_RO}?k={TOKEN_RW}"), "no_mcp")

for mode in ("hang", "trickle"):
    server = fake.start(mode)
    start = time.monotonic()
    error_is(mode, probe(mode, server.url, timeout=1), "timeout")
    checks.expect(time.monotonic() - start < 8, f"{mode}: the run outlived ADDON_PROBE_TIMEOUT")
    checks.expect(len(server.requests) == 1, f"{mode}: {len(server.requests)} requests")

error_is("refused port", probe("refused port", f"http://127.0.0.1:{free_port()}/mcp"), "server_unreachable")
error_is("unknown host", probe("unknown host", "http://no-such-host.invalid/mcp"), "server_unreachable")


def script(name, body):
    path = f"/tmp/{name}/check.py"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as out:
        out.write(body)
    return path


server = fake.start("tool_error")
error_is("tool_error", probe("tool_error", server.url, check={"tool": "list_things"}), "check_failed", "list_things")

server = fake.start("tool_error")
line = probe("allow_error", server.url, script=script(
    "allow", "def check(server, values):\n"
             "    return {'result': {'length': len(server.call('get_thing', allow_error=True))}}\n"))
checks.expect(line.get("result") == {"length": len(fake.TOOL_TEXT)}, f"allow_error: {line}")
error_is("error not allowed", probe("error not allowed", server.url, script=script(
    "strict", "def check(server, values):\n    server.call('get_thing')\n")), "check_failed", "get_thing")

if os.path.exists("/certs/cert.pem"):
    server = fake.start("ok", cert_dir="/certs")
    error_is("self-signed", probe("self-signed", server.url), "certificate_untrusted")
    checks.expect(not server.requests, f"self-signed: requests {server.requests}")
    os.environ["SSL_CERT_FILE"] = "/certs/cert.pem"
    line = probe("trusted certificate", server.url)
    checks.expect(line.get("phase") == "done", f"trusted certificate: {line}")
    del os.environ["SSL_CERT_FILE"]


# check.py.
server = fake.start("ok")
line = probe("check.py", server.url, errors=["old_version"], script=script("full", """
import os, sys

def check(server, values):
    print("noise", values)
    print("noise", file=sys.stderr)
    os.system("echo noise; echo noise >&2")
    assert server.level("ro") is not server and server.level("rw") is server and server.level("x") is None
    assert server.post("/api/nothing", {"a": 1}) == 404
    text = server.call("get_thing")
    assert server.tools() == server.tools()
    return {"result": {"version": server.get("api/config")["version"], "zone": values["zone"],
                       "length": len(text), "ok": True},
            "write_includes": [{"key": "locks", "label": "locks", "count": 0}]}
"""))
checks.expect(line == {"phase": "done", "result": {"version": "1.2.3", "zone": "example",
                                                   "length": len(fake.TOOL_TEXT), "ok": True},
                       "writeIncludes": [{"key": "locks", "label": "locks", "count": 0}]}, f"check.py: {line}")
checks.expect([r["body"]["method"] for r in server.requests if r["body"] and "method" in r["body"]].count("tools/list")
              == 1, "check.py: tools/list sent twice")

REFUSE = "def check(server, values):\n    raise server.refuse(%r, 'Version 2 is needed; key ' + %r)\n"
server = fake.start("ok")
line = probe("listed name", server.url, errors=["old_version"],
             script=script("listed", REFUSE % ("old_version", TOKEN_RW)))
error_is("listed name", line, "old_version", "Version 2 is needed")
error_is("unlisted name", probe("unlisted name", server.url, errors=["old_version"],
                                script=script("unlisted", REFUSE % ("made_up", TOKEN_RW))), "check_failed")

error_is("exception", probe("exception", server.url, script=script(
    "raises", f"def check(server, values):\n    raise ValueError({TOKEN_RW!r})\n")), "check_failed", "ValueError")
error_is("exit", probe("exit", server.url, script=script(
    "exits", f"def check(server, values):\n    raise SystemExit({TOKEN_RW!r})\n")), "check_failed")
error_is("import error", probe("import error", server.url, script=script("broken", "def check(\n")), "check_failed")
error_is("blocking check.py", probe("blocking check.py", server.url, timeout=1, script=script(
    "blocks", "import time\ndef check(server, values):\n    time.sleep(60)\n")), "timeout")

for case, returned in (("negative count", {"write_includes": [{"key": "a", "label": "a", "count": -1}]}),
                       ("text count", {"write_includes": [{"key": "a", "label": "a", "count": "2"}]}),
                       ("bool count", {"write_includes": [{"key": "a", "label": "a", "count": True}]}),
                       ("result not a dict", {"result": ["Kitchen"]}),
                       ("key in the result", {"result": {"version": TOKEN_RW}}),
                       ("includes not a list", {"write_includes": {"key": "a"}}),
                       ("no dict", None)):
    line = probe(case, server.url, script=script(case.replace(" ", "-"),
                                                 f"def check(server, values):\n    return {returned!r}\n"))
    error_is(case, line, "check_failed")

# A result keeps flat values only, as a hook's result does.
line = probe("flat result", server.url, script=script(
    "flat", "def check(server, values):\n    return {'result': {'n': 2, 'names': ['Kitchen'], 'x': float('nan')}}\n"))
checks.expect(line.get("result") == {"n": 2}, f"flat result: {line}")

# A header changed before a call goes on every request of that session.
server = fake.start("session")
line = probe("changed header", server.url, script=script("headers", """
def check(server, values):
    server.headers["X-Demo-Url"] += "#check-1"
    server.call("get_thing")
    server.tools()
    assert server.level("ro").headers["X-Demo-Url"].endswith("/dav")
    return {}
"""), request={"id": "demo", "slug": "main", "base": server.url, "values": {},
               "levels": {n: {"url": server.url, "headers": {"Authorization": "Bearer " + t,
                                                              "X-Demo-Url": "https://example.com/dav"}}
                          for n, t in (("ro", TOKEN_RO), ("rw", TOKEN_RW))},
               "check": None, "script": "/tmp/headers/check.py", "errors": []})
checks.expect(line.get("phase") == "done", f"changed header: {line}")
checks.expect(len(server.requests) == 4 and all(r["headers"].get("x-demo-url") == "https://example.com/dav#check-1"
                                               for r in server.requests),
              f"changed header: {[r['headers'].get('x-demo-url') for r in server.requests]}")

# post() returns any status, and never follows a redirect.
for mode, status in (("401", 401), ("redirect", 307), ("ok", 404)):
    server = fake.start(mode, location=target.url)
    line = probe(f"post {mode}", server.url, script=script(
        f"post{mode}", "def check(server, values):\n    return {'result': {'status': server.post('/api/x', {})}}\n"))
    checks.expect(line.get("result") == {"status": status}, f"post {mode}: {line}")
checks.expect(not target.requests, f"post: the redirect target got {target.requests}")

# check.py can import Hermes' modules, and TLS trust is Hermes' own.
line = probe("hermes path", fake.start("ok").url, script=script(
    "path", "import hermes_yaml, sys\ndef check(server, values):\n"
            "    return {'result': {'ssl': 'agent.ssl_verify' in sys.modules}}\n"))
checks.expect(line.get("result") == {"ssl": True}, f"hermes path: {line}")

# A check.py that swallows every exception still ends at the limit.
error_is("swallowed timeout", probe("swallowed timeout", fake.start("hang").url, timeout=1, script=script(
    "swallows", "import time\ndef check(server, values):\n    try:\n        server.tools()\n"
                "    except BaseException:\n        pass\n    time.sleep(60)\n")), "timeout")

# Non-secret settings are public, in headers as in values: a result or a label
# may hold them. A key may not, and neither may what a setting's URL carries.
USER, DAV = "alice-example", "https://example.com/dav"
server = fake.start("ok")


def public(case, returned, url=DAV):
    path = script(case.replace(" ", "-"), "def check(server, values):\n"
                  "    server.tools()\n"
                  "    server.headers['X-Demo-Other'] = values['user']\n"
                  "    server.call('get_thing')\n"
                  f"    return {returned!r}\n")
    headers = {"Authorization": "Bearer " + TOKEN_RO, "X-Demo-User": USER, "X-Demo-Url": url}
    return probe(case, server.url, request={
        "id": "demo", "slug": "main", "base": server.url, "values": {"user": USER, "url": url},
        "levels": {"ro": {"url": server.url, "headers": headers}},
        "check": None, "script": path, "errors": []})


line = public("public values", {"result": {USER: DAV, "note": "for " + USER},
                                "write_includes": [{"key": USER, "label": DAV, "count": 1}]})
checks.expect(line == {"phase": "done", "result": {USER: DAV, "note": "for " + USER},
                       "writeIncludes": [{"key": USER, "label": DAV, "count": 1}]}, f"public values: {line}")
# A result or includes field name isn't searched, whatever the keys are.
request = {"id": "demo", "slug": "main", "base": server.url, "values": {},
           "levels": {"ro": {"url": server.url, "headers": {"X-Demo-Key": "label"}}},
           "check": None, "errors": [], "script": script(
               "fields", "def check(server, values):\n"
                         "    return {'write_includes': [{'key': 'a', 'label': 'b', 'count': 0}]}\n")}
line = probe("field names", server.url, request=request)
checks.expect(line.get("phase") == "done", f"field names: {line}")
for case, returned in (("key in a value", {"result": {"a": "x " + TOKEN_RO}}),
                       ("key as a result key", {"result": {TOKEN_RO: 1}}),
                       ("key in a label", {"write_includes": [{"key": "a", "label": TOKEN_RO, "count": 0}]}),
                       ("key in an include key", {"write_includes": [{"key": TOKEN_RO, "label": "a", "count": 0}]})):
    error_is(case, public(case, returned), "check_failed", "key")
for case, url in (("url password", "https://u:pw-7c41d9@example.com/dav"),
                  ("url query", "https://example.com/dav?k=pw-7c41d9")):
    line = public(case, {"result": {"a": "pw-7c41d9"}}, url)
    error_is(case, line, "check_failed", "key")

request = {"id": "demo", "slug": "main", "base": server.url, "values": {},
           "levels": {"ro": {"url": server.url, "headers": {"X-Password": TOKEN_RO + "\ud800"}}},
           "check": None, "script": None, "errors": []}
error_is("lone surrogate", probe("lone surrogate", server.url, request=request), "check_failed")

for case, raw in (("not JSON", "{" + TOKEN_RO), ("empty request", "{}"), ("not an object", "[1]")):
    error_is(case, probe(case, server.url, raw=raw), "check_failed")

server = fake.start("rpc_error")
error_is("JSON-RPC error", probe("JSON-RPC error", server.url), "check_failed", "initialize")
checks.expect(len(server.requests) == 1, f"JSON-RPC error: {len(server.requests)} requests")

# A redirect within the same server says so, and names nothing from Location.
server = fake.start("redirect", location="/mcp-elsewhere/")
line = probe("same origin redirect", server.url)
error_is("same origin redirect", line, "server_unreachable", "same server")
checks.expect("elsewhere" not in line.get("message", ""), f"same origin redirect: {line}")

# get() maps a status and a redirect like the MCP calls do.
GETS = "def check(server, values):\n    server.get('/api/config')\n"
for mode, name in (("401", "login_refused"), ("403", "no_access"), ("redirect", "server_unreachable"),
                   ("not_json", "check_failed")):
    server = fake.start(mode, location="https://elsewhere.invalid/x")
    error_is(f"get {mode}", probe(f"get {mode}", server.url, script=script("get", GETS)), name)

server = fake.start("ok")
request = {"id": "demo", "slug": "main", "base": server.url, "values": {},
           "levels": {"ro": {"url": server.url, "headers": {"X-Password": TOKEN_RO + "é"}}},
           "check": None, "script": None, "errors": []}
error_is("unsendable header", probe("unsendable header", server.url, request=request), "check_failed")

checks.finish("image ok")
'''


def main() -> None:
    tag = hermes_image.image_gate()
    if tag is None:
        return
    with tempfile.TemporaryDirectory() as tmp:
        # The image has no openssl, so the certificate is made here.
        with socketserver.TCPServer(("127.0.0.1", 0), socketserver.BaseRequestHandler) as server:
            if serve_self_signed(server, Path(tmp)) is None:
                soft_skip("certificate checks: no openssl")
        mounts = [(ROOT / "scripts" / "lib" / "fake_mcp_server.py", "/stack-lib/fake_mcp_server.py"),
                  (ROOT / "scripts" / "lib" / "addon_probe.py", "/stack/addon_probe.py"),
                  (tmp, "/certs")]
        Path(tmp).chmod(0o755)
        for pem in Path(tmp).glob("*.pem"):
            pem.chmod(0o644)  # a throwaway key the container's user must read
        hermes_image.run_driver(IMAGE_DRIVER, tag=tag, mounts=mounts, docker_args=("--network", "none"))


if __name__ == "__main__":
    main()
