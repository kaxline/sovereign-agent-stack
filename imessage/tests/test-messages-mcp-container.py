#!/usr/bin/env python3
"""Smoke test for the Messages MCP container (needs Docker).

Builds the image, runs it locked down (read-only root, no capabilities, the
index mounted read-only) against a synthetic index, lists and calls tools
over MCP's HTTP transport, reads /watermark, and checks that an outbox event
is forwarded to a signed webhook on the host.
"""

from __future__ import annotations

import atexit
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
for sub in ("lib", "mcp"):
    if str(SRC / sub) not in sys.path:
        sys.path.insert(0, str(SRC / sub))

import messages_index as mi  # noqa: E402
import messages_query as mq  # noqa: E402
import messages_watch as mw  # noqa: E402
import synthetic_messages as sm  # noqa: E402

# testkit.py is in scripts/lib; append so the imessage modules above win any name clash.
sys.path.append(str(Path(__file__).resolve().parents[2] / "scripts" / "lib"))
from testkit import expect, fail  # noqa: E402

# Per run, so runs from other checkouts never build over or remove this one.
IMAGE = f"assistant-messages-mcp:test-{os.getpid()}"
SECRET = "container-secret-0123456789abcdef"
TOOLS = {"messages_status", "messages_chats", "messages_search", "messages_conversation", "messages_get",
         "messages_triage_batch"}


class Hook(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        ts = self.headers.get("X-Webhook-Timestamp", "")
        good = hmac.compare_digest(
            hmac.new(SECRET.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest(),
            self.headers.get("X-Webhook-Signature-V2", ""))
        Hook.received.append({"ok": good, "event": json.loads(body)})
        self.send_response(202 if good else 401)
        self.end_headers()

    def log_message(self, *args):
        pass


def rpc(port: int, method: str, params: dict, rid: int) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", data=body, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        text = resp.read().decode()
    if text.lstrip().startswith("{"):
        return json.loads(text)
    for line in text.splitlines():  # server-sent events framing
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    fail(f"no JSON-RPC answer to {method}: {text[:200]}")
    return {}


def wait_health(port: int) -> dict | None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                return json.loads(r.read())
        except OSError:
            time.sleep(0.3)
    return None


def run_container(name: str, index_dir: Path, events: Path, env: list[str]) -> int:
    run = subprocess.run([
        "docker", "run", "-d", "--rm", "--name", name, "--user", f"{os.getuid()}:{os.getgid()}",
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--tmpfs", "/tmp",
        "-v", f"{index_dir}:/data/messages:ro", "-v", f"{events}:/data/messages-events",
        *[a for e in env for a in ("-e", e)], "-p", "127.0.0.1::8000", IMAGE],
        capture_output=True, text=True)
    expect(run.returncode == 0, f"container start: {run.stderr}")
    return int(subprocess.run(["docker", "port", name, "8000"], capture_output=True, text=True)
               .stdout.strip().rsplit(":", 1)[1])


def main() -> int:
    if shutil.which("docker") is None or subprocess.run(["docker", "info"], capture_output=True).returncode:
        print("SKIP Messages MCP container (needs Docker)")
        return 77
    built = subprocess.run(["docker", "build", "-q", "-f", str(SRC / "mcp" / "Dockerfile"), "-t", IMAGE, str(SRC)],
                           capture_output=True, text=True)
    expect(built.returncode == 0, f"image build: {built.stderr[-500:]}")
    atexit.register(subprocess.run, ["docker", "rmi", "-f", IMAGE], capture_output=True)

    with tempfile.TemporaryDirectory(prefix="msgmcp-container-") as tmp_name:
        tmp = Path(tmp_name)
        root = tmp / "synthetic-messages" / "store"
        sm.build(root)
        index_dir, events = tmp / "index", tmp / "events"
        cfg = tmp / "c.toml"
        cfg.write_text(f'store = "{root / "Messages"}"\nindex = "{index_dir / "index.sqlite"}"\n'
                       f'since = 2026-01-01\nchats = ["*"]\ncontacts = "{root / "AddressBook"}"\n')
        mi.run(mi.load_config(cfg))
        events.mkdir(mode=0o700)
        event = mw.test_event(mw.NotifyConfig(chats=["*"]))
        mw.write_outbox(events, event)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Hook)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        name = f"msgmcp-test-{os.getpid()}"
        hook_url = f"http://host.docker.internal:{server.server_port}/webhooks/messages"
        try:
            port = run_container(name, index_dir, events,
                                 [f"MESSAGES_WEBHOOK_URL={hook_url}", f"MESSAGES_WEBHOOK_SECRET={SECRET}"])
            health = wait_health(port)
            expect(health and health["index_present"], f"health: {health}")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/watermark", timeout=5) as r:
                mark = r.read().decode()
            expect(mark in ("none",) or mark.startswith("pending "), f"watermark: {mark}")

            init = rpc(port, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "smoke", "version": "1"}}, 1)
            expect("result" in init and "untrusted" in init["result"].get("instructions", ""),
                   "server instructions carry the untrusted notice")
            listed = rpc(port, "tools/list", {}, 2)
            names = {t["name"] for t in listed["result"]["tools"]}
            expect(names == TOOLS, f"tools: {sorted(names)}")
            found = rpc(port, "tools/call", {"name": "messages_search", "arguments": {"query": "ramen"}}, 3)
            payload = json.dumps(found["result"])
            expect(mq.TEXT_START in payload and "ramen" in payload, "a search through MCP returns wrapped text")

            deadline = time.monotonic() + 10
            while not Hook.received and time.monotonic() < deadline:
                time.sleep(0.2)
            expect(Hook.received and Hook.received[0]["ok"], f"forwarded with a valid signature: {Hook.received}")
            expect(Hook.received[0]["event"]["id"] == event["id"], "the forwarded event is the outbox event")
            time.sleep(0.5)
            expect(not list(events.glob("*.json")), "the delivered event file is removed")
            expect(not any(p.suffix == ".tmp" for p in index_dir.iterdir()), "nothing written beside the index")
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)

        # Compose always sets the URL; an empty secret turns alerts off and
        # leaves the read MCP serving.
        quiet = f"{name}-nosecret"
        try:
            port = run_container(quiet, index_dir, events,
                                 [f"MESSAGES_WEBHOOK_URL={hook_url}", "MESSAGES_WEBHOOK_SECRET="])
            health = wait_health(port)
            expect(health and health["index_present"], f"health with no secret: {health}")
            logs = subprocess.run(["docker", "logs", quiet], capture_output=True, text=True)
            expect("new-message alerts off" in logs.stdout + logs.stderr, "the empty secret is logged")
        finally:
            subprocess.run(["docker", "rm", "-f", quiet], capture_output=True)
            server.shutdown()
    print("ok Messages MCP container")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
