#!/usr/bin/env python3
"""Client gateway connection checks that run on the host, over fake sockets and
the in-memory backend: initialize reports the gateway build and ACP pin as
agentInfo.version (never "dev"), and ACP.md's pin table names the same schema
version; a client that stops reading is closed with 1008 once OUTBOX_LIMIT
frames wait for it, while another watcher of the same session gets every update
and its turn completes; the closed connection leaves no task running. A
session/load whose replay is longer than OUTBOX_LIMIT reaches the loading client
whole and in order, and does not close it: only fan-out to other watchers
counts toward the close. Replies waiting for room on a client that stopped
reading end when its socket drops, a running turn's included, and leave no task."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compose" / "client-gateway"))
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

from testkit import Checks  # noqa: E402

from client_gateway import connection  # noqa: E402
from client_gateway.connection import Connection  # noqa: E402
from client_gateway.sessions import SessionHub  # noqa: E402
from fake_backend import DEFAULT, FakeBackend  # noqa: E402

_CLOSED = object()


class FakeSocket:
    """A socket the test writes client frames into. With ``stalled`` set, sends
    never return, like a client that stopped reading its socket."""

    def __init__(self, stalled: bool = False) -> None:
        self.stalled = stalled
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.got = asyncio.Event()
        self.close_code: int | None = None
        self.close_reason: str | None = None

    async def send_text(self, text: str) -> None:
        if self.stalled:
            await asyncio.Event().wait()
        self.sent.append(json.loads(text))
        self.got.set()

    async def receive_text(self) -> str:
        item = await self.inbox.get()
        if item is _CLOSED:
            raise ConnectionError("socket closed")
        return item

    async def close(self, code: int, reason: str) -> None:
        self.close_code, self.close_reason = code, reason
        self.inbox.put_nowait(_CLOSED)

    def request(self, rid: int, method: str, params: dict) -> None:
        self.inbox.put_nowait(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}))

    async def answer(self, rid: int, timeout: float = 2) -> dict:
        async def wait() -> dict:
            while True:
                for frame in self.sent:
                    if frame.get("id") == rid and "method" not in frame:
                        return frame
                self.got.clear()
                await self.got.wait()

        return await asyncio.wait_for(wait(), timeout)

    def updates(self) -> list[dict]:
        return [f for f in self.sent if f.get("method") == "session/update"]


async def version(c: Checks) -> None:
    sock = FakeSocket()
    conn = Connection(sock, DEFAULT, FakeBackend(), SessionHub())
    run = asyncio.create_task(conn.run())
    sock.request(1, "initialize", {"protocolVersion": 1})
    info = (await sock.answer(1))["result"]["agentInfo"]
    c.expect(info["version"] != "dev", f"agentInfo.version is not dev: {info}")
    c.expect(info["version"] == connection.AGENT_VERSION, f"agentInfo.version is AGENT_VERSION: {info}")
    c.expect(re.fullmatch(r"\d+\.\d+\.\d+\+acp\.\d+\.\d+\.\d+", info["version"]),
             f"agentInfo.version is <gateway>+acp.<schema>: {info['version']}")
    table = (ROOT / "compose" / "client-gateway" / "ACP.md").read_text()
    pin = re.search(r"^\| ACP schema \(.*?\| v(\d+\.\d+\.\d+) ", table, re.M)
    c.expect(pin is not None and pin.group(1) == connection.ACP_SCHEMA_VERSION,
             f"ACP.md pins the schema version in ACP_SCHEMA_VERSION ({connection.ACP_SCHEMA_VERSION})")
    c.expect(f"`{connection.AGENT_VERSION}`" in table, f"ACP.md names agentInfo.version {connection.AGENT_VERSION}")
    sock.inbox.put_nowait(_CLOSED)
    await asyncio.wait_for(run, 2)


def extensions(c: Checks) -> None:
    """EXTENSIONS lists the stack methods stack.json describes, and no others."""
    prefix = "_io.github.kaxline.stack/"
    schema = json.loads((ROOT / "compose" / "client-gateway" / "schema" / "stack.json").read_text())
    methods = {m.removeprefix(prefix) for m in schema["x-methods"]}
    c.expect(all(m.startswith(prefix) for m in schema["x-methods"]), "x-methods names carry the stack prefix")
    c.expect(set(connection.EXTENSIONS) == methods, f"EXTENSIONS {sorted(connection.EXTENSIONS)} matches x-methods {sorted(methods)}")


async def slow_client(c: Checks) -> None:
    limit = connection.OUTBOX_LIMIT
    backend = FakeBackend()
    hub = SessionHub()
    backend.bind(hub)
    good, stalled = FakeSocket(), FakeSocket(stalled=True)
    a = Connection(good, DEFAULT, backend, hub)
    b = Connection(stalled, DEFAULT, backend, hub)
    runs = [asyncio.create_task(a.run()), asyncio.create_task(b.run())]

    good.request(1, "session/new", {"cwd": "/tmp", "mcpServers": []})
    sid = (await good.answer(1))["result"]["sessionId"]
    stalled.request(1, "session/resume", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
    for _ in range(100):
        if b in hub.watchers(sid):
            break
        await asyncio.sleep(0.01)
    c.expect(b in hub.watchers(sid), "the stalled client watches the session")

    # More updates than the stalled client's queue holds, one after another as
    # the backend's event worker sends them. Each must reach the other watcher
    # without waiting on the stalled one.
    count = limit + 10

    async def burst() -> None:
        for i in range(count):
            await hub.update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": str(i)}})

    try:
        await asyncio.wait_for(burst(), 2)
    except asyncio.TimeoutError:
        c.fail("session updates waited on a client that stopped reading")
    for _ in range(100):
        if len(good.updates()) >= count:
            break
        await asyncio.sleep(0.01)
    texts = [u["params"]["update"]["content"]["text"] for u in good.updates()]
    c.expect(texts == [str(i) for i in range(count)], f"the reading client got every update in order ({len(texts)})")

    # The turn completes for the client that reads.
    good.request(2, "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "hi"}]})
    try:
        r = await good.answer(2)
        c.expect(r.get("result", {}).get("stopReason") == "end_turn", f"the turn completes: {r}")
    except asyncio.TimeoutError:
        c.fail("the turn did not complete while another watcher was stalled")

    c.expect(stalled.close_code == connection.CLOSE_TOO_SLOW == 1008,
             f"the stalled client is closed with 1008: {stalled.close_code}")
    c.expect(stalled.close_reason == "client too slow", f"close reason: {stalled.close_reason}")
    c.expect(b not in hub.watchers(sid), "the stalled client is dropped from the session")
    c.expect(a in hub.watchers(sid), "the reading client still watches the session")

    try:
        await asyncio.wait_for(runs[1], 2)
    except asyncio.TimeoutError:
        c.fail("the stalled connection's loop did not end after the close")
    c.expect(b._writer is not None and b._writer.done(), "the stalled connection's writer task ended")
    c.expect(sid not in backend.closed, "the session stays open while another client watches it")

    good.inbox.put_nowait(_CLOSED)
    await asyncio.wait_for(runs[0], 2)
    c.expect(sid in backend.closed, "the session closes when its last watcher drops")
    left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    c.expect(not left, f"no task left running: {left}")


async def long_replay(c: Checks) -> None:
    count = connection.OUTBOX_LIMIT * 2 + 88
    backend = FakeBackend()
    hub = SessionHub()
    backend.bind(hub)
    sock = FakeSocket()
    conn = Connection(sock, DEFAULT, backend, hub)
    run = asyncio.create_task(conn.run())
    sock.request(1, "session/new", {"cwd": "/tmp", "mcpServers": []})
    sid = (await sock.answer(1))["result"]["sessionId"]
    backend.sessions[sid]["history"] = [str(i) for i in range(count)]
    sock.request(2, "session/load", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
    try:
        r = await sock.answer(2)
        c.expect("result" in r, f"session/load answers: {r}")
    except asyncio.TimeoutError:
        c.fail("session/load with a long replay got no answer")
    texts = [u["params"]["update"]["content"]["text"] for u in sock.updates()]
    c.expect(texts == [str(i) for i in range(count)], f"the replay arrives whole and in order ({len(texts)} of {count})")
    c.expect(sock.close_code is None, f"a long replay does not close the loading client: {sock.close_code}")
    sock.inbox.put_nowait(_CLOSED)
    await asyncio.wait_for(run, 2)


async def waiting_replies(c: Checks) -> None:
    limit = connection.OUTBOX_LIMIT
    backend = FakeBackend()
    hub = SessionHub()
    backend.bind(hub)
    sock = FakeSocket(stalled=True)
    conn = Connection(sock, DEFAULT, backend, hub)
    run = asyncio.create_task(conn.run())
    sock.request(1, "session/new", {"cwd": "/tmp", "mcpServers": []})
    for _ in range(100):
        if backend.sessions:
            break
        await asyncio.sleep(0.01)
    sid = next(iter(backend.sessions))
    sock.request(2, "session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "wait"}]})
    for i in range(limit + 20):
        sock.request(100 + i, "session/list", {})
    for _ in range(200):
        if conn._outbox.full() and backend.running(sid):
            break
        await asyncio.sleep(0.01)
    c.expect(conn._outbox.full(), "own replies filled the queue")
    c.expect(sock.close_code is None, "own replies alone don't close the client")
    # The turn ends while the queue is full, so its reply waits for room.
    backend.finish(sid)
    await asyncio.sleep(0.1)
    c.expect(len(conn._turns) == 1, "the turn's reply waits for room")
    sock.inbox.put_nowait(_CLOSED)
    try:
        await asyncio.wait_for(run, 2)
    except asyncio.TimeoutError:
        c.fail("run() hung on replies waiting for room")
    for _ in range(100):
        if not conn._turns:
            break
        await asyncio.sleep(0.01)
    c.expect(not conn._turns, "the turn's reply did not wait on the dropped socket")
    left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    c.expect(not left, f"no task left running: {left}")


def main() -> None:
    c = Checks()
    asyncio.run(version(c))
    extensions(c)
    asyncio.run(slow_client(c))
    asyncio.run(long_replay(c))
    asyncio.run(waiting_replies(c))
    c.finish("ok client-gateway host checks")


if __name__ == "__main__":
    main()
