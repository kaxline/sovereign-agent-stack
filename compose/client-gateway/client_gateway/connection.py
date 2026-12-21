"""One ACP connection: the JSON-RPC loop over a WebSocket.

Each incoming request runs in its own task, and so does ``session/cancel``, so a
long ``session/prompt`` or a slow interrupt doesn't hold up a permission answer
on the same socket. ``$/cancel_request`` cancels a request's task and the
request answers ``-32800``. A malformed frame gets an error answer (a request)
or is dropped (a notification or response); it never ends the connection.
Logs carry method names, ids and durations only, never params.

When the socket drops, every request task is cancelled except ``session/prompt``:
a turn keeps running with nobody watching. A session closes (``close_session``)
once no connection watches it and no turn runs on it, so at the drop or when its
last turn ends.

Every frame to the client, responses and notifications alike, goes through one
bounded queue per connection that a writer task drains, so frames keep their
order. Frames a connection sends in answer to its own requests (responses,
error replies, a load's replay) wait for room in the queue. Fan-out from a
session (``SessionHub.notify`` and ``request``) never waits: when it finds the
queue holding ``OUTBOX_LIMIT`` frames, the client is closed with
``CLOSE_TOO_SLOW`` and dropped from every session it watched, as if its socket
had dropped.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
import uuid
from typing import TYPE_CHECKING, Awaitable, Callable

from .backend import Backend, Identity, Replay
from .errors import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    INTERNAL_ERROR,
    METHOD_NOT_FOUND,
    NS,
    PARSE_ERROR,
    REQUEST_CANCELLED,
    RESOURCE_NOT_FOUND,
    AcpError,
    error_obj,
    param_list,
)
from .sessions import SessionHub

if TYPE_CHECKING:
    from .validate import Validator

log = logging.getLogger("client_gateway.connection")

PROTOCOL_VERSION = 1
# agentInfo.version on initialize: this gateway build, then the ACP schema it is
# pinned to (the table in ACP.md). Bump GATEWAY_VERSION by hand when a change
# to the gateway is one a client could notice, and list it in the CHANGELOG.
GATEWAY_VERSION = "1.0.0"
ACP_SCHEMA_VERSION = "1.31.0"
AGENT_VERSION = f"{GATEWAY_VERSION}+acp.{ACP_SCHEMA_VERSION}"
# Frames a connection may have waiting for its socket before it is closed.
OUTBOX_LIMIT = 1024
# WebSocket close code and reason for a client that stopped reading (1008:
# policy violation).
CLOSE_TOO_SLOW = 1008
CLOSE_TOO_SLOW_REASON = "client too slow"
# Stack extensions this gateway serves, with a version integer each.
EXTENSIONS: dict[str, int] = {"tool.generating": 1}


class Transport:
    """What a connection needs from a socket; Starlette's WebSocket in production."""

    async def send_text(self, text: str) -> None: ...
    async def receive_text(self) -> str: ...
    async def close(self, code: int, reason: str) -> None: ...


Handler = Callable[["Connection", dict], Awaitable[object]]


class Connection:
    def __init__(
        self,
        transport: Transport,
        identity: Identity,
        backend: Backend,
        hub: SessionHub,
        validator: Validator | None = None,
    ) -> None:
        self.id = str(uuid.uuid4())
        self.transport = transport
        self.identity = identity
        self.backend = backend
        self.hub = hub
        self.validator = validator
        self._outbox: asyncio.Queue[str] = asyncio.Queue(maxsize=OUTBOX_LIMIT)
        # Started by the first frame out; run() cancels it when the socket ends.
        self._writer: asyncio.Task | None = None
        # The close of a socket whose client fell behind, which can take the
        # websocket close timeout; run() waits for it.
        self._closer: asyncio.Task | None = None
        # Set when the writer takes a frame or the connection closes; wakes
        # senders waiting for room.
        self._room = asyncio.Event()
        # Sessions a too-slow close left with no watcher; run() closes the idle ones.
        self._orphaned: set[str] = set()
        self._ids = itertools.count(1)
        self._outgoing: dict[int, asyncio.Future] = {}
        self._incoming: dict[object, asyncio.Task] = {}
        self._notifications: set[asyncio.Task] = set()
        # session/prompt tasks, which a dropped socket leaves running.
        self._turns: set[asyncio.Task] = set()
        self._closed = False

    # -- sending -----------------------------------------------------------

    async def _send(self, frame: dict, wait: bool = True) -> None:
        """Queue a frame for the writer. With ``wait`` (a frame in answer to this
        client's own request), wait while the queue is full; without it
        (fan-out), close the connection instead. Returns at once once closed."""
        if self._closed:
            return
        if self._writer is None:
            self._writer = asyncio.create_task(self._write())
        text = json.dumps(frame, separators=(",", ":"))
        while not self._closed:
            try:
                self._outbox.put_nowait(text)
                return
            except asyncio.QueueFull:
                if not wait:
                    self._too_slow()
                    return
            self._room.clear()
            await self._room.wait()

    def _mark_closed(self) -> None:
        self._closed = True
        self._room.set()

    async def _write(self) -> None:
        while True:
            text = await self._outbox.get()
            self._room.set()
            try:
                await self.transport.send_text(text)
            except Exception:
                self._mark_closed()
                self._fail_outgoing()
                return

    def _fail_outgoing(self) -> None:
        """Requests to the client end with ConnectionError: no answer can come."""
        for fut in self._outgoing.values():
            if not fut.done():
                fut.set_exception(ConnectionError(f"conn {self.id} is closed"))

    def _too_slow(self) -> None:
        log.warning("conn %s closing: client too slow, %d frames unsent", self.id, self._outbox.qsize())
        self._mark_closed()
        self._fail_outgoing()
        self._orphaned.update(self.hub.detach_all(self))
        if self._writer is not None:
            self._writer.cancel()
        self._closer = asyncio.create_task(self._close_transport())

    async def _close_transport(self) -> None:
        try:
            await self.transport.close(CLOSE_TOO_SLOW, CLOSE_TOO_SLOW_REASON)
        except Exception as exc:
            log.info("conn %s close failed: %s", self.id, type(exc).__name__)

    async def send_notification(self, method: str, params: dict, wait: bool = False) -> None:
        """Fan-out by default: a full queue closes the connection. ``wait=True``
        for notifications that answer this client's own request."""
        await self._send({"jsonrpc": "2.0", "method": method, "params": params}, wait=wait)

    async def send_request(self, method: str, params: dict) -> dict:
        """Send a request to the client and wait for its result. Cancelling the
        awaiting task sends ``$/cancel_request``. An error answer raises AcpError.
        A closed connection, or one whose send fails, raises ConnectionError:
        nothing would ever answer the request."""
        if self._closed:
            raise ConnectionError(f"conn {self.id} is closed")
        rid = next(self._ids)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._outgoing[rid] = fut
        try:
            await self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, wait=False)
            if self._closed:
                raise ConnectionError(f"conn {self.id} closed while sending {method}")
            return await fut
        except asyncio.CancelledError:
            await self.send_notification("$/cancel_request", {"requestId": rid})
            raise
        finally:
            self._outgoing.pop(rid, None)

    # -- receiving ---------------------------------------------------------

    async def run(self) -> None:
        log.info("conn %s open identity=%s", self.id, self.identity.slug or "-")
        try:
            while True:
                try:
                    text = await self.transport.receive_text()
                except Exception:
                    break
                try:
                    await self._on_text(text)
                except Exception:
                    log.exception("conn %s frame handling failed", self.id)
        finally:
            self._mark_closed()
            for task in [*self._incoming.values(), *self._notifications]:
                if task not in self._turns:
                    task.cancel()
            for fut in self._outgoing.values():
                if not fut.done():
                    fut.cancel()
            if self._writer is not None:
                self._writer.cancel()
                await asyncio.gather(self._writer, return_exceptions=True)
            if self._closer is not None:
                await asyncio.gather(self._closer, return_exceptions=True)
            orphaned = self._orphaned | set(self.hub.detach_all(self))
            log.info("conn %s closed (turns left running: %d)", self.id, len(self._turns))
            for sid in orphaned:
                await self.close_if_idle(sid)

    async def close_if_idle(self, sid: str) -> None:
        """Close a session nobody watches and no turn runs on."""
        if not self.hub.idle(sid):
            return
        try:
            await self.backend.close_session(self.identity, sid)
            log.info("conn %s closed idle session %s", self.id, sid)
        except Exception as exc:
            log.info("conn %s closing idle session %s failed: %s", self.id, sid,
                     getattr(exc, "reason", None) or type(exc).__name__)

    async def _on_text(self, text: str) -> None:
        try:
            frame = json.loads(text)
        except ValueError:
            await self._send({"jsonrpc": "2.0", "id": None, "error": error_obj(PARSE_ERROR, "parse error")})
            return
        if not isinstance(frame, dict) or frame.get("jsonrpc") != "2.0":
            await self._send(
                {"jsonrpc": "2.0", "id": None, "error": error_obj(INVALID_REQUEST, "not a JSON-RPC 2.0 object")}
            )
            return
        if "method" in frame:
            params = frame.get("params")
            if "id" in frame:
                rid = frame["id"]
                if not (rid is None or isinstance(rid, str) or (isinstance(rid, int) and not isinstance(rid, bool))):
                    await self._send({"jsonrpc": "2.0", "id": None, "error": error_obj(
                        INVALID_REQUEST, "id must be a string, an integer or null", "invalid_request")})
                    return
                if not isinstance(frame["method"], str) or not (params is None or isinstance(params, dict)):
                    await self._send({"jsonrpc": "2.0", "id": rid, "error": error_obj(
                        INVALID_REQUEST, "method must be a string and params an object", "invalid_request")})
                    return
                if frame["id"] in self._incoming:
                    await self._send({
                        "jsonrpc": "2.0",
                        "id": frame["id"],
                        "error": error_obj(INVALID_REQUEST, "request id already in use", "duplicate_request_id"),
                    })
                    return
                task = asyncio.create_task(self._serve(frame))
                self._incoming[frame["id"]] = task
                task.add_done_callback(lambda _t, rid=frame["id"]: self._incoming.pop(rid, None))
                if frame["method"] == "session/prompt":
                    self._turns.add(task)
                    task.add_done_callback(self._turns.discard)
            elif isinstance(frame["method"], str) and isinstance(params or {}, dict):
                self._on_notification(frame["method"], params or {})
            # A malformed notification is dropped: there is nothing to answer.
            return
        rid = frame.get("id")
        fut = self._outgoing.get(rid) if isinstance(rid, int) else None
        if fut is None or fut.done():
            return
        if "error" in frame:
            err = frame["error"] if isinstance(frame["error"], dict) else {}
            code = err.get("code")
            message = err.get("message")
            fut.set_exception(AcpError(
                code if isinstance(code, int) else INTERNAL_ERROR,
                message if isinstance(message, str) else "client error",
            ))
        else:
            fut.set_result(frame.get("result") or {})

    def _on_notification(self, method: str, params: dict) -> None:
        if method == "$/cancel_request":
            rid = params.get("requestId")
            task = self._incoming.get(rid) if isinstance(rid, (str, int)) else None
            if task is not None:
                task.cancel()
        elif method == "session/cancel":
            sid = params.get("sessionId")
            if isinstance(sid, str):
                # Its interrupt can wait up to the backend's control timeout; frames behind it keep flowing.
                task = asyncio.create_task(self._cancel(sid))
                self._notifications.add(task)
                task.add_done_callback(self._notifications.discard)
        # Unknown notifications are ignored, as JSON-RPC allows.

    async def _cancel(self, sid: str) -> None:
        try:
            await self.backend.cancel(self.identity, sid)
        except AcpError as exc:
            log.info("conn %s session/cancel: %s", self.id, exc.reason)
        except Exception:
            log.exception("conn %s session/cancel failed", self.id)

    async def _serve(self, frame: dict) -> None:
        rid, method, params = frame["id"], frame["method"], frame.get("params") or {}
        started = time.monotonic()
        try:
            if self.validator is not None and self.validator.has_schema(method, "params"):
                problems = self.validator.params_errors(method, params)
                if problems:
                    raise AcpError(INVALID_PARAMS, "invalid params", "invalid_params", details=problems[:5])
            handler = HANDLERS.get(method)
            if handler is None:
                raise AcpError(METHOD_NOT_FOUND, f"method not found: {method}", "method_not_found")
            result = await handler(self, params)
            reply: dict = {"jsonrpc": "2.0", "id": rid, "result": result if result is not None else {}}
            outcome = "ok"
        except asyncio.CancelledError:
            reply = {"jsonrpc": "2.0", "id": rid, "error": error_obj(REQUEST_CANCELLED, "request cancelled")}
            outcome = "cancelled"
        except AcpError as exc:
            reply = {"jsonrpc": "2.0", "id": rid, "error": exc.to_error()}
            outcome = exc.reason or str(exc.code)
        except Exception as exc:  # a bug; the client still gets an answer
            log.exception("conn %s %s failed", self.id, method)
            reply = {
                "jsonrpc": "2.0",
                "id": rid,
                "error": error_obj(INTERNAL_ERROR, "internal error", "internal_error", type=type(exc).__name__),
            }
            outcome = "internal_error"
        log.info("conn %s %s %s %.0fms", self.id, method, outcome, (time.monotonic() - started) * 1000)
        await self._send(reply)

    def watch(self, session_id: str) -> None:
        self.hub.attach(session_id, self)


# -- ACP methods ---------------------------------------------------------------


async def _initialize(conn: Connection, params: dict) -> dict:
    ident = conn.identity
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "agentInfo": {"name": ident.name, "title": ident.title, "version": AGENT_VERSION},
        "agentCapabilities": {
            "loadSession": True,
            "promptCapabilities": {"image": False, "audio": False, "embeddedContext": True},
            "mcpCapabilities": {"http": True, "sse": False},
            "sessionCapabilities": {"list": {}, "resume": {}, "close": {}, "delete": {}, "systemPrompt": {}},
            "_meta": {NS: {"extensions": dict(EXTENSIONS)}},
        },
        "authMethods": [],
    }


def _sid(params: dict) -> str:
    sid = params.get("sessionId")
    if not isinstance(sid, str) or not sid:
        raise AcpError(INVALID_PARAMS, "sessionId is required", "invalid_params")
    return sid


async def _session_new(conn: Connection, params: dict) -> dict:
    result = await conn.backend.new_session(conn.identity, params)
    conn.watch(result["sessionId"])
    return result


async def _open_session(conn: Connection, sid: str, params: dict, replay: Replay | None) -> dict:
    # Attach before the backend call, so live events and permission requests
    # from a turn still running on the session reach this connection.
    conn.watch(sid)
    try:
        return await conn.backend.load_session(conn.identity, params, replay=replay)
    except BaseException:
        conn.hub.detach(sid, conn)
        raise


async def _session_load(conn: Connection, params: dict) -> dict:
    sid = _sid(params)

    # The history goes to this connection only; other watchers already have it.
    async def replay(update: dict) -> None:
        await conn.send_notification("session/update", {"sessionId": sid, "update": update}, wait=True)

    return await _open_session(conn, sid, params, replay)


async def _session_resume(conn: Connection, params: dict) -> dict:
    return await _open_session(conn, _sid(params), params, None)


async def _session_list(conn: Connection, params: dict) -> dict:
    return await conn.backend.list_sessions(conn.identity, params)


async def _session_close(conn: Connection, params: dict) -> dict:
    sid = _sid(params)
    conn.hub.detach(sid, conn)
    if not conn.hub.watchers(sid):
        await conn.backend.close_session(conn.identity, sid)
    return {}


async def _session_delete(conn: Connection, params: dict) -> dict:
    sid = _sid(params)
    await conn.backend.delete_session(conn.identity, sid)
    for other in conn.hub.watchers(sid):
        conn.hub.detach(sid, other)
    return {}


async def _session_prompt(conn: Connection, params: dict) -> dict:
    sid = _sid(params)
    if conn not in conn.hub.watchers(sid):
        raise AcpError(RESOURCE_NOT_FOUND, "session is not open on this connection", "session_not_open")
    blocks = param_list(params.get("prompt"), "prompt")
    meta = (params.get("_meta") or {}).get(NS) or {}
    conn.hub.turn_started(sid)
    try:
        return await conn.backend.prompt(conn.identity, sid, blocks, meta)
    finally:
        conn.hub.turn_ended(sid)
        # A turn that outlived its connection closes the session it leaves idle.
        if conn._closed:
            await conn.close_if_idle(sid)


HANDLERS: dict[str, Handler] = {
    "initialize": _initialize,
    "session/new": _session_new,
    "session/load": _session_load,
    "session/resume": _session_resume,
    "session/list": _session_list,
    "session/close": _session_close,
    "session/delete": _session_delete,
    "session/prompt": _session_prompt,
}
