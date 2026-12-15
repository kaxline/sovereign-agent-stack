#!/usr/bin/env python3
"""Container test for alias-mcp, the email-alias add-on's MCP server (needs
Docker).

Builds compose/alias-mcp, runs it locked down, and calls its tools over MCP's
HTTP transport with the X-Alias-* headers Hermes sends, against the stub
SimpleLogin and addy.io services in scripts/lib/fake_alias_service.py running
on the host. ALIAS_ALLOW_LOOPBACK=1 lets the container reach the stubs at
host.docker.internal; compose never sets it.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE / "lib") not in sys.path:
    sys.path.insert(0, str(HERE / "lib"))

import fake_alias_service  # noqa: E402
from testkit import Checks  # noqa: E402

KEY = "TESTKEY-alias-5f3a"
IMAGE = f"assistant-alias-mcp:test-{os.getpid()}"
NAME = f"alias-mcp-test-{os.getpid()}"
TOOLS = {"alias_create", "alias_list", "alias_disable"}
c = Checks()
results: list[str] = []


def rpc(port: int, method: str, params: dict, rid: int, headers: dict | None = None) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as resp:
        text = resp.read().decode()
    results.append(text)
    if text.lstrip().startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise AssertionError(f"no JSON-RPC answer to {method}: {text[:200]}")


def call(port: int, tool: str, args: dict, headers: dict) -> dict:
    out = rpc(port, "tools/call", {"name": tool, "arguments": args}, 9, headers)
    res = out.get("result") or {}
    if isinstance(res.get("structuredContent"), dict):
        sc = res["structuredContent"]
        return sc.get("result", sc) if set(sc) == {"result"} else sc
    for item in res.get("content") or []:
        if item.get("type") == "text":
            try:
                return json.loads(item["text"])
            except ValueError:
                return {"raw": item["text"]}
    return {"raw": out}


def headers_for(fake, key=KEY, url=None) -> dict:
    port = fake.url.rsplit(":", 1)[1]
    return {"X-Alias-Service": fake.service, "X-Alias-Url": url or f"http://host.docker.internal:{port}",
            "X-Alias-Key": key}


def wait_health(port: int) -> bool:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                return json.loads(r.read()).get("ok") is True
        except OSError:
            time.sleep(0.3)
    return False


def main() -> int:
    if shutil.which("docker") is None or subprocess.run(["docker", "info"], capture_output=True).returncode:
        print("SKIP alias-mcp container (needs Docker)")
        return 77
    built = subprocess.run(["docker", "build", "-q", "-t", IMAGE, str(ROOT / "compose" / "alias-mcp")],
                           capture_output=True, text=True)
    if built.returncode:
        c.fail(f"image build: {built.stderr[-800:]}")
        c.finish()
    atexit.register(subprocess.run, ["docker", "rmi", "-f", IMAGE], capture_output=True)
    fakes = {s: fake_alias_service.start(s, KEY) for s in ("simplelogin", "addy")}
    try:
        run = subprocess.run([
            "docker", "run", "-d", "--rm", "--name", NAME, "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--tmpfs", "/tmp",
            "--add-host", "host.docker.internal:host-gateway",
            "-e", "ALIAS_ALLOW_LOOPBACK=1", "-p", "127.0.0.1::8080", IMAGE], capture_output=True, text=True)
        if run.returncode:
            c.fail(f"container start: {run.stderr}")
            c.finish()
        port = int(subprocess.run(["docker", "port", NAME, "8080"], capture_output=True, text=True)
                   .stdout.strip().splitlines()[0].rsplit(":", 1)[1])
        c.expect(wait_health(port), "the server answers /health")

        init = rpc(port, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"}}, 1)
        c.expect("result" in init, f"initialize: {init}")
        listed = rpc(port, "tools/list", {}, 2)["result"]["tools"]
        names = {t["name"] for t in listed}
        c.expect(names == TOOLS, f"tools are exactly {sorted(TOOLS)}: {sorted(names)}")
        desc = " ".join(next((t.get("description", "") for t in listed if t["name"] == "alias_create"),
                             "").lower().split())
        c.expect("stop" in desc and "own address" in desc,
                 f"alias_create says to stop and never use the person's own address: {desc}")
        c.expect("which account" in desc, f"alias_create says to ask which account: {desc}")

        for service, fake in fakes.items():
            h = headers_for(fake)
            a = call(port, "alias_create", {"origin": "https://shop.example.com/signup"}, h)
            c.expect(a.get("address") and a.get("reused") is False, f"{service}: alias_create makes one: {a}")
            b = call(port, "alias_create", {"origin": "https://shop.example.com/"}, h)
            c.expect(b.get("id") == a.get("id") and b.get("reused") is True, f"{service}: second call reuses: {b}")
            lst = call(port, "alias_list", {}, h)
            c.expect([x["id"] for x in lst.get("aliases", [])] == [a.get("id")], f"{service}: alias_list: {lst}")
            own = fake.add_alias(note="the person's own alias")
            writes = len(fake.writes())
            d = call(port, "alias_disable", {"id": own["id"]}, h)
            c.expect(d.get("error") == "not_found" and len(fake.writes()) == writes,
                     f"{service}: alias_disable refuses a foreign alias: {d}")
            d = call(port, "alias_disable", {"id": a.get("id")}, h)
            c.expect(d.get("enabled") is False and not fake.alias(a["id"])["enabled"],
                     f"{service}: alias_disable turns the tool's alias off: {d}")
            e = call(port, "alias_create", {"origin": "https://shop.example.com/"}, headers_for(fake, key="wrong"))
            c.expect(e.get("error") == "login_refused", f"{service}: wrong key: {e}")
            e = call(port, "alias_create", {"origin": "https://shop.example.com/"},
                     headers_for(fake, url="http://10.0.0.5"))
            c.expect(e.get("error") == "bad_input", f"{service}: private url refused: {e}")
            e = call(port, "alias_create", {"origin": "not a url"}, h)
            c.expect(e.get("error") == "bad_input", f"{service}: bad origin: {e}")
            for key in ("X-Alias-Key", "X-Alias-Service"):
                missing = {k: v for k, v in h.items() if k != key}
                e = call(port, "alias_list", {}, missing)
                c.expect(e.get("error") == "bad_input", f"{service}: missing {key}: {e}")

        logs = subprocess.run(["docker", "logs", NAME], capture_output=True, text=True)
        c.expect(KEY not in logs.stdout + logs.stderr, "the key is not in the server's logs")
        c.expect(not any(KEY in r for r in results), "the key is in no tool result")
        c.expect("Traceback" not in "".join(results), "no traceback in tool results")
    finally:
        subprocess.run(["docker", "rm", "-f", NAME], capture_output=True)
        for f in fakes.values():
            f.stop()
    c.finish("ok: alias-mcp container")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
