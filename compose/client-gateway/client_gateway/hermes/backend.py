"""The Hermes backend: ACP sessions on top of the legacy ``/api/ws`` protocol.

ACP's ``sessionId`` is Hermes' stored session id. The runtime id Hermes hands
out on create/resume stays in here; a session whose runtime id was reaped
(4001) or lost with an upstream drop is resumed before the next call. One
upstream socket serves every identity, with ``profile`` on each call for
agents (the built-in assistant sends none, as Boundary does today).

A turn is resolved by ``message.complete`` (or a bare ``error`` before the turn
started). Hermes queues a prompt sent during a turn when it carries
``queued: true``, so turns per session are a FIFO. Upstream events are handled
one at a time per session (a queue and a worker each), so the FIFO's head can't
change under a handler. A turn whose prompt the client cancelled stays in the
FIFO, marked abandoned, until Hermes completes it; its updates are dropped,
its approval and clarify requests are answered deny and cancelled without
asking a client, and it is interrupted once it is running (on cancel if it is
the started head, else at its ``message.start``). A prompt whose
``prompt.submit`` was cancelled or timed out may or may not be in Hermes; the
session is reconciled with ``session.resume`` before the next prompt (see
``_reconcile``).
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import NoReturn

from ..auth import Settings
from ..backend import Backend, Identity, Replay, RequestCancelled
from ..errors import INTERNAL_ERROR, INVALID_PARAMS, NS, AcpError, param_list, param_object, param_str
from . import projection
from .errors import to_acp
from .upstream import (
    CONTROL_TIMEOUT_S,
    IDENTITY_LOOKUP_TIMEOUT_S,
    MCP_LOOKUP_TIMEOUT_S,
    UPSTREAM_TIMEOUT_S,
    HermesError,
    Upstream,
    UpstreamDown,
)

log = logging.getLogger("client_gateway.hermes")

SOURCE = "boundary"
# session/list returns only rows whose Hermes source is one of these. session/new
# stores the client's _meta source when it sends one, so a session created with
# any other source exists and loads by id but never appears in session/list.
# Resume sends SOURCE whatever the session was created with.
LISTED_SOURCES = {None, "", "boundary"}
CONTEXT_URI = "stack:context"
# Hermes requests that ask the user for a secret, a sudo password or a vault action. ACP has no
# method for them, and the gateway must not hold or forward a secret, so it answers each with an
# empty value and Hermes treats that as the user declining. A client never sees them.
DECLINED_PROMPTS = frozenset({
    "secret",
    "sudo",
    "vault.unlock_prompt",
    "vault.save_login",
    "vault.code",
    "vault.create_login",
    "vault.capture_secret",
})
MAX_CONTEXT_CHARS = 16_000
DEFAULT_IDENTITY = Identity(slug=None, name="hermes", title="Assistant", profile="default")

# A marker in a session's event queue; _reconcile waits until the worker reaches it.
BARRIER = "_barrier"

# What Upstream.call raises; _raise_acp turns each into the client's error.
UPSTREAM_ERRORS = (HermesError, UpstreamDown, asyncio.TimeoutError)


def _raise_acp(exc: Exception, method: str) -> NoReturn:
    if isinstance(exc, HermesError):
        raise to_acp(method, exc.code) from None
    if isinstance(exc, UpstreamDown):
        raise AcpError(INTERNAL_ERROR, "Hermes is not reachable", "runtime_unavailable") from None
    if isinstance(exc, asyncio.TimeoutError):
        raise AcpError(INTERNAL_ERROR, f"Hermes did not answer {method}", "runtime_timeout") from None
    raise exc


@dataclass
class Turn:
    future: asyncio.Future
    stream: projection.TurnStream = field(default_factory=projection.TurnStream)
    started: bool = False
    queued: bool = False
    abandoned: bool = False


@dataclass
class HSession:
    """Created by session/new, session/load, session/resume or a prompt; dropped
    by session/close, session/delete or a failed load or resume that created it."""

    stored_id: str
    identity: Identity
    runtime_id: str | None = None
    turns: deque = field(default_factory=deque)
    # A turn may still be running in Hermes after an upstream drop.
    dirty: bool = False
    events: asyncio.Queue = field(default_factory=asyncio.Queue)
    worker: asyncio.Task | None = None
    # Settles prompts whose prompt.submit got no answer; the next prompt waits for it.
    reconciling: asyncio.Task | None = None


class HermesBackend(Backend):
    # The hermes test shortens these.
    call_timeout = UPSTREAM_TIMEOUT_S
    control_timeout = CONTROL_TIMEOUT_S
    identity_lookup_timeout = IDENTITY_LOOKUP_TIMEOUT_S
    mcp_lookup_timeout = MCP_LOOKUP_TIMEOUT_S

    def __init__(self, settings: Settings, upstream: Upstream | None = None) -> None:
        self.upstream = upstream or Upstream(
            settings.hermes_url,
            settings.dashboard_user,
            settings.dashboard_password,
            on_event=self._on_event,
            on_request=self._on_request,
            on_down=self._on_down,
        )
        self._sessions: dict[tuple[str, str], HSession] = {}  # (profile, stored id)
        self._by_runtime: dict[str, HSession] = {}
        self._requests: dict[str, asyncio.Task] = {}
        # Fire-and-forget tasks, held until done: the loop keeps only a weak
        # reference, so an unreferenced task can be collected mid-run.
        self._background: set[asyncio.Task] = set()

    async def start(self) -> None:
        await self.upstream.start()

    async def stop(self) -> None:
        await self.upstream.stop()
        for s in self._sessions.values():
            if s.worker is not None:
                s.worker.cancel()

    # -- upstream plumbing ---------------------------------------------------

    async def _call(self, method: str, params: dict) -> dict:
        try:
            return await self.upstream.call(method, params, self.call_timeout)
        except UPSTREAM_ERRORS as exc:
            _raise_acp(exc, method)

    @staticmethod
    def _profile(identity: Identity) -> dict:
        return {} if identity.slug is None else {"profile": identity.profile}

    def _session(self, identity: Identity, sid: str) -> HSession:
        key = (identity.profile, sid)
        s = self._sessions.get(key)
        if s is None:
            s = HSession(stored_id=sid, identity=identity)
            s.worker = asyncio.create_task(self._event_worker(s))
            self._sessions[key] = s
        return s

    def _forget(self, s: HSession) -> None:
        self._unbind_runtime(s)
        self._sessions.pop((s.identity.profile, s.stored_id), None)
        if s.worker is not None:
            s.worker.cancel()

    def _bind_runtime(self, s: HSession, runtime_id: str) -> None:
        if s.runtime_id and s.runtime_id != runtime_id:
            self._by_runtime.pop(s.runtime_id, None)
        s.runtime_id = runtime_id
        self._by_runtime[runtime_id] = s

    def _unbind_runtime(self, s: HSession) -> None:
        if s.runtime_id:
            self._by_runtime.pop(s.runtime_id, None)
        s.runtime_id = None

    async def _resume(self, s: HSession, extra: dict | None = None, omit_messages: bool = True) -> dict:
        params = {
            "session_id": s.stored_id,
            "source": SOURCE,
            "omit_messages": omit_messages,
            **self._profile(s.identity),
            **(extra or {}),
        }
        res = await self._call("session.resume", params)
        self._bind_runtime(s, res["session_id"])
        if s.dirty:
            s.dirty = False
            if res.get("running") and not s.turns:
                # The turn that was running when the upstream dropped is still going.
                # Its client already got runtime_restarted; stop it, and keep a
                # placeholder at the FIFO's head for its message.complete.
                done = asyncio.get_running_loop().create_future()
                done.cancel()
                s.turns.append(Turn(future=done, started=True, abandoned=True))
                await self._quiet_interrupt(s)
        return res

    async def _quiet_interrupt(self, s: HSession) -> None:
        if s.runtime_id is None:
            log.info("session.interrupt skipped: no runtime id")
            return
        try:
            res = await self.upstream.call("session.interrupt", {"session_id": s.runtime_id}, timeout=self.control_timeout)
            log.info("session.interrupt %s (turns held: %d)", res.get("status"), len(s.turns))
        except UPSTREAM_ERRORS as exc:
            log.info("session.interrupt failed: %s", type(exc).__name__)

    async def _interrupt(self, s: HSession) -> None:
        """Interrupt the running turn. Hermes drops the queued prompts, so they end
        here (before the await, so a message.complete handled meanwhile can't move
        one to the head); the running turn ends with its own message.complete."""
        queued = list(s.turns)[1:]
        for turn in queued:
            s.turns.remove(turn)
            if not turn.future.done():
                turn.future.set_result(("cancelled", None))
        await self._quiet_interrupt(s)

    def _end_turns(self, s: HSession, exc: Exception | None = None) -> None:
        while s.turns:
            turn = s.turns.popleft()
            if not turn.future.done():
                if exc is None:
                    turn.future.set_result(("cancelled", None))
                else:
                    turn.future.set_exception(exc)

    async def _live_call(self, s: HSession, method: str, params: dict) -> dict:
        """A call on the session's runtime id, resuming first when there is none or
        when Hermes reaped it (4001)."""
        for attempt in (0, 1):
            if s.runtime_id is None:
                await self._resume(s)
            try:
                return await self.upstream.call(method, {"session_id": s.runtime_id, **params}, self.call_timeout)
            except UPSTREAM_ERRORS as exc:
                if isinstance(exc, HermesError) and exc.code == 4001 and attempt == 0:
                    self._unbind_runtime(s)
                    continue
                _raise_acp(exc, method)
        raise AssertionError("unreachable")

    async def _on_down(self) -> None:
        for s in list(self._sessions.values()):
            self._unbind_runtime(s)
            if s.turns:
                s.dirty = True
            self._end_turns(s, AcpError(INTERNAL_ERROR, "Hermes restarted during the turn", "runtime_restarted"))
            while not s.events.empty():
                barrier = s.events.get_nowait().get(BARRIER)
                if barrier is not None and not barrier.done():
                    barrier.set_result(None)
        for task in self._requests.values():
            task.cancel()

    # -- identities and sessions ----------------------------------------------

    async def describe_identity(self, slug: str | None) -> Identity | None:
        if slug is None:
            return DEFAULT_IDENTITY
        try:
            res = await self.upstream.call("profiles.list", {"include_sessions": False}, timeout=self.identity_lookup_timeout)
        except UPSTREAM_ERRORS:
            # Can't tell; accept the upgrade and let calls fail with a reason.
            return Identity(slug=slug, name=slug, title=slug, profile=slug)
        for p in res.get("profiles") or []:
            if p.get("name") == slug and not p.get("is_default"):
                return Identity(slug=slug, name=slug, title=p.get("display_name") or slug, profile=slug)
        return None

    async def list_sessions(self, identity: Identity, params: dict) -> dict:
        """The identity's sessions, one page with no ``nextCursor``.

        ``params`` is not read: ``cwd`` and ``cursor`` are ignored. Hermes is asked
        for 200 rows, and rows whose source is not in ``LISTED_SOURCES`` are
        dropped after that, so the list can hold fewer than 200 sessions while
        more exist.
        """
        res = await self._call("session.list", {"limit": 200, **self._profile(identity)})
        out = []
        for row in res.get("sessions") or []:
            if row.get("source") not in LISTED_SOURCES:
                continue
            info = {"sessionId": row["id"], "cwd": row.get("cwd") or "/", "title": row.get("title") or None}
            updated = _iso(row.get("last_active") or row.get("started_at"))
            if updated:
                info["updatedAt"] = updated
            meta = {k: row[k] for k in ("preview", "message_count") if row.get(k) is not None}
            if meta:
                info["_meta"] = {NS: {_camel(k): v for k, v in meta.items()}}
            out.append(info)
        return {"sessions": out}

    def _setup_params(self, params: dict) -> dict:
        """Hermes create/resume fields from ACP ``systemPrompt`` and stack ``_meta``."""
        out: dict = {}
        sp = params.get("systemPrompt")
        if sp is not None:
            sp = param_object(sp, "systemPrompt")
            if sp.get("mode") != "append":
                raise AcpError(INVALID_PARAMS, "only systemPrompt mode append is supported", "system_prompt_mode_unsupported")
            blocks = [param_object(b, "systemPrompt content block") for b in param_list(sp.get("content"), "systemPrompt content")]
            if any(b.get("type") != "text" for b in blocks):
                raise AcpError(INVALID_PARAMS, "systemPrompt takes text blocks only", "system_prompt_invalid")
            text = "\n\n".join(param_str(b.get("text"), "systemPrompt text") for b in blocks)
            if len(text) > MAX_CONTEXT_CHARS:
                raise AcpError(INVALID_PARAMS, f"systemPrompt is over {MAX_CONTEXT_CHARS} characters", "context_invalid")
            out["context"] = text
        meta = (params.get("_meta") or {}).get(NS) or {}
        if "historyBudget" in meta:
            budget = meta["historyBudget"]
            if not isinstance(budget, int) or isinstance(budget, bool) or budget <= 0:
                raise AcpError(INVALID_PARAMS, "historyBudget must be a positive integer", "history_budget_invalid")
            out["history_budget"] = budget
        return out

    async def _mcp_report(self, identity: Identity, servers: list) -> dict | None:
        """Legacy session.create takes no MCP servers, so ACP's are checked against the
        profile's registrations by name. Per-session servers come with the canonical
        protocol (editor.mcp_servers)."""
        if not servers:
            return None
        names = [str(param_object(s, "mcpServers entry").get("name")) for s in servers]
        try:
            res = await self.upstream.call("profiles.describe", {"name": identity.profile}, timeout=self.mcp_lookup_timeout)
        except UPSTREAM_ERRORS as exc:
            # Unknown, not unregistered: a client must not drop servers that are fine.
            log.info("profiles.describe failed: %s", type(exc).__name__)
            return {"applied": [], "skipped": [{"name": n, "reason": "mcp_lookup_failed"} for n in names]}
        registered = {m.get("name") for m in res.get("mcp_servers") or [] if m.get("enabled", True)}
        return {
            "applied": [n for n in names if n in registered],
            "skipped": [{"name": n, "reason": "mcp_server_not_registered"} for n in names if n not in registered],
        }

    async def new_session(self, identity: Identity, params: dict) -> dict:
        setup = self._setup_params(params)
        meta = (params.get("_meta") or {}).get(NS) or {}
        create = {"source": meta.get("source") or SOURCE, **self._profile(identity), **setup}
        if meta.get("title"):
            create["title"] = meta["title"]
        res = await self._call("session.create", create)
        s = self._session(identity, res["stored_session_id"])
        self._bind_runtime(s, res["session_id"])
        stack: dict = {}
        cwd = params.get("cwd")
        if cwd and cwd != "/":
            try:
                await self._live_call(s, "session.cwd.set", {"cwd": cwd})
                stack["cwd"] = {"applied": True}
            except AcpError as exc:
                stack["cwd"] = {"applied": False, "reason": exc.reason}
        report = await self._mcp_report(identity, param_list(params.get("mcpServers"), "mcpServers"))
        if report is not None:
            stack["mcpServers"] = report
        out: dict = {"sessionId": s.stored_id}
        if stack:
            out["_meta"] = {NS: stack}
        return out

    async def load_session(self, identity: Identity, params: dict, replay: Replay | None) -> dict:
        meta = (params.get("_meta") or {}).get(NS) or {}
        extra = self._setup_params(params)
        omit = replay is None or bool(meta.get("omitMessages"))
        created = (identity.profile, params["sessionId"]) not in self._sessions
        s = self._session(identity, params["sessionId"])
        try:
            res = await self._resume(s, extra, omit_messages=omit)
        except BaseException:
            # An unknown id would otherwise leave a session and its worker held.
            # Keep one that another call has since bound or given a turn.
            if created and s.runtime_id is None and not s.turns:
                self._forget(s)
            raise
        if replay is not None and not omit:
            for update in projection.history_updates(res.get("messages") or []):
                await replay(update)
        stack: dict = {}
        report = await self._mcp_report(identity, param_list(params.get("mcpServers"), "mcpServers"))
        if report is not None:
            stack["mcpServers"] = report
        if res.get("messages_omitted"):
            stack["messagesOmitted"] = res["messages_omitted"]
        return {"_meta": {NS: stack}} if stack else {}

    async def close_session(self, identity: Identity, session_id: str) -> None:
        s = self._sessions.get((identity.profile, session_id))
        if s is None:
            return
        if s.turns:
            await self._interrupt(s)
            self._end_turns(s)
        if s.runtime_id is not None:
            try:
                await self.upstream.call("session.close", {"session_id": s.runtime_id}, timeout=self.control_timeout)
            except UPSTREAM_ERRORS as exc:
                log.info("session.close failed: %s", type(exc).__name__)
        # The next load or prompt creates it again. A prompt that queued a turn
        # during the awaits above keeps it.
        if not s.turns:
            self._forget(s)

    async def delete_session(self, identity: Identity, session_id: str) -> None:
        await self.close_session(identity, session_id)
        await self._call("session.delete", {"session_id": session_id, **self._profile(identity)})
        s = self._sessions.get((identity.profile, session_id))
        if s is not None:
            self._forget(s)

    # -- turns -----------------------------------------------------------------

    @staticmethod
    def _prompt_text(blocks: list) -> tuple[str, str | None]:
        parts: list[str] = []
        context: str | None = None
        for b in blocks:
            b = param_object(b, "prompt block")
            kind = b.get("type")
            if kind == "text":
                parts.append(param_str(b.get("text"), "text"))
            elif kind == "resource":
                res = param_object(b.get("resource"), "resource")
                uri = param_str(res.get("uri"), "resource uri")
                if uri == CONTEXT_URI:
                    context = param_str(res.get("text"), "resource text")
                elif "text" in res:
                    text = param_str(res["text"], "resource text")
                    parts.append(f"<resource uri=\"{uri}\">\n{text}\n</resource>")
                else:
                    raise AcpError(INVALID_PARAMS, "binary resources are not supported", "prompt_content_unsupported")
            elif kind == "resource_link":
                parts.append(param_str(b.get("uri"), "resource_link uri"))
            else:
                raise AcpError(INVALID_PARAMS, f"{kind} content is not supported", "prompt_content_unsupported")
        if context is not None and len(context) > MAX_CONTEXT_CHARS:
            raise AcpError(INVALID_PARAMS, f"context is over {MAX_CONTEXT_CHARS} characters", "context_invalid")
        return "\n\n".join(p for p in parts if p), context

    async def prompt(self, identity: Identity, session_id: str, blocks: list, meta: dict) -> dict:
        text, context = self._prompt_text(blocks)
        submit: dict = {"text": text}
        if context is not None:
            submit["context"] = context
        turn = Turn(future=asyncio.get_running_loop().create_future())
        key = (identity.profile, session_id)
        while True:
            s = self._session(identity, session_id)
            # Settle earlier unanswered prompt.submits first, so this prompt queues
            # behind the turns Hermes actually holds. A reconcile never raises.
            while s.reconciling is not None and not s.reconciling.done():
                await asyncio.shield(s.reconciling)
            if s.runtime_id is None:
                # Resume first: after an upstream drop it may find a leftover turn,
                # which makes this prompt a queued one.
                await self._resume(s)
            if self._sessions.get(key) is s:
                break
            # session/close dropped it during the resume; start again on a new one.
            self._unbind_runtime(s)
        # Always queued: Hermes reads it only on its busy path, and it clears
        # `running` after message.complete, so a prompt sent right after a turn can
        # find the session still busy. Without queued, Hermes' default busy mode
        # interrupts and redirects instead of queueing (seen live 2026-11-12).
        submit["queued"] = True
        ahead = bool(s.turns)
        s.turns.append(turn)
        try:
            res = await self._live_call(s, "prompt.submit", submit)
        except AcpError as exc:
            if turn in s.turns:
                if exc.reason == "runtime_timeout":
                    self._start_reconcile(s, turn)
                else:
                    # Hermes answered with an error (or the upstream is down and
                    # _on_down ended the turns): it holds no turn for this prompt.
                    s.turns.remove(turn)
            raise
        except BaseException:
            # $/cancel_request while prompt.submit was out (a dropped socket
            # leaves the prompt running; see connection.py).
            if turn in s.turns:
                self._start_reconcile(s, turn)
            raise
        turn.queued = ahead and res.get("status") == "queued"
        try:
            stop, usage = await asyncio.shield(turn.future)
        except asyncio.CancelledError:
            # $/cancel_request: Hermes still runs the turn. Stop it
            # if it's running; one that hasn't started is stopped at its
            # message.start. Either way it stays in the FIFO, abandoned, until its
            # message.complete arrives.
            turn.abandoned = True
            turn.future.cancel()
            if s.turns and s.turns[0] is turn and turn.started:
                task = asyncio.create_task(self._interrupt(s))
                self._background.add(task)
                task.add_done_callback(self._background.discard)
            raise
        stack: dict = {}
        if turn.queued:
            stack["queued"] = True
        if usage:
            stack["usage"] = usage
        out: dict = {"stopReason": stop}
        if stack:
            out["_meta"] = {NS: stack}
        return out

    def _start_reconcile(self, s: HSession, turn: Turn) -> None:
        turn.abandoned = True
        turn.future.cancel()
        s.reconciling = asyncio.create_task(self._reconcile(s, turn, s.reconciling))

    async def _reconcile(self, s: HSession, turn: Turn, after: asyncio.Task | None) -> None:
        """``prompt.submit`` was cancelled or timed out, so Hermes may hold the
        prompt or may never have read it. Guessing either way leaves the FIFO out
        of step with Hermes: a turn kept that Hermes never got takes the next
        prompt's events, and one dropped that Hermes runs completes in place of
        the next. So ask with ``session.resume``. The turn, abandoned, stays when
        it has started or when it is the FIFO's head and Hermes reports a running
        turn; it is interrupted once it runs. Otherwise it is dropped. A turn
        queued in Hermes behind another can't be told apart and is dropped."""
        if after is not None:
            await asyncio.shield(after)
        res: dict = {}
        if turn in s.turns:
            try:
                res = await self._resume(s)
            except Exception as exc:
                log.info("reconcile resume failed: %s", getattr(exc, "reason", None) or type(exc).__name__)
            if self._sessions.get((s.identity.profile, s.stored_id)) is not s:
                # session/close or delete dropped it meanwhile; the resume may
                # have bound it again.
                if s.runtime_id and self._by_runtime.get(s.runtime_id) is s:
                    del self._by_runtime[s.runtime_id]
                return
            # Handle the events Hermes sent before its answer first, so a
            # message.start or message.complete already received counts.
            barrier = asyncio.get_running_loop().create_future()
            s.events.put_nowait({BARRIER: barrier})
            waits = [barrier] if s.worker is None else [barrier, s.worker]
            await asyncio.wait(waits, timeout=self.call_timeout, return_when=asyncio.FIRST_COMPLETED)
        if turn not in s.turns:
            log.info("reconcile: the unanswered prompt already ended")
        elif turn.started:
            log.info("reconcile: Hermes runs the unanswered prompt; interrupting it")
            if s.turns[0] is turn:
                await self._interrupt(s)
        elif res.get("running") and s.turns[0] is turn:
            log.info("reconcile: Hermes holds the unanswered prompt; kept until its message.start")
        else:
            log.info("reconcile: Hermes holds no turn for the unanswered prompt")
            s.turns.remove(turn)

    async def cancel(self, identity: Identity, session_id: str) -> None:
        s = self._sessions.get((identity.profile, session_id))
        if s is None or s.runtime_id is None or not s.turns:
            log.info("session/cancel with no running turn")
            return
        await self._interrupt(s)

    # -- events ----------------------------------------------------------------

    async def _on_event(self, params: dict) -> None:
        """Called once per upstream event, in arrival order. Hands the event to its
        session's queue without awaiting, so the order holds."""
        if params.get("type") == "request.cancel":
            task = self._requests.get(str((params.get("payload") or {}).get("id")))
            if task is not None:
                task.cancel()
            return
        s = self._by_runtime.get(params.get("session_id") or "")
        if s is not None:
            s.events.put_nowait(params)

    async def _event_worker(self, s: HSession) -> None:
        while True:
            params = await s.events.get()
            barrier = params.get(BARRIER)
            if barrier is not None:
                if not barrier.done():
                    barrier.set_result(None)
                continue
            try:
                await self._handle_event(s, params)
            except Exception:
                log.exception("event %s for a session failed", params.get("type"))

    async def _emit(self, s: HSession, turn: Turn | None, updates: list[dict]) -> None:
        if turn is not None and turn.abandoned:
            return
        for update in updates:
            await self.sink.update(s.stored_id, update)

    async def _handle_event(self, s: HSession, params: dict) -> None:
        etype = params.get("type")
        payload = params.get("payload") or {}
        turn = s.turns[0] if s.turns else None
        if etype == "message.start" and turn is not None:
            turn.started = True
            if turn.abandoned:
                # Cancelled before it ran. Interrupting earlier could reach Hermes
                # while it is still finishing the turn ahead, which drops this
                # prompt from its queue with no message.complete to end it here.
                await self._interrupt(s)
            return
        if etype == "message.complete":
            if turn is None:
                return
            s.turns.popleft()
            await self._emit(s, turn, turn.stream.finish(payload))
            status = payload.get("status")
            if turn.future.done():
                return
            if status == "error":
                turn.future.set_exception(
                    AcpError(
                        INTERNAL_ERROR,
                        "the turn failed",
                        "turn_failed",
                        failureReason=payload.get("failure_reason") or payload.get("error"),
                    )
                )
            else:
                turn.future.set_result((projection.STOP_REASONS.get(status, "end_turn"), payload.get("usage")))
            return
        if etype == "error":
            if turn is not None and not turn.started:
                s.turns.popleft()
                if not turn.future.done():
                    turn.future.set_exception(AcpError(INTERNAL_ERROR, "the turn failed", "turn_failed"))
            return
        if etype == "tool.generating":
            if turn is not None and turn.abandoned:
                return
            await self.sink.notify(
                s.stored_id,
                f"_{NS}/tool.generating",
                {"sessionId": s.stored_id, "name": payload.get("name")},
            )
            return
        stream = turn.stream if turn is not None else projection.TurnStream()
        await self._emit(s, turn, stream.project(etype, payload))

    async def _on_request(self, rid: str, method: str, params: dict) -> dict:
        s = self._by_runtime.get(params.get("session_id") or "")
        if method in DECLINED_PROMPTS:
            return {"value": ""}
        if s is None:
            raise LookupError("request for a session the gateway doesn't hold")
        if s.turns and s.turns[0].abandoned and method in ("approval", "clarify"):
            # The client cancelled this turn; it is being interrupted.
            return projection.approval_answer(None) if method == "approval" else projection.clarify_answer(None)
        task = asyncio.current_task()
        self._requests[rid] = task
        try:
            if method == "approval":
                try:
                    answer = await self.sink.request(
                        s.stored_id, "session/request_permission", projection.permission_params(s.stored_id, params)
                    )
                except RequestCancelled:
                    answer = None
                return projection.approval_answer(answer)
            if method == "clarify":
                try:
                    answer = await self.sink.request(
                        s.stored_id, "elicitation/create", projection.clarify_params(s.stored_id, params)
                    )
                except RequestCancelled:
                    answer = None
                return projection.clarify_answer(answer)
            raise LookupError(f"no ACP form for {method}")
        finally:
            self._requests.pop(rid, None)


def _iso(value: object) -> str | None:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, str) and value:
        return value
    return None


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(w.title() for w in rest)
