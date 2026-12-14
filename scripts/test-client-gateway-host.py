#!/usr/bin/env python3
"""Client gateway connection checks that run on the host, over fake sockets and
the in-memory backend: initialize reports the gateway build and ACP pin as
agentInfo.version (never "dev"), and ACP.md's pin table names the same schema
version."""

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


def main() -> None:
    c = Checks()
    asyncio.run(version(c))
    c.finish("ok client-gateway host checks")


if __name__ == "__main__":
    main()
