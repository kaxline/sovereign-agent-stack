"""The session's working directory in the prompt on the ssh backend (Boundary CR 0056 R1).

Stack overlay, installed into the Hermes tree as agent/remote_cwd_hint.py by
patch-remote-cwd-hint.py.

Hermes writes ``Current working directory: <path>`` only in the local-backend
host block. On a remote backend the hint says the working directory is not
listed and tells the model to run ``pwd``. On the ssh backend a terminal call
starts in the folder ``session.cwd.set`` gave, so ``with_remote_cwd`` adds the
line there. The value is the session's declared folder, else ``TERMINAL_CWD``,
through ``coerce_ssh_remote_cwd`` as the terminal tool uses it. Not
``resolve_agent_cwd()``: that one checks the folder exists on the Hermes host
and falls back to ``TERMINAL_CWD`` for a folder only the worker has. Other
remote backends are left as shipped: their tools were not checked to start in
that folder.

A stored prompt is reused only while its folder line matches: ``prompt_cwd_matches``
adds the ssh line to the reuse check (upstream's check reads only the local
host block), and ``drop_stale_warm_prompt`` makes a warm agent (kept across
turns by the dashboard gateway) rebuild after the session moved to another
folder. Upstream keeps a warm agent's prompt across a move on every backend,
so this also corrects the local line.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

LABEL = "Current working directory"
UNLISTED = "current user, $HOME, and working directory are not listed here"
UNLISTED_WITH_CWD = "current user and $HOME are not listed here"


def _backend() -> str:
    from agent.prompt_builder import _tenv_read
    return (_tenv_read("TERMINAL_ENV") or "local").strip().lower()


def remote_cwd(backend: str | None = None) -> str:
    """The folder an ssh terminal call starts in, or "" (other backends, nothing configured)."""
    if (backend or _backend()) != "ssh":
        return ""
    from agent.runtime_cwd import scope_terminal_cwd, scoped_session_cwd
    from terminal_backends.config import coerce_ssh_remote_cwd
    raw = (scoped_session_cwd() or scope_terminal_cwd() or "").strip()
    return coerce_ssh_remote_cwd(raw, "ssh") if raw else ""


def with_remote_cwd(hint: str, backend: str) -> str:
    """``_remote_backend_hint``'s block with the ssh session's folder line added."""
    try:
        cwd = remote_cwd(backend)
    except Exception:
        logger.debug("remote cwd hint skipped", exc_info=True)
        return hint
    if not cwd:
        return hint
    return f"{hint.replace(UNLISTED, UNLISTED_WITH_CWD)}\n{LABEL}: {cwd}"


def stored_remote_cwd(prompt: str) -> str:
    """The folder line of the remote-backend block in a persisted prompt, or ""."""
    from agent.surface_switch import split_runtime_boundary
    _identity, marker, runtime = split_runtime_boundary(prompt)
    block = runtime.split("\n\n", 1)[0] if marker else ""
    if not block.startswith("Terminal backend:"):
        return ""
    prefix = f"{LABEL}:"
    for line in block.splitlines():
        if line.startswith(prefix):
            return line[len(prefix):].strip()
    return ""


def prompt_cwd_matches(prompt: str) -> bool:
    """False when an ssh session's prompt names another folder than the session's (or none)."""
    try:
        backend = _backend()
        return backend != "ssh" or stored_remote_cwd(prompt) == remote_cwd(backend)
    except Exception:
        logger.debug("remote cwd check skipped", exc_info=True)
        return True


def drop_stale_warm_prompt(agent) -> None:
    """Clear a warm agent's cached prompt when the session's folder changed since it was built.

    The next step of the turn then restores the stored prompt, whose reuse check fails for the
    same reason, and builds a new one.
    """
    prompt = getattr(agent, "_cached_system_prompt", None)
    if not isinstance(prompt, str) or not prompt:
        return
    try:
        from agent.runtime_cwd import resolve_agent_cwd
        from agent.surface_switch import runtime_host_value
        stored_local = runtime_host_value(prompt, LABEL)
        stale = bool(stored_local) and stored_local != str(resolve_agent_cwd())
        stale = stale or not prompt_cwd_matches(prompt)
    except Exception:
        logger.debug("warm prompt cwd check skipped", exc_info=True)
        return
    if stale:
        logger.info("session working directory changed; rebuilding the system prompt (session=%s)",
                    getattr(agent, "session_id", None))
        agent._cached_system_prompt = None
