"""Which connections watch which session, which sessions run a turn, fan-out, and
first-answer-wins requests."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from .backend import RequestCancelled
from .errors import AcpError

if TYPE_CHECKING:
    from .connection import Connection

log = logging.getLogger("client_gateway.sessions")


class SessionHub:
    """The ``EventSink`` the backend writes to."""

    def __init__(self) -> None:
        self._watchers: dict[str, set[Connection]] = {}
        # session/prompt requests in flight per session, from any connection.
        self._turns: dict[str, int] = {}

    def attach(self, session_id: str, conn: Connection) -> None:
        self._watchers.setdefault(session_id, set()).add(conn)

    def detach(self, session_id: str, conn: Connection) -> None:
        conns = self._watchers.get(session_id)
        if conns is not None:
            conns.discard(conn)
            if not conns:
                del self._watchers[session_id]

    def detach_all(self, conn: Connection) -> list[str]:
        """Detach ``conn`` everywhere; returns the sessions it was the last watcher of."""
        orphaned: list[str] = []
        for sid in [s for s, conns in self._watchers.items() if conn in conns]:
            self.detach(sid, conn)
            if sid not in self._watchers:
                orphaned.append(sid)
        return orphaned

    def turn_started(self, session_id: str) -> None:
        self._turns[session_id] = self._turns.get(session_id, 0) + 1

    def turn_ended(self, session_id: str) -> None:
        left = self._turns.get(session_id, 0) - 1
        if left > 0:
            self._turns[session_id] = left
        else:
            self._turns.pop(session_id, None)

    def idle(self, session_id: str) -> bool:
        """No connection watches the session and no turn runs on it."""
        return session_id not in self._watchers and session_id not in self._turns

    def watchers(self, session_id: str) -> list[Connection]:
        return list(self._watchers.get(session_id, ()))

    async def update(self, session_id: str, update: dict, meta: dict | None = None) -> None:
        params: dict = {"sessionId": session_id, "update": update}
        if meta:
            params["_meta"] = meta
        await self.notify(session_id, "session/update", params)

    async def notify(self, session_id: str, method: str, params: dict) -> None:
        # send_notification only queues the frame, so a client that stopped
        # reading holds up neither the other watchers nor the turn. The yield
        # lets the writers run between updates: a burst from the event worker
        # would otherwise fill a reading client's queue before its writer starts.
        for conn in self.watchers(session_id):
            await conn.send_notification(method, params)
        await asyncio.sleep(0)

    async def request(self, session_id: str, method: str, params: dict) -> dict:
        conns = self.watchers(session_id)
        if not conns:
            raise RequestCancelled("no client is watching the session")
        pending = {asyncio.ensure_future(c.send_request(method, params)): c for c in conns}
        winner: dict | None = None
        try:
            while pending and winner is None:
                done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for fut in done:
                    pending.pop(fut)
                    # A watcher that disconnected (cancelled) or answered with an error
                    # doesn't count; the others can still answer.
                    if fut.cancelled():
                        continue
                    if fut.exception() is not None:
                        if not isinstance(fut.exception(), AcpError):
                            log.debug("%s to a watcher failed: %s", method, type(fut.exception()).__name__)
                        continue
                    if winner is None:
                        winner = fut.result()
        finally:
            # The other clients' requests end: $/cancel_request tells them to stop asking.
            for fut in pending:
                fut.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        if winner is None:
            raise RequestCancelled(f"no client answered {method}")
        return winner
