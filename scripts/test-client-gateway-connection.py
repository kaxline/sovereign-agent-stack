#!/usr/bin/env python3
"""Client gateway connection loop (tasks 1.2, 1.3): initialize, unknown methods,
parse errors, malformed frames with validation off (the socket stays usable),
$/cancel_request, a slow session/cancel that doesn't block later frames, the session methods against an in-memory
backend, a load's replay sent to the loading client only, fan-out to two clients and first-answer-wins permission requests,
and what a dropped connection leaves: an idle session closes at once, a running turn runs on
and the session closes when it ends, and a resume during that turn gets its permission request.
A request to a closed connection raises instead of waiting forever.
Every frame the clients receive is validated against the vendored ACP schema.
Runs inside the pinned Hermes image."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import client_gateway_testkit as kit  # noqa: E402
from testkit import Checks  # noqa: E402

NS = "io.github.kaxline.stack"


async def expect_error(c: Checks, coro, code: int, reason: str | None, what: str) -> None:
    from acp_client import RpcError

    try:
        await coro
        c.fail(f"{what}: no error")
    except RpcError as exc:
        c.expect(exc.code == code, f"{what}: code {exc.code}, want {code}")
        if reason is not None:
            c.expect(exc.reason == reason, f"{what}: reason {exc.reason}, want {reason}")


async def checks(c: Checks) -> None:
    from fake_backend import FakeBackend

    backend = FakeBackend()
    async with kit.serve(backend) as url:
        a = await kit.client(url)
        init = await a.initialize()
        c.expect(init["protocolVersion"] == 1, f"protocolVersion 1: {init}")
        caps = init["agentCapabilities"]
        c.expect(caps["loadSession"] is True, "loadSession advertised")
        c.expect(caps["promptCapabilities"]["embeddedContext"] is True, "embeddedContext advertised")
        c.expect(caps["mcpCapabilities"]["http"] is True, "mcp http advertised")
        c.expect(set(caps["sessionCapabilities"]) >= {"list", "resume", "close", "delete"}, "session caps")
        c.expect(caps["_meta"][NS]["extensions"].get("tool.generating") == 1, f"extensions lists tool.generating: {caps['_meta']}")
        c.expect(init["agentInfo"]["name"] == "hermes", f"agentInfo names the identity: {init['agentInfo']}")
        from client_gateway.connection import AGENT_VERSION

        c.expect(init["agentInfo"]["version"] == AGENT_VERSION, f"agentInfo.version is AGENT_VERSION: {init['agentInfo']}")

        await expect_error(c, a.request("nope/method"), -32601, "method_not_found", "unknown method")
        await expect_error(c, a.request("session/new", {"cwd": 5}), -32602, "invalid_params", "bad cwd")
        await expect_error(
            c, a.request("session/prompt", {"sessionId": "zz", "prompt": []}), -32002, "session_not_open",
            "prompt on a session this connection hasn't opened",
        )

        sid = (await a.request("session/new", {"cwd": "/tmp", "mcpServers": []}))["sessionId"]
        r = await a.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "hi"}]})
        c.expect(r["stopReason"] == "end_turn", f"prompt ends end_turn: {r}")
        c.expect(any(u["update"].get("content", {}).get("text") == "echo: hi" for u in a.updates), "chunk delivered")

        # $/cancel_request on a running prompt answers -32800.
        rid, task = a.start_request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "wait"}]})
        await asyncio.sleep(0.2)
        await a.notify("$/cancel_request", {"requestId": rid})
        await expect_error(c, task, -32800, None, "$/cancel_request")

        # session/cancel reaches the backend; the turn ends cancelled.
        _, task = a.start_request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "wait"}]})
        await asyncio.sleep(0.2)
        await a.notify("session/cancel", {"sessionId": sid})
        r = await asyncio.wait_for(task, 5)
        c.expect(r["stopReason"] == "cancelled", f"session/cancel ends the turn cancelled: {r}")
        c.expect(sid in backend.cancelled, "backend saw cancel")

        # Raw garbage gets a parse error and the socket stays usable.
        await a.send_raw("{not json")
        lst = await a.request("session/list", {})
        c.expect([s["sessionId"] for s in lst["sessions"]] == [sid], f"list: {lst}")

        # Two clients on one session: both get updates; the first permission answer wins
        # and the other client's request is cancelled.
        b = await kit.client(url)
        await b.initialize()
        before_a = len(a.updates)
        await b.request("session/load", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
        c.expect(any(u["update"].get("content", {}).get("text") == "echo: hi" for u in b.updates), "load replays history")
        await asyncio.sleep(0.2)
        c.expect(len(a.updates) == before_a, f"the replay goes to the loading client only: {len(a.updates) - before_a} extra")

        async def slow(_p):
            await asyncio.sleep(5)
            return {"outcome": {"outcome": "selected", "optionId": "deny"}}

        async def fast(_p):
            return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

        a.handlers["session/request_permission"] = fast
        b.handlers["session/request_permission"] = slow
        before_b = len(b.updates)
        r = await a.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "ask twice"}]})
        c.expect(r["stopReason"] == "end_turn", f"ask turn ends: {r}")
        c.expect(backend.permission_answers[-1]["outcome"].get("optionId") == "allow_once", "first answer wins")
        c.expect(len(b.server_requests) == 1, "the second client was asked too")
        await asyncio.sleep(0.2)
        c.expect(len(b.cancelled_requests) == 1, f"the second client's request was cancelled: {b.cancelled_requests}")
        c.expect(len(b.updates) > before_b, "the second client got the turn's updates")

        # close detaches; delete removes it for everyone.
        await b.request("session/close", {"sessionId": sid})
        await a.request("session/delete", {"sessionId": sid})
        lst = await a.request("session/list", {})
        c.expect(lst["sessions"] == [], f"deleted session is gone: {lst}")

        # The agent endpoint sees its own sessions only.
        ag = await kit.client(url, "/acp/agents/alpha")
        init = await ag.initialize()
        c.expect(init["agentInfo"]["name"] == "alpha", "agent endpoint names the agent")
        c.expect((await ag.request("session/list", {}))["sessions"] == [], "agent list is separate")

        # A slow session/cancel doesn't hold up the frames behind it: the
        # permission answer sent after it still reaches the prompt.
        sid2 = (await a.request("session/new", {"cwd": "/tmp", "mcpServers": []}))["sessionId"]
        release = asyncio.Event()

        async def answer_when_released(_p):
            await release.wait()
            return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

        a.handlers["session/request_permission"] = answer_when_released
        backend.cancel_delay = 3.0
        _, task = a.start_request("session/prompt", {"sessionId": sid2, "prompt": [{"type": "text", "text": "ask once"}]})
        await asyncio.sleep(0.2)
        await a.notify("session/cancel", {"sessionId": sid2})
        await asyncio.sleep(0.1)
        t0 = time.monotonic()
        release.set()
        r = await asyncio.wait_for(task, 10)
        c.expect(r["stopReason"] == "end_turn" and time.monotonic() - t0 < 2,
                 f"permission answer gets through a slow session/cancel: {r} after {time.monotonic() - t0:.1f}s")
        backend.cancel_delay = 0.0

        for cl in (a, b, ag):
            c.expect(not cl.frame_errors, f"frames validate: {cl.frame_errors[:3]}")
            await cl.close()

    # With schema validation off (the compose default), malformed frames get an
    # error or are ignored, and the socket keeps answering.
    async with kit.serve(backend, validate_frames=False) as url:
        g = await kit.client(url)
        await g.initialize()
        gsid = (await g.request("session/new", {"cwd": "/tmp", "mcpServers": []}))["sessionId"]
        await g.send_raw(json.dumps({"jsonrpc": "2.0", "id": [1], "method": "session/list", "params": {}}))
        bad_id = await g.next_error()
        c.expect(bad_id["error"]["code"] == -32600 and bad_id["id"] is None, f"unhashable id: {bad_id}")
        await g.send_raw(json.dumps({"jsonrpc": "2.0", "id": "p1", "method": "session/list", "params": "x"}))
        bad_params = await g.next_error()
        c.expect(bad_params["error"]["code"] == -32600 and bad_params["id"] == "p1", f"string params: {bad_params}")
        await g.send_raw(json.dumps({"jsonrpc": "2.0", "method": "session/cancel", "params": "x"}))
        await g.send_raw(json.dumps({"jsonrpc": "2.0", "method": "$/cancel_request", "params": {"requestId": [1]}}))

        async def string_error(_p):
            rid = g.server_requests[-1]["id"]
            await g.send_raw(json.dumps({"jsonrpc": "2.0", "id": rid, "error": "boom"}))
            return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

        g.handlers["session/request_permission"] = string_error
        try:
            await g.request("session/prompt", {"sessionId": gsid, "prompt": [{"type": "text", "text": "ask"}]}, timeout=5)
        except Exception:  # noqa: BLE001 - only the socket's survival is checked here
            pass
        await expect_error(c, g.request("session/prompt", {"sessionId": gsid, "prompt": "hi"}), -32602, "invalid_params",
                           "wrong-typed prompt")
        lst = await g.request("session/list", {}, timeout=5)
        c.expect(gsid in [s["sessionId"] for s in lst["sessions"]], f"socket still answers after bad frames: {lst}")
        await g.close()


async def until(pred, what: str, c: Checks, timeout: float = 5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        await asyncio.sleep(0.05)
    c.fail(f"timed out waiting: {what}")
    return False


async def drops(c: Checks) -> None:
    """A dropped connection doesn't interrupt a running turn; a session closes
    once nobody watches it and no turn runs on it."""
    from fake_backend import FakeBackend

    backend = FakeBackend()
    prompt = lambda sid, text: {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}  # noqa: E731
    async with kit.serve(backend) as url:
        async def opened():
            cl = await kit.client(url)
            await cl.initialize()
            sid = (await cl.request("session/new", {"cwd": "/tmp", "mcpServers": []}))["sessionId"]
            return cl, sid

        # Idle: the session closes at the drop.
        a, sid = await opened()
        await a.close()
        await until(lambda: sid in backend.closed, "an idle session closes when its connection drops", c)

        # Running turn: it keeps going, and the session closes when it ends.
        a, sid = await opened()
        _, task = a.start_request("session/prompt", prompt(sid, "wait"))
        await until(lambda: backend.running(sid), "the turn started", c)
        await a.close()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0.3)
        c.expect(backend.running(sid) and sid not in backend.cancelled, "a drop doesn't interrupt the turn")
        c.expect(sid not in backend.closed, "a session with a running turn stays open after the drop")
        backend.finish(sid)
        await until(lambda: sid in backend.closed, "the session closes when its last turn ends", c)

        # Another watcher keeps the session open; it closes when that one drops too.
        a, sid = await opened()
        b = await kit.client(url)
        await b.initialize()
        await b.request("session/resume", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []})
        await a.close()
        await asyncio.sleep(0.3)
        c.expect(sid not in backend.closed, "a session another connection watches stays open")
        await b.close()
        await until(lambda: sid in backend.closed, "the last watcher's drop closes it", c)

        # A resume while the orphaned turn raises a permission request gets the
        # request: the connection is attached before the backend call.
        a, sid = await opened()
        backend.gate = asyncio.Event()
        _, task = a.start_request("session/prompt", prompt(sid, "later"))
        await until(lambda: backend.running(sid), "the asking turn started", c)
        await a.close()
        await asyncio.gather(task, return_exceptions=True)
        b = await kit.client(url)
        await b.initialize()

        async def allow(_p):
            return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

        b.handlers["session/request_permission"] = allow
        backend.load_gate = asyncio.Event()
        resume = asyncio.create_task(b.request("session/resume", {"sessionId": sid, "cwd": "/tmp", "mcpServers": []}))
        await asyncio.sleep(0.2)
        backend.gate.set()
        await until(lambda: len(b.server_requests) == 1, "the resuming client is asked during the resume", c)
        backend.load_gate.set()
        await resume
        await until(lambda: not backend.running(sid), "the turn ends after the answer", c)
        c.expect(backend.permission_answers[-1]["outcome"].get("optionId") == "allow_once",
                 f"the resuming client's answer reaches the turn: {backend.permission_answers[-1]}")
        await asyncio.sleep(0.2)
        c.expect(sid not in backend.closed, "the resumed session stays open while watched")
        c.expect(not b.frame_errors, f"frames validate: {b.frame_errors[:3]}")
        await b.close()
        await until(lambda: sid in backend.closed, "it closes when the resuming client drops", c)


async def closed_sends(c: Checks) -> None:
    """A request to a closed connection, or one whose send fails, raises at once
    and leaves no future behind for a reply that can never come."""
    from client_gateway.backend import Identity
    from client_gateway.connection import Connection
    from client_gateway.sessions import SessionHub
    from fake_backend import FakeBackend

    class Broken:
        async def send_text(self, _text: str) -> None:
            raise OSError("socket gone")

    identity = Identity(slug=None, name="hermes", title="Assistant", profile="default")
    conn = Connection(Broken(), identity, FakeBackend(), SessionHub())
    for what in ("a failing send", "a closed connection"):
        try:
            await asyncio.wait_for(conn.send_request("session/request_permission", {}), 2)
            c.fail(f"{what}: send_request returned")
        except ConnectionError:
            pass
        except asyncio.TimeoutError:
            c.fail(f"{what}: send_request waited for an answer that can't come")
        c.expect(not conn._outgoing, f"{what}: no pending future is left ({conn._outgoing})")


def main() -> None:
    c = Checks()
    if kit.IN_IMAGE:
        kit.in_image_paths()
        asyncio.run(checks(c))
        asyncio.run(drops(c))
        asyncio.run(closed_sends(c))
        c.finish("ok client-gateway connection (image)")
        return
    kit.run_in_image(__file__)


if __name__ == "__main__":
    main()
