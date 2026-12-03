#!/usr/bin/env python3
"""The upstream websocket survives uvicorn's HTTP keep-alive timer.

uvicorn's httptools protocol arms its keep-alive timer when a response's last
ASGI message is sent. If the client reuses that keep-alive connection for the
websocket upgrade and the upgrade arrives before the last message (an app that
sends the body, then an empty final message, as middleware does), the timer is
armed on a transport the websocket now owns, and ``timeout_keep_alive`` seconds
later it closes it with no close frame. The client gateway saw that as "Hermes
restarted during the turn" in test-client-gateway-oracle.py.

A stand-in dashboard here sends each login and ticket response that way, with
a 1 s keep-alive, and the upstream must stay connected past it. Runs inside the
pinned Hermes image for its uvicorn and aiohttp.
"""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import client_gateway_testkit as kit  # noqa: E402
from testkit import Checks  # noqa: E402

KEEP_ALIVE_S = 1
# The final ASGI message comes this long after the body, so the client has read
# the whole response and sent its upgrade first.
LATE_FINAL_S = 0.3


async def app(scope, receive, send) -> None:
    if scope["type"] == "lifespan":
        while (await receive())["type"] != "lifespan.shutdown":
            await send({"type": "lifespan.startup.complete"})
        await send({"type": "lifespan.shutdown.complete"})
        return
    if scope["type"] == "http":
        body = json.dumps({"ticket": "t"} if scope["path"] == "/api/auth/ws-ticket" else {}).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body, "more_body": True})
        await asyncio.sleep(LATE_FINAL_S)
        await send({"type": "http.response.body", "body": b""})
        return
    await receive()  # websocket.connect
    await send({"type": "websocket.accept"})
    ready = {"jsonrpc": "2.0", "method": "event", "params": {"type": "gateway.ready", "payload": {}}}
    await send({"type": "websocket.send", "text": json.dumps(ready)})
    while True:
        msg = await receive()
        if msg["type"] == "websocket.disconnect":
            return
        frame = json.loads(msg.get("text") or "{}")
        if "id" in frame and "method" in frame:
            await send({"type": "websocket.send", "text": json.dumps({"jsonrpc": "2.0", "id": frame["id"], "result": {}})})


async def checks(c: Checks) -> None:
    import uvicorn
    from client_gateway.hermes.upstream import Upstream

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    config = uvicorn.Config(app, host="127.0.0.1", port=port, http="httptools", ws="websockets-sansio",
                            timeout_keep_alive=KEEP_ALIVE_S, log_level="warning")
    server = uvicorn.Server(config)
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)

    downs: list[float] = []

    async def nothing(*_a) -> dict:
        return {}

    async def on_down() -> None:
        downs.append(asyncio.get_running_loop().time())

    up = Upstream(f"http://127.0.0.1:{port}", "u", "p", on_event=nothing, on_request=nothing,
                  on_down=on_down, on_up=nothing)
    await up.start()
    try:
        await asyncio.wait_for(up.connected.wait(), 10)
        await asyncio.sleep(KEEP_ALIVE_S + LATE_FINAL_S + 1.5)
        c.expect(not downs, f"upstream dropped {len(downs)} time(s) within {KEEP_ALIVE_S + LATE_FINAL_S + 1.5}s")
        c.expect(up.connected.is_set(), "upstream still connected after the keep-alive timeout")
        await up.call("gateway.ping", {}, timeout=5)
    finally:
        await up.stop()
        server.should_exit = True
        await serving


def main() -> None:
    c = Checks()
    if kit.IN_IMAGE:
        kit.in_image_paths()
        asyncio.run(checks(c))
        c.finish("ok client-gateway keep-alive (image)")
        return
    kit.run_in_image(__file__)


if __name__ == "__main__":
    main()
